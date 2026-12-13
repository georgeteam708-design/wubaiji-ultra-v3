"""Exercise real WB3D command encoding against a stateful, window-free overlay host."""

from __future__ import annotations

import json
import math

import pytest
from tests.unit.test_scene_snapshot import payload

from wubaiji.application.world_layout import layout_points
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_fb import CommandPayloadKind, QueryPayloadKind
from wubaiji.infrastructure.world_ghost import WorldGhost
from wubaiji.infrastructure.world_points import MAX_BATCH, Points
from wubaiji.ports.fakes import FakeClock, FakeRender3DHost

pytestmark = pytest.mark.unit
OVERLAYS = CommandPayloadKind.CMD_SET_SPATIAL_OVERLAYS
ORIGIN: Points = ((0.0, 0.0, 0.0),)


class _Host(FakeRender3DHost):
    def __init__(self) -> None:
        super().__init__()
        self.ghosts = 0
        self.guides = 0
        self.inspections = 0

    def query_fb(self, req_fb_bytes: bytes) -> bytes:
        query = Wb3dWireCodec.decode_envelope(req_fb_bytes)
        assert query.inner_kind == QueryPayloadKind.QUERY_INSPECT
        self.inspections += 1
        return Wb3dWireCodec.encode_reply_generic_json(
            json.dumps({"spatialGhostCount": self.ghosts, "guides": self.guides}), query_id=query.request_id
        )

    def submit_command_fb(self, fb_bytes: bytes) -> None:
        super().submit_command_fb(fb_bytes)
        if Wb3dWireCodec.decode_envelope(fb_bytes).inner_kind != OVERLAYS:
            return
        body = payload(fb_bytes, OVERLAYS)
        assert not body.bool(1)
        assert not body.bool(6)
        assert not body.string(4)
        assert not body.table_vec(0)
        if body.bool(3):
            self.ghosts = len(body.table_vec(2))
        if lines := body.string(5):
            self.guides = sum(len(line["points"]) - 1 for line in json.loads(lines).get("lines", ()))


@pytest.mark.parametrize(
    ("mode", "controls"),
    [("free", 1), ("line", 2), ("ring", 2), ("arc", 3), ("curve", 3), ("mirror", 2), ("points", 3)],
)
def test_every_world_position_reaches_the_renderer_in_order(mode: str, controls: int) -> None:
    host = _Host()
    ghost = WorldGhost(host)
    anchors: Points = ((0.0, 0.0, 0.0), (2.2, 0.5, -2.0), (5.0, 1.0, 2.0))
    points = layout_points(mode, anchors[:controls], count=15, grid=0.5)
    ghost.queue_points(points)
    assert ghost.flush() == 0
    (wire,) = host.submitted_commands_fb
    body = payload(wire, OVERLAYS)
    assert body.bool(3)
    pins = json.loads(body.string(5))["lines"]
    for i, (pos, marker, pin) in enumerate(zip(points, body.table_vec(2), pins, strict=True)):
        assert not marker.string(0)
        assert marker.vec3f(1) == pytest.approx(pos)
        assert pin["points"][0] == pin["points"][-1] == list(pos)
        assert pin["selected"] is (i == 0)
    assert not host.pushed_poses
    ghost.queue_points(())
    ghost.clear()
    assert (host.ghosts, host.guides) == (0, 0)
    assert len(host.submitted_commands_fb) == 2


def test_trailing_move_stale_draft_and_outline_switches() -> None:
    host, clock = _Host(), FakeClock()
    ghost = WorldGhost(host, clock=clock.monotonic_s)
    ghost.queue_points(ORIGIN)
    ghost.flush()
    for i in range(1, 34):
        clock.advance(0.001)
        ghost.queue_points(((float(i), 0.0, 0.0),))
        assert ghost.flush() > 0
    clock.advance(0.001)
    assert ghost.flush() == 0
    assert host.inspections == 1
    assert payload(host.submitted_commands_fb[-1], OVERLAYS).table_vec(2)[0].vec3f(1) == (33, 0, 0)
    ghost.queue_points(ORIGIN)
    ghost.queue_points(((33.0, 0.0, 0.0),))
    assert ghost.flush() == 0
    assert len(host.submitted_commands_fb) == 2
    ghost.queue_points(ORIGIN)
    ghost.queue("wall", 0, 0)
    ghost.flush()
    assert (host.ghosts, host.guides) == (0, 0)
    assert [payload(wire).u8(5) for wire in host.submitted_commands_fb[-2:]] == [1, 2]
    ghost.queue("wall", 120, 200)
    ghost.queue_points(ORIGIN)
    ghost.flush()
    assert payload(host.submitted_commands_fb[-2]).u8(5) == 3
    assert host.ghosts == 1
    ghost.queue_points(ORIGIN * 3)
    ghost.clear()
    clock.advance(0.25)
    assert ghost.flush() == 0
    assert host.ghosts == 0


@pytest.mark.parametrize("bad", [ORIGIN * (MAX_BATCH + 1), ((1, math.inf, 2),), ((1, 2, math.nan),), ((1, 2, -1e9),)])
def test_invalid_points_cancel_previous_and_pending(bad: Points) -> None:
    host = _Host()
    ghost = WorldGhost(host)
    ghost.queue_points(ORIGIN)
    ghost.flush()
    ghost.queue_points(ORIGIN * 4)
    ghost.queue_points(bad)
    assert ghost.flush() == 0
    assert (host.ghosts, host.guides) == (0, 0)


def test_dense_packet_matches_canonical_codec_and_preserves_previous_bytes() -> None:
    host, clock = _Host(), FakeClock()
    ghost = WorldGhost(host, clock=clock.monotonic_s)
    originals: list[bytes] = []
    for i, n in enumerate((MAX_BATCH, MAX_BATCH, 92, 92, 8, 99, 99), start=1):
        pts = layout_points("line", ((0.0, -47.0, 0.0), (i * 0.5, 0.0, -i * 0.75)), count=n)
        clock.advance(0.04)
        ghost.queue_points(pts)
        ghost.flush()
        assert host.ghosts == n
        assert bool(host.guides) == (n == 8)
        wire = host.submitted_commands_fb[-1]
        guides = payload(wire, OVERLAYS).string(5)
        originals.append(
            Wb3dWireCodec.encode_cmd_set_spatial_overlays(
                token="main", ghosts=[{"position": p} for p in pts], curve_guides_json=guides
            )
        )
    ghost.clear()
    assert host.submitted_commands_fb[:-1] == originals
    assert (host.ghosts, host.guides) == (0, 0)


def test_never_take_over_an_existing_overlay_or_clear_a_replacement() -> None:
    host = _Host()
    host.ghosts, host.guides = 4, 15
    ghost = WorldGhost(host)
    ghost.queue_points(ORIGIN)
    ghost.flush()
    ghost.clear()
    assert not host.submitted_commands_fb
    host.ghosts = 0
    ghost.queue_points(ORIGIN)
    ghost.flush()
    assert not payload(host.submitted_commands_fb[-1], OVERLAYS).string(5)
    host.ghosts = 12
    ghost.clear()
    assert len(host.submitted_commands_fb) == 1
    assert (host.ghosts, host.guides) == (12, 15)


def test_unknown_host_cannot_be_assumed_empty() -> None:
    host = FakeRender3DHost()
    for reply in (b"", b"oops", Wb3dWireCodec.encode_reply_generic_json("{}")):
        host.query_handler = lambda _query, raw=reply: raw
        ghost = WorldGhost(host)
        ghost.queue_points(ORIGIN)
        ghost.flush()
        ghost.clear()
    assert not host.submitted_commands_fb
