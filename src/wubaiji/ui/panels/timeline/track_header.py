"""Polymorphic HiDPI QPainter Warm-Ivory Track Header Column.

Renders per-track accent stripe, kind badge, FL-style M/S/R/L LEDs, Move-in-Dry indicator,
expandable sub-lane toggle, and drag-and-drop track reordering (ZERO hardcoded hexes).
"""

from __future__ import annotations

from typing import Final, override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import qcolor

from ._workbench import visible_track_rows
from .viewmodel import TimelineViewModel, TrackLaneRow

HEADER_WIDTH_PX: Final[int] = 206
STRIPE_WIDTH_PX: Final[float] = 4.0
BTN_SIZE_PX: Final[float] = 19.0
BTN_GAP_PX: Final[float] = 3.0
STACKED_HEIGHT: Final[int] = 46
_BUTTON_HINTS: Final = {
    "M": "静音",
    "S": "独奏",
    "R": "准备录制",
    "L": "锁定轨道",
    "MID": "干态预移",
    "EXP": "展开或收起子轨道",
}


class TrackHeaderWidget(QWidget):
    """HiDPI QPainter track header column synced 1:1 with `TimelineViewModel.track_rows()`."""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._drag_track_id: str | None = None
        self._drag_target_index: int | None = None
        self.setObjectName("timelineTrackHeader")
        self.setFixedWidth(HEADER_WIDTH_PX)
        self.setMouseTracking(True)
        self._unsub = vm.subscribe(self.update)
        self.destroyed.connect(self._unsub)

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _button_rects(self, row: TrackLaneRow, y_screen: float) -> dict[str, QRectF]:
        by = y_screen + row.base_height - BTN_SIZE_PX - 5.0
        bx = 12.0
        if row.base_height < STACKED_HEIGHT:
            by = y_screen + (row.base_height - BTN_SIZE_PX) / 2.0
            bx = float(self.width()) - 26.0 - 4.0 * (BTN_SIZE_PX + BTN_GAP_PX)
            if row.supports_move_in_dry:
                bx -= 39.0
        rects: dict[str, QRectF] = {}
        for code in ("M", "S", "R", "L"):
            rects[code] = QRectF(bx, by, BTN_SIZE_PX, BTN_SIZE_PX)
            bx += BTN_SIZE_PX + BTN_GAP_PX
        if row.supports_move_in_dry:
            rects["MID"] = QRectF(bx + 2.0, by, 34.0, BTN_SIZE_PX)
        rects["EXP"] = QRectF(float(self.width()) - 26.0, by, BTN_SIZE_PX, BTN_SIZE_PX)
        return rects

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        row = self._vm.row_at_y(pos.y())
        if row is None:
            return
        y_screen = float(row.y_top) - self._vm.viewport.scroll_y_px
        for code, rect in self._button_rects(row, y_screen).items():
            if rect.contains(pos):
                self._dispatch_button(row.track.id, code)
                event.accept()
                return
        self._vm.select_track(row.track.id, additive=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
        self._drag_track_id = row.track.id
        self._drag_target_index = row.index
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_track_id is None:
            pos = event.position()
            row = self._vm.row_at_y(pos.y())
            code, hint = "", ""
            if row is not None:
                rects = self._button_rects(row, row.y_top - self._vm.viewport.scroll_y_px)
                code = next((name for name, rect in rects.items() if rect.contains(pos)), "")
                kind = f"U{row.track.primary_universe}" if row.supports_dmx else row.kind.value.upper()
                hint = _BUTTON_HINTS.get(code, f"{row.track.name} · {row.display_name} · {kind}")
            self.setCursor(Qt.CursorShape.PointingHandCursor if code else Qt.CursorShape.ArrowCursor)
            self.setToolTip(hint)
            super().mouseMoveEvent(event)
            return
        row = self._vm.row_at_y(event.position().y())
        if row is not None and row.index != self._drag_target_index:
            self._drag_target_index = row.index
            self.update()
        event.accept()

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.pixelDelta().y() or round(event.angleDelta().y() * 0.45)
        maximum = self._vm.total_content_height_px() - self.height()
        if delta and maximum > 0:
            self._vm.set_scroll(scroll_y_px=min(maximum, self._vm.viewport.scroll_y_px - delta))
            event.accept()
            return
        super().wheelEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_track_id is not None:
            tid = self._drag_track_id
            target = self._drag_target_index
            self._drag_track_id = None
            self._drag_target_index = None
            if target is not None:
                self._vm.reorder_track(tid, target)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _dispatch_button(self, track_id: str, code: str) -> None:
        actions = {
            "M": self._vm.toggle_mute,
            "S": self._vm.toggle_solo,
            "R": self._vm.toggle_arm,
            "L": self._vm.toggle_lock,
            "MID": self._vm.toggle_move_in_dry,
            "EXP": self._vm.toggle_sublane_expand,
        }
        fn = actions.get(code)
        if fn is not None:
            fn(track_id)

    @override
    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        scroll_y = self._vm.viewport.scroll_y_px
        painter.fillRect(QRectF(0.0, 0.0, w, h), qcolor("panel"))

        selected_tracks = set(self._vm.selected_track_ids)
        for row in visible_track_rows(self._vm.track_rows(), scroll_y, h):
            y0 = float(row.y_top) - scroll_y
            self._paint_row(painter, row, y0, w, row.track.id in selected_tracks)

        if self._drag_track_id is not None and self._drag_target_index is not None:
            rows = self._vm.track_rows()
            if 0 <= self._drag_target_index < len(rows):
                iy = float(rows[self._drag_target_index].y_top) - scroll_y
                painter.setPen(QPen(qcolor("brand_orange"), 2.5))
                painter.drawLine(QPointF(0.0, iy), QPointF(w, iy))

        painter.setPen(QPen(qcolor("border"), 1.0))
        painter.drawLine(QPointF(w - 0.5, 0.0), QPointF(w - 0.5, h))
        painter.end()

    def _paint_row(self, painter: QPainter, row: TrackLaneRow, y0: float, w: float, is_selected: bool) -> None:
        base_rect = QRectF(0.0, y0, w, float(row.base_height))
        bg_token = "hold_bg" if is_selected else ("surface" if row.index % 2 == 0 else "panel")
        painter.fillRect(base_rect, qcolor(bg_token))
        painter.fillRect(QRectF(0.0, y0, STRIPE_WIDTH_PX, float(row.total_height)), QColor(row.accent_color))

        rects = self._button_rects(row, y0)
        compact = row.base_height < STACKED_HEIGHT
        title_rect = QRectF(10.0, y0 + 2.0, w - 72.0, 18.0)
        if compact:
            title_rect = QRectF(10.0, y0, rects["M"].left() - 14.0, float(row.base_height))
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(is_selected)
        painter.setFont(font)
        painter.setPen(qcolor("ink"))
        title = painter.fontMetrics().elidedText(row.track.name, Qt.TextElideMode.ElideRight, int(title_rect.width()))
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignVCenter, title)

        if not compact:
            font.setPixelSize(11)
            font.setBold(False)
            painter.setFont(font)
            text = f"U{row.track.primary_universe}" if row.supports_dmx else row.kind.value.upper()
            badge = QRectF(w - 60.0, y0 + 2.0, 52.0, 18.0)
            painter.setPen(qcolor("muted"))
            text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(badge.width()))
            painter.drawText(badge, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)

        states = {
            "M": (row.track.muted, "status_err"),
            "S": (row.track.solo, "fl_led_solo"),
            "R": (row.armed, "fl_playhead"),
            "L": (row.locked, "SELECT_BLUE"),
            "MID": (row.track.move_in_dry, "fl_led_on"),
            "EXP": (row.expanded, "accent"),
        }
        btn_font = QFont(self.font())
        btn_font.setPixelSize(11)
        btn_font.setBold(True)
        painter.setFont(btn_font)
        for code, rect in rects.items():
            active, active_token = states[code]
            painter.setBrush(qcolor(active_token if active else "input"))
            painter.setPen(QPen(qcolor(active_token if active else "border"), 1.0))
            painter.drawRoundedRect(rect, 4.0, 4.0)
            painter.setPen(qcolor("glass_top" if active else "muted"))
            glyph = ("▾" if row.expanded else "▸") if code == "EXP" else ("干移" if code == "MID" else code)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)

        sub_y = y0 + row.base_height
        sub_font = QFont(self.font())
        sub_font.setPixelSize(11)
        painter.setFont(sub_font)
        for sub in row.sublanes:
            sub_rect = QRectF(STRIPE_WIDTH_PX, sub_y, w - STRIPE_WIDTH_PX, float(sub.height_px))
            painter.fillRect(sub_rect, qcolor("input"))
            painter.setPen(qcolor("muted"))
            painter.drawText(
                sub_rect.adjusted(10.0, 0.0, -6.0, 0.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(f"↳ {sub.label}", Qt.TextElideMode.ElideRight, int(w - 22)),
            )
            painter.setPen(QPen(qcolor("lane_grid"), 1.0))
            painter.drawLine(QPointF(STRIPE_WIDTH_PX, sub_y), QPointF(w, sub_y))
            sub_y += sub.height_px

        painter.setPen(QPen(qcolor("border"), 1.0))
        painter.drawLine(QPointF(0.0, y0 + row.total_height - 0.5), QPointF(w, y0 + row.total_height - 0.5))


__all__ = ["HEADER_WIDTH_PX", "TrackHeaderWidget"]
