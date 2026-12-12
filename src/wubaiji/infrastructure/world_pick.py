"""Place scene cards on the stage plane, through intervening fixture and model bounds.

Use world_position on click. Reuse a StageView for hover only while the view is stable.
Input coordinates and the client area must use the same units, with origin at top left.
"""

from __future__ import annotations

import math
from typing import Final

import msgspec

from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_fb import QueryPayloadKind, QueryReplyPayloadKind, WirePayloadKind
from wubaiji.ports.services import IRender3DHost

type Point = tuple[float, float, float]
_INSPECT: Final = Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT, query_id=1)


class _Camera(msgspec.Struct, frozen=True):
    target: Point
    distance: float
    yaw_radians: float
    pitch_radians: float
    vertical_fov_radians: float
    roll_radians: float = 0.0
    near_plane: float = 0.05
    far_plane: float = 4000.0


class _Viewport(msgspec.Struct, frozen=True):
    ortho: bool


class _Environment(msgspec.Struct, frozen=True):
    water_y: float
    water: bool = True


def _inside(x: float, y: float, width: int, height: int) -> bool:
    return all(math.isfinite(v) for v in (x, y, width, height)) and 0 <= x < width and 0 <= y < height


class StageView(msgspec.Struct, frozen=True):
    """One coherent QueryInspect reply. Read only the three required fields."""

    camera: _Camera
    viewport: _Viewport = msgspec.field(name="viewportUx")
    environment: _Environment = msgspec.field(name="environmentState")

    def project(
        self, x_px: float, y_px: float, width_px: int, height_px: int, *, allow_dry: bool = False
    ) -> Point | None:
        """Match CameraState::view_matrix/projection_matrix without a DPI-dependent hit test."""
        if not _inside(x_px, y_px, width_px, height_px) or not (self.environment.water or allow_dry):
            return None
        c = self.camera
        if not (0 < c.vertical_fov_radians < math.pi and c.distance > 0 and 0 < c.near_plane < c.far_plane):
            return None
        yaw, pitch, roll = c.yaw_radians, c.pitch_radians, c.roll_radians
        sy, cy = math.sin(yaw), math.cos(yaw)
        sp, cp = math.sin(pitch), math.cos(pitch)
        sr, cr = math.sin(roll), math.cos(roll)
        x = (2 * x_px / width_px - 1) * max(0.05, width_px / height_px)
        y = 1 - 2 * y_px / height_px
        # Resolve screen offsets into the unrolled camera's right/up basis.
        extent = math.tan(0.5 * c.vertical_fov_radians)
        ortho = self.viewport.ortho
        if ortho:
            extent = max(0.35, c.distance * extent)
        right = (x * cr - y * sr) * extent
        up = (x * sr + y * cr) * extent
        tx, ty, tz = c.target
        plane = self.environment.water_y
        down = sp if ortho else sp - up * cp
        if down <= 1e-6:
            return None
        depth = (ty + c.distance * sp + (up * cp if ortho else 0.0) - plane) / down
        if not (-500.0 if ortho else c.near_plane) < depth <= max(c.far_plane, 5 * c.distance):
            return None
        if not ortho:
            right *= depth
            up *= depth
        radial = (c.distance - depth) * cp - up * sp
        point = (tx + radial * sy + right * cy, plane, tz + radial * cy - right * sy)
        return point if all(math.isfinite(v) for v in point) else None


def read_stage_view(host: IRender3DHost | None) -> StageView | None:
    """One synchronous WB3D read. No event drain, input injection or command submission."""
    if host is None:
        return None
    try:
        raw = host.query_fb(_INSPECT)
        if not raw:
            return None
        reply = Wb3dWireCodec.decode_envelope(raw)
        if (
            not reply.ok
            or reply.payload_kind != WirePayloadKind.ENGINE_QUERY_REPLY
            or reply.inner_kind != QueryReplyPayloadKind.REPLY_GENERIC_JSON
            or reply.request_id != 1
        ):
            return None
        view = msgspec.json.decode(reply.data["json_utf8"], type=StageView)
        cam = view.camera
        values = (
            *cam.target,
            cam.distance,
            cam.vertical_fov_radians,
            cam.yaw_radians,
            cam.pitch_radians,
            cam.roll_radians,
            cam.near_plane,
            cam.far_plane,
            view.environment.water_y,
        )
        return view if all(math.isfinite(v) for v in values) else None
    except (RuntimeError, OSError, LookupError, TypeError, ValueError, ArithmeticError, msgspec.DecodeError):
        return None


def world_position(host: IRender3DHost | None, x_px: float, y_px: float, width_px: int, height_px: int) -> Point | None:
    """Return Y-up metres for a click in device pixels, or None for an unavailable/invalid hit."""
    if not _inside(x_px, y_px, width_px, height_px):
        return None
    view = read_stage_view(host)
    return view.project(x_px, y_px, width_px, height_px) if view else None
