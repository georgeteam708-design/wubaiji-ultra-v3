"""UnifiedStudioPanel (`统一效果创作台`) matching v2.0.0 Warm-Ivory Rhine Lab fidelity.

Unifies:
- Top pane: Warm-Ivory Rhine Lab AI studio header (dynamic `IAIRegistry` provider selector,
  `<1.5s` inline micro-sculpt prompt input with `Enter`/`Esc`, offline starter presets
  `涟漪`/`顺序追光`/`螺旋`, lock base pose toggle, and labeled macro sliders `幅度`/`速度`/`相位 / 宽度`).
- Bottom pane (`studioProgrammerSplit`, `[220, 300]`, stretch `[2, 3]`): structured live fixture
  sculpt console (`Full`/`Release`/`Highlight` + `操作台` `RangeFaderWidget` + channel sliders +
  `颜色与摇杆` `ColorWheelWidget`/`XYJoystickWidget` + `轨迹曲线` `BezierCurveEditorWidget`).

Pure PySide6 (ZERO inline QSS, ZERO hardcoded hexes, ZERO hardcoded binary providers, ZERO sibling imports).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.painting import mono_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.card import ChamferCard
from wubaiji.ui.widgets.color_picker import ColorWheelWidget
from wubaiji.ui.widgets.common_chrome import BadgeLabel
from wubaiji.ui.widgets.curve_editor import BezierCurveEditorWidget
from wubaiji.ui.widgets.fader import RangeFaderWidget
from wubaiji.ui.widgets.joystick import XYJoystickWidget

from .viewmodel import (
    STUDIO_MACRO_SPECS,
    STUDIO_STARTERS,
    UNIFIED_STUDIO_INITIAL_SIZES,
    UNIFIED_STUDIO_SPLITTER_OBJECT_NAME,
    UNIFIED_STUDIO_STRETCH_FACTORS,
    UnifiedStudioViewModel,
)

_PROMPT_EXAMPLES: Final[tuple[str, ...]] = (
    "整体后移 0.5 秒并错峰 0.25 秒",
    "加速到 1.5 倍并改用指数淡出",
    "由中心向外青蓝涟漪水波，宽度柔和",
    "沿灯组顺序扫过暖金前锋与冰蓝尾迹",
)

_QUICK_CHANNEL_SPECS: Final[tuple[tuple[str, str], ...]] = (
    ("dimmer", "亮度 Dimmer"),
    ("R", "红 R"),
    ("G", "绿 G"),
    ("B", "蓝 B"),
    ("pump", "水泵 Pump"),
    ("motor_x", "电机 X"),
    ("motor_y", "电机 Y"),
)


class _MicroSculptLineEdit(QLineEdit):
    """Line edit supporting `Enter` preview/commit and `Esc` instant revert."""

    def __init__(self, vm: UnifiedStudioViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setPlaceholderText("描述想生成或微雕的效果（<1.5s）· 回车预览/提交，Esc 还原…")

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._vm.active_micro_sculpt is not None:
            self._vm.revert_micro_sculpt()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._vm.active_micro_sculpt is not None:
                self._vm.commit_micro_sculpt()
            else:
                self._vm.preview_micro_sculpt(self.text())
            event.accept()
            return
        super().keyPressEvent(event)


class UnifiedStudioPanel(QWidget):
    """Minimal Mode `统一效果创作台` honoring `studioProgrammerSplit` [220, 300] / stretch [2, 3]."""

    def __init__(
        self,
        ctx: Any,
        *,
        view_model: UnifiedStudioViewModel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("minimalUnifiedStudio")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._owns_vm = view_model is None
        self._vm = view_model if view_model is not None else UnifiedStudioViewModel(ctx)
        self._syncing = False
        self._macro_sliders: dict[str, QSlider] = {}
        self._macro_readouts: dict[str, QLabel] = {}
        self._param_sliders: dict[str, QSlider] = {}
        self._param_readouts: dict[str, QLabel] = {}
        self._starter_buttons: dict[str, QPushButton] = {}
        self._build_ui()
        self._unsub = self._vm.subscribe(self._sync_ui)
        self._sync_ui()

    @property
    def view_model(self) -> UnifiedStudioViewModel:
        return self._vm

    @property
    def curve_editor(self) -> BezierCurveEditorWidget:
        return self._curve_editor

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        if self._owns_vm:
            self._vm.dispose()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Vertical, self)
        splitter.setObjectName(UNIFIED_STUDIO_SPLITTER_OBJECT_NAME)
        splitter.addWidget(self._build_ai_studio_pane(splitter))
        splitter.addWidget(self._build_live_console_pane(splitter))
        splitter.setSizes(list(UNIFIED_STUDIO_INITIAL_SIZES))
        splitter.setStretchFactor(0, UNIFIED_STUDIO_STRETCH_FACTORS[0])
        splitter.setStretchFactor(1, UNIFIED_STUDIO_STRETCH_FACTORS[1])
        root.addWidget(splitter, 1)

    def _build_ai_studio_pane(self, parent: QWidget) -> QWidget:
        card = ChamferCard(
            "统一效果创作台",
            subtitle="AI 起稿 · <1.5s 选区微雕 · 实时宏控制",
            badge="Rhine Lab",
            accent_color="accent",
            parent=parent,
        )
        body = card.content_layout()

        # Provider + menus + lock base pose row
        top_row = QHBoxLayout()
        top_row.setSpacing(5)
        self._provider_combo = QComboBox(card)
        self._provider_combo.setObjectName("studioProviderSelector")
        self._provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        top_row.addWidget(self._provider_combo, 1)

        examples_btn = QToolButton(card)
        examples_btn.setText("描述示例")
        examples_btn.setMinimumWidth(86)
        examples_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_widget_semantic_props(examples_btn, role="pill", density="compact", repolish=False)
        ex_menu = QMenu(examples_btn)
        for text in _PROMPT_EXAMPLES:
            act = ex_menu.addAction(text)
            act.triggered.connect(lambda _=False, t=text: self._sculpt_input.setText(t))
        examples_btn.setMenu(ex_menu)
        top_row.addWidget(examples_btn)

        starter_btn = QToolButton(card)
        starter_btn.setText("内置起稿")
        starter_btn.setMinimumWidth(86)
        starter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        set_widget_semantic_props(starter_btn, role="pill", density="compact", repolish=False)
        st_menu = QMenu(starter_btn)
        for preset in STUDIO_STARTERS:
            act = st_menu.addAction(f"{preset.name} · {preset.intent[:16]}")
            act.triggered.connect(lambda _=False, n=preset.name: self._vm.apply_starter(n))
        starter_btn.setMenu(st_menu)
        top_row.addWidget(starter_btn)

        self._lock_base_chk = QCheckBox("锁定基底", card)
        self._lock_base_chk.toggled.connect(self._vm.set_lock_base_pose)
        top_row.addWidget(self._lock_base_chk)
        body.addLayout(top_row)

        # Inline <1.5s AI micro-sculpt prompt bar
        ai_bar_host = QWidget(card)
        set_widget_semantic_props(ai_bar_host, role="ai-bar", repolish=False)
        ai_bar = QHBoxLayout(ai_bar_host)
        ai_bar.setContentsMargins(4, 3, 4, 3)
        ai_bar.setSpacing(5)

        self._sculpt_input = _MicroSculptLineEdit(self._vm, ai_bar_host)
        ai_bar.addWidget(self._sculpt_input, 1)

        self._commit_btn = QPushButton("生成 / 应用", ai_bar_host)
        set_widget_semantic_props(self._commit_btn, role="pill", variant="primary", repolish=False)
        self._commit_btn.clicked.connect(self._on_apply_clicked)
        ai_bar.addWidget(self._commit_btn)

        self._revert_btn = QPushButton("还原 (Esc)", ai_bar_host)
        set_widget_semantic_props(self._revert_btn, role="pill", repolish=False)
        self._revert_btn.clicked.connect(self._vm.revert_micro_sculpt)
        ai_bar.addWidget(self._revert_btn)
        body.addWidget(ai_bar_host)

        # Labeled Rhine Lab macro controls (`macro_1..3`)
        macro_host = QWidget(card)
        set_widget_semantic_props(macro_host, role="macro-editor", repolish=False)
        grid = QGridLayout(macro_host)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        for row_idx, (key, title) in enumerate(STUDIO_MACRO_SPECS):
            lbl = QLabel(title, macro_host)
            set_widget_semantic_props(lbl, role="channel-name", repolish=False)
            slider = QSlider(Qt.Orientation.Horizontal, macro_host)
            slider.setRange(0, 1000)
            slider.setValue(round(self._vm.macro_values.get(key, 0.5) * 1000))
            slider.valueChanged.connect(lambda val, k=key: self._on_macro_changed(k, val / 1000.0))

            readout = QLabel(f"{self._vm.macro_values.get(key, 0.5) * 100.0:3.0f}%", macro_host)
            readout.setMinimumWidth(48)
            readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            readout.setFont(mono_font(8, bold=True))
            set_widget_semantic_props(readout, role="readout", repolish=False)

            grid.addWidget(lbl, row_idx, 0)
            grid.addWidget(slider, row_idx, 1)
            grid.addWidget(readout, row_idx, 2)
            self._macro_sliders[key] = slider
            self._macro_readouts[key] = readout
        grid.setColumnStretch(1, 1)
        body.addWidget(macro_host)

        self._status = QLabel("选择灯具或时间线片段即可实时微雕，或点击「内置起稿」立即起稿", card)
        set_widget_semantic_props(self._status, role="status_label", repolish=False)
        body.addWidget(self._status)
        return card

    def _build_live_console_pane(self, parent: QWidget) -> QWidget:
        host = QWidget(parent)
        set_widget_semantic_props(host, role="card", repolish=False)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(6)

        # Header + Programmer quick actions
        hdr = QHBoxLayout()
        hdr.setSpacing(5)
        title = QLabel("Programmer · 临时编辑", host)
        set_widget_semantic_props(title, role="card-title", repolish=False)
        hdr.addWidget(title)

        self._fixture_badge = BadgeLabel("全部灯具", variant="info", parent=host)
        hdr.addWidget(self._fixture_badge)
        hdr.addStretch(1)

        full_btn = QPushButton("Full", host)
        set_widget_semantic_props(full_btn, role="pill", variant="primary", repolish=False)
        full_btn.clicked.connect(self._vm.set_full_live)
        hdr.addWidget(full_btn)

        rel_btn = QPushButton("Release", host)
        set_widget_semantic_props(rel_btn, role="pill", repolish=False)
        rel_btn.clicked.connect(self._vm.release_live)
        hdr.addWidget(rel_btn)

        self._hl_btn = QPushButton("Highlight", host)
        self._hl_btn.setCheckable(True)
        set_widget_semantic_props(self._hl_btn, role="pill", repolish=False)
        self._hl_btn.clicked.connect(self._vm.toggle_highlight)
        hdr.addWidget(self._hl_btn)
        lay.addLayout(hdr)

        tabs = QTabWidget(host)
        set_widget_semantic_props(tabs, role="subtabs", repolish=False)
        tabs.addTab(self._build_console_tab(), "操作台")
        tabs.addTab(self._build_color_joystick_tab(), "颜色与摇杆")
        tabs.addTab(self._build_curve_tab(), "轨迹曲线")
        lay.addWidget(tabs, 1)
        return host

    def _build_console_tab(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        page = QWidget(scroll)
        set_widget_semantic_props(page, role="subpage", repolish=False)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        # Quick starter recipe pills
        starter_row = QHBoxLayout()
        starter_row.setSpacing(4)
        st_lbl = QLabel("起稿配方", page)
        set_widget_semantic_props(st_lbl, role="muted", repolish=False)
        starter_row.addWidget(st_lbl)
        for preset in STUDIO_STARTERS:
            btn = QPushButton(preset.name, page)
            btn.setCheckable(True)
            btn.setToolTip(preset.intent)
            set_widget_semantic_props(btn, role="pill", density="compact", repolish=False)
            btn.clicked.connect(lambda _=False, n=preset.name: self._vm.apply_starter(n))
            starter_row.addWidget(btn)
            self._starter_buttons[preset.name] = btn
        starter_row.addStretch(1)
        lay.addLayout(starter_row)

        # Hero Warm-Ivory dimmer fader
        self._dimmer_fader = RangeFaderWidget("dimmer", "accent_bright", "DIMMER 总亮", parent=page)
        self._dimmer_fader.set_value(float(self._vm.quick_params.get("dimmer", 0)))
        self._dimmer_fader.value_changed.connect(lambda v: self._on_param_changed("dimmer", round(v)))
        lay.addWidget(self._dimmer_fader)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        for row_idx, (code, label) in enumerate(_QUICK_CHANNEL_SPECS):
            lbl = QLabel(label, page)
            set_widget_semantic_props(lbl, role="channel-name", repolish=False)
            slider = QSlider(Qt.Orientation.Horizontal, page)
            slider.setRange(0, 255)
            init_val = self._vm.quick_params.get(code, 0)
            slider.setValue(init_val)
            slider.valueChanged.connect(lambda val, c=code: self._on_param_changed(c, val))

            out = QLabel(f"{init_val:3d}", page)
            out.setMinimumWidth(44)
            out.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            out.setFont(mono_font(8, bold=True))
            set_widget_semantic_props(out, role="readout", repolish=False)

            grid.addWidget(lbl, row_idx, 0)
            grid.addWidget(slider, row_idx, 1)
            grid.addWidget(out, row_idx, 2)
            self._param_sliders[code] = slider
            self._param_readouts[code] = out
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _build_color_joystick_tab(self) -> QWidget:
        page = QWidget(self)
        set_widget_semantic_props(page, role="subpage", repolish=False)
        lay = QHBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        self._color_wheel = ColorWheelWidget(mode="rgb", parent=page)
        self._color_wheel.color_changed.connect(self._on_color_wheel_changed)
        lay.addWidget(self._color_wheel, 1)

        self._joystick = XYJoystickWidget(astrolabe_well=True, parent=page)
        self._joystick.position_changed.connect(self._on_joystick_changed)
        lay.addWidget(self._joystick, 1)
        return page

    def _build_curve_tab(self) -> QWidget:
        page = QWidget(self)
        set_widget_semantic_props(page, role="subpage", repolish=False)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        hint = QLabel("拖动贝塞尔点或手柄实时塑形效果包络（右键删除内点，双击切换手柄）", page)
        set_widget_semantic_props(hint, role="muted", repolish=False)
        lay.addWidget(hint)
        self._curve_editor = BezierCurveEditorWidget(
            self._vm.envelope_curve,
            x_max=1.0,
            y_max=1.0,
            parent=page,
        )
        self._curve_editor.curve_changed.connect(self._on_curve_changed)
        lay.addWidget(self._curve_editor, 1)
        return page

    # ── Signal Handlers & Synchronization ────────────────────────────────────

    def _on_provider_changed(self, index: int) -> None:
        pid = self._provider_combo.itemData(index)
        if isinstance(pid, str) and pid:
            self._vm.select_provider(pid)

    def _on_apply_clicked(self) -> None:
        if self._vm.active_micro_sculpt is not None:
            self._vm.commit_micro_sculpt()
        else:
            self._vm.preview_micro_sculpt(self._sculpt_input.text())

    def _on_macro_changed(self, key: str, value: float) -> None:
        if not self._syncing:
            self._vm.set_macro_value(key, value)

    def _on_param_changed(self, code: str, value: int) -> None:
        if not self._syncing:
            self._vm.set_quick_param(code, value)

    def _on_color_wheel_changed(self, r: int, g: int, b: int, _w: int) -> None:
        if self._syncing:
            return
        self._vm.set_quick_param("R", r)
        self._vm.set_quick_param("G", g)
        self._vm.set_quick_param("B", b)

    def _on_joystick_changed(self, x: float, y: float) -> None:
        if self._syncing:
            return
        self._vm.set_quick_param("motor_x", round(x * 255.0))
        self._vm.set_quick_param("motor_y", round(y * 255.0))

    def _on_curve_changed(self, curve: Any) -> None:
        if not self._syncing:
            self._vm.set_envelope_curve(curve)

    def _sync_ui(self) -> None:
        self._syncing = True
        try:
            self._sync_providers()
            self._sync_macros_and_params()
            has_preview = self._vm.active_micro_sculpt is not None
            self._commit_btn.setText("提交 (Enter)" if has_preview else "生成 / 应用")
            self._revert_btn.setEnabled(has_preview)
            self._lock_base_chk.setChecked(self._vm.lock_base_pose)
            self._hl_btn.setChecked(self._vm.highlight_enabled)
            set_widget_semantic_props(self._hl_btn, active=self._vm.highlight_enabled)

            sel_n = len(self._vm.selected_fixture_ids)
            self._fixture_badge.setText(f"已选 {sel_n} 台" if sel_n else "全部灯具")
            for name, btn in self._starter_buttons.items():
                active = self._vm.active_starter == name
                btn.setChecked(active)
                set_widget_semantic_props(btn, active=active)
            if self._vm.status_text:
                self._status.setText(self._vm.status_text)
            req = self._vm.consume_focus_request()
            if req in ("studio", "post") and self.isVisible():
                self.raise_()
                self._sculpt_input.setFocus()
        finally:
            self._syncing = False

    def _sync_providers(self) -> None:
        providers = self._vm.available_providers()
        current_ids = [self._provider_combo.itemData(i) for i in range(self._provider_combo.count())]
        target_ids = [p.provider_id for p in providers]
        if current_ids != target_ids:
            self._provider_combo.blockSignals(True)
            self._provider_combo.clear()
            for p in providers:
                suffix = "" if p.available else " (离线)"
                self._provider_combo.addItem(f"{p.provider_id}{suffix}", p.provider_id)
            if not providers:
                self._provider_combo.addItem("本地离线起稿引擎", "")
            idx = self._provider_combo.findData(self._vm.selected_provider_id)
            if idx >= 0:
                self._provider_combo.setCurrentIndex(idx)
            self._provider_combo.blockSignals(False)

    def _sync_macros_and_params(self) -> None:
        macros = self._vm.macro_values
        for key, slider in self._macro_sliders.items():
            val = float(macros.get(key, 0.5))
            slider.blockSignals(True)
            slider.setValue(round(val * 1000))
            slider.blockSignals(False)
            self._macro_readouts[key].setText(f"{val * 100.0:3.0f}%")

        params = self._vm.quick_params
        for code, slider in self._param_sliders.items():
            val = int(params.get(code, 0))
            slider.blockSignals(True)
            slider.setValue(val)
            slider.blockSignals(False)
            self._param_readouts[code].setText(f"{val:3d}")

        self._dimmer_fader.set_value(float(params.get("dimmer", 0)))
        self._color_wheel.set_rgbw(params.get("R", 255), params.get("G", 255), params.get("B", 255), 0)
        self._joystick.set_position(params.get("motor_x", 128) / 255.0, params.get("motor_y", 128) / 255.0)
        vm_curve = self._vm.envelope_curve
        if self._curve_editor.curve() != vm_curve:
            self._curve_editor.set_curve(vm_curve, emit_signal=False)


__all__ = ["UnifiedStudioPanel"]
