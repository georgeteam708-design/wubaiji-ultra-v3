"""Periodic ParameterEnvelope editor widget composing `BezierCurveEditorWidget`."""

from __future__ import annotations

import msgspec
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from wubaiji.domain.effects import CurveMapping, CurvePoint, ParameterEnvelope
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .curve_editor import BezierCurveEditorWidget


class EnvelopeEditorWidget(QWidget):
    """Edits periodic `ParameterEnvelope` (`id`, `name`, `curve`, `min_value..max_value`, `loop`)."""

    envelope_changed = Signal(object)  # ParameterEnvelope
    duration_changed = Signal(float)

    def __init__(
        self,
        envelope: ParameterEnvelope | None = None,
        *,
        duration_s: float = 4.0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._envelope = envelope or ParameterEnvelope(
            id="env_default",
            name="Default Envelope",
            curve=CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0))),
            loop=True,
        )
        self._duration_s = max(0.1, float(duration_s))
        set_widget_semantic_props(self, role="envelope-editor", variant="periodic", active=False, repolish=False)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)

        bar.addWidget(QLabel("周期(s)", self))
        self._dur_spin = QDoubleSpinBox(self)
        self._dur_spin.setRange(0.25, 120.0)
        self._dur_spin.setSingleStep(0.5)
        self._dur_spin.setDecimals(2)
        self._dur_spin.setValue(self._duration_s)
        self._dur_spin.valueChanged.connect(self._on_duration_changed)
        bar.addWidget(self._dur_spin)

        for label, points in (
            ("斜坡↗", (CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0))),
            ("三角△", (CurvePoint(0.0, 0.0), CurvePoint(0.5, 1.0), CurvePoint(1.0, 0.0))),
            ("脉冲⊓", (CurvePoint(0.0, 1.0), CurvePoint(0.49, 1.0), CurvePoint(0.5, 0.0), CurvePoint(1.0, 0.0))),
        ):
            btn = QPushButton(label, self)
            set_widget_semantic_props(btn, role="pill", repolish=False)
            btn.clicked.connect(lambda _=False, pts=points: self._apply_shape(pts))
            bar.addWidget(btn)
        bar.addStretch(1)
        root.addLayout(bar)

        self._curve_editor = BezierCurveEditorWidget(
            self._envelope.curve,
            x_max=1.0,
            y_max=1.0,
            parent=self,
        )
        self._curve_editor.curve_changed.connect(self._on_curve_changed)
        root.addWidget(self._curve_editor, 1)

    def envelope(self) -> ParameterEnvelope:
        return self._envelope

    def duration_s(self) -> float:
        return self._duration_s

    def set_envelope(self, envelope: ParameterEnvelope, *, duration_s: float | None = None) -> None:
        self._envelope = envelope
        if duration_s is not None:
            self._duration_s = max(0.1, float(duration_s))
            self._dur_spin.blockSignals(True)
            self._dur_spin.setValue(self._duration_s)
            self._dur_spin.blockSignals(False)
        self._curve_editor.set_domain(1.0, 1.0)
        self._curve_editor.set_curve(envelope.curve, emit_signal=False)

    def set_playhead_time(self, elapsed_s: float | None) -> None:
        if elapsed_s is None:
            self._curve_editor.set_playhead_x(None)
            return
        dur = max(0.01, self._duration_s)
        self._curve_editor.set_playhead_x((float(elapsed_s) % dur) / dur)

    def _apply_shape(self, points: tuple[CurvePoint, ...]) -> None:
        self._curve_editor.set_curve(CurveMapping(points=points, source="preset"), emit_signal=True)

    def _on_duration_changed(self, value: float) -> None:
        self._duration_s = max(0.1, float(value))
        self.duration_changed.emit(self._duration_s)

    def _on_curve_changed(self, curve: CurveMapping) -> None:
        self._envelope = msgspec.structs.replace(self._envelope, curve=curve)
        self.envelope_changed.emit(self._envelope)
