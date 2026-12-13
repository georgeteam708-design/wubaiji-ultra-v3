"""Cohesive chrome, theme bootstrap, action map, and modal dialog helpers for `MainWindow`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import UiMode, Visual3DMode
from wubaiji.ui.dialogs import FixtureProfileDialog
from wubaiji.ui.theme.fonts import build_editor_ivory_palette, current_brand_face, install_brand_fonts
from wubaiji.ui.theme.icons import load_app_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._godot_player import open_stage_player
from ._main_window_actions import (
    dispatch_timeline_action,
    handle_point_layout_requested,
    open_command_palette,
)
from .dock_host import MINIMAL_WORKSPACE_ID
from .shortcuts import SHORTCUT_SPECS
from .win32_chrome import install_standard_translations, set_windows_app_id


def bootstrap_main_window_theme(window: QWidget, ctx: Any) -> None:
    """Apply Fusion + Warm-Ivory palette, brand fonts, translations, and app icon once."""
    app_inst = QApplication.instance()
    if isinstance(app_inst, QApplication) and not bool(app_inst.property("_wubaiji_theme_bootstrapped")):
        set_windows_app_id()
        app_inst.setStyle("Fusion")
        app_inst.setPalette(build_editor_ivory_palette())
        install_standard_translations(app_inst)
        if current_brand_face(app_inst) is None:
            install_brand_fonts(app_inst, settings=getattr(ctx, "settings", None))
        app_inst.setProperty("_wubaiji_theme_bootstrapped", True)

    app_icon = load_app_icon()
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
        if isinstance(app_inst, QApplication):
            app_inst.setWindowIcon(app_icon)


def build_main_window_action_map(window: Any) -> dict[str, Callable[[], Any]]:
    """Build the canonical action dispatch table for `MenuBarBuilder` and `ShortcutManager`."""
    dock_host = window.dock_host
    handlers: dict[str, Callable[[], Any]] = {
        # File
        "file.new": window._action_file_new,
        "file.open": window._action_file_open,
        "file.save": window._action_file_save,
        "file.save_as": window._action_file_save_as,
        "file.settings": lambda: window.open_settings_dialog(exec_modal=True),
        "file.quit": window.close,
        # Edit
        "edit.undo": window._trigger_undo,
        "edit.redo": window._trigger_redo,
        "edit.select_all": lambda: dispatch_timeline_action(window, "edit.select_all"),
        "edit.delete": lambda: dispatch_timeline_action(window, "edit.delete"),
        "edit.duplicate_clip": lambda: dispatch_timeline_action(window, "edit.duplicate_clip"),
        "edit.find_program": lambda: dock_host.focus_panel("programme"),
        "edit.clip_precision": lambda: dock_host.focus_panel("clip_studio"),
        "edit.fixture_profile": lambda: window.open_fixture_profile_dialog(exec_modal=True),
        # View
        "view.zoom_in": lambda: dispatch_timeline_action(window, "view.zoom_in"),
        "view.zoom_out": lambda: dispatch_timeline_action(window, "view.zoom_out"),
        "view.zoom_fit": lambda: dispatch_timeline_action(window, "view.zoom_fit"),
        "view.command_palette": lambda: open_command_palette(window, handlers),
        "view.point_layout": lambda: handle_point_layout_requested(window),
        "view.toggle_panel_toolbar": window._toggle_panel_toolbar,
        "view.godot_stage": lambda: open_stage_player(window),
        "view.environment_3d": lambda: window.open_environment_3d_dialog(exec_modal=True),
        # 3D Render Visual Modes
        f"render3d.mode.{int(Visual3DMode.FANTASY_AAA)}": lambda: window._set_visual_mode(Visual3DMode.FANTASY_AAA),
        f"render3d.mode.{int(Visual3DMode.STYLIZED_2D_GRAPHIC)}": lambda: window._set_visual_mode(
            Visual3DMode.STYLIZED_2D_GRAPHIC
        ),
        f"render3d.mode.{int(Visual3DMode.ANIME_GENSHIN)}": lambda: window._set_visual_mode(Visual3DMode.ANIME_GENSHIN),
        "render3d.toggle_kuwahara": window._toggle_soft_kuwahara,
        # Workspaces (all 6)
        "workspace.construction": lambda: window.activate_classic_workspace("construction"),
        "workspace.arrangement": lambda: window.activate_classic_workspace("arrangement"),
        "workspace.control": lambda: window.activate_classic_workspace("control"),
        "workspace.oarsmen": lambda: window.activate_classic_workspace("oarsmen"),
        "workspace.quad": lambda: window.activate_classic_workspace("quad"),
        f"workspace.{MINIMAL_WORKSPACE_ID}": lambda: window.switch_ui_mode(UiMode.MINIMAL, animate=True),
        "workspace.toggle_ui_mode": window.toggle_ui_mode,
        "workspace.maximize_pane": dock_host.toggle_maximize_active_pane,
        "workspace.reset_layout": lambda: dock_host.apply_workspace_layout(
            dock_host.active_layout_id, restore_saved=False
        ),
        "workspace.hide_optional": dock_host.hide_optional_panels,
        # Panel jump shortcuts (Ctrl+1..9, Ctrl+Tab, Ctrl+W)
        "panel.programmer": lambda: dock_host.focus_panel("programmer"),
        "panel.topview": lambda: dock_host.focus_panel("topview"),
        "panel.effects": lambda: dock_host.focus_panel("effects"),
        "panel.dispatch": lambda: dock_host.focus_panel("dispatch"),
        "panel.fixture_groups": lambda: dock_host.focus_panel("fixture_groups"),
        "panel.patch": lambda: dock_host.focus_panel("patch"),
        "panel.matrix": lambda: dock_host.focus_panel("matrix"),
        "panel.clip_studio": lambda: dock_host.focus_panel("clip_studio"),
        "panel.network": lambda: dock_host.focus_panel("network"),
        "panel.cycle": dock_host.cycle_panels,
        "panel.close_active": dock_host.close_active_panel,
        # Transport
        "transport.play_pause": window._toggle_play_pause,
        "transport.stop": window._stop_playback,
        "transport.rewind": window._rewind_playback,
        "transport.record": window._toggle_record,
        "transport.split_clip": lambda: dispatch_timeline_action(window, "transport.split_clip"),
        # Timeline shortcuts
        "timeline.copy": lambda: dispatch_timeline_action(window, "timeline.copy"),
        "timeline.cut": lambda: dispatch_timeline_action(window, "timeline.cut"),
        "timeline.paste": lambda: dispatch_timeline_action(window, "timeline.paste"),
        "timeline.clipboard_ops": lambda: dispatch_timeline_action(window, "timeline.clipboard_ops"),
        "timeline.place_mode": lambda: dispatch_timeline_action(window, "timeline.place_mode"),
        "timeline.track_add": lambda: dispatch_timeline_action(window, "timeline.track_add"),
        # Import / Export -> real CodecImportDialog / CodecExportDialog / VideoExportDialog
        "import.depence_project": lambda: window.open_codec_import_dialog("depence", exec_modal=True),
        "import.depence_sequences": lambda: window.open_codec_import_dialog("depence", exec_modal=True),
        "import.depence_cfo": lambda: window.open_codec_import_dialog("depence", exec_modal=True),
        "import.depence_oss": lambda: window.open_codec_import_dialog("depence", exec_modal=True),
        "import.patch_csv": lambda: window.open_codec_import_dialog("patch-csv", exec_modal=True),
        "import.mvr_gdtf": lambda: window.open_codec_import_dialog("mvr", exec_modal=True),
        "import.otio": lambda: window.open_codec_import_dialog("otio", exec_modal=True),
        "import.ofl": lambda: window.open_codec_import_dialog("ofl", exec_modal=True),
        "export.frames": lambda: window.open_codec_export_dialog("dmxt", exec_modal=True),
        "export.mvr": lambda: window.open_codec_export_dialog("mvr", exec_modal=True),
        "export.otio": lambda: window.open_codec_export_dialog("otio", exec_modal=True),
        "export.video_3d": lambda: window.open_video_export_dialog(exec_modal=True),
        # Output / DMX
        "output.start_network": window._action_start_network,
        "output.stop_network": window._action_stop_network,
        "output.network_config": lambda: dock_host.focus_panel("network"),
        "output.blackout": window._toggle_blackout,
        "output.safety_interlock": lambda: window.open_safety_interlock_dialog(exec_modal=True),
        "output.hydraulic_network": lambda: window.open_hydraulic_dialog(exec_modal=True),
        "output.clear_all": window._clear_all_live_outputs,
        "output.sntc_sync": lambda: dock_host.focus_panel("network"),
        # AI
        "ai.open_assistant": lambda: dock_host.focus_panel("ai_chat"),
        "ai.micro_sculpt": window.open_micro_sculpt_popup,
        "ai.provider_settings": lambda: window.open_settings_dialog(exec_modal=True),
        "ai.mcp_status": window._show_mcp_status_dialog,
        # Help
        "help.manual": window._open_help_manual,
        "help.tutorial_panel": lambda: dock_host.focus_panel("tutorial"),
        "help.shortcuts": window.show_shortcuts_reference,
        "help.about": lambda: window.open_about_dialog(exec_modal=True),
    }

    for spec in window.registry.list_specs():
        handlers[f"panel.toggle.{spec.panel_id}"] = lambda pid=spec.panel_id: dock_host.toggle_panel(pid)
    return handlers


def open_fixture_profile_modal(ctx: Any, parent: QWidget, *, exec_modal: bool = False) -> FixtureProfileDialog:
    """Open `FixtureProfileDialog` and commit created profile into `ctx.session`."""
    dlg = FixtureProfileDialog(parent=parent)
    if exec_modal and dlg.exec():
        prof = dlg.build_profile()
        session = getattr(ctx, "session", None)
        if session is not None and hasattr(session, "replace_document"):
            import msgspec

            doc = session.document
            existing = tuple(p for p in doc.fixture_profiles if p.id != prof.id)
            session.replace_document(
                msgspec.structs.replace(doc, fixture_profiles=(*existing, prof)),
                label=f"保存设备类型: {prof.name}",
                record_undo=True,
                bump_patch_rev=True,
            )
    return dlg


def open_micro_sculpt_for_selection(ctx: Any, parent: QWidget) -> Any:
    """Instantiate micro-sculpt AI popup bound to the current fixture selection."""
    from wubaiji.ui.panels.ai.micro_sculpt_popup import create_micro_sculpt_popup

    popup = create_micro_sculpt_popup(ctx, parent=parent)
    selection = getattr(ctx, "selection", None)
    fids: tuple[str, ...] = ()
    if selection is not None:
        direct = getattr(selection, "fixture_ids", None)
        if direct is not None:
            fids = tuple(str(x) for x in direct)
        else:
            snap_attr = getattr(selection, "snapshot", None)
            snap = snap_attr() if callable(snap_attr) else snap_attr
            fids = tuple(str(x) for x in getattr(snap, "fixture_ids", ()))
    popup.open_for_selection(fids)
    return popup


def show_mcp_status_dialog(ctx: Any, parent: QWidget) -> None:
    """Display FastMCP runtime status message box."""
    mcp_runtime = getattr(ctx, "mcp_runtime", None)
    if mcp_runtime is not None and hasattr(mcp_runtime, "list_tool_names"):
        count = len(mcp_runtime.list_tool_names())
        msg = f"内嵌 FastMCP 服务已就绪\n已注册工具数: {count}\n启动命令: wubaiji --mcp"
    else:
        msg = "FastMCP 服务尚未初始化。"
    QMessageBox.information(parent, "FastMCP 工具服务状态", msg)


def build_shortcuts_reference_dialog(parent: QWidget) -> QDialog:
    """Build and show the read-only 41-shortcut reference table (`F1`)."""
    dlg = QDialog(parent)
    dlg.setObjectName("wubaiji_shortcuts_dialog")
    dlg.setWindowTitle("键盘快捷键参考 (41)")
    dlg.resize(580, 520)
    layout = QVBoxLayout(dlg)

    table = QTableWidget(len(SHORTCUT_SPECS), 3, dlg)
    table.setHorizontalHeaderLabels(["分类", "功能", "快捷键"])
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    for row, spec in enumerate(SHORTCUT_SPECS):
        table.setItem(row, 0, QTableWidgetItem(spec.category))
        table.setItem(row, 1, QTableWidgetItem(spec.action))
        table.setItem(row, 2, QTableWidgetItem(spec.shortcut))
    table.resizeColumnsToContents()
    layout.addWidget(table)
    set_widget_semantic_props(dlg, role="card", repolish=False)
    dlg.show()
    return dlg
