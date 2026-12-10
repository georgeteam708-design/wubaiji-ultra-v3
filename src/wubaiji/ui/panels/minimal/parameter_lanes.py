"""BEYOND-style expandable Bezier curve & ARM parameter lanes inside MinimalTimeline.

Reuses the shared `BezierCurveEditorWidget(compact_lane_mode=True)` from
`wubaiji.ui.widgets.curve_editor` (ZERO duplicate Bezier painting, ZERO inline QSS,
ZERO hardcoded hex literals, ZERO QGraphicsView).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.effects import CurveMapping
from wubaiji.ui.theme.painting import mono_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.curve_editor import BezierCurveEditorWidget

from .viewmodel import (
    ParameterLaneRow,
    ParameterLanesViewModel,
    delete_curve_point,
    move_curve_point,
    shape_curve_segment,
)

LANE_ROW_HEIGHT_PX: Final[int] = 48


class BezierEnvelopeCanvas(BezierCurveEditorWidget):
    """Compact inline lane Bezier editor delegating rendering to `BezierCurveEditorWidget`."""

    curve_committed = Signal(object)
    value_previewed = Signal(float, float)

    def __init__(
        self,
        curve: CurveMapping,
        parent: QWidget | None = None,
        *,
        alternate: bool = False,
    ) -> None:
        super().__init__(
            curve,
            x_max=1.0,
            y_max=1.0,
            compact_lane_mode=True,
            alternate_bg=alternate,
            show_axes=True,
            show_footer=False,
            parent=parent,
        )
        self._dirty_during_drag = False
        self.setFixedHeight(LANE_ROW_HEIGHT_PX)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("拖动控制点/贝塞尔手柄调曲线，双击加点或切手柄，右键切换插值/删点")
        self.curve_changed.connect(self._on_base_curve_changed)

    def _on_base_curve_changed(self, updated: CurveMapping) -> None:
        self._dirty_during_drag = True
        idx = self._selected_idx
        if idx is not None and 0 <= idx < len(updated.points):
            pt = updated.points[idx]
            self.value_previewed.emit(pt.x, updated.evaluate(pt.x))

    def _segment_at(self, x: float) -> int:
        pts = self._curve.points
        for i in range(len(pts) - 1):
            if x <= pts[i + 1].x:
                return i
        return max(0, len(pts) - 2)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            # Allow `contextMenuEvent` to offer interpolation & delete actions cleanly.
            event.ignore()
            return
        self._dirty_during_drag = False
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        was_dragging = self._drag_target is not None
        super().mouseReleaseEvent(event)
        if was_dragging and self._dirty_during_drag:
            self._dirty_during_drag = False
            self.curve_committed.emit(self.curve())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        before = self.curve()
        super().mouseDoubleClickEvent(event)
        if self.curve() != before:
            self._dirty_during_drag = False
            self.curve_committed.emit(self.curve())

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        steps: dict[int, tuple[int, int]] = {
            int(Qt.Key.Key_Left): (-1, 0),
            int(Qt.Key.Key_Right): (1, 0),
            int(Qt.Key.Key_Up): (0, 1),
            int(Qt.Key.Key_Down): (0, -1),
        }
        delta = steps.get(event.key())
        cur = self.curve()
        if delta is None or not cur.points:
            super().keyPressEvent(event)
            return
        dx, dy = delta
        sel = self._selected_idx if self._selected_idx is not None else 0
        sel = max(0, min(len(cur.points) - 1, sel))
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._selected_idx = max(0, min(len(cur.points) - 1, sel + dx))
            self.update()
        else:
            pt = cur.points[sel]
            updated = move_curve_point(cur, sel, pt.x + dx * 0.01, pt.y + dy * 0.01)
            self._selected_idx = sel
            self.set_curve(updated, emit_signal=False)
            self.curve_committed.emit(updated)
        event.accept()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802
        pos = QPointF(event.pos())
        nx, _ = self._to_domain(pos)
        seg = self._segment_at(nx)
        hit = self._hit_test(pos)

        menu = QMenu(self)
        delete_act = None
        if hit is not None and hit[0] == "pt" and 0 < hit[1] < len(self._curve.points) - 1:
            delete_act = menu.addAction("删除关键帧")
            menu.addSeparator()

        modes = {
            "线性": "linear",
            "平滑贝塞尔": "smooth",
            "阶梯": "step",
            "指数缓入": "exponential",
        }
        act_map = {menu.addAction(lbl): mode for lbl, mode in modes.items()}
        chosen = menu.exec(event.globalPos())
        if chosen is None:
            return
        if delete_act is not None and chosen is delete_act and hit is not None:
            updated = delete_curve_point(self.curve(), hit[1])
            self._selected_idx = max(0, hit[1] - 1)
            self.set_curve(updated, emit_signal=False)
            self.curve_committed.emit(updated)
            return
        mode = act_map.get(chosen)
        if mode is not None:
            updated = shape_curve_segment(self.curve(), seg, mode)
            self.set_curve(updated, emit_signal=False)
            self.curve_committed.emit(updated)


class ParameterLanesWidget(QWidget):
    """Expandable BEYOND-style parameter lanes container with ARM toggles, live sliders & Bezier curves."""

    def __init__(self, vm: ParameterLanesViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setObjectName("minimalParameterLanes")
        set_widget_semantic_props(self, role="panel", density="compact", repolish=False)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 2, 0, 2)
        self._layout.setSpacing(2)
        self._unsub = vm.subscribe(self._rebuild_rows)
        self._rebuild_rows()

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _rebuild_rows(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

        rows = self._vm.rows()
        self.setVisible(bool(rows))
        for idx, row in enumerate(rows):
            self._layout.addWidget(self._build_row_widget(row, alternate=bool(idx % 2)))

    def _build_row_widget(self, row: ParameterLaneRow, *, alternate: bool) -> QWidget:
        host = QWidget(self)
        set_widget_semantic_props(host, role="channel-row", repolish=False)
        lay = QHBoxLayout(host)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(6)

        arm_btn = QPushButton("ARM", host)
        arm_btn.setCheckable(True)
        arm_btn.setChecked(row.armed)
        arm_btn.setFixedWidth(44)
        set_widget_semantic_props(
            arm_btn,
            role="pill",
            variant="danger" if row.armed else None,
            active=row.armed,
            repolish=False,
        )
        arm_btn.clicked.connect(lambda _=False, k=row.key: self._vm.toggle_arm(k))
        lay.addWidget(arm_btn)

        lbl = QLabel(row.label, host)
        lbl.setFixedWidth(82)
        set_widget_semantic_props(lbl, role="channel-name", repolish=False)
        lay.addWidget(lbl)

        val_lbl = QLabel(f"{row.live_value * 100.0:3.0f}%", host)
        val_lbl.setFixedWidth(36)
        val_lbl.setFont(mono_font(8))
        set_widget_semantic_props(val_lbl, role="readout", repolish=False)

        slider = QSlider(Qt.Orientation.Horizontal, host)
        slider.setRange(0, 1000)
        slider.setFixedWidth(78)
        slider.setValue(round(row.live_value * 1000))

        def _on_slider(val: int, k: str = row.key, out: QLabel = val_lbl) -> None:
            norm = val / 1000.0
            out.setText(f"{norm * 100.0:3.0f}%")
            self._vm.set_live_value(k, norm)

        slider.valueChanged.connect(_on_slider)
        lay.addWidget(slider)
        lay.addWidget(val_lbl)

        canvas = BezierEnvelopeCanvas(row.curve, host, alternate=alternate)
        canvas.setAccessibleName(f"{row.label} · 参数曲线")
        canvas.curve_committed.connect(lambda curve, k=row.key: self._vm.commit_curve(k, curve))
        lay.addWidget(canvas, 1)
        return host


__all__ = ["LANE_ROW_HEIGHT_PX", "BezierEnvelopeCanvas", "ParameterLanesWidget"]
