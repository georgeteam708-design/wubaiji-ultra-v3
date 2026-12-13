"""Time allocation and solar exposure for a reversible WB3D weather preview."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Final

DAY_SECONDS: Final = 240.0


def ease(progress: float) -> float:
    t = min(1.0, max(0.0, progress))
    return t * t * (3.0 - 2.0 * t)


def solar_exposure(hour: float, gain: float) -> float:
    # Night maps use a much larger gain than daylight maps. Compress the upper
    # range at noon, keeping explicit zero and the map's own golden-hour gain.
    noon = gain / (1.0 + 0.68 * max(0.0, gain - 1.0))
    horizon = min(gain, 1.8)
    night = gain + (6.4 - gain) * 0.55 * min(gain, 1.0)
    distance = abs(hour - 12.0)
    day = noon + (horizon - noon) * ease((distance - 4.5) / 1.5)
    return day + (night - horizon) * ease((distance - 6.0) / 1.2)


def _preview_hour(hour: float) -> float:
    """Allocate more of a fixed-length day to the two steep WB3D exposure changes."""
    twilight = ease((hour - 5.05) / 1.30) + ease((hour - 17.65) / 1.30)
    return hour * 0.68 + 3.84 * twilight


def _solar_hour(preview: float) -> float:
    # The map is strictly increasing. Invert only for a submitted sample, to well
    # below the native float32 precision, independently of scheduler jitter.
    low, high = 0.0, 24.0
    for _ in range(32):
        mid = (low + high) * 0.5
        if _preview_hour(mid) < preview:
            low = mid
        else:
            high = mid
    return (low + high) * 0.5


def _preview_arc(start: float, end: float) -> float:
    # Choose the direction before stretching twilight. This keeps a short
    # midnight crossing on the same side of the clock when the rate changes.
    turns = (end - start + 12.0) // 24.0
    return _preview_hour(end) - _preview_hour(start) - 24.0 * turns


def blend_sun(start: dict[str, Any], target: dict[str, Any], t: float) -> tuple[float, float]:
    """Return solar hour and gain without dragging a night exposure into daylight."""
    a, b = start["solar_hour"], target["solar_hour"]
    gain_a, gain_b = start["sunlight_scale"], target["sunlight_scale"]
    arc = _preview_arc(a, b)
    if abs(arc) < 0.5:
        # Short entry fades have effectively the same local exposure.
        hour = (a + ((b - a + 12.0) % 24.0 - 12.0) * t) % 24.0
        return hour, gain_a + (gain_b - gain_a) * t
    hour = _solar_hour((_preview_hour(a) + arc * t) % 24.0)
    # Follow the map's exposure curve and taper any artist overrides at the ends.
    gain = solar_exposure(hour, gain_b)
    gain += (gain_a - solar_exposure(a, gain_b)) * (1.0 - ease(t * 3.0))
    gain += (gain_b - solar_exposure(b, gain_b)) * ease(t * 3.0 - 2.0)
    return hour, max(0.0, gain)


@dataclass(slots=True)
class WeatherClock:
    """One local preview clock. Missed UI ticks never enqueue catch-up packets."""

    automatic: bool
    duration_s: float
    _origin: float | None
    _active_s: float = 0.0
    _last_tick: float = 0.0
    _last_sent: float = 0.0

    @classmethod
    def begin(cls, start: dict[str, Any], target: dict[str, Any], *, automatic: bool) -> WeatherClock:
        origin = start.get("solar_hour")
        arc = _preview_arc(origin, target["solar_hour"]) if origin is not None else 0.0
        return cls(automatic, 1.5 + 0.4 * abs(arc), origin)

    def advance(self, age_s: float, *, playing: bool, paused: bool) -> bool:
        """Return true for at most one new environment sample on this tick."""
        delta = age_s - self._last_tick
        if not isfinite(delta) or delta <= 0.0:
            return False
        self._last_tick = age_s
        if paused:
            return False
        # Suspend the solar clock across sleep, scene rebuilds and long UI stalls.
        self._active_s += min(0.25, delta) if self._origin is not None else delta
        # Every CmdSetEnvironment invalidates the temporal history in WB3D.
        # Settle at 5 Hz, or 2 Hz during playback, after the initial short fade.
        # Keep every 10 Hz tick while crossing the horizon on manual return.
        interval = 0.2 if playing and self.automatic else 0.05
        if self._last_sent >= self.duration_s:
            interval = 0.5 if playing else 0.2
        if self._active_s - self._last_sent < interval - 1e-6:
            return False
        self._last_sent = self._active_s
        return True

    @property
    def elapsed_s(self) -> float:
        """Solar time offset for the uniform sampler, in scaled seconds."""
        if not self.automatic or self._origin is None:
            return self._active_s
        phase = (_preview_hour(self._origin) + self._active_s * 24.0 / DAY_SECONDS) % 24.0
        return (_solar_hour(phase) - self._origin) % 24.0 * (DAY_SECONDS / 24.0)

    @property
    def progress(self) -> float:
        return min(1.0, self._active_s / self.duration_s)
