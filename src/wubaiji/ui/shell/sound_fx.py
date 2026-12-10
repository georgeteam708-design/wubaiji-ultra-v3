"""Lightweight CC0 UI feedback sound player (STRICTLY muted by default).

Design invariants:
- Muted by default (`enabled=False`), matching `UI_SOUND_MUTED_BY_DEFAULT = True`
  and `AppSettings.ui_mode_transition_sound = False`.
- Plays bundled CC0 audio `assets/ui_mode_audio/Kenney-Interface-Sounds/click_001.wav`
  using `PySide6.QtMultimedia.QSoundEffect` loaded lazily so headless/CI environments
  without audio codecs never fail.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Final

from wubaiji.ui.theme.icons import resolve_repo_root
from wubaiji.ui.theme.tokens import UI_SOUND_MUTED_BY_DEFAULT

_LOG = logging.getLogger(__name__)

DEFAULT_CLICK_SOUND_REL: Final[str] = "assets/ui_mode_audio/Kenney-Interface-Sounds/click_001.wav"


def resolve_ui_sound_path(rel_path: str = DEFAULT_CLICK_SOUND_REL, *, repo_root: Path | None = None) -> Path | None:
    """Resolve a bundled CC0 UI sound asset on disk, returning `None` if absent."""
    root = repo_root if repo_root is not None else resolve_repo_root()
    candidate = root / rel_path
    return candidate if candidate.is_file() else None


class UiSoundPlayer:
    """Muted-by-default UI transition sound player backed by `PySide6.QtMultimedia.QSoundEffect`."""

    def __init__(
        self,
        *,
        enabled: bool = not UI_SOUND_MUTED_BY_DEFAULT,
        volume: float = 0.35,
        sound_path: Path | None = None,
        parent: Any = None,
    ) -> None:
        self._enabled: bool = bool(enabled)
        self._volume: float = max(0.0, min(1.0, float(volume)))
        self._sound_path: Path | None = sound_path if sound_path is not None else resolve_ui_sound_path()
        self._parent = parent
        self._effect: Any | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def is_muted(self) -> bool:
        return not self._enabled

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def sound_path(self) -> Path | None:
        return self._sound_path

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))
        if self._effect is not None:
            self._effect.setVolume(self._volume)

    def _ensure_effect(self) -> Any | None:
        if self._effect is not None:
            return self._effect
        if self._sound_path is None or not self._sound_path.is_file():
            return None
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtMultimedia import QSoundEffect

            effect = QSoundEffect(self._parent)
            effect.setSource(QUrl.fromLocalFile(str(self._sound_path)))
            effect.setVolume(self._volume)
            self._effect = effect
            return effect
        except (ImportError, RuntimeError, OSError):
            _LOG.debug("QtMultimedia QSoundEffect unavailable; UI sound remains silent", exc_info=True)
            return None

    def play_mode_switch(self) -> bool:
        """Play the subtle CC0 click if explicitly unmuted; returns True when triggered."""
        if not self._enabled:
            return False
        effect = self._ensure_effect()
        if effect is None:
            return False
        try:
            effect.play()
            return True
        except RuntimeError:
            return False

    def close(self) -> None:
        if self._effect is not None:
            try:
                self._effect.stop()
                self._effect.deleteLater()
            except RuntimeError:
                _LOG.debug("Ignoring QSoundEffect teardown error", exc_info=True)
            self._effect = None


__all__ = [
    "DEFAULT_CLICK_SOUND_REL",
    "UiSoundPlayer",
    "resolve_ui_sound_path",
]
