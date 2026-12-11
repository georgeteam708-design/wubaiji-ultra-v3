"""HydraulicNetworkDialog: multi-hop manifold, pipe loss, check-valve decay & ALC 2.0."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import msgspec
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


def _spec_from_mapping(raw: Mapping[str, Any]) -> HydraulicNetworkSpec:
    ids = tuple(str(x).strip() for x in (raw.get("water_input_ids") or ()) if str(x).strip())
    return HydraulicNetworkSpec(
        water_input_ids=ids,
        pipe_loss=max(0.0, min(0.9, float(raw.get("pipe_loss", 0.0) or 0.0))),
        check_valve_decay=max(0.0, min(10.0, float(raw.get("check_valve_decay", 0.0) or 0.0))),
        alc_enabled=bool(raw.get("alc_enabled", False)),
        alc_target_id=str(raw.get("alc_target_id", "") or "").strip(),
        alc_gain=max(0.0, min(5.0, float(raw.get("alc_gain", 1.0) if raw.get("alc_gain") is not None else 1.0))),
    )


def _spec_to_dict(spec: HydraulicNetworkSpec) -> dict[str, Any]:
    return {
        "water_input_ids": list(spec.water_input_ids),
        "pipe_loss": float(spec.pipe_loss),
        "check_valve_decay": float(spec.check_valve_decay),
        "alc_enabled": bool(spec.alc_enabled),
        "alc_target_id": spec.alc_target_id,
        "alc_gain": float(spec.alc_gain),
    }


def load_hydraulic_spec_from_ctx(ctx: Any) -> HydraulicNetworkSpec:
    """Resolve `HydraulicNetworkSpec` from selected fixture, substore, or first patched hydraulic fixture."""
    session = getattr(ctx, "session", None)
    if session is None or not hasattr(session, "document"):
        return HydraulicNetworkSpec()
    doc = session.document
    sel = getattr(ctx, "selection", None)
    raw_fids = getattr(sel, "fixture_ids", None) if sel is not None else None
    if raw_fids is None and sel is not None and hasattr(sel, "snapshot"):
        raw_fids = getattr(sel.snapshot(), "fixture_ids", ())
    selected_set = {str(fid) for fid in (raw_fids or ())}
    for fx in doc.fixtures:
        if fx.id in selected_set and fx.hydraulic is not None:
            return fx.hydraulic
    raw_extra = doc.substores.spatial_layout_state.extra.get("hydraulic_network")
    if isinstance(raw_extra, Mapping):
        return _spec_from_mapping(raw_extra)
    for fx in doc.fixtures:
        if fx.hydraulic is not None:
            return fx.hydraulic
    return HydraulicNetworkSpec()


def save_hydraulic_spec_to_ctx(ctx: Any, spec: HydraulicNetworkSpec) -> Any:
    """Persist `HydraulicNetworkSpec` into `ctx.session` (spatial substore + selected fixtures)."""
    session = getattr(ctx, "session", None)
    if session is None or not hasattr(session, "replace_document"):
        return None
    doc = session.document
    sel = getattr(ctx, "selection", None)
    raw_fids = getattr(sel, "fixture_ids", None) if sel is not None else None
    if raw_fids is None and sel is not None and hasattr(sel, "snapshot"):
        raw_fids = getattr(sel.snapshot(), "fixture_ids", ())
    selected_set = {str(fid) for fid in (raw_fids or ())}
    updated_fixtures = (
        tuple(msgspec.structs.replace(fx, hydraulic=spec) if fx.id in selected_set else fx for fx in doc.fixtures)
        if selected_set
        else doc.fixtures
    )
    spatial = doc.substores.spatial_layout_state
    extra = dict(spatial.extra)
    extra["hydraulic_network"] = _spec_to_dict(spec)
    new_spatial = msgspec.structs.replace(spatial, extra=extra)
    new_sub = msgspec.structs.replace(doc.substores, spatial_layout_state=new_spatial)
    new_doc = msgspec.structs.replace(doc, fixtures=updated_fixtures, substores=new_sub)
    return session.replace_document(new_doc, label="更新水力管网配置", record_undo=True)


class HydraulicNetworkDialog(QDialog):
    """Editor dialog for `HydraulicNetworkSpec` (manifold / pump / check-valve / ALC 2.0)."""

    def __init__(
        self,
        spec: HydraulicNetworkSpec | None = None,
        parent: QWidget | None = None,
        *,
        ctx: Any = None,
    ) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._spec = spec if spec is not None else load_hydraulic_spec_from_ctx(ctx)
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

    def accept(self) -> None:
        if self._ctx is not None:
            save_hydraulic_spec_to_ctx(self._ctx, self.build_spec())
        super().accept()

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
