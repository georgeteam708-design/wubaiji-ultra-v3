"""Route Animator runner controls: train spawn/speed/length/coupling, switch, mixer & bake."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QListWidget,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.enums import DmxLayerId
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .viewmodel import ROUTE_EASINGS, RouteAnimatorViewModel, RouteRunMode


class RouteRunnerControls(QWidget):
    """Train fleet, coupling, switch routing, mixer layer & bake controls."""

    def __init__(self, vm: RouteAnimatorViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.setObjectName("routeRunnerControls")
        set_widget_semantic_props(self, role="inspector", repolish=False)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Graph & Train Spawner
        top_btns = QHBoxLayout()
        btn_rebuild = QPushButton("重建图", self)
        set_widget_semantic_props(btn_rebuild, role="pill", repolish=False)
        btn_rebuild.clicked.connect(self.vm.auto_build_from_fixtures)
        top_btns.addWidget(btn_rebuild)

        btn_spawn = QPushButton("+ 生成列车", self)
        set_widget_semantic_props(btn_spawn, role="pill", variant="primary", repolish=False)
        btn_spawn.clicked.connect(self.vm.spawn_train)
        top_btns.addWidget(btn_spawn)

        btn_toggle_sw = QPushButton("切换道岔", self)
        set_widget_semantic_props(btn_toggle_sw, role="pill", repolish=False)
        btn_toggle_sw.clicked.connect(lambda: self.vm.toggle_switch(self.vm.selected_node_id))
        top_btns.addWidget(btn_toggle_sw)
        root.addLayout(top_btns)

        # Train list
        self._train_list = QListWidget(self)
        self._train_list.currentRowChanged.connect(self._on_train_selected)
        root.addWidget(self._train_list, 1)

        # Coupling & uncoupling
        couple_btns = QHBoxLayout()
        btn_couple = QPushButton("编组连接", self)
        set_widget_semantic_props(btn_couple, role="pill", repolish=False)
        btn_couple.clicked.connect(self._couple_with_next)
        couple_btns.addWidget(btn_couple)

        btn_uncouple = QPushButton("解编拆分", self)
        set_widget_semantic_props(btn_uncouple, role="pill", repolish=False)
        btn_uncouple.clicked.connect(self._uncouple_selected)
        couple_btns.addWidget(btn_uncouple)

        btn_del = QPushButton("移除列车", self)
        set_widget_semantic_props(btn_del, role="pill", repolish=False)
        btn_del.clicked.connect(lambda: self.vm.remove_train(self.vm.selected_train_id))
        couple_btns.addWidget(btn_del)
        root.addLayout(couple_btns)

        # Train parameters
        param_box = QGroupBox("列车物理与输出路由", self)
        form = QFormLayout(param_box)

        self._speed_spin = QDoubleSpinBox(self)
        self._speed_spin.setRange(1.0, 2000.0)
        self._speed_spin.setValue(120.0)
        self._speed_spin.valueChanged.connect(self._apply_train_cfg)
        form.addRow("速度", self._speed_spin)

        self._cars_spin = QSpinBox(self)
        self._cars_spin.setRange(1, 64)
        self._cars_spin.setValue(3)
        self._cars_spin.valueChanged.connect(self._apply_train_cfg)
        form.addRow("车厢数", self._cars_spin)

        self._spacing_spin = QDoubleSpinBox(self)
        self._spacing_spin.setRange(0.02, 0.95)
        self._spacing_spin.setSingleStep(0.02)
        self._spacing_spin.setValue(0.22)
        self._spacing_spin.valueChanged.connect(self._apply_train_cfg)
        form.addRow("车距", self._spacing_spin)

        self._run_mode = QComboBox(self)
        for m in ("loop", "bounce", "once"):
            self._run_mode.addItem(m, m)
        self._run_mode.currentIndexChanged.connect(self._apply_train_cfg)
        form.addRow("运行模式", self._run_mode)

        self._easing = QComboBox(self)
        for e in ROUTE_EASINGS:
            self._easing.addItem(e, e)
        self._easing.currentIndexChanged.connect(self._apply_train_cfg)
        form.addRow("缓动", self._easing)

        self._layer_combo = QComboBox(self)
        for layer in (DmxLayerId.EFFECT, DmxLayerId.EFFECT_AUTO, DmxLayerId.MATRIX, DmxLayerId.TESTER):
            self._layer_combo.addItem(layer.value, layer)
        self._layer_combo.currentIndexChanged.connect(self._on_layer_changed)
        form.addRow("输出层", self._layer_combo)
        root.addWidget(param_box)

        self._unsub = vm.add_listener(self._sync_trains)
        self._sync_trains()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
        super().closeEvent(event)

    def _sync_trains(self) -> None:
        self._train_list.blockSignals(True)
        self._train_list.clear()
        tids = list(self.vm.trains.keys())
        sel_row = -1
        for idx, tid in enumerate(tids):
            tr = self.vm.trains[tid]
            self._train_list.addItem(f"{tr.name} ({tr.car_count}节 · v={tr.speed:.0f})")
            if tid == self.vm.selected_train_id:
                sel_row = idx
        if sel_row >= 0:
            self._train_list.setCurrentRow(sel_row)
        self._train_list.blockSignals(False)

    def _on_train_selected(self, row: int) -> None:
        tids = list(self.vm.trains.keys())
        if 0 <= row < len(tids):
            self.vm.selected_train_id = tids[row]
            tr = self.vm.trains[self.vm.selected_train_id]
            for w in (self._speed_spin, self._cars_spin, self._spacing_spin, self._run_mode, self._easing):
                w.blockSignals(True)
            self._speed_spin.setValue(tr.speed)
            self._cars_spin.setValue(tr.car_count)
            self._spacing_spin.setValue(tr.car_spacing)
            self._run_mode.setCurrentText(tr.run_mode)
            self._easing.setCurrentText(tr.easing)
            for w in (self._speed_spin, self._cars_spin, self._spacing_spin, self._run_mode, self._easing):
                w.blockSignals(False)

    def _apply_train_cfg(self) -> None:
        if not self.vm.selected_train_id:
            return
        mode_raw = str(self._run_mode.currentData() or "loop")
        mode: RouteRunMode = mode_raw  # type: ignore[assignment]
        self.vm.configure_train(
            self.vm.selected_train_id,
            speed=self._speed_spin.value(),
            car_count=self._cars_spin.value(),
            car_spacing=self._spacing_spin.value(),
            run_mode=mode,
            easing=str(self._easing.currentData() or "Linear"),
        )

    def _couple_with_next(self) -> None:
        tids = list(self.vm.trains.keys())
        if len(tids) < 2:
            return
        leader = self.vm.selected_train_id if self.vm.selected_train_id in tids else tids[0]
        follower = next((t for t in tids if t != leader), "")
        if follower:
            self.vm.couple_trains(leader, follower)

    def _uncouple_selected(self) -> None:
        tr = self.vm.trains.get(self.vm.selected_train_id)
        if tr is not None and tr.car_count >= 2:
            self.vm.uncouple_train(tr.train_id, tr.car_count // 2)

    def _on_layer_changed(self) -> None:
        layer = self._layer_combo.currentData()
        if isinstance(layer, DmxLayerId):
            self.vm.set_output_layer(layer)


__all__ = ["RouteRunnerControls"]
