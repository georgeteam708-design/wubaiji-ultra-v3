"""Bake the original stage cues offline with `python -m tools.generate_world_sounds`.

The score combines inharmonic glass, resonating drops, filtered spray and low impacts.
All synthesis, spatialisation and gain staging happen here, never on the UI thread.
"""

from __future__ import annotations

import argparse
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from scipy import signal

from tools._world_sound_flight import flight

_RATE = 44_100
_ROOT = Path(__file__).resolve().parents[1] / "assets" / "ui_mode_audio" / "Wubaiji"
_TAU = 2 * np.pi
type Samples = NDArray[np.float64]


@dataclass(frozen=True)
class _Cue:
    key: str
    ms: int
    seed: int
    peak: float
    room: float


# A stable seed per gesture keeps edits to one sound independent of every other sound.
_SCORE = (
    _Cue("hover", 104, 704, 0.091, 0.15),
    _Cue("select", 154, 827, 0.158, 0.19),
    _Cue("place", 236, 911, 0.232, 0.19),
    _Cue("brush", 186, 620, 0.121, 0.12),
    _Cue("cancel", 212, 465, 0.141, 0.16),
    _Cue("map", 410, 728, 0.182, 0.28),
    _Cue("enter", 640, 618, 0.226, 0.31),
    _Cue("zoom", 510, 308, 0.187, 0.23),
    _Cue("launch", 1240, 107, 0.248, 0.29),
)


def _filter(x: Samples, low: float, high: float) -> Samples:
    sections = signal.butter(2, (low, high), btype="bandpass", fs=_RATE, output="sos")
    return np.asarray(signal.sosfilt(sections, x, axis=0), dtype=np.float64)


def _env(x: Samples, rise: float, decay: float) -> Samples:
    """A continuous attack and exponential release. Parameters are in seconds."""
    return -np.expm1(-x / rise) * np.exp(-x / decay)


@dataclass
class _Gesture:
    t: Samples
    rng: np.random.Generator

    def _age(self, delay_ms: float) -> Samples:
        return np.maximum(self.t - delay_ms / 1000, 0.0)

    def glass(self, delay_ms: float, hz: float, ring_ms: float) -> Samples:
        """Paired rim modes, with shorter lives for the higher bending modes."""
        x = self._age(delay_ms)
        modes = np.zeros_like(x)
        for ratio, weight in ((1, 0.71), (1.006, 0.34), (2.64, 0.29), (4.83, 0.14), (7.15, 0.048)):
            wavelet = np.sin(_TAU * hz * ratio * x + self.rng.uniform(-1.1, 1.1))
            modes += weight * wavelet * _env(x, 0.0013 / np.sqrt(ratio), ring_ms * 0.001 / ratio**0.74)
        return modes

    def drop(self, delay_ms: float, hz: float, life_ms: float) -> Samples:
        """A short rising bubble resonance with a softer, displaced satellite."""
        x = self._age(delay_ms)
        life = life_ms * 0.001
        # Integrate a rising, saturating frequency so the phase has no discontinuity.
        cycles = hz * (1.2 * x + 0.42 * life * np.expm1(-x / life))
        core = np.sin(_TAU * cycles) + 0.18 * np.sin(2.13 * _TAU * cycles)
        satellite = self._age(delay_ms + 0.43 * life_ms)
        rim = np.sin(_TAU * 1.52 * hz * satellite)
        return core * _env(x, 0.00072, life) + 0.32 * rim * _env(satellite, 0.0006, 0.55 * life)

    def air(self, delay_ms: float, low: float, high: float, rise_ms: float, decay_ms: float) -> Samples:
        x = self._age(delay_ms)
        wind = _filter(self.rng.standard_normal(x.size), low, high)
        return wind / np.std(wind) * _env(x, 0.001 * rise_ms, 0.001 * decay_ms)

    def impact(self, delay_ms: float, root: float, life_ms: float) -> Samples:
        x = self._age(delay_ms)
        phase = _TAU * root * (x - 0.018 * np.expm1(-x / 0.009))
        body = np.sin(phase) + 0.35 * np.sin(phase * 1.993) + 0.14 * np.sin(phase * 3.04)
        return _env(x, 0.002, life_ms * 0.001) * body

    def hover(self) -> Samples:
        mist = 0.21 * self.air(0, 1450, 5800, 2.2, 13)
        return mist + 0.64 * self.drop(1, 1040, 9) + 0.32 * self.glass(4, 880, 22)

    def select(self) -> Samples:
        rim = self.glass(0, 739.99, 37) + 0.39 * self.glass(13, 1108.73, 32)
        wet = 0.53 * self.drop(2, 512, 16) + 0.16 * self.air(0, 950, 6800, 0.4, 7)
        return rim + wet + 0.52 * self.impact(0, 220, 19)

    def place(self) -> Samples:
        foot = 1.12 * self.impact(0, 110, 51) + 0.62 * self.impact(3, 146.83, 39)
        seal = 0.54 * self.glass(9, 587.33, 50) + 0.33 * self.drop(25, 825, 21)
        return foot + seal + 0.24 * self.air(0, 360, 5300, 0.5, 12) + 0.11 * self.air(12, 1200, 3700, 4, 31)

    def brush(self) -> Samples:
        # Staggered grain clusters suggest a damp brush moving over a surface.
        swish = self.air(0, 320, 1260, 8, 44) + 0.52 * self.air(10, 1300, 4300, 17, 39)
        for delay in self.rng.uniform(3, 89, 18):
            grain = self.air(float(delay), 1850, 6900, 0.32, 1.9)
            swish += grain * self.rng.uniform(0.08, 0.32)
        return swish + 0.49 * self.drop(1, 351, 12) + 0.28 * self.drop(48, 529, 10)

    def cancel(self) -> Samples:
        fold = self.glass(0, 493.88, 19) + 0.82 * self.glass(43, 329.63, 29)
        return fold + 0.87 * self.impact(44, 146.83, 31) + 0.37 * self.air(1, 410, 2400, 17, 38)

    def map(self) -> Samples:
        arc = self.glass(1, 369.99, 83) + 0.68 * self.glass(49, 554.37, 80)
        arc += 0.41 * self.glass(93, 659.26, 73) + 0.56 * self.drop(6, 677, 23)
        spray = 0.19 * self.air(0, 510, 3300, 15, 59) + 0.09 * self.air(51, 2200, 7400, 33, 58)
        return arc + spray + 0.74 * self.impact(0, 110, 64)


def _room_response() -> Samples:
    """A fixed pair of virtual receivers, shared across all gestures."""
    t = np.arange(round(0.31 * _RATE)) / _RATE
    rng = np.random.default_rng(1729)
    tail = _filter(rng.standard_normal((t.size, 2)), 290, 4700)
    tail *= (_env(np.maximum(t - 0.014, 0), 0.013, 0.049))[:, None]
    tail *= 0.68 / np.linalg.norm(tail, axis=0)
    for left_ms, right_ms, gain in ((5.6, 7.9, 0.64), (12.8, 10.3, 0.51), (18.3, 22.4, -0.33), (31.7, 28.1, 0.22)):
        tail[round(left_ms * _RATE / 1000), 0] += gain
        tail[round(right_ms * _RATE / 1000), 1] += gain
    return tail


def _render(cue: _Cue, room: Samples) -> Samples:
    t = np.arange(round(cue.ms * _RATE / 1000)) / _RATE
    rng = np.random.default_rng(cue.seed)
    voice = _Gesture(t, rng)
    notes = {
        "hover": voice.hover,
        "select": voice.select,
        "place": voice.place,
        "brush": voice.brush,
        "cancel": voice.cancel,
        "map": voice.map,
    }
    dry = notes[cue.key]() if cue.key in notes else flight(cue.key, t, rng)
    # Keep the bass in the centre. Send only upper partials to the early reflections.
    source = _filter(dry, 215, 7100)
    wet = signal.fftconvolve(source[:, None], room, axes=0)[: t.size]
    stereo = _filter(dry[:, None] + cue.room * wet, 34, 14_000)
    # Smooth transients slightly before setting peak levels. Correct DC inside the fades.
    stereo = np.tanh(stereo * (0.99 / np.max(np.abs(stereo))))
    attack = np.clip(t / 0.0016, 0, 1)
    release = np.clip((t[-1] - t) / min(0.075, t[-1] * 0.23), 0, 1)
    window = np.sin(np.pi * 0.5 * attack * release) ** 2
    stereo -= np.average(stereo, weights=window, axis=0)
    stereo *= window[:, None]
    return stereo * (cue.peak / np.max(np.abs(stereo)))


def generate(output: Path) -> None:
    """Write nine stereo PCM files. No samples or playback devices are required."""
    output.mkdir(parents=True, exist_ok=True)
    room = _room_response()
    for cue in _SCORE:
        stereo = _render(cue, room)
        frames = np.rint(stereo * 32768).astype("<i2")
        with wave.open(str(output / f"{cue.key}.wav"), "wb") as stream:
            stream.setparams((2, 2, _RATE, 0, "NONE", "not compressed"))
            stream.writeframes(frames.tobytes())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=_ROOT, help="Directory for the original Wubaiji effects")
    generate(parser.parse_args().output)


if __name__ == "__main__":
    main()
