"""Opt-in UI feedback. Cache one Qt effect per requested cue and keep muted sessions silent."""

from __future__ import annotations

import logging
import math
from pathlib import Path
from time import monotonic_ns
from types import MappingProxyType
from typing import Any, Final

from wubaiji.ui.theme.icons import resolve_repo_root
from wubaiji.ui.theme.tokens import UI_SOUND_MUTED_BY_DEFAULT

_LOG = logging.getLogger(__name__)

_PACK: Final = "assets/ui_mode_audio/Kenney-Interface-Sounds"
DEFAULT_CLICK_SOUND_REL: Final[str] = f"{_PACK}/click_001.wav"
# Each gap lasts at least as long as its sample. A quick select must not swallow a placement.
_WORLD_GAPS_MS: Final = MappingProxyType({"enter": 500, "select": 70, "place": 100, "cancel": 120, "map": 250})


def resolve_ui_sound_path(rel_path: str = DEFAULT_CLICK_SOUND_REL, *, repo_root: Path | None = None) -> Path | None:
    """Resolve a bundled CC0 UI sound asset on disk, returning `None` if absent."""
    root = repo_root if repo_root is not None else resolve_repo_root()
    candidate = root / rel_path
    return candidate if candidate.is_file() else None


def _level(value: float) -> float:
    level = float(value)
    return max(0.0, min(1.0, level)) if math.isfinite(level) else 0.0


def _dispose(effect: Any) -> None:
    try:
        effect.stop()
        effect.deleteLater()
    except RuntimeError:
        _LOG.debug("QSoundEffect was already destroyed", exc_info=True)


class UiSoundPlayer:
    """Mode and stage feedback share the existing muted-by-default UI setting."""

    def __init__(
        self,
        *,
        enabled: bool = not UI_SOUND_MUTED_BY_DEFAULT,
        volume: float = 0.35,
        sound_path: Path | None = None,
        parent: Any = None,
    ) -> None:
        self._enabled = bool(enabled)
        self._volume = _level(volume)
        self._sound_path = sound_path if sound_path is not None else resolve_ui_sound_path()
        self._parent = parent
        self._effects: dict[str, Any | None] = {}
        self._next_ns: dict[str, int] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def is_muted(self) -> bool:
        return not self._enabled or self._volume == 0.0

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def sound_path(self) -> Path | None:
        return self._sound_path

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if not self._enabled:
            self._release()

    def set_volume(self, volume: float) -> None:
        self._volume = _level(volume)
        if self._volume == 0.0:
            self._release()
            return
        for key, effect in self._effects.items():
            if effect is not None:
                try:
                    effect.setVolume(self._volume)
                except RuntimeError:
                    _LOG.debug("Cannot change UI effect volume", exc_info=True)
                    self._effects[key] = None
                    _dispose(effect)

    def _load(self, key: str) -> Any | None:
        effect = None
        try:
            if key:
                path = resolve_ui_sound_path(f"{_PACK}/world/{key}.wav")
            else:
                path = self._sound_path
                if path is not None and not path.is_file():
                    return None
            if path is None:
                return None
            from PySide6.QtCore import QUrl
            from PySide6.QtMultimedia import QSoundEffect

            effect = QSoundEffect(self._parent)
            effect.setVolume(self._volume)
            effect.setSource(QUrl.fromLocalFile(str(path)))
            return effect
        except (ImportError, RuntimeError, OSError):
            if effect is not None:
                _dispose(effect)
            _LOG.debug("QtMultimedia QSoundEffect unavailable; UI sound remains silent", exc_info=True)
            return None

    def _play(self, key: str) -> bool:
        # Remember missing assets and unavailable backends until the next explicit re-enable.
        if key not in self._effects:
            self._effects[key] = self._load(key)
        effect = self._effects[key]
        if effect is None:
            return False
        try:
            if effect.status() != effect.Status.Error:
                effect.play()
                return True
        except RuntimeError:
            _LOG.debug("Cannot play UI effect", exc_info=True)
        self._effects[key] = None
        _dispose(effect)
        return False

    def play_mode_switch(self) -> bool:
        """Play the original click, including any caller-supplied mode sound."""
        return not self.is_muted and self._play("")

    def play_world(self, cue: str) -> bool:
        """Request one known stage cue. True means dispatched to Qt, not confirmed output."""
        if self.is_muted or cue not in _WORLD_GAPS_MS:
            return False
        now = monotonic_ns()
        if now < self._next_ns.get(cue, 0) or not self._play(cue):
            return False
        self._next_ns[cue] = now + _WORLD_GAPS_MS[cue] * 1_000_000
        return True

    def _release(self) -> None:
        for effect in self._effects.values():
            if effect is not None:
                _dispose(effect)
        self._effects.clear()
        self._next_ns.clear()

    def close(self) -> None:
        self.set_enabled(False)


__all__ = [
    "DEFAULT_CLICK_SOUND_REL",
    "UiSoundPlayer",
    "resolve_ui_sound_path",
]
