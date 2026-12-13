"""Place the original dispatch grid next to the original timeline drop target."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QByteArray, QChildEvent, QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QSplitter, QWidget

from wubaiji.domain.enums import UiMode

if TYPE_CHECKING:
    from wubaiji.ui.panels.dispatch.panel import DispatchPanel
    from wubaiji.ui.panels.dispatch.scene_grid import SceneGridWidget

    from ._world_sheet import BorrowedDock
    from .world import StageWorld


class SheetPair(QSplitter):
    """Keep a single timeline scroll area in both layouts. Only borrow dispatch on demand."""

    HORIZONTAL_AT = 920

    def __init__(self, world: StageWorld) -> None:
        super().__init__(Qt.Orientation.Horizontal, world.frame)
        self.world = world
        self.setObjectName("worldSheetSplit")
        self.setChildrenCollapsible(False)
        self.setHandleWidth(7)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.source = QScrollArea()
        self.source.setWidgetResizable(True)
        self.source.setFrameShape(QScrollArea.Shape.NoFrame)
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.source.setObjectName("worldDispatchContent")
        self.source.setAccessibleName("调度台 · 拖动场景到时间线")
        self.addWidget(self.source)
        self.addWidget(world.sheet_scroll)
        self.source.hide()
        self.borrowed: BorrowedDock | None = None
        self.origin = "timeline"
        self.expanded = False
        self._panel: DispatchPanel | None = None
        self._grid: SceneGridWidget | None = None
        self._cards: QScrollArea | None = None
        self._pending_reveal = False
        self._monitor: QSplitter | None = None
        self._monitor_state = QByteArray()
        self._sizes: dict[Qt.Orientation, list[int]] = {}
        self.splitterMoved.connect(self._remember_sizes)

    def _remember_sizes(self) -> None:
        self._sizes[self.orientation()] = self.sizes()

    @staticmethod
    def _card_hint(tile: QObject) -> None:
        if not isinstance(tile, QWidget) or tile.property("worldOriginalTip") is not None:
            return
        tip = tile.toolTip()
        if "\n左键触发" in tip:
            tile.setProperty("worldOriginalTip", tip)
            tile.setToolTip(tip.rsplit("\n", 1)[0] + "\n拖到时间线，不触发播放 · 右键菜单")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        # The grid replaces its cards when the user switches a group or a page.
        if isinstance(event, QChildEvent) and event.polished():
            self._card_hint(event.child())
        elif isinstance(event, QResizeEvent) and event.size().height() < event.oldSize().height():
            self._queue_reveal()
        return super().eventFilter(watched, event)

    def attach(self, borrowed: BorrowedDock, origin: str) -> None:
        from wubaiji.ui.panels.dispatch.panel import DispatchPanel
        from wubaiji.ui.panels.dispatch.scene_grid import SceneGridWidget

        self.borrowed = borrowed
        self.origin = origin if origin in ("timeline", "dispatch") else "timeline"
        self.expanded = self.world.expand.isChecked()
        host = self.world.owner.dock_host
        if host.ui_mode == UiMode.MINIMAL:
            for slot in ("dispatch", "timeline"):
                host._sync_mode_stack_for_panel(slot, UiMode.CLASSIC)
        panel = host.panel_widget("dispatch")
        widget = borrowed.widget
        self._fill = widget.autoFillBackground()
        self._minimum = widget.minimumSize()
        if isinstance(panel, DispatchPanel) and (grid := panel.findChild(SceneGridWidget)) is not None:
            self._panel, self._grid = panel, grid
            # A live press triggers playback and rebuilds the source tile before drag starts.
            # In arrangement mode let the existing tile create its own drag without firing the cue.
            grid.scene_pressed.disconnect(panel.view_model.press_scene)
            grid.scene_released.disconnect(panel.view_model.release_scene)
            self._cards = grid.findChild(QScrollArea)
            if self._cards is not None and (deck := self._cards.widget()) is not None:
                deck.installEventFilter(self)
                for tile in deck.children():
                    self._card_hint(tile)
            self._monitor = panel.findChild(QSplitter)
            if self._monitor is not None:
                self._monitor_state = self._monitor.saveState()
                self._monitor.setSizes([0, 1])
            minimum = panel.minimumSizeHint().expandedTo(self._minimum)
            # Reserve three card rows above the blend and chase controls.
            minimum.setHeight(max(610, minimum.height()))
            widget.setMinimumSize(minimum.boundedTo(widget.maximumSize()))
        self.source.setWidget(widget)
        widget.show()
        self.source.show()
        target = self.world.sheet_scroll
        timeline = target.widget()
        if timeline is not None:
            self._target_minimum = timeline.minimumHeight()
            # Keep at least one full track below the transport and the ruler in a short pane.
            timeline.setMinimumHeight(max(210, self._target_minimum))
        for area in (self.source, target):
            area.viewport().installEventFilter(self)
        self.arrange(self.world.frame.width(), initial=True)
        target.setAccessibleName("时间线 · 接收调度场景")

    def arrange(self, width: int, *, initial: bool = False) -> None:
        if self.borrowed is None:
            return
        horizontal = width >= self.HORIZONTAL_AT
        orientation = Qt.Orientation.Horizontal if horizontal else Qt.Orientation.Vertical
        if not initial and self.orientation() == orientation:
            return
        self.setOrientation(orientation)
        self.source.setMinimumSize(210 if horizontal else 0, 0 if horizontal else 64)
        target = self.world.sheet_scroll
        target.setMinimumSize(300 if horizontal else 0, 0 if horizontal else 72)
        source_width = max(320, min(520, width - 580, round(width * 0.42)))
        default = [source_width, width - source_width - 19] if horizontal else [47, 53]
        self.setSizes(self._sizes.get(orientation, default))
        self._queue_reveal()

    def _queue_reveal(self) -> None:
        if not self._pending_reveal:
            self._pending_reveal = True
            QTimer.singleShot(0, self, self._reveal_targets)

    def _reveal_targets(self) -> None:
        self._pending_reveal = False
        if self.borrowed is None:
            return
        source = self.source.widget()
        if source is not None and self._cards is not None:
            top = self._cards.mapTo(source, QPoint()).y()
            room = self.source.viewport().height()
            # Even the smallest drawer should show a whole card before any scrolling.
            bar = self.source.verticalScrollBar()
            bar.setValue(max(bar.value(), top - max(0, room - 136)))
        target = self.world.sheet_scroll
        canvas = target.findChild(QWidget, "timelineCanvas")
        timeline = target.widget()
        if timeline is not None and canvas is not None:
            point = canvas.mapTo(timeline, QPoint(48, 24))
            target.ensureVisible(point.x(), point.y(), 54, 32)

    def detach(self) -> None:
        if self.borrowed is None:
            return
        target = self.world.sheet_scroll
        for area in (self.source, target):
            area.viewport().removeEventFilter(self)
        if (timeline := target.widget()) is not None:
            timeline.setMinimumHeight(self._target_minimum)
        if self._grid is not None and self._panel is not None:
            if self._cards is not None and (deck := self._cards.widget()) is not None:
                deck.removeEventFilter(self)
                for tile in deck.children():
                    if isinstance(tile, QWidget) and (tip := tile.property("worldOriginalTip")):
                        tile.setToolTip(tip)
                        tile.setProperty("worldOriginalTip", None)
            self._cards = None
            self._grid.scene_pressed.connect(self._panel.view_model.press_scene)
            self._grid.scene_released.connect(self._panel.view_model.release_scene)
            self._grid = self._panel = None
        if self._monitor is not None:
            self._monitor.restoreState(self._monitor_state)
            self._monitor = None
        self.source.hide()
        self.source.takeWidget()
        self.borrowed.widget.setAutoFillBackground(self._fill)
        self.borrowed.widget.setMinimumSize(self._minimum)
        self.borrowed.restore()
        self.borrowed = None
        self.world.sheet_scroll.setMinimumSize(0, 0)
        self.setOrientation(Qt.Orientation.Horizontal)
        host = self.world.owner.dock_host
        if host.ui_mode == UiMode.MINIMAL:
            for slot in ("dispatch", "timeline"):
                host._sync_mode_stack_for_panel(slot, host.ui_mode)
