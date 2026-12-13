"""Reversible WB3D weather overlays. The caller owns the clock and the map snapshot."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite, sqrt
from typing import Any, Final

from wubaiji.infrastructure._wb3d_wire_tables import clamp_finite, default_environment_state
from wubaiji.infrastructure.world_weather_cycle import DAY_SECONDS, WeatherClock, blend_sun, ease, solar_exposure


@dataclass(frozen=True, slots=True)
class WeatherChoice:
    key: str
    name: str


@dataclass(frozen=True, slots=True)
class Weather(WeatherChoice):
    cover: float
    altitude_scale: float
    distance_scale: float
    extinction: float
    wetness: float
    rain_mm_h: float = 0.0
    snow_density: float = 0.0


# Menu keys also select an existing stage emblem.
AUTO_WEATHER: Final = WeatherChoice("sky", "自动")
WEATHERS: Final = (
    Weather("clear", "晴日", 0.055, 1.18, 1.65, 0.0, 0.0),
    Weather("clouds", "流云", 0.59, 1.0, 0.95, 0.00018, 0.0),
    Weather("rain", "阵雨", 0.81, 0.75, 0.49, 0.00065, 0.76, rain_mm_h=12.0),
    Weather("mist", "薄雾", 0.49, 0.85, 0.17, 0.0105, 0.23),
    Weather("snow", "飞雪", 0.70, 0.80, 0.52, 0.00125, 0.09, snow_density=0.52),
    AUTO_WEATHER,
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
_SUN: Final = ("solar_hour", "day_length_seconds", "sunlight_scale")
_SKY: Final = ("sky", "stars")


def weather_state(
    key: str, baseline: dict[str, Any], *, daylight: bool = False, elapsed_s: float = 0.0
) -> dict[str, Any]:
    """Include solar controls only while previewing or releasing an automatic day."""
    if key == AUTO_WEATHER.key:
        return weather_cycle(baseline, elapsed_s)
    defaults = default_environment_state()
    state = {k: baseline.get(k, defaults[k]) for k in _FIELDS}
    art = baseline.get("art", {})
    state["art"] = {k: art.get(k, defaults["art"][k]) for k in _ART}
    if daylight:
        state.update({k: baseline.get(k, defaults[k]) for k in _SUN})
        state["art"].update({k: art.get(k, defaults["art"][k]) for k in _SKY})
    if key == "baseline":
        return state
    preset = next((item for item in WEATHERS if item.key == key), None)
    if not isinstance(preset, Weather):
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


def _visible_sun(state: dict[str, Any], position_s: float) -> dict[str, Any]:
    """Match sample_workspace_look when a project already runs its own day."""
    length = state.get("day_length_seconds", 0.0)
    if length <= 0.0:
        return state
    hour = (state["solar_hour"] + 24.0 * (position_s % length) / length) % 24.0
    return {**state, "solar_hour": hour, "day_length_seconds": 0.0}


@dataclass(frozen=True, slots=True)
class WeatherTransition:
    baseline: dict[str, Any]
    start: dict[str, Any]
    target: dict[str, Any]
    clock: WeatherClock

    @classmethod
    def begin(
        cls, key: str, environment: dict[str, Any], snapshot: dict[str, Any] | None, position_s: float
    ) -> WeatherTransition:
        automatic = key == AUTO_WEATHER.key
        daylight = automatic or (snapshot is not None and "solar_hour" in snapshot)
        current = weather_state("baseline", environment, daylight=daylight)
        baseline = snapshot or current
        if automatic and "solar_hour" not in baseline:
            # A fixed preview did not own the sun. Capture it only when first needed.
            baseline = {**current, **baseline, "art": {**current["art"], **baseline["art"]}}
        start = _visible_sun(current, position_s)
        if automatic:
            target = {**baseline, "solar_hour": start["solar_hour"], "day_length_seconds": 0.0}
        else:
            target = weather_state(key, baseline, daylight=daylight)
        clock = WeatherClock.begin(start, _visible_sun(target, position_s), automatic=automatic)
        return cls(baseline, start, target, clock)


def weather_blend(
    start: dict[str, Any], target: dict[str, Any], progress: float, *, position_s: float = 0.0
) -> dict[str, Any]:
    """Sample two weather_state results on an existing refresh callback. No accumulated deltas."""
    if not isfinite(progress):
        raise ValueError("Expected finite weather progress")
    if progress <= 0.0 or progress >= 1.0:
        end = start if progress <= 0.0 else target
        return weather_state("baseline", end, daylight="solar_hour" in end)
    t = ease(progress)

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
    if "solar_hour" in start and "solar_hour" in target:
        result["solar_hour"], result["sunlight_scale"] = blend_sun(start, _visible_sun(target, position_s), t)
        # Enabling a fractional native day length would spin the sun during the fade.
        result["day_length_seconds"] = 0.0
        look.update(sample(a, b, _SKY))
    # Let clouds gather before precipitation starts and keep surfaces wet after it stops.
    # The WB3D particle counts scale with sqrt(rain rate) and linearly with snow.
    rain_a = sqrt(start["rain_mm_h"]) if start["rain_enabled"] else 0.0
    rain_b = sqrt(target["rain_mm_h"]) if target["rain_enabled"] else 0.0
    snow_a, snow_b = start["snow_density"], target["snow_density"]
    wet_a = bool(rain_a or snow_a)
    wet_b = bool(rain_b or snow_b)
    phase = t
    if wet_a != wet_b:
        phase = ease((progress - (0.20 if wet_b else 0.0)) / 0.80)
        surface = ease((progress - 0.25) / 0.75)
        result["wetness"] = start["wetness"] + (target["wetness"] - start["wetness"]) * surface
    result["rain_mm_h"] = (rain_a + (rain_b - rain_a) * phase) ** 2
    result["snow_density"] = snow_a + (snow_b - snow_a) * phase
    return result


# Local solar hour, fixed preset, residual wetness after the shower. WB3D fades
# visible cloud at night, so the rain front passes entirely in daylight.
type _Key = tuple[float, str, float | None]
_DAY: Final[tuple[_Key, ...]] = (
    (0.0, "clear", None),
    (3.9, "clear", None),
    (5.65, "mist", None),
    (7.5, "clouds", None),
    (10.0, "clear", None),
    (12.0, "clear", None),
    (13.0, "clouds", None),
    (14.4, "rain", None),
    (15.75, "clouds", 0.61),
    (17.4, "clear", 0.25),
    (19.5, "clear", None),
    (24.0, "clear", None),
)
_HOURS: Final = tuple(key[0] for key in _DAY)


def _at_key(key: _Key, baseline: dict[str, Any]) -> dict[str, Any]:
    _, preset, residual = key
    state = weather_state(preset, baseline)
    if residual is not None:
        state["wetness"] = residual
    if preset == "mist":
        # A full fixed fog bank would obscure the sunrise for most of dawn.
        state["fog_extinction"] *= 0.22
    return state


def weather_cycle(baseline: dict[str, Any], elapsed_s: float, *, day_seconds: float = DAY_SECONDS) -> dict[str, Any]:
    """Return one absolute preview patch. The map's local hour is the clock origin."""
    if not isfinite(elapsed_s) or not isfinite(day_seconds) or day_seconds <= 0.0:
        raise ValueError("Expected finite weather time and a positive finite day length")
    # The host stores parameters before wire normalization. Match its fallback
    # values even when a partial or non-finite snapshot reaches the sampler.
    defaults = default_environment_state()
    origin = clamp_finite(baseline.get("solar_hour"), 0.0, 24.0, defaults["solar_hour"])
    gain = clamp_finite(baseline.get("sunlight_scale"), 0.0, 6.4, defaults["sunlight_scale"])
    hour = (origin + 24.0 * ((elapsed_s % day_seconds) / day_seconds)) % 24.0
    index = bisect_right(_HOURS, hour)
    left, right = _DAY[index - 1], _DAY[index]
    state = _at_key(left, baseline)
    if left[1:] != right[1:]:
        phase = (hour - left[0]) / (right[0] - left[0])
        state = weather_blend(state, _at_key(right, baseline), phase)

    # WB3D switches fog models at exactly zero. Retain a light veil on clear
    # days and a fraction of each map's ambient haze throughout the cycle.
    haze = clamp_finite(baseline.get("fog_extinction"), 0.0, 0.003, defaults["fog_extinction"])
    cover = clamp_finite(baseline.get("cloud_cover"), 0.0, 1.0, defaults["cloud_cover"])
    state["fog_extinction"] += 0.00004 + 0.2 * haze
    state["cloud_cover"] += 0.14 * (cover - 0.35)
    # One clock drives the renderer's sun, sky, stars and water. A nonzero
    # day_length_seconds would add WB3D's independent scene time a second time.
    state.update(solar_hour=hour, day_length_seconds=0.0, sunlight_scale=solar_exposure(hour, gain))
    state["art"].update(sky=True, stars=True)
    return state
