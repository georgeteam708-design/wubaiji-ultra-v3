"""No QApplication, audio output or QSoundEffect device. Fake the multimedia module before every request."""

from __future__ import annotations

import hashlib
import struct
import sys
import wave
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from wubaiji.ui.shell import sound_fx

pytestmark = pytest.mark.unit

_KENNEY_GAPS_MS = (("enter", 500), ("select", 70), ("place", 100), ("cancel", 120), ("map", 250))
_WORLD_CUES = ("hover", "select", "place", "brush", "cancel", "map", "enter", "zoom", "launch")


class _SilentEffect:
    class Status(Enum):
        Loading = 0
        Ready = 1
        Error = 2

    initial_status = Status.Ready

    def __init__(self, parent: object) -> None:
        self.parent = parent
        self.level = -1.0
        self.file = Path()
        self.plays = 0
        self.stops = 0
        self.deletes = 0
        self.state = self.initial_status
        self.playing = False
        self.pending = False

    def setVolume(self, level: float) -> None:  # noqa: N802
        self.level = level

    def setSource(self, source: Any) -> None:  # noqa: N802
        assert 0.0 < self.level <= 1.0
        self.file = Path(source.toLocalFile())
        assert self.file.is_file()

    def status(self) -> Status:
        return self.state

    def isPlaying(self) -> bool:  # noqa: N802
        return self.playing

    def play(self) -> None:
        assert not self.playing
        assert not self.pending
        self.plays += 1
        self.pending = self.state == self.Status.Loading
        self.playing = not self.pending

    def finish_loading(self) -> None:
        self.state = self.Status.Ready
        self.playing = self.pending
        self.pending = False

    def stop(self) -> None:
        self.stops += 1
        self.playing = self.pending = False

    def deleteLater(self) -> None:  # noqa: N802
        self.deletes += 1


@pytest.fixture
def effects(monkeypatch: pytest.MonkeyPatch) -> list[_SilentEffect]:
    created: list[_SilentEffect] = []

    def make(parent: object) -> _SilentEffect:
        effect = _SilentEffect(parent)
        created.append(effect)
        return effect

    module = ModuleType("PySide6.QtMultimedia")
    monkeypatch.setattr(module, "QSoundEffect", make, raising=False)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return created


def test_kenney_archive_is_short_attenuated_and_matches_bundled_cc0_notice() -> None:
    click = sound_fx.resolve_ui_sound_path()
    assert click is not None
    assert click.as_posix().endswith("assets/ui_mode_audio/Kenney-Interface-Sounds/click_001.wav")
    directory = click.parent / "world"
    assert "CC0" in (click.parent / "License.txt").read_text("utf8")
    pack_notice = (click.parent / "NOTICE.md").read_text("utf8")
    assert hashlib.sha256(click.with_suffix(".ogg").read_bytes()).hexdigest() in pack_notice
    notice = (directory / "NOTICE.md").read_text("utf8")
    hashes = set()
    for cue, gap_ms in _KENNEY_GAPS_MS:
        path = directory / f"{cue}.wav"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        row = next(line for line in notice.splitlines() if f"`{path.name}`" in line)
        assert digest in row
        hashes.add(digest)
        with wave.open(str(path), "rb") as stream:
            assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, 44100)
            n = stream.getnframes()
            assert 0.02 <= n / 44100 <= 0.300
            assert n / 44100 <= gap_ms / 1000
            assert f"{1000 * n / 44100:.2f}" in row
            samples = struct.unpack(f"<{n}h", stream.readframes(n))
            assert samples[0] == samples[-1] == 0
            assert 1000 <= max(map(abs, samples)) < 5830
            assert max(map(abs, samples[:222])) > 100
    assert len(hashes) == len(_KENNEY_GAPS_MS)


def test_no_autoplay_unknown_paths_or_loads_when_muted(effects: list[_SilentEffect]) -> None:
    player = sound_fx.UiSoundPlayer()
    assert not player.play_world("select")
    assert not player.play_mode_switch()
    player.set_enabled(True)
    for cue in ("", "mode", "hover.wav", "../click_001", "PLACE"):
        assert not player.play_world(cue)
    for level in (0, -1, float("nan"), float("inf")):
        player.set_volume(level)
        assert not player.play_world("enter")
        assert not player.play_mode_switch()
    assert effects == []


@pytest.mark.parametrize("cue", _WORLD_CUES)
def test_hot_path_reuses_the_original_cue_and_covers_its_duration(
    cue: str, effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0
    monkeypatch.setattr(sound_fx, "monotonic_ns", lambda: now)
    owner = object()
    player = sound_fx.UiSoundPlayer(enabled=True, parent=owner)
    assert player.play_world(cue)
    (effect,) = effects
    assert effect.parent is owner
    assert effect.level == 0.35
    assert effect.file == sound_fx.resolve_ui_sound_path(f"assets/ui_mode_audio/Wubaiji/{cue}.wav")
    gap = sound_fx._WORLD_GAPS_MS[cue]
    with wave.open(str(effect.file), "rb") as stream:
        duration_ms = stream.getnframes() * 1000 / stream.getframerate()
        assert duration_ms <= gap < duration_ms + 10
    monkeypatch.setattr(sound_fx, "resolve_ui_sound_path", lambda *_args: pytest.fail("re-read cached asset"))
    effect.playing = False
    now = gap * 1_000_000 - 1
    for _ in range(500):
        assert not player.play_world(cue)
    now += 1
    assert player.play_world(cue)
    assert effects == [effect]
    assert effect.plays == 2
    player.close()


def test_frequent_gestures_reserve_the_third_voice_for_a_click(
    effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sound_fx, "monotonic_ns", lambda: 0)
    player = sound_fx.UiSoundPlayer(enabled=True)
    assert player.play_world("hover")
    assert player.play_world("brush")
    assert not player.play_world("map")
    assert player.play_world("select")
    assert not player.play_mode_switch()
    assert not player.play_world("place")
    assert len(effects) == 3
    effects[0].playing = False
    assert player.play_world("place")
    effects[1].playing = False
    effects[2].playing = False
    assert player.play_world("map")
    assert player.play_mode_switch()
    assert effects[-1].file == sound_fx.resolve_ui_sound_path()
    assert sum(effect.playing for effect in effects) == 3
    player.close()


def test_interleaved_bursts_never_exceed_three_voices_or_reload_a_sample(
    effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0
    monkeypatch.setattr(sound_fx, "monotonic_ns", lambda: now)
    player = sound_fx.UiSoundPlayer(enabled=True)
    assert set(sound_fx._WORLD_GAPS_MS) == set(_WORLD_CUES)
    for i in range(1000):
        now += 9_000_000
        # Simulate irregular completion of different effects, independently of the clock.
        if i % 43 == 0:
            for effect in effects:
                effect.playing = False
        elif i % 7 == 6:
            effects[(i // 7) % len(effects)].playing = False
        if i % 10 == 9:
            player.play_mode_switch()
        else:
            player.play_world(_WORLD_CUES[i % 10])
        assert sum(effect.playing for effect in effects) <= 3
    assert len({effect.file for effect in effects}) == len(effects) == len(_WORLD_CUES) + 1
    assert all(effect.stops == 0 for effect in effects)
    player.close()
    assert all(effect.stops == effect.deletes == 1 for effect in effects)


@pytest.mark.parametrize(("first", "second"), [("hover", "zoom"), ("zoom", "hover")])
def test_orbit_gestures_allow_selection_launch_and_landing_without_cutting_tails(
    first: str, second: str, effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0
    monkeypatch.setattr(sound_fx, "monotonic_ns", lambda: now)
    player = sound_fx.UiSoundPlayer(enabled=True)
    assert player.play_world(first)
    assert not player.play_world(second)
    assert player.play_world("map")
    assert player.play_world("launch")
    assert len(effects) == 3
    # The shortest orbital approach is 430 ms. The 410 ms map tail has finished.
    now = 430_000_000
    effects[1].playing = False
    assert not player.play_world("cancel")
    assert player.play_world("enter")
    assert all(effect.stops == 0 for effect in effects)
    assert sum(effect.playing for effect in effects) == 3
    player.close()


def test_loading_and_long_running_effects_remain_reserved_past_cooldown(
    effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0
    monkeypatch.setattr(sound_fx, "monotonic_ns", lambda: now)
    monkeypatch.setattr(_SilentEffect, "initial_status", _SilentEffect.Status.Loading)
    player = sound_fx.UiSoundPlayer(enabled=True)
    assert player.play_world("launch")
    assert player.play_mode_switch()
    now = 2_000_000_000
    assert not player.play_world("launch")
    assert not player.play_mode_switch()
    assert player.play_world("enter")
    assert not player.play_world("map")
    assert len(effects) == 3
    assert all(effect.pending and not effect.playing for effect in effects)
    for effect in effects:
        effect.finish_loading()
    assert not player.play_world("launch")
    assert not player.play_world("map")
    effects[0].playing = False
    assert player.play_world("launch")
    effects[1].state = _SilentEffect.Status.Error
    assert player.play_world("place")
    effects[2].playing = False
    assert not player.play_world("map")
    effects[3].finish_loading()
    effects[3].playing = False
    assert player.play_world("map")
    assert effects[1].stops == effects[1].deletes == 1
    player.close()
    assert all(not effect.pending and not effect.playing for effect in effects)
    assert all(effect.stops == effect.deletes == 1 for effect in effects)
    player.set_enabled(True)
    assert player.play_world("map")
    assert player.play_mode_switch()
    player.close()


def test_mode_override_volume_mute_and_idempotent_close(effects: list[_SilentEffect]) -> None:
    click = sound_fx.resolve_ui_sound_path()
    assert click is not None
    custom = click.parent / "world" / "place.wav"
    player = sound_fx.UiSoundPlayer(enabled=True, sound_path=custom)
    assert player.play_mode_switch()
    assert player.play_world("cancel")
    assert effects[0].file == custom
    assert effects[1].file.name == "cancel.wav"
    player.set_volume(0.13)
    assert [effect.level for effect in effects] == [0.13, 0.13]
    player.set_enabled(False)
    assert not player.play_world("cancel")
    assert all(effect.stops == effect.deletes == 1 for effect in effects)
    player.set_enabled(True)
    assert len(effects) == 2
    assert player.play_world("cancel")
    player.set_volume(0)
    assert not player.play_world("enter")
    player.set_volume(0.1)
    assert player.play_world("place")
    player.close()
    player.close()
    assert not player.play_mode_switch()
    assert not player.play_world("place")
    assert len(effects) == 4
    assert all(effect.stops == effect.deletes == 1 for effect in effects)


def test_missing_asset_and_backend_stay_silent(effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch) -> None:
    player = sound_fx.UiSoundPlayer(enabled=True)
    with monkeypatch.context() as patch:
        patch.setattr(sound_fx, "resolve_ui_sound_path", lambda *_args: None)
        assert not player.play_world("map")
    assert not player.play_world("map")
    with monkeypatch.context() as patch:
        patch.delitem(sys.modules, "PySide6.QtMultimedia")
        patch.setitem(sys.modules, "PySide6.QtMultimedia", None)
        assert not player.play_world("place")
    assert effects == []
    player.set_enabled(False)
    player.set_enabled(True)
    assert player.play_world("map")
    player.close()


def test_backend_error_does_not_repeat_or_break_the_next_cue(
    effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(*_args: object) -> None:
        raise RuntimeError("device unavailable")

    player = sound_fx.UiSoundPlayer(enabled=True)
    with monkeypatch.context() as patch:
        patch.setattr(_SilentEffect, "setSource", unavailable)
        assert not player.play_world("cancel")
    with monkeypatch.context() as patch:
        patch.setattr(_SilentEffect, "play", unavailable)
        assert not player.play_world("select")
    assert not player.play_world("select")
    assert player.play_mode_switch()
    effects[-1].state = _SilentEffect.Status.Error
    assert not player.play_mode_switch()
    assert player.play_world("place")
    player.close()
    assert len(effects) == 4
    assert all(effect.stops == effect.deletes == 1 for effect in effects)
