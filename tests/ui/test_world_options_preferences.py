"""Local game options, with an inert player and no QApplication, viewport or device."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.harness import ScenarioHarness

from wubaiji.infrastructure.config.settings import AppSettingsStore
from wubaiji.infrastructure.world_quality import WorldQuality
from wubaiji.ports.fakes import FakeSettingsStore
from wubaiji.ui.shell._world_options_preferences import (
    WorldPreferences,
    apply_preferences,
    initialize_music_volume,
    load_preferences,
    save_preferences,
)
from wubaiji.ui.shell.sound_fx import UiSoundPlayer
from wubaiji.ui.theme.motion import is_reduced_motion, set_reduced_motion

pytestmark = pytest.mark.unit


def test_preview_and_cancel_restore_player_and_system_motion_without_writing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WUBAIJI_REDUCED_MOTION", "1")
    with ScenarioHarness(load_builtins=False) as harness:
        player = UiSoundPlayer()
        window = SimpleNamespace(ctx=harness.ctx, sound_player=player)
        source = harness.ctx.session.document
        baseline = load_preferences(window)
        assert baseline == WorldPreferences()
        assert (baseline.sound, baseline.volume / 100) == (player.enabled, player.volume)
        try:
            apply_preferences(window, WorldPreferences(sound=True, volume=0, reduced_motion=False))
            assert player.enabled
            assert player.is_muted
            assert player.volume == 0
            assert not is_reduced_motion()
            apply_preferences(window, WorldPreferences(sound=True, volume=77, reduced_motion=True))
            assert not player.is_muted
            assert player.volume == 0.77
            assert is_reduced_motion()
            assert load_preferences(window) == baseline
            apply_preferences(window, baseline)
            assert not player.enabled
            assert player.volume == 0.35
            assert is_reduced_motion()
            monkeypatch.setenv("WUBAIJI_REDUCED_MOTION", "0")
            assert not is_reduced_motion()
        finally:
            set_reduced_motion(None)
        assert not harness.settings.flush_count
        assert harness.ctx.session.document is source
        assert not harness.ctx.session.is_dirty
        assert not harness.sent_dmx_frames()


def test_local_store_round_trip_shares_workbench_switch_and_preserves_explicit_zero(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    store = AppSettingsStore(path)
    store.set("unrelated", {"name": "湖心"})
    store.set("ui_mode_transition_sound", True)
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    assert load_preferences(window) == WorldPreferences(sound=True)
    assert not path.exists()
    saved = WorldPreferences(volume=0, reduced_motion=False, quality=WorldQuality(bloom=False, shadows=False))
    assert save_preferences(window, saved)
    reloaded = AppSettingsStore(path)
    window.ctx.settings = reloaded
    assert load_preferences(window) == saved
    assert reloaded.get("ui_mode_transition_sound") is False
    assert reloaded.get("unrelated") == {"name": "湖心"}
    reloaded.set("ui_mode_transition_sound", True)
    assert load_preferences(window) == replace(saved, sound=True)
    assert save_preferences(window, WorldPreferences())
    reloaded.reload()
    assert load_preferences(window) == WorldPreferences()


def test_confirm_audio_alone_never_forces_a_map_preset_or_changes_the_project() -> None:
    with ScenarioHarness(load_builtins=False) as harness:
        window = SimpleNamespace(ctx=harness.ctx)
        source = harness.ctx.session.document
        prefs = WorldPreferences(sound=True, volume=100)
        assert save_preferences(window, prefs)
        assert harness.settings.flush_count == 1
        assert load_preferences(window) == prefs
        assert harness.ctx.session.document is source
        assert not harness.ctx.session.is_dirty
        assert not harness.sent_dmx_frames()


@pytest.mark.parametrize("invalid", [-1, 101, 1.5, "80", True, None])
def test_bad_values_are_isolated_and_never_enable_sound_or_override_the_map(invalid: object) -> None:
    data = {"volume": invalid, "quality": {"unknown": 3}, "reduced_motion": True}
    store = FakeSettingsStore({"ui_mode_transition_sound": "false", "world_options": data})
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    assert load_preferences(window) == WorldPreferences(reduced_motion=True)
    store.set("world_options", ["malformed"])
    store.set("ui_mode_transition_sound", True)
    assert load_preferences(window) == WorldPreferences(sound=True)
    assert not store.flush_count


class _ReadOnlyStore(FakeSettingsStore):
    def flush(self) -> None:
        raise PermissionError("Read-only store")


def test_failed_flush_cannot_leak_unsaved_changes_into_the_next_shutdown() -> None:
    store = _ReadOnlyStore({"ui_mode_transition_sound": True})
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    assert not save_preferences(window, WorldPreferences(volume=33, reduced_motion=True))
    assert store.all_keys() == ("ui_mode_transition_sound",)
    assert load_preferences(window) == WorldPreferences(sound=True)
    store.set("world_options", {"volume": 15})
    assert not save_preferences(window, WorldPreferences())
    assert store.get("world_options") == {"volume": 15}
    assert store.get("ui_mode_transition_sound") is True


def test_music_distinguishes_missing_pydantic_default_from_explicit_legacy_mute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WUBAIJI_UI_MODE_TRANSITION_SOUND", raising=False)
    path = tmp_path / "settings.json"
    store = AppSettingsStore(path)
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    assert store.get("ui_mode_transition_sound") is False
    assert "ui_mode_transition_sound" not in store.settings.model_fields_set
    assert load_preferences(window).music_volume == 24
    assert not path.exists()
    path.write_text('{"ui_mode_transition_sound": false}', encoding="utf-8")
    store.reload()
    assert "ui_mode_transition_sound" in store.settings.model_fields_set
    prefs = load_preferences(window)
    assert prefs.music_volume == 0
    assert store.get("world_options") is None
    assert save_preferences(window, prefs)
    store.reload()
    assert store.get("world_options")["music_volume"] == 0
    store.set("ui_mode_transition_sound", True)
    assert load_preferences(window).music_volume == 0
    assert save_preferences(window, WorldPreferences(music_volume=68))
    store.reload()
    assert store.get("ui_mode_transition_sound") is False
    assert load_preferences(window).music_volume == 68


@pytest.mark.parametrize(("sound", "level"), [(False, 0), (True, 24)])
def test_confirming_legacy_music_once_decouples_future_workbench_changes(sound: bool, level: int) -> None:
    store = FakeSettingsStore({"ui_mode_transition_sound": sound})
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    prefs = load_preferences(window)
    assert prefs.music_volume == level
    assert save_preferences(window, prefs)
    assert store.get("world_options")["music_volume"] == level
    assert save_preferences(window, prefs)
    assert store.flush_count == 1
    store.set("ui_mode_transition_sound", not sound)
    assert load_preferences(window).music_volume == level


def test_music_preview_cancel_and_restore_use_only_the_optional_world_music_player() -> None:
    levels: list[float] = []
    store = FakeSettingsStore()
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store), world=SimpleNamespace())
    initial = load_preferences(window)
    assert initial.music_volume == 24
    apply_preferences(window, initial)
    window.world.music = SimpleNamespace()
    apply_preferences(window, initial)
    window.world.music = SimpleNamespace(set_volume=levels.append)
    apply_preferences(window, replace(initial, music_volume=0))
    apply_preferences(window, initial)
    assert levels == [0.0, 0.24]
    assert not store.all_keys()
    assert save_preferences(window, replace(initial, music_volume=100))
    apply_preferences(window, load_preferences(window))
    assert levels == [0.0, 0.24, 1.0]
    window.ctx.settings = None
    assert not save_preferences(window, initial)


@pytest.mark.parametrize("invalid", [-1, 101, 0.5, "12", True, None])
def test_invalid_music_level_cannot_unmute_a_legacy_installation(invalid: object) -> None:
    data = {"music_volume": invalid}
    store = FakeSettingsStore({"ui_mode_transition_sound": False, "world_options": data})
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    assert load_preferences(window).music_volume == 0
    store.delete("ui_mode_transition_sound")
    assert load_preferences(window).music_volume == 24


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        (None, 24),
        ('{"ui_mode_transition_sound":false}', 0),
        ('{"ui_mode_transition_sound":true}', 24),
        ('{"ui_mode_transition_sound":false,"extra":{"world_options":{"music_volume":75}}}', 75),
    ],
)
def test_music_startup_migration_survives_normal_shutdown_without_startup_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: str | None, expected: int
) -> None:
    monkeypatch.delenv("WUBAIJI_UI_MODE_TRANSITION_SOUND", raising=False)
    path = tmp_path / "settings.json"
    if legacy is not None:
        path.write_text(legacy, encoding="utf-8")
    store = AppSettingsStore(path)
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    first = load_preferences(window)
    assert first.music_volume == expected
    initialize_music_volume(window, first)
    initialize_music_volume(window, replace(first, music_volume=99))
    assert store.get("world_options")["music_volume"] == expected
    assert (path.read_text(encoding="utf-8") if path.exists() else None) == legacy
    store.set("dock_layouts", {})
    store.flush()
    window.ctx.settings = AppSettingsStore(path)
    assert load_preferences(window) == first


def test_music_startup_preserves_other_local_keys_and_leaves_fake_stores_untouched(tmp_path: Path) -> None:
    store = AppSettingsStore(tmp_path / "settings.json")
    data = {"volume": 0, "reduced_motion": False, "quality": WorldQuality().to_dict(), "extended": "keep"}
    store.set("world_options", data)
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    initialize_music_volume(window, WorldPreferences(music_volume=12))
    assert store.get("world_options") == {**data, "music_volume": 12}
    assert save_preferences(window, replace(load_preferences(window), music_volume=38))
    assert store.get("world_options") == {**data, "music_volume": 38}
    fake = FakeSettingsStore()
    window.ctx.settings = fake
    initialize_music_volume(window, WorldPreferences())
    assert not fake.all_keys()
    assert not fake.flush_count


def test_music_startup_failure_keeps_runtime_preferences(tmp_path: Path) -> None:
    class ReadOnlySettings(AppSettingsStore):
        def set(self, key: str, value: object) -> None:
            raise PermissionError("Read-only settings")

    store = ReadOnlySettings(tmp_path / "settings.json")
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    prefs = load_preferences(window)
    initialize_music_volume(window, prefs)
    assert load_preferences(window) == prefs
    assert store.get("world_options") is None


def test_explicit_zero_repairs_a_boolean_music_level_instead_of_comparing_it_equal() -> None:
    store = FakeSettingsStore()
    window = SimpleNamespace(ctx=SimpleNamespace(settings=store))
    muted = WorldPreferences(sound=True, music_volume=0)
    assert save_preferences(window, muted)
    store.set("world_options", {**store.get("world_options"), "music_volume": False})
    assert load_preferences(window).music_volume == 24
    assert save_preferences(window, muted)
    assert load_preferences(window) == muted
