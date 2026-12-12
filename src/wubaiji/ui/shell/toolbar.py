"""Adaptive engineering workspace controls, panel toggles and status bar."""

from __future__ import annotations

from typing import Final, override

from PySide6.QtCore import QPoint, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QAction, QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStatusBar,
    QToolBar,
    QToolButton,
    QWidget,
)

from wubaiji.domain.enums import InterlockState, UiMode, Visual3DMode
from wubaiji.ui.theme.icons import load_tabler_icon, load_toolbar_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import EDITOR_IVORY, RECORD_RED, RHINE_PALETTE

from .registry import WorkspaceRegistry

AUDIO_SOURCE_BUTTONS: Final[tuple[tuple[str, str, str, str, str, str], ...]] = (
    ("sim", "_audio_sim_btn", "wave-sine", "模拟", "模拟音频源", "first"),
    ("file", "_audio_file_btn", "music", "文件", "文件音频源", "middle"),
    ("mic", "_audio_mic_btn", "microphone", "麦克风", "麦克风音频源", "last"),
)

# Canonical quick panel toggle order matching `panel_toolbar_calls` in parity manifest
QUICK_TOGGLE_PANEL_IDS: Final[tuple[tuple[str, str, str], ...]] = (
    ("monitor", "监视", "monitor"),
    ("processor", "关联", "processor"),
    ("network", "网络", "network"),
    ("patch", "配接", "patch"),
    ("topview", "TopView", "topview"),
    ("route_animator", "跑动编排", "route_order"),
    ("programmer", "编程", "programmer"),
    ("matrix", "矩阵", "matrix"),
    ("fixture_groups", "设备组", "fixture_group"),
    ("effects", "效果库", "effects"),
    ("clip_studio", "附加处理", "smooth"),
    ("dispatch", "调度台", "dispatch"),
)

INTERLOCK_DISPLAY: Final[dict[InterlockState, tuple[str, str]]] = {
    InterlockState.DISARMED: ("● 网络: 未连接", "default"),
    InterlockState.ARMED: ("● 网络: 运行中", "success"),
    InterlockState.WARNING: ("● 网络: 警告", "warning"),
    InterlockState.SOFT_LIMIT: ("● 网络: 软限幅", "warning"),
    InterlockState.HARD_STOP: ("● 网络: 硬急停", "danger"),
    InterlockState.BLACKOUT: ("● BLACKOUT", "danger"),
}

VISUAL_MODE_SHORT_LABELS: Final[dict[Visual3DMode, str]] = {
    Visual3DMode.FANTASY_AAA: "3A 幻想",
    Visual3DMode.STYLIZED_2D_GRAPHIC: "2D 平面",
    Visual3DMode.ANIME_GENSHIN: "原神卡通",
}


class _WorkspaceStrip(QWidget):
    """Keep live controls outside Qt's trailing overflow menu at every width."""

    width_changed = Signal()

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.width_changed.emit()


class WorkspaceToolBar(QToolBar):
    """Engineering workspace navigation, audio source and live controls."""

    workspace_requested = Signal(str)
    world_requested = Signal()
    ui_mode_toggle_requested = Signal()
    audio_source_changed = Signal(str)
    clear_all_requested = Signal()
    point_layout_requested = Signal()
    command_palette_requested = Signal()
    light_output_toggled = Signal(bool)
    linker_toggled = Signal(bool)
    linker_open_requested = Signal()
    transition_sound_toggle_requested = Signal()

    def __init__(self, registry: WorkspaceRegistry, parent: QWidget | None = None) -> None:
        super().__init__("工作区", parent)
        self.setObjectName("Main_Work_Areas")
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(QSize(14, 14))
        set_widget_semantic_props(self, role="toolbar", density="compact", repolish=False)

        self._registry = registry
        self._workspace_buttons: dict[str, QToolButton] = {}
        self._workspace_actions: dict[str, QAction] = {}
        self._audio_buttons: dict[str, QToolButton] = {}
        self._audio_actions: dict[str, QAction] = {}
        self._strip = _WorkspaceStrip(self)
        self._strip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_widget_semantic_props(self._strip, role="panel", repolish=False)
        self._rows = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._strip)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setSpacing(6)
        self._rows.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._nav = QHBoxLayout()
        self._nav.setSpacing(5)
        self._rows.addLayout(self._nav, 1)
        self._build_navigation()
        self._build_audio()
        self._build_live()
        self.addWidget(self._strip)
        self._strip.width_changed.connect(self._reflow)
        self.sync_active_workspace("construction", UiMode.CLASSIC)

    def _button(self, name: str, label: str, tip: str, icon: str = "") -> QToolButton:
        button = QToolButton(self._strip)
        button.setObjectName(name)
        button.setText(label)
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setIconSize(QSize(15, 15))
        button.setMinimumHeight(28)
        if icon:
            button.setIcon(load_tabler_icon(icon, size=15, color=EDITOR_IVORY["ink"]))
        return button

    def _divider(self) -> QFrame:
        line = QFrame(self._strip)
        set_widget_semantic_props(line, role="status_divider", repolish=False)
        line.setFixedWidth(1)
        self._nav.addWidget(line)
        return line

    def _popup(self, name: str, title: str) -> tuple[QToolButton, QMenu]:
        button = self._button(name, title, title)
        button.setAccessibleName(title)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        button.setMenu(menu)
        self._nav.addWidget(button)
        return button, menu

    def _build_navigation(self) -> None:
        self._world = self._button("workspace_world_btn", "舞台世界", "进入舞台世界")
        self._world.setIcon(load_tabler_icon("world", size=15, color=RHINE_PALETTE["status_info"]))
        set_widget_semantic_props(self._world, variant="info", repolish=False)
        self._world.clicked.connect(self.world_requested.emit)
        self._nav.addWidget(self._world)
        self._nav_divider = self._divider()

        self._mode_toggle_btn = QPushButton(self._strip)
        self._mode_toggle_btn.setObjectName("main_ui_mode")
        self._mode_toggle_btn.setCheckable(True)
        self._mode_toggle_btn.setIcon(load_tabler_icon("switch-2", size=15, color=EDITOR_IVORY["ink"]))
        self._mode_toggle_btn.setIconSize(QSize(15, 15))
        self._mode_toggle_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._mode_toggle_btn.customContextMenuRequested.connect(self._on_mode_btn_context)
        set_widget_semantic_props(self._mode_toggle_btn, role="mode_toggle", active=False, repolish=False)
        self._mode_toggle_btn.clicked.connect(self.ui_mode_toggle_requested.emit)
        self._nav.addWidget(self._mode_toggle_btn)
        self._workspace_menu_btn, menu = self._popup("workspace_switch", "切换工作区")
        for layout in self._registry.list_layouts(ui_mode=UiMode.CLASSIC):
            if not layout.in_top_bar:
                continue
            tip = f"{layout.title} ({layout.shortcut})" if layout.shortcut else layout.title
            btn = self._button(f"workspace_tab_{layout.layout_id}", layout.title, tip)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, lid=layout.layout_id: self.workspace_requested.emit(lid))
            self._nav.addWidget(btn)
            self._workspace_buttons[layout.layout_id] = btn
            action = menu.addAction(layout.title)
            action.setData(layout.layout_id)
            action.setCheckable(True)
            action.triggered.connect(btn.click)
            self._workspace_actions[layout.layout_id] = action

        menu.addSeparator()
        self._mode_action = menu.addAction("切换模式")
        self._mode_action.triggered.connect(self._mode_toggle_btn.click)
        menu.addAction("切换过渡音效").triggered.connect(self.transition_sound_toggle_requested.emit)
        self._point_layout_btn = self._button(
            "constructionPointLayout", "点集布置", "在当前 3D 场景中按二维点集阵列布置设备", "grid-dots"
        )
        set_widget_semantic_props(self._point_layout_btn, variant="ghost", repolish=False)
        self._point_layout_btn.clicked.connect(self.point_layout_requested.emit)
        self._nav.addWidget(self._point_layout_btn)
        self._point_layout_action = menu.addAction("二维点集布置")
        self._point_layout_action.triggered.connect(self._point_layout_btn.click)
        menu.addAction("打开关联器面板").triggered.connect(self.linker_open_requested.emit)
        self._nav.addStretch(1)
        self._commands = self._button("workspace_commands", "命令", "搜索命令 (Ctrl+K)", "search")
        set_widget_semantic_props(self._commands, variant="ghost", repolish=False)
        self._commands.clicked.connect(self.command_palette_requested.emit)
        self._nav.addWidget(self._commands)
        menu.addAction("命令面板\tCtrl+K").triggered.connect(self._commands.click)

    def _build_audio(self) -> None:
        self._audio_caption = QLabel("音源", self._strip)
        set_widget_semantic_props(self._audio_caption, role="status_indicator", repolish=False)
        self._nav.addWidget(self._audio_caption)
        self._audio_menu_btn, menu = self._popup("workspace_audio_switch", "选择音源")
        self._audio_wrap = QWidget(self._strip)
        self._audio_wrap.setObjectName("workspace_audio_source_group")
        audio_lay = QHBoxLayout(self._audio_wrap)
        audio_lay.setContentsMargins(0, 0, 0, 0)
        audio_lay.setSpacing(0)
        self._audio_group = QButtonGroup(self._audio_wrap)
        for src_id, attr_name, icon_name, label, tooltip, seg_pos in AUDIO_SOURCE_BUTTONS:
            btn = self._button(f"workspace_audio_{src_id}", label, tooltip, icon_name)
            btn.setCheckable(True)
            btn.setProperty("segment", seg_pos)
            set_widget_semantic_props(btn, role="audio_segment", repolish=False)
            btn.clicked.connect(lambda _checked=False, sid=src_id: self._on_audio_clicked(sid))
            self._audio_group.addButton(btn)
            audio_lay.addWidget(btn)
            self._audio_buttons[src_id] = btn
            setattr(self, attr_name, btn)
            action = menu.addAction(tooltip)
            action.setData(src_id)
            action.setCheckable(True)
            action.triggered.connect(btn.click)
            self._audio_actions[src_id] = action
        self._sync_audio("sim")
        self._nav.addWidget(self._audio_wrap)
        self._live_divider = self._divider()

    def _build_live(self) -> None:
        live = QHBoxLayout()
        live.setSpacing(6)
        self._rows.addLayout(live)
        self._light_btn = self._button("program_light_control", "", "开关舞台灯光输出")
        self._light_btn.setCheckable(True)
        self._light_btn.setChecked(True)
        self._light_btn.toggled.connect(self._on_light_toggled)
        self._sync_light_btn(True)
        live.addWidget(self._light_btn)

        self._linker_btn = self._button(
            "program_linker_control", "", "启用或停用通道关联器 · 右键打开关联器面板", "link"
        )
        self._linker_btn.setCheckable(True)
        self._linker_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._linker_btn.customContextMenuRequested.connect(self._on_linker_context)
        self._linker_btn.toggled.connect(self._on_linker_toggled)
        self._sync_linker_btn(False)
        live.addWidget(self._linker_btn)

        self._clear_all_btn = self._button(
            "workspace_clear_all_btn", "释放实时", "停止实时效果并释放实时输出层，保留基础层"
        )
        clear_icon = load_tabler_icon("circle-x", size=15, color=RECORD_RED)
        self._clear_all_btn.setIcon(
            clear_icon if not clear_icon.isNull() else load_toolbar_icon("clear_output", size=15)
        )
        self._clear_all_btn.setAccessibleName("释放实时输出层")
        set_widget_semantic_props(self._clear_all_btn, variant="danger", repolish=False)
        self._clear_all_btn.clicked.connect(self.clear_all_requested.emit)
        live.addWidget(self._clear_all_btn)
        self._live = live

    def _reflow(self) -> None:
        # Measure the polished controls, including translated labels and scaled fonts.
        # Reuse the same widgets on resize, so no audio or live state is replayed.
        gap = self._nav.spacing()

        def width(*widgets: QWidget) -> int:
            return sum(max(w.minimumWidth(), w.sizeHint().width()) + gap for w in widgets)

        entry = width(self._world, self._nav_divider)
        space = self._strip.width() - entry
        live = self._live.sizeHint().width() + self._rows.spacing() + width(self._live_divider)
        audio = width(self._audio_menu_btn)
        menu = width(self._workspace_menu_btn)
        wrap = space < live + audio + menu
        self._rows.setDirection(QBoxLayout.Direction.TopToBottom if wrap else QBoxLayout.Direction.LeftToRight)
        self._live_divider.setVisible(not wrap)
        if not wrap:
            space -= live

        point = self._point_layout_action.isVisible()
        tabs = width(self._mode_toggle_btn, *self._workspace_buttons.values(), self._commands)
        if point:
            tabs += width(self._point_layout_btn)
        expanded = not wrap and space >= tabs + audio
        self._mode_toggle_btn.setVisible(expanded)
        self._workspace_menu_btn.setVisible(not expanded)
        for btn in self._workspace_buttons.values():
            btn.setVisible(expanded)
        remaining = space - (tabs if expanded else menu)
        show_point = point and (expanded or remaining >= audio + width(self._point_layout_btn))
        self._point_layout_btn.setVisible(show_point)
        if show_point and not expanded:
            remaining -= width(self._point_layout_btn)
        commands = expanded or remaining >= audio + width(self._commands)
        self._commands.setVisible(commands)
        if commands and not expanded:
            remaining -= width(self._commands)
        segments = width(*self._audio_buttons.values())
        self._audio_caption.setVisible(remaining >= segments + width(self._audio_caption))
        self._audio_wrap.setVisible(remaining >= segments)
        self._audio_menu_btn.setVisible(remaining < segments)
        minimum = max(self._live.sizeHint().width(), entry + menu + audio - gap)
        self._strip.setMinimumSize(minimum, self._rows.sizeHint().height())

    @property
    def mode_toggle_button(self) -> QPushButton:
        return self._mode_toggle_btn

    @property
    def light_control_button(self) -> QToolButton:
        return self._light_btn

    @property
    def linker_control_button(self) -> QToolButton:
        return self._linker_btn

    def _on_mode_btn_context(self, _pos: QPoint) -> None:
        self.transition_sound_toggle_requested.emit()

    def _on_linker_context(self, _pos: QPoint) -> None:
        self.linker_open_requested.emit()

    def _sync_audio(self, source_id: str) -> None:
        button = self._audio_buttons[source_id]
        button.setChecked(True)
        self._audio_menu_btn.setText(button.text())
        self._audio_menu_btn.setIcon(button.icon())
        for sid, action in self._audio_actions.items():
            action.setChecked(sid == source_id)

    def _on_audio_clicked(self, source_id: str) -> None:
        self._sync_audio(source_id)
        self._reflow()
        self.audio_source_changed.emit(source_id)

    def _sync_light_btn(self, enabled: bool) -> None:
        self._light_btn.setText("灯光开" if enabled else "灯光关")
        self._light_btn.setIcon(load_tabler_icon("bulb" if enabled else "bulb-off", size=15, color=EDITOR_IVORY["ink"]))
        set_widget_semantic_props(self._light_btn, role="live_toggle", active=enabled)

    def _on_light_toggled(self, checked: bool) -> None:
        self._sync_light_btn(checked)
        self.light_output_toggled.emit(checked)

    def _sync_linker_btn(self, enabled: bool) -> None:
        self._linker_btn.setText("关联器开" if enabled else "关联器关")
        set_widget_semantic_props(self._linker_btn, role="live_toggle", active=enabled)

    def _on_linker_toggled(self, checked: bool) -> None:
        self._sync_linker_btn(checked)
        self.linker_toggled.emit(checked)

    def sync_active_workspace(self, layout_id: str, ui_mode: UiMode) -> None:
        for lid, btn in self._workspace_buttons.items():
            is_active = ui_mode == UiMode.CLASSIC and lid == layout_id
            with QSignalBlocker(btn):
                btn.setChecked(is_active)
            self._workspace_actions[lid].setChecked(is_active)
            set_widget_semantic_props(btn, active=is_active, variant="" if is_active else "ghost")
        is_minimal = ui_mode == UiMode.MINIMAL
        current = self._registry.get_layout(layout_id)
        title = current.title if current else "工作区"
        self._workspace_menu_btn.setText("极简模式" if is_minimal else title)
        self._workspace_menu_btn.setAccessibleName(f"{title}，切换工作区")
        target = "传统模式" if is_minimal else "极简模式"
        self._mode_toggle_btn.setText("极简模式" if is_minimal else "传统模式")
        self._mode_toggle_btn.setToolTip(f"切换到{target} (Ctrl+Shift+M) · 右键切换过渡音效")
        with QSignalBlocker(self._mode_toggle_btn):
            self._mode_toggle_btn.setChecked(is_minimal)
        self._mode_action.setText(f"切换到{target}\tCtrl+Shift+M")
        set_widget_semantic_props(self._mode_toggle_btn, active=is_minimal)
        self._point_layout_action.setVisible(layout_id in ("construction", "minimal_studio"))
        self._reflow()


class PanelToggleToolBar(QToolBar):
    """Opt-in quick panel toggle toolbar backed by `WorkspaceRegistry` (hidden by default on boot)."""

    panel_toggle_requested = Signal(str)
    action_requested = Signal(str)

    def __init__(self, registry: WorkspaceRegistry, parent: QWidget | None = None) -> None:
        super().__init__("快捷面板工具栏", parent)
        self.setObjectName("wubaiji_panel_toolbar")
        self.setMovable(False)
        self.setIconSize(QSize(15, 15))
        set_widget_semantic_props(self, role="toolbar", density="compact", repolish=False)

        self._registry = registry
        self._panel_buttons: dict[str, QToolButton] = {}
        self._action_buttons: dict[str, QToolButton] = {}

        for panel_id, short_label, icon_key in QUICK_TOGGLE_PANEL_IDS:
            spec = registry.get_spec(panel_id)
            if spec is None:
                continue
            btn = QToolButton(self)
            btn.setObjectName(f"panel_toggle_{panel_id}")
            btn.setCheckable(True)
            btn.setText(short_label)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setIcon(load_toolbar_icon(icon_key, size=15))
            tip = f"显示 / 隐藏 {spec.title} ({spec.shortcut})" if spec.shortcut else f"显示 / 隐藏 {spec.title}"
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _checked=False, pid=panel_id: self.panel_toggle_requested.emit(pid))
            self.addWidget(btn)
            self._panel_buttons[panel_id] = btn

    def set_panel_checked(self, panel_id: str, visible: bool) -> None:
        btn = self._panel_buttons.get(panel_id)
        if btn is not None:
            btn.blockSignals(True)
            btn.setChecked(bool(visible))
            btn.blockSignals(False)
            set_widget_semantic_props(btn, active=bool(visible))

    def panel_button_ids(self) -> tuple[str, ...]:
        return tuple(self._panel_buttons.keys())


class WorkbenchStatusBar(QStatusBar):
    """Slim v2.0.0 status bar: left transient feedback + right `● 网络 | FPS | DMX` indicators."""

    grand_master_changed = Signal(float)  # 0.0..1.0
    blackout_toggle_requested = Signal()
    ui_mode_toggle_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("wubaiji_status_bar")
        self.setSizeGripEnabled(True)
        self.setFixedHeight(24)

        self._grand_master_value: float = 1.0
        self._ui_mode: UiMode = UiMode.CLASSIC

        self._message_label = QLabel("", self)
        self._message_label.setObjectName("status_message_label")
        set_widget_semantic_props(self._message_label, role="status", repolish=False)
        self.addWidget(self._message_label, 1)

        # Right-aligned minimal telemetry strip matching v2 (`● 网络: 未连接 | FPS: -- | DMX: --`)
        self._network_btn = QPushButton("● 网络: 未连接", self)
        self._network_btn.setObjectName("status_interlock_badge")
        self._network_btn.setToolTip("网络与安全联锁状态（点击切换 BLACKOUT / 复位联锁）")
        self._network_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_widget_semantic_props(self._network_btn, role="status_indicator", repolish=False)
        self._network_btn.clicked.connect(self.blackout_toggle_requested.emit)
        self.addPermanentWidget(self._network_btn)

        self.addPermanentWidget(self._make_divider())

        self._fps_label = QLabel("FPS: --", self)
        self._fps_label.setObjectName("status_fps_mode_readout")
        set_widget_semantic_props(self._fps_label, role="status_indicator", repolish=False)
        self.addPermanentWidget(self._fps_label)

        self.addPermanentWidget(self._make_divider())

        self._dmx_label = QLabel("DMX: --", self)
        self._dmx_label.setObjectName("status_dmx_telemetry")
        set_widget_semantic_props(self._dmx_label, role="status_indicator", repolish=False)
        self.addPermanentWidget(self._dmx_label)

    def _make_divider(self) -> QFrame:
        line = QFrame(self)
        line.setFrameShape(QFrame.Shape.VLine)
        set_widget_semantic_props(line, role="status_divider", repolish=False)
        return line

    def set_grand_master(self, gain: float) -> None:
        self._grand_master_value = max(0.0, min(1.0, float(gain)))

    def grand_master(self) -> float:
        return self._grand_master_value

    def set_interlock_state(self, state: InterlockState) -> None:
        text, variant = INTERLOCK_DISPLAY.get(state, ("● 网络: 未连接", "default"))
        self._network_btn.setText(text)
        set_widget_semantic_props(
            self._network_btn,
            role="status_indicator",
            variant="" if variant == "default" else variant,
        )

    def set_dmx_telemetry(self, hz: float, jitter_ms: float = 0.0) -> None:
        _ = jitter_ms
        if hz > 0.0:
            self._dmx_label.setText(f"DMX: {hz:.1f} Hz")
        else:
            self._dmx_label.setText("DMX: --")

    def set_fps_and_visual_mode(self, fps: float, mode: Visual3DMode) -> None:
        _ = mode
        if fps > 0.0:
            self._fps_label.setText(f"FPS: {fps:.0f}")
        else:
            self._fps_label.setText("FPS: --")

    def set_ui_mode(self, ui_mode: UiMode) -> None:
        self._ui_mode = ui_mode

    def set_status_text(self, message: str) -> None:
        self._message_label.setText(str(message))


__all__ = [
    "AUDIO_SOURCE_BUTTONS",
    "INTERLOCK_DISPLAY",
    "QUICK_TOGGLE_PANEL_IDS",
    "VISUAL_MODE_SHORT_LABELS",
    "PanelToggleToolBar",
    "WorkbenchStatusBar",
    "WorkspaceToolBar",
]
