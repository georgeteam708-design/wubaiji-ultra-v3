"""Optional local note transcription. Model weights and Python packages stay external."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import BinaryIO

import msgspec

from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.infrastructure.windows_resources import is_fixed_disk

_WORKER = Path(__file__).with_name("_music_worker.py")
_MAX_OUTPUT_BYTES = 16 * 1024 * 1024
_MIDI_TIMEOUT_S = 60.0
_AUDIO_TIMEOUT_S = 3600.0
_NoteRows = tuple[tuple[float, float, int, int, int, int], ...]


def _environment(work: Path) -> dict[str, str]:
    # Keep credentials, Python import overrides and the application's private runtime out.
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    for key in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "HF_HOME", "TORCH_HOME", "XDG_CACHE_HOME"):
        env[key] = str(work)
    env.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TRANSFORMERS_OFFLINE="1",
        OMP_NUM_THREADS="4",
        MKL_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="4",
    )
    return env


def _command(root: Path | None, *, midi: bool) -> list[str]:
    if root is None:
        configured = os.environ.get("WUBAIJI_MUSCRIPTOR_HOME", "").strip()
        if not configured:
            raise ValueError("请先配置 MuScriptor 目录")
        root = Path(configured)
    if not root.is_absolute() or not is_fixed_disk(root):
        raise ValueError("MuScriptor 目录需要使用绝对路径")
    python = root / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not python.is_file() or not _WORKER.is_file():
        raise FileNotFoundError("缺少 MuScriptor 独立解释器或转录脚本")
    command = [str(python), "-I", "-B", "-X", "utf8", str(_WORKER)]
    if midi:
        return [*command, "midi"]
    weights = root / "weights" / "model.safetensors"
    if not weights.is_file() or not weights.with_name("config.json").is_file():
        raise FileNotFoundError("未找到本地 MuScriptor Large 权重和配置")
    return [*command, "audio", str(weights)]


def _check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("转录已取消")


def _run(command: list[str], source: BinaryIO, work: Path, timeout_s: float, cancel: Event | None) -> None:
    deadline = time.monotonic() + timeout_s
    with subprocess.Popen(
        command,
        cwd=work,
        stdin=source,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_environment(work),
        creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
    ) as child:
        try:
            while child.poll() is None:
                _check_cancel(cancel)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("本地转录超时")
                try:
                    child.wait(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if child.poll() is None:
                child.kill()
    _check_cancel(cancel)
    if child.returncode:
        messages = {
            2: "无法读取音符，请检查文件格式或时间基准",
            3: "MuScriptor 独立环境缺少运行依赖",
            4: "未检测到可用的 Intel XPU",
            5: "文件超出转录上限，请缩短音频或减少音符",
        }
        raise RuntimeError(messages.get(child.returncode, "本地转录失败，请检查模型环境"))


def transcribe_file(path: Path, root: Path | None = None, *, cancel: Event | None = None) -> NoteTranscript:
    """Read a MIDI file or transcribe local audio using a trusted, explicitly selected runtime.

    Run off the UI thread. The worker receives an open handle, never the user's path.
    MIDI uses its own tempo map. Audio timestamps remain relative to the original recording.
    """
    _check_cancel(cancel)
    midi = path.suffix.lower() in (".mid", ".midi")
    if not path.is_file():
        raise FileNotFoundError("未找到音乐文件")
    limit = (8 if midi else 512) * 1024 * 1024
    if not 0 < path.stat().st_size <= limit:
        raise ValueError("音乐文件为空或超出大小限制")
    command = _command(root, midi=midi)
    with TemporaryDirectory(prefix="wubaiji-notes-") as temporary, path.open("rb") as source:
        work = Path(temporary)
        _run(command, source, work, _MIDI_TIMEOUT_S if midi else _AUDIO_TIMEOUT_S, cancel)
        result = work / "notes.json"
        if not result.is_file() or result.stat().st_size > _MAX_OUTPUT_BYTES:
            raise ValueError("转录结果缺失或过大")
        rows = msgspec.json.decode(result.read_bytes(), type=_NoteRows)
    _check_cancel(cancel)
    notes = tuple(TranscribedNote(*row) for row in rows)
    return NoteTranscript(notes=notes, source="MIDI" if midi else "MuScriptor Large")


__all__ = ["transcribe_file"]
