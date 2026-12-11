"""Warm-Ivory `Scene3DPropertiesPanel` (`三维属性`) matching `v2_scene3d_properties.png`.

Structured scrollable Warm-Ivory cards covering:
- Scene / Lighting source / Quality preset / Resolution cap (4096×4096) / Refresh target (120 Hz)
- Render mode (3A 幻想 / 2D 平面 / 原神卡通) + Soft Kuwahara + Look v2 / Hydraulic dialogs
- Selected object RH Y-up XYZ transform with semantic colored X/Y/Z axis chips
"""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import Visual3DMode
from wubaiji.ui.dialogs import Environment3DDialog, HydraulicNetworkDialog
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.card import ChamferCard
from wubaiji.ui.widgets.common_chrome import BadgeLabel

from .viewmodel import LIGHTING_SOURCES, QUALITY_PRESETS, Scene3DViewModel


class Scene3DPropertiesPanel(QWidget):
    """3D Scene, Lighting, Quality & Object Transform Inspector (`scene3d_properties`)."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_scene3d_properties")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._ctx = ctx
        self._vm = Scene3DViewModel(ctx)
        self._syncing = False

        self._build_ui()
        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> Scene3DViewModel:
        return self._vm

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(4)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget(scroll)
        set_widget_semantic_props(content, role="panel", repolish=False)
        root = QVBoxLayout(content)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(8)

        # Header row ("场景" + active target badge matching v2_scene3d_properties.png)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = QLabel("场景", content)
        set_widget_semantic_props(title, role="card-title", repolish=False)
        head.addWidget(title)
        head.addStretch(1)
        self._active_badge = BadgeLabel("场景 / 画质", variant="info", parent=content)
        head.addWidget(self._active_badge)
        root.addLayout(head)

        root.addWidget(self._build_lighting_card(content))
        root.addWidget(self._build_quality_card(content))
        root.addWidget(self._build_transform_card(content))
        root.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

    def _build_lighting_card(self, parent: QWidget) -> ChamferCard:
        card = ChamferCard("灯光与视觉", subtitle="照明来源与渲染风格", accent_color="rhine_amber", parent=parent)
        form = QFormLayout()
        form.setContentsMargins(0, 2, 0, 2)
        form.setSpacing(6)

        self._lighting_combo = QComboBox(card)
        for key, label in LIGHTING_SOURCES:
            self._lighting_combo.addItem(label, key)
        self._lighting_combo.currentIndexChanged.connect(self._on_env_changed)
        form.addRow("照明来源", self._lighting_combo)

        self._mode_combo = QComboBox(card)
        self._mode_combo.addItem("3A 幻想 (Mode 0)", Visual3DMode.FANTASY_AAA)
        self._mode_combo.addItem("2D 平面 (Mode 1)", Visual3DMode.STYLIZED_2D_GRAPHIC)
        self._mode_combo.addItem("原神卡通 (Mode 2)", Visual3DMode.ANIME_GENSHIN)
        self._mode_combo.currentIndexChanged.connect(self._on_visual_changed)
        form.addRow("渲染风格", self._mode_combo)

        self._kuw_chk = QCheckBox("绘本笔触 (Soft Kuwahara)", card)
        self._kuw_chk.toggled.connect(self._on_visual_changed)
        form.addRow("", self._kuw_chk)

        card.content_layout().addLayout(form)
        return card

    def _build_quality_card(self, parent: QWidget) -> ChamferCard:
        card = ChamferCard("画质与性能", subtitle="预设、尺寸上限与刷新目标", accent_color="rhine_code", parent=parent)
        form = QFormLayout()
        form.setContentsMargins(0, 2, 0, 2)
        form.setSpacing(6)

        self._preset_combo = QComboBox(card)
        for key, label in QUALITY_PRESETS:
            self._preset_combo.addItem(label, key)
        self._preset_combo.currentIndexChanged.connect(self._on_env_changed)
        form.addRow("预设", self._preset_combo)

        dim_row = QHBoxLayout()
        dim_row.setSpacing(6)
        self._max_w_spin = QSpinBox(card)
        self._max_w_spin.setRange(640, 8192)
        self._max_w_spin.setPrefix("宽 ")
        self._max_w_spin.setValue(4096)
        self._max_w_spin.valueChanged.connect(self._on_env_changed)
        dim_row.addWidget(self._max_w_spin)

        self._max_h_spin = QSpinBox(card)
        self._max_h_spin.setRange(360, 8192)
        self._max_h_spin.setPrefix("高 ")
        self._max_h_spin.setValue(4096)
        self._max_h_spin.valueChanged.connect(self._on_env_changed)
        dim_row.addWidget(self._max_h_spin)
        form.addRow("尺寸上限 (px)", dim_row)

        self._hz_spin = QSpinBox(card)
        self._hz_spin.setRange(24, 240)
        self._hz_spin.setSuffix(" Hz")
        self._hz_spin.setValue(120)
        self._hz_spin.valueChanged.connect(self._on_env_changed)
        form.addRow("刷新目标 (Hz)", self._hz_spin)

        card.content_layout().addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        upscale_btn = QPushButton("超分与补帧…", card)
        set_widget_semantic_props(upscale_btn, role="pill", repolish=False)
        upscale_btn.clicked.connect(self._open_env_dialog)
        btn_row.addWidget(upscale_btn, 1)

        hyd_btn = QPushButton("水力与 ALC 2.0…", card)
        set_widget_semantic_props(hyd_btn, role="pill", repolish=False)
        hyd_btn.clicked.connect(self._open_hydraulic_dialog)
        btn_row.addWidget(hyd_btn, 1)
        card.content_layout().addLayout(btn_row)
        return card

    def _build_transform_card(self, parent: QWidget) -> ChamferCard:
        card = ChamferCard("对象变换", subtitle="RH Y-up 坐标 (米)", accent_color="accent", parent=parent)
        self._target_label = QLabel("当前选中：场景环境（选中舞台设备可编辑坐标）", card)
        self._target_label.setWordWrap(True)
        set_widget_semantic_props(self._target_label, role="panel-subtitle", repolish=False)
        card.content_layout().addWidget(self._target_label)

        self._x_spin = self._make_coord_spin(card)
        self._y_spin = self._make_coord_spin(card)
        self._z_spin = self._make_coord_spin(card)

        for axis_key, axis_label, spin in (
            ("x", "X", self._x_spin),
            ("y", "Y", self._y_spin),
            ("z", "Z", self._z_spin),
        ):
            row = QHBoxLayout()
            row.setSpacing(6)
            chip = QToolButton(card)
            chip.setText(axis_label)
            chip.setEnabled(False)
            set_widget_semantic_props(chip, role="axis_chip", repolish=False)
            chip.setProperty("axis", axis_key)
            row.addWidget(chip)
            row.addWidget(spin, 1)
            card.content_layout().addLayout(row)

        self._apply_xf_btn = QPushButton("应用坐标", card)
        set_widget_semantic_props(self._apply_xf_btn, role="pill", variant="primary", repolish=False)
        self._apply_xf_btn.clicked.connect(self._apply_transform)
        card.content_layout().addWidget(self._apply_xf_btn, 0, Qt.AlignmentFlag.AlignRight)
        return card

    @staticmethod
    def _make_coord_spin(parent: QWidget) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(parent)
        spin.setRange(-1000.0, 1000.0)
        spin.setDecimals(3)
        spin.setSingleStep(0.1)
        spin.setSuffix(" m")
        return spin

    def _apply_transform(self) -> None:
        self._vm.update_selected_transform(
            self._x_spin.value(),
            self._y_spin.value(),
            self._z_spin.value(),
        )

    def _on_env_changed(self) -> None:
        if self._syncing:
            return
        self._vm.update_environment_settings(
            lighting_source=str(self._lighting_combo.currentData() or "legacy_compat"),
            quality_preset=str(self._preset_combo.currentData() or "manual"),
            max_width_px=self._max_w_spin.value(),
            max_height_px=self._max_h_spin.value(),
            refresh_hz=self._hz_spin.value(),
        )

    def _on_visual_changed(self) -> None:
        if self._syncing:
            return
        mode = self._mode_combo.currentData()
        if isinstance(mode, Visual3DMode):
            self._vm.set_visual_mode(mode, soft_kuwahara=self._kuw_chk.isChecked())

    def _open_env_dialog(self) -> None:
        vp = getattr(self.window(), "dx12_viewport", None)
        Environment3DDialog(self._ctx, parent=self, viewport=vp).exec()

    def _open_hydraulic_dialog(self) -> None:
        HydraulicNetworkDialog(parent=self, ctx=self._ctx).exec()

    def _refresh(self) -> None:
        self._syncing = True
        try:
            env = self._vm.environment_settings()
            self._set_combo_data(self._lighting_combo, env.lighting_source)
            self._set_combo_data(self._preset_combo, env.quality_preset)
            self._max_w_spin.setValue(env.max_width_px)
            self._max_h_spin.setValue(env.max_height_px)
            self._hz_spin.setValue(env.refresh_hz)
            self._set_combo_data(self._mode_combo, env.visual_mode)
            self._kuw_chk.setChecked(env.soft_kuwahara)

            xf = self._vm.active_transform()
            has_sel = xf is not None
            self._x_spin.setEnabled(has_sel)
            self._y_spin.setEnabled(has_sel)
            self._z_spin.setEnabled(has_sel)
            self._apply_xf_btn.setEnabled(has_sel)
            if xf is not None:
                self._active_badge.setText(f"{xf.fixture_name}")
                self._target_label.setText(f"{xf.fixture_name} (U{xf.universe}.{xf.start_channel})")
                self._x_spin.setValue(xf.x_m)
                self._y_spin.setValue(xf.y_m)
                self._z_spin.setValue(xf.z_m)
            else:
                self._active_badge.setText("场景 / 画质")
                self._target_label.setText("当前选中：场景环境（选中舞台设备可编辑坐标）")
        finally:
            self._syncing = False

    @staticmethod
    def _set_combo_data(combo: QComboBox, data: Any) -> None:
        idx = combo.findData(data)
        if idx >= 0 and idx != combo.currentIndex():
            combo.setCurrentIndex(idx)

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        self._vm.close()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = ["Scene3DPropertiesPanel"]
