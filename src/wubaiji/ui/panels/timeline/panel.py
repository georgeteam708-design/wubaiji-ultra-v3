"""Classic TimelinePanel QWidget assembling toolbar, ruler, track headers & HiDPI QPainter canvas.

Pure PySide6 (ZERO PyQt6, ZERO QGraphicsView, ZERO direct sibling panel imports).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QScrollBar, QToolButton, QVBoxLayout, QWidget

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._music_assistant import MusicAssistant
from ._workbench import FirstTrackActions, sync_scrollbar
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
        # ADS can delete a dock's children without sending them a close event.
        if self._owns_vm:
            self.destroyed.connect(self._vm.dispose)
        self._atmosphere = TimelineAtmosphereController(self._vm, self)
        self._build_ui()
        self._toolbar.bind_atmosphere_controller(self._atmosphere)
        self._canvas.set_atmosphere_controller(self._atmosphere)
        self._unsub = self._vm.subscribe(self._sync_scrollbars)
        self.destroyed.connect(self._unsub)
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
    def ruler(self) -> TimelineRulerWidget:
        return self._ruler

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
        if self._music is not None:
            self._music.cancel()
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

        self._music: MusicAssistant | None = None
        self._grid = grid
        corner = QWidget(grid_host)
        corner.setFixedSize(HEADER_WIDTH_PX, RULER_HEIGHT_PX)
        set_widget_semantic_props(corner, role="panel_header", repolish=False)
        row = QHBoxLayout(corner)
        row.setContentsMargins(10, 0, 6, 0)
        self._count = QLabel("轨道", corner)
        set_widget_semantic_props(self._count, role="card-title", repolish=False)
        row.addWidget(self._count, 1)
        self._corner = QToolButton(corner)
        self._corner.setObjectName("timelineMusicToggle")
        self._corner.setText("音符卷帘  ▾")
        self._corner.setCheckable(True)
        self._corner.setEnabled(getattr(self._vm.ctx, "music_guide", None) is not None)
        self._corner.setFixedHeight(26)
        self._corner.setToolTip("展开音符卷帘 · 本机转录、MIDI 和 Qwen4 辅助编排")
        self._corner.toggled.connect(self._toggle_music)
        row.addWidget(self._corner)
        grid.addWidget(corner, 0, 0)

        self._ruler = TimelineRulerWidget(self._vm, grid_host)
        grid.addWidget(self._ruler, 0, 1)

        self._headers = TrackHeaderWidget(self._vm, grid_host)
        grid.addWidget(self._headers, 2, 0)

        self._canvas = TimelineCanvasWidget(self._vm, grid_host)
        grid.addWidget(self._canvas, 2, 1)
        self._first_tracks = FirstTrackActions(self._canvas, self._vm.add_track)

        self._vscroll = QScrollBar(Qt.Orientation.Vertical, grid_host)
        self._vscroll.setSingleStep(48)
        self._vscroll.valueChanged.connect(lambda v: self._vm.set_scroll(scroll_y_px=float(v)))
        grid.addWidget(self._vscroll, 2, 2)

        self._hscroll = QScrollBar(Qt.Orientation.Horizontal, grid_host)
        self._hscroll.setSingleStep(48)
        self._hscroll.valueChanged.connect(lambda v: self._vm.set_scroll(scroll_x_px=float(v)))
        grid.addWidget(self._hscroll, 3, 1)

        grid.setColumnStretch(1, 1)
        grid.setRowStretch(2, 1)
        root.addWidget(grid_host, 1)

    def _toggle_music(self, visible: bool) -> None:
        if self._music is None:
            self._music = MusicAssistant(self._vm, self)
            self._music.preview_changed.connect(self._canvas.set_phrase_preview)
            self._grid.addWidget(self._music, 1, 0, 1, 2)
        self._corner.setText("音符卷帘  ▴" if visible else "音符卷帘  ▾")
        if not visible:
            self._music.discard_preview()
        self._music.setVisible(visible)
        if visible:
            self._music.sync()

    def _sync_scrollbars(self) -> None:
        if self._music is not None and not self._music.isHidden():
            self._music.sync()
        vp = self._vm.viewport
        total_w = max(0, int(self._vm.content_duration_s() * vp.px_per_sec + 240.0 - vp.viewport_width_px))
        total_h = max(0, self._vm.total_content_height_px() - int(vp.viewport_height_px))

        count = len(self._vm.tracks)
        self._count.setText(f"轨道  {count}" if count else "轨道")
        if vp.scroll_y_px > total_h:
            self._vm.set_scroll(scroll_y_px=float(total_h))
            return
        self._first_tracks.sync(self._canvas, not count)
        sync_scrollbar(self._hscroll, int(vp.viewport_width_px), total_w, vp.scroll_x_px)
        sync_scrollbar(self._vscroll, int(vp.viewport_height_px), total_h, vp.scroll_y_px)

    def _dispatch_key(self, key: int, mods: Qt.KeyboardModifier) -> bool:
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        if not ctrl:
            plain_map: dict[int, Any] = {
                int(Qt.Key.Key_Space): self._vm.toggle_play_pause,
                int(Qt.Key.Key_Delete): self._vm.delete_selected,
                int(Qt.Key.Key_Equal): self._vm.zoom_in,
                int(Qt.Key.Key_Minus): self._vm.zoom_out,
                int(Qt.Key.Key_F): self._vm.zoom_fit,
                int(Qt.Key.Key_S): self._vm.split_selected_or_playhead,
                int(Qt.Key.Key_V): self._vm.cycle_snap_mode,
            }
            fn = plain_map.get(int(key))
            if fn is not None:
                fn()
                return True
            return False
        ctrl_map: dict[int, Any] = {
            int(Qt.Key.Key_D): self._vm.duplicate_selected,
            int(Qt.Key.Key_A): self._vm.select_all_clips,
            int(Qt.Key.Key_C): self._vm.copy_selected,
            int(Qt.Key.Key_X): self._vm.cut_selected,
            int(Qt.Key.Key_V): self._vm.paste_at_playhead,
        }
        fn = ctrl_map.get(int(key))
        if fn is not None:
            fn()
            return True
        return False

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent):
            key = event.key()
            mods = event.modifiers()
            ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            has_alt = bool(mods & Qt.KeyboardModifier.AltModifier)
            has_shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            plain_keys = {
                Qt.Key.Key_Space,
                Qt.Key.Key_Delete,
                Qt.Key.Key_Equal,
                Qt.Key.Key_Minus,
                Qt.Key.Key_F,
                Qt.Key.Key_S,
                Qt.Key.Key_V,
            }
            ctrl_keys = {
                Qt.Key.Key_D,
                Qt.Key.Key_A,
                Qt.Key.Key_C,
                Qt.Key.Key_X,
                Qt.Key.Key_V,
            }
            if not has_alt and not has_shift and ((not ctrl and key in plain_keys) or (ctrl and key in ctrl_keys)):
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if self._dispatch_key(event.key(), event.modifiers()):
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["TimelinePanel"]
