"""Parameter envelope sub-page composing `EnvelopeEditorWidget` and channel binding controls."""

from __future__ import annotations

import uuid

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.effects import CurveMapping, CurvePoint, ParameterEnvelope
from wubaiji.ui.widgets import EnvelopeEditorWidget

from .viewmodel import EnvelopeBinding


class EnvelopePage(QWidget):
    """Thin view for creating periodic parameter envelopes and binding them to channels."""

    envelope_saved = Signal(object, float)  # ParameterEnvelope, duration_s
    bind_requested = Signal(str, str)  # channel_code, envelope_id
    unbind_requested = Signal(str)  # channel_code

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "subpage")

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(4)
        self._name_edit = QLineEdit(self)
        self._name_edit.setPlaceholderText("包络名称...")
        top.addWidget(self._name_edit, 1)

        self._env_combo = QComboBox(self)
        top.addWidget(self._env_combo, 1)

        save_btn = QPushButton("保存包络", self)
        save_btn.setProperty("role", "pill")
        save_btn.clicked.connect(self._on_save)
        top.addWidget(save_btn)
        root.addLayout(top)

        self._editor = EnvelopeEditorWidget(parent=self)
        root.addWidget(self._editor, 1)

        bind_row = QHBoxLayout()
        bind_row.setSpacing(4)
        bind_row.addWidget(QLabel("绑定通道", self))
        self._channel_combo = QComboBox(self)
        bind_row.addWidget(self._channel_combo, 1)

        bind_btn = QPushButton("绑定", self)
        bind_btn.setProperty("role", "pill")
        bind_btn.setProperty("variant", "primary")
        bind_btn.clicked.connect(self._on_bind)
        bind_row.addWidget(bind_btn)

        unbind_btn = QPushButton("解绑", self)
        unbind_btn.setProperty("role", "pill")
        unbind_btn.clicked.connect(self._on_unbind)
        bind_row.addWidget(unbind_btn)
        root.addLayout(bind_row)

        self._bindings_label = QLabel("无活动包络绑定", self)
        self._bindings_label.setProperty("role", "status")
        root.addWidget(self._bindings_label)

        self._env_combo.currentIndexChanged.connect(self._on_select_env)
        self._cached_envs: dict[str, tuple[ParameterEnvelope, float]] = {}

    def set_data(
        self,
        envelopes: tuple[tuple[ParameterEnvelope, float], ...],
        bindings: tuple[EnvelopeBinding, ...],
        channel_codes: tuple[str, ...],
    ) -> None:
        self._cached_envs = {env.id: (env, dur) for env, dur in envelopes}

        prev_env = self._env_combo.currentData()
        self._env_combo.blockSignals(True)
        self._env_combo.clear()
        for env, dur in envelopes:
            self._env_combo.addItem(f"{env.name} ({dur:.1f}s)", env.id)
        if prev_env and prev_env in self._cached_envs:
            idx = self._env_combo.findData(prev_env)
            if idx >= 0:
                self._env_combo.setCurrentIndex(idx)
        self._env_combo.blockSignals(False)

        prev_ch = self._channel_combo.currentText()
        self._channel_combo.clear()
        for ch in channel_codes:
            self._channel_combo.addItem(ch)
        if prev_ch and prev_ch in channel_codes:
            self._channel_combo.setCurrentText(prev_ch)

        if bindings:
            summary = ", ".join(f"{b.channel_code}→{b.envelope_id}" for b in bindings)
            self._bindings_label.setText(f"已绑定: {summary}")
        else:
            self._bindings_label.setText("无活动包络绑定")

    def _on_select_env(self) -> None:
        eid = self._env_combo.currentData()
        pair = self._cached_envs.get(str(eid)) if eid else None
        if pair is not None:
            self._editor.set_envelope(pair[0], duration_s=pair[1])

    def _on_save(self) -> None:
        cur = self._editor.envelope()
        name = self._name_edit.text().strip() or cur.name or "Envelope"
        env_id = str(self._env_combo.currentData() or "") or f"env_{uuid.uuid4().hex[:8]}"
        saved = ParameterEnvelope(
            id=env_id,
            name=name,
            curve=cur.curve or CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0))),
            loop=True,
        )
        self.envelope_saved.emit(saved, self._editor.duration_s())
        self._name_edit.clear()

    def _on_bind(self) -> None:
        ch = self._channel_combo.currentText().strip()
        eid = str(self._env_combo.currentData() or "").strip()
        if ch and eid:
            self.bind_requested.emit(ch, eid)

    def _on_unbind(self) -> None:
        ch = self._channel_combo.currentText().strip()
        if ch:
            self.unbind_requested.emit(ch)
