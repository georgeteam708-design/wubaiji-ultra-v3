"""In-stage navigation for the live ADS panel mounted in the bottom tool shelf."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QSizePolicy, QStackedWidget
from PySide6QtAds import CDockWidget

from wubaiji.domain.enums import UiMode
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._world_home import Key
from ._world_sheet_pair import SheetPair
from ._world_sheet_tabs import SheetTabs
from .dock_host import _MINIMAL_PANEL_SWAPS

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget

    from .world import StageWorld

type Categories = tuple[tuple[str, str, tuple[str, ...]], ...]
type Tools = tuple[tuple[str, str, str], ...]


VIEW_PANELS = frozenset(("scene3d_view", "viewer"))
_PAIR_SLOTS = ("timeline", "dispatch")


class BorrowedDock:
    """Keep ADS ownership of the dock, temporarily mount its live content elsewhere."""

    def __init__(self, dock: Any) -> None:
        self.dock = dock
        self.widget: QWidget = dock.widget()
        self.widget.hide()
        dock.takeWidget()

    def restore(self) -> None:
        self.widget.hide()
        if self.dock.property("panel_id") in VIEW_PANELS:
            self.dock.setWidget(self.widget, CDockWidget.eInsertMode.ForceNoScrollArea)
        else:
            self.dock.setWidget(self.widget)
        self.widget.show()


class SheetController:
    """Hold only navigation state and scroll offsets, never a second set of panels."""

    def __init__(self, world: StageWorld, categories: Categories, views: frozenset[str]) -> None:
        self.world = world
        self.categories = categories
        self.views = views
        self._positions: dict[str, tuple[int, int]] = {}
        self._last: dict[str, str] = {}
        self._groups: dict[str, Tools] = {}
        self._name = ""
        self._fill = False
        self._original_minimum: int | None = None
        frame = world.frame
        frame.setObjectName("worldToolSheet")
        frame.setAccessibleName("舞台工具栏")
        self.group = Key("分类", "layout-grid", frame, self._toggle_groups)
        self.group.setObjectName("worldSheetGroup")
        self.group.setCheckable(True)
        self.tabs = SheetTabs(frame)
        self.tabs.requested.connect(world.show_tool)
        self.chooser = SheetTabs(frame)
        self.chooser.setObjectName("worldSheetGroups")
        self.chooser.setAccessibleName("切换工具组")
        self.chooser.requested.connect(self._select_group)
        self.chooser.hide()
        world.heading.setObjectName("worldSheetHeading")
        world.heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        world.heading.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        world.heading.setFixedWidth(150)
        set_widget_semantic_props(world.heading, role="muted", repolish=False)
        world.expand.setObjectName("worldSheetExpand")
        world.expand.toggled.connect(self._extent_hint)
        self._extent_hint(False)
        world.dismiss.setToolTip("收起工具，返回舞台建造栏")
        world.dismiss.setAccessibleDescription(world.dismiss.toolTip())
        world.sheet_scroll.setObjectName("worldSheetContent")
        world.sheet_scroll.setMinimumSize(0, 0)
        world.sheet_scroll.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.splitter = SheetPair(world)
        self.pair_key = Key("同屏", "layout-columns", frame, self._toggle_pair)
        self.pair_key.setObjectName("worldSheetPair")
        self.pair_key.setCheckable(True)
        self.pair_key.hide()

    @property
    def paired(self) -> bool:
        return self.splitter.borrowed is not None

    def _toggle_pair(self) -> None:
        if self.paired:
            self.world.show_tool(self.splitter.origin)
        elif not self.show_pair():
            self.pair_key.setChecked(False)

    def _pair_available(self) -> bool:
        return all(self.world.owner.registry.has_plugin_widget(pid) for pid in _PAIR_SLOTS)

    def _pair_hint(self, active: str) -> None:
        self.pair_key.setVisible(active in _PAIR_SLOTS and self._pair_available())
        self.pair_key.setChecked(self.paired)
        self.pair_key.setText("单栏" if self.paired else "同屏")
        hint = "返回原工具" if self.paired else "调度台与时间线同屏 · 拖入场景，不触发播放"
        self.pair_key.setToolTip(hint)
        self.pair_key.setAccessibleName(hint)

    def show_pair(self) -> bool:
        if self.paired:
            return True
        world = self.world
        origin = world.tool
        dispatch = self.prepare("dispatch") if self._pair_available() else None
        if dispatch is None or self.prepare("timeline") is None:
            world.owner.show_status_message("调度台或时间线未加载")
            return False
        if origin != "timeline":
            world.show_tool("timeline")
        if world.sheet is None or world.tool != "timeline":
            return False
        world.motion.finish()
        area = world.sheet_scroll
        self._positions["timeline"] = area.horizontalScrollBar().value(), area.verticalScrollBar().value()
        self.splitter.attach(BorrowedDock(dispatch), origin)
        self._apply_width(world.sheet.widget)
        self._show_tools()
        self._pair_hint("timeline")
        world.frame.setAccessibleName("调度台与时间线同屏")
        world.heading.setText("拖动场景到时间线")
        world.heading.setToolTip("拖入未锁定的 DMX 轨道或空白处")
        if world.frame.width() < self.splitter.HORIZONTAL_AT and not world.expand.isChecked():
            world.expand.click()
        else:
            world.arrange()
        return True

    def _extent_hint(self, expanded: bool) -> None:
        text = "缩回底部工具栏" if expanded else "展开工具栏"
        self.world.expand.setAccessibleName(text)
        self.world.expand.setToolTip(text)

    def _catalog(self, active: str, title: str) -> None:
        world = self.world
        registry = world.owner.registry
        mode = world.owner.dock_host.ui_mode
        covered = {pid for _, _, ids in self.categories for pid in ids}
        # In Minimal mode the dock already owns the corresponding page inside its mode stack.
        if mode == UiMode.MINIMAL:
            covered.update(_MINIMAL_PANEL_SWAPS.values())
        extra = tuple(
            s.panel_id for s in registry.list_specs() if s.panel_id not in covered and s.panel_id not in self.views
        )
        self._groups.clear()
        group_tabs: list[tuple[str, str, str]] = []
        for name, icon, ids in (*self.categories, ("更多", "layout-grid", extra)):
            tools = tuple(
                (pid, title if pid == active else spec.display_title(mode), spec.icon_name)
                for pid in ids
                if (pid == active or registry.has_plugin_widget(pid)) and (spec := registry.get_spec(pid)) is not None
            )
            if tools:
                self._groups[name] = tools
                group_tabs.append((name, name, icon))
                if active in ids:
                    self._name = name
        self._last[self._name] = active
        self.chooser.set_tools(tuple(group_tabs), self._name)
        self.tabs.set_tools(self._groups[self._name], active)
        self._show_tools()
        self._pair_hint(active)
        self.world.heading.setText(title)
        self.world.heading.setToolTip(title)
        self.world.sheet_scroll.setAccessibleName(title)
        self.world.frame.setAccessibleName(f"{self._name} · {title}")

    def _show_tools(self) -> None:
        self.group.setChecked(False)
        self.group.setText(self._name)
        self.group.setAccessibleName(f"{self._name} · 切换工具组")
        self.group.setToolTip(self.group.accessibleName())
        self.chooser.hide()
        self.tabs.show()

    def _toggle_groups(self) -> None:
        if not self.group.isChecked():
            self._show_tools()
            return
        self.group.setText("返回")
        self.group.setAccessibleName("返回当前工具组")
        self.group.setToolTip(self.group.accessibleName())
        self.tabs.hide()
        self.chooser.show()

    def _select_group(self, name: str) -> None:
        tools = self._groups[name]
        previous = self._last.get(name)
        target = next((pid for pid, _, _ in tools if pid == previous), tools[0][0])
        self.world.show_tool(target)

    @staticmethod
    def _slot(pid: str) -> str:
        return next((slot for slot, page in _MINIMAL_PANEL_SWAPS.items() if page == pid), pid)

    def tool_id(self, pid: str) -> str:
        return self._slot(pid) if self.world.owner.dock_host.ui_mode == UiMode.MINIMAL else pid

    def prepare(self, pid: str) -> Any | None:
        """Resolve the live page before releasing the user's current editor."""
        host = self.world.owner.dock_host
        if not self.world.owner.registry.has_plugin_widget(pid):
            return None
        slot = self._slot(pid)
        dock = host.ensure_panel_dock(slot)
        current = self.world.sheet
        if dock.widget() is None and not any(
            ref is not None and ref.dock is dock for ref in (current, self.splitter.borrowed)
        ):
            return None
        if slot != pid:
            # ADS leaves the classic page active if a Minimal factory could not load.
            classic = host.panel_widget(slot)
            host._sync_mode_stack_for_panel(slot, UiMode.MINIMAL)
            if host.panel_widget(slot) is classic:
                return None
        return dock

    def mount(self, pid: str, title: str, widget: QWidget) -> None:
        if self._slot(pid) != pid:
            title = self.world.owner.registry.get_spec(pid).title
        self._catalog(pid, title)
        area = self.world.sheet_scroll
        self._fill = widget.autoFillBackground()
        self._apply_width(widget)
        area.setWidget(widget)
        widget.show()

    def _apply_width(self, widget: QWidget) -> None:
        # ADS permits a 220px stack, even when the editor's toolbar cannot fit at that width.
        page = widget.currentWidget() if isinstance(widget, QStackedWidget) else widget
        minimum = min(widget.maximumWidth(), (page or widget).minimumSizeHint().width())
        if minimum > widget.minimumWidth():
            if self._original_minimum is None:
                self._original_minimum = widget.minimumWidth()
            widget.setMinimumWidth(minimum)

    def restore_position(self, pid: str) -> None:
        area = self.world.sheet_scroll
        bars = (area.horizontalScrollBar(), area.verticalScrollBar())
        offsets = self._positions.get(pid, (0, 0))
        for bar, value in zip(bars, offsets, strict=True):
            bar.setValue(value)
        applied = tuple(bar.value() for bar in bars)
        if applied == offsets:
            return

        # Showing one scrollbar reduces the other axis after the first layout pass.
        borrowed = self.world.sheet

        def finish() -> None:
            if self.world.sheet is borrowed and not self.paired:
                for bar, before, value in zip(bars, applied, offsets, strict=True):
                    if bar.value() == before and before != value:
                        bar.setValue(value)

        QTimer.singleShot(0, area, finish)

    def unmount(self, pid: str) -> None:
        area = self.world.sheet_scroll
        if self.paired:
            self.splitter.detach()
            expanded = self.splitter.expanded
            self.world.expand.setChecked(expanded)
            self.world.expand.setText("缩回" if expanded else "展开")
        else:
            self._positions[pid] = area.horizontalScrollBar().value(), area.verticalScrollBar().value()
        widget = area.takeWidget()
        if widget is not None:
            widget.setAutoFillBackground(self._fill)
            if self._original_minimum is not None:
                widget.setMinimumWidth(self._original_minimum)
        self._original_minimum = None
        slot = self._slot(pid)
        if slot != pid:
            host = self.world.owner.dock_host
            host._sync_mode_stack_for_panel(slot, host.ui_mode)

    def height_for(self, h: int, wide_content: bool) -> int:
        available = max(0, h - 82)
        if self.world.expand.isChecked():
            return available
        if self.paired:
            return min(available, h // 2)
        preferred = max(295, round(h * (0.47 if wide_content else 0.44)))
        return min(available, h // 2, preferred)

    def arrange(self, w: int, h: int, wide_content: bool) -> None:
        world = self.world
        left = world.content_left
        width = max(0, w - left - 14)
        height = self.height_for(h, wide_content)
        compact = width < 540
        self.group.setFixedWidth(44 if compact else 86)
        self.pair_key.setFixedWidth(44 if compact else 76)
        world.expand.setFixedWidth(42 if compact else 76)
        world.dismiss.setFixedWidth(42 if compact else 76)
        world.heading.setVisible(width >= (730 if self.paired else 1160))
        self.splitter.arrange(width)
        world.frame.setGeometry(left, h - height - 14, width, height)
