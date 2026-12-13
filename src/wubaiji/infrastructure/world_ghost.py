"""Transient WB3D placement outlines. Never replace a rig, asset or light."""

from __future__ import annotations

import logging
import math
import struct
import time
import uuid
from collections.abc import Callable
from typing import Final

import msgspec

from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_fb import QueryPayloadKind, QueryReplyPayloadKind, WirePayloadKind, _FbTableView
from wubaiji.infrastructure.world_points import Points, validate_points
from wubaiji.ports.services import IRender3DHost

_LOG = logging.getLogger(__name__)
# The native fallback draws a generic box. Restrict previews to geometry matching
# the default projector and wall dimensions in video_projection_pass.hpp.
_SUPPORTED: Final = ("projector", "waterscreen_arc", "wall")
_PREPARE, _MOVE, _CLEAR = 1, 2, 3
_INSPECT: Final = Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT, query_id=1)
_PIN_LIMIT: Final = 64
_PIN_EDGES: Final = 8


class _OverlayCounts(msgspec.Struct, frozen=True):
    ghosts: int = msgspec.field(name="spatialGhostCount")
    guides: int = -1


def _pins(points: Points) -> str:
    """Two crossed diamonds per point keep the marker visible from different bearings."""
    lines = []
    for index, p in enumerate(points):
        x, y, z = p
        r = 0.42 if index == 0 else 0.29
        mid = y + 1.8 * r
        tip = (x, y + 3 * r, z)
        line = (p, (x - r, mid, z), tip, (x + r, mid, z), p, (x, mid, z - r), tip, (x, mid, z + r), p)
        lines.append({"selected": index == 0, "points": line})
    return msgspec.json.encode({"lines": lines}).decode()


class _PointPacket:
    """Reuse the last dense batch's FlatBuffer layout when only its inline Vec3f values change."""

    def __init__(self) -> None:
        self._offsets: tuple[int, ...] = ()
        self._buffer = bytearray()

    def encode(self, points: Points, guides: str) -> bytes:
        if points and not guides and len(self._offsets) == len(points):
            for offset, (x, y, z) in zip(self._offsets, points, strict=True):
                struct.pack_into("<fff", self._buffer, offset, x, y, z)
            return bytes(self._buffer)
        packet = Wb3dWireCodec.encode_cmd_set_spatial_overlays(
            token="main", ghosts=tuple({"position": point} for point in points), curve_guides_json=guides
        )
        if not guides and len(points) > _PIN_LIMIT:
            # Read the schema-generated positions once. Never assume a fixed stride or edit a submitted packet.
            envelope = _FbTableView(packet, struct.unpack_from("<I", packet)[0])
            cmd = envelope.table(2)
            body = cmd.table(3) if cmd is not None else None
            if body is not None:
                offsets = tuple(pos for ghost in body.table_vec(2) if (pos := ghost.field_pos(1)) is not None)
                if len(offsets) == len(points):
                    self._offsets = offsets
                    self._buffer = bytearray(packet)
        return packet


class WorldGhost:
    """Coalesce pointer samples into at most 30 native projection updates per second."""

    def __init__(self, host: IRender3DHost | None, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._host = host
        self._clock = clock
        self._next = 0.0
        self._pending: tuple[str, float, float] | None = None
        self._component = ""
        self._payload = ""
        self._queued: Points = ()
        self._shown: Points = ()
        self._pins_available = False
        self._pin_edges = 0
        self._packet = _PointPacket()

    @staticmethod
    def supports_outline(component: str) -> bool:
        return component in _SUPPORTED

    def queue_points(self, points: Points) -> None:
        """Queue an immutable Y-up draft in metres. Empty and invalid drafts cancel immediately."""
        if not points:
            self.clear()
            return
        try:
            validate_points(points)
        except ValueError:
            self.clear()
            return
        if self._component or self._pending:
            self.clear()
        self._queued = () if points == self._shown else points

    def queue(self, component: str, x: float, y: float) -> None:
        """Use Qt logical pixels. Native projection already divides the viewport by DPI."""
        if not self.supports_outline(component) or not (0 <= x < 1e6 and 0 <= y < 1e6):
            self.clear()
            return
        if self._shown or self._queued or (self._component and self._component != component):
            self.clear()
        self._pending = component, x, y

    def flush(self) -> int:
        """Return the remaining delay in milliseconds, or zero if no work remains."""
        if not self._queued and self._pending is None:
            return 0
        now = self._clock()
        if now < self._next:
            return math.ceil((self._next - now) * 1000)
        self._next = now + 1 / 30
        if self._queued:
            points, self._queued = self._queued, ()
            self._show_points(points)
            return 0
        if self._pending is None:
            return 0
        component, x, y = self._pending
        self._pending = None
        if not self._component:
            # Native clear consumes the component but retains the token. Each new
            # preview therefore needs a fresh token, even for the same component.
            self._payload = msgspec.json.encode({"token": uuid.uuid4().hex, "component_kind": component}).decode()
            if not self._send(_PREPARE):
                return 0
            self._component = component
        if not self._send(_MOVE, (x, y)):
            self.clear()
        return 0

    def clear(self) -> None:
        self._next = 0.0
        self._pending = None
        self._queued = ()
        if self._shown:
            self._clear_points()
        if self._component:
            self._send(_CLEAR)
            self._component = self._payload = ""

    def _counts(self) -> _OverlayCounts | None:
        """Read only on acquisition and release. Never poll the rig from the pointer loop."""
        if self._host is None:
            return None
        try:
            reply = Wb3dWireCodec.decode_envelope(self._host.query_fb(_INSPECT))
            if (
                reply.ok
                and reply.payload_kind == WirePayloadKind.ENGINE_QUERY_REPLY
                and reply.inner_kind == QueryReplyPayloadKind.REPLY_GENERIC_JSON
                and reply.request_id == 1
            ):
                return msgspec.json.decode(reply.data["json_utf8"], type=_OverlayCounts)
        except (OSError, RuntimeError, LookupError, ValueError, TypeError, msgspec.DecodeError):
            _LOG.debug("Stage overlay information unavailable", exc_info=True)
        return None

    def _show_points(self, points: Points) -> None:
        if self._host is None:
            return
        if not self._shown:
            counts = self._counts()
            if counts is None or counts.ghosts != 0:
                return
            self._pins_available = counts.guides == 0
        # The native blueprint pass draws one instanced nozzle mesh per draft position.
        # Add legible pins for sparse drafts only, and leave occupied curve guides alone.
        pins = self._pins_available and len(points) <= _PIN_LIMIT
        guides = _pins(points) if pins else ("{}" if self._pin_edges else "")
        try:
            self._host.submit_command_fb(self._packet.encode(points, guides))
        except (OSError, RuntimeError, ValueError):
            _LOG.debug("Stage placement preview unavailable", exc_info=True)
            self.clear()
            return
        self._shown = points
        self._pin_edges = _PIN_EDGES * len(points) if pins else 0

    def _clear_points(self) -> None:
        counts = self._counts()
        shown, edges = self._shown, self._pin_edges
        self._shown, self._pin_edges = (), 0
        self._pins_available = False
        if self._host is None or counts is None:
            return
        # WB3D exposes counts, not owner ids. Do not clear a layer another tool replaced.
        ghosts = counts.ghosts == len(shown)
        guides = edges > 0 and counts.guides == edges
        if not ghosts and not guides:
            return
        try:
            wire = Wb3dWireCodec.encode_cmd_set_spatial_overlays(
                token="main", ghosts=() if ghosts else None, curve_guides_json="{}" if guides else ""
            )
            self._host.submit_command_fb(wire)
        except (OSError, RuntimeError, ValueError):
            _LOG.debug("Stage placement preview could not be cleared", exc_info=True)

    def _send(self, op: int, xy: tuple[float, float] | None = None) -> bool:
        if self._host is None:
            return False
        try:
            wire = Wb3dWireCodec.encode_cmd_set_scene_assets(
                token="main", library_ghost_op=op, library_ghost_payload_json=self._payload, library_ghost_xy=xy
            )
            self._host.submit_command_fb(wire)
        except (OSError, RuntimeError, ValueError):
            _LOG.debug("Stage outline unavailable", exc_info=True)
            return False
        return True
