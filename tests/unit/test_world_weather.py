"""Headless WB3D weather state, packet and transition regressions."""

from __future__ import annotations

from copy import deepcopy
from itertools import product
from math import inf, nan, sqrt

import pytest
from tests.harness import ScenarioHarness

from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_tables import default_environment_state
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.infrastructure.world_environments import WORLDS, apply_world, restore_world, world_environment
from wubaiji.infrastructure.world_weather import AUTO_WEATHER, WEATHERS, weather_blend, weather_state

pytestmark = pytest.mark.unit


def test_weather_choices_own_only_reversible_fields() -> None:
    assert [item.key for item in WEATHERS] == ["clear", "clouds", "rain", "mist", "snow", "sky"]
    assert WEATHERS[-1] is AUTO_WEATHER
    base = default_environment_state()
    base.update(atmosphere_enabled=False, clouds_enabled=False, rain_enabled=False, wetness=0.27, rain_mm_h=3.0)
    base["art"].update(weather=False, aerial=False, cloud_coverage_bias=-0.19, cloud_altitude_km=1.89)
    original = deepcopy(base)
    snapshot = weather_state("baseline", base)
    assert set(snapshot) == {
        "art",
        "atmosphere_enabled",
        "clouds_enabled",
        "cloud_cover",
        "rain_enabled",
        "rain_mm_h",
        "snow_density",
        "wetness",
        "fog_extinction",
    }
    assert set(snapshot["art"]) == {
        "weather",
        "aerial",
        "aerial_distance_m",
        "cloud_altitude_km",
        "cloud_coverage_bias",
    }
    for key in ("rain", "snow", "clear", "clouds", "mist", "baseline"):
        look = weather_state(key, snapshot)
        assert look == weather_state(key, base)
        assert look.keys() == snapshot.keys()
        assert look["art"].keys() == snapshot["art"].keys()
        look["art"]["cloud_altitude_km"] = 4.0
    assert base == original
    assert snapshot == weather_state("baseline", original)
    with pytest.raises(ValueError, match="Unknown weather"):
        weather_state("unrecognized", base)


@pytest.mark.parametrize("world", WORLDS, ids=lambda world: world.key)
def test_weather_uses_map_atmosphere_and_preserves_document(world) -> None:
    with ScenarioHarness(load_builtins=False) as harness:
        document = harness.ctx.session.document
        host = harness.render3d
        apply_world(host, world.key)
        base = weather_state("baseline", host.environment_state)
        assert base == weather_state("baseline", world_environment(world.key))
        rain = weather_state("rain", base)
        snow = weather_state("snow", base)
        mist = weather_state("mist", base)
        assert rain["rain_mm_h"] > 0 == rain["snow_density"]
        assert snow["snow_density"] > 0 == snow["rain_mm_h"]
        assert mist["fog_extinction"] > rain["fog_extinction"]
        assert mist["art"]["aerial_distance_m"] < base["art"]["aerial_distance_m"]
        assert rain["art"]["cloud_altitude_km"] < base["art"]["cloud_altitude_km"]
        for state in (rain, snow, mist, base):
            host.set_environment_state(instant=False, **state)
        assert weather_state("baseline", host.environment_state) == base
        assert harness.ctx.session.document is document
        assert not host.submitted_commands_fb


def test_weather_handles_partial_maps_and_native_limits() -> None:
    assert weather_state("baseline", {}) == weather_state("baseline", default_environment_state())
    for k, alt, distance in (("clear", 4.0, 20000.0), ("mist", 0.6, 300.0)):
        state = weather_state(k, {"art": {"cloud_altitude_km": alt, "aerial_distance_m": distance}})
        assert state["art"]["cloud_altitude_km"] == alt
        assert state["art"]["aerial_distance_m"] == distance


def test_weather_blend_is_bounded_interruptible_and_preserves_particle_budget() -> None:
    base = world_environment("tide")
    states = [weather_state(k, base) for k in ("baseline", *(item.key for item in WEATHERS))]
    for start, end in product(states, repeat=2):
        assert weather_blend(start, end, -0.1) == start
        assert weather_blend(start, end, 1.1) == end
        for step in range(1, 30):
            sample = weather_blend(start, end, step / 30)
            assert 0.0 <= sample["wetness"] <= 1.0
            assert 0.0 <= sample["cloud_cover"] <= 1.0
            assert 300.0 <= sample["art"]["aerial_distance_m"] <= 20000.0
            assert sqrt(sample["rain_mm_h"] / 40.0) + sample["snow_density"] <= 0.55
            assert weather_blend(sample, states[0], 0.0) == sample
    for progress in (nan, inf, -inf):
        with pytest.raises(ValueError, match="finite"):
            weather_blend(states[0], states[1], progress)


def test_rain_builds_after_clouds_and_stops_before_drying() -> None:
    clear = weather_state("clear", {})
    rain = weather_state("rain", {})
    front = weather_blend(clear, rain, 0.19)
    assert front["rain_mm_h"] == 0
    assert front["cloud_cover"] > clear["cloud_cover"]
    retreat = weather_blend(rain, clear, 0.81)
    assert retreat["rain_mm_h"] == 0
    assert retreat["wetness"] > 0
    muted = {**rain, "rain_enabled": False}
    assert weather_blend(muted, clear, 0.2)["rain_mm_h"] == 0
    assert weather_blend(clear, muted, 1.0) == muted


def test_only_environment_packets_and_clean_map_exit() -> None:
    packets: list[bytes] = []

    class Recorder:
        def submit_command_fb(self, fb: bytes) -> None:
            packets.append(fb)

        def close(self) -> None:
            return None

    host = Dx12Render3DHost(bridge=Recorder(), headless=True)
    try:
        host.set_environment_state(
            wind_xz=(3.0, -1.0),
            wind_enabled=True,
            gust_amplitude=0.7,
            hdr_preview=False,
            wetness=0.23,
            rain_enabled=False,
            art={"weather": False},
        )
        original = host.environment_state
        old = apply_world(host, "tide")
        base = weather_state("baseline", host.environment_state)
        packets.clear()
        for key in ("rain", "snow", "baseline"):
            host.set_environment_state(instant=False, **weather_state(key, base))
        assert len(packets) == 3
        for packet in packets:
            command = Wb3dWireCodec.decode_envelope(packet)
            assert command.inner_kind == CommandPayloadKind.CMD_SET_ENVIRONMENT
            assert not command.data["mode_transition_instant"]
            assert command.data["wind_xz"] == pytest.approx((3.0, -1.0))
            assert command.data["gust_amplitude"] == pytest.approx(0.7)
            assert command.data["wind_enabled"]
            assert not command.data["hdr_preview"]
        apply_world(host, "aurora")
        assert host.environment_state["wetness"] == original["wetness"]
        restore_world(host, old)
        assert host.environment_state == original
    finally:
        host.close()
