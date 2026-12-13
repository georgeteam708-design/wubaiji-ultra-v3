"""Action routing, command palette, live toolbar handlers & viewport bookmark sync for `MainWindow`.

Keeps `main_window.py` strictly <= 900 LOC with ZERO inline QSS, ZERO `#RRGGBB` hex literals,
ZERO cross-panel private reflection (`getattr(..., "_priv")`), and clean L4 -> L2 -> L0 boundaries.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import msgspec
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from wubaiji.domain.dmx import ChannelFilterRule
from wubaiji.domain.enums import LIGHT_OUTPUT_CHANNEL_TYPES, ChannelCapability, TrackKind, UiMode
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .shortcuts import SHORTCUT_SPECS

_QUICK_ACTION_ALIASES: dict[str, str] = {
    "track_add": "timeline.track_add",
    "track_delete": "edit.delete",
    "zoom_in": "view.zoom_in",
    "zoom_out": "view.zoom_out",
    "play": "transport.play_pause",
    "stop": "transport.stop",
    "record": "transport.record",
    "network_start": "output.start_network",
    "network_stop": "output.stop_network",
}


def resolve_active_timeline_vm(window: Any) -> Any:
    """Return active Classic `TimelineViewModel` (or Minimal fallback) via public panel API."""
    dock_host = window.dock_host
    world = getattr(window, "world", None)
    if world is not None and world.active:
        if world.tool not in ("timeline", "minimal_timeline"):
            return None
        # Both pages are mounted on the same timeline dock, including an
        # explicitly opened Minimal page while the workspace is Classic.
        panel = dock_host.panel_widget("timeline")
        return getattr(panel, "view_model", None)
    if dock_host.ui_mode == UiMode.MINIMAL:
        minimal = dock_host.panel_widget("minimal_timeline")
        if minimal is not None and hasattr(minimal, "view_model"):
            return minimal.view_model
    panel = dock_host.panel_widget("timeline")
    if panel is not None and hasattr(panel, "view_model"):
        return panel.view_model
    return None


def _resolve_editing_timeline_vm(window: Any) -> Any:
    vm = resolve_active_timeline_vm(window)
    world = getattr(window, "world", None)
    if world is not None and world.active:
        return vm if hasattr(vm, "delete_selected") else None
    if vm is not None and hasattr(vm, "delete_selected"):
        return vm
    panel = window.dock_host.panel_widget("timeline")
    if panel is not None and hasattr(panel, "view_model"):
        return panel.view_model
    return vm


def _edit_target(window: Any) -> str | None:
    world = getattr(window, "world", None)
    if world is not None and world.active:
        # ADS still remembers its last dock while the world owns the visible sheet.
        return world.tool
    return window.dock_host.focused_panel_id()


def _select_all_action(window: Any) -> None:
    focused_id = _edit_target(window)
    if focused_id in ("timeline", "minimal_timeline"):
        vm = _resolve_editing_timeline_vm(window)
        if vm is not None and hasattr(vm, "select_all_clips"):
            clips = vm.select_all_clips()
            window.show_status_message(f"已全选 {len(clips)} 个时间线片段")
            return
    world = getattr(window, "world", None)
    if world is not None and world.active and focused_id not in ("scene3d_objects", "scene3d_properties"):
        return
    window.select_all_fixtures()


def _delete_action(window: Any) -> None:
    focused_id = _edit_target(window)
    if focused_id in ("scene3d_objects", "scene3d_view", "scene3d_properties"):
        obj_panel = window.dock_host.panel_widget("scene3d_objects")
        if obj_panel is not None and hasattr(obj_panel, "view_model"):
            removed = obj_panel.view_model.delete_selected_fixtures()
            window.show_status_message(f"已删除 {removed} 台 3D 设备")
            return
    vm = _resolve_editing_timeline_vm(window)
    if vm is not None and hasattr(vm, "delete_selected"):
        removed = vm.delete_selected()
        window.show_status_message(f"已删除 {removed} 个时间线片段" if removed else "未选中可删除的时间线片段")


def _place_mode_action(window: Any) -> None:
    vm = resolve_active_timeline_vm(window)
    if vm is None:
        return
    if hasattr(vm, "set_edit_tool") and hasattr(vm, "pen_mode"):
        nxt = "select" if vm.pen_mode else "pen"
        vm.set_edit_tool(nxt)
        window.show_status_message(f"极简时间线工具: {'画笔放置' if nxt == 'pen' else '指针选择'}")
    elif hasattr(vm, "cycle_snap_mode"):
        mode = vm.cycle_snap_mode()
        window.show_status_message(f"时间线吸附/放置步进: {mode}")


def _clipboard_action(window: Any, op: str) -> None:
    vm = _resolve_editing_timeline_vm(window)
    if vm is None:
        return
    if op == "copy" and hasattr(vm, "copy_selected"):
        n = vm.copy_selected()
        window.show_status_message(f"已复制 {n} 个时间线片段")
    elif op == "cut" and hasattr(vm, "cut_selected"):
        n = vm.cut_selected()
        window.show_status_message(f"已剪切 {n} 个时间线片段")
    elif op == "paste" and hasattr(vm, "paste_at_playhead"):
        created = vm.paste_at_playhead()
        window.show_status_message(f"已粘贴 {len(created)} 个时间线片段")


def dispatch_timeline_action(window: Any, action_id: str) -> bool:
    """Execute timeline/edit/zoom workbench actions directly on real panel ViewModels."""
    vm = resolve_active_timeline_vm(window)
    edit_vm = _resolve_editing_timeline_vm(window)
    if action_id == "edit.delete":
        _delete_action(window)
        return True
    if action_id == "edit.select_all":
        _select_all_action(window)
        return True
    if action_id == "edit.duplicate_clip" and edit_vm is not None:
        created = edit_vm.duplicate_selected()
        window.show_status_message(f"已复制创建 {len(created)} 个片段")
        return True
    if action_id == "view.zoom_in" and vm is not None:
        vm.zoom_in()
        window.show_status_message("已放大时间线视图")
        return True
    if action_id == "view.zoom_out" and vm is not None:
        vm.zoom_out()
        window.show_status_message("已缩小时间线视图")
        return True
    if action_id == "view.zoom_fit" and vm is not None:
        vm.zoom_fit()
        window.show_status_message("时间线已适配全部内容")
        return True
    if action_id == "transport.split_clip" and edit_vm is not None:
        split = edit_vm.split_selected_or_playhead()
        window.show_status_message("已在播放头切分片段" if split else "当前播放头处无选中片段可切分")
        return True
    if action_id == "timeline.track_add" and vm is not None:
        trk = vm.add_track(TrackKind.DMX)
        window.show_status_message(f"已添加轨道: {trk.name}")
        return True
    if action_id in ("timeline.copy", "timeline.clipboard_ops"):
        _clipboard_action(window, "copy")
        return True
    if action_id == "timeline.cut":
        _clipboard_action(window, "cut")
        return True
    if action_id == "timeline.paste":
        _clipboard_action(window, "paste")
        return True
    if action_id == "timeline.place_mode":
        _place_mode_action(window)
        return True
    return False


def handle_point_layout_requested(window: Any) -> None:
    """Focus TopView and enter 2D point-layout placement tool."""
    world = getattr(window, "world", None)
    if world is not None and world.active:
        if world.tool != "topview":
            world.show_tool("topview")
    else:
        window.dock_host.focus_panel("topview")
    panel = window.dock_host.panel_widget("topview")
    if panel is not None and hasattr(panel, "activate_point_layout_tool"):
        panel.activate_point_layout_tool()
    window.show_status_message("已进入 TopView 二维点集布置模式")


def open_command_palette(window: Any, handlers: dict[str, Callable[[], Any]]) -> QDialog:
    """Open searchable workbench Command Palette (`Ctrl+K`) bound to live `handlers`."""
    dlg = QDialog(window)
    dlg.setObjectName("wubaiji_command_palette")
    dlg.setWindowTitle("命令面板 (Command Palette)")
    dlg.resize(520, 400)
    set_widget_semantic_props(dlg, role="card", repolish=False)

    root = QVBoxLayout(dlg)
    search = QLineEdit(dlg)
    search.setObjectName("commandPaletteSearch")
    search.setPlaceholderText("输入动作名称或命令 ID 过滤并按 Enter 执行…")
    root.addWidget(search)

    entries: list[tuple[str, str, str]] = []
    seen_ids: set[str] = set()
    for spec in SHORTCUT_SPECS:
        entries.append((spec.action_id, f"[{spec.category}] {spec.action} ({spec.shortcut})", spec.action_id))
        seen_ids.add(spec.action_id)
    for extra_id, label in (
        ("timeline.copy", "[时间线] 复制选中 Clip (Ctrl+C)"),
        ("timeline.cut", "[时间线] 剪切选中 Clip (Ctrl+X)"),
        ("timeline.paste", "[时间线] 粘贴 Clip (Ctrl+V)"),
        ("view.point_layout", "[视图] 二维点集布置…"),
        ("output.start_network", "[输出] 启动网络 DMX 输出"),
        ("output.stop_network", "[输出] 停止网络 DMX 输出"),
    ):
        if extra_id not in seen_ids:
            entries.append((extra_id, label, extra_id))

    list_w = QListWidget(dlg)
    list_w.setObjectName("commandPaletteList")
    root.addWidget(list_w, 1)

    def _populate(query: str = "") -> None:
        q = query.strip().casefold()
        list_w.clear()
        for action_id, label, _ in entries:
            if q and q not in label.casefold() and q not in action_id.casefold():
                continue
            item = QListWidgetItem(label, list_w)
            item.setData(Qt.ItemDataRole.UserRole, action_id)
        if list_w.count() > 0:
            list_w.setCurrentRow(0)

    def _run_selected() -> None:
        item = list_w.currentItem()
        if item is None:
            dlg.reject()
            return
        aid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        dlg.accept()
        fn = handlers.get(aid)
        if callable(fn):
            fn()
        else:
            dispatch_timeline_action(window, aid)

    search.textChanged.connect(_populate)
    search.returnPressed.connect(_run_selected)
    list_w.itemDoubleClicked.connect(lambda _it: _run_selected())

    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg)
    buttons.accepted.connect(_run_selected)
    buttons.rejected.connect(dlg.reject)
    root.addWidget(buttons)

    _populate()
    dlg.open()
    search.setFocus()
    return dlg


def handle_audio_source_changed(window: Any, source_id: str) -> None:
    """Switch live audio input mode on `ctx.audio` + settings and update status feedback."""
    ctx = window.ctx
    audio = getattr(ctx, "audio", None)
    settings = getattr(ctx, "settings", None)
    if settings is not None:
        settings.set("audio_source_mode", str(source_id))
    detail = source_id
    if source_id in ("sim", "file"):
        if audio is not None and hasattr(audio, "stop_live_capture"):
            audio.stop_live_capture()
        detail = "模拟信号" if source_id == "sim" else "时间线音频文件"
    elif source_id == "mic" and audio is not None and hasattr(audio, "start_live_capture"):
        try:
            audio.start_live_capture(loopback=False)
            detail = "麦克风实时采集"
        except (RuntimeError, OSError, ValueError):
            detail = "麦克风输入 (无可用采集设备)"
    window.show_status_message(f"音频输入源切换: {detail}")
    window.publish_event("audio.source_selected", source_id)


def handle_light_output_toggled(window: Any, enabled: bool) -> None:
    """Enable/suppress light-category DMX output channels on `ctx.mixer` via output filter."""
    flag = bool(enabled)
    ctx = window.ctx
    mixer = getattr(ctx, "mixer", None)
    session = getattr(ctx, "session", None)
    settings = getattr(ctx, "settings", None)
    if settings is not None:
        settings.set("light_output_enabled", flag)
    if mixer is not None and hasattr(mixer, "set_output_filter") and session is not None:
        doc = session.document
        profiles = {fp.id: fp for fp in doc.fixture_profiles}
        light_by_uni: dict[int, set[int]] = {}
        for fx in doc.fixtures:
            prof = profiles.get(fx.def_id)
            if prof is None:
                continue
            for cd in prof.build_channel_defs():
                is_light = (
                    cd.capability
                    in (ChannelCapability.INTENSITY, ChannelCapability.COLOR_RGB, ChannelCapability.COLOR_WHITE)
                    or cd.channel_code.strip().lower() in LIGHT_OUTPUT_CHANNEL_TYPES
                )
                if is_light:
                    ch = (fx.start_channel - 1) + cd.offset + 1
                    if 1 <= ch <= 512:
                        light_by_uni.setdefault(fx.universe, set()).add(ch)
        for uni in sorted(set(light_by_uni.keys()) | {1}):
            if flag:
                restored = (
                    doc.output_filter
                    if doc.output_filter.universe == uni and not doc.output_filter.is_empty()
                    else None
                )
                mixer.set_output_filter(uni, restored)
            else:
                blocked = light_by_uni.get(uni, set())
                allowed = tuple(ch for ch in range(1, 513) if ch not in blocked)
                if not allowed:
                    allowed = (512,)
                mixer.set_output_filter(uni, ChannelFilterRule(universe=uni, channels=allowed))
        if hasattr(mixer, "flush_to_hardware"):
            mixer.flush_to_hardware()
    window.show_status_message("灯光输出已开启" if flag else "灯光输出已关闭")
    window.publish_event("output.light_enabled", flag)


def handle_linker_toggled(window: Any, enabled: bool) -> None:
    """Toggle `TrackLinkerEngine` and persist `TrackLinkerDoc.enabled` in `ctx.session`."""
    flag = bool(enabled)
    ctx = window.ctx
    track_linker = getattr(ctx, "track_linker", None)
    if track_linker is not None and hasattr(track_linker, "set_enabled"):
        track_linker.set_enabled(flag)
    session = getattr(ctx, "session", None)
    if session is not None and hasattr(session, "replace_document"):
        doc = session.document
        cur = doc.substores.processor_state
        if cur.enabled != flag:
            new_proc = msgspec.structs.replace(cur, enabled=flag)
            new_sub = msgspec.structs.replace(doc.substores, processor_state=new_proc)
            session.replace_document(
                msgspec.structs.replace(doc, substores=new_sub),
                label="切换通道关联器状态",
                record_undo=True,
            )
    window.show_status_message("通道关联器已开启" if flag else "通道关联器已关闭")
    window.publish_event("linker.enabled", flag)


def handle_quick_toolbar_action(window: Any, key: str, handlers: dict[str, Callable[[], Any]]) -> None:
    """Dispatch `PanelToggleToolBar.action_requested` to real action handlers."""
    action_id = _QUICK_ACTION_ALIASES.get(key, key)
    fn = handlers.get(action_id)
    if callable(fn):
        fn()
    elif not dispatch_timeline_action(window, action_id):
        window.show_status_message(f"未知快捷工具栏动作: {key}")


def persist_camera_bookmark(window: Any, slot: int) -> None:
    """Persist camera bookmark `slot` into `engine3d_state.camera_rig.bookmarks` & sync combo."""
    session = getattr(window.ctx, "session", None)
    viewport = getattr(window, "dx12_viewport", None)
    key = str(slot)
    if session is not None and hasattr(session, "replace_document"):
        doc = session.document
        env = doc.substores.engine3d_state
        rig = env.camera_rig
        bookmarks = dict(rig.bookmarks)
        if key not in bookmarks:
            bookmarks[key] = {
                "label": f"书签 {key}",
                "eye": list(rig.eye),
                "target": list(rig.target),
                "fov_deg": float(rig.fov_deg),
            }
            new_rig = msgspec.structs.replace(rig, bookmarks=bookmarks)
            new_env = msgspec.structs.replace(env, camera_rig=new_rig)
            new_sub = msgspec.structs.replace(doc.substores, engine3d_state=new_env)
            session.replace_document(
                msgspec.structs.replace(doc, substores=new_sub),
                label=f"保存 3D 机位书签 {key}",
                record_undo=True,
            )
        if viewport is not None:
            viewport.set_camera_bookmarks(bookmarks)
    window.show_status_message(f"已保存 3D 视角到机位书签 {key}")
