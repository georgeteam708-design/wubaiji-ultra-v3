"""Low-level pure-Python FlatBuffers builder, bounds-checked reader, and WB3D enums.

Private submodule for `wubaiji.infrastructure._wb3d_wire`.
Matches `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`).
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from enum import IntEnum
from typing import Any, Final

import msgspec

WB3D_FILE_IDENTIFIER: Final[bytes] = b"WB3D"
WB3D_SCHEMA_VERSION: Final[int] = 3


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

    def create_vec3f_vector(self, points: Sequence[Sequence[float]]) -> int:
        self.prep(4, 12 * len(points))
        for pt in reversed(points):
            x = float(pt[0]) if len(pt) >= 1 else 0.0
            y = float(pt[1]) if len(pt) >= 2 else 0.0
            z = float(pt[2]) if len(pt) >= 3 else 0.0
            self._place_bytes(struct.pack("<fff", x, y, z))
        self.place_u32(len(points))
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

    def add_struct_vec4f(self, slot: int, xyzw: tuple[float, float, float, float] | None) -> None:
        if xyzw is not None:
            self.prep(4, 16)
            self._place_bytes(struct.pack("<ffff", float(xyzw[0]), float(xyzw[1]), float(xyzw[2]), float(xyzw[3])))
            self._slot(slot)

    def end_table(self) -> int:
        assert self._current_vtable is not None
        self.place_i32(0)
        table_off = self.offset()

        vt = self._current_vtable
        used_len = len(vt)
        while used_len > 0 and vt[used_len - 1] == 0:
            used_len -= 1

        self.prep(2, 4 + 2 * used_len)
        for idx in range(used_len - 1, -1, -1):
            field_rel = (table_off - vt[idx]) if vt[idx] != 0 else 0
            self._place_bytes(struct.pack("<H", field_rel))
        table_size = table_off - self._object_end
        self._place_bytes(struct.pack("<H", table_size))
        vtable_size = 4 + 2 * used_len
        self._place_bytes(struct.pack("<H", vtable_size))

        vtable_off = self.offset()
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
    """Strict bounds-checked reader for a FlatBuffers table."""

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
        self._table_len = table_len

    def field_pos(self, slot: int) -> int | None:
        if slot < 0:
            return None
        entry_off = 4 + 2 * slot
        if entry_off + 2 > self._vtable_len:
            return None
        rel = struct.unpack_from("<H", self._buf, self._vtable_pos + entry_off)[0]
        if rel == 0:
            return None
        pos = self._pos + rel
        if pos >= len(self._buf):
            raise ValueError("FlatBuffer field offset out of bounds")
        return pos

    def _require_span(self, pos: int, size: int, label: str) -> None:
        if pos < 0 or pos + size > len(self._buf):
            raise ValueError(f"FlatBuffer {label} out of bounds")

    def _deref_uoffset(self, pos: int, label: str) -> int:
        self._require_span(pos, 4, f"{label} offset")
        rel = struct.unpack_from("<I", self._buf, pos)[0]
        target = pos + rel
        if target < 0 or target + 4 > len(self._buf):
            raise ValueError(f"FlatBuffer {label} target out of bounds")
        return target

    def u8(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 1, "u8")
        return self._buf[pos]

    def bool(self, slot: int, default: bool = False) -> bool:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 1, "bool")
        return bool(self._buf[pos])

    def u32(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 4, "u32")
        return int(struct.unpack_from("<I", self._buf, pos)[0])

    def i32(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 4, "i32")
        return int(struct.unpack_from("<i", self._buf, pos)[0])

    def u64(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 8, "u64")
        return int(struct.unpack_from("<Q", self._buf, pos)[0])

    def i64(self, slot: int, default: int = 0) -> int:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 8, "i64")
        return int(struct.unpack_from("<q", self._buf, pos)[0])

    def f32(self, slot: int, default: float = 0.0) -> float:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 4, "f32")
        return float(struct.unpack_from("<f", self._buf, pos)[0])

    def f64(self, slot: int, default: float = 0.0) -> float:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 8, "f64")
        return float(struct.unpack_from("<d", self._buf, pos)[0])

    def vec2f(self, slot: int, default: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 8, "Vec2f")
        x, y = struct.unpack_from("<ff", self._buf, pos)
        return (float(x), float(y))

    def vec3f(self, slot: int, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 12, "Vec3f")
        x, y, z = struct.unpack_from("<fff", self._buf, pos)
        return (float(x), float(y), float(z))

    def vec4f(
        self, slot: int, default: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    ) -> tuple[float, float, float, float]:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        self._require_span(pos, 16, "Vec4f")
        x, y, z, w = struct.unpack_from("<ffff", self._buf, pos)
        return (float(x), float(y), float(z), float(w))

    def string(self, slot: int, default: str = "") -> str:
        pos = self.field_pos(slot)
        if pos is None:
            return default
        str_pos = self._deref_uoffset(pos, "string")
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
        vec_pos = self._deref_uoffset(pos, "bytes_vec")
        length = struct.unpack_from("<I", self._buf, vec_pos)[0]
        start = vec_pos + 4
        end = start + length
        if end > len(self._buf):
            raise ValueError("FlatBuffer bytes_vec length out of bounds")
        return self._buf[start:end]

    def u8_vec(self, slot: int) -> list[int]:
        return list(self.bytes_vec(slot))

    def u32_vec(self, slot: int) -> list[int]:
        pos = self.field_pos(slot)
        if pos is None:
            return []
        vec_pos = self._deref_uoffset(pos, "u32_vec")
        count = struct.unpack_from("<I", self._buf, vec_pos)[0]
        start = vec_pos + 4
        byte_len = count * 4
        if start + byte_len > len(self._buf):
            raise ValueError("FlatBuffer u32_vec length out of bounds")
        return [int(v) for v in struct.unpack_from(f"<{count}I", self._buf, start)]

    def table(self, slot: int) -> _FbTableView | None:
        pos = self.field_pos(slot)
        if pos is None:
            return None
        tbl_pos = self._deref_uoffset(pos, "table")
        return _FbTableView(self._buf, tbl_pos)

    def table_vec(self, slot: int) -> list[_FbTableView]:
        pos = self.field_pos(slot)
        if pos is None:
            return []
        vec_pos = self._deref_uoffset(pos, "table_vec")
        count = struct.unpack_from("<I", self._buf, vec_pos)[0]
        start = vec_pos + 4
        if start + count * 4 > len(self._buf):
            raise ValueError("FlatBuffer table_vec length out of bounds")
        out: list[_FbTableView] = []
        cursor = start
        for _ in range(count):
            elem_pos = self._deref_uoffset(cursor, "table_vec element")
            out.append(_FbTableView(self._buf, elem_pos))
            cursor += 4
        return out

    def string_vec(self, slot: int) -> list[str]:
        pos = self.field_pos(slot)
        if pos is None:
            return []
        vec_pos = self._deref_uoffset(pos, "string_vec")
        count = struct.unpack_from("<I", self._buf, vec_pos)[0]
        start = vec_pos + 4
        if start + count * 4 > len(self._buf):
            raise ValueError("FlatBuffer string_vec length out of bounds")
        out: list[str] = []
        cursor = start
        for _ in range(count):
            str_pos = self._deref_uoffset(cursor, "string_vec element")
            str_len = struct.unpack_from("<I", self._buf, str_pos)[0]
            str_start = str_pos + 4
            str_end = str_start + str_len
            if str_end > len(self._buf):
                raise ValueError("FlatBuffer string_vec element length out of bounds")
            out.append(self._buf[str_start:str_end].decode("utf-8", errors="replace"))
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


__all__ = [
    "WB3D_FILE_IDENTIFIER",
    "WB3D_SCHEMA_VERSION",
    "CommandPayloadKind",
    "DecodedWb3dEnvelope",
    "EventPayloadKind",
    "QueryPayloadKind",
    "QueryReplyPayloadKind",
    "WirePayloadKind",
    "_FbBuilder",
    "_FbTableView",
]
