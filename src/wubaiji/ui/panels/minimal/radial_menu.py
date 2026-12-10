"""HiDPI QPainter Liquid Glass 8-sector radial menu (`minimalTimelineWheel`).

100% parity with `feature_ui_parity_manifest.json`:
- Diameter `394px`, cushion `8px`, tile orbit `126.0px`, tile `121x34px`, dead zone `18.0px`
- Frosted pill tiles, animated spring reveal (`initial=0.91 -> target=1.0`), active wedge arc,
  dead-zone center cancel disc, and seamless 8-direction secondary sub-ring (`minimalTimelineDirectionWheel`)
- Pure PySide6 + QPainter consuming centralized `ui/theme/painting.py` tokens
  (ZERO hardcoded `#RRGGBB`, ZERO inline QSS, ZERO QGraphicsView)
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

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
    """Non-activating HiDPI QPainter Liquid Glass 8-sector radial overlay."""

    def __init__(self, state_machine: RadialMenuStateMachine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._sm = state_machine
        self._reveal: float = SPRING_TARGET
        self._reveal_vel: float = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(8)  # UI-only ~120Hz spring reveal; stops once settled
        self._anim_timer.timeout.connect(self._step_spring)

        self.setObjectName(OBJECT_NAME_PRIMARY)
        self.setAccessibleName("时间线片段轮盘")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()

    @property
    def scale_factor(self) -> float:
        return max(0.1, float(self.width()) / float(WHEEL_DIAMETER_PX))

    def sync_overlay(self, origin_local: QPointF) -> None:
        """Position and reveal the overlay clamped inside parent bounds."""
        parent = self.parentWidget()
        if parent is None or not self._sm.is_open:
            self.close_overlay()
            return
        self.setObjectName(OBJECT_NAME_DIRECTION if self._sm.in_subring else OBJECT_NAME_PRIMARY)
        self.setAccessibleName("过渡方向轮盘" if self._sm.in_subring else "时间线片段轮盘")

        prect = parent.rect()
        bounds = Rect2D(float(prect.left()), float(prect.top()), float(prect.width()), float(prect.height()))
        placed = RadialMenuGeometry.clamp_wheel_bounds(bounds, origin_local.x(), origin_local.y())
        if placed.width <= 0.0:
            return
        was_hidden = not self.isVisible()
        self.setGeometry(QRect(round(placed.x), round(placed.y), round(placed.width), round(placed.height)))
        if was_hidden:
            self._reveal = SPRING_INITIAL
            self._reveal_vel = 0.0
            self.show()
            self.raise_()
            self._anim_timer.start()
        self.update()

    def close_overlay(self) -> None:
        self._anim_timer.stop()
        self.hide()

    def _step_spring(self) -> None:
        dt = 0.008
        omega = SPRING_RATE
        zeta = SPRING_ZETA
        acc = (omega * omega) * (SPRING_TARGET - self._reveal) - 2.0 * zeta * omega * self._reveal_vel
        self._reveal_vel += acc * dt
        self._reveal += self._reveal_vel * dt
        if abs(SPRING_TARGET - self._reveal) < 0.002 and abs(self._reveal_vel) < 0.01:
            self._reveal = SPRING_TARGET
            self._reveal_vel = 0.0
            self._anim_timer.stop()
        self.update()

    # ── HiDPI Liquid Glass Rendering ─────────────────────────────────────────

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        if not self._sm.is_open:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(self.width() * 0.5, self.height() * 0.5)
        scale = self.scale_factor * min(1.02, max(0.5, self._reveal))
        painter.scale(scale, scale)

        self._paint_guide_ring(painter)
        for sector in self._sm.active_sectors:
            self._paint_tile(painter, sector)
        self._paint_center_disc(painter)
        painter.end()

    def _paint_guide_ring(self, painter: QPainter) -> None:
        painter.setBrush(qcolor("surface", 72))
        painter.setPen(QPen(qcolor("muted", 155), 1.1))
        painter.drawEllipse(QPointF(0.0, 0.0), 76.0, 76.0)

        for sector in self._sm.active_sectors:
            p0 = RadialMenuGeometry.radial_point(sector.angle_deg, 69.0)
            p1 = RadialMenuGeometry.radial_point(sector.angle_deg, 78.0)
            painter.drawLine(QPointF(*p0), QPointF(*p1))

        hit = self._sm.active_hit
        if hit is not None and hit.sector is not None and not hit.in_dead_zone:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor("rim_warm"))
            painter.drawPath(_sector_wedge_path(hit.sector.angle_deg, 15.0, 73.0, 80.0))

            sp0 = RadialMenuGeometry.radial_point(hit.sector.angle_deg, 55.0)
            sp1 = RadialMenuGeometry.radial_point(hit.sector.angle_deg, 92.0)
            painter.setPen(QPen(qcolor("accent"), 1.65))
            painter.drawLine(QPointF(*sp0), QPointF(*sp1))

            dx = self._sm.pointer[0] - self._sm.origin[0]
            dy = self._sm.pointer[1] - self._sm.origin[1]
            length = math.hypot(dx, dy)
            if length >= DEAD_ZONE_PX:
                clamped = min(94.0, length) / length
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor("accent"))
                painter.drawEllipse(QPointF(dx * clamped, dy * clamped), 2.8, 2.8)

    def _paint_tile(self, painter: QPainter, sector: RadialSector) -> None:
        hit = self._sm.active_hit
        active = hit is not None and hit.sector is not None and hit.sector.action_id == sector.action_id
        tr = RadialMenuGeometry.tile_rect(sector.angle_deg)
        rect = QRectF(tr.x, tr.y, tr.width, tr.height)

        # Soft drop shadow
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("shadow_soft", 44 if active else 28))
        painter.drawRoundedRect(rect.translated(0.0, 3.5), 12.0, 12.0)

        # Frosted pill tile body
        painter.setBrush(qcolor("selected_strong" if active else "surface"))
        painter.setPen(QPen(qcolor("accent" if active else "pill_border"), 1.9 if active else 1.0))
        painter.drawRoundedRect(rect, 12.0, 12.0)

        # Specular glass top highlight
        painter.setPen(QPen(qcolor("glass_top", 180), 1.0))
        painter.drawLine(QPointF(rect.left() + 10.0, rect.top() + 1.0), QPointF(rect.right() - 10.0, rect.top() + 1.0))

        # Sector badge dot + crisp label
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("ink" if active else "accent"))
        painter.drawEllipse(QPointF(rect.left() + 18.0, rect.center().y()), 4.0, 4.0)

        painter.setFont(ui_font(9.5, bold=active))
        painter.setPen(qcolor("ink"))
        painter.drawText(
            rect.adjusted(30.0, 0.0, -8.0, 0.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            sector.label,
        )

        # Checked state indicator dot
        checked_id = self._sm.checked_direction if self._sm.in_subring else self._sm.checked_action
        if checked_id and sector.action_id == checked_id:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor("accent"))
            painter.drawEllipse(QPointF(rect.right() - 9.0, rect.top() + 8.0), 2.8, 2.8)

    def _paint_center_disc(self, painter: QPainter) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("shadow_soft", 52))
        painter.drawEllipse(QPointF(0.0, 3.0), 53.0, 53.0)

        painter.setBrush(qcolor("surface"))
        painter.setPen(QPen(qcolor("hold_border"), 1.3))
        painter.drawEllipse(QPointF(0.0, 0.0), 51.0, 51.0)

        hit = self._sm.active_hit
        if hit is None or hit.sector is None or hit.in_dead_zone:
            title, hint = ("过渡方向", "回中返回") if self._sm.in_subring else ("片段操作", "回中取消")
        else:
            title = hit.preview_caption or hit.sector.label
            hint = "继续拖动" if hit.sector.action_id == "direction" else "松开应用"

        painter.setFont(ui_font(10.0, bold=True))
        painter.setPen(qcolor("ink"))
        painter.drawText(QRectF(-46.0, -14.0, 92.0, 22.0), Qt.AlignmentFlag.AlignCenter, title)

        painter.setFont(ui_font(8.0))
        painter.setPen(qcolor("muted"))
        painter.drawText(QRectF(-46.0, 10.0, 92.0, 18.0), Qt.AlignmentFlag.AlignCenter, hint)


__all__ = ["RadialWheelWidget"]
