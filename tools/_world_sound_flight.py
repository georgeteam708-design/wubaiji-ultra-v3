"""Original offline stage-entry sounds. Return dry mono layers for the shared mastering pass."""

from __future__ import annotations

from math import tau
from typing import Final

import numpy as np
from numpy.random import Generator
from numpy.typing import NDArray

type Samples = NDArray[np.float64]

_RATE: Final = 44_100
_D4: Final = 440.0 * 2 ** (-7 / 12)


def _rise(x: Samples) -> Samples:
    u = np.clip(x, 0.0, 1.0)
    return u * u * (3 - 2 * u)


def _swell(t: Samples, start: float, peak: float, end: float) -> Samples:
    return _rise((t - start) / (peak - start)) * _rise((end - t) / (end - peak))


def _air(t: Samples, rng: Generator, centre: float, spread: float) -> Samples:
    """Random-phase turbulence with a smooth spectral skirt and a low-frequency rolloff."""
    f = np.fft.rfftfreq(t.size, 1 / _RATE)
    band = np.exp(-0.5 * ((f - centre) / spread) ** 2) * f / np.hypot(f, centre * 0.6)
    real, imag = rng.standard_normal((2, f.size))
    noise = np.fft.irfft((real + 1j * imag) * band, n=t.size)
    return noise / max(1e-12, float(noise.std()))


def _glass(t: Samples, degree: int, start: float, decay: float) -> Samples:
    """A gently split fundamental, octave and two shorter, inharmonic rim modes."""
    age = np.maximum(0.0, t - start)
    phase = tau * _D4 * 2 ** (degree / 12) * (age - 0.00012 * np.expm1(-age / 0.018))
    ring = np.exp(-age / decay)
    body = 0.71 * np.sin(phase) + 0.29 * np.sin(1.0036 * phase)
    rim = 0.21 * np.sin(2.007 * phase) + ring * (0.12 * np.sin(2.71 * phase) + 0.04 * np.sin(4.09 * phase))
    return _rise(age / 0.006) * ring * (body + ring * rim)


def _drop(t: Samples, degree: int, start: float) -> Samples:
    """A brief bubble chirp, bending upward into the chord as it dies away."""
    age = np.maximum(0.0, t - start)
    phase = tau * _D4 * 2 ** (degree / 12) * (age + 0.0038 * np.expm1(-age / 0.013))
    return _rise(age / 0.0025) * np.exp(-age / 0.021) * (np.sin(phase) + 0.13 * np.sin(2.03 * phase))


def _enter(t: Samples, rng: Generator) -> Samples:
    # Open D6/9 voicing. Let the third emerge after the lower fifth.
    chord = 0.19 * _glass(t, 0, 0.0, 0.138) + 0.14 * _glass(t, 7, 0.015, 0.132)
    chord += 0.088 * _glass(t, 16, 0.042, 0.116) + 0.062 * _glass(t, 9, 0.081, 0.106)
    chord += 0.091 * _glass(t, 14, 0.113, 0.122)
    mist = 0.027 * _air(t, rng, 790, 390) * _swell(t, 0.004, 0.096, 0.39)
    mist += 0.017 * _air(t, rng, 1820, 660) * _swell(t, 0.05, 0.176, 0.56)
    spray = 0.058 * _drop(t, 19, 0.138) + 0.039 * _drop(t, 21, 0.188) + 0.024 * _drop(t, 26, 0.253)
    return chord + mist + spray


def _zoom(t: Samples, rng: Generator) -> Samples:
    # Crossfade the formants into the 200 ms camera glide. No steady oscillator.
    pull = 0.068 * _air(t, rng, 180, 90) * _swell(t, 0.0, 0.085, 0.31)
    pull += 0.078 * _air(t, rng, 455, 205) * _swell(t, 0.016, 0.142, 0.336)
    pull += 0.046 * _air(t, rng, 1090, 430) * _swell(t, 0.06, 0.177, 0.297)
    veil = 0.026 * _air(t, rng, 1690, 605) * _swell(t, 0.106, 0.197, 0.45)
    veil += 0.035 * _air(t, rng, _D4, 39) * _swell(t, 0.105, 0.222, 0.509)
    return pull + veil


def _launch(t: Samples, rng: Generator) -> Samples:
    # A2 settles to D2. Retain the harmonics on speakers with little bass extension.
    phase = tau * (_D4 / 4 * t - (110 - _D4 / 4) * 0.115 * np.expm1(-t / 0.115))
    motor = 0.148 * np.sin(phase) + 0.071 * np.sin(2 * phase) + 0.041 * np.sin(3 * phase)
    motor += 0.069 * _air(t, rng, 119, 49)
    motor *= _swell(t, 0, 0.078, 0.814)
    # Orbit travel can finish as early as 430 ms. Thin the midrange before the entry chord.
    wake = 0.062 * _air(t, rng, 346, 167) * _swell(t, 0, 0.173, 0.656)
    wake += 0.042 * _air(t, rng, 1150, 508) * _swell(t, 0.045, 0.265, 0.49)
    wake += 0.025 * _air(t, rng, 724, 432) * _swell(t, 0.235, 0.41, 1.233)
    wake += 0.019 * _air(t, rng, 1860, 610) * _swell(t, 0.358, 0.536, 1.091)
    spray = 0.093 * _drop(t, 14, 0.328) + 0.069 * _drop(t, 19, 0.381)
    spray += 0.041 * _drop(t, 9, 0.568) + 0.032 * _drop(t, 16, 0.791) + 0.023 * _drop(t, 21, 0.927)
    return motor + wake + spray


def flight(cue: str, t: Samples, rng: Generator) -> Samples:
    """Render one complete 44.1 kHz take from elapsed seconds and the caller's random stream."""
    if t.ndim != 1:
        raise ValueError("Expected a one-dimensional time axis")
    if cue not in ("enter", "zoom", "launch"):
        raise ValueError(f"Unknown flight cue: {cue!r}")
    if not t.size:
        return np.empty(0, dtype=np.float64)
    if cue == "enter":
        return _enter(t, rng)
    if cue == "zoom":
        return _zoom(t, rng)
    return _launch(t, rng)
