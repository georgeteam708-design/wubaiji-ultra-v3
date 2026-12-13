"""The Godot import worker must stay offline, headless and confined to its inbox."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from wubaiji import app
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure import godot_stage
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_inbox import prepare_stage

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_DEMO = _ROOT / "tests/fixtures/stage/bay_stage.dmxt"
_TICKET = "d12e341d" * 4


@pytest.fixture
def inbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    return tmp_path / "WubaijiUltra" / "Stage" / "inbox"


def test_entrypoint_converts_without_qt_logging_or_connections(inbox: Path, tmp_path: Path) -> None:
    source = tmp_path / "沉浸 表演.dmxt"
    original = DmxtCodec().encode(ProjectDocument(), options={"binary": True}).payload
    source.write_bytes(original)
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import main, sys

def guard(event, args):
    if event in ('socket.bind', 'socket.connect', 'socket.sendto'):
        raise RuntimeError('network access')
sys.addaudithook(guard)
code = main.main()
assert 'PySide6' not in sys.modules
assert 'sentry_sdk' not in sys.modules
raise SystemExit(code)
""",
            "--prepare-stage",
            str(source),
            "--stage-id",
            _TICKET,
        ],
        cwd=_ROOT,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    result = inbox / f"{_TICKET}.json"
    assert list(inbox.iterdir()) == [result]
    data = json.loads(result.read_bytes())
    assert data["name"] == source.stem
    assert data["fixtures"] == []
    assert source.read_bytes() == original


def test_duplicate_ticket_never_replaces_result(inbox: Path) -> None:
    assert app.main([f"--prepare-stage={_DEMO}", f"--stage-id={_TICKET}"]) == 0
    result = inbox / f"{_TICKET}.json"
    previous = result.read_bytes()
    assert len(json.loads(previous)["fixtures"]) == 64
    assert prepare_stage("missing.dmxt", _TICKET) == 3
    assert result.read_bytes() == previous
    assert list(inbox.iterdir()) == [result]


@pytest.mark.parametrize("stage_id", ["", "a" * 31, "b" * 33, "A" * 32, "../" + "a" * 29, "z" * 32])
def test_invalid_id_cannot_escape_inbox(stage_id: str, inbox: Path) -> None:
    assert app.main(["--prepare-stage", str(_DEMO), "--stage-id", stage_id]) == 2
    assert not inbox.exists()


@pytest.mark.parametrize("contents", [None, b"not a DMXT", b"DMXT3\x00invalid"])
def test_error_is_atomic_private_and_never_replaced(inbox: Path, tmp_path: Path, contents: bytes | None) -> None:
    source = tmp_path / "sensitive.dmxt"
    if contents is not None:
        source.write_bytes(contents)
    assert prepare_stage(str(source), _TICKET) == 1
    error = inbox / f"{_TICKET}.error"
    assert list(inbox.iterdir()) == [error]
    reason = error.read_text("utf8")
    assert "工程" in reason
    assert "sensitive" not in reason
    assert str(tmp_path) not in reason
    assert prepare_stage(str(_DEMO), _TICKET) == 3
    assert error.read_text("utf8") == reason


def test_oversized_preview_gives_actionable_error(inbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(godot_stage, "_MAX_STAGE_BYTES", 1024)
    assert prepare_stage(str(_DEMO), _TICKET) == 1
    error = inbox / f"{_TICKET}.error"
    assert list(inbox.iterdir()) == [error]
    assert "缩短当前节目" in error.read_text("utf8")


def test_invalid_appdata_never_falls_back_to_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APPDATA", raising=False)
    assert prepare_stage(str(_DEMO), _TICKET) != 0
    monkeypatch.setenv("APPDATA", "relative")
    assert prepare_stage(str(_DEMO), _TICKET) != 0
    assert not list(tmp_path.iterdir())
