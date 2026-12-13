"""Menu audio streams real bundled Ogg data into a fake sink, never a system output."""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from unittest.mock import Mock

import pytest
import soundfile as sf
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication

from wubaiji.ui.shell import _world_music as score
from wubaiji.ui.shell._world_music import WorldMusic, _MenuLoop, _Playlist

pytestmark = pytest.mark.gui
_TRACKS = tuple(
    Path(__file__).resolve().parents[2] / "assets/ui_mode_audio/Ambient" / (name + ".ogg")
    for name in ("hymn", "sleep", "unraveling")
)


def test_shuffle_bag_uses_each_path_once_and_avoids_repeats_on_refill() -> None:
    orders: set[tuple[Path, ...]] = set()
    for seed in range(16):
        queue = _Playlist((*_TRACKS, _TRACKS[0]), random.Random(seed))
        series = [queue.take() for _ in range(36)]
        assert all(a != b for a, b in pairwise(series))
        for i in range(0, len(series), 3):
            group = tuple(series[i : i + 3])
            assert set(group) == set(_TRACKS)
            orders.add(group)
    assert len(orders) > 1
    solo = _Playlist((_TRACKS[0],))
    assert solo.take() == solo.take() == _TRACKS[0]
    solo.discard(_TRACKS[0])
    with pytest.raises(ValueError, match="No playable"):
        solo.take()


def test_real_ogg_pulls_preserve_pcm_across_odd_byte_boundaries_and_track_changes(gui: QApplication) -> None:
    assert len(_TRACKS) == len(score._MUSIC) == 3
    assert all(track.is_file() for track in _TRACKS)
    expected = _Playlist(_TRACKS, random.Random(17))
    order = [expected.take() for _ in range(4)]
    assert set(order[:3]) == set(_TRACKS)
    loop = _MenuLoop(_Playlist(_TRACKS, random.Random(17)), gui)
    try:
        assert loop.isSequential()
        assert loop.bytesAvailable() == 48_000
        assert loop.readData(0) == b""
        for i, path in enumerate(order[:3]):
            with sf.SoundFile(str(path)) as ref:
                assert (ref.channels, ref.samplerate) == (2, 48_000)
                assert len(ref) >= 48_000
                # The previous pull carried 5 complete frames from this track.
                if i:
                    ref.seek(5)
                parts = [loop.read(n).data() for n in (1, 3, 11, 501, 4_096)]
                assert [len(p) for p in parts] == [1, 3, 11, 501, 4_096]
                assert b"".join(parts) == bytes(ref.buffer_read(1153, dtype="int16"))
                assert loop.readData(20_000_000) == bytes(ref.buffer_read(12_000, dtype="int16"))
                ref.seek(len(ref) - 7)
                loop._track.seek(len(ref) - 7)
                tail = bytes(ref.buffer_read(7, dtype="int16"))
            with sf.SoundFile(str(order[i + 1])) as following:
                head = bytes(following.buffer_read(5, dtype="int16"))
            assert loop.readData(25) + loop.readData(23) == tail + head
        assert loop.isOpen()
    finally:
        loop.close()
        assert loop.bytesAvailable() == 0
        assert loop.readData(20) == b""
        loop.deleteLater()


def test_discard_unreadable_wrong_format_and_short_files(gui: QApplication, tmp_path: Path) -> None:
    missing = tmp_path / "missing.ogg"
    broken = tmp_path / "garbage.ogg"
    broken.write_bytes(b"not an ogg file")
    short = tmp_path / "short.wav"
    wrong_rate = tmp_path / "rate.wav"
    mono = tmp_path / "mono.wav"
    for path, frames, rate, channels in (
        (short, 200, 48000, 2),
        (wrong_rate, 48000, 44100, 2),
        (mono, 48000, 48000, 1),
    ):
        with sf.SoundFile(str(path), mode="w", samplerate=rate, channels=channels, subtype="PCM_16") as track:
            track.buffer_write(bytes(2 * channels * frames), dtype="int16")
    invalid = (missing, broken, short, wrong_rate, mono)
    queue = _Playlist((*invalid, _TRACKS[0]), random.Random(2))
    loop = _MenuLoop(queue, gui)
    try:
        # One pass through the bag removes every unusable entry, regardless of its order.
        loop._track.seek(len(loop._track))
        assert len(loop.readData(40)) == 40
        assert queue._paths == [_TRACKS[0]]
        assert queue.take() == _TRACKS[0]
    finally:
        loop.close()
        loop.deleteLater()
    owner = QObject()
    exhausted = _Playlist(invalid)
    for _ in range(5):
        with pytest.raises(ValueError, match="No playable"):
            _MenuLoop(exhausted, owner)
        assert not owner.children()


def test_decoder_error_stops_pulls_without_retrying_forever(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    loop = _MenuLoop(_Playlist(_TRACKS), gui)
    broken = Mock(side_effect=RuntimeError("read failure"))
    monkeypatch.setattr(loop._track, "buffer_read", broken)
    try:
        assert loop.readData(40) == b""
        assert loop.bytesAvailable() == 0
        assert loop.readData(40) == b""
        broken.assert_called_once()
    finally:
        loop.close()
        loop.deleteLater()


@dataclass
class _Audio:
    score: WorldMusic
    output: Mock
    factory: Mock
    clock: Mock

    def menu(self, opened: bool = True) -> None:
        self.score.sync(menu=opened, idle=True, foreground=True)

    def advance(self, steps: int) -> list[float]:
        levels = []
        for _ in range(steps):
            if self.score._token is None:
                break
            self.clock.register.call_args.args[0](0.04)
            levels.append(self.score._level)
        return levels


@pytest.fixture
def audio(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Audio]:
    from PySide6 import QtMultimedia

    output = Mock()
    output.return_value.isNull.return_value = False
    output.return_value.isFormatSupported.return_value = True
    devices = Mock(defaultAudioOutput=output)
    sink = Mock()
    clock = Mock()
    clock.register.return_value = 4321
    monkeypatch.setattr(QtMultimedia, "QMediaDevices", devices)
    monkeypatch.setattr(QtMultimedia, "QAudioSink", sink)
    monkeypatch.setattr(score, "shared_motion_clock", lambda: clock)
    owner = QObject()
    player = WorldMusic(owner)
    try:
        yield _Audio(player, output, sink, clock)
    finally:
        player.stop()
        owner.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_opt_in_and_reversible_fade_reuse_one_decoder_and_one_clock(audio: _Audio) -> None:
    player = audio.score
    player.set_volume(0.7)
    audio.menu()
    audio.output.assert_not_called()
    player.enable()
    audio.menu()
    audio.menu()
    audio.factory.assert_called_once()
    sink = audio.factory.return_value
    source = player._source
    assert source is not None
    assert source.isOpen()
    sink.start.assert_called_once_with(source)
    sink.setVolume.assert_called_once_with(0.0)
    sink.setBufferSize.assert_called_once_with(48_000)
    up = audio.advance(5)
    assert 0 < up[0] < up[-1] < 0.7
    audio.menu(False)
    down = audio.advance(3)
    assert 0 < down[-1] < down[0] < up[-1]
    audio.menu()
    settled = audio.advance(90)
    assert down[-1] < settled[0] < settled[-1] == 0.7
    assert player._source is source
    assert player._token is None
    audio.factory.assert_called_once()
    audio.clock.register.assert_called_once()
    audio.clock.unregister.assert_called_once_with(4321)
    sink.reset.assert_not_called()
    player.set_volume(1.2)
    assert audio.advance(90)[-1] == 1.0
    audio.menu(False)
    levels = audio.advance(90)
    assert all(a > b for a, b in pairwise(levels))
    assert levels[-1] == 0
    assert not source.isOpen()
    sink.reset.assert_called_once()
    sink.deleteLater.assert_called_once()
    assert player._sink is None
    assert player._source is None
    assert player._token is None
    player.stop()
    sink.reset.assert_called_once()


def test_decode_failure_releases_on_sync_and_retries_only_on_next_visit(
    audio: _Audio, monkeypatch: pytest.MonkeyPatch
) -> None:
    player = audio.score
    player.enable()
    player.set_volume(0.6)
    audio.menu()
    source = player._source
    assert source is not None
    current = source._track.name
    monkeypatch.setattr(source._track, "buffer_read", Mock(side_effect=OSError("damaged stream")))
    assert source.readData(4096) == b""
    assert source.failed
    audio.factory.return_value.reset.assert_not_called()
    for i in range(8):
        audio.menu()
        player.set_volume(i / 10)
    assert player._source is None
    assert player._sink is None
    assert player._token is None
    assert source._track.closed
    audio.factory.assert_called_once()
    audio.factory.return_value.reset.assert_called_once()
    audio.clock.unregister.assert_called_once()
    audio.menu(False)
    audio.menu()
    assert audio.factory.call_count == 2
    assert player._source is not None
    assert player._source._track.name != current
    assert len(player._source.readData(40)) == 40


@pytest.mark.parametrize(("idle", "foreground"), [(False, True), (True, False), (False, False)])
def test_project_playback_or_inactive_window_stops_immediately(audio: _Audio, idle: bool, foreground: bool) -> None:
    player = audio.score
    player.enable()
    player.set_volume(0.6)
    audio.menu()
    audio.advance(3)
    source = player._source
    assert source is not None
    player.sync(menu=True, idle=idle, foreground=foreground)
    assert not source.isOpen()
    assert not player._active
    assert player._level == player._target == 0.0
    assert player._token is None
    audio.clock.unregister.assert_called_once()
    audio.factory.return_value.reset.assert_called_once()
    player.stop()
    audio.factory.return_value.reset.assert_called_once()


@pytest.mark.parametrize("failure", ["missing", "empty", "unsupported", "start"])
def test_unavailable_files_or_output_leave_no_open_decoder(
    audio: _Audio, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    if failure == "missing":
        monkeypatch.setattr(score, "resolve_ui_sound_path", lambda _name: None)
    elif failure == "empty":
        audio.output.return_value.isNull.return_value = True
    elif failure == "unsupported":
        audio.output.return_value.isFormatSupported.return_value = False
    else:
        audio.factory.return_value.start.side_effect = OSError("sink failed")
    player = audio.score
    player.enable()
    player.set_volume(float("nan"))
    assert player.volume == 0
    audio.menu()
    audio.output.assert_not_called()
    player.set_volume(0.4)
    for _ in range(5):
        audio.menu()
    assert player._source is None
    assert player._sink is None
    audio.clock.register.assert_not_called()
    if failure == "start":
        audio.factory.return_value.reset.assert_called_once()
        audio.factory.return_value.deleteLater.assert_called_once()
    else:
        audio.factory.assert_not_called()
    if failure == "missing":
        audio.output.assert_not_called()
    else:
        audio.output.assert_called_once()
