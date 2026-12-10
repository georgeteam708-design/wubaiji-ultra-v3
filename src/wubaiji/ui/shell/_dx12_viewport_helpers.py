"""Internal Win32 HWND surface widget, typed input packets, and catalog specs for `Dx12ViewportWidget`."""

from __future__ import annotations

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
