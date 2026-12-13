"""Bound the automatic day, including native lighting and precipitation handoffs."""

from __future__ import annotations

from copy import deepcopy
from itertools import pairwise
from math import inf, nan, pi, sin, sqrt

import pytest

from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.world_environments import WORLDS, World, world_environment
from wubaiji.infrastructure.world_weather import (
    AUTO_WEATHER,
    WeatherTransition,
    weather_blend,
    weather_cycle,
    weather_state,
)
from wubaiji.infrastructure.world_weather_cycle import DAY_SECONDS, WeatherClock, ease

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.key)
def test_day_warms_drizzles_and_drains_on_the_same_clock(world: World) -> None:
    base = world_environment(world.key)
    snapshot = deepcopy(base)
    mist, noon, front, shower, after, sunset, night = [
        weather_cycle(base, (hour - world.hour) % 24, day_seconds=24)
        for hour in (5.65, 12.0, 13.0, 14.4, 15.75, 17.68, 22.0)
    ]
    assert mist["fog_extinction"] > front["fog_extinction"] > noon["fog_extinction"] > 0
    assert noon["cloud_cover"] < front["cloud_cover"] < shower["cloud_cover"]
    assert front["rain_mm_h"] == 0
    assert shower["rain_mm_h"] == pytest.approx(12)
    assert after["rain_mm_h"] == sunset["rain_mm_h"] == 0
    assert shower["wetness"] > after["wetness"] > 0.5 > sunset["wetness"] > night["wetness"] == 0
    assert night["art"]["stars"]
    assert night["art"]["sky"]
    assert 0 < noon["sunlight_scale"] < 1.5 < night["sunlight_scale"]
    assert base == snapshot


def test_automatic_patch_preserves_map_identity_in_a_single_wb3d_packet() -> None:
    signatures = set()
    for world in WORLDS:
        base = world_environment(world.key)
        patch = weather_state(AUTO_WEATHER.key, base, elapsed_s=(12 - world.hour) % 24 * DAY_SECONDS / 24)
        assert set(patch) == weather_state("baseline", base).keys() | {
            "solar_hour",
            "day_length_seconds",
            "sunlight_scale",
        }
        assert set(patch["art"]) == weather_state("baseline", base)["art"].keys() | {"sky", "stars"}
        combined = {**base, **patch, "art": {**base["art"], **patch["art"]}}
        cmd = Wb3dWireCodec.decode_envelope(Wb3dWireCodec.encode_cmd_set_environment(**combined))
        assert cmd.inner_kind == CommandPayloadKind.CMD_SET_ENVIRONMENT
        data = cmd.data
        assert data["solar_hour"] == pytest.approx(12)
        assert data["day_length_seconds"] == 0
        assert data["water_body_color"] == pytest.approx(world.water)
        assert data["azimuth_radians"] == pytest.approx(world.azimuth)
        assert data["reflection_enabled"]
        assert data["art"]["aurora"] == world.aurora
        signatures.add((data["sunlight_scale"], data["cloud_cover"], data["art"]["aerial_distance_m"]))
    assert len(signatures) == len(WORLDS)


def test_running_clock_slows_at_twilight_and_closes_without_a_seam() -> None:
    baseline = weather_state("baseline", world_environment("tide"), daylight=True)
    clock = WeatherClock.begin(baseline, baseline, automatic=True)
    states = [weather_cycle(baseline, 0.0)]
    for step in range(1, int(DAY_SECONDS * 10) + 1):
        if clock.advance(step / 10, playing=True, paused=False):
            states.append(weather_state(AUTO_WEATHER.key, baseline, elapsed_s=clock.elapsed_s))
    assert len(states) <= DAY_SECONDS * 2 + 7
    hours = 0.0
    for old, new in pairwise(states):
        hour = old["solar_hour"]
        delta = (new["solar_hour"] - hour) % 24
        assert 0 < delta <= 0.075
        if 5.35 < hour < 6.05 or 17.95 < hour < 18.65:
            assert delta < 0.016
        hours += delta
        assert abs(new["cloud_cover"] - old["cloud_cover"]) < 0.065
        assert abs(new["wetness"] - old["wetness"]) < 0.09
        assert sqrt(new["rain_mm_h"] / 40.0) + new["snow_density"] <= 0.55
    assert hours == pytest.approx(24.0, abs=0.075)
    assert weather_cycle(baseline, DAY_SECONDS) == states[0]


def test_interrupt_crosses_midnight_without_a_second_native_day() -> None:
    day = weather_state("baseline", {"solar_hour": 23.8, "day_length_seconds": 450.0}, daylight=True)
    night = weather_cycle(day, DAY_SECONDS / 60)
    assert night["solar_hour"] == pytest.approx(0.2)
    for start, target in ((night, day), (day, night)):
        for step in range(1, 30):
            sample = weather_blend(start, target, step / 30)
            assert sample["day_length_seconds"] == 0
            assert abs((sample["solar_hour"] + 12) % 24 - 12) <= 0.2
        assert weather_blend(start, target, 1.0) == target


def test_existing_project_clock_hands_over_its_visible_sun_then_resumes() -> None:
    project = {"solar_hour": 23.0, "day_length_seconds": 720.0}
    auto = WeatherTransition.begin(AUTO_WEATHER.key, project, None, 90.0)
    assert auto.baseline["solar_hour"] == 23.0
    assert auto.start["solar_hour"] == auto.target["solar_hour"] == 2.0
    assert auto.start["day_length_seconds"] == auto.target["day_length_seconds"] == 0
    visible = weather_cycle(auto.target, 75)
    back = WeatherTransition.begin("baseline", visible, auto.baseline, 120.0)
    last = weather_blend(back.start, back.target, 0.9999, position_s=123.0)
    assert last["solar_hour"] == pytest.approx(3.1)
    assert last["day_length_seconds"] == 0
    assert weather_blend(back.start, back.target, 1.0, position_s=123.0) == auto.baseline


@pytest.mark.parametrize(("key", "hour"), [("aurora", 9.7), ("cloud", 2.0), ("ember", 7.1)])
def test_fixed_return_never_borrows_night_gain_at_noon(key: str, hour: float) -> None:
    # Native sample_workspace_look fades in stars between these solar elevations.
    def night(solar_hour: float) -> float:
        return 1 - ease((sin((solar_hour - 6) * pi / 12) + 0.2) / 0.16)

    base = world_environment(key)
    start = weather_cycle(base, (hour - base["solar_hour"]) % 24, day_seconds=24)
    target = weather_state("clear", base, daylight=True)
    clock = WeatherClock.begin(start, target, automatic=False)
    previous = start
    for tick in range(1, 80):
        assert clock.advance(tick * 0.1, playing=True, paused=False)
        state = weather_blend(start, target, clock.progress)
        solar = state["solar_hour"]
        if 6.1 < solar < 17.9:
            assert state["sunlight_scale"] < 1.85
        assert abs(night(solar) - night(previous["solar_hour"])) < 0.16
        previous = state
        if clock.progress == 1.0:
            break
    assert previous == target
    stalled = WeatherClock.begin(start, target, automatic=False)
    assert stalled.advance(90.0, playing=False, paused=False)
    assert stalled.progress < 0.1


@pytest.mark.parametrize(("elapsed", "period"), [(nan, 10), (inf, 10), (1, nan), (1, inf), (1, -1), (1, 0)])
def test_invalid_weather_time_is_rejected(elapsed: float, period: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        weather_cycle({}, elapsed, day_seconds=period)
