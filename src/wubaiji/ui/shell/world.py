"""Stage-first workspace. Borrow each live dock widget and return it to the same ADS dock."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from functools import partial
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QScrollArea, QVBoxLayout, QWidget

from wubaiji.application.commands import TransformDocumentCommand
from wubaiji.domain.enums import PlaybackState
from wubaiji.infrastructure.scene_snapshot import import_model
from wubaiji.infrastructure.world_environments import WORLDS, focus_world
from wubaiji.infrastructure.world_maps import with_world, world_key
from wubaiji.infrastructure.world_weather import WEATHERS, weather_blend, weather_state
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY
from wubaiji.ui.panels.scene3d.library_panel import Scene3DLibraryPanel
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.painting import ui_font

from ._world_build import WorldBuild
from ._world_commands import CommandDeck
from ._world_composition import StageGlass
from ._world_engineering import EngineeringStrip
from ._world_home import Key, Surface, WorldHome, raised
from ._world_hud import HudKey, HudStrip
from ._world_import import WorldImport
from ._world_live import add_live_controls
from ._world_motion import StageMotion
from ._world_music import WorldMusic
from ._world_options import WorldOptions
from ._world_orbit import OrbitNavigator
from ._world_palette import WorldPalette
from ._world_settings_key import OrbitSettingsKey
from ._world_sheet import VIEW_PANELS, BorrowedDock, SheetController

_LOG = logging.getLogger(__name__)
_CATEGORIES = (
    ("建造", "packages", ("scene3d_library", "scene3d_objects", "scene3d_properties", "topview")),
    ("编排", "timeline-event", ("timeline", "programme", "clip_studio", "oarsmen_stage", "route_animator")),
    ("效果", "sparkles", ("programmer", "effects", "matrix", "dispatch", "modifier_studio", "processor")),
    ("音乐", "wave-sine", ("audio_mod_draw", "audio_mod_editor", "ai_chat")),
    ("控制", "adjustments", ("patch", "fixture_groups", "network", "monitor", "channel_controller", "joystick")),
)
_BOTTOM = frozenset(("timeline", "clip_studio", "dispatch", "audio_mod_draw", "programme", "matrix", "route_animator"))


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
        self.engineering = False
        self.music = WorldMusic(self)
        self._overlay: QWidget | None = None
        self._blocked: list[QWidget] = []
        self._import_source: Any = None
        self.tool = ""
        self.sheet: BorrowedDock | None = None
        self.dock: BorrowedDock | None = None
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
        self.commands["file.preferences"] = self.commands["file.settings"]
        routed = {
            "file.settings",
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
        if self._overlay is not None:
            if key == "panel.close_active":
                self._close_overlay()
            return False
        if key == "file.settings":
            self._open_options()
            return True
        if key.startswith("workspace.") or key == "view.toggle_panel_toolbar":
            self._workspace(key)
            return True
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
        from ._world_workspace import dispatch_panel

        return dispatch_panel(self, key, self._tool_actions.get(key))

    def _setup(self) -> None:
        self.motion = StageMotion(self)
        self.home = WorldHome(self)
        self.orbit = OrbitNavigator(self.owner, self.home)
        self.home.chosen.connect(self.orbit.approach)
        self.orbit.landed.connect(self.choose)
        self.home.preview.connect(partial(self.preview, user_action=True))
        self.home.workbench.connect(partial(self.set_engineering, True))
        self.home.import_requested.connect(self._open_import)
        self.settings_key = OrbitSettingsKey(self, self._open_options)
        self.production = EngineeringStrip(self.owner.ctx, self)
        self.production.tool_requested.connect(self.show_tool)
        self.options = WorldOptions(self.owner, self)
        self.options.dismissed.connect(self._close_overlay)
        self.options.apply_preferences()
        self.home.open_project.connect(self.commands["file.open"])
        self.bar = HudStrip(self, self.owner.shortcut_manager)
        self.bar.add("map", "地图", self.open_home)
        self.bar.add("sky", "天气", self._weather_menu)
        self.bar.add("camera", "镜头", self._camera_menu)
        self.bar.add("play", "播放", self.commands["transport.play_pause"], "transport.play_pause")
        self.bar.add("stop", "停止", self.commands["transport.stop"], "transport.stop")
        self.bar.add("file", "工程", self._file_menu)
        self.bar.add("undo", "撤销", self.commands["edit.undo"], "edit.undo")
        self.bar.add("redo", "重做", self.commands["edit.redo"], "edit.redo")
        self.bar.add("exit", "工程模式", self.toggle_engineering)
        self.top_keys = self.bar.keys
        for key in ("play", "stop"):
            self.top_keys[key].clicked.connect(self.sync_transport)
        for key, button in self.top_keys.items():
            button.setObjectName("world_" + key)
        self.rail = HudStrip(self, self.owner.shortcut_manager, vertical=True)
        self.tabs: dict[str, HudKey] = {}
        for name, icon, ids in _CATEGORIES:
            tab = self.rail.add(icon, name, partial(self._category, name, ids))
            tab.setObjectName("worldTab_" + ids[0])
            self.tabs[name] = tab
        self.palette_bar = WorldPalette(self, ctx=self.owner.ctx)
        self.builder = WorldBuild(self.owner.ctx, self.view.surface, self, driver=self.owner.runtime_driver)
        self.builder.notice.connect(self.owner.show_status_message)
        self.builder.placed.connect(
            lambda: self.owner.sound_player.play_world("brush" if self.builder.mode == "brush" else "place")
        )
        self.builder.dismissed.connect(partial(self.owner.sound_player.play_world, "cancel"))
        self.owner.runtime_driver.world_changing.connect(self._restore_weather)
        self.owner.runtime_driver.world_changed.connect(self._world_changed)
        self._world_changed(world_key(self.owner.ctx.session.document))
        self.builder.cancelled.connect(self.palette_bar.clear_selection)
        self.palette_bar.selected.connect(self._select)
        self.palette_bar.cancelled.connect(self.builder.dismiss)
        self.palette_bar.installEventFilter(self)
        self.frame = Surface(self)

        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(6, 3, 6, 6)
        layout.setSpacing(4)
        heading = QHBoxLayout()
        heading.setSpacing(4)
        self.heading = QLabel(self.frame)
        self.heading.setFont(ui_font(10, bold=True))
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.expand = Key("展开", "arrows-maximize", self.frame, self._toggle_extent)
        self.expand.setCheckable(True)
        self.dismiss = Key("收起", "chevron-down", self.frame, self.close_tool)
        self.dismiss.setObjectName("worldDismiss")
        self.sheet_scroll = QScrollArea(self.frame)
        self.sheet_scroll.setWidgetResizable(True)
        self.sheet_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.sheet_ui = SheetController(self, _CATEGORIES, VIEW_PANELS)
        self.sheet_tabs = self.sheet_ui.tabs
        heading.addWidget(self.sheet_ui.group)
        heading.addWidget(self.sheet_tabs, 1)
        heading.addWidget(self.sheet_ui.chooser, 1)
        heading.addWidget(self.heading)
        heading.addWidget(self.sheet_ui.pair_key)
        heading.addWidget(self.expand)
        heading.addWidget(self.dismiss)
        layout.addLayout(heading)
        layout.addWidget(self.sheet_ui.splitter, 1)
        self.importer = WorldImport(self)
        self.importer.chosen.connect(self._import_model)
        self.importer.cancelled.connect(self._close_overlay)
        for item in (
            self.rail,
            self.bar,
            self.palette_bar,
            self.builder,
            self.frame,
            self.home,
            self.settings_key,
            self.production,
            self.importer,
            self.options,
        ):
            item.hide()
            raised(item)
        self._glass = tuple(
            StageGlass(item, alpha)
            for item, alpha in (
                (self.bar, 228),
                (self.rail, 226),
                (self.palette_bar, 232),
                (self.builder, 236),
                (self.home, 232),
                (self.settings_key, 228),
            )
        )
        self.ready = True

    @property
    def content_left(self) -> int:
        wide = self.width() >= 960 and self.height() >= 485
        return 322 if self.engineering and wide and self.home.isHidden() else 116

    def _workspace(self, key: str) -> None:
        from ._world_workspace import activate_workspace

        activate_workspace(self, key)

    def toggle_engineering(self) -> None:
        self.set_engineering(not self.engineering)

    def set_engineering(self, enabled: bool) -> None:
        self.motion.finish()
        self.engineering = enabled
        self.top_keys["exit"].setText("游玩模式" if enabled else "工程模式")
        if not self.home.isHidden():
            self._end_preview()
            self._play()
        if enabled:
            self.production.refresh()
        self.arrange()
        if enabled:
            self.motion.enter(self.production, dx=-22)

    def _present(self, panel: WorldOptions | WorldImport) -> None:
        if self._overlay is not None:
            return
        self.motion.finish()
        self.settings_key.hide()
        self._overlay = panel
        self.orbit.interrupt()
        controls = (
            self.home,
            self.bar,
            self.rail,
            self.production,
            self.builder,
            self.settings_key,
            self.palette_bar,
            self.frame,
            self.view,
        )
        self._blocked = [control for control in controls if control.isEnabled()]
        for control in self._blocked:
            control.setEnabled(False)
        self.arrange()
        panel.show()
        panel.raise_()
        panel.begin()
        self.motion.enter(panel, dy=14, omega=32)

    def _close_overlay(self) -> None:
        panel, self._overlay = self._overlay, None
        if panel is None:
            return
        self._import_source = None
        if panel is self.options:
            self.options.reset()
            self.options.hide()
        else:
            self.importer.reset()
        for control in self._blocked:
            control.setEnabled(True)
        self._blocked.clear()
        if not self.home.isHidden():
            self.settings_key.show()
            (self.settings_key if panel is self.options else self.home.free).setFocus()
        else:
            self.view.surface.setFocus()

    def _open_options(self) -> None:
        self._present(self.options)

    def _open_import(self) -> None:
        if self._overlay is None:
            self._import_source = self.owner.ctx.session.document
            self._present(self.importer)

    def _import_model(self, path: str) -> None:
        if self._overlay is not self.importer:
            return
        source = self._import_source
        custom = not self.home.isHidden()
        self._close_overlay()
        ctx = self.owner.ctx
        if source is None or source is not ctx.session.document or (custom and source is not self._preview_source):
            self.owner.show_status_message("工程已经变化，请重新选择模型。")
            return
        try:
            dest = import_model(
                with_world(source, "") if custom else source,
                source=path,
                project_file=ctx.session.file_path,
                identity=f"aux_scene_model_{uuid.uuid4().hex}",
                position=(0.0, 0.0, 0.0),
            )
        except (OSError, ValueError, RuntimeError):
            _LOG.warning("Model reference unavailable", exc_info=True)
            self.owner.show_status_message("无法导入，请检查模型路径和格式。")
            return
        ctx.commands.execute(
            TransformDocumentCommand(
                lambda doc: dest if doc is source else doc, label="导入自建场地" if custom else "导入场景模型"
            )
        )
        if custom:
            self._end_preview(entering=True)
            self._play()
        self.palette_bar.clear_selection()
        self.owner.sound_player.play_world("enter" if custom else "place")

    def _menu(self, key: str) -> QMenu:
        menu = QMenu(self.owner)
        menu.setObjectName("worldMenu_" + key)
        return menu

    def _command_deck(self) -> CommandDeck | None:
        return self.findChild(CommandDeck, options=Qt.FindChildOption.FindDirectChildrenOnly)

    def _popup(self, menu: QMenu, anchor: HudKey) -> None:
        deck = self._command_deck() or CommandDeck(self)
        deck.present(menu, anchor)

    def _file_menu(self) -> None:
        menu = self._menu("file")
        for label, key, icon in (
            ("新建工程", "file.new", "plus"),
            ("打开工程…", "file.open", "folder-open"),
            ("保存", "file.save", "device-floppy"),
            ("另存为…", "file.save_as", "files"),
            ("Godot 舞台", "view.godot_stage", "sparkles"),
            ("命令面板", "view.command_palette", "search"),
            ("画质与选项", "file.settings", "settings"),
            ("高级首选项", "file.preferences", "adjustments"),
        ):
            action = menu.addAction(load_tabler_icon(icon, size=20), label, self.commands[key])
            action.setProperty("worldCommand", key)
        menu.addSeparator()
        for action in self.owner.menuBar().actions():
            nested = action.menu()
            if nested is not None:
                menu.addMenu(nested)
        self._popup(menu, self.top_keys["file"])

    def _camera_menu(self) -> None:
        menu = self._menu("camera")
        menu.addAction("返回舞台", self.focus_stage).setProperty("worldSymbol", "camera")
        build = menu.addAction("喷泉建造视角", partial(self.focus_stage, construction=True))
        build.setProperty("worldSymbol", "packages")
        for key, name, icon in (
            ("top", "俯视", "grid-dots"),
            ("front", "正视", "square"),
            ("iso", "等轴测", "box"),
            ("closeup", "对准选中项", "focus-2"),
        ):
            menu.addAction(load_tabler_icon(icon, size=20), name, partial(self.view.camera_preset, key))
        menu.addSeparator()
        show = menu.addAction("精细变换与相机工具")
        show.setProperty("worldSymbol", "adjustments")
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
            action.setProperty("worldSymbol", key)
            action.setCheckable(True)
            action.setChecked(key == self._weather_key)
        menu.addSeparator()
        environment = menu.addAction("环境、光照与水体…", self.commands["view.environment_3d"])
        environment.setProperty("worldSymbol", "adjustments")
        menu.addAction("选择地图", self.open_home).setProperty("worldSymbol", "map")
        self._popup(menu, self.top_keys["sky"])

    def _world_changed(self, key: str) -> None:
        self._stop_weather()
        self._weather = None
        self._weather_key = "baseline"
        self.options.apply_stage()
        self.top_keys["sky"].set_status("天气", "baseline")
        self.top_keys["map"].set_status(next((w.name for w in WORLDS if w.key == key), "地图"), "map")

    def _stop_weather(self) -> None:
        if self._weather_token is not None:
            token, self._weather_token = self._weather_token, None
            self.owner.tick_scheduler.unregister(token)
        self._weather_start = {}
        self._weather_end = {}

    def weather(self, key: str) -> None:
        from wubaiji.infrastructure.world_weather import WeatherTransition

        # A menu action can outlive its stage, including the lead-in to orbit.
        if not getattr(self, "active", True) or (hasattr(self, "home") and self.home.isVisible()):
            return
        if (hasattr(self, "_preview_source") and self._preview_source is not None) or (
            hasattr(self, "orbit") and self.orbit.active
        ):
            return
        host = self.owner.ctx.render3d
        environment = getattr(host, "environment_state", None)
        if self.owner.runtime_driver.scene_pending or not getattr(host, "is_ready", False) or environment is None:
            self.owner.show_status_message("请等三维场景就绪后再切换天气。")
            return
        if key == self._weather_key:
            return
        label = next((w.name for w in WEATHERS if w.key == key), None)
        if label is None and key != "baseline":
            return
        playback = getattr(self.owner.ctx, "playback", None)
        position_s = playback.telemetry().position_s if playback is not None else 0.0
        preview = WeatherTransition.begin(key, environment, self._weather, position_s)
        if self._weather_token is None:
            # UiTickScheduler copies callbacks. Reject an old copy even after re-entry.
            def tick(dt: float) -> None:
                if self._weather_token == token:
                    self._step_weather(dt)

            try:
                token = self.owner.tick_scheduler.register(10, tick)
            except RuntimeError:
                self.owner.show_status_message("天气预览暂不可用。")
                return
            self._weather_token = token
        self._weather = preview.baseline
        self._weather_start = preview.start
        self._weather_end = preview.target
        self._weather_clock = preview.clock
        self._weather_at = time.monotonic()
        self._weather_key = key
        self.top_keys["sky"].set_status(label or "天气", key)
        if preview.clock.automatic:
            self.owner.show_status_message("自动昼夜与天气")

    def _step_weather(self, _dt: float) -> None:
        if self._weather_token is None or self._weather is None:
            return
        clock = self._weather_clock
        playback = getattr(self.owner.ctx, "playback", None)
        telemetry = playback.telemetry() if playback is not None else None
        playing = telemetry is not None and telemetry.state == PlaybackState.PLAYING
        age = time.monotonic() - self._weather_at
        if not clock.advance(age, playing=playing, paused=self.owner.runtime_driver.scene_pending):
            return
        try:
            target = self._weather_end
            if clock.automatic:
                target = weather_state(self._weather_key, target, elapsed_s=clock.elapsed_s)
            if clock.progress < 1:
                position_s = telemetry.position_s if telemetry is not None else 0.0
                target = weather_blend(self._weather_start, target, clock.progress, position_s=position_s)
            self.owner.ctx.render3d.set_environment_state(instant=True, **target)
        except (RuntimeError, ValueError, OSError, KeyError, TypeError):
            _LOG.warning("Weather preview unavailable", exc_info=True)
            self._restore_weather()
            self.owner.show_status_message("天气预览已停止，请检查三维引擎。")
            return
        if not clock.automatic and clock.progress >= 1.0:
            self._stop_weather()
            # The map's original solar settings are live again. Release them to the operator.
            self._weather = None if self._weather_key == "baseline" else weather_state("baseline", self._weather)

    def _restore_weather(self) -> None:
        self._stop_weather()
        if self._weather is not None:
            baseline, self._weather = self._weather, None
            self._weather_key = "baseline"
            self.top_keys["sky"].set_status("天气", "baseline")
            try:
                self.owner.ctx.render3d.set_environment_state(instant=True, **baseline)
            except (RuntimeError, ValueError, OSError):
                _LOG.warning("Weather restoration failed", exc_info=True)
                self.owner.show_status_message("地图天气未能恢复，请检查三维引擎。")

    def _category(self, name: str, ids: tuple[str, ...]) -> None:
        menu = self._menu(ids[0])
        if name == "建造":
            for label, page, icon in (
                ("舞台组件", "stage", "stack-2"),
                ("设备库", "devices", "plug"),
                ("地形画笔", "terrain", "brush"),
            ):
                action = menu.addAction(load_tabler_icon(icon, size=20), label, partial(self.open_palette, page))
                action.setCheckable(True)
                action.setChecked(not self.tool and self.palette_bar.page == page)
            extras = menu.addMenu("视觉定位点")
            extras.setIcon(load_tabler_icon("focus-2", size=20))
            for key in ("drone", "firework", "stage_pyro", "laser"):
                extras.addAction(AUXILIARY_BY_KEY[key].label, partial(self._select, key))
            menu.addSeparator()
        for pid in ids:
            spec = self.owner.registry.get_spec(pid)
            if spec is not None:
                icon = load_tabler_icon(spec.icon_name, size=20)
                action = menu.addAction(icon, spec.title, partial(self.show_tool, pid))
                action.setProperty("worldCommand", "panel." + pid)
                action.setCheckable(True)
                action.setChecked(self.tool == pid)
        add_live_controls(menu, name, self.owner)
        self._popup(menu, self.tabs[name])

    def open_palette(self, page: str) -> None:
        self.close_tool()
        self.importer.reset()
        self.palette_bar.show_page(page)

    def _mark_tabs(self) -> None:
        for name, _, ids in _CATEGORIES:
            self.tabs[name].setChecked(self.tool in ids or (not self.tool and name == "建造"))

    def _select(self, component: str) -> None:
        self.close_tool()
        self._close_overlay()
        self.owner.sound_player.play_world("select")
        if component == "scene_model":
            self.builder.cancel()
            self._open_import()
        else:
            if component in ("drone", "firework", "stage_pyro", "laser"):
                self.palette_bar.clear_selection()
            self.builder.begin(component)
        self.arrange()

    def _toggle_extent(self) -> None:
        self.expand.setText("缩回" if self.expand.isChecked() else "展开")
        self.arrange()

    def show_pair(self) -> bool:
        return self.active and self.sheet_ui.show_pair()

    def show_tool(self, pid: str) -> None:
        if not self.active or self.owner.registry.get_spec(pid) is None:
            return
        pid = self.sheet_ui.tool_id(pid)
        if self.home.isVisible():
            self._end_preview()
            self._play()
        if (self.tool == pid and not self.sheet_ui.paired) or pid in VIEW_PANELS:
            self.close_tool()
            return
        dock = self.sheet_ui.prepare(pid)
        if dock is None:
            self.owner.show_status_message("此工具未加载")
            return
        self.close_tool(switching=True)
        self.builder.cancel()
        self.importer.reset()
        self.sheet = BorrowedDock(dock)
        self.tool = pid
        if isinstance(self.sheet.widget, Scene3DLibraryPanel):
            self.sheet.widget.stage_placement = self._select
        self.owner.sound_player.play_world("select")
        self.palette_bar.hide()
        self.sheet_ui.mount(pid, dock.windowTitle(), self.sheet.widget)
        self.frame.show()
        self.arrange()
        self.frame.raise_()
        self.sheet_ui.restore_position(pid)
        self.motion.enter(self.sheet_scroll, dy=5)
        self._mark_tabs()

    def close_tool(self, *, switching: bool = False) -> None:
        deck = self._command_deck()
        if deck is not None and deck.isVisible():
            deck.dismiss(restore=False)
        if self.sheet is not None:
            if not switching:
                self.frame.hide()
            if isinstance(self.sheet.widget, Scene3DLibraryPanel):
                self.sheet.widget.stage_placement = None
            self.sheet_ui.unmount(self.tool)
            self.sheet.restore()
            self.sheet = None
        self.tool = ""
        if switching:
            return
        if self.expand.isChecked():
            self.expand.setChecked(False)
            self.expand.setText("展开")
        if self.home.isHidden():
            self.palette_bar.show()
            self.view.surface.setFocus()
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
        self.dock = BorrowedDock(dock)
        self.view.setParent(self)
        if hasattr(self.view, "set_stage_navigation"):
            self.view.set_stage_navigation(True)
        self.view.show_edit_tools(False)
        self.view.show()
        self._old = [
            (w, not w.isHidden())
            for w in (win.menuBar(), win.workspace_bar, win.panel_bar, host.manager, win.status_bar_widget)
        ]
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
        if not self.active or not self.ready:
            return
        snapshot = self.owner.ctx.playback.telemetry()
        self.music.sync(
            menu=not self.home.isHidden(),
            idle=snapshot.state == PlaybackState.IDLE,
            foreground=self.isVisible() and self.owner.isActiveWindow() and not self.owner.isMinimized(),
        )
        if self.bar.isHidden():
            return
        if self.production.isVisible():
            self.production.refresh()
        self.top_keys["play"].sync_playback(snapshot.state == PlaybackState.PLAYING, snapshot.position_s)

    def _play(self) -> None:
        self.home.hide()
        self.settings_key.hide()
        self.owner.status_bar_widget.show()
        self.fit_window()
        self.bar.show()
        self.sync_transport()
        self.rail.show()
        self.palette_bar.show()
        self._mark_tabs()
        self.arrange()
        self.motion.enter(self.bar, dy=-14, omega=38)
        self.motion.enter(self.rail, dx=-18, omega=32)
        self.motion.enter(self.palette_bar, dy=24, omega=26)
        self.view.surface.setFocus()

    def open_home(self, *, fresh: bool = False) -> None:
        self._close_overlay()
        self.builder.cancel()
        self.owner.status_bar_widget.hide()
        self.settings_key.show()
        self.settings_key.raise_()
        self._restore_weather()
        self.close_tool()
        for w in (self.bar, self.rail, self.palette_bar):
            w.hide()
        doc = self.owner.ctx.session.document
        self._preview_source = doc
        key = WORLDS[0].key if fresh else world_key(doc)
        self.home.title = "选择星球" if fresh else doc.metadata.name
        self.home.select(key, notify=False)
        self.home.show()
        self.home.raise_()
        self.home.start.setFocus()
        self.fit_window()
        self.orbit.begin(key)
        self.motion.enter(self.home, dy=18)

    def preview(self, key: str, *, user_action: bool = False) -> None:
        if not self.active or self.owner.ctx.session.document is not self._preview_source:
            return
        self.orbit.select(key)
        if user_action and self.home.isVisible() and self.home.key == key:
            self.owner.sound_player.play_world("map")

    def focus_stage(self, *, construction: bool = False) -> None:
        try:
            focus_world(self.owner.ctx.render3d, construction=construction)
        except (RuntimeError, ValueError, OSError, AttributeError):
            self.owner.show_status_message("舞台视口尚未就绪")

    def _end_preview(self, *, entering: bool = False) -> None:
        self._preview_source = None
        self.orbit.end(entering=entering)
        self.options.apply_stage()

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
        self._end_preview(entering=bool(key))
        self._play()
        self.owner.sound_player.play_world("enter")

    def escape(self, *, stop_first: bool = False) -> None:
        if stop_first:
            playback = getattr(self.owner.ctx, "playback", None)
            if not self.active or (playback is not None and playback.telemetry().state != PlaybackState.IDLE):
                self.commands["transport.stop"]()
                return
        if self._overlay is not None:
            self._close_overlay()
            return
        deck = self._command_deck()
        if deck is not None and deck.isVisible():
            deck.back()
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
        self.motion.finish()
        self.music.stop()
        self._close_overlay()
        self._end_preview()
        self.owner.removeEventFilter(self)
        self._restore_weather()
        self.builder.cancel()
        self.importer.reset()
        self.close_tool()
        self.active = False
        self.hide()
        if hasattr(self.view, "set_stage_navigation"):
            self.view.set_stage_navigation(False)
        self.view.show_edit_tools(True)
        if self.dock is not None:
            self.dock.restore()
            self.dock = None
        for widget, visible in self._old:
            widget.setVisible(visible)
        self._old.clear()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.owner and event.type() == QEvent.Type.WindowDeactivate:
            self.music.stop()
        if self.active and event.type() == QEvent.Type.Resize:
            if watched is self.owner:
                self.fit_window()
            elif watched is self.palette_bar:
                self.arrange()
        return False

    def fit_window(self) -> None:
        status = self.owner.status_bar_widget
        self.setGeometry(
            0, 0, self.owner.width(), max(1, self.owner.height() - (0 if status.isHidden() else status.height()))
        )
        self.arrange()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        if self.ready:
            self.arrange()

    def arrange(self) -> None:
        if not self.ready:
            return
        w, h = self.width(), self.height()
        self.motion.finish()
        self.settings_key.setGeometry(max(4, w - 110), 16, 92, 38)
        left = self.content_left
        self.production.setGeometry(114, 68, 196, max(1, h - 82))
        self.production.setVisible(left > 116)
        self.view.lower()
        home_width = max(340, min(854, w - 32))
        home_height = self.home.heightForWidth(home_width)
        self.home.setGeometry((w - home_width) // 2, max(8, h - home_height - 18), home_width, home_height)
        bw = min(872, w - 24)
        self.bar.setGeometry((w - bw) // 2, 10, bw, 46)
        self.rail.setGeometry(12, max(62, (h - 250) // 2), 89, 250)
        width = min(980, max(240, w - left - 16))
        middle = (w + left - 16) // 2
        self.palette_bar.setGeometry(
            middle - width // 2, h - 18 - self.palette_bar.height(), width, self.palette_bar.height()
        )
        bw = min(750, width)
        self.builder.setGeometry(middle - bw // 2, self.palette_bar.y() - 101, bw, 94)
        self.sheet_ui.arrange(w, h, self.tool in _BOTTOM)
        if self.engineering and self.home.isHidden() and not self.expand.isChecked():
            lower = self.frame if self.tool else self.builder if self.builder.active else self.palette_bar
            self.view.setGeometry(left, 64, max(1, w - left - 14), max(1, lower.y() - 70))
        else:
            top = 52 if self.tools_shown and self.home.isHidden() else 0
            self.view.setGeometry(0, top, w, h - top)
        if self._overlay is not None:
            ow, oh = (900, 620) if self._overlay is self.options else (740, 468)
            ow, oh = min(w - 16, ow), min(h - 16, oh)
            self._overlay.setGeometry((w - ow) // 2, (h - oh) // 2, ow, oh)
        deck = self._command_deck()
        if deck is not None and deck.isVisible():
            deck.reflow()
