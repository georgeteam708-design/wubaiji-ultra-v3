"""Internal Win32 HWND surface widget, typed input packets, and catalog specs for `Dx12ViewportWidget`."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from wubaiji.domain.enums import Visual3DMode
from wubaiji.ui.theme.tokens import BLENDER_DARK_CANVAS_TOKENS, RHINE_PALETTE

# Matches `WubaijiInputKind` in `native/include/wubaiji_abi.h`
INPUT_POINTER_MOVE: Final[int] = 0
INPUT_POINTER_DOWN: Final[int] = 1
INPUT_POINTER_UP: Final[int] = 2
INPUT_POINTER_CANCEL: Final[int] = 3
INPUT_WHEEL: Final[int] = 4
INPUT_KEY: Final[int] = 5
INPUT_DROP: Final[int] = 6
INPUT_FOCUS: Final[int] = 7

VISUAL_MODE_ITEMS: Final[tuple[tuple[Visual3DMode, str], ...]] = (
    (Visual3DMode.FANTASY_AAA, "3A 幻想"),
    (Visual3DMode.STYLIZED_2D_GRAPHIC, "2D 平面"),
    (Visual3DMode.ANIME_GENSHIN, "原神卡通"),
)

_VISUAL_MODE_PILL_SPECS: Final[tuple[tuple[Visual3DMode, str, str, str, str], ...]] = (
    (Visual3DMode.FANTASY_AAA, "fantasy_aaa", "3A 幻想", "sparkles", "3A 写实幻想渲染"),
    (Visual3DMode.STYLIZED_2D_GRAPHIC, "stylized_2d_graphic", "2D 平面", "vector", "2D 平面 · SketchUp / 明日方舟"),
    (Visual3DMode.ANIME_GENSHIN, "anime_genshin", "原神卡通", "palette", "3D 赛璐璐卡通 · 原神风格"),
)

CAMERA_STAGE_PRESETS: Final[tuple[tuple[str, str], ...]] = (
    ("全景总览", "overview"),
    ("水幕正面", "front"),
    ("喷嘴特写", "closeup"),
    ("顶视图", "top"),
    ("右视图", "right"),
)

SNAP_PRESETS: Final[tuple[tuple[str, float, float], ...]] = (
    ("吸附:关", 0.0, 0.0),
    ("0.1m / 5°", 0.1, 5.0),
    ("0.5m / 15°", 0.5, 15.0),
    ("1.0m / 45°", 1.0, 45.0),
)

CATEGORY_VISIBILITY_SPECS: Final[tuple[tuple[str, str], ...]] = (
    ("lights", "灯光"),
    ("lasers", "激光"),
    ("drones", "无人机"),
    ("fireworks", "烟火"),
    ("projectors", "投影"),
    ("models", "模型"),
)

GIZMO_TOOL_SPECS: Final[tuple[tuple[str, str, str], ...]] = (
    ("select", "pointer", "选择对象 (Q)"),
    ("move", "arrows-move", "移动变换 (G)"),
    ("rotate", "rotate-clockwise", "旋转变换 (R)"),
    ("scale", "arrows-diagonal", "缩放变换 (S)"),
)

TOOL_MODE_WIRE_IDS: Final[dict[str, int]] = {
    "select": 0,
    "move": 1,
    "rotate": 2,
    "scale": 3,
    "place": 4,
    "cad": 5,
}

# Maps UI preset keys in `CAMERA_STAGE_PRESETS` -> `(wire CameraPreset int, frame_all, frame_selection)`
CAMERA_PRESET_WIRE_MAP: Final[dict[str, tuple[int | None, bool, bool]]] = {
    "perspective": (0, False, False),
    "top": (1, False, False),
    "front": (2, False, False),
    "right": (3, False, False),
    "back": (4, False, False),
    "left": (5, False, False),
    "bottom": (6, False, False),
    "iso": (7, False, False),
    "overview": (8, True, False),
    "closeup": (None, False, True),
}


class _CompactWb3dWriter:
    """Data-driven little-endian FlatBuffers encoder for `"WB3D"` viewport commands."""

    def __init__(self) -> None:
        self._buf = bytearray(256)
        self._head = len(self._buf)
        self._align = 1

    def _offset(self) -> int:
        return len(self._buf) - self._head

    def _prepend(self, raw: bytes) -> None:
        n = len(raw)
        if self._head < n:
            old_len = len(self._buf)
            new_len = max(old_len * 2, old_len + n + 64)
            grown = bytearray(new_len)
            tail = old_len - self._head
            new_head = new_len - tail
            grown[new_head:] = self._buf[self._head :]
            self._buf = grown
            self._head = new_head
        self._head -= n
        self._buf[self._head : self._head + n] = raw

    def _align_for(self, size: int, extra: int = 0) -> None:
        if size > self._align:
            self._align = size
        pad = (-(self._offset() + extra)) & (size - 1)
        if pad:
            self._prepend(b"\x00" * pad)

    def write_string(self, text: str) -> int:
        raw = text.encode("utf-8")
        self._align_for(1)
        self._prepend(b"\x00")
        self._align_for(4, len(raw))
        self._prepend(raw)
        self._align_for(4)
        self._prepend(struct.pack("<I", len(raw)))
        return self._offset()

    def write_table(self, fields: tuple[tuple[int, str, Any], ...]) -> int:
        prepared: list[tuple[int, str, Any]] = [
            (slot, "off", self.write_string(str(val))) if kind == "str" else (slot, kind, val)
            for slot, kind, val in fields
        ]
        end_off = self._offset()
        slot_pos: dict[int, int] = {}
        fmt_map = {"bool": ("<B", 1), "u8": ("<B", 1), "u32": ("<I", 4), "u64": ("<Q", 8), "f32": ("<f", 4)}
        for slot, kind, val in prepared:
            if kind == "off":
                if val:
                    self._align_for(4)
                    self._prepend(struct.pack("<I", self._offset() - int(val) + 4))
                    slot_pos[slot] = self._offset()
            else:
                fmt, align = fmt_map[kind]
                self._align_for(align)
                raw_val = (1 if val else 0) if kind == "bool" else val
                self._prepend(struct.pack(fmt, raw_val))
                slot_pos[slot] = self._offset()

        self._align_for(4)
        self._prepend(b"\x00\x00\x00\x00")
        table_off = self._offset()
        n_slots = max(slot_pos.keys(), default=-1) + 1
        self._align_for(2, 4 + 2 * n_slots)
        for idx in range(n_slots - 1, -1, -1):
            rel = (table_off - slot_pos[idx]) if idx in slot_pos else 0
            self._prepend(struct.pack("<H", rel))
        self._prepend(struct.pack("<HH", 4 + 2 * n_slots, table_off - end_off))
        vt_off = self._offset()
        tbl_idx = len(self._buf) - table_off
        struct.pack_into("<i", self._buf, tbl_idx, vt_off - table_off)
        return table_off

    def finish_command(self, kind_id: int, payload_off: int, *, token: str = "main", command_id: int = 1) -> bytes:
        tok_off = self.write_string(token) if token else 0
        cmd_off = self.write_table(
            ((0, "u64", command_id), (1, "off", tok_off), (2, "u8", kind_id), (3, "off", payload_off))
        )
        env_off = self.write_table(((0, "u32", 3), (1, "u8", 1), (2, "off", cmd_off)))
        self._align_for(self._align, 8)
        self._prepend(b"WB3D")
        self._prepend(struct.pack("<I", self._offset() - env_off + 4))
        return bytes(self._buf[self._head :])


def encode_cmd_set_camera_bookmark(
    *,
    store_key: str = "",
    recall_key: str = "",
    preset: int | None = None,
    frame_all: bool = False,
    frame_selection: bool = False,
    token: str = "main",
    command_id: int = 1,
) -> bytes:
    """Encode `"WB3D"` `CmdSetCamera` covering presets, framing, and store/recall bookmarks."""
    writer = _CompactWb3dWriter()
    fields: list[tuple[int, str, Any]] = []
    if preset is not None:
        fields.append((1, "bool", True))
        fields.append((2, "u8", int(preset)))
    if frame_all:
        fields.append((3, "bool", True))
    if frame_selection:
        fields.append((4, "bool", True))
    if store_key:
        fields.append((7, "str", store_key))
    if recall_key:
        fields.append((8, "str", recall_key))
    payload_off = writer.write_table(tuple(fields))
    return writer.finish_command(6, payload_off, token=token, command_id=command_id)


def compute_overlays_mask(overlays: Mapping[str, bool]) -> int:
    """Encode `{grid, frustums, hud}` toggles into the C++ `CmdSetViewportTools.overlays_mask` bitmask."""
    grid = bool(overlays.get("grid", True))
    frustums = bool(overlays.get("frustums", True))
    hud = bool(overlays.get("hud", True))
    mask = 4 | 16 | 32  # showGizmos | showAxisGizmo | showSelectionOutline
    if grid or frustums or hud:
        mask |= 1  # showOverlays
    if grid:
        mask |= 2  # showGrid
    if hud:
        mask |= 8 | 128  # showGuides | showFrameTiming
    if frustums:
        mask |= 64  # showFrustums
    return mask


def compute_category_visibility_mask(categories: Mapping[str, bool]) -> int:
    """Encode `{lights, lasers, drones, fireworks, projectors, models}` into C++ 6-bit mask."""
    order = ("lights", "lasers", "drones", "fireworks", "projectors", "models")
    mask = 0
    for bit, key in enumerate(order):
        if bool(categories.get(key, True)):
            mask |= 1 << bit
    return mask


def encode_cmd_set_viewport_tools(
    *,
    tool: str | None = None,
    transform_space: str | None = None,
    cad_precision_m: float | None = None,
    overlays_mask: int | None = None,
    category_visibility_mask: int | None = None,
    token: str = "main",
    command_id: int = 1,
) -> bytes:
    """Encode `"WB3D"` `CmdSetViewportTools` matching `wire_bridge.cpp` field indices."""
    writer = _CompactWb3dWriter()
    fields: list[tuple[int, str, Any]] = []
    if tool is not None:
        fields.append((0, "bool", True))
        fields.append((1, "u8", TOOL_MODE_WIRE_IDS.get(tool, 0)))
    if transform_space is not None:
        fields.append((3, "bool", True))
        fields.append((4, "u8", 1 if transform_space == "local" else 0))
    if cad_precision_m is not None:
        fields.append((7, "bool", True))
        fields.append((8, "f32", max(0.0, float(cad_precision_m))))
    if overlays_mask is not None:
        fields.append((9, "bool", True))
        fields.append((10, "u32", int(overlays_mask) & 0xFFFFFFFF))
    if category_visibility_mask is not None:
        fields.append((11, "bool", True))
        fields.append((12, "u32", int(category_visibility_mask) & 0xFFFFFFFF))
    payload_off = writer.write_table(tuple(fields))
    return writer.finish_command(9, payload_off, token=token, command_id=command_id)


@dataclass(frozen=True, slots=True)
class ViewportInputPacket:
    """Typed viewport input payload mirroring `WubaijiViewportInput` (zero JS strings)."""

    kind: int
    modifiers: int = 0
    button_or_pressed: int = -1
    buttons_or_repeat: int = 0
    x: float = 0.0
    y: float = 0.0
    delta_x: float = 0.0
    delta_y: float = 0.0
    text_or_key: str = ""


def _qt_modifiers_mask(mods: Qt.KeyboardModifier) -> int:
    mask = 0
    if mods & Qt.KeyboardModifier.ShiftModifier:
        mask |= 1
    if mods & Qt.KeyboardModifier.ControlModifier:
        mask |= 2
    if mods & Qt.KeyboardModifier.AltModifier:
        mask |= 4
    if mods & Qt.KeyboardModifier.MetaModifier:
        mask |= 8
    return mask


def _qt_button_index(button: Qt.MouseButton) -> int:
    if button == Qt.MouseButton.LeftButton:
        return 0
    if button == Qt.MouseButton.MiddleButton:
        return 1
    if button == Qt.MouseButton.RightButton:
        return 2
    return -1


def _qt_buttons_mask(buttons: Qt.MouseButton) -> int:
    mask = 0
    if buttons & Qt.MouseButton.LeftButton:
        mask |= 1
    if buttons & Qt.MouseButton.RightButton:
        mask |= 2
    if buttons & Qt.MouseButton.MiddleButton:
        mask |= 4
    return mask


class _ResponsiveToolbarBar(QWidget):
    """Fixed-height horizontal toolbar with non-blocking minimum width for responsive collapsing."""

    def __init__(self, height_px: int = 34, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar_height = height_px
        self.setFixedHeight(height_px)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self._bar_height)


class _NativeHwndSurface(QWidget):
    """Child surface holding the stable Win32 HWND and forwarding typed input events."""

    input_emitted = Signal(object)
    viewport_resized = Signal(int, int, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("dx12_native_hwnd_surface")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._live_dx12: bool = False
        self._status_headline: str = "三维视口 · 就绪"
        self._status_detail: str = "正在等待原生三维渲染管线初始化"
        self._native_hwnd_allocated: bool = False

    def set_live_dx12(self, live: bool, *, headline: str = "", detail: str = "") -> None:
        self._live_dx12 = bool(live)
        if headline:
            self._status_headline = headline
        if detail:
            self._status_detail = detail
        if self._live_dx12 and not self._native_hwnd_allocated:
            self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
            self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen, True)
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
            self._native_hwnd_allocated = True
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen, self._live_dx12)
            self.update()

    def native_hwnd(self) -> int:
        if not self._native_hwnd_allocated:
            self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
            self._native_hwnd_allocated = True
        return int(self.winId())

    def physical_metrics(self) -> tuple[int, int, float]:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        phys_w = max(1, round(self.width() * dpr))
        phys_h = max(1, round(self.height() * dpr))
        return phys_w, phys_h, dpr

    def paintEngine(self) -> Any:  # noqa: N802
        if self._live_dx12:
            return None
        return super().paintEngine()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self._live_dx12:
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BLENDER_DARK_CANVAS_TOKENS["BG_EFFECT_DIM"]))
        painter.setPen(QColor(RHINE_PALETTE["glass_top"]))
        rect = self.rect().adjusted(24, 24, -24, -24)
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignCenter,
            f"{self._status_headline}\n{self._status_detail}",
        )
        painter.end()
        _ = event

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        phys_w, phys_h, dpr = self.physical_metrics()
        self.viewport_resized.emit(phys_w, phys_h, dpr)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        self.input_emitted.emit(
            ViewportInputPacket(
                kind=INPUT_POINTER_MOVE,
                modifiers=_qt_modifiers_mask(event.modifiers()),
                button_or_pressed=-1,
                buttons_or_repeat=_qt_buttons_mask(event.buttons()),
                x=float(pos.x()),
                y=float(pos.y()),
            )
        )
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = event.position()
        self.input_emitted.emit(
            ViewportInputPacket(
                kind=INPUT_POINTER_DOWN,
                modifiers=_qt_modifiers_mask(event.modifiers()),
                button_or_pressed=_qt_button_index(event.button()),
                buttons_or_repeat=_qt_buttons_mask(event.buttons()),
                x=float(pos.x()),
                y=float(pos.y()),
            )
        )
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        self.input_emitted.emit(
            ViewportInputPacket(
                kind=INPUT_POINTER_UP,
                modifiers=_qt_modifiers_mask(event.modifiers()),
                button_or_pressed=_qt_button_index(event.button()),
                buttons_or_repeat=_qt_buttons_mask(event.buttons()),
                x=float(pos.x()),
                y=float(pos.y()),
            )
        )
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        pos = event.position()
        delta = event.angleDelta()
        self.input_emitted.emit(
            ViewportInputPacket(
                kind=INPUT_WHEEL,
                modifiers=_qt_modifiers_mask(event.modifiers()),
                button_or_pressed=-1,
                buttons_or_repeat=_qt_buttons_mask(event.buttons()),
                x=float(pos.x()),
                y=float(pos.y()),
                delta_x=float(delta.x()),
                delta_y=float(delta.y()),
            )
        )
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        self.input_emitted.emit(
            ViewportInputPacket(
                kind=INPUT_KEY,
                modifiers=_qt_modifiers_mask(event.modifiers()),
                button_or_pressed=1,
                buttons_or_repeat=1 if event.isAutoRepeat() else 0,
                text_or_key=event.text() or str(event.key()),
            )
        )
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        self.input_emitted.emit(
            ViewportInputPacket(
                kind=INPUT_KEY,
                modifiers=_qt_modifiers_mask(event.modifiers()),
                button_or_pressed=0,
                buttons_or_repeat=1 if event.isAutoRepeat() else 0,
                text_or_key=event.text() or str(event.key()),
            )
        )
        super().keyReleaseEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        self.input_emitted.emit(ViewportInputPacket(kind=INPUT_FOCUS, button_or_pressed=1))
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        self.input_emitted.emit(ViewportInputPacket(kind=INPUT_FOCUS, button_or_pressed=0))
        super().focusOutEvent(event)
