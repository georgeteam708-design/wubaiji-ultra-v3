"""Node inspector & live transfer curve preview for Modifier Studio."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.effects import ClipPostProgram, CurveMapping
from wubaiji.domain.enums import PROGRAM_CHANNEL_CODES
from wubaiji.ui.widgets import BezierCurveEditorWidget, ChamferCard

from .viewmodel import ModifierNodeState


class ModifierNodeInspector(QWidget):
    """Thin view inspecting the selected node, target channel, live transfer curve, and presets."""

    target_channel_changed = Signal(str)
    param_changed = Signal(str, str, object)  # node_id, key, value
    preset_saved = Signal(str)
    preset_loaded = Signal(str)
    apply_clip_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "node-inspector")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # Target channel + Preset bar
        cfg_card = ChamferCard("输出通道与预设", badge="POST", accent_color="accent", parent=self)
        cfg_body = cfg_card.content_layout()

        ch_row = QHBoxLayout()
        ch_row.addWidget(QLabel("目标通道", cfg_card))
        self._channel_combo = QComboBox(cfg_card)
        for code in PROGRAM_CHANNEL_CODES:
            self._channel_combo.addItem(code)
        self._channel_combo.currentTextChanged.connect(self.target_channel_changed.emit)
        ch_row.addWidget(self._channel_combo, 1)

        apply_btn = QPushButton("应用到选中 Clip", cfg_card)
        apply_btn.setProperty("role", "pill")
        apply_btn.setProperty("variant", "primary")
        apply_btn.clicked.connect(self.apply_clip_requested.emit)
        ch_row.addWidget(apply_btn)
        cfg_body.addLayout(ch_row)

        preset_row = QHBoxLayout()
        self._preset_combo = QComboBox(cfg_card)
        preset_row.addWidget(self._preset_combo, 1)
        load_btn = QPushButton("载入", cfg_card)
        load_btn.setProperty("role", "pill")
        load_btn.clicked.connect(
            lambda: (
                self.preset_loaded.emit(self._preset_combo.currentText()) if self._preset_combo.currentText() else None
            )
        )
        preset_row.addWidget(load_btn)

        self._preset_name = QLineEdit(cfg_card)
        self._preset_name.setPlaceholderText("新预设名...")
        preset_row.addWidget(self._preset_name, 1)
        save_btn = QPushButton("存预设", cfg_card)
        save_btn.setProperty("role", "pill")
        save_btn.clicked.connect(self._on_save_preset)
        preset_row.addWidget(save_btn)
        cfg_body.addLayout(preset_row)
        root.addWidget(cfg_card)

        # Selected node parameters
        self._node_card = ChamferCard("节点参数", accent_color="rhine_teal", parent=self)
        self._param_form = QFormLayout()
        self._param_form.setContentsMargins(0, 0, 0, 0)
        self._param_form.setSpacing(4)
        self._node_card.content_layout().addLayout(self._param_form)
        root.addWidget(self._node_card)

        # Live transfer curve preview
        self._curve_preview = BezierCurveEditorWidget(x_max=1.0, y_max=1.0, parent=self)
        root.addWidget(self._curve_preview, 1)

        self._compiled_label = QLabel("", self)
        self._compiled_label.setProperty("role", "status")
        self._compiled_label.setWordWrap(True)
        root.addWidget(self._compiled_label)

    def _on_save_preset(self) -> None:
        name = self._preset_name.text().strip()
        if name:
            self.preset_saved.emit(name)
            self._preset_name.clear()

    def set_state(
        self,
        *,
        target_channel: str,
        node: ModifierNodeState | None,
        curve: CurveMapping,
        compiled: ClipPostProgram,
        preset_names: tuple[str, ...],
    ) -> None:
        self._channel_combo.blockSignals(True)
        self._channel_combo.setCurrentText(target_channel)
        self._channel_combo.blockSignals(False)

        prev_preset = self._preset_combo.currentText()
        self._preset_combo.blockSignals(True)
        self._preset_combo.clear()
        for pn in preset_names:
            self._preset_combo.addItem(pn)
        if prev_preset in preset_names:
            self._preset_combo.setCurrentText(prev_preset)
        self._preset_combo.blockSignals(False)

        while self._param_form.rowCount():
            self._param_form.removeRow(0)

        if node is None:
            self._node_card.set_title("节点参数", "请从左侧添加或选中信号节点")
        else:
            self._node_card.set_title(node.title, f"{node.domain} · {node.kind}")
            for key, val in node.params.items():
                self._add_param_row(node.node_id, key, val)

        self._curve_preview.set_domain(1.0, 1.0)
        self._curve_preview.set_curve(curve, emit_signal=False)
        expr = compiled.outputs.get(target_channel, "")
        self._compiled_label.setText(f"ClipPostProgram[{target_channel}] ({len(compiled.signal_chain)} steps): {expr}")

    def _add_param_row(self, node_id: str, key: str, val: Any) -> None:
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            is_int = isinstance(val, int)
            spin = QDoubleSpinBox(self._node_card)
            spin.setRange(-1000.0, 5000.0)
            spin.setSingleStep(1.0 if is_int else 0.05)
            spin.setDecimals(0 if is_int else 2)
            spin.setValue(float(val))
            spin.valueChanged.connect(
                lambda v, nid=node_id, k=key, use_int=is_int: self.param_changed.emit(
                    nid, k, round(v) if use_int else float(v)
                )
            )
            self._param_form.addRow(key, spin)
        else:
            edit = QLineEdit(str(val), self._node_card)
            edit.editingFinished.connect(lambda e=edit, nid=node_id, k=key: self.param_changed.emit(nid, k, e.text()))
            self._param_form.addRow(key, edit)
