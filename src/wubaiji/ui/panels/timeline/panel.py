"""Classic TimelinePanel QWidget assembling toolbar, ruler, track headers & HiDPI QPainter canvas.

Pure PySide6 (ZERO PyQt6, ZERO QGraphicsView, ZERO direct sibling panel imports).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QGridLayout, QLabel, QScrollBar, QVBoxLayout, QWidget

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .atmosphere_mode import TimelineAtmosphereController
from .canvas import TimelineCanvasWidget
from .ruler import RULER_HEIGHT_PX, TimelineRulerWidget
from .toolbar import TimelineToolbarWidget
from .track_header import HEADER_WIDTH_PX, TrackHeaderWidget
from .viewmodel import TimelineViewModel


class TimelinePanel(QWidget):
    """Thin PySide6 View binding `TimelineViewModel` to HiDPI QPainter sub-widgets."""

    def __init__(
        self,
        ctx: Any,
        *,
        view_model: TimelineViewModel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_timeline")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = view_model if view_model is not None else TimelineViewModel(ctx)
        self._owns_vm = view_model is None
        self._atmosphere = TimelineAtmosphereController(self._vm, self)
        self._build_ui()
        self._toolbar.bind_atmosphere_controller(self._atmosphere)
        self._canvas.set_atmosphere_controller(self._atmosphere)
        self._unsub = self._vm.subscribe(self._sync_scrollbars)
        self._sync_scrollbars()

    @property
    def view_model(self) -> TimelineViewModel:
        return self._vm

    @property
    def atmosphere_controller(self) -> TimelineAtmosphereController:
        return self._atmosphere

    @property
    def atmosphere_mode(self) -> bool:
        return self._atmosphere.is_atmosphere()

    @property
    def canvas(self) -> TimelineCanvasWidget:
        return self._canvas

    @property
    def toolbar(self) -> TimelineToolbarWidget:
        return self._toolbar

    def set_atmosphere_mode(self, enabled: bool, *, animate: bool = False) -> None:
        """Toggle Timeline Atmosphere / Musical-Score Mode (`False` = 编程, `True` = 氛围)."""
        self._atmosphere.set_atmosphere_mode(enabled, animate=animate)

    def set_atmosphere_unit(self, unit: str) -> None:
        """Switch Atmosphere numeric unit (`'percent'` or `'dmx'`)."""
        self._atmosphere.set_unit(unit)

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        if self._owns_vm:
            self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._toolbar = TimelineToolbarWidget(self._vm, self)
        root.addWidget(self._toolbar)

        grid_host = QWidget(self)
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        self._corner = QLabel("轨道", grid_host)
        self._corner.setFixedSize(HEADER_WIDTH_PX, RULER_HEIGHT_PX)
        self._corner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._corner, role="zone-header", repolish=False)
        grid.addWidget(self._corner, 0, 0)

        self._ruler = TimelineRulerWidget(self._vm, grid_host)
        grid.addWidget(self._ruler, 0, 1)

        self._headers = TrackHeaderWidget(self._vm, grid_host)
        grid.addWidget(self._headers, 1, 0)

        self._canvas = TimelineCanvasWidget(self._vm, grid_host)
        grid.addWidget(self._canvas, 1, 1)

        self._vscroll = QScrollBar(Qt.Orientation.Vertical, grid_host)
        self._vscroll.valueChanged.connect(lambda v: self._vm.set_scroll(scroll_y_px=float(v)))
        grid.addWidget(self._vscroll, 1, 2)

        self._hscroll = QScrollBar(Qt.Orientation.Horizontal, grid_host)
        self._hscroll.valueChanged.connect(lambda v: self._vm.set_scroll(scroll_x_px=float(v)))
        grid.addWidget(self._hscroll, 2, 1)

        grid.setColumnStretch(1, 1)
        grid.setRowStretch(1, 1)
        root.addWidget(grid_host, 1)

    def _sync_scrollbars(self) -> None:
        vp = self._vm.viewport
        total_w = max(0, int(self._vm.content_duration_s() * vp.px_per_sec + 240.0 - vp.viewport_width_px))
        total_h = max(0, self._vm.total_content_height_px() - int(vp.viewport_height_px))

        self._hscroll.blockSignals(True)
        self._hscroll.setRange(0, total_w)
        self._hscroll.setValue(int(vp.scroll_x_px))
        self._hscroll.blockSignals(False)

        self._vscroll.blockSignals(True)
        self._vscroll.setRange(0, total_h)
        self._vscroll.setValue(int(vp.scroll_y_px))
        self._vscroll.blockSignals(False)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Space:
            self._vm.toggle_play_pause()
            event.accept()
            return
        if key == Qt.Key.Key_Delete:
            self._vm.delete_selected()
            event.accept()
            return
        if key == Qt.Key.Key_Equal:
            self._vm.zoom_in()
            event.accept()
            return
        if key == Qt.Key.Key_Minus:
            self._vm.zoom_out()
            event.accept()
            return
        if key == Qt.Key.Key_F:
            self._vm.zoom_fit()
            event.accept()
            return
        if key == Qt.Key.Key_D and (mods & Qt.KeyboardModifier.ControlModifier):
            self._vm.duplicate_selected()
            event.accept()
            return
        if key == Qt.Key.Key_A and (mods & Qt.KeyboardModifier.ControlModifier):
            self._vm.select_all_clips()
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["TimelinePanel"]
