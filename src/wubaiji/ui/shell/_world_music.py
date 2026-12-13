"""Stream the menu score on a private output. Never touch project audio, transport or capture."""

from __future__ import annotations

import logging
import math
import random
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QIODevice, QObject

from wubaiji.ui.theme.motion import shared_motion_clock

from .sound_fx import resolve_ui_sound_path

if TYPE_CHECKING:
    from PySide6.QtMultimedia import QAudioSink
    from soundfile import SoundFile

_LOG = logging.getLogger(__name__)
_MUSIC = ("hymn", "sleep", "unraveling")


class _Playlist:
    """Keep one shuffle bag across menu visits. A broken track cannot stall the audio pull."""

    def __init__(self, paths: tuple[Path, ...], rng: random.Random | None = None) -> None:
        self._paths = list(dict.fromkeys(paths))
        self._rng = rng or random.Random()
        self._bag: list[Path] = []
        self._last: Path | None = None

    def take(self) -> Path:
        if not self._paths:
            raise ValueError("No playable menu music")
        if not self._bag:
            self._bag = self._paths.copy()
            self._rng.shuffle(self._bag)
            if len(self._bag) > 1 and self._bag[-1] == self._last:
                i = self._rng.randrange(len(self._bag) - 1)
                self._bag[i], self._bag[-1] = self._bag[-1], self._bag[i]
        self._last = self._bag.pop()
        return self._last

    def discard(self, path: Path) -> None:
        self._paths.remove(path)


class _MenuLoop(QIODevice):
    """Read bounded chunks from one decoder. Advance at EOF even inside an audio buffer."""

    rate = 48000
    channels = 2

    def __init__(self, queue: _Playlist, parent: QObject) -> None:
        super().__init__()
        self._queue = queue
        self._tail = b""
        self._failed = False
        self._track = self._next()
        self.open(QIODevice.OpenModeFlag.ReadOnly | QIODevice.OpenModeFlag.Unbuffered)
        # Only a fully initialized stream should become a child of the long-lived player.
        self.setParent(parent)

    @property
    def failed(self) -> bool:
        return self._failed

    def _next(self) -> SoundFile:
        import soundfile as sf

        while True:
            path = self._queue.take()
            try:
                track = sf.SoundFile(str(path))
                if (track.channels, track.samplerate) == (self.channels, self.rate) and len(track) >= self.rate:
                    return track
                track.close()
            except (RuntimeError, ValueError, OSError):
                _LOG.warning("Cannot read menu score %s", path.name, exc_info=True)
            self._queue.discard(path)

    def isSequential(self) -> bool:  # noqa: N802
        return True

    def bytesAvailable(self) -> int:  # noqa: N802
        return 0 if self._failed or not self.isOpen() else self.channels * self.rate // 2

    def readData(self, maxlen: int) -> bytes:  # noqa: N802
        size = min(maxlen, self.bytesAvailable())
        if size <= 0:
            return b""
        stride = self.channels * 2
        data = self._tail
        try:
            # Tracks last at least a second, each pull spans at most a quarter second.
            for _ in range(2):
                if len(data) >= size:
                    break
                frames = (size - len(data) + stride - 1) // stride
                data += bytes(self._track.buffer_read(frames, dtype="int16"))
                if len(data) < size:
                    self._track.close()
                    self._track = self._next()
        except (RuntimeError, ValueError, OSError):
            self._failed = True
            _LOG.warning("Menu score decoding failed", exc_info=True)
            return b""
        self._tail = data[size:]
        return data[:size]

    def close(self) -> None:
        super().close()
        self._track.close()


class WorldMusic(QObject):
    """Opt in from the desktop entry point only. No audio in headless jobs or panel sandboxes."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.volume = 0.0
        self._enabled = False
        self._queue: _Playlist | None = None
        self._active = False
        self._failed_visit = False
        self._sink: QAudioSink | None = None
        self._source: _MenuLoop | None = None
        self._level = 0.0
        self._target = 0.0
        self._token: int | None = None

    def enable(self) -> None:
        self._enabled = True

    def set_volume(self, value: float) -> None:
        self.volume = max(0.0, min(1.0, value)) if math.isfinite(value) else 0.0
        if self._active:
            self._fade(self.volume)

    def sync(self, *, menu: bool, idle: bool, foreground: bool) -> None:
        if not self._enabled:
            return
        if not idle or not foreground:
            self.stop()
            return
        if self._source is not None and self._source.failed:
            # The pull callback only marks failure. Tear down the sink here on its owning thread.
            self.stop()
            self._failed_visit = menu
        if not menu:
            self._failed_visit = False
        if self._active != menu:
            self._active = menu
            self._fade(self.volume if menu else 0.0)

    def _begin(self) -> bool:
        try:
            if self._queue is None:
                paths = tuple(
                    path
                    for name in _MUSIC
                    if (path := resolve_ui_sound_path(f"assets/ui_mode_audio/Ambient/{name}.ogg")) is not None
                )
                if not paths:
                    return False
                self._queue = _Playlist(paths)
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

            device = QMediaDevices.defaultAudioOutput()
            if device.isNull():
                return False
            self._source = _MenuLoop(self._queue, self)
            fmt = QAudioFormat()
            fmt.setChannelCount(self._source.channels)
            fmt.setSampleRate(self._source.rate)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(fmt):
                self._release()
                return False
            self._sink = QAudioSink(device, fmt, self)
            self._sink.setBufferSize(fmt.bytesForDuration(250000))
            self._sink.setVolume(0.0)
            self._sink.start(self._source)
            return True
        except (ImportError, OSError, RuntimeError, ValueError):
            _LOG.warning("Cannot start menu score", exc_info=True)
            self._release()
            return False

    def _fade(self, target: float) -> None:
        if self._failed_visit or target == self._target:
            return
        if self._sink is None:
            if target == 0:
                return
            if not self._begin():
                self._failed_visit = True
                return
        self._target = target
        if self._token is None:
            self._token = shared_motion_clock().register(self._advance)

    def _advance(self, dt: float) -> None:
        if self._sink is None:
            return
        tau = 0.32 if self._level < self._target else 0.085
        self._level += (self._target - self._level) * -math.expm1(-dt / tau)
        if abs(self._level - self._target) < 0.001:
            self._level = self._target
            self._cancel()
        self._sink.setVolume(self._level)
        if self._level == 0:
            self._release()

    def _cancel(self) -> None:
        if self._token is not None:
            shared_motion_clock().unregister(self._token)
            self._token = None

    def _release(self) -> None:
        if self._sink is not None:
            self._sink.reset()
            self._sink.deleteLater()
            self._sink = None
        if self._source is not None:
            self._source.close()
            self._source.deleteLater()
            self._source = None

    def stop(self) -> None:
        self._active = False
        self._failed_visit = False
        self._cancel()
        self._level = self._target = 0.0
        self._release()
