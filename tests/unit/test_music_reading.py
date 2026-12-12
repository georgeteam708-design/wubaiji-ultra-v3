"""No real model, network or process is used in these music interpretation checks."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from unittest.mock import Mock, patch

import httpx
import pytest

from wubaiji.domain.ai import LocalModelManifest
from wubaiji.domain.transcription import TranscribedNote
from wubaiji.infrastructure.ai import music_reading as reading

pytestmark = pytest.mark.unit


def _notes(count: int = 8, *, velocity: int = 80) -> tuple[TranscribedNote, ...]:
    return tuple(TranscribedNote(i / 2, i / 2 + 0.4, 60 + i % 8, velocity, 0, -1) for i in range(count))


def test_summary_is_local_and_reports_missing_velocity_honestly() -> None:
    with patch.object(reading, "_selected_model") as model:
        assert "没有音符" in reading.summarize_music(())
        summary = reading.summarize_music(_notes(velocity=0))
        assert "8 个音符" in summary
        assert "C4 至 G4" in summary
        assert "缺少力度" in summary
        assert "峰值" not in summary
        assert "力度峰值 80" in reading.summarize_music(_notes())
        model.assert_not_called()


def test_early_cancel_empty_input_and_low_memory_never_launch_a_model() -> None:
    stop = threading.Event()
    stop.set()
    with patch.object(reading, "_selected_model") as model, patch.object(reading, "_free_ram", return_value=0):
        assert "取消" in reading.read_music_locally(_notes(), cancel=stop)
        assert "没有音符" in reading.read_music_locally(())
        assert "未连接模型" in reading.read_music_locally(_notes())
        model.assert_not_called()


def test_invalid_selection_never_falls_back_to_cloud_or_an_untrusted_server(tmp_path: Path) -> None:
    folder = tmp_path / "local-ai"
    folder.mkdir()
    selection = folder / "selected-deployment.json"
    selection.write_text(
        json.dumps({"kind": "qascade.local_ai_selection", "version": 1, "id": "openai_compatible"}),
        encoding="utf-8",
    )
    with (
        patch.object(reading, "registry_file_path", return_value=tmp_path / "registry.json"),
        patch.object(reading, "_free_ram", return_value=24 * 1024**3),
        patch.object(reading, "LlamaServerManager") as manager,
    ):
        answer = reading.read_music_locally(_notes(), question="旋律如何变化")
        assert "本地统计" in answer
        assert "未连接模型" in answer
        manager.assert_not_called()


def test_changed_or_cancelled_model_shard_does_not_pass_cached_validation(tmp_path: Path) -> None:
    data = b"synthetic shard"
    path = tmp_path / "test.gguf"
    path.write_bytes(data)
    stop = threading.Event()
    sha = hashlib.sha256(data).hexdigest()
    shard = reading._Shard(path, reading._stamp(path), sha, stop)
    stop.set()
    with pytest.raises(InterruptedError):
        reading._verify_shard(shard)
    stop.clear()
    reading._verify_shard(shard)
    path.write_bytes(data + b"!")
    with pytest.raises(ValueError, match="verification"):
        reading._verify_shard(reading._Shard(path, reading._stamp(path), sha, stop))


@pytest.mark.parametrize("identity", ["verified", "wrong-identity"])
def test_bounded_question_and_notes_are_only_sent_to_verified_loopback(identity: str) -> None:
    model = LocalModelManifest(identity="verified", label="Test", port=18800, quantization="test")
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.host == "127.0.0.1"
        assert request.url.port == model.port
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": identity}]})
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["model"] == model.identity
        system, prompt = payload["messages"]
        assert "力度0表示缺失" in system["content"]
        assert "音色编号" in system["content"]
        assert "分析旋律" in prompt["content"]
        assert "长问题末尾" not in prompt["content"]
        rows = json.loads(prompt["content"].splitlines()[1])
        assert len(rows) == 16
        assert rows[0] == [0, 0.4, 60, 80, 0, -1]
        assert rows[-1][0] == 499.5
        return httpx.Response(
            200,
            json={
                "id": "local",
                "object": "chat.completion",
                "created": 0,
                "model": identity,
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "音高上行。"}, "finish_reason": "stop"}
                ],
            },
        )

    with (
        patch.object(reading, "_free_ram", return_value=24 * 1024**3),
        patch.object(reading, "_selected_model", return_value=model),
        patch.object(reading, "LlamaServerManager") as manager,
        patch.object(httpx.HTTPTransport, "handle_request", side_effect=respond),
    ):
        runtime = manager.return_value.__enter__.return_value
        runtime.wait_until_ready.return_value = Mock(ready=True, owned=True)
        runtime.active_manifest.return_value = model
        runtime.api_key.return_value = "test-key"
        runtime.is_running.return_value = True
        answer = reading.read_music_locally(_notes(1000), question="分析旋律" + "。" * 500 + "长问题末尾")
        manager.return_value.__exit__.assert_called_once()
    if identity == model.identity:
        assert "本机 Qwen4" in answer
        assert "音高上行" in answer
        assert [req.method for req in requests] == ["GET", "POST"]
    else:
        assert "未连接模型" in answer
        assert [req.method for req in requests] == ["GET"]


def test_cancel_stops_only_the_owned_worker() -> None:
    stop = threading.Event()
    done = Mock()
    done.wait.return_value = False
    runtime = Mock()
    stop.set()
    reading._guard(runtime, stop, done)
    runtime.stop.assert_called_once()
