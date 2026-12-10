"""Spec-compliant pure-Python FlatBuffers "WB3D" wire codec (schema v3, zero JS strings).

Matches `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`).
"""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping, Sequence
from enum import IntEnum
from typing import Any, Final

import msgspec

from wubaiji.domain.enums import Visual3DMode

WB3D_FILE_IDENTIFIER: Final[bytes] = b"WB3D"
WB3D_SCHEMA_VERSION: Final[int] = 3

ENVIRONMENT_ART_KEYS: Final[frozenset[str]] = frozenset(
    {
        "sky",
        "weather",
        "ocean",
        "cloud_coverage_bias",
        "cloud_altitude_km",
        "wave_scale",
        "aerial",
        "aerial_distance_m",
        "stars",
        "aurora",
        "moon",
    }
)

LIGHTING_POLICY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "enabled",
        "integrated_lamps",
        "lamp_intensity",
        "range_m",
        "inner_degrees",
        "outer_degrees",
        "source_radius_m",
        "source_response",
        "volume_response",
        "night_lamp_only",
    }
)


def _clamp_finite(value: Any, low: float, high: float, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num):
        return fallback
    return max(low, min(high, num))


def _clamp_nonneg(value: Any, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num):
        return fallback
    return max(0.0, num)


def default_environment_art() -> dict[str, Any]:
    """Return a fresh v2-parity `EnvironmentArt` mapping inside C++ admission bounds."""
    return {
        "sky": True,
        "weather": True,
        "ocean": True,
        "cloud_coverage_bias": 0.0,
        "cloud_altitude_km": 1.4,
        "wave_scale": 1.0,
        "aerial": True,
        "aerial_distance_m": 4200.0,
        "stars": True,
        "aurora": False,
        "moon": True,
    }


def default_lighting_policy() -> dict[str, Any]:
    """Return a fresh `LightingPolicy` mapping inside C++ admission bounds."""
    return {
        "enabled": False,
        "integrated_lamps": True,
        "lamp_intensity": 10.0,
        "range_m": 22.0,
        "inner_degrees": 25.0,
        "outer_degrees": 60.0,
        "source_radius_m": 0.15,
        "source_response": 0.18,
        "volume_response": 1.0,
        "night_lamp_only": False,
    }


def default_environment_state() -> dict[str, Any]:
    """Return a fresh v2-parity `EnvironmentConfig` state (`cloud_cover=0.45`, `clouds_enabled=True`)."""
    return {
        "visual_mode": Visual3DMode.FANTASY_AAA,
        "soft_kuwahara": False,
        "hdr_preview": True,
        "solar_hour": 10.5,
        "day_length_seconds": 0.0,
        "azimuth_radians": 0.4,
        "sunlight_scale": 1.0,
        "water_body_color": (0.025, 0.24, 0.30),
        "cloud_cover": 0.45,
        "fog_extinction": 0.0,
        "rain_mm_h": 0.0,
        "wind_xz": (0.0, 0.0),
        "snow_density": 0.0,
        "wetness": 0.0,
        "gust_amplitude": 0.0,
        "gust_period_seconds": 8.0,
        "atmosphere_enabled": True,
        "rain_enabled": True,
        "water_y": -0.02,
        "contact_splash": True,
        "wind_enabled": False,
        "water_enabled": True,
        "reflection_enabled": True,
        "rain_quality": 1,
        "clouds_enabled": True,
        "device_overlay": True,
        "art": default_environment_art(),
        "lighting_policy": default_lighting_policy(),
    }


def normalize_environment_art(art: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Merge optional `EnvironmentArt` overrides onto v2 defaults within `cpu_admission.cpp` bounds."""
    out = default_environment_art()
    if art is None:
        return out
    for flag in ("sky", "weather", "ocean", "aerial", "stars", "aurora", "moon"):
        if flag in art and art[flag] is not None:
            out[flag] = bool(art[flag])
    if "cloud_coverage_bias" in art and art["cloud_coverage_bias"] is not None:
        out["cloud_coverage_bias"] = _clamp_finite(art["cloud_coverage_bias"], -0.3, 0.3, 0.0)
    if "cloud_altitude_km" in art and art["cloud_altitude_km"] is not None:
        out["cloud_altitude_km"] = _clamp_finite(art["cloud_altitude_km"], 0.6, 4.0, 1.4)
    if "wave_scale" in art and art["wave_scale"] is not None:
        out["wave_scale"] = _clamp_finite(art["wave_scale"], 0.25, 3.0, 1.0)
    if "aerial_distance_m" in art and art["aerial_distance_m"] is not None:
        out["aerial_distance_m"] = _clamp_finite(art["aerial_distance_m"], 300.0, 20000.0, 4200.0)
    return out


def apply_lighting_source_preset(policy: dict[str, Any], source: str) -> None:
    """Translate UI `lighting_source` selector values into C++ `LightingPolicy` flags."""
    key = str(source or "").strip().lower()
    if key in ("legacy_compat", "legacy"):
        policy["enabled"] = False
        policy["night_lamp_only"] = False
    elif key in ("physical_sky", "actual"):
        policy["enabled"] = True
        policy["integrated_lamps"] = True
        policy["night_lamp_only"] = False
    elif key == "night_stage":
        policy["enabled"] = True
        policy["integrated_lamps"] = True
        policy["night_lamp_only"] = True


def normalize_lighting_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Merge optional `LightingPolicy` overrides onto defaults within `cpu_admission.cpp` bounds."""
    out = default_lighting_policy()
    if policy is None:
        return out
    src = policy.get("source") or policy.get("lighting_source")
    if isinstance(src, str) and src:
        apply_lighting_source_preset(out, src)
    for flag in ("enabled", "integrated_lamps", "night_lamp_only"):
        if flag in policy and policy[flag] is not None:
            out[flag] = bool(policy[flag])
    if "lamp_intensity" in policy and policy["lamp_intensity"] is not None:
        out["lamp_intensity"] = _clamp_finite(policy["lamp_intensity"], 0.0, 100.0, 10.0)
    if "range_m" in policy and policy["range_m"] is not None:
        out["range_m"] = _clamp_finite(policy["range_m"], 0.1, 50.0, 22.0)
    if "inner_degrees" in policy and policy["inner_degrees"] is not None:
        out["inner_degrees"] = _clamp_finite(policy["inner_degrees"], 0.0, 78.0, 25.0)
    if "outer_degrees" in policy and policy["outer_degrees"] is not None:
        out["outer_degrees"] = _clamp_finite(policy["outer_degrees"], 0.5, 79.5, 60.0)
    if out["inner_degrees"] >= out["outer_degrees"]:
        out["outer_degrees"] = min(79.5, out["inner_degrees"] + 1.0)
        if out["inner_degrees"] >= out["outer_degrees"]:
            out["inner_degrees"] = max(0.0, out["outer_degrees"] - 1.0)
    if "source_radius_m" in policy and policy["source_radius_m"] is not None:
        out["source_radius_m"] = _clamp_finite(policy["source_radius_m"], 0.001, 2.0, 0.15)
    if "source_response" in policy and policy["source_response"] is not None:
        out["source_response"] = _clamp_finite(policy["source_response"], 0.0, 1.0, 0.18)
    if "volume_response" in policy and policy["volume_response"] is not None:
        out["volume_response"] = _clamp_finite(policy["volume_response"], 0.0, 1.0, 1.0)
    return out


class WirePayloadKind(IntEnum):
    NONE = 0
    ENGINE_COMMAND = 1
    ENGINE_QUERY = 2
    ENGINE_QUERY_REPLY = 3
    EVENT_BATCH = 4
    FINAL_FRAME = 5
    CONFIRMED_HOLD = 6
    PROGRAMME_CLOCK_UPDATE = 7


class CommandPayloadKind(IntEnum):
    NONE = 0
    CMD_CONFIGURE_SCENE = 1
    CMD_UPSERT_FIXTURE = 2
    CMD_MOVE_FIXTURES = 3
    CMD_SET_SELECTION = 4
    CMD_BOX_SELECT = 5
    CMD_SET_CAMERA = 6
    CMD_SET_ENVIRONMENT = 7
    CMD_SET_QUALITY = 8
    CMD_SET_VIEWPORT_TOOLS = 9
    CMD_SET_SCENE_ASSETS = 10
    CMD_SET_VISUAL_MEDIA = 11
    CMD_SET_SPATIAL_OVERLAYS = 12
    CMD_OFFLINE_VIDEO_CONTROL = 13
    CMD_RECORDING_CONTROL = 14


class QueryPayloadKind(IntEnum):
    NONE = 0
    QUERY_INSPECT = 1
    QUERY_CAPABILITIES = 2
    QUERY_GPU_HARDWARE = 3
    QUERY_CAMERA_STATE = 4
    QUERY_VIEW_STATE_SNAPSHOT = 5
    QUERY_SELECTION_HANDLE = 6
    QUERY_ORDERED_CONTROL_STATUS = 7
    QUERY_PROGRAMME_VISUAL_STATUS = 8
    QUERY_OFFLINE_VIDEO_STATUS = 9
    QUERY_FIXTURE_NAMES_OVERLAY = 10
    QUERY_DEVICE_LIBRARY_CATALOG = 11
    QUERY_WORKSPACE_DEFAULTS = 12
    QUERY_VALIDATE_ADMISSION = 13
    QUERY_HIT_TEST = 14
    QUERY_SCENE_POINT = 15
    QUERY_FRAME_TIMING = 16
    QUERY_DISPLAY_FRAME_STATISTICS = 17
    QUERY_CONTROL_PRESENT_RECEIPTS = 18
    QUERY_SNAPSHOT_PNG = 19
    QUERY_OPERATOR_READ_3D = 20


class QueryReplyPayloadKind(IntEnum):
    NONE = 0
    REPLY_CAMERA_STATE = 1
    REPLY_HIT_TEST = 2
    REPLY_SCENE_POINT = 3
    REPLY_SELECTION_HANDLE = 4
    REPLY_GPU_HARDWARE = 5
    REPLY_SNAPSHOT_PNG = 6
    REPLY_GENERIC_JSON = 7


class EventPayloadKind(IntEnum):
    NONE = 0
    EVT_READY = 1
    EVT_CAPABILITIES = 2
    EVT_ACK = 3
    EVT_CAMERA_CHANGED = 4
    EVT_CAMERA_BOOKMARK = 5
    EVT_SELECTION_CHANGED = 6
    EVT_SELECTION_HANDLE = 7
    EVT_FIXTURE_TRANSFORM = 8
    EVT_FIXTURE_UPSERTED = 9
    EVT_VISUAL_OBJECT_EVENT = 10
    EVT_SCENE_ASSET_EVENT = 11
    EVT_LIBRARY_DROP = 12
    EVT_MODELS_READY = 13
    EVT_PROGRAMME_VISUAL_READY = 14
    EVT_STATS = 15
    EVT_VIEWPORT_UX_STATE = 16
    EVT_AXIS_GIZMO_SNAP = 17
    EVT_RECORD_DONE = 18
    EVT_DEVICE_RECOVERED = 19
    EVT_ERROR = 20
    EVT_GENERIC_JSON = 21


class _FbBuilder:
    """Minimal, verifier-compliant little-endian FlatBuffers binary builder (zero external deps)."""

    def __init__(self, initial_size: int = 512) -> None:
        self._buf = bytearray(max(64, initial_size))
        self._head = len(self._buf)
        self._min_align = 1
        self._current_vtable: list[int] | None = None
        self._object_end: int = 0

    def offset(self) -> int:
        return len(self._buf) - self._head

    def _grow(self, needed: int) -> None:
        old_len = len(self._buf)
        new_len = max(old_len * 2, old_len + needed + 64)
        new_buf = bytearray(new_len)
        tail = old_len - self._head
        new_head = new_len - tail
        new_buf[new_head:] = self._buf[self._head :]
        self._buf = new_buf
        self._head = new_head

    def prep(self, size: int, additional_bytes: int = 0) -> None:
        if size > self._min_align:
            self._min_align = size
        align_size = (~(len(self._buf) - self._head + additional_bytes) + 1) & (size - 1)
        total = align_size + size + additional_bytes
        if self._head < total:
            self._grow(total)
        if align_size:
            self._head -= align_size
            self._buf[self._head : self._head + align_size] = b"\x00" * align_size

    def _place_bytes(self, raw: bytes) -> None:
        n = len(raw)
        if self._head < n:
            self._grow(n)
        self._head -= n
        self._buf[self._head : self._head + n] = raw

    def place_u8(self, v: int) -> None:
        self.prep(1)
        self._place_bytes(struct.pack("<B", v & 0xFF))

    def place_bool(self, v: bool) -> None:
        self.place_u8(1 if v else 0)

    def place_i32(self, v: int) -> None:
        self.prep(4)
        self._place_bytes(struct.pack("<i", v))

    def place_u32(self, v: int) -> None:
        self.prep(4)
        self._place_bytes(struct.pack("<I", v))

    def place_i64(self, v: int) -> None:
        self.prep(8)
        self._place_bytes(struct.pack("<q", v))

    def place_u64(self, v: int) -> None:
        self.prep(8)
        self._place_bytes(struct.pack("<Q", v))

    def place_f32(self, v: float) -> None:
        self.prep(4)
        self._place_bytes(struct.pack("<f", float(v)))

    def place_f64(self, v: float) -> None:
        self.prep(8)
        self._place_bytes(struct.pack("<d", float(v)))

    def place_uoffset(self, target_off: int) -> None:
        self.prep(4)
        rel = self.offset() - target_off + 4
        self._place_bytes(struct.pack("<I", rel))

    def create_string(self, text: str) -> int:
        encoded = text.encode("utf-8")
        self.place_u8(0)
        self.prep(4, len(encoded))
        self._place_bytes(encoded)
        self.place_u32(len(encoded))
        return self.offset()

    def create_u8_vector(self, raw: bytes) -> int:
        self.prep(4, len(raw))
        self._place_bytes(raw)
        self.place_u32(len(raw))
        return self.offset()

    def create_u32_vector(self, values: Sequence[int]) -> int:
        self.prep(4, 4 * len(values))
        for val in reversed(values):
            self._place_bytes(struct.pack("<I", int(val)))
        self.place_u32(len(values))
        return self.offset()

    def create_offset_vector(self, offsets: Sequence[int]) -> int:
        self.prep(4, 4 * len(offsets))
        for off in reversed(offsets):
            self.place_uoffset(off)
        self.place_u32(len(offsets))
        return self.offset()

    def create_string_vector(self, items: Sequence[str]) -> int:
        offsets = [self.create_string(s) for s in items]
        return self.create_offset_vector(offsets)

    def start_table(self, num_fields: int) -> None:
        self._current_vtable = [0] * num_fields
        self._object_end = self.offset()

    def _slot(self, index: int) -> None:
        assert self._current_vtable is not None
        self._current_vtable[index] = self.offset()

    def add_u8(self, slot: int, val: int, default: int = 0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_u8(val)
            self._slot(slot)

    def add_bool(self, slot: int, val: bool, default: bool = False, *, force: bool = False) -> None:
        if force or val != default:
            self.place_bool(val)
            self._slot(slot)

    def add_i32(self, slot: int, val: int, default: int = 0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_i32(val)
            self._slot(slot)

    def add_u32(self, slot: int, val: int, default: int = 0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_u32(val)
            self._slot(slot)

    def add_i64(self, slot: int, val: int, default: int = 0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_i64(val)
            self._slot(slot)

    def add_u64(self, slot: int, val: int, default: int = 0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_u64(val)
            self._slot(slot)

    def add_f32(self, slot: int, val: float, default: float = 0.0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_f32(val)
            self._slot(slot)

    def add_f64(self, slot: int, val: float, default: float = 0.0, *, force: bool = False) -> None:
        if force or val != default:
            self.place_f64(val)
            self._slot(slot)

    def add_offset(self, slot: int, off: int) -> None:
        if off != 0:
            self.place_uoffset(off)
            self._slot(slot)

    def add_struct_vec2f(self, slot: int, xy: tuple[float, float] | None) -> None:
        if xy is not None:
            self.prep(4, 8)
            self._place_bytes(struct.pack("<ff", float(xy[0]), float(xy[1])))
            self._slot(slot)

    def add_struct_vec3f(self, slot: int, xyz: tuple[float, float, float] | None) -> None:
        if xyz is not None:
            self.prep(4, 12)
            self._place_bytes(struct.pack("<fff", float(xyz[0]), float(xyz[1]), float(xyz[2])))
            self._slot(slot)

    def end_table(self) -> int:
        assert self._current_vtable is not None
        # Reserve 4-byte placeholder for soffset to vtable
        self.place_i32(0)
        table_off = self.offset()

        vt = self._current_vtable
        # Trim trailing zero slots
        used_len = len(vt)
        while used_len > 0 and vt[used_len - 1] == 0:
            used_len -= 1

        # Build vtable backwards: field offsets, table size, vtable size
        self.prep(2, 4 + 2 * used_len)
        for idx in range(used_len - 1, -1, -1):
            field_rel = (table_off - vt[idx]) if vt[idx] != 0 else 0
            self._place_bytes(struct.pack("<H", field_rel))
        table_size = table_off - self._object_end
        self._place_bytes(struct.pack("<H", table_size))
        vtable_size = 4 + 2 * used_len
        self._place_bytes(struct.pack("<H", vtable_size))

        vtable_off = self.offset()
        # Patch table's soffset (vtable_pos = table_pos - soffset => soffset = vtable_off - table_off)
        table_pos = len(self._buf) - table_off
        soffset = vtable_off - table_off
        self._buf[table_pos : table_pos + 4] = struct.pack("<i", soffset)

        self._current_vtable = None
        return table_off

    def finish(self, root_table_off: int, file_identifier: bytes = WB3D_FILE_IDENTIFIER) -> bytes:
        if len(file_identifier) != 4:
            raise ValueError("FlatBuffers file_identifier must be exactly 4 bytes")
        self.prep(self._min_align, 8)
        self._place_bytes(file_identifier)
        self.place_uoffset(root_table_off)
        return bytes(self._buf[self._head :])


class _FbTableView:
    """Safe bounds-checked reader for a FlatBuffers table."""

    def __init__(self, buf: bytes, table_pos: int) -> None:
        if table_pos < 0 or table_pos + 4 > len(buf):
            raise ValueError("FlatBuffer table offset out of bounds")
        self._buf = buf
        self._pos = table_pos
        soffset = struct.unpack_from("<i", buf, table_pos)[0]
        vtable_pos = table_pos - soffset
        if vtable_pos < 0 or vtable_pos + 4 > len(buf):
            raise ValueError("FlatBuffer vtable offset out of bounds")
        vtable_len, table_len = struct.unpack_from("<HH", buf, vtable_pos)
        if vtable_len < 4 or vtable_pos + vtable_len > len(buf):
            raise ValueError("FlatBuffer vtable length out of bounds")
        if table_pos + table_len > len(buf):
            raise ValueError("FlatBuffer table length out of bounds")
        self._vtable_pos = vtable_pos
        self._vtable_len = vtable_len

    def field_pos(self, slot: int) -> int | None:
        entry_off = 4 + 2 * slot
        if entry_off + 2 > self._vtable_len:
            return None
        rel = struct.unpack_from("<H", self._buf, self._vtable_pos + entry_off)[0]
        if rel == 0:
            return None
        pos = self._pos + rel
        return pos if pos < len(self._buf) else None

    def u8(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        return self._buf[pos] if pos is not None else default

    def bool(self, slot: int, default: bool = False) -> bool:
        pos = self.field_pos(slot)
        return bool(self._buf[pos]) if pos is not None else default

    def u32(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        return int(struct.unpack_from("<I", self._buf, pos)[0]) if pos is not None else default

    def i32(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        return int(struct.unpack_from("<i", self._buf, pos)[0]) if pos is not None else default

    def u64(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        return int(struct.unpack_from("<Q", self._buf, pos)[0]) if pos is not None else default

    def i64(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        return int(struct.unpack_from("<q", self._buf, pos)[0]) if pos is not None else default

    def f32(self, slot: int, default: float = 0.0) -> float:
        pos = self.field_pos(slot)
        return float(struct.unpack_from("<f", self._buf, pos)[0]) if pos is not None else default

    def vec2f(self, slot: int, default: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
        pos = self.field_pos(slot)
        if pos is None or pos + 8 > len(self._buf):
            return default
        x, y = struct.unpack_from("<ff", self._buf, pos)
        return (float(x), float(y))

    def vec3f(self, slot: int, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
        pos = self.field_pos(slot)
        if pos is None or pos + 12 > len(self._buf):
            return default
        x, y, z = struct.unpack_from("<fff", self._buf, pos)
        return (float(x), float(y), float(z))

    def string(self, slot: int, default: str = "") -> str:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        rel = struct.unpack_from("<I", self._buf, pos)[0]
        str_pos = pos + rel
        if str_pos + 4 > len(self._buf):
            raise ValueError("FlatBuffer string offset out of bounds")
        length = struct.unpack_from("<I", self._buf, str_pos)[0]
        start = str_pos + 4
        end = start + length
        if end > len(self._buf):
            raise ValueError("FlatBuffer string length out of bounds")
        return self._buf[start:end].decode("utf-8", errors="replace")

    def bytes_vec(self, slot: int) -> bytes:
        pos = self.field_pos(slot)
        if pos is None:
            return b""
        rel = struct.unpack_from("<I", self._buf, pos)[0]
        vec_pos = pos + rel
        length = struct.unpack_from("<I", self._buf, vec_pos)[0]
        start = vec_pos + 4
        return self._buf[start : start + length]

    def table(self, slot: int) -> _FbTableView | None:
        pos = self.field_pos(slot)
        if pos is None:
            return None
        rel = struct.unpack_from("<I", self._buf, pos)[0]
        return _FbTableView(self._buf, pos + rel)

    def table_vec(self, slot: int) -> list[_FbTableView]:
        pos = self.field_pos(slot)
        if pos is None:
            return []
        rel = struct.unpack_from("<I", self._buf, pos)[0]
        vec_pos = pos + rel
        count = struct.unpack_from("<I", self._buf, vec_pos)[0]
        out: list[_FbTableView] = []
        cursor = vec_pos + 4
        for _ in range(count):
            elem_rel = struct.unpack_from("<I", self._buf, cursor)[0]
            out.append(_FbTableView(self._buf, cursor + elem_rel))
            cursor += 4
        return out

    def string_vec(self, slot: int) -> list[str]:
        pos = self.field_pos(slot)
        if pos is None:
            return []
        rel = struct.unpack_from("<I", self._buf, pos)[0]
        vec_pos = pos + rel
        count = struct.unpack_from("<I", self._buf, vec_pos)[0]
        out: list[str] = []
        cursor = vec_pos + 4
        for _ in range(count):
            elem_rel = struct.unpack_from("<I", self._buf, cursor)[0]
            str_pos = cursor + elem_rel
            str_len = struct.unpack_from("<I", self._buf, str_pos)[0]
            out.append(self._buf[str_pos + 4 : str_pos + 4 + str_len].decode("utf-8", errors="replace"))
            cursor += 4
        return out


class DecodedWb3dEnvelope(msgspec.Struct, frozen=True):
    """Typed decoded view of a `"WB3D"` `WireEnvelope`."""

    schema_version: int
    payload_kind: WirePayloadKind
    inner_kind: int = 0
    request_id: int = 0
    ok: bool = True
    error_message: str = ""
    token: str = ""
    data: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class Wb3dWireCodec:
    """Encoder & decoder for `native/schemas/engine3d.fbs` (`"WB3D"`, schema v3, zero JS strings)."""

    @staticmethod
    def has_wb3d_identifier(payload: bytes) -> bool:
        return len(payload) >= 8 and payload[4:8] == WB3D_FILE_IDENTIFIER

    @staticmethod
    def _wrap_envelope(b: _FbBuilder, kind: WirePayloadKind, payload_off: int) -> bytes:
        b.start_table(3)
        b.add_u32(0, WB3D_SCHEMA_VERSION, default=0, force=True)
        b.add_u8(1, int(kind), default=0, force=True)
        b.add_offset(2, payload_off)
        env_off = b.end_table()
        return b.finish(env_off, WB3D_FILE_IDENTIFIER)

    @classmethod
    def _wrap_command(
        cls,
        b: _FbBuilder,
        *,
        command_id: int,
        token: str,
        kind: CommandPayloadKind,
        payload_off: int,
    ) -> bytes:
        tok_off = b.create_string(token) if token else 0
        b.start_table(4)
        b.add_u64(0, command_id, default=0)
        b.add_offset(1, tok_off)
        b.add_u8(2, int(kind), default=0, force=True)
        b.add_offset(3, payload_off)
        cmd_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.ENGINE_COMMAND, cmd_off)

    @classmethod
    def _wrap_query(
        cls,
        b: _FbBuilder,
        *,
        query_id: int,
        kind: QueryPayloadKind,
        payload_off: int,
    ) -> bytes:
        b.start_table(3)
        b.add_u64(0, query_id, default=0)
        b.add_u8(1, int(kind), default=0, force=True)
        b.add_offset(2, payload_off)
        q_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.ENGINE_QUERY, q_off)

    # ── Command Encoders (All 14 CommandPayload variants) ────────────────────

    @staticmethod
    def _build_environment_art(b: _FbBuilder, art: Mapping[str, Any] | None) -> int:
        cfg = normalize_environment_art(art)
        b.start_table(11)
        b.add_bool(0, bool(cfg["sky"]), default=True, force=True)
        b.add_bool(1, bool(cfg["weather"]), default=True, force=True)
        b.add_bool(2, bool(cfg["ocean"]), default=True, force=True)
        b.add_f32(3, float(cfg["cloud_coverage_bias"]), default=0.0, force=True)
        b.add_f32(4, float(cfg["cloud_altitude_km"]), default=1.4, force=True)
        b.add_f32(5, float(cfg["wave_scale"]), default=1.0, force=True)
        b.add_bool(6, bool(cfg["aerial"]), default=False, force=True)
        b.add_f32(7, float(cfg["aerial_distance_m"]), default=4200.0, force=True)
        b.add_bool(8, bool(cfg["stars"]), default=True, force=True)
        b.add_bool(9, bool(cfg["aurora"]), default=False, force=True)
        b.add_bool(10, bool(cfg["moon"]), default=True, force=True)
        return b.end_table()

    @staticmethod
    def _build_lighting_policy(b: _FbBuilder, lighting_policy: Mapping[str, Any] | None) -> int:
        lp = normalize_lighting_policy(lighting_policy)
        b.start_table(10)
        b.add_bool(0, bool(lp["enabled"]), default=False, force=True)
        b.add_bool(1, bool(lp["integrated_lamps"]), default=True, force=True)
        b.add_f32(2, float(lp["lamp_intensity"]), default=10.0, force=True)
        b.add_f32(3, float(lp["range_m"]), default=22.0, force=True)
        b.add_f32(4, float(lp["inner_degrees"]), default=25.0, force=True)
        b.add_f32(5, float(lp["outer_degrees"]), default=60.0, force=True)
        b.add_f32(6, float(lp["source_radius_m"]), default=0.15, force=True)
        b.add_f32(7, float(lp["source_response"]), default=0.18, force=True)
        b.add_f32(8, float(lp["volume_response"]), default=1.0, force=True)
        b.add_bool(9, bool(lp["night_lamp_only"]), default=False, force=True)
        return b.end_table()

    @classmethod
    def encode_cmd_set_environment(
        cls,
        *,
        visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA,
        soft_kuwahara: bool = False,
        hdr_preview: bool = True,
        solar_hour: float = 10.5,
        day_length_seconds: float = 0.0,
        azimuth_radians: float = 0.4,
        sunlight_scale: float = 1.0,
        water_body_color: Sequence[float] = (0.025, 0.24, 0.30),
        cloud_cover: float = 0.45,
        fog_extinction: float = 0.0,
        rain_mm_h: float = 0.0,
        wind_xz: Sequence[float] = (0.0, 0.0),
        snow_density: float = 0.0,
        wetness: float = 0.0,
        gust_amplitude: float = 0.0,
        gust_period_seconds: float = 8.0,
        atmosphere_enabled: bool = True,
        rain_enabled: bool = True,
        water_y: float = -0.02,
        contact_splash: bool = True,
        wind_enabled: bool = False,
        water_enabled: bool = True,
        reflection_enabled: bool = True,
        rain_quality: int = 1,
        clouds_enabled: bool = True,
        device_overlay: bool = True,
        art: Mapping[str, Any] | None = None,
        lighting_policy: Mapping[str, Any] | None = None,
        instant: bool = False,
        mode_transition_override: float = -1.0,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder(initial_size=512)
        art_off = cls._build_environment_art(b, art)
        lp_off = cls._build_lighting_policy(b, lighting_policy)

        wb_rgb = (
            _clamp_nonneg(water_body_color[0], 0.025) if len(water_body_color) >= 1 else 0.025,
            _clamp_nonneg(water_body_color[1], 0.24) if len(water_body_color) >= 2 else 0.24,
            _clamp_nonneg(water_body_color[2], 0.30) if len(water_body_color) >= 3 else 0.30,
        )
        wind_pair = (
            _clamp_finite(wind_xz[0], -100.0, 100.0, 0.0) if len(wind_xz) >= 1 else 0.0,
            _clamp_finite(wind_xz[1], -100.0, 100.0, 0.0) if len(wind_xz) >= 2 else 0.0,
        )

        b.start_table(28)
        b.add_u8(0, max(0, min(2, int(visual_mode))), default=0, force=True)
        b.add_bool(1, bool(soft_kuwahara), default=False, force=True)
        b.add_bool(2, bool(hdr_preview), default=True, force=True)
        b.add_f32(3, _clamp_finite(solar_hour, 0.0, 24.0, 10.5), default=10.5, force=True)
        b.add_f32(4, _clamp_nonneg(day_length_seconds, 0.0), default=0.0, force=True)
        b.add_f32(5, _clamp_finite(azimuth_radians, -100.0, 100.0, 0.4), default=0.4, force=True)
        b.add_f32(6, _clamp_nonneg(sunlight_scale, 1.0), default=1.0, force=True)
        b.add_struct_vec3f(7, wb_rgb)
        b.add_f32(8, _clamp_finite(cloud_cover, 0.0, 1.0, 0.45), default=0.0, force=True)
        b.add_f32(9, _clamp_nonneg(fog_extinction, 0.0), default=0.0, force=True)
        b.add_f32(10, _clamp_nonneg(rain_mm_h, 0.0), default=0.0, force=True)
        b.add_struct_vec2f(11, wind_pair)
        b.add_f32(12, _clamp_nonneg(snow_density, 0.0), default=0.0, force=True)
        b.add_f32(13, _clamp_finite(wetness, 0.0, 1.0, 0.0), default=0.0, force=True)
        b.add_f32(14, _clamp_nonneg(gust_amplitude, 0.0), default=0.0, force=True)
        b.add_f32(15, _clamp_finite(gust_period_seconds, 0.5, 3600.0, 8.0), default=8.0, force=True)
        b.add_bool(16, bool(atmosphere_enabled), default=True, force=True)
        b.add_bool(17, bool(rain_enabled), default=True, force=True)
        b.add_f32(18, _clamp_finite(water_y, -100.0, 100.0, -0.02), default=-0.02, force=True)
        b.add_bool(19, bool(contact_splash), default=True, force=True)
        b.add_bool(20, bool(wind_enabled), default=False, force=True)
        b.add_bool(21, bool(water_enabled), default=True, force=True)
        b.add_bool(22, bool(reflection_enabled), default=True, force=True)
        b.add_i32(23, max(0, min(2, int(rain_quality))), default=1, force=True)
        b.add_bool(24, bool(clouds_enabled), default=True, force=True)
        b.add_bool(25, bool(device_overlay), default=True, force=True)
        b.add_offset(26, art_off)
        b.add_offset(27, lp_off)
        env_off = b.end_table()

        b.start_table(3)
        b.add_offset(0, env_off)
        b.add_bool(1, bool(instant), default=False)
        b.add_f32(2, float(mode_transition_override), default=-1.0)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_ENVIRONMENT,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_configure_scene(
        cls,
        *,
        token: str,
        document_revision: int = 0,
        generation: int = 0,
        domain_universes: Sequence[int] = (),
        show_idle: bool = True,
        ordered_control_delivery: bool = False,
        rig_models_json: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        tok_off = b.create_string(token)
        dom_off = b.create_u32_vector(domain_universes) if domain_universes else 0
        rig_off = b.create_string(rig_models_json) if rig_models_json else 0
        b.start_table(14)
        b.add_offset(0, tok_off)
        b.add_u64(1, document_revision, default=0)
        b.add_u64(2, generation, default=0)
        b.add_offset(3, dom_off)
        b.add_bool(8, show_idle, default=True)
        b.add_bool(9, ordered_control_delivery, default=False)
        b.add_offset(10, rig_off)
        cfg_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_CONFIGURE_SCENE,
            payload_off=cfg_off,
        )

    @classmethod
    def encode_cmd_set_selection(
        cls,
        fixture_ids: Sequence[str],
        *,
        selection_mode: int = 0,
        isolate_selected: bool | None = None,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        ids_off = b.create_string_vector(fixture_ids)
        b.start_table(5)
        b.add_offset(0, ids_off)
        b.add_u8(2, selection_mode, default=0)
        if isolate_selected is not None:
            b.add_bool(3, bool(isolate_selected), default=False, force=True)
            b.add_bool(4, True, default=False, force=True)
        sel_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_SELECTION,
            payload_off=sel_off,
        )

    @classmethod
    def encode_cmd_box_select(
        cls,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        modifiers: int = 0,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        b.start_table(5)
        b.add_f32(0, x0, default=0.0, force=True)
        b.add_f32(1, y0, default=0.0, force=True)
        b.add_f32(2, x1, default=0.0, force=True)
        b.add_f32(3, y1, default=0.0, force=True)
        b.add_u32(4, modifiers, default=0)
        box_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_BOX_SELECT,
            payload_off=box_off,
        )

    @classmethod
    def encode_cmd_set_camera(
        cls,
        *,
        preset: int | None = None,
        frame_all: bool = False,
        frame_selection: bool = False,
        toggle_ortho: bool = False,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        b.start_table(10)
        if preset is not None:
            b.add_bool(1, True, default=False, force=True)
            b.add_u8(2, preset, default=0, force=True)
        b.add_bool(3, frame_all, default=False)
        b.add_bool(4, frame_selection, default=False)
        b.add_bool(9, toggle_ortho, default=False)
        cam_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_CAMERA,
            payload_off=cam_off,
        )

    @classmethod
    def encode_cmd_generic(
        cls,
        kind: CommandPayloadKind,
        *,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        """Encode any valid `CommandPayloadKind` empty/default command table."""
        if kind == CommandPayloadKind.NONE:
            raise ValueError("CommandPayloadKind.NONE is invalid")
        b = _FbBuilder()
        b.start_table(0)
        empty_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=kind,
            payload_off=empty_off,
        )

    # ── Query Encoders (All 20 QueryPayload variants) ────────────────────────

    @classmethod
    def encode_query(
        cls,
        kind: QueryPayloadKind,
        *,
        query_id: int = 1,
        params: Mapping[str, Any] | None = None,
    ) -> bytes:
        """Encode any of the 20 `QueryPayload` variants into a verified `"WB3D"` `WireEnvelope`."""
        if kind == QueryPayloadKind.NONE:
            raise ValueError("QueryPayloadKind.NONE is invalid")
        p = params or {}
        b = _FbBuilder()

        if kind == QueryPayloadKind.QUERY_DEVICE_LIBRARY_CATALOG:
            fam_off = b.create_string(str(p["family_filter"])) if p.get("family_filter") else 0
            b.start_table(1)
            b.add_offset(0, fam_off)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_VALIDATE_ADMISSION:
            sec_off = b.create_string(str(p["section"])) if p.get("section") else 0
            pj_off = b.create_string(str(p["payload_json"])) if p.get("payload_json") else 0
            b.start_table(8)
            b.add_offset(0, sec_off)
            if "packet_capacity" in p:
                b.add_u64(4, int(p["packet_capacity"]), default=262144)
            if "fixed_step_seconds" in p:
                b.add_f64(5, float(p["fixed_step_seconds"]), default=1.0 / 120.0)
            if "maximum_ports" in p:
                b.add_u32(6, int(p["maximum_ports"]), default=65536)
            b.add_offset(7, pj_off)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_HIT_TEST:
            b.start_table(4)
            b.add_f32(0, float(p.get("x", 0.0)), default=0.0, force=True)
            b.add_f32(1, float(p.get("y", 0.0)), default=0.0, force=True)
            b.add_bool(2, bool(p.get("include_asset", True)), default=True)
            b.add_bool(3, bool(p.get("operator_mode", False)), default=False)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_SCENE_POINT:
            b.start_table(2)
            b.add_f32(0, float(p.get("x", 0.0)), default=0.0, force=True)
            b.add_f32(1, float(p.get("y", 0.0)), default=0.0, force=True)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_FRAME_TIMING:
            b.start_table(1)
            b.add_bool(0, bool(p.get("reset", False)), default=False)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_CONTROL_PRESENT_RECEIPTS:
            b.start_table(2)
            b.add_u64(0, int(p.get("after_cursor", 0)), default=0)
            b.add_u32(1, int(p.get("limit", 64)), default=64)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_SNAPSHOT_PNG:
            b.start_table(2)
            b.add_u32(0, int(p.get("width", 0)), default=0)
            b.add_u32(1, int(p.get("height", 0)), default=0)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_OPERATOR_READ_3D:
            rid_off = b.create_string(str(p["request_id"])) if p.get("request_id") else 0
            b.start_table(3)
            b.add_offset(0, rid_off)
            b.add_bool(1, bool(p.get("include_fixtures", True)), default=True)
            b.add_bool(2, bool(p.get("include_visuals", True)), default=True)
            q_off = b.end_table()
        else:
            b.start_table(0)
            q_off = b.end_table()

        return cls._wrap_query(b, query_id=query_id, kind=kind, payload_off=q_off)

    @classmethod
    def encode_reply_generic_json(
        cls,
        json_utf8: str,
        *,
        query_id: int = 1,
        ok: bool = True,
        error_message: str = "",
    ) -> bytes:
        b = _FbBuilder()
        json_off = b.create_string(json_utf8)
        b.start_table(1)
        b.add_offset(0, json_off)
        rep_body_off = b.end_table()

        err_off = b.create_string(error_message) if error_message else 0
        b.start_table(5)
        b.add_u64(0, query_id, default=0)
        b.add_bool(1, ok, default=True, force=True)
        b.add_offset(2, err_off)
        b.add_u8(3, int(QueryReplyPayloadKind.REPLY_GENERIC_JSON), default=0, force=True)
        b.add_offset(4, rep_body_off)
        rep_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.ENGINE_QUERY_REPLY, rep_off)

    @classmethod
    def encode_programme_clock_update(
        cls,
        *,
        token: str,
        programme_id: str,
        revision: int,
        position_us: int,
        playing: bool,
    ) -> bytes:
        b = _FbBuilder()
        tok_off = b.create_string(token)
        pid_off = b.create_string(programme_id)
        b.start_table(5)
        b.add_offset(0, tok_off)
        b.add_offset(1, pid_off)
        b.add_u64(2, revision, default=0)
        b.add_i64(3, position_us, default=0)
        b.add_bool(4, playing, default=False)
        pc_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.PROGRAMME_CLOCK_UPDATE, pc_off)

    @staticmethod
    def _decode_environment_config(env_tbl: _FbTableView) -> dict[str, Any]:
        out: dict[str, Any] = {
            "visual_mode": env_tbl.u8(0, 0),
            "soft_kuwahara": env_tbl.bool(1, False),
            "hdr_preview": env_tbl.bool(2, True),
            "solar_hour": env_tbl.f32(3, 10.5),
            "day_length_seconds": env_tbl.f32(4, 0.0),
            "azimuth_radians": env_tbl.f32(5, 0.4),
            "sunlight_scale": env_tbl.f32(6, 1.0),
            "water_body_color": env_tbl.vec3f(7, (0.025, 0.24, 0.30)),
            "cloud_cover": env_tbl.f32(8, 0.0),
            "fog_extinction": env_tbl.f32(9, 0.0),
            "rain_mm_h": env_tbl.f32(10, 0.0),
            "wind_xz": env_tbl.vec2f(11, (0.0, 0.0)),
            "snow_density": env_tbl.f32(12, 0.0),
            "wetness": env_tbl.f32(13, 0.0),
            "gust_amplitude": env_tbl.f32(14, 0.0),
            "gust_period_seconds": env_tbl.f32(15, 8.0),
            "atmosphere_enabled": env_tbl.bool(16, True),
            "rain_enabled": env_tbl.bool(17, True),
            "water_y": env_tbl.f32(18, -0.02),
            "contact_splash": env_tbl.bool(19, True),
            "wind_enabled": env_tbl.bool(20, False),
            "water_enabled": env_tbl.bool(21, True),
            "reflection_enabled": env_tbl.bool(22, True),
            "rain_quality": env_tbl.i32(23, 1),
            "clouds_enabled": env_tbl.bool(24, True),
            "device_overlay": env_tbl.bool(25, True),
        }
        art_tbl = env_tbl.table(26)
        if art_tbl is not None:
            out["art"] = {
                "sky": art_tbl.bool(0, True),
                "weather": art_tbl.bool(1, True),
                "ocean": art_tbl.bool(2, True),
                "cloud_coverage_bias": art_tbl.f32(3, 0.0),
                "cloud_altitude_km": art_tbl.f32(4, 1.4),
                "wave_scale": art_tbl.f32(5, 1.0),
                "aerial": art_tbl.bool(6, False),
                "aerial_distance_m": art_tbl.f32(7, 4200.0),
                "stars": art_tbl.bool(8, True),
                "aurora": art_tbl.bool(9, False),
                "moon": art_tbl.bool(10, True),
            }
        lp_tbl = env_tbl.table(27)
        if lp_tbl is not None:
            out["lighting_policy"] = {
                "enabled": lp_tbl.bool(0, False),
                "integrated_lamps": lp_tbl.bool(1, True),
                "lamp_intensity": lp_tbl.f32(2, 10.0),
                "range_m": lp_tbl.f32(3, 22.0),
                "inner_degrees": lp_tbl.f32(4, 25.0),
                "outer_degrees": lp_tbl.f32(5, 60.0),
                "source_radius_m": lp_tbl.f32(6, 0.15),
                "source_response": lp_tbl.f32(7, 0.18),
                "volume_response": lp_tbl.f32(8, 1.0),
                "night_lamp_only": lp_tbl.bool(9, False),
            }
        return out

    @classmethod
    def decode_envelope(cls, payload: bytes) -> DecodedWb3dEnvelope:
        """Verify and decode a `"WB3D"` `WireEnvelope` binary payload."""
        if not cls.has_wb3d_identifier(payload):
            raise ValueError("Invalid WB3D FlatBuffer: missing 'WB3D' file identifier")
        root_off = struct.unpack_from("<I", payload, 0)[0]
        env = _FbTableView(payload, root_off)
        schema_version = env.u32(0, WB3D_SCHEMA_VERSION)
        if schema_version != WB3D_SCHEMA_VERSION:
            raise ValueError(f"Unsupported WB3D schema_version: {schema_version}")
        pkind = WirePayloadKind(env.u8(1, 0))
        inner = env.table(2)
        if inner is None:
            return DecodedWb3dEnvelope(schema_version=schema_version, payload_kind=pkind)

        if pkind == WirePayloadKind.ENGINE_COMMAND:
            cmd_id = inner.u64(0, 0)
            tok = inner.string(1, "")
            ckind = inner.u8(2, 0)
            body = inner.table(3)
            data: dict[str, Any] = {}
            if ckind == CommandPayloadKind.CMD_SET_ENVIRONMENT and body is not None:
                env_tbl = body.table(0)
                if env_tbl is not None:
                    data.update(cls._decode_environment_config(env_tbl))
                data["mode_transition_instant"] = body.bool(1, False)
                data["mode_transition_override"] = body.f32(2, -1.0)
            elif ckind == CommandPayloadKind.CMD_SET_SELECTION and body is not None:
                data["fixture_ids"] = body.string_vec(0)
            elif ckind == CommandPayloadKind.CMD_CONFIGURE_SCENE and body is not None:
                data["scene_token"] = body.string(0, "")
                data["document_revision"] = body.u64(1, 0)
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                inner_kind=ckind,
                request_id=cmd_id,
                token=tok,
                data=data,
            )

        if pkind == WirePayloadKind.ENGINE_QUERY:
            qid = inner.u64(0, 0)
            qkind = inner.u8(1, 0)
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                inner_kind=qkind,
                request_id=qid,
            )

        if pkind == WirePayloadKind.ENGINE_QUERY_REPLY:
            qid = inner.u64(0, 0)
            ok = inner.bool(1, True)
            err = inner.string(2, "")
            rkind = inner.u8(3, 0)
            body = inner.table(4)
            data = {}
            if rkind == QueryReplyPayloadKind.REPLY_GENERIC_JSON and body is not None:
                data["json_utf8"] = body.string(0, "")
            elif rkind == QueryReplyPayloadKind.REPLY_GPU_HARDWARE and body is not None:
                data["adapter_name"] = body.string(0, "")
                data["is_warp"] = body.bool(4, False)
                data["hdr_capable"] = body.bool(5, False)
            elif rkind == QueryReplyPayloadKind.REPLY_SNAPSHOT_PNG and body is not None:
                data["width"] = body.u32(0, 0)
                data["height"] = body.u32(1, 0)
                data["png_bytes"] = body.bytes_vec(2)
                data["sha256_hex"] = body.string(3, "")
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                inner_kind=rkind,
                request_id=qid,
                ok=ok,
                error_message=err,
                data=data,
            )

        if pkind == WirePayloadKind.EVENT_BATCH:
            events_out: list[dict[str, Any]] = []
            for ev in inner.table_vec(0):
                events_out.append(
                    {
                        "event_seq": ev.u64(0, 0),
                        "timestamp_us": ev.i64(1, 0),
                        "payload_kind": ev.u8(2, 0),
                    }
                )
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                data={"events": events_out},
            )

        if pkind == WirePayloadKind.PROGRAMME_CLOCK_UPDATE:
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                token=inner.string(0, ""),
                data={
                    "programme_id": inner.string(1, ""),
                    "revision": inner.u64(2, 0),
                    "position_us": inner.i64(3, 0),
                    "playing": inner.bool(4, False),
                },
            )

        return DecodedWb3dEnvelope(schema_version=schema_version, payload_kind=pkind)


__all__ = [
    "ENVIRONMENT_ART_KEYS",
    "LIGHTING_POLICY_KEYS",
    "WB3D_FILE_IDENTIFIER",
    "WB3D_SCHEMA_VERSION",
    "CommandPayloadKind",
    "DecodedWb3dEnvelope",
    "EventPayloadKind",
    "QueryPayloadKind",
    "QueryReplyPayloadKind",
    "Wb3dWireCodec",
    "WirePayloadKind",
    "apply_lighting_source_preset",
    "default_environment_art",
    "default_environment_state",
    "default_lighting_policy",
    "normalize_environment_art",
    "normalize_lighting_policy",
]
