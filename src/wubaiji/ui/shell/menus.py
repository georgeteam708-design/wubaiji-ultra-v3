"""Exact v2.0.0 9-item top-level menu bar builder for Wubaiji ULTRA.

Canonical v2 top-level menu ordering:
`设置(&S)` | `文件(&F)` | `编辑(&E)` | `视图(&V)` | `面板(&P)` | `传输(&T)` | `网络(&N)` | `AI(&A)` | `帮助(&H)`
- `文件(&F)` houses project lifecycle plus `导入(&I)` and `导出(&X)` submenus.
- `视图(&V)` houses zoom, `工作区布局(&W)`, `三维渲染模式`, and opt-in `显示快捷面板工具栏`.
- `面板(&P)` exposes all 25 catalog panels cleanly grouped into the 4 `PANEL_CATALOG_GROUPS`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMainWindow, QMenu

from wubaiji.domain.enums import Visual3DMode
from wubaiji.ui.theme.icons import load_tabler_icon, load_toolbar_icon

from .registry import WorkspaceRegistry

TOP_MENU_TITLES: Final[tuple[str, ...]] = (
    "设置(&S)",
    "文件(&F)",
    "编辑(&E)",
    "视图(&V)",
    "面板(&P)",
    "传输(&T)",
    "网络(&N)",
    "AI(&A)",
    "帮助(&H)",
)


class MenuBarBuilder:
    """Constructs the canonical v2 9-item `QMenuBar` dynamically from `WorkspaceRegistry`."""

    def __init__(
        self,
        window: QMainWindow,
        registry: WorkspaceRegistry,
        callbacks: Mapping[str, Callable[[], Any]],
    ) -> None:
        self._window = window
        self._registry = registry
        self._callbacks = callbacks
        self.menus: dict[str, QMenu] = {}
        self.actions: dict[str, QAction] = {}
        self.panel_actions: dict[str, QAction] = {}

    def build(self) -> dict[str, QMenu]:
        menubar = self._window.menuBar()
        menubar.clear()
        self.menus.clear()
        self.actions.clear()
        self.panel_actions.clear()

        self._build_settings_menu(menubar.addMenu("设置(&S)"))
        self._build_file_menu(menubar.addMenu("文件(&F)"))
        self._build_edit_menu(menubar.addMenu("编辑(&E)"))
        self._build_view_menu(menubar.addMenu("视图(&V)"))
        self._build_panels_menu(menubar.addMenu("面板(&P)"))
        self._build_transport_menu(menubar.addMenu("传输(&T)"))
        self._build_network_menu(menubar.addMenu("网络(&N)"))
        self._build_ai_menu(menubar.addMenu("AI(&A)"))
        self._build_help_menu(menubar.addMenu("帮助(&H)"))
        return self.menus

    def _add_action(
        self,
        menu: QMenu,
        action_id: str,
        label: str,
        *,
        icon_key: str = "",
        tabler_icon: str = "",
        shortcut_hint: str = "",
        checkable: bool = False,
    ) -> QAction:
        act = QAction(label, self._window)
        act.setObjectName(f"menu_action_{action_id.replace('.', '_')}")
        if icon_key:
            act.setIcon(load_toolbar_icon(icon_key, size=16))
        elif tabler_icon:
            act.setIcon(load_tabler_icon(tabler_icon, size=16))
        if shortcut_hint:
            act.setToolTip(f"{label} ({shortcut_hint})")
        act.setCheckable(checkable)
        cb = self._callbacks.get(action_id)
        if cb is not None:
            act.triggered.connect(lambda _checked=False, fn=cb: fn())
        menu.addAction(act)
        self.actions[action_id] = act
        return act

    def _build_settings_menu(self, menu: QMenu) -> None:
        self.menus["settings"] = menu
        self._add_action(menu, "file.settings", "首选项与设置…", tabler_icon="settings")
        self._add_action(menu, "view.environment_3d", "三维环境与画面 Look v2…", tabler_icon="sparkles")
        self._add_action(menu, "output.hydraulic_network", "水力管网与 ALC 2.0 配置…", tabler_icon="adjustments")
        self._add_action(menu, "output.safety_interlock", "安全互锁规则与状态控制…", tabler_icon="alert-triangle")

    def _build_file_menu(self, menu: QMenu) -> None:
        self.menus["file"] = menu
        self._add_action(menu, "file.new", "新建项目(&N)", icon_key="project_new", shortcut_hint="Ctrl+N")
        self._add_action(menu, "file.open", "打开项目(&O)…", icon_key="project_open", shortcut_hint="Ctrl+O")
        menu.addSeparator()
        self._add_action(menu, "file.save", "保存(&S)", icon_key="project_save", shortcut_hint="Ctrl+S")
        self._add_action(menu, "file.save_as", "另存为(&A)…", icon_key="project_save_as", shortcut_hint="Ctrl+Shift+S")
        menu.addSeparator()

        import_sub = menu.addMenu("导入(&I)")
        self.menus["import"] = import_sub
        self._add_action(import_sub, "import.depence_project", "导入未加密 .depence XML 工程…", icon_key="patch")
        self._add_action(
            import_sub,
            "import.depence_sequences",
            "导入未加密 .depence 节目时间线…",
            icon_key="programs",
        )
        self._add_action(import_sub, "import.depence_cfo", "导入未加密 .cfo/.depence 效果库…", icon_key="patch")
        self._add_action(import_sub, "import.depence_oss", "导入未加密 .oss/.depence 录制流…", icon_key="programs")
        self._add_action(import_sub, "import.patch_csv", "导入舞台配接表 (.csv)…", icon_key="patch")
        import_sub.addSeparator()
        self._add_action(import_sub, "import.mvr_gdtf", "导入 MVR / GDTF…", tabler_icon="packages")
        self._add_action(import_sub, "import.otio", "导入 OpenTimelineIO (.otio)…", tabler_icon="timeline-event")
        self._add_action(import_sub, "import.ofl", "导入 OFL 设备库…", tabler_icon="plug")

        export_sub = menu.addMenu("导出(&X)")
        self.menus["export"] = export_sub
        self._add_action(export_sub, "export.frames", "导出帧数据…", icon_key="export")
        self._add_action(export_sub, "export.mvr", "导出 MVR (.mvr)…", icon_key="export")
        self._add_action(export_sub, "export.otio", "导出 OpenTimelineIO (.otio)…", icon_key="export")
        self._add_action(export_sub, "export.video_3d", "离线 3D 视频渲染导出…", tabler_icon="video")

        menu.addSeparator()
        self._add_action(menu, "file.quit", "退出(&Q)", icon_key="exit", shortcut_hint="Ctrl+Q")

    def _build_edit_menu(self, menu: QMenu) -> None:
        self.menus["edit"] = menu
        self._add_action(menu, "edit.undo", "撤销(&Z)", icon_key="undo", shortcut_hint="Ctrl+Z")
        self._add_action(menu, "edit.redo", "重做(&Y)", icon_key="redo", shortcut_hint="Ctrl+Y")
        menu.addSeparator()
        self._add_action(menu, "edit.select_all", "选择全部", icon_key="select_all", shortcut_hint="Ctrl+A")
        self._add_action(menu, "edit.delete", "删除选中", icon_key="track_delete", shortcut_hint="Delete")
        self._add_action(menu, "edit.duplicate_clip", "复制选中 Clip", tabler_icon="copy", shortcut_hint="Ctrl+D")
        self._add_action(menu, "edit.find_program", "搜索节目…", tabler_icon="search", shortcut_hint="Ctrl+F")
        menu.addSeparator()
        self._add_action(menu, "edit.clip_precision", "专业剪辑工具…", icon_key="fit")
        self._add_action(menu, "edit.fixture_profile", "新建/编辑设备类型 (FixtureProfile)…", tabler_icon="plug")

    def _build_view_menu(self, menu: QMenu) -> None:
        self.menus["view"] = menu
        self._add_action(menu, "view.zoom_in", "放大时间线", icon_key="zoom_in", shortcut_hint="=")
        self._add_action(menu, "view.zoom_out", "缩小时间线", icon_key="zoom_out", shortcut_hint="-")
        self._add_action(menu, "view.zoom_fit", "适配全部", icon_key="fit", shortcut_hint="F")
        menu.addSeparator()
        self._add_action(menu, "view.command_palette", "命令面板…", tabler_icon="search", shortcut_hint="Ctrl+K")
        self._add_action(menu, "view.godot_stage", "Godot 舞台", tabler_icon="sparkles")
        self._add_action(menu, "view.world", "舞台世界", tabler_icon="planet")
        self._add_action(menu, "view.point_layout", "二维点集布置…", icon_key="patch")
        self._add_action(menu, "view.toggle_panel_toolbar", "显示快捷面板工具栏", checkable=True)
        menu.addSeparator()

        render_sub = menu.addMenu("三维渲染模式")
        self.menus["view.render3d"] = render_sub
        self._add_action(
            render_sub,
            f"render3d.mode.{int(Visual3DMode.FANTASY_AAA)}",
            "3A 幻想 (Fantasy AAA)",
            tabler_icon="sparkles",
        )
        self._add_action(
            render_sub,
            f"render3d.mode.{int(Visual3DMode.STYLIZED_2D_GRAPHIC)}",
            "2D 平面 (Stylized 2D)",
            tabler_icon="vector",
        )
        self._add_action(
            render_sub,
            f"render3d.mode.{int(Visual3DMode.ANIME_GENSHIN)}",
            "原神卡通 (Anime)",
            tabler_icon="palette",
        )
        render_sub.addSeparator()
        self._add_action(render_sub, "render3d.toggle_kuwahara", "绘本笔触 (Soft Kuwahara)", checkable=True)

        ws_sub = menu.addMenu("工作区布局(&W)")
        self.menus["workspace"] = ws_sub
        layout_icons = {
            "construction": "layout_programming",
            "arrangement": "layout_monitoring",
            "control": "layout_full",
            "oarsmen": "choreography",
            "quad": "layout_full",
            "minimal_studio": "layout_minimal",
        }
        for layout in self._registry.list_layouts():
            self._add_action(
                ws_sub,
                f"workspace.{layout.layout_id}",
                layout.title,
                icon_key=layout_icons.get(layout.layout_id, "layout_full"),
                shortcut_hint=layout.shortcut or "",
            )
        ws_sub.addSeparator()
        self._add_action(
            ws_sub,
            "workspace.toggle_ui_mode",
            "切换传统模式 ⇄ 极简模式",
            icon_key="layout_minimal",
            shortcut_hint="Ctrl+Shift+M",
        )
        self._add_action(
            ws_sub,
            "workspace.maximize_pane",
            "最大化 / 还原当前面板",
            tabler_icon="arrows-maximize",
            shortcut_hint="Alt+`",
        )
        self._add_action(ws_sub, "workspace.reset_layout", "重置当前工作区布局", icon_key="layout_reset")
        self._add_action(
            ws_sub,
            "workspace.hide_optional",
            "隐藏常用面板",
            icon_key="layout_reset",
            shortcut_hint="Ctrl+Shift+0",
        )

    def _build_panels_menu(self, menu: QMenu) -> None:
        self.menus["panels"] = menu
        self.menus["workspace.panels"] = menu
        for group_idx, (group_name, specs) in enumerate(self._registry.catalog_groups()):
            if group_idx > 0:
                menu.addSeparator()
            hdr = menu.addAction(group_name)
            hdr.setEnabled(False)
            for spec in specs:
                act = self._add_action(
                    menu,
                    f"panel.toggle.{spec.panel_id}",
                    spec.title,
                    tabler_icon=spec.icon_name,
                    shortcut_hint=spec.shortcut or "",
                    checkable=True,
                )
                self.panel_actions[spec.panel_id] = act

    def _build_transport_menu(self, menu: QMenu) -> None:
        self.menus["transport"] = menu
        self.menus["playback"] = menu
        self._add_action(menu, "transport.play_pause", "播放 / 暂停", icon_key="play", shortcut_hint="Space")
        self._add_action(menu, "transport.stop", "停止", icon_key="stop", shortcut_hint="Esc")
        self._add_action(menu, "transport.rewind", "回到开头", icon_key="skip_back", shortcut_hint="Home")
        menu.addSeparator()
        self._add_action(menu, "transport.record", "录制开关", icon_key="record", shortcut_hint="R")
        self._add_action(menu, "transport.split_clip", "分割 Clip", tabler_icon="scissors", shortcut_hint="S")
        menu.addSeparator()
        self._add_action(menu, "output.clear_all", "释放所有实时输出层", icon_key="clear_output")

    def _build_network_menu(self, menu: QMenu) -> None:
        self.menus["network"] = menu
        self.menus["output"] = menu
        self._add_action(menu, "output.start_network", "启动网络输出", icon_key="network_start")
        self._add_action(menu, "output.stop_network", "停止网络输出", icon_key="network_stop")
        self._add_action(menu, "output.network_config", "网络配置…", icon_key="network")
        menu.addSeparator()
        self._add_action(menu, "output.blackout", "紧急 Blackout / 复位安全联锁", tabler_icon="alert-triangle")
        self._add_action(menu, "output.sntc_sync", "BEYOND SNTC 同步时钟…", tabler_icon="broadcast")

    def _build_ai_menu(self, menu: QMenu) -> None:
        self.menus["ai"] = menu
        self._add_action(menu, "ai.open_assistant", "打开 AI 助手面板", tabler_icon="message-chatbot")
        self._add_action(menu, "ai.micro_sculpt", "选区 AI 微调雕塑…", tabler_icon="wand")
        self._add_action(menu, "ai.provider_settings", "AI 模型与连接设置…", tabler_icon="brain")
        self._add_action(menu, "ai.mcp_status", "FastMCP 工具服务信息…", tabler_icon="plug-connected")

    def _build_help_menu(self, menu: QMenu) -> None:
        self.menus["help"] = menu
        self._add_action(menu, "help.manual", "打开离线用户手册", tabler_icon="book")
        self._add_action(menu, "help.tutorial_panel", "教程与参考指南面板…", tabler_icon="help-circle")
        self._add_action(menu, "help.shortcuts", "键盘快捷键参考", tabler_icon="keyboard", shortcut_hint="F1")
        menu.addSeparator()
        self._add_action(menu, "help.about", "关于雾白纪 ULTRA 与开源许可…", icon_key="about")

    def set_panel_action_checked(self, panel_id: str, visible: bool) -> None:
        act = self.panel_actions.get(panel_id)
        if act is not None:
            act.blockSignals(True)
            act.setChecked(bool(visible))
            act.blockSignals(False)


__all__ = [
    "TOP_MENU_TITLES",
    "MenuBarBuilder",
]
