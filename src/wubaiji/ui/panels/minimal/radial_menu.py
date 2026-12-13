"""Eight-sector clip wheel. All positions use logical pixels in the owning Qt window."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QHideEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.motion import SecondOrderDynamics, is_reduced_motion, shared_motion_clock
from wubaiji.ui.theme.painting import qcolor, ui_font

from .viewmodel import (
    DEAD_ZONE_PX,
    OBJECT_NAME_DIRECTION,
    OBJECT_NAME_PRIMARY,
    SPRING_INITIAL,
    SPRING_RATE,
    SPRING_TARGET,
    SPRING_ZETA,
    WHEEL_DIAMETER_PX,
    RadialMenuGeometry,
    RadialMenuStateMachine,
    RadialSector,
    Rect2D,
)


def _sector_wedge_path(angle_deg: float, half_span_deg: float, inner_r: float, outer_r: float) -> QPainterPath:
    """Create an annular arc wedge path centered at `(0, 0)`."""
    path = QPainterPath()
    # Qt arc angles are CCW from +X in degrees; screen math is CW (+Y down), so negate angle.
    qt_center = -float(angle_deg)
    start_qt = qt_center - float(half_span_deg)
    sweep_qt = 2.0 * float(half_span_deg)
    outer_box = QRectF(-outer_r, -outer_r, outer_r * 2.0, outer_r * 2.0)
    inner_box = QRectF(-inner_r, -inner_r, inner_r * 2.0, inner_r * 2.0)
    path.arcMoveTo(outer_box, start_qt)
    path.arcTo(outer_box, start_qt, sweep_qt)
    path.arcTo(inner_box, start_qt + sweep_qt, -sweep_qt)
    path.closeSubpath()
    return path


class RadialWheelWidget(QWidget):
    """Let a short timeline borrow space from its window without opening a popup."""

    def __init__(self, state_machine: RadialMenuStateMachine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sm = state_machine
        self._canvas = parent
        self._spring = SecondOrderDynamics(SPRING_RATE / math.tau, SPRING_ZETA, 0.0, initial=SPRING_TARGET)
        self._clock_token: int | None = None
        self._tracking = False
        if parent is not None:
            parent.destroyed.connect(self._canvas_destroyed)

        self.setObjectName(OBJECT_NAME_PRIMARY)
        self.setAccessibleName("时间线片段轮盘")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    @property
    def scale_factor(self) -> float:
        return max(1, self.width()) / WHEEL_DIAMETER_PX

    def move_pointer(self, pos: QPointF) -> None:
        """Use the settled radius so the reveal never changes the chosen rate or group count."""
        canvas, host = self._canvas, self.parentWidget()
        if canvas is None or host is None or not self.isVisible() or not self._sm.is_open:
            return
        ox, oy = self._sm.origin
        # A shifted center must not turn a stationary press (or hand jitter) into a commit.
        if not self._tracking and math.hypot(pos.x() - ox, pos.y() - oy) < DEAD_ZONE_PX * self.scale_factor:
            return
        self._tracking = True
        relative = canvas.mapTo(host, pos) - QRectF(self.geometry()).center()
        self._sm.move_pointer(ox + relative.x() / self.scale_factor, oy + relative.y() / self.scale_factor)

    def sync_overlay(self, origin_local: QPointF) -> None:
        """Keep the entire wheel inside the window even in a collapsed timeline dock."""
        canvas = self._canvas
        if canvas is None or not canvas.isVisible() or not self._sm.is_open:
            self.close_overlay()
            return
        name = OBJECT_NAME_DIRECTION if self._sm.in_subring else OBJECT_NAME_PRIMARY
        if self.objectName() != name:
            self.setObjectName(name)
            self.setAccessibleName("过渡方向轮盘" if self._sm.in_subring else "时间线片段轮盘")
        host = canvas.window()
        origin = canvas.mapTo(host, origin_local)
        bounds = Rect2D(0, 0, host.width(), host.height())
        placed = RadialMenuGeometry.clamp_wheel_bounds(bounds, origin.x(), origin.y())
        if placed.width <= 0.0:
            self._sm.close()
            self.close_overlay()
            return
        if self.parentWidget() is not host:
            self.setParent(host)
        self.setGeometry(QRect(round(placed.x), round(placed.y), round(placed.width), round(placed.height)))
        if self.isHidden():
            self._tracking = False
            instant = is_reduced_motion()
            self._spring.reset(SPRING_TARGET if instant else SPRING_INITIAL)
            self.show()
            self.raise_()
            if not instant:
                self._clock_token = shared_motion_clock().register(self._step_spring)
        self.update()

    def close_overlay(self) -> None:
        self.hide()
        if self._canvas is not None and self.parentWidget() is not self._canvas:
            self.setParent(self._canvas)

    def _canvas_destroyed(self) -> None:
        # A dock can disappear while the wheel is temporarily owned by the main window.
        self._canvas = None
        self._sm.close()
        self._stop_reveal()
        self.deleteLater()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._stop_reveal()
        super().hideEvent(event)

    def _stop_reveal(self) -> None:
        if self._clock_token is not None:
            shared_motion_clock().unregister(self._clock_token)
            self._clock_token = None

    def _step_spring(self, dt: float) -> None:
        _, _, settled = self._spring.step(SPRING_TARGET, dt, settle_eps=0.001)
        if settled:
            self._stop_reveal()
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        if not self._sm.is_open:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(self.width() * 0.5, self.height() * 0.5)
        scale = self.scale_factor * self._spring.y
        painter.scale(scale, scale)

        self._paint_dial(painter)
        label = ui_font(10.5)
        strong = ui_font(10.5, bold=True)
        for sector in self._sm.active_sectors:
            hit = self._sm.active_hit
            active = hit is not None and hit.sector == sector
            painter.setFont(strong if active else label)
            self._paint_label(painter, sector, active)
        self._paint_center(painter)
        painter.end()

    def _paint_dial(self, painter: QPainter) -> None:
        outer = WHEEL_DIAMETER_PX / 2 - RadialMenuGeometry.cushion_px
        hub = 60.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("shadow_soft", 42))
        painter.drawEllipse(QPointF(0, 3), outer + 1, outer + 1)
        painter.setPen(QPen(qcolor("border"), 1.2))
        painter.setBrush(qcolor("surface", 251))
        painter.drawEllipse(QPointF(), outer, outer)

        half_span = 180.0 / len(self._sm.active_sectors)
        hit = self._sm.active_hit
        if hit is not None and hit.sector is not None:
            angle = hit.sector.angle_deg
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor("selected_soft"))
            painter.drawPath(_sector_wedge_path(angle, half_span, hub, outer - 1))
            painter.setBrush(qcolor("brand_orange"))
            painter.drawPath(_sector_wedge_path(angle, half_span, outer - 6, outer - 1))

        painter.setPen(QPen(qcolor("hairline"), 1))
        for sector in self._sm.active_sectors:
            angle = sector.angle_deg + half_span
            start = RadialMenuGeometry.radial_point(angle, hub)
            end = RadialMenuGeometry.radial_point(angle, outer - 1)
            painter.drawLine(QPointF(*start), QPointF(*end))
        painter.setBrush(qcolor("panel"))
        painter.drawEllipse(QPointF(), hub, hub)

    def _paint_label(self, painter: QPainter, sector: RadialSector, active: bool) -> None:
        tile = RadialMenuGeometry.tile_rect(sector.angle_deg)
        rect = QRectF(tile.x, tile.y, tile.width, tile.height)
        painter.setPen(qcolor("accent" if active else "ink"))
        text = painter.fontMetrics().elidedText(sector.label, Qt.TextElideMode.ElideRight, int(rect.width() - 6))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
        checked = self._sm.checked_direction if self._sm.in_subring else self._sm.checked_action
        if checked == sector.action_id:
            center = rect.center()
            painter.setPen(QPen(qcolor("accent"), 2.5))
            painter.drawLine(center + QPointF(-9, 15), center + QPointF(9, 15))

    def _paint_center(self, painter: QPainter) -> None:
        hit = self._sm.active_hit
        if hit is None or hit.sector is None:
            title, hint = ("过渡方向", "回中返回") if self._sm.in_subring else ("片段操作", "松开取消")
        else:
            title = hit.preview_caption or hit.sector.label
            hint = "继续拖动" if hit.sector.action_id == "direction" else "松开应用"
            point = RadialMenuGeometry.radial_point(hit.sector.angle_deg, 55.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor("accent"))
            painter.drawEllipse(QPointF(*point), 3.5, 3.5)

        painter.setFont(ui_font(11.0, bold=True))
        painter.setPen(qcolor("ink"))
        painter.drawText(QRectF(-49, -23, 98, 24), Qt.AlignmentFlag.AlignCenter, title)
        painter.setFont(ui_font(9.0))
        painter.setPen(qcolor("muted"))
        painter.drawText(QRectF(-44, 3, 88, 20), Qt.AlignmentFlag.AlignCenter, hint)


__all__ = ["RadialWheelWidget"]
