"""Construction previews own only the temporary look and the explicit camera reset."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.infrastructure.world_environments import (
    WORLDS,
    apply_world,
    focus_world,
    restore_world,
    world_camera_pose,
    world_environment,
)

pytestmark = pytest.mark.unit


def test_worlds_are_independent_reversible_wb3d_updates() -> None:
    packets: list[bytes] = []

    class Recorder:
        def submit_command_fb(self, fb: bytes) -> None:
            packets.append(fb)

        def close(self) -> None:
            return None

    host = Dx12Render3DHost(bridge=Recorder(), headless=True)
    try:
        host.set_environment_state(
            hdr_preview=False, solar_hour=0, water_y=1.2, cloud_cover=0, night_lamp_only=True, wind_enabled=True
        )
        original = host.environment_state
        packets.clear()
        assert [world.key for world in WORLDS] == ["tide", "cloud", "aurora", "forest", "ember"]
        snapshots = [apply_world(host, world.key) for world in WORLDS]
        assert len(packets) == len(WORLDS)
        for world, packet in zip(WORLDS, packets, strict=True):
            command = Wb3dWireCodec.decode_envelope(packet)
            assert command.inner_kind == CommandPayloadKind.CMD_SET_ENVIRONMENT
            assert command.token == "main"
            assert command.data["mode_transition_instant"]
            assert command.data["visual_mode"] == world.mode
            assert command.data["solar_hour"] == pytest.approx(world.hour)
            assert command.data["day_length_seconds"] == 0
            assert command.data["art"]["aurora"] is (world.key == "aurora")
            assert command.data["art"]["stars"] is (world.key in ("aurora", "ember"))
            assert command.data["fog_extinction"] == pytest.approx(world.fog_extinction)
            assert not command.data["lighting_policy"]["night_lamp_only"]
            assert command.data["wind_enabled"]
            assert command.data["water_y"] == pytest.approx(1.2)
            assert not command.data["hdr_preview"]
        assert snapshots[0]["solar_hour"] == snapshots[0]["cloud_cover"] == 0
        assert not host.environment_state["art"]["aurora"]
        host.set_environment_state(water_y=3.25)
        restore_world(host, snapshots[0])
        assert host.environment_state == {**original, "water_y": 3.25}
    finally:
        host.close()


def test_world_choice_is_independent_of_the_show_and_camera_navigation() -> None:
    with ScenarioHarness(load_builtins=False) as harness:
        host = harness.render3d
        original = harness.ctx.session.document
        with pytest.raises(ValueError, match="Unknown world"):
            apply_world(host, "unknown")
        assert not host.environment_updates
        apply_world(host, "aurora")
        apply_world(host, "cloud")
        assert host.visual_mode == Visual3DMode.FANTASY_AAA
        assert all(world.mode is Visual3DMode.FANTASY_AAA for world in WORLDS)
        assert not host.environment_state["art"]["aurora"]
        assert not host.submitted_commands_fb
        focus_world(host, token="construction")
        (packet,) = host.submitted_commands_fb
        command = Wb3dWireCodec.decode_envelope(packet)
        assert command.inner_kind == CommandPayloadKind.CMD_SET_CAMERA
        assert command.token == "construction"
        assert not command.data["frame_all"]
        assert not command.data["set_lock_to_view"]
        assert command.data["pose"]["target"] == (0.0, 0.0, 0.0)
        assert command.data["pose"]["pitch"] > 0
        for field, expected in world_camera_pose().items():
            assert command.data["pose"][field] == pytest.approx(expected)
        focus_world(host, construction=True)
        overhead = Wb3dWireCodec.decode_envelope(host.submitted_commands_fb[-1])
        assert overhead.data["pose"]["pitch"] > 0.5
        assert overhead.data["pose"]["distance"] < world_camera_pose()["distance"]
        assert harness.ctx.session.document is original


def test_world_parameters_are_fresh_for_each_viewport() -> None:
    world_environment("tide")["art"]["aurora"] = True
    assert not world_environment("tide")["art"]["aurora"]
