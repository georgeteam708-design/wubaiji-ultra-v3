"""Exact v2.0.0 single-row top workspace chrome (`Main_Work_Areas`) and slim status bar.

Design invariants:
- ZERO inline `setStyleSheet()` calls; all visual hierarchy uses master QSS semantic
  properties (`role`, `variant`, `density`, `active`, `segment`).
- Exact v2 left-to-right top bar (`objectName="Main_Work_Areas"`, height 32px):
  1. `传统模式 ⇄ 极简模式` capsule pill (`objectName="main_ui_mode"`, `Ctrl+Shift+M`)
  2. 4 text-only mutually exclusive workspace pills: `3D 建造`, `编曲与时间线`,
     `控制接入与输出`, `平面编排舞台`
  3. Conditional `二维点集布置` (`constructionPointLayout`, visible on `construction`/`minimal_studio`)
  4. Expanding spacer
  5. 3-segment audio source pill: `[模拟 | 文件 | 麦克风]`
  6. Live utility pills: `灯光开`/`灯光关`, `关联器关`/`关联器开`, icon-only clear-all (`circle-x`)
- `PanelToggleToolBar` remains available for opt-in toggle via `视图(&V)` (hidden by default on boot).
- Slim v2 `WorkbenchStatusBar`: transient left message + clean right `● 网络 | FPS | DMX` readout.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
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
from wubaiji.ui.theme.tokens import EDITOR_IVORY, RECORD_RED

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


class WorkspaceToolBar(QToolBar):
    """Single 32px v2.0.0 `Main_Work_Areas` top bar matching `v2_construction.png`."""

    workspace_requested = Signal(str)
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
        self.setFixedHeight(34)
        set_widget_semantic_props(self, role="toolbar", density="compact", repolish=False)

        self._registry = registry
        self._workspace_buttons: dict[str, QToolButton] = {}
        self._audio_buttons: dict[str, QToolButton] = {}

        # 1. Classic <-> Minimal capsule pill FIRST (exact v2 order & objectName)
        self._mode_toggle_btn = QPushButton("传统模式 ⇄ 极简模式", self)
        self._mode_toggle_btn.setObjectName("main_ui_mode")
        self._mode_toggle_btn.setCheckable(True)
        self._mode_toggle_btn.setToolTip("切换传统模式 ⇄ 极简模式 (Ctrl+Shift+M) · 右键切换过渡音效")
        self._mode_toggle_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._mode_toggle_btn.customContextMenuRequested.connect(self._on_mode_btn_context)
        set_widget_semantic_props(self._mode_toggle_btn, role="mode_toggle", active=False, repolish=False)
        self._mode_toggle_btn.clicked.connect(self.ui_mode_toggle_requested.emit)
        self.addWidget(self._mode_toggle_btn)

        # 2. 4 mutually exclusive text-only workspace pills (NO icons, matching v2_construction.png)
        for layout in registry.list_layouts(ui_mode=UiMode.CLASSIC):
            if not layout.in_top_bar:
                continue
            btn = QToolButton(self)
            btn.setObjectName(f"workspace_tab_{layout.layout_id}")
            btn.setText(layout.title)
            btn.setCheckable(True)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            tip = f"{layout.title} ({layout.shortcut})" if layout.shortcut else layout.title
            btn.setToolTip(tip)
            set_widget_semantic_props(btn, role="workspace_tab", active=False, repolish=False)
            btn.clicked.connect(lambda _checked=False, lid=layout.layout_id: self.workspace_requested.emit(lid))
            self.addWidget(btn)
            self._workspace_buttons[layout.layout_id] = btn

        # 3. Conditional `二维点集布置` (visible only in `construction` and `minimal_studio`)
        self._point_layout_btn = QToolButton(self)
        self._point_layout_btn.setObjectName("constructionPointLayout")
        self._point_layout_btn.setText("二维点集布置")
        self._point_layout_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._point_layout_btn.setToolTip("在当前 3D 场景中按二维点集阵列布置设备")
        set_widget_semantic_props(self._point_layout_btn, role="workspace_tab", active=False, repolish=False)
        self._point_layout_btn.clicked.connect(self.point_layout_requested.emit)
        self._point_layout_action = self.addWidget(self._point_layout_btn)

        # 4. Expanding spacer pushing audio & live controls to right edge
        spacer = QWidget(self)
        spacer.setObjectName("workspace_bar_spacer")
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.addWidget(spacer)

        # 5. Audio Source 3-Segment Pill (`模拟 | 文件 | 麦克风`)
        ink = EDITOR_IVORY["ink"]
        audio_wrap = QWidget(self)
        audio_wrap.setObjectName("workspace_audio_source_group")
        audio_wrap.setFixedHeight(24)
        audio_lay = QHBoxLayout(audio_wrap)
        audio_lay.setContentsMargins(0, 0, 0, 0)
        audio_lay.setSpacing(0)

        self._audio_group = QButtonGroup(audio_wrap)
        self._audio_group.setExclusive(True)
        for src_id, attr_name, icon_name, label, tooltip, seg_pos in AUDIO_SOURCE_BUTTONS:
            btn = QToolButton(audio_wrap)
            btn.setObjectName(f"workspace_audio_{src_id}")
            btn.setCheckable(True)
            btn.setText(label)
            btn.setIcon(load_tabler_icon(icon_name, size=13, color=ink))
            btn.setIconSize(QSize(13, 13))
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setToolTip(tooltip)
            btn.setProperty("segment", seg_pos)
            set_widget_semantic_props(btn, role="audio_segment", active=(src_id == "sim"), repolish=False)
            btn.clicked.connect(lambda _checked=False, sid=src_id: self._on_audio_clicked(sid))
            self._audio_group.addButton(btn)
            audio_lay.addWidget(btn)
            self._audio_buttons[src_id] = btn
            setattr(self, attr_name, btn)
        self._audio_buttons["sim"].setChecked(True)
        self.addWidget(audio_wrap)

        # 6. Right-Aligned Live Utility Controls: `灯光开`, `关联器关`, icon-only Clear All
        self._light_btn = QToolButton(self)
        self._light_btn.setObjectName("program_light_control")
        self._light_btn.setCheckable(True)
        self._light_btn.setChecked(True)
        self._light_btn.setMinimumWidth(72)
        self._light_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._light_btn.setIconSize(QSize(14, 14))
        self._light_btn.setToolTip("开关舞台灯光输出")
        self._light_btn.toggled.connect(self._on_light_toggled)
        self._sync_light_btn(True)
        self.addWidget(self._light_btn)

        self._linker_btn = QToolButton(self)
        self._linker_btn.setObjectName("program_linker_control")
        self._linker_btn.setCheckable(True)
        self._linker_btn.setChecked(False)
        self._linker_btn.setMinimumWidth(78)
        self._linker_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._linker_btn.setIcon(load_tabler_icon("link", size=14, color=ink))
        self._linker_btn.setIconSize(QSize(14, 14))
        self._linker_btn.setToolTip("启用/停用通道关联器 · 右键打开关联器面板")
        self._linker_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._linker_btn.customContextMenuRequested.connect(self._on_linker_context)
        self._linker_btn.toggled.connect(self._on_linker_toggled)
        self._sync_linker_btn(False)
        self.addWidget(self._linker_btn)

        self._clear_all_btn = QToolButton(self)
        self._clear_all_btn.setObjectName("workspace_clear_all_btn")
        self._clear_all_btn.setFixedSize(22, 22)
        clear_icon = load_tabler_icon("circle-x", size=16, color=RECORD_RED)
        fallback_clear = load_toolbar_icon("clear_output", size=16)
        self._clear_all_btn.setIcon(clear_icon if not clear_icon.isNull() else fallback_clear)
        self._clear_all_btn.setIconSize(QSize(16, 16))
        self._clear_all_btn.setToolTip("全清空：停止实时效果并立即将所有 DMX 层输出归零")
        self._clear_all_btn.setAccessibleName("全清空输出")
        set_widget_semantic_props(self._clear_all_btn, role="clear_all", repolish=False)
        self._clear_all_btn.clicked.connect(self.clear_all_requested.emit)
        self.addWidget(self._clear_all_btn)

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

    def _on_audio_clicked(self, source_id: str) -> None:
        for sid, btn in self._audio_buttons.items():
            set_widget_semantic_props(btn, active=(sid == source_id))
        self.audio_source_changed.emit(source_id)

    def _sync_light_btn(self, enabled: bool) -> None:
        ink = EDITOR_IVORY["ink"]
        self._light_btn.setText("灯光开" if enabled else "灯光关")
        self._light_btn.setIcon(load_tabler_icon("bulb" if enabled else "bulb-off", size=14, color=ink))
        set_widget_semantic_props(self._light_btn, role="live_toggle", active=enabled)

    def _on_light_toggled(self, checked: bool) -> None:
        self._sync_light_btn(bool(checked))
        self.light_output_toggled.emit(bool(checked))

    def _sync_linker_btn(self, enabled: bool) -> None:
        self._linker_btn.setText("关联器开" if enabled else "关联器关")
        set_widget_semantic_props(self._linker_btn, role="live_toggle", active=enabled)

    def _on_linker_toggled(self, checked: bool) -> None:
        self._sync_linker_btn(bool(checked))
        self.linker_toggled.emit(bool(checked))

    def sync_active_workspace(self, layout_id: str, ui_mode: UiMode) -> None:
        for lid, btn in self._workspace_buttons.items():
            is_active = ui_mode == UiMode.CLASSIC and lid == layout_id
            btn.blockSignals(True)
            btn.setChecked(is_active)
            btn.blockSignals(False)
            set_widget_semantic_props(btn, active=is_active)

        is_minimal = ui_mode == UiMode.MINIMAL
        self._mode_toggle_btn.blockSignals(True)
        self._mode_toggle_btn.setChecked(is_minimal)
        self._mode_toggle_btn.blockSignals(False)
        set_widget_semantic_props(self._mode_toggle_btn, active=is_minimal)

        show_point_layout = layout_id in ("construction", "minimal_studio")
        self._point_layout_action.setVisible(show_point_layout)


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
