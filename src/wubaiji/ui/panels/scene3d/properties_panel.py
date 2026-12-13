"""Warm-Ivory `Scene3DPropertiesPanel` (`三维属性`) matching `v2_scene3d_properties.png`.

Structured scrollable Warm-Ivory cards covering:
- Scene / Lighting source / Quality preset / Resolution cap (4096×4096) / Refresh target (120 Hz)
- Render mode (3A 幻想 / 2D 平面 / 原神卡通) + Soft Kuwahara + Look v2 / Hydraulic dialogs
- Y-up placement and Euler controls for selected fixtures, assets and fill lights
"""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import Visual3DMode
from wubaiji.ui.dialogs import Environment3DDialog, HydraulicNetworkDialog
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.card import ChamferCard

from ._stage_move import StageMove
from .viewmodel import LIGHTING_SOURCES, QUALITY_PRESETS, Scene3DTransformView, Scene3DViewModel


class Scene3DPropertiesPanel(QWidget):
    """3D Scene, Lighting, Quality & Object Transform Inspector (`scene3d_properties`)."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_scene3d_properties")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._ctx = ctx
        self._vm = Scene3DViewModel(ctx)
        self.destroyed.connect(self._vm.close)
        self._syncing = False
        self._pose: Scene3DTransformView | None = None
        self._displayed: tuple[float, ...] = ()
        self._before_move: tuple[float, ...] = ()
        self._move = StageMove(self, getattr(ctx, "render3d", None), self._preview_move, self._finish_move)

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

        root.addWidget(self._build_transform_card(content))
        root.addWidget(self._build_lighting_card(content))
        root.addWidget(self._build_quality_card(content))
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
        card = ChamferCard(
            "画质与性能", subtitle="预设、尺寸上限与刷新目标", accent_color="muted_selected", parent=parent
        )
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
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
        card = ChamferCard(accent_color="accent", parent=parent)
        # The in-stage bottom shelf is shorter than a conventional inspector.
        actions = QHBoxLayout()
        title = QLabel("位置与角度", card)
        set_widget_semantic_props(title, role="card-title", repolish=False)
        actions.addWidget(title, 1)
        card.content_layout().addLayout(actions)
        self._target_label = QLabel(card)
        self._target_label.setTextFormat(Qt.TextFormat.PlainText)
        self._target_label.setWordWrap(True)
        set_widget_semantic_props(self._target_label, role="panel-subtitle", repolish=False)
        card.content_layout().addWidget(self._target_label)

        self._positions = tuple(self._spin(card, axis, angle=False) for axis in "XYZ")
        self._angles = tuple(self._spin(card, axis, angle=True) for axis in "XYZ")
        self._fields = (*self._positions, *self._angles)
        grid = QGridLayout()
        grid.setSpacing(4)
        for column, caption in enumerate(("轴", "位置 · 米", "旋转 · 度")):
            grid.addWidget(QLabel(caption, card), 0, column)
        for row, axis in enumerate(("X", "Y 高度", "Z"), 1):
            grid.addWidget(QLabel(axis, card), row, 0)
            grid.addWidget(self._positions[row - 1], row, 1)
            grid.addWidget(self._angles[row - 1], row, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        card.content_layout().addLayout(grid)
        self._move_btn = QPushButton("舞台移动", card)
        self._move_btn.setObjectName("sceneTransformMove")
        self._move_btn.setCheckable(True)
        self._move_btn.setToolTip("在舞台点选目标位置或拖动。Shift 上下调整高度，Ctrl 左右调整朝向。")
        set_widget_semantic_props(self._move_btn, role="pill", repolish=False)
        self._move_btn.toggled.connect(self._toggle_move)
        actions.addWidget(self._move_btn)
        self._apply_xf_btn = QPushButton("应用变换", card)
        self._apply_xf_btn.setObjectName("sceneTransformApply")
        set_widget_semantic_props(self._apply_xf_btn, role="pill", variant="primary", repolish=False)
        self._apply_xf_btn.clicked.connect(self._apply_transform)
        actions.addWidget(self._apply_xf_btn)
        return card

    @staticmethod
    def _spin(parent: QWidget, axis: str, *, angle: bool) -> QDoubleSpinBox:
        spin = QDoubleSpinBox(parent)
        spin.setObjectName(("sceneRotation" if angle else "scenePosition") + axis)
        spin.setAccessibleName(f"{axis} 轴旋转角度" if angle else "Y 高度" if axis == "Y" else f"{axis} 坐标")
        spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        spin.setMinimumWidth(94)
        spin.setRange(-1e6, 1e6)
        spin.setDecimals(3)
        spin.setSingleStep(1 if angle else 0.1)
        spin.setSuffix("°" if angle else " m")
        spin.setKeyboardTracking(False)
        return spin

    def _values(self) -> tuple[float, ...]:
        return tuple(spin.value() for spin in self._fields)

    def _apply_transform(self) -> None:
        pose = self._pose
        if pose is None or pose.locked or self._move.active:
            return
        # A rounded readout must never quantize untouched axes or discard an imported orientation.
        original = (pose.x_m, pose.y_m, pose.z_m, *(pose.rotation_deg or (0, 0, 0)))
        x, y, z, rx, ry, rz = (
            raw if value == displayed else value
            for value, displayed, raw in zip(self._values(), self._displayed, original, strict=True)
        )
        try:
            rotation = (rx, ry, rz) if pose.rotation_deg is not None else None
            self._vm.update_selected_transform(x, y, z, rotation_deg=rotation)
        except ValueError as exc:
            self._target_label.setText(str(exc))

    def _surface(self) -> QWidget | None:
        viewport = getattr(self.window(), "dx12_viewport", None)
        surface = getattr(viewport, "surface", None)
        if isinstance(surface, QWidget):
            return surface
        return self.window().findChild(QWidget, "dx12_native_hwnd_surface")

    def _toggle_move(self, enabled: bool) -> None:
        if not enabled:
            self._move.stop()
            return
        surface = self._surface()
        pose = self._pose
        if not surface or not surface.isVisible() or pose is None or pose.locked:
            self._move_btn.setChecked(False)
            self._target_label.setText("请先显示三维舞台并选择可编辑的对象。")
            return
        # An expanded tool shelf covers the viewport. Let the shelf finish resizing
        # the surface before installing a filter whose projection depends on its size.
        shelf = self.window().findChild(QWidget, "worldToolSheet")
        if shelf is not None and shelf.isAncestorOf(self):
            expand = shelf.findChild(QAbstractButton, "worldSheetExpand")
            if expand is not None and expand.isChecked():
                expand.click()
        self._before_move = self._values()
        x, y, z, _, yaw, _ = self._before_move
        self._move.begin(surface, (x, y, z), yaw if pose.rotation_deg is not None else None)
        for widget in (*self._fields, self._apply_xf_btn):
            widget.setEnabled(False)
        self._move_btn.setText("取消移动")
        angle = " · Ctrl 转向" if pose.rotation_deg is not None else ""
        self._target_label.setText(f"舞台点选或拖动 · Shift 升降{angle} · 右键取消")

    def _preview_move(self, point: tuple[float, float, float], yaw: float | None) -> None:
        for spin, value in zip(self._positions, point, strict=True):
            spin.setValue(value)
        if yaw is not None:
            self._angles[1].setValue(yaw)

    def _finish_move(self, commit: bool, message: str) -> None:
        with QSignalBlocker(self._move_btn):
            self._move_btn.setChecked(False)
        self._move_btn.setText("舞台移动")
        if not commit:
            for spin, value in zip(self._fields, self._before_move, strict=True):
                spin.setValue(value)
        self._describe_target()
        if commit:
            self._apply_transform()
        elif message:
            self._target_label.setText(message)

    def _describe_target(self) -> None:
        pose = self._pose
        editable = pose is not None and not pose.locked
        for spin in self._positions:
            spin.setEnabled(editable)
        for spin in self._angles:
            spin.setEnabled(editable and pose is not None and pose.rotation_deg is not None)
        self._apply_xf_btn.setEnabled(editable)
        self._move_btn.setEnabled(editable)
        if pose is None:
            self._target_label.setText("在「对象」中选择设备、场景模型或补光点。")
            return
        suffix = f" · U{pose.universe}.{pose.start_channel:03d}" if pose.kind == "fixture" else ""
        if pose.locked:
            suffix += " · 含锁定对象"
        elif pose.rotation_deg is None:
            suffix += " · 补光点仅可移动"
        if pose.count > 1:
            suffix += f" · {pose.count} 项按首项差值调整"
        self._target_label.setText(pose.fixture_name + suffix)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        self._move_btn.setVisible(self._surface() is not None)
        super().showEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._move.stop()
        super().hideEvent(event)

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

            self._move.stop()
            self._pose = xf = self._vm.active_transform()
            self._describe_target()
            position = (xf.x_m, xf.y_m, xf.z_m) if xf else (0, 0, 0)
            rotation = xf.rotation_deg if xf and xf.rotation_deg is not None else (0, 0, 0)
            for spin, value in zip(self._fields, position + rotation, strict=True):
                spin.setValue(value)
            self._displayed = self._values()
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
