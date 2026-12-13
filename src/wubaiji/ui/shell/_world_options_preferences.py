"""Local game preferences. Preview changes never touch the settings store or project."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.infrastructure.world_quality import WorldQuality
from wubaiji.ports.services import ISettingsStore
from wubaiji.ui.theme.motion import set_reduced_motion
from wubaiji.ui.theme.tokens import UI_SOUND_MUTED_BY_DEFAULT

_LOG = logging.getLogger(__name__)
_SOUND: Final = "ui_mode_transition_sound"  # Also read by the workbench and its settings dialog.
_OPTIONS: Final = "world_options"
_MISSING: Final = object()
_STORE_ERRORS: Final = (OSError, ValueError, TypeError, KeyError, RuntimeError)


@dataclass(frozen=True, slots=True)
class WorldPreferences:
    """None delegates motion to accessibility settings and graphics to the current map."""

    sound: bool = not UI_SOUND_MUTED_BY_DEFAULT
    volume: int = 35
    reduced_motion: bool | None = None
    quality: WorldQuality | None = None
    music_volume: int = 24


def _settings(window: Any) -> ISettingsStore | None:
    return getattr(window.ctx, "settings", None)


def _percent(value: object, fallback: int) -> int:
    return value if type(value) is int and 0 <= value <= 100 else fallback


def _legacy_muted(store: ISettingsStore, sound: object) -> bool:
    # AppSettingsStore.get() also returns False for the implicit default. Once a legacy
    # file explicitly contains False, honor it even if an old version wrote all defaults.
    fields = getattr(getattr(store, "settings", None), "model_fields_set", None)
    return sound is False and (fields is None or _SOUND in fields)


def load_preferences(window: Any) -> WorldPreferences:
    """Read the shared, in-memory settings on entry, including changes from the toolbar."""
    defaults = WorldPreferences()
    store = _settings(window)
    if store is None:
        return defaults
    sound = store.get(_SOUND)
    data = store.get(_OPTIONS)
    if not isinstance(data, Mapping):
        data = {}
    fallback = 0 if _legacy_muted(store, sound) else defaults.music_volume
    motion = data.get("reduced_motion")
    return WorldPreferences(
        sound=sound if isinstance(sound, bool) else defaults.sound,
        volume=_percent(data.get("volume"), defaults.volume),
        music_volume=_percent(data.get("music_volume"), fallback),
        reduced_motion=motion if isinstance(motion, bool) else None,
        quality=WorldQuality.from_dict(data.get("quality")),
    )


def initialize_music_volume(window: Any, prefs: WorldPreferences) -> None:
    """Remember the first-run result before the normal shutdown flush serializes all defaults."""
    store = _settings(window)
    if store is None or not hasattr(getattr(store, "settings", None), "model_fields_set"):
        return
    try:
        options = store.get(_OPTIONS)
        if not isinstance(options, Mapping):
            options = {}
        if "music_volume" not in options:
            store.set(_OPTIONS, {**options, "music_volume": prefs.music_volume})
    except _STORE_ERRORS:
        _LOG.warning("Could not initialize the game music preference", exc_info=True)


def _apply_level(player: Any, percent: int) -> None:
    set_volume = getattr(player, "set_volume", None)
    level = percent / 100.0
    if callable(set_volume) and getattr(player, "volume", None) != level:
        set_volume(level)


def apply_preferences(window: Any, prefs: WorldPreferences) -> None:
    """Update the menu player, UI cues and motion without changing project or system audio."""
    player = getattr(window, "sound_player", None)
    _apply_level(player, prefs.volume)
    set_enabled = getattr(player, "set_enabled", None)
    if callable(set_enabled) and getattr(player, "enabled", None) != prefs.sound:
        set_enabled(prefs.sound)
    _apply_level(getattr(getattr(window, "world", None), "music", None), prefs.music_volume)
    set_reduced_motion(prefs.reduced_motion)


def save_preferences(window: Any, prefs: WorldPreferences) -> bool:
    """Flush once on explicit confirmation. Restore memory on errors before shutdown can flush again."""
    store = _settings(window)
    if store is None:
        return False
    options = {
        "volume": prefs.volume,
        "music_volume": prefs.music_volume,
        "reduced_motion": prefs.reduced_motion,
        "quality": prefs.quality.to_dict() if prefs.quality is not None else None,
    }
    previous: dict[str, Any] = {}
    try:
        for key, requested in ((_SOUND, prefs.sound), (_OPTIONS, options)):
            old = store.get(key, _MISSING)
            value = {**old, **options} if key == _OPTIONS and isinstance(old, Mapping) else requested
            # Python compares False == 0, but a boolean is invalid as a saved volume.
            invalid_volume = isinstance(old, Mapping) and any(
                type(old.get(field)) is not int for field in ("volume", "music_volume")
            )
            if old != value or invalid_volume:
                store.set(key, value)
                previous[key] = old
        if previous:
            store.flush()
    except _STORE_ERRORS:
        _LOG.warning("Unable to save game preferences", exc_info=True)
        for key, old in previous.items():
            try:
                if old is _MISSING:
                    store.delete(key)
                else:
                    store.set(key, old)
            except _STORE_ERRORS:
                _LOG.error("Unable to restore setting %s", key, exc_info=True)
        return False
    return True
