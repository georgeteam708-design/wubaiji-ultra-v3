"""Validate isolated placement outlines against the native CmdSetSceneAssets wire fields."""

from __future__ import annotations

import json
import math

import pytest
from tests.unit.test_scene_snapshot import payload

from wubaiji.infrastructure.world_ghost import WorldGhost
from wubaiji.ports.fakes import FakeClock, FakeRender3DHost

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("kind", ["projector", "waterscreen_arc", "wall"])
def test_latest_pointer_only_and_no_scene_replacement(kind: str) -> None:
    host = FakeRender3DHost()
    clock = FakeClock()
    ghost = WorldGhost(host, clock=clock.monotonic_s)
    ghost.queue(kind, 21.5, 9)
    assert ghost.flush() == 0
    for x in range(1, 34):
        clock.advance(0.001)
        ghost.queue(kind, x, 60.25)
        assert ghost.flush() > 0
    clock.advance(0.001)
    assert ghost.flush() == 0
    ghost.queue(kind, 100, 40)
    ghost.clear()
    ghost.clear()
    clock.advance(1)
    assert ghost.flush() == 0
    bodies = [payload(raw) for raw in host.submitted_commands_fb]
    assert [item.u8(5) for item in bodies] == [1, 2, 2, 3]
    assert bodies[1].vec2f(7) == (21.5, 9)
    assert bodies[2].vec2f(7) == (33, 60.25)
    for item in bodies:
        assert not item.bool(1)
        assert not item.bool(3)
        assert item.string(4) == ""
    commands = [json.loads(item.string(6)) for item in bodies]
    assert commands[0]["component_kind"] == kind
    assert commands[0]["token"]
    assert len({cmd["token"] for cmd in commands}) == 1

    ghost.queue(kind, 0, 0)
    ghost.flush()
    assert json.loads(payload(host.submitted_commands_fb[-2]).string(6))["token"] != commands[0]["token"]


def test_reject_wrong_placeholder_and_clear_stale_hit() -> None:
    host = FakeRender3DHost()
    ghost = WorldGhost(host)
    for component in ("scene_model", "fixture:custom", "fill", "other"):
        ghost.queue(component, 10, 12)
        ghost.flush()
    assert not host.submitted_commands_fb
    ghost.queue("wall", 10, 12)
    ghost.flush()
    ghost.queue("wall", math.nan, 12)
    assert [payload(raw).u8(5) for raw in host.submitted_commands_fb] == [1, 2, 3]


def test_closed_renderer_does_not_break_component_placement() -> None:
    class ClosedHost(FakeRender3DHost):
        def submit_command_fb(self, fb_bytes: bytes) -> None:
            raise RuntimeError("closed")

    ghost = WorldGhost(ClosedHost())
    ghost.queue("wall", 10, 12)
    assert ghost.flush() == 0
    ghost.clear()
