"""Reversible WB3D weather overlays. The caller owns the clock and the map snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, sqrt
from typing import Any, Final

from wubaiji.infrastructure._wb3d_wire_tables import default_environment_state


@dataclass(frozen=True, slots=True)
class Weather:
    key: str
    name: str
    cover: float
    altitude_scale: float
    distance_scale: float
    extinction: float
    wetness: float
    rain_mm_h: float = 0.0
    snow_density: float = 0.0


WEATHERS: Final = (
    Weather("clear", "晴日", 0.055, 1.18, 1.65, 0.0, 0.0),
    Weather("clouds", "流云", 0.59, 1.0, 0.95, 0.00018, 0.0),
    Weather("rain", "阵雨", 0.81, 0.75, 0.49, 0.00065, 0.76, rain_mm_h=12.0),
    Weather("mist", "薄雾", 0.49, 0.85, 0.17, 0.0105, 0.23),
    Weather("snow", "飞雪", 0.70, 0.80, 0.52, 0.00125, 0.09, snow_density=0.52),
)
_FIELDS: Final = (
    "atmosphere_enabled",
    "clouds_enabled",
    "cloud_cover",
    "fog_extinction",
    "rain_enabled",
    "rain_mm_h",
    "snow_density",
    "wetness",
)
_ART: Final = ("weather", "aerial", "aerial_distance_m", "cloud_coverage_bias", "cloud_altitude_km")


def weather_state(key: str, baseline: dict[str, Any]) -> dict[str, Any]:
    """Pass host.environment_state captured once after applying the map. Use 'baseline' to undo."""
    defaults = default_environment_state()
    state = {k: baseline.get(k, defaults[k]) for k in _FIELDS}
    art = baseline.get("art", {})
    state["art"] = {k: art.get(k, defaults["art"][k]) for k in _ART}
    if key == "baseline":
        return state
    preset = next((item for item in WEATHERS if item.key == key), None)
    if preset is None:
        raise ValueError(f"Unknown weather: {key!r}")
    state.update(
        atmosphere_enabled=True,
        clouds_enabled=True,
        cloud_cover=preset.cover,
        fog_extinction=preset.extinction,
        rain_enabled=True,
        rain_mm_h=preset.rain_mm_h,
        snow_density=preset.snow_density,
        wetness=preset.wetness,
    )
    look = state["art"]
    look.update(
        weather=True,
        aerial=True,
        cloud_coverage_bias=0.0,
        cloud_altitude_km=max(0.6, min(4.0, look["cloud_altitude_km"] * preset.altitude_scale)),
        aerial_distance_m=max(300.0, min(20000.0, look["aerial_distance_m"] * preset.distance_scale)),
    )
    return state


def _ease(progress: float) -> float:
    t = min(1.0, max(0.0, progress))
    return t * t * (3.0 - 2.0 * t)


def weather_blend(start: dict[str, Any], target: dict[str, Any], progress: float) -> dict[str, Any]:
    """Sample two weather_state results on an existing refresh callback. No accumulated deltas."""
    if not isfinite(progress):
        raise ValueError("Expected finite weather progress")
    if progress <= 0.0 or progress >= 1.0:
        return weather_state("baseline", start if progress <= 0.0 else target)
    t = _ease(progress)

    def mix(a: float, b: float) -> float:
        return a + (b - a) * t

    def sample(a: dict[str, Any], b: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
        return {k: (a[k] or b[k]) if isinstance(a[k], bool) else mix(a[k], b[k]) for k in fields}

    result = sample(start, target, _FIELDS)
    a, b = start["art"], target["art"]
    look = sample(a, b, _ART)
    # WB3D uses inverse distance for aerial extinction.
    look["aerial_distance_m"] = 1.0 / mix(1.0 / a["aerial_distance_m"], 1.0 / b["aerial_distance_m"])
    result["art"] = look
    # Let clouds gather before precipitation starts and keep surfaces wet after it stops.
    # The WB3D particle counts scale with sqrt(rain rate) and linearly with snow.
    rain_a = sqrt(start["rain_mm_h"]) if start["rain_enabled"] else 0.0
    rain_b = sqrt(target["rain_mm_h"]) if target["rain_enabled"] else 0.0
    snow_a, snow_b = start["snow_density"], target["snow_density"]
    wet_a = bool(rain_a or snow_a)
    wet_b = bool(rain_b or snow_b)
    phase = t
    if wet_a != wet_b:
        phase = _ease((progress - (0.20 if wet_b else 0.0)) / 0.80)
        surface = _ease((progress - 0.25) / 0.75)
        result["wetness"] = start["wetness"] + (target["wetness"] - start["wetness"]) * surface
    result["rain_mm_h"] = (rain_a + (rain_b - rain_a) * phase) ** 2
    result["snow_density"] = snow_a + (snow_b - snow_a) * phase
    return result
