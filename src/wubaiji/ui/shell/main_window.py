"""Thin commercial `MainWindow(QMainWindow)` shell receiving injected `ApplicationContext`.

Design invariants:
- ZERO global singleton lookups, ZERO file-IO/DMX business logic, ZERO `sip.delete` hacks,
  ZERO cross-panel `getattr(..., "_priv")` pokes.
- Composes `DockWorkspaceHost` (`PySide6QtAds`), `FlipTransitionOrchestrator` (380ms
  Liquid Glass, 0 DX12 black-frame), `Dx12ViewportWidget`, `WorkspaceToolBar`,
  `PanelToggleToolBar`, `WorkbenchStatusBar`, `MenuBarBuilder`, `ShortcutManager` (41
  shortcuts), `UiSoundPlayer` (muted by default), `HelpViewer` (zero QtWebEngine),
  `QtEventBridge`, and `UiTickScheduler` (UI-only read snapshots — never drives DMX).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import QDialog, QFileDialog, QMainWindow, QMessageBox, QWidget

from wubaiji.domain.enums import InterlockState, PlaybackState, RecordState, UiMode, Visual3DMode
from wubaiji.ui.dialogs import (
    AboutLicensesDialog,
    CodecExportDialog,
    CodecImportDialog,
    Environment3DDialog,
    FixtureProfileDialog,
    HydraulicNetworkDialog,
    SafetyInterlockDialog,
    SettingsDialog,
    VideoExportDialog,
)
from wubaiji.ui.qt_bridge import QtEventBridge, UiTickScheduler

from ._main_window_actions import (
    handle_audio_source_changed,
    handle_light_output_toggled,
    handle_linker_toggled,
    handle_point_layout_requested,
    handle_quick_toolbar_action,
    open_command_palette,
    persist_camera_bookmark,
)
from ._main_window_chrome import (
    bootstrap_main_window_theme,
    build_main_window_action_map,
    build_shortcuts_reference_dialog,
    open_fixture_profile_modal,
    open_micro_sculpt_for_selection,
    show_mcp_status_dialog,
)
from ._runtime_driver import MainWindowRuntimeDriver
from .dock_host import DEFAULT_CLASSIC_WORKSPACE, MINIMAL_WORKSPACE_ID, DockWorkspaceHost
from .dx12_viewport import Dx12ViewportWidget
from .flip_transition import FlipTransitionOrchestrator
from .help_viewer import HelpViewer
from .menus import MenuBarBuilder
from .registry import WorkspaceRegistry
from .shortcuts import ShortcutManager
from .sound_fx import UiSoundPlayer
from .toolbar import PanelToggleToolBar, WorkbenchStatusBar, WorkspaceToolBar
from .win32_chrome import apply_win11_light_chrome

_LOG = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Thin presentation shell for Wubaiji ULTRA driven strictly by injected services."""

    def __init__(
        self,
        ctx: Any,
        *,
        registry: WorkspaceRegistry | None = None,
        initial_ui_mode: UiMode | None = None,
        initial_workspace: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("wubaiji_main_window")
        self.setWindowTitle("雾白纪 ULTRA")
        self.resize(1440, 900)
        bootstrap_main_window_theme(self, ctx)

        self._ctx = ctx
        self._registry = registry if registry is not None else WorkspaceRegistry()
        self._settings = getattr(ctx, "settings", None)
        self._shutdown_done: bool = False
        self._confirming_project_change = False
        self._win32_chrome_applied: bool = False
        self._dx12_viewport: Dx12ViewportWidget | None = None
        self._last_fps_stamp_s: float = time.monotonic()
        self._fps_estimate: float = 60.0
        self._status_tick_token: int | None = None
        self._event_unsubs: list[Callable[[], None]] = []
        self._micro_sculpt_popup: Any = None

        # Default DX12 viewport factory for `scene3d_view` and `viewer` if no plugin overrode them
        self._register_default_viewport_factories()

        # Thread-safe EventBus bridge & UI-only read-snapshot tick scheduler
        self._event_bridge = QtEventBridge(getattr(ctx, "events", None), parent=self)
        self._tick_scheduler = UiTickScheduler(parent=self)

        # Sound (strictly muted by default unless explicitly enabled in settings) & Offline Help
        sound_enabled = bool(self._settings.get("ui_mode_transition_sound", False)) if self._settings else False
        self._sound_player = UiSoundPlayer(enabled=sound_enabled, parent=self)
        self._help_viewer = HelpViewer(parent=self)

        # First-class PySide6-QtAds dock workspace host
        self._dock_host = DockWorkspaceHost(self, self._registry, ctx, parent=self)
        self._dock_host.layout_changed.connect(self._on_layout_changed)
        self._dock_host.panel_visibility_changed.connect(self._on_panel_visibility_changed)

        # 380ms Interruptible FLIP Liquid Glass transition orchestrator
        self._flip = FlipTransitionOrchestrator(self, self._dock_host)

        # Chrome: Single 32px v2 Top Workspace Bar, Opt-In Hidden Panel Bar, Slim Status Bar, Menus
        self._workspace_bar = WorkspaceToolBar(self._registry, self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self._workspace_bar)
        self._workspace_bar.workspace_requested.connect(self.activate_classic_workspace)
        self._workspace_bar.ui_mode_toggle_requested.connect(self.toggle_ui_mode)
        self._workspace_bar.audio_source_changed.connect(self._on_audio_source_changed)
        self._workspace_bar.clear_all_requested.connect(self._clear_all_live_outputs)
        self._workspace_bar.point_layout_requested.connect(lambda: handle_point_layout_requested(self))
        self._workspace_bar.command_palette_requested.connect(lambda: open_command_palette(self, self._action_handlers))
        self._workspace_bar.light_output_toggled.connect(self._on_light_output_toggled)
        self._workspace_bar.linker_toggled.connect(self._on_linker_toggled)
        self._workspace_bar.linker_open_requested.connect(lambda: self._dock_host.focus_panel("processor"))
        self._workspace_bar.transition_sound_toggle_requested.connect(self._toggle_transition_sound)

        self._panel_bar = PanelToggleToolBar(self._registry, self)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self._panel_bar)
        self._panel_bar.setVisible(False)
        self._panel_bar.panel_toggle_requested.connect(self._dock_host.toggle_panel)
        self._panel_bar.action_requested.connect(self._on_quick_toolbar_action)

        self._status_bar = WorkbenchStatusBar(self)
        self.setStatusBar(self._status_bar)
        self._status_bar.grand_master_changed.connect(self._on_grand_master_changed)
        self._status_bar.blackout_toggle_requested.connect(self._toggle_blackout)
        self._status_bar.ui_mode_toggle_requested.connect(self.toggle_ui_mode)

        action_map = self._build_action_handlers()
        self._action_handlers = action_map
        self._menu_builder = MenuBarBuilder(self, self._registry, action_map)
        self._menu_builder.build()

        self._shortcut_manager = ShortcutManager(self, settings=self._settings)
        self._shortcut_manager.bind_all(action_map)

        # Load any persisted ADS dock layout states
        if self._settings is not None:
            saved_layouts = self._settings.get("dock_layouts", {})
            if isinstance(saved_layouts, dict):
                self._dock_host.load_saved_states(saved_layouts)

        # Subscribe to EventBus notifications (GUI thread marshaled via QtEventBridge)
        self._subscribe_events()

        # Apply initial workspace layout without startup FLIP animation
        target_mode, target_layout = self._resolve_initial_layout(initial_ui_mode, initial_workspace)
        self._dock_host.apply_workspace_layout(target_layout, restore_saved=False)
        self._sync_chrome_state(target_layout, target_mode)
        self._sync_title()

        # Start 40Hz (25ms) show runtime driver (playback tick, hardware DMX flush, 3D scene/frame sync)
        self._runtime_driver = MainWindowRuntimeDriver(ctx, parent=self)
        self._runtime_driver.scene_notice.connect(self.show_status_message)
        if self._dx12_viewport is not None:
            self._dx12_viewport.native_bridge_activated.connect(self._runtime_driver.sync_scene_now)

        # Start lightweight 10Hz UI-only status snapshot refresh (never drives DMX!)
        self._status_tick_token = self._tick_scheduler.register(10, self._refresh_status_snapshot)

    # ── Public Properties ─────────────────────────────────────────────────

    @property
    def ctx(self) -> Any:
        return self._ctx

    @property
    def registry(self) -> WorkspaceRegistry:
        return self._registry

    @property
    def dock_host(self) -> DockWorkspaceHost:
        return self._dock_host

    @property
    def flip_orchestrator(self) -> FlipTransitionOrchestrator:
        return self._flip

    @property
    def event_bridge(self) -> QtEventBridge:
        return self._event_bridge

    @property
    def tick_scheduler(self) -> UiTickScheduler:
        return self._tick_scheduler

    @property
    def runtime_driver(self) -> MainWindowRuntimeDriver:
        return self._runtime_driver

    @property
    def shortcut_manager(self) -> ShortcutManager:
        return self._shortcut_manager

    @property
    def sound_player(self) -> UiSoundPlayer:
        return self._sound_player

    @property
    def help_viewer(self) -> HelpViewer:
        return self._help_viewer

    @property
    def dx12_viewport(self) -> Dx12ViewportWidget | None:
        return self._dx12_viewport

    @property
    def status_bar_widget(self) -> WorkbenchStatusBar:
        return self._status_bar

    @property
    def workspace_bar(self) -> WorkspaceToolBar:
        return self._workspace_bar

    @property
    def panel_bar(self) -> PanelToggleToolBar:
        return self._panel_bar

    # ── Initialization Helpers ────────────────────────────────────────────

    def _register_default_viewport_factories(self) -> None:
        for pid in ("scene3d_view", "viewer"):
            existing = self._registry.get_widget_factory(pid) if hasattr(self._registry, "get_widget_factory") else None
            is_default_stub = bool(getattr(existing, "is_default_dx12_factory", False))
            if not self._registry.has_plugin_widget(pid) or is_default_stub:
                self._registry.register_widget_factory(pid, self._create_dx12_viewport)

    def _create_dx12_viewport(self, ctx: Any, parent: QWidget | None = None) -> Dx12ViewportWidget:
        if self._dx12_viewport is not None:
            return self._dx12_viewport
        initial_mode = Visual3DMode.FANTASY_AAA
        soft_kuwahara = False
        if self._settings is not None:
            raw_mode = self._settings.get("visual_3d_mode", Visual3DMode.FANTASY_AAA)
            try:
                initial_mode = Visual3DMode(int(raw_mode))
            except (TypeError, ValueError):
                initial_mode = Visual3DMode.FANTASY_AAA
            soft_kuwahara = bool(self._settings.get("soft_kuwahara", False))

        viewport = Dx12ViewportWidget(
            getattr(ctx, "render3d", None),
            initial_mode=initial_mode,
            soft_kuwahara=soft_kuwahara,
            parent=parent,
        )
        viewport.visual_mode_changed.connect(self._on_visual_mode_changed)
        viewport.camera_bookmark_saved.connect(lambda slot: persist_camera_bookmark(self, slot))
        viewport.camera_preset_requested.connect(lambda key: self.show_status_message(f"3D 视角切换: {key}"))
        viewport.gizmo_mode_changed.connect(lambda mode: self.show_status_message(f"3D 变换工具: {mode}"))
        viewport.axis_lock_changed.connect(lambda ax: self.show_status_message(f"3D 轴向锁定: {ax.upper() or '无'}"))
        viewport.snap_changed.connect(lambda g, a: self.show_status_message(f"3D 网格吸附: {g:g}m / {a:g}°"))
        viewport.transform_space_changed.connect(
            lambda sp: self.show_status_message(f"3D 坐标系: {'局部' if sp == 'local' else '世界'}")
        )
        if hasattr(self, "_runtime_driver"):
            viewport.native_bridge_activated.connect(self._runtime_driver.sync_scene_now)
        self._dx12_viewport = viewport
        self._flip.set_dx12_viewport(viewport)
        self._sync_viewport_bookmarks()
        return viewport

    def _sync_viewport_bookmarks(self) -> None:
        if self._dx12_viewport is None:
            return
        session = getattr(self._ctx, "session", None)
        if session is not None and hasattr(session, "document"):
            bookmarks = session.document.substores.engine3d_state.camera_rig.bookmarks
            self._dx12_viewport.set_camera_bookmarks(bookmarks)

    def _resolve_initial_layout(
        self,
        initial_ui_mode: UiMode | None,
        initial_workspace: str | None,
    ) -> tuple[UiMode, str]:
        mode = initial_ui_mode
        if mode is None and self._settings is not None:
            raw_mode = self._settings.get("ui_mode", UiMode.CLASSIC)
            try:
                mode = UiMode(str(raw_mode))
            except ValueError:
                mode = UiMode.CLASSIC
        mode = mode or UiMode.CLASSIC

        if mode == UiMode.MINIMAL:
            return UiMode.MINIMAL, MINIMAL_WORKSPACE_ID

        layout_id = initial_workspace
        if not layout_id and self._settings is not None:
            saved = str(self._settings.get("classic_work_area", DEFAULT_CLASSIC_WORKSPACE) or "")
            if self._registry.get_layout(saved) is not None and saved != MINIMAL_WORKSPACE_ID:
                layout_id = saved
        if not layout_id or self._registry.get_layout(layout_id) is None:
            layout_id = DEFAULT_CLASSIC_WORKSPACE
        return UiMode.CLASSIC, layout_id

    def _subscribe_events(self) -> None:
        for topic in (
            "session.changed",
            "project.changed",
            "project.opened",
            "project.saved",
            "project.merged",
            "project.dirty_changed",
        ):
            self._event_unsubs.append(self._event_bridge.subscribe(topic, self._on_session_bus_changed))
        self._event_unsubs.append(
            self._event_bridge.subscribe("ui.status_message", lambda msg: self._status_bar.set_status_text(str(msg)))
        )
        self._event_unsubs.append(self._event_bridge.subscribe("ui.mode_requested", self._on_bus_mode_request))
        self._event_unsubs.append(
            self._event_bridge.subscribe("ui.action.file.open_path", self._on_open_project_path_event)
        )

    def _on_session_bus_changed(self, _payload: Any) -> None:
        self._sync_title()
        self._sync_viewport_bookmarks()

    def show_status_message(self, message: str) -> None:
        self._status_bar.set_status_text(str(message))

    def publish_event(self, topic: str, payload: Any = None) -> None:
        self._event_bridge.publish(topic, payload)

    def select_all_fixtures(self) -> None:
        self._action_select_all_fixtures()

    def apply_live_settings(self) -> None:
        """Apply updated shortcuts and audio-transition preferences live from `ctx.settings`."""
        self._shortcut_manager.bind_all(self._action_handlers)
        if self._settings is not None:
            self._sound_player.set_enabled(bool(self._settings.get("ui_mode_transition_sound", False)))
        self._status_bar.set_status_text("已应用偏好与快捷键设置")

    def _on_bus_mode_request(self, payload: Any) -> None:
        try:
            target = UiMode(str(payload))
        except ValueError:
            return
        self.switch_ui_mode(target, animate=True)

    # ── Workspace & Classic <-> Minimal FLIP Switching ────────────────────

    def activate_classic_workspace(self, layout_id: str, *, animate: bool = False) -> None:
        """Switch to one of the 5 Classic workspaces (`construction`, `arrangement`, `control`, `oarsmen`, `quad`)."""
        if self._registry.get_layout(layout_id) is None:
            return
        was_minimal = self._dock_host.ui_mode == UiMode.MINIMAL

        def _apply() -> None:
            self._dock_host.apply_workspace_layout(layout_id, restore_saved=False)

        if animate or was_minimal:
            self._flip.run(_apply, reveal=(self._workspace_bar, self._panel_bar), animate=True)
            self._sound_player.play_mode_switch()
        else:
            _apply()
        self._persist_workspace_choice(UiMode.CLASSIC, layout_id)

    def switch_ui_mode(self, target_mode: UiMode | None = None, *, animate: bool = True) -> UiMode:
        """Switch between Classic and Minimal Studio using the 380ms FLIP Liquid Glass transition."""
        next_mode = (
            (UiMode.MINIMAL if self._dock_host.ui_mode == UiMode.CLASSIC else UiMode.CLASSIC)
            if target_mode is None
            else target_mode
        )
        target_layout = MINIMAL_WORKSPACE_ID if next_mode == UiMode.MINIMAL else self._dock_host.last_classic_layout_id

        def _apply() -> None:
            self._dock_host.apply_workspace_layout(target_layout, restore_saved=False)

        self._flip.run(_apply, reveal=(self._workspace_bar, self._panel_bar), animate=animate)
        self._sound_player.play_mode_switch()
        self._persist_workspace_choice(next_mode, target_layout)
        self._event_bridge.publish("ui.mode_changed", next_mode.value)
        return next_mode

    def toggle_ui_mode(self) -> None:
        self.switch_ui_mode(None, animate=True)

    def _persist_workspace_choice(self, ui_mode: UiMode, layout_id: str) -> None:
        if self._settings is None:
            return
        try:
            self._settings.set("ui_mode", ui_mode)
            self._settings.set("active_work_area", layout_id)
            if ui_mode == UiMode.CLASSIC:
                self._settings.set("classic_work_area", layout_id)
        except (ValueError, KeyError, RuntimeError):
            _LOG.debug("Failed to persist workspace settings", exc_info=True)

    def _on_layout_changed(self, layout_id: str, ui_mode_str: str) -> None:
        mode = UiMode(ui_mode_str)
        self._sync_chrome_state(layout_id, mode)

    def _sync_chrome_state(self, layout_id: str, ui_mode: UiMode) -> None:
        self._workspace_bar.sync_active_workspace(layout_id, ui_mode)
        self._status_bar.set_ui_mode(ui_mode)
        visible_ids = set(self._dock_host.visible_panel_ids())
        for spec in self._registry.list_specs():
            vis = spec.panel_id in visible_ids
            self._panel_bar.set_panel_checked(spec.panel_id, vis)
            self._menu_builder.set_panel_action_checked(spec.panel_id, vis)

    def _on_panel_visibility_changed(self, panel_id: str, visible: bool) -> None:
        self._panel_bar.set_panel_checked(panel_id, visible)
        self._menu_builder.set_panel_action_checked(panel_id, visible)

    # ── Action Dispatch (Thin Delegation — Zero Business Logic) ───────────

    def _emit_ui_action(self, action_id: str, payload: Any = None) -> None:
        self._event_bridge.publish(f"ui.action.{action_id}", payload)
        self._status_bar.set_status_text(f"已触发操作: {action_id}")

    def _build_action_handlers(self) -> dict[str, Callable[[], Any]]:
        return build_main_window_action_map(self)

    # ── Wired File / Edit / Output / Dialog Actions ───────────────────────

    def _can_leave_project(self) -> bool:
        # Modal dialogs run a nested event loop that can also receive open_path.
        if self._confirming_project_change:
            return False
        session = getattr(self._ctx, "session", None)
        if session is None or not getattr(session, "is_dirty", False):
            return True
        document = session.document
        name = Path(session.file_path).name if session.file_path else "未命名工程"
        button = QMessageBox.StandardButton
        self._confirming_project_change = True
        try:
            choice = QMessageBox.warning(
                self,
                "工程尚未保存",
                f"是否保存“{name}”的修改？\n放弃后将无法撤销。",
                button.Save | button.Discard | button.Cancel,
                button.Save,
            )
            if document is not session.document:
                return False
            if choice == button.Save:
                return self._action_file_save() and not session.is_dirty
            return choice == button.Discard
        finally:
            self._confirming_project_change = False

    def _action_file_new(self) -> None:
        if not self._can_leave_project():
            return
        session = getattr(self._ctx, "session", None)
        new_fn = getattr(session, "new_project", None)
        if callable(new_fn):
            new_fn()
            self._sync_title()
            self._status_bar.set_status_text("已新建空白项目")
        else:
            self._emit_ui_action("file.new")

    def _on_open_project_path_event(self, path_payload: Any) -> None:
        self._open_project_path(path_payload)

    def _open_project_path(self, path_payload: Any) -> bool:
        path_str = str(path_payload or "").strip()
        if not path_str:
            return False
        session = getattr(self._ctx, "session", None)
        open_fn = getattr(session, "open_file", None)
        if not callable(open_fn) or not self._can_leave_project():
            return False
        try:
            open_fn(path_str)
            self._sync_title()
            self._status_bar.set_status_text(f"已打开工程: {path_str}")
            return True
        except (OSError, ValueError, LookupError, RuntimeError) as exc:
            _LOG.warning("Failed to open project %s: %s", path_str, exc)
            self._status_bar.set_status_text(f"打开工程失败: {exc}")
            return False

    def _action_file_open(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "打开项目",
            "",
            "Wubaiji Projects (*.dmxt *.depence);;All Files (*)",
        )
        if path:
            self._open_project_path(path)

    def _action_file_save(self) -> bool:
        session = getattr(self._ctx, "session", None)
        save_fn = getattr(session, "save", None)
        file_path = getattr(session, "file_path", None) if session is not None else None
        if callable(save_fn) and file_path:
            codecs = getattr(self._ctx, "codecs", None)
            if codecs is None or codecs.find_by_extension(Path(file_path).suffix, for_export=True):
                return self._try_save(save_fn, f"已保存: {file_path}")
        return self._action_file_save_as()

    def _action_file_save_as(self) -> bool:
        session = getattr(self._ctx, "session", None)
        save_as_fn = getattr(session, "save_as", None)
        if not callable(save_as_fn):
            self._emit_ui_action("file.save_as")
            return False
        suggested = Path(getattr(session, "file_path", None) or "untitled.dmxt").with_suffix(".dmxt")
        path, _ = QFileDialog.getSaveFileName(
            self,
            "另存为项目",
            str(suggested),
            "Wubaiji Project (*.dmxt);;All Files (*)",
        )
        return bool(path) and self._try_save(lambda: save_as_fn(path), f"已另存为: {path}")

    def _try_save(self, save: Callable[[], Any], message: str) -> bool:
        try:
            save()
        except (OSError, ValueError, LookupError, TypeError, RuntimeError, OverflowError) as exc:
            _LOG.exception("Project save failed")
            self._status_bar.set_status_text(f"保存失败: {exc}")
            QMessageBox.critical(self, "保存失败", f"工程尚未保存，请检查文件类型和保存位置。\n{exc}")
            return False
        self._sync_title()
        self._status_bar.set_status_text(message)
        return True

    def _action_select_all_fixtures(self) -> None:
        session = getattr(self._ctx, "session", None)
        selection = getattr(self._ctx, "selection", None)
        if session is not None and selection is not None and hasattr(selection, "set_fixtures"):
            ids = tuple(fx.id for fx in session.document.fixtures)
            selection.set_fixtures(ids)
            self._status_bar.set_status_text(f"已选中全部 {len(ids)} 台设备")
        else:
            self._emit_ui_action("edit.select_all")

    def _toggle_record(self) -> None:
        recorder = getattr(self._ctx, "recorder", None)
        if recorder is not None and hasattr(recorder, "state"):
            if recorder.state != RecordState.IDLE:
                recorder.stop()
                self._status_bar.set_status_text("已停止录制")
            elif hasattr(recorder, "start"):
                recorder.start()
                self._status_bar.set_status_text("正在实时录制 (即时录制)")
        elif recorder is not None and hasattr(recorder, "is_recording"):
            if recorder.is_recording:
                recorder.stop()
                self._status_bar.set_status_text("已停止录制")
            elif hasattr(recorder, "start"):
                recorder.start()
                self._status_bar.set_status_text("正在实时录制 (即时录制)")

    def _action_start_network(self) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        arm_fn = getattr(mixer, "arm_interlock", None)
        if mixer is not None and callable(arm_fn):
            arm_fn()
            self._status_bar.set_interlock_state(mixer.interlock_state)
            if hasattr(mixer, "flush_to_hardware"):
                mixer.flush_to_hardware()
        self._status_bar.set_status_text("网络 DMX 输出已启动 (Armed)")

    def _action_stop_network(self) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        disarm_fn = getattr(mixer, "disarm_interlock", None)
        if mixer is not None and callable(disarm_fn):
            disarm_fn()
            self._status_bar.set_interlock_state(mixer.interlock_state)
        self._clear_all_live_outputs()
        self._status_bar.set_status_text("网络 DMX 输出已停止 (Disarmed)")

    def _open_help_manual(self) -> None:
        if not self._help_viewer.open_user_manual(embedded=False):
            self._dock_host.focus_panel("tutorial")

    def open_settings_dialog(self, *, exec_modal: bool = False) -> SettingsDialog:
        dlg = SettingsDialog(self._ctx, parent=self)
        dlg.accepted.connect(self.apply_live_settings)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_video_export_dialog(self, *, exec_modal: bool = False) -> VideoExportDialog:
        dlg = VideoExportDialog(self._ctx, parent=self)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_codec_import_dialog(
        self,
        initial_codec_id: str = "",
        *,
        exec_modal: bool = False,
    ) -> CodecImportDialog:
        dlg = CodecImportDialog(self._ctx, parent=self, initial_codec_id=initial_codec_id)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_codec_export_dialog(
        self,
        initial_codec_id: str = "",
        *,
        exec_modal: bool = False,
    ) -> CodecExportDialog:
        dlg = CodecExportDialog(self._ctx, parent=self, initial_codec_id=initial_codec_id)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_environment_3d_dialog(self, *, exec_modal: bool = False) -> Environment3DDialog:
        dlg = Environment3DDialog(self._ctx, parent=self, viewport=self._dx12_viewport)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_safety_interlock_dialog(self, *, exec_modal: bool = False) -> SafetyInterlockDialog:
        dlg = SafetyInterlockDialog(self._ctx, parent=self)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_hydraulic_dialog(self, *, exec_modal: bool = False) -> HydraulicNetworkDialog:
        dlg = HydraulicNetworkDialog(parent=self, ctx=self._ctx)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_fixture_profile_dialog(self, *, exec_modal: bool = False) -> FixtureProfileDialog:
        return open_fixture_profile_modal(self._ctx, self, exec_modal=exec_modal)

    def open_about_dialog(self, *, exec_modal: bool = False) -> AboutLicensesDialog:
        dlg = AboutLicensesDialog(parent=self)
        if exec_modal:
            dlg.exec()
        return dlg

    def open_micro_sculpt_popup(self) -> Any:
        popup = open_micro_sculpt_for_selection(self._ctx, self)
        self._micro_sculpt_popup = popup
        return popup

    def _show_mcp_status_dialog(self) -> None:
        show_mcp_status_dialog(self._ctx, self)

    def _on_quick_toolbar_action(self, key: str) -> None:
        handle_quick_toolbar_action(self, key, self._action_handlers)

    def _on_audio_source_changed(self, source_id: str) -> None:
        handle_audio_source_changed(self, source_id)

    def _toggle_panel_toolbar(self) -> None:
        visible = not self._panel_bar.isVisible()
        self._panel_bar.setVisible(visible)
        act = self._menu_builder.actions.get("view.toggle_panel_toolbar")
        if act is not None:
            act.blockSignals(True)
            act.setChecked(visible)
            act.blockSignals(False)

    def _on_light_output_toggled(self, enabled: bool) -> None:
        handle_light_output_toggled(self, enabled)

    def _on_linker_toggled(self, enabled: bool) -> None:
        handle_linker_toggled(self, enabled)

    def _toggle_transition_sound(self) -> None:
        nxt = not self._sound_player.enabled
        self._sound_player.set_enabled(nxt)
        if self._settings is not None:
            self._settings.set("ui_mode_transition_sound", nxt)
        self._status_bar.set_status_text("模式切换音效: 开" if nxt else "模式切换音效: 关")

    def _trigger_undo(self) -> None:
        commands = getattr(self._ctx, "commands", None)
        undo_fn = getattr(commands, "undo", None)
        if callable(undo_fn):
            undo_fn()
            self._sync_title()
        else:
            self._emit_ui_action("edit.undo")

    def _trigger_redo(self) -> None:
        commands = getattr(self._ctx, "commands", None)
        redo_fn = getattr(commands, "redo", None)
        if callable(redo_fn):
            redo_fn()
            self._sync_title()
        else:
            self._emit_ui_action("edit.redo")

    def _toggle_play_pause(self) -> None:
        playback = getattr(self._ctx, "playback", None)
        if playback is None:
            self._emit_ui_action("transport.play_pause")
            return
        telemetry = playback.telemetry()
        if telemetry.state == PlaybackState.PLAYING:
            playback.pause()
        else:
            playback.play()
        self._runtime_driver.mark_clock_dirty()

    def _stop_playback(self) -> None:
        playback = getattr(self._ctx, "playback", None)
        if playback is not None:
            playback.stop()
            self._runtime_driver.mark_clock_dirty()
        else:
            self._emit_ui_action("transport.stop")

    def _rewind_playback(self) -> None:
        playback = getattr(self._ctx, "playback", None)
        if playback is not None:
            playback.seek(0.0)
            self._runtime_driver.mark_clock_dirty()
        else:
            self._emit_ui_action("transport.rewind")

    def _on_grand_master_changed(self, gain: float) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None:
            mixer.set_grand_master(gain)

    def _toggle_blackout(self) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is None:
            self._emit_ui_action("output.blackout")
            return
        if mixer.interlock_state == InterlockState.BLACKOUT:
            mixer.reset_interlock()
            self._status_bar.set_status_text("安全联锁已复位")
        else:
            mixer.trigger_blackout("manual_toolbar")
            self._status_bar.set_status_text("已触发手动 BLACKOUT")
        self._status_bar.set_interlock_state(mixer.interlock_state)

    def _clear_all_live_outputs(self) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None:
            stop_all = getattr(mixer, "stop_all_live_sources", None)
            if callable(stop_all):
                stop_all()
            else:
                mixer.release_all()
        self._status_bar.set_status_text("已释放全部实时输出层")

    def _set_visual_mode(self, mode: Visual3DMode) -> None:
        if self._dx12_viewport is not None:
            self._dx12_viewport.set_visual_mode(mode)
        else:
            render3d = getattr(self._ctx, "render3d", None)
            if render3d is not None and render3d.is_ready:
                render3d.set_visual_mode(mode)
            self._on_visual_mode_changed(int(mode), False)

    def _toggle_soft_kuwahara(self) -> None:
        if self._dx12_viewport is not None:
            self._dx12_viewport.set_visual_mode(
                self._dx12_viewport.visual_mode,
                soft_kuwahara=not self._dx12_viewport.soft_kuwahara,
            )

    def _on_visual_mode_changed(self, mode_int: int, soft_kuwahara: bool) -> None:
        mode = Visual3DMode(mode_int)
        if self._settings is not None:
            self._settings.set("visual_3d_mode", mode)
            self._settings.set("soft_kuwahara", bool(soft_kuwahara))
        kuw_act = self._menu_builder.actions.get("render3d.toggle_kuwahara")
        if kuw_act is not None:
            kuw_act.blockSignals(True)
            kuw_act.setChecked(bool(soft_kuwahara))
            kuw_act.blockSignals(False)
        self._status_bar.set_fps_and_visual_mode(self._fps_estimate, mode)

    def show_shortcuts_reference(self) -> QDialog:
        """Display a clean read-only table of all 41 canonical keyboard shortcuts (`F1`)."""
        return build_shortcuts_reference_dialog(self)

    # ── UI-Only Read-Snapshot Polling (10Hz — NEVER Drives DMX) ───────────

    def _refresh_status_snapshot(self, _dt_s: float) -> None:
        now = time.monotonic()
        delta = max(1e-3, now - self._last_fps_stamp_s)
        self._last_fps_stamp_s = now
        _ = delta

        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None:
            self._status_bar.set_grand_master(mixer.grand_master())
            self._status_bar.set_interlock_state(mixer.interlock_state)

        dmx_hz = float(self._settings.get("dmx_fps", 40.0)) if self._settings is not None else 40.0
        jitter_ms = 0.0
        transport = getattr(self._ctx, "transport", None)
        stats_fn = getattr(transport, "pacer_stats", None)
        if callable(stats_fn):
            stats = stats_fn()
            if isinstance(stats, dict):
                dmx_hz = float(stats.get("hz", dmx_hz))
                jitter_ms = float(stats.get("jitter_ms", 0.0))
        self._status_bar.set_dmx_telemetry(dmx_hz, jitter_ms)

        mode = self._dx12_viewport.visual_mode if self._dx12_viewport is not None else Visual3DMode.FANTASY_AAA
        self._status_bar.set_fps_and_visual_mode(self._fps_estimate, mode)

    def _sync_title(self) -> None:
        session = getattr(self._ctx, "session", None)
        if session is None:
            self.setWindowTitle("雾白纪 ULTRA")
            return
        file_path = getattr(session, "file_path", None)
        dirty_mark = " *" if getattr(session, "is_dirty", False) else ""
        if not file_path:
            self.setWindowTitle(f"雾白纪 ULTRA{dirty_mark}")
            return
        name = Path(str(file_path)).name or str(file_path)
        self.setWindowTitle(f"雾白纪 ULTRA — {name}{dirty_mark}")

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._win32_chrome_applied:
            self._win32_chrome_applied = True
            apply_win11_light_chrome(self, transient=False)
            self._dock_host.schedule_layout_proportions()

    # ── Clean Teardown (Zero `sip.delete` Hacks) ──────────────────────────

    def shutdown(self) -> None:
        """Idempotently tear down timers, bridge, FLIP overlay, viewport, ADS host & settings."""
        if self._shutdown_done:
            return
        self._shutdown_done = True

        self._runtime_driver.stop()

        if self._status_tick_token is not None:
            self._tick_scheduler.unregister(self._status_tick_token)
            self._status_tick_token = None
        self._tick_scheduler.stop()

        self._flip.cancel(reason="shutdown")

        for unsub in self._event_unsubs:
            try:
                unsub()
            except (RuntimeError, ValueError, KeyError):
                _LOG.debug("Ignoring event unsubscribe during MainWindow shutdown", exc_info=True)
        self._event_unsubs.clear()
        self._event_bridge.close()

        self._shortcut_manager.clear()
        self._sound_player.close()

        if self._settings is not None:
            try:
                self._settings.set("dock_layouts", self._dock_host.export_all_saved_states())
                self._settings.flush()
            except (OSError, ValueError, RuntimeError):
                _LOG.warning("Failed to flush settings during MainWindow shutdown", exc_info=True)

        if self._dx12_viewport is not None:
            self._dx12_viewport.close_viewport()

        self._dock_host.shutdown()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self._shutdown_done:
            event.ignore()
            if not self._can_leave_project():
                return
            event.accept()
        self.shutdown()
        super().closeEvent(event)


__all__ = ["MainWindow"]
