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

_CUES = ("enter", "select", "place", "cancel", "map")


class _SilentEffect:
    class Status(Enum):
        Ready = 1
        Error = 2

    def __init__(self, parent: object) -> None:
        self.parent = parent
        self.level = -1.0
        self.file = Path()
        self.plays = 0
        self.stops = 0
        self.deletes = 0
        self.failed = False

    def setVolume(self, level: float) -> None:  # noqa: N802
        self.level = level

    def setSource(self, source: Any) -> None:  # noqa: N802
        assert 0.0 < self.level <= 1.0
        self.file = Path(source.toLocalFile())
        assert self.file.is_file()

    def status(self) -> Status:
        return self.Status.Error if self.failed else self.Status.Ready

    def play(self) -> None:
        self.plays += 1

    def stop(self) -> None:
        self.stops += 1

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


def test_cues_are_short_attenuated_and_match_bundled_cc0_notice() -> None:
    click = sound_fx.resolve_ui_sound_path()
    assert click is not None
    directory = click.parent / "world"
    assert "CC0" in (click.parent / "License.txt").read_text("utf8")
    notice = (directory / "NOTICE.md").read_text("utf8")
    hashes = set()
    for cue in _CUES:
        path = directory / f"{cue}.wav"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest in notice
        hashes.add(digest)
        with wave.open(str(path), "rb") as stream:
            assert (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()) == (1, 2, 44100)
            n = stream.getnframes()
            assert 0.02 <= n / 44100 <= 0.300
            assert n / 44100 <= sound_fx._WORLD_GAPS_MS[cue] / 1000
            samples = struct.unpack(f"<{n}h", stream.readframes(n))
            assert samples[0] == samples[-1] == 0
            assert 1000 <= max(map(abs, samples)) < 5830
            assert max(map(abs, samples[:222])) > 100
    assert len(hashes) == len(_CUES)


def test_no_autoplay_unknown_paths_or_loads_when_muted(effects: list[_SilentEffect]) -> None:
    player = sound_fx.UiSoundPlayer()
    assert not player.play_world("select")
    assert not player.play_mode_switch()
    player.set_enabled(True)
    for cue in ("", "mode", "hover", "../click_001", "PLACE"):
        assert not player.play_world(cue)
    for level in (0, -1, float("nan"), float("inf")):
        player.set_volume(level)
        assert not player.play_world("enter")
        assert not player.play_mode_switch()
    assert effects == []


def test_hot_path_reuses_each_cue_and_throttles_independently(
    effects: list[_SilentEffect], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0
    monkeypatch.setattr(sound_fx, "monotonic_ns", lambda: now)
    owner = object()
    player = sound_fx.UiSoundPlayer(enabled=True, parent=owner)
    for cue in _CUES:
        assert player.play_world(cue)
        assert not player.play_world(cue)
    assert [effect.file.stem for effect in effects] == list(_CUES)
    assert all(effect.parent is owner for effect in effects)
    assert all(effect.level == 0.35 for effect in effects)
    monkeypatch.setattr(sound_fx, "resolve_ui_sound_path", lambda *_args: pytest.fail("re-read cached asset"))
    now = 69_999_999
    for _ in range(500):
        assert not player.play_world("select")
    now += 1
    assert player.play_world("select")
    assert not player.play_world("place")
    now = 100_000_000
    assert player.play_world("place")
    now = 500_000_000
    for cue in _CUES:
        assert player.play_world(cue)
    assert [effect.plays for effect in effects] == [2, 3, 3, 2, 2]
    player.close()


def test_mode_override_volume_mute_and_idempotent_close(effects: list[_SilentEffect], tmp_path: Path) -> None:
    custom = tmp_path / "自定义.wav"
    custom.touch()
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
    effects[-1].failed = True
    assert not player.play_mode_switch()
    assert player.play_world("place")
    player.close()
    assert len(effects) == 4
    assert all(effect.stops == effect.deletes == 1 for effect in effects)
