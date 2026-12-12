"""Opt-in music interpretation on a verified, short-lived local CPU runtime."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final

import httpx

from wubaiji.domain.ai import LocalModelManifest
from wubaiji.domain.transcription import TranscribedNote, pitch_name
from wubaiji.infrastructure.windows_resources import available_memory_bytes as _free_ram
from wubaiji.infrastructure.windows_resources import is_fixed_disk, limit_child_working_set
from wubaiji.ports.registries import AICompletionRequest

from .llama_runtime import LlamaServerManager, registry_file_path
from .providers import LocalQwenProvider

# Existing workstation CPU release pins. Never trust hashes supplied solely by a deployment file.
_RUNTIME_SHA: Final = "8a615d18f8d9bea62ce4102895060888dce5d30852c2e909f829caefd7084b12"
_QUANTS: Final = (
    (
        "qwen4-ud-q4km-e726deb276",
        "UD-Q4_K_M",
        "e726deb276e49404c7f4c9f9b095755f658504fc7a2debd81c23f50be45f7d76",
        "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4",
    ),
    (
        "qwen4-ud-q5km-413a0f1842",
        "UD-Q5_K_M",
        "413a0f1842e227860408ab126e40f484a9651b46710dc0d08f4383e8c5112d6e",
        "936673997e4764f046df6db5b59875c26b2b7cd0dfeb4e369458b02bb9c2f25e",
    ),
)
_MMAP_ARGS: Final = (
    "--load-mode",
    "mmap",
    "--lazy-mode",
    "on",
    "--no-repack",
    "--no-warmup",
    "--fit",
    "off",
    "--no-op-offload",
    "--poll-batch",
    "0",
    "--threads-http",
    "2",
)
_GIB: Final = 1024**3
_CANCELLED: Final = "已取消本机解读。"


def summarize_music(notes: tuple[TranscribedNote, ...]) -> str:
    """In-memory statistics only. The default view never loads or probes a model."""
    if not notes:
        return "选区内没有音符。请扩大时间范围，或选择有音符的声部。"
    start = min(n.start_s for n in notes)
    end = max(n.end_s for n in notes)
    low = min(n.pitch for n in notes)
    high = max(n.pitch for n in notes)
    strongest = max(notes, key=lambda n: n.velocity)
    seconds = end - start
    density = len(notes) / max(0.01, seconds)
    advice = "让舞台动作沿音符时值延展" if density < 3 else "把密集音群合并为一个动作，减少频繁切换"
    dynamics = (
        f"已知力度峰值 {strongest.velocity} 出现在 {strongest.start_s:.2f} 秒。"
        if strongest.velocity
        else "选区缺少力度数据。"
    )
    return (
        f"{len(notes)} 个音符 · {seconds:.2f} 秒 · 音域 {pitch_name(low)} 至 {pitch_name(high)}"
        f" · 平均每秒 {density:.1f} 个音符。"
        f"{dynamics}建议{advice}。"
    )


def _request(notes: tuple[TranscribedNote, ...], question: str) -> AICompletionRequest:
    # Bound the prompt even for an entire densely orchestrated score.
    ordered = sorted(notes, key=lambda n: n.start_s)
    count = min(16, len(ordered))
    sampled = (ordered[round(i * (len(ordered) - 1) / max(1, count - 1))] for i in range(count))
    rows = [
        [round(n.start_s, 3), round(n.end_s - n.start_s, 3), n.pitch, n.velocity, n.channel, n.program] for n in sampled
    ]
    prompt = " ".join(question[:400].split()) or "概括乐句走向，建议两处舞台动作及对应秒数。"
    return AICompletionRequest(
        messages=(
            {
                "role": "system",
                "content": (
                    "你是舞台音乐编排助手。用简体中文直接回答，限120字。仅依据选区音符，区分观察和建议。"
                    "力度0表示缺失。仅把音色编号当线索，-1表示未知，不能据此认定乐器。不要猜曲名、调性或拍号。"
                    "仅给创意建议，不输出控制指令。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"全选区共{len(notes)}音符。以下为按时间抽样的[起点秒,时长秒,MIDI音高,力度,通道,音色编号]。"
                    f"\n{json.dumps(rows, separators=(',', ':'))}\n问题：{prompt}"
                ),
            },
        ),
        max_tokens=240,
        temperature=0.15,
        timeout_s=85.0,
        cache_prompt=False,
    )


def _local_file(path: Path) -> Path:
    if not path.is_absolute() or str(path).startswith(("//", "\\\\")):
        raise ValueError("Expected a local file")
    if not is_fixed_disk(path):
        raise ValueError("Expected a fixed disk")
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("Unexpected deployment path")
    return path


def _record(path: Path) -> dict[str, Any]:
    if _local_file(path).stat().st_size > 16384:
        raise ValueError("Oversized deployment record")
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("Invalid deployment record")
    return value


def _stamp(path: Path) -> tuple[int, int, int, int]:
    status = _local_file(path).stat()
    return status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns


@dataclass(frozen=True, slots=True)
class _Shard:
    path: Path
    stamp: tuple[int, int, int, int]
    digest: str
    cancel: threading.Event = field(compare=False, repr=False)


@lru_cache(maxsize=4)
def _verify_shard(shard: _Shard) -> None:
    """Cache successful checks by file identity and stamps, never prompts or transcriptions."""
    digest = hashlib.sha256()
    with shard.path.open("rb") as stream:
        while data := stream.read(4 * 1024**2):
            if shard.cancel.is_set():
                raise InterruptedError
            digest.update(data)
    if digest.hexdigest() != shard.digest or _stamp(shard.path) != shard.stamp:
        raise ValueError("Model verification failed")


def _verify_runtime(server: Path) -> str:
    root = server.parent
    metadata = _local_file(root / "runtime-manifest.json")
    if metadata.stat().st_size > 16384:
        raise ValueError("Oversized runtime record")
    raw = metadata.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _RUNTIME_SHA:
        raise ValueError("Unknown CPU runtime")
    hashes: dict[str, str] = json.loads(raw)["dlls"]
    binaries = {p.name for p in root.iterdir() if p.suffix.lower() in {".dll", ".exe"}}
    if set(hashes) != binaries or server.name != "llama-server.exe":
        raise ValueError("Unexpected runtime contents")
    for name, expected in hashes.items():
        with _local_file(root / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Runtime integrity failure")
    return hashes[server.name]


def _selected_model(cancel: threading.Event) -> LocalModelManifest:
    root = registry_file_path().parent / "local-ai"
    selection = _record(root / "selected-deployment.json")
    if selection.get("kind") != "qascade.local_ai_selection" or selection.get("version") != 1:
        raise ValueError("Unknown selection format")
    pin = next((p for p in _QUANTS if p[0] == selection.get("id")), None)
    if pin is None:
        raise ValueError("No verified CPU deployment")
    identity, quant, first_sha, second_sha = pin
    config = _record(root / f"{identity}.json")
    if config.get("kind") != "qascade.local_ai_workstation" or config.get("version") != 1:
        raise ValueError("Unknown deployment format")
    model = config["deployment"]
    if (model["id"], model["backend"], model["device"], str(model["gpu_layers"])) != (
        identity,
        "llama_cpp",
        "none",
        "0",
    ):
        raise ValueError("Incompatible CPU deployment")
    port = model["port"]
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Invalid local port")
    server = _local_file(Path(model["server"]))
    first = _local_file(Path(model["weight"]))
    if first.name != f"Qwen4-35B-A3B-{quant}-00001-of-00002.gguf" or model["weight_sha256"] != first_sha:
        raise ValueError("Unexpected weight file")
    second = first.with_name(first.name.replace("-00001-", "-00002-"))
    shards = (_Shard(first, _stamp(first), first_sha, cancel), _Shard(second, _stamp(second), second_sha, cancel))
    for shard in shards:
        _verify_shard(shard)
    server_sha = _verify_runtime(server)
    if server_sha != model["server_sha256"] or any(_stamp(s.path) != s.stamp for s in shards):
        raise ValueError("Deployment changed during verification")
    return LocalModelManifest(
        identity=identity,
        label=f"Qwen4 {quant} CPU",
        quantization=quant,
        server_path=str(server),
        server_sha256=server_sha,
        weight_path=str(first),
        weight_sha256=first_sha,
        port=port,
        device="none",
        gpu_layers="0",
        context_tokens=8192,
        threads=3,
        microbatch=64,
        reasoning_effort="default",
    )


def _spawn_limited(command: list[str], **kwargs: Any) -> subprocess.Popen[Any]:
    """Apply the CPU release's hard 9 GiB working-set budget to our own child."""
    kwargs["creationflags"] |= subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    # The pinned CPU build renamed this switch.
    process = subprocess.Popen(["--no-ui" if arg == "--no-webui" else arg for arg in command], **kwargs)
    try:
        limit_child_working_set(process.pid, 9 * _GIB)
    except OSError:
        process.terminate()
        process.wait(timeout=3)
        raise
    return process


def _guard(manager: LlamaServerManager, cancel: threading.Event, done: threading.Event) -> None:
    deadline = time.monotonic() + 110.0
    while not done.wait(0.2):
        if cancel.is_set() or _free_ram() < 3 * _GIB or time.monotonic() >= deadline:
            manager.stop(timeout_s=2)
            return


def _complete(model: LocalModelManifest, request: AICompletionRequest, cancel: threading.Event) -> str:
    if cancel.is_set() or _free_ram() < 12 * _GIB:
        raise InterruptedError
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
    env["QASCADE_LLAMA_DISABLE_MMAP_PREFETCH"] = "1"
    with (
        TemporaryDirectory(prefix="music_reading_") as folder,
        LlamaServerManager(process_factory=_spawn_limited, env=env, log_dir=Path(folder)) as manager,
    ):
        # Both GGUF shards, the executable and its entire DLL set were checked above.
        manager.start(model, extra_args=_MMAP_ARGS, verify_sha=False)
        done = threading.Event()
        watchdog = threading.Thread(target=_guard, args=(manager, cancel, done), daemon=True)
        watchdog.start()
        try:
            health = manager.wait_until_ready(timeout_s=22.0)
            if not health.ready or not health.owned or cancel.is_set():
                raise RuntimeError("Local model unavailable")
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=2.0) as client:
                headers = {"Authorization": f"Bearer {manager.api_key()}"}
                response = client.get(f"{model.base_url}/models", headers=headers)
                response.raise_for_status()
                if response.json()["data"][0]["id"] != model.identity or not manager.is_running():
                    raise RuntimeError("Unverified model identity")
                provider = LocalQwenProvider(manifest=model, manager=manager, http_client=client)
                result = provider.complete(request, is_cancelled=cancel.is_set)
                return " ".join(result.content.replace("**", "").split())[:420]
        finally:
            done.set()
            watchdog.join(timeout=3)


def read_music_locally(
    notes: tuple[TranscribedNote, ...], *, question: str = "", cancel: threading.Event | None = None
) -> str:
    """Run only for an explicit request on a background worker. Never route to another provider."""
    stop = cancel or threading.Event()
    if stop.is_set():
        return _CANCELLED
    fallback = f"本地统计 · 未连接模型\n{summarize_music(notes)}"
    if not notes:
        return fallback
    if _free_ram() < 12 * _GIB:
        return f"{fallback}\n可用内存不足，已跳过模型加载。" if sys.platform == "win32" else fallback
    try:
        model = _selected_model(stop)
        answer = _complete(model, _request(notes, question), stop)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        RuntimeError,
        httpx.HTTPError,
        subprocess.SubprocessError,
    ):
        return _CANCELLED if stop.is_set() else fallback
    if stop.is_set():
        return _CANCELLED
    return f"本机 Qwen4 · {model.quantization}\n{answer}" if answer else fallback


__all__ = ["read_music_locally", "summarize_music"]
