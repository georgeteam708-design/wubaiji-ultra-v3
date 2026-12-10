"""Spec-compliant pure-Python FlatBuffers "WB3D" wire codec (schema v3, zero JS strings).

Matches `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`).
"""

from __future__ import annotations

import struct
from collections.abc import Mapping, Sequence
from enum import IntEnum
from typing import Any, Final

import msgspec

from wubaiji.domain.enums import Visual3DMode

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

    @classmethod
    def encode_cmd_set_environment(
        cls,
        *,
        visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA,
        soft_kuwahara: bool = False,
        hdr_preview: bool = True,
        instant: bool = False,
        mode_transition_override: float = -1.0,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        b.start_table(3)
        b.add_u8(0, int(visual_mode), default=0, force=True)
        b.add_bool(1, bool(soft_kuwahara), default=False, force=True)
        b.add_bool(2, bool(hdr_preview), default=True, force=True)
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
                    data["visual_mode"] = env_tbl.u8(0, 0)
                    data["soft_kuwahara"] = env_tbl.bool(1, False)
                    data["hdr_preview"] = env_tbl.bool(2, True)
                data["mode_transition_instant"] = body.bool(1, False)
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
    "WB3D_FILE_IDENTIFIER",
    "WB3D_SCHEMA_VERSION",
    "CommandPayloadKind",
    "DecodedWb3dEnvelope",
    "EventPayloadKind",
    "QueryPayloadKind",
    "QueryReplyPayloadKind",
    "Wb3dWireCodec",
    "WirePayloadKind",
]
