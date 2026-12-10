"""HydraulicNetworkDialog: multi-hop manifold, pipe loss, check-valve decay & ALC 2.0."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.fixtures import HydraulicNetworkSpec


class HydraulicNetworkDialog(QDialog):
    """Editor dialog for `HydraulicNetworkSpec` (manifold / pump / check-valve / ALC 2.0)."""

    def __init__(self, spec: HydraulicNetworkSpec | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._spec = spec if spec is not None else HydraulicNetworkSpec()
        self.setObjectName("hydraulic_network_dialog")
        self.setWindowTitle("水力管网与 ALC 2.0 追踪配置")
        self.setMinimumWidth(420)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        form = QFormLayout()

        self._inputs_edit = QLineEdit(", ".join(self._spec.water_input_ids), self)
        self._inputs_edit.setPlaceholderText("逗号分隔上游供水设备 ID")
        form.addRow("供水源设备 ID:", self._inputs_edit)

        self._pipe_loss = QDoubleSpinBox(self)
        self._pipe_loss.setRange(0.0, 0.9)
        self._pipe_loss.setSingleStep(0.05)
        self._pipe_loss.setValue(self._spec.pipe_loss)
        form.addRow("管路沿程水头损失 [0..0.9]:", self._pipe_loss)

        self._decay = QDoubleSpinBox(self)
        self._decay.setRange(0.0, 10.0)
        self._decay.setSingleStep(0.1)
        self._decay.setValue(self._spec.check_valve_decay)
        form.addRow("止回阀泄压衰减 (0=瞬时):", self._decay)

        self._alc_chk = QCheckBox("启用 Live ALC 2.0 水柱顶点灯跟踪", self)
        self._alc_chk.setChecked(self._spec.alc_enabled)
        form.addRow(self._alc_chk)

        self._alc_target = QLineEdit(self._spec.alc_target_id, self)
        form.addRow("ALC 目标灯具 ID:", self._alc_target)

        self._alc_gain = QDoubleSpinBox(self)
        self._alc_gain.setRange(0.0, 5.0)
        self._alc_gain.setSingleStep(0.1)
        self._alc_gain.setValue(self._spec.alc_gain)
        form.addRow("ALC 跟踪增益:", self._alc_gain)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def build_spec(self) -> HydraulicNetworkSpec:
        ids = tuple(part.strip() for part in self._inputs_edit.text().split(",") if part.strip())
        return HydraulicNetworkSpec(
            water_input_ids=ids,
            pipe_loss=self._pipe_loss.value(),
            check_valve_decay=self._decay.value(),
            alc_enabled=self._alc_chk.isChecked(),
            alc_target_id=self._alc_target.text().strip(),
            alc_gain=self._alc_gain.value(),
        )
