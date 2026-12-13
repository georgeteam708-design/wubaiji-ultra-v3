"""Resolve the active programme's soundtrack without decoding or copying it."""

from __future__ import annotations

from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

from wubaiji.domain.project import ProjectDocument

from .codecs.legacy_dmxt_adapter import _finite_float

_FORMATS = frozenset({".wav", ".ogg", ".mp3"})


def _resolve(source: str, project_file: str | None) -> tuple[str, str]:
    if not source:
        return "", "empty"
    try:
        if source.lower().startswith("file:"):
            uri = urlsplit(source)
            if uri.netloc or uri.query or uri.fragment:
                return "", "unsupported"
            source = str(Path.from_uri("file:" + source[5:]))
        windows = PureWindowsPath(source)
        if (
            windows.drive.startswith("\\")
            or ":" in str(windows)[len(windows.drive) :]
            or windows.suffix.lower() not in _FORMATS
        ):
            return "", "unsupported"
        path = Path(source)
        if not path.is_absolute():
            if not project_file or not Path(project_file).is_absolute() or windows.anchor:
                return "", "missing"
            path = Path(project_file).parent / path
        resolved = path.resolve(strict=True)
        if resolved.drive.startswith("\\") or resolved.suffix.lower() not in _FORMATS:
            return "", "unsupported"
        if resolved.is_file():
            return resolved.as_posix(), "ready"
    except (OSError, ValueError):
        return "", "missing"
    return "", "missing"


def soundtrack(document: ProjectDocument, project_file: str | None) -> dict[str, str | float | bool]:
    """Source time in seconds = start_s + local preview time - audio_offset."""
    active = document.active_program()
    state = document.substores.audio_clip_state
    reference = document.metadata.audio_path
    # Match the timeline when the root track has just been replaced before a
    # programme switch. Explicit per-programme zeros must win over root values.
    clip = {}
    if active and (not active.audio_path or not reference or active.audio_path == reference):
        reference = reference or active.audio_path
        clip = active.audio_clip_state
    path, status = _resolve(reference.strip(), project_file)
    return {
        "audio_status": status,
        "audio_path": path,
        "audio_offset": max(0.0, _finite_float(clip.get("start_time", state.start_time))),
        "audio_muted": bool(clip.get("muted", state.muted)),
        "audio_gain_db": _finite_float(clip.get("gain_db", state.gain_db)),
        "audio_fade_in": max(0.0, _finite_float(clip.get("fade_in", state.fade_in))),
        "audio_fade_out": max(0.0, _finite_float(clip.get("fade_out", state.fade_out))),
    }
