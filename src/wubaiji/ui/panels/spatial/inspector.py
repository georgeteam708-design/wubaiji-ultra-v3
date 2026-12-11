"""Collapsible Boat Oarsmen inspector drawer (hidden by default for >=92% stage ratio)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .viewmodel import (
    FORMATION_GENERATORS,
    INVERSION_MODES,
    QUALITY_PRESETS,
    TRANSITION_STYLES,
    FormationKind,
    InversionMode,
    SpatialChoreographyViewModel,
    TransitionStyle,
)


class SpatialInspector(QWidget):
    """Compact floating/collapsible inspector for the 9 formations, dynamics, rail, and bake."""

    def __init__(self, vm: SpatialChoreographyViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.setObjectName("spatialInspector")
        set_widget_semantic_props(self, role="inspector", repolish=False)
        self.setFixedWidth(260)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        form = QFormLayout()

        self._formation_combo = QComboBox(self)
        for name in FORMATION_GENERATORS:
            self._formation_combo.addItem(name, name)
        self._formation_combo.setCurrentText(vm.formation_kind)
        self._formation_combo.currentTextChanged.connect(self._on_formation)
        form.addRow("队形", self._formation_combo)

        self._inversion_combo = QComboBox(self)
        for name in INVERSION_MODES:
            self._inversion_combo.addItem(name, name)
        self._inversion_combo.setCurrentText(str(vm.inversion_mode))
        self._inversion_combo.currentTextChanged.connect(self._on_inversion)
        form.addRow("组内反转", self._inversion_combo)

        self._quality_combo = QComboBox(self)
        for name in QUALITY_PRESETS:
            self._quality_combo.addItem(name, name)
        self._quality_combo.setCurrentText(vm.quality_preset)
        self._quality_combo.currentTextChanged.connect(self._on_quality)
        form.addRow("质感预设", self._quality_combo)

        self._transition_combo = QComboBox(self)
        for name in TRANSITION_STYLES:
            self._transition_combo.addItem(name, name)
        self._transition_combo.setCurrentText(str(vm.transition_style))
        self._transition_combo.currentTextChanged.connect(self._on_transition)
        form.addRow("过渡风格", self._transition_combo)

        self._radius_spin = QDoubleSpinBox(self)
        self._radius_spin.setRange(0.2, 80.0)
        self._radius_spin.setValue(vm.radius_m)
        self._radius_spin.valueChanged.connect(lambda v: self.vm.apply_formation(radius_m=float(v)))
        form.addRow("半径 (m)", self._radius_spin)

        self._f_spin = QDoubleSpinBox(self)
        self._f_spin.setRange(0.1, 20.0)
        self._f_spin.setValue(vm.spring_f)
        self._zeta_spin = QDoubleSpinBox(self)
        self._zeta_spin.setRange(0.1, 5.0)
        self._zeta_spin.setValue(vm.spring_zeta)
        self._r_spin = QDoubleSpinBox(self)
        self._r_spin.setRange(-2.0, 2.0)
        self._r_spin.setValue(vm.spring_r)
        for spin in (self._f_spin, self._zeta_spin, self._r_spin):
            spin.valueChanged.connect(self._on_dynamics_changed)
        form.addRow("弹簧频率 f", self._f_spin)
        form.addRow("阻尼 zeta", self._zeta_spin)
        form.addRow("响应 r", self._r_spin)

        self._live_chk = QCheckBox("实时推送 3D 位姿", self)
        self._live_chk.setChecked(vm.live_push_enabled)
        self._live_chk.toggled.connect(lambda c: setattr(self.vm, "live_push_enabled", bool(c)))
        form.addRow(self._live_chk)

        root.addLayout(form)

        btn_apply = QPushButton("应用队形", self)
        set_widget_semantic_props(btn_apply, role="pill", variant="primary", repolish=False)
        btn_apply.clicked.connect(lambda _checked=False: self.vm.apply_formation())
        root.addWidget(btn_apply)

        btn_bake = QPushButton("烘焙到时间线", self)
        set_widget_semantic_props(btn_bake, role="pill", repolish=False)
        btn_bake.clicked.connect(lambda _checked=False: self.vm.bake_to_timeline())
        root.addWidget(btn_bake)
        root.addStretch(1)

    def _on_formation(self, name: str) -> None:
        kind: FormationKind = name  # type: ignore[assignment]
        self.vm.apply_formation(kind=kind)

    def _on_inversion(self, name: str) -> None:
        mode: InversionMode = name  # type: ignore[assignment]
        self.vm.apply_formation(inversion=mode)

    def _on_quality(self, name: str) -> None:
        cfg = self.vm.set_quality_preset(name)
        self._f_spin.blockSignals(True)
        self._zeta_spin.blockSignals(True)
        self._r_spin.blockSignals(True)
        self._f_spin.setValue(cfg["f"])
        self._zeta_spin.setValue(cfg["zeta"])
        self._r_spin.setValue(cfg["r"])
        self._f_spin.blockSignals(False)
        self._zeta_spin.blockSignals(False)
        self._r_spin.blockSignals(False)

    def _on_transition(self, name: str) -> None:
        style: TransitionStyle = name  # type: ignore[assignment]
        self.vm.transition_style = style

    def _on_dynamics_changed(self) -> None:
        self.vm.set_dynamics_params(
            f=self._f_spin.value(),
            zeta=self._zeta_spin.value(),
            r=self._r_spin.value(),
        )


__all__ = ["SpatialInspector"]
