"""Stage-first workspace. Borrow each live dock widget and return it to the same ADS dock."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import partial
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QScrollArea, QVBoxLayout, QWidget
from PySide6QtAds import CDockWidget

from wubaiji.application.commands import TransformDocumentCommand
from wubaiji.domain.enums import PlaybackState
from wubaiji.infrastructure.world_environments import WORLDS, focus_world
from wubaiji.infrastructure.world_maps import with_world, world_key
from wubaiji.infrastructure.world_weather import WEATHERS, weather_blend, weather_state
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY
from wubaiji.ui.panels.scene3d.library_panel import Scene3DLibraryPanel
from wubaiji.ui.panels.scene3d.model_file import ModelFilePrompt
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.painting import ui_font

from ._world_build import WorldBuild
from ._world_home import Key, Surface, WorldHome, raised, tone
from ._world_palette import WorldPalette

_LOG = logging.getLogger(__name__)
_CATEGORIES = (
    ("建造", "packages", ("scene3d_library", "scene3d_objects", "scene3d_properties", "topview")),
    ("编排", "timeline-event", ("timeline", "programme", "clip_studio", "oarsmen_stage", "route_animator")),
    ("效果", "sparkles", ("programmer", "effects", "matrix", "dispatch", "modifier_studio", "processor")),
    ("音乐", "wave-sine", ("audio_mod_draw", "audio_mod_editor", "ai_chat")),
    ("控制", "adjustments", ("patch", "fixture_groups", "network", "monitor", "channel_controller", "joystick")),
)
_BOTTOM = frozenset(("timeline", "clip_studio", "dispatch", "audio_mod_draw", "programme", "matrix", "route_animator"))
_VIEW = frozenset(("scene3d_view", "viewer"))


class _Borrow:
    """Keep ADS ownership of the dock, temporarily mount its live content elsewhere."""

    def __init__(self, dock: Any) -> None:
        self.dock = dock
        self.widget: QWidget = dock.widget()
        self.widget.hide()
        dock.takeWidget()

    def restore(self) -> None:
        self.widget.hide()
        if self.dock.property("panel_id") in _VIEW:
            self.dock.setWidget(self.widget, CDockWidget.eInsertMode.ForceNoScrollArea)
        else:
            self.dock.setWidget(self.widget)
        self.widget.show()


class StageWorld(QWidget):
    def __init__(self, window: Any, actions: dict[str, Callable[[], Any]]) -> None:
        super().__init__(window)
        self.hide()
        self.setObjectName("stageWorld")
        self.owner = window
        self.commands = actions
        self.commands["view.world"] = self.enter
        self.active = False
        self.ready = False
        self.tool = ""
        self.sheet: _Borrow | None = None
        self.dock: _Borrow | None = None
        self._preview_source: Any = None
        self._old: list[tuple[QWidget, bool]] = []
        self._weather: dict[str, Any] | None = None
        self._weather_token: int | None = None
        self._weather_key = "baseline"
        self._weather_start: dict[str, Any] = {}
        self._weather_end: dict[str, Any] = {}
        self._weather_at = 0.0
        self._route_actions()
        window.workspace_bar.world_requested.connect(self.enter)

    def _route_actions(self) -> None:
        self.commands["shortcut.escape"] = partial(self.escape, stop_first=True)
        self._tool_actions = {
            "edit.find_program": "programme",
            "edit.clip_precision": "clip_studio",
            "output.network_config": "network",
            "output.sntc_sync": "network",
            "ai.open_assistant": "ai_chat",
            "help.tutorial_panel": "tutorial",
        }
        routed = {
            *self._tool_actions,
            "transport.play_pause",
            "transport.record",
            "transport.rewind",
            "view.toggle_panel_toolbar",
            "file.new",
            "file.open",
        }
        for key, action in tuple(self.commands.items()):
            if key.startswith(("panel.", "workspace.")) or key in routed:
                self.commands[key] = partial(self._dispatch, key, action)

    def _dispatch(self, key: str, action: Callable[[], Any]) -> Any:
        if not self.active:
            return action()
        if key.startswith("workspace.") or key == "view.toggle_panel_toolbar":
            self.leave()
            return action()
        if key.startswith("file."):
            old = self.owner.ctx.session.document
            result = action()
            if old is not self.owner.ctx.session.document:
                self.open_home(fresh=key == "file.new")
            return result
        if key.startswith("transport."):
            if self.home.isVisible():
                return False
            return action()
        if key == "panel.close_active":
            self.escape()
        elif key == "panel.cycle":
            tools = [pid for _, _, ids in _CATEGORIES for pid in ids]
            self.show_tool(tools[(tools.index(self.tool) + 1) % len(tools)] if self.tool in tools else "timeline")
        elif key in self._tool_actions:
            target = self._tool_actions[key]
            if self.tool != target:
                self.show_tool(target)
        else:
            self.show_tool(key.rsplit(".", 1)[-1])
        return True

    def _setup(self) -> None:
        self.home = WorldHome(self)
        self.home.chosen.connect(self.choose)
        self.home.preview.connect(partial(self.preview, user_action=True))
        self.home.workbench.connect(self.leave)
        self.home.open_project.connect(self.commands["file.open"])
        self.bar = Surface(self)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(3)
        self.top_keys = {}
        for key, label, icon, fn in (
            ("map", "地图", "planet", self.open_home),
            ("file", "工程", "folder", self._file_menu),
            ("undo", "撤销", "arrow-back-up", self.commands["edit.undo"]),
            ("redo", "重做", "arrow-forward-up", self.commands["edit.redo"]),
            ("camera", "镜头", "camera", self._camera_menu),
            ("sky", "环境", "cloud", self._weather_menu),
            ("play", "播放", "player-play", self.commands["transport.play_pause"]),
            ("stop", "停止", "player-stop", self.commands["transport.stop"]),
            ("exit", "工程工作台", "adjustments", self.leave),
        ):
            button = Key(label, icon, self.bar, fn, primary=key == "play")
            button.setObjectName("world_" + key)
            row.addWidget(button, 2 if key == "exit" else 1)
            self.top_keys[key] = button
        self.rail = Surface(self)
        stack = QVBoxLayout(self.rail)
        stack.setContentsMargins(4, 4, 4, 4)
        stack.setSpacing(3)
        self.tabs: dict[str, Key] = {}
        for name, icon, ids in _CATEGORIES:
            tab = Key(name, icon, self.rail, partial(self._category, name, ids))
            tab.setObjectName("worldTab_" + ids[0])
            tab.setCheckable(True)
            tab.setFixedHeight(46)
            self.tabs[name] = tab
            stack.addWidget(tab)
        self.palette_bar = WorldPalette(self, ctx=self.owner.ctx)
        self.builder = WorldBuild(self.owner.ctx, self.view.surface, self, driver=self.owner.runtime_driver)
        self.builder.notice.connect(self.owner.show_status_message)
        self.builder.placed.connect(partial(self.owner.sound_player.play_world, "place"))
        self.builder.dismissed.connect(partial(self.owner.sound_player.play_world, "cancel"))
        self.owner.runtime_driver.world_changing.connect(self._restore_weather)
        self.owner.runtime_driver.world_changed.connect(self._world_changed)
        self.builder.cancelled.connect(self.palette_bar.clear_selection)
        self.palette_bar.selected.connect(self._select)
        self.palette_bar.cancelled.connect(self.builder.dismiss)
        self.palette_bar.installEventFilter(self)
        self.frame = Surface(self)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)
        heading = QHBoxLayout()
        self.heading = QLabel(self.frame)
        self.heading.setFont(ui_font(10, bold=True))
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.addWidget(self.heading, 1)
        self.expand = Key("展开", "arrows-maximize", self.frame, self._toggle_extent)
        self.expand.setFixedWidth(88)
        self.expand.setCheckable(True)
        self.dismiss = Key("收起", "x", self.frame, self.close_tool)
        self.dismiss.setObjectName("worldDismiss")
        self.dismiss.setFixedWidth(80)
        heading.addWidget(self.expand)
        heading.addWidget(self.dismiss)
        layout.addLayout(heading)
        self.sheet_scroll = QScrollArea(self.frame)
        self.sheet_scroll.setWidgetResizable(True)
        self.sheet_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        layout.addWidget(self.sheet_scroll)
        self.importer = ModelFilePrompt(Scene3DViewModel(self.owner.ctx), self)
        for item in (self.rail, self.bar, self.palette_bar, self.builder, self.frame, self.home, self.importer):
            item.hide()
            raised(item)
        self.ready = True

    def _menu(self, key: str) -> QMenu:
        menu = QMenu(self.owner)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.setObjectName("worldMenu_" + key)
        return menu

    def _popup(self, menu: QMenu, anchor: QWidget, side: bool = False) -> None:
        pos = QPoint(anchor.width() + 6, 0) if side else QPoint(0, anchor.height() + 6)
        menu.popup(anchor.mapToGlobal(pos))

    def _file_menu(self) -> None:
        menu = self._menu("file")
        for label, key in (
            ("新建工程", "file.new"),
            ("打开工程…", "file.open"),
            ("保存", "file.save"),
            ("另存为…", "file.save_as"),
            ("命令面板", "view.command_palette"),
            ("设置", "file.settings"),
        ):
            menu.addAction(label, self.commands[key])
        menu.addSeparator()
        for action in self.owner.menuBar().actions():
            nested = action.menu()
            if nested is not None:
                menu.addMenu(nested)
        self._popup(menu, self.top_keys["file"])

    def _camera_menu(self) -> None:
        menu = self._menu("camera")
        menu.addAction("返回舞台", self.focus_stage)
        menu.addAction("喷泉建造视角", partial(self.focus_stage, construction=True))
        for key, name in (("top", "俯视"), ("front", "正视"), ("iso", "等轴测"), ("closeup", "对准选中项")):
            menu.addAction(name, partial(self.view.camera_preset, key))
        menu.addSeparator()
        show = menu.addAction("精细变换与相机工具")
        show.setCheckable(True)
        show.setChecked(self.tools_shown)
        show.toggled.connect(self._edit_tools)
        self._popup(menu, self.top_keys["camera"])

    def _edit_tools(self, visible: bool) -> None:
        self.tools_shown = visible
        self.view.show_edit_tools(visible)
        self.arrange()

    def _weather_menu(self) -> None:
        menu = self._menu("sky")
        for key, name in [("baseline", "地图原貌"), *((w.key, w.name) for w in WEATHERS)]:
            action = menu.addAction(name, partial(self.weather, key))
            action.setCheckable(True)
            action.setChecked(key == self._weather_key)
        menu.addSeparator()
        menu.addAction("环境、光照与水体…", self.commands["view.environment_3d"])
        menu.addAction("选择地图", self.open_home)
        self._popup(menu, self.top_keys["sky"])

    def _world_changed(self, key: str) -> None:
        self._stop_weather()
        self._weather = None
        self._weather_key = "baseline"
        self.top_keys["sky"].setText("天气")
        self.top_keys["map"].setText(next((w.name for w in WORLDS if w.key == key), "地图"))

    def _stop_weather(self) -> None:
        if self._weather_token is not None:
            self.owner.tick_scheduler.unregister(self._weather_token)
            self._weather_token = None

    def weather(self, key: str) -> None:
        host = self.owner.ctx.render3d
        if self.owner.runtime_driver.scene_pending or not hasattr(host, "environment_state"):
            self.owner.show_status_message("请等三维场景就绪后再切换天气。")
            return
        current = weather_state("baseline", host.environment_state)
        if self._weather is None:
            self._weather = current
        self._weather_start = current
        self._weather_end = weather_state(key, self._weather)
        self._weather_at = time.monotonic()
        self._weather_key = key
        label = next((w.name for w in WEATHERS if w.key == key), "天气")
        self.top_keys["sky"].setText(label)
        if self._weather_token is None:
            self._weather_token = self.owner.tick_scheduler.register(25, self._step_weather)
        self.owner.show_status_message("天气预览 · 只作用于本次舞台，不写入工程")

    def _step_weather(self, _dt: float) -> None:
        # The scheduler may already have copied this callback for the current tick.
        if self._weather_token is None:
            return
        progress = min(1.0, (time.monotonic() - self._weather_at) / 1.5)
        self.view.apply_environment_state(
            instant=True, **weather_blend(self._weather_start, self._weather_end, progress)
        )
        if progress >= 1.0:
            self._stop_weather()
            if self._weather_key == "baseline":
                self._weather = None

    def _restore_weather(self) -> None:
        self._stop_weather()
        if self._weather is not None:
            self.view.apply_environment_state(instant=True, **self._weather)
            self._weather = None
            self._weather_key = "baseline"
            self.top_keys["sky"].setText("天气")

    def _category(self, name: str, ids: tuple[str, ...]) -> None:
        menu = self._menu(ids[0])
        if name == "建造":
            for label, page in (("舞台组件", "stage"), ("设备库", "devices"), ("地形画笔", "terrain")):
                menu.addAction(label, partial(self.open_palette, page))
            extras = menu.addMenu("视觉定位点")
            for key in ("drone", "firework", "stage_pyro", "laser"):
                extras.addAction(AUXILIARY_BY_KEY[key].label, partial(self._select, key))
            menu.addSeparator()
        for pid in ids:
            spec = self.owner.registry.get_spec(pid)
            if spec is not None:
                menu.addAction(load_tabler_icon(spec.icon_name, size=16), spec.title, partial(self.show_tool, pid))
        menu.aboutToHide.connect(self._mark_tabs)
        self._popup(menu, self.tabs[name], True)

    def open_palette(self, page: str) -> None:
        self.close_tool()
        self.importer.reset()
        self.palette_bar.show_page(page)

    def _mark_tabs(self) -> None:
        for name, _, ids in _CATEGORIES:
            self.tabs[name].setChecked(self.tool in ids or (not self.tool and name == "建造"))

    def _select(self, component: str) -> None:
        self.close_tool()
        self.importer.hide()
        self.owner.sound_player.play_world("select")
        if component == "scene_model":
            self.builder.cancel()
            self.importer.choose()
        else:
            if component in ("drone", "firework", "stage_pyro", "laser"):
                self.palette_bar.clear_selection()
            self.builder.begin(component)
        self.arrange()

    def _toggle_extent(self) -> None:
        self.expand.setText("缩回" if self.expand.isChecked() else "展开")
        self.arrange()

    def show_tool(self, pid: str) -> None:
        if not self.active or self.owner.registry.get_spec(pid) is None:
            return
        if self.home.isVisible():
            self._end_preview()
            self._play()
        if self.tool == pid or pid in _VIEW:
            self.close_tool()
            return
        self.close_tool()
        self.builder.cancel()
        dock = self.owner.dock_host.ensure_panel_dock(pid)
        if dock.widget() is None:
            self.owner.show_status_message("此工具未加载")
            return
        self.sheet = _Borrow(dock)
        self.tool = pid
        if isinstance(self.sheet.widget, Scene3DLibraryPanel):
            self.sheet.widget.stage_placement = self._select
        self.owner.sound_player.play_world("select")
        self.heading.setText("   " + dock.windowTitle())
        self.sheet_scroll.setWidget(self.sheet.widget)
        self.palette_bar.hide()
        self.frame.show()
        self.frame.raise_()
        self.sheet.widget.show()
        self._mark_tabs()
        self.arrange()

    def close_tool(self) -> None:
        if self.sheet is not None:
            self.frame.hide()
            if isinstance(self.sheet.widget, Scene3DLibraryPanel):
                self.sheet.widget.stage_placement = None
            self.sheet_scroll.takeWidget()
            self.sheet.restore()
            self.sheet = None
            self.expand.setChecked(False)
            self.expand.setText("展开")
        self.tool = ""
        if self.home.isHidden():
            self.palette_bar.show()
        self._mark_tabs()
        self.arrange()

    def enter(self, *, home: bool = False, fresh: bool = False) -> None:
        if self.active:
            return
        win = self.owner
        host = win.dock_host
        dock = host.ensure_panel_dock("scene3d_view")
        if win.dx12_viewport is None or dock.widget() is not win.dx12_viewport:
            win.show_status_message("当前视口无法切入舞台世界，已保留工程布局。")
            return
        self.active = True
        self.tools_shown = False
        self.view = win.dx12_viewport
        self.dock = _Borrow(dock)
        self.view.setParent(self)
        self.view.show_edit_tools(False)
        self.view.show()
        self._old = [(w, not w.isHidden()) for w in (win.menuBar(), win.workspace_bar, win.panel_bar, host.manager)]
        for w, _ in self._old:
            w.hide()
        if not self.ready:
            self._setup()
        win.installEventFilter(self)
        self.fit_window()
        self.show()
        self.raise_()
        if home:
            self.open_home(fresh=fresh)
        else:
            self._play()

    def sync_transport(self) -> None:
        if not self.active or not self.ready or self.bar.isHidden():
            return
        playing = self.owner.ctx.playback.telemetry().state == PlaybackState.PLAYING
        button = self.top_keys["play"]
        text = "暂停" if playing else "播放"
        if button.text() != text:
            button.setText(text)
            button.setAccessibleName(text)
            button.glyph = load_tabler_icon(
                "player-pause" if playing else "player-play", size=18, color=tone("accent_fg").name()
            )

    def _play(self) -> None:
        self.home.hide()
        self.bar.show()
        self.sync_transport()
        self.rail.show()
        self.palette_bar.show()
        self._mark_tabs()
        self.arrange()
        self.view.surface.setFocus()

    def open_home(self, *, fresh: bool = False) -> None:
        self.builder.cancel()
        self.importer.reset()
        self._restore_weather()
        self.close_tool()
        for w in (self.bar, self.rail, self.palette_bar):
            w.hide()
        doc = self.owner.ctx.session.document
        self._preview_source = doc
        key = WORLDS[0].key if fresh else world_key(doc)
        self.home.title = "选择星球    /    中央留给喷泉设计" if fresh else f"{doc.metadata.name}   ·   保留当前布置"
        self.home.select(key, notify=False)
        self.home.show()
        self.home.raise_()
        self.home.start.setFocus()
        self.arrange()
        if fresh:
            QTimer.singleShot(
                0, self, lambda: self.preview(key) if self.home.isVisible() and self.home.key == key else None
            )

    def preview(self, key: str, *, user_action: bool = False) -> None:
        if not self.active or self.owner.ctx.session.document is not self._preview_source:
            return
        self.owner.runtime_driver.sync_scene(document=with_world(self._preview_source, key))
        if user_action and self.home.isVisible() and self.home.key == key:
            self.owner.sound_player.play_world("map")
        if key:
            self.focus_stage()

    def focus_stage(self, *, construction: bool = False) -> None:
        try:
            focus_world(self.owner.ctx.render3d, construction=construction)
        except (RuntimeError, ValueError, OSError, AttributeError):
            self.owner.show_status_message("舞台视口尚未就绪")

    def _end_preview(self) -> None:
        if self._preview_source is not None:
            self._preview_source = None
            self.owner.runtime_driver.sync_scene()

    def choose(self, key: str) -> None:
        source = self._preview_source
        if source is None or source is not self.owner.ctx.session.document:
            self.open_home()
            self.owner.show_status_message("工程已经变化，请重新选择地图。")
            return
        if world_key(source) != key:
            command = TransformDocumentCommand(
                lambda doc: with_world(doc, key) if doc is source else doc, label="切换舞台地图"
            )
            self.owner.ctx.commands.execute(command)
        self._end_preview()
        self._play()
        self.owner.sound_player.play_world("enter")

    def escape(self, *, stop_first: bool = False) -> None:
        if stop_first:
            playback = getattr(self.owner.ctx, "playback", None)
            if not self.active or (playback is not None and playback.telemetry().state != PlaybackState.IDLE):
                self.commands["transport.stop"]()
                return
        self.owner.sound_player.play_world("cancel")
        if self.builder.active:
            self.builder.cancel()
        elif self.tool:
            self.close_tool()
        elif not self.home.isHidden():
            self._end_preview()
            self._play()
        else:
            self.open_home()

    def leave(self) -> None:
        if not self.active:
            return
        self._end_preview()
        self.owner.removeEventFilter(self)
        self._restore_weather()
        self.builder.cancel()
        self.importer.reset()
        self.close_tool()
        self.active = False
        self.hide()
        self.view.show_edit_tools(True)
        if self.dock is not None:
            self.dock.restore()
            self.dock = None
        for widget, visible in self._old:
            widget.setVisible(visible)
        self._old.clear()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if self.active and event.type() == QEvent.Type.Resize:
            if watched is self.owner:
                self.fit_window()
            elif watched is self.palette_bar:
                self.arrange()
        return False

    def fit_window(self) -> None:
        self.setGeometry(0, 0, self.owner.width(), max(1, self.owner.height() - self.owner.status_bar_widget.height()))
        self.arrange()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        if self.ready:
            self.arrange()

    def arrange(self) -> None:
        if not self.ready:
            return
        w, h = self.width(), self.height()
        self.view.setGeometry(0, 52 if self.tools_shown else 0, w, h - (52 if self.tools_shown else 0))
        self.view.lower()
        home_width = max(340, min(930, w - 48))
        home_height = min(318, max(225, h - 18))
        self.home.setGeometry((w - home_width) // 2, max(8, h - home_height - 28), home_width, home_height)
        bw = min(872, w - 24)
        self.bar.setGeometry((w - bw) // 2, 10, bw, 46)
        for key in ("undo", "redo"):
            self.top_keys[key].setVisible(w >= 730)
        self.rail.setGeometry(12, max(62, (h - 250) // 2), 89, 250)
        width = min(980, max(296, w - 140))
        self.palette_bar.setGeometry(
            (w - width) // 2 + 36, h - 18 - self.palette_bar.height(), width, self.palette_bar.height()
        )
        bw = min(750, width)
        self.builder.setGeometry((w - bw) // 2 + 36, self.palette_bar.y() - 101, bw, 94)
        self.importer.setGeometry((w - width) // 2 + 36, self.palette_bar.y() - 44, width, 40)
        x0 = 116
        fw = w - x0 - 14
        if self.expand.isChecked():
            self.frame.setGeometry(x0, 68, fw, h - 82)
        elif self.tool in _BOTTOM:
            height = min(h - 90, max(295, int(h * 0.47)))
            self.frame.setGeometry(x0, h - height - 14, fw, height)
        else:
            width = min(fw, max(390, int(w * 0.38)))
            self.frame.setGeometry(w - 14 - width, 68, width, h - 82)
