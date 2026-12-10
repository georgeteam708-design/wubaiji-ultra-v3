"""Chase Runner control strip (BPM, direction, crossfade, tap tempo, play/stop/step)."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.widgets import ChamferCard, RangeFaderWidget

from .viewmodel import CHASE_DIRECTIONS, ChaseRunnerState


class ChaseRunnerPanel(QWidget):
    """Thin view for Chase Runner BPM, direction, crossfade, tap tempo, and transport."""

    bpm_changed = Signal(float)
    direction_changed = Signal(str)
    crossfade_changed = Signal(float)
    tap_clicked = Signal()
    start_clicked = Signal()
    stop_clicked = Signal()
    step_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "chase-panel")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self._card = ChamferCard("跑灯序列器", badge="STOP", accent_color="rhine_amber", parent=self)
        body = self._card.content_layout()
        body.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        row1.addWidget(QLabel("BPM", self._card))
        self._bpm_spin = QDoubleSpinBox(self._card)
        self._bpm_spin.setRange(20.0, 300.0)
        self._bpm_spin.setValue(120.0)
        self._bpm_spin.setMinimumWidth(64)
        self._bpm_spin.valueChanged.connect(self.bpm_changed.emit)
        row1.addWidget(self._bpm_spin)

        tap_btn = QPushButton("TAP", self._card)
        tap_btn.setProperty("role", "pill")
        tap_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        tap_btn.clicked.connect(self.tap_clicked.emit)
        row1.addWidget(tap_btn)
        row1.addStretch(1)
        body.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self._dir_combo = QComboBox(self._card)
        self._dir_combo.setMinimumWidth(78)
        for d in CHASE_DIRECTIONS:
            self._dir_combo.addItem(d, d)
        self._dir_combo.currentTextChanged.connect(self.direction_changed.emit)
        row2.addWidget(self._dir_combo)
        row2.addStretch(1)

        self._step_label = QLabel("步 0/0", self._card)
        self._step_label.setProperty("role", "readout")
        row2.addWidget(self._step_label)
        body.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(6)
        row3.addWidget(QLabel("淡变", self._card))
        self._xfade_fader = RangeFaderWidget("crossfade", "rhine_amber", "淡变", parent=self._card)
        self._xfade_fader.setMinimumWidth(100)
        self._xfade_fader.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._xfade_fader.value_changed.connect(lambda v: self.crossfade_changed.emit(v / 255.0))
        row3.addWidget(self._xfade_fader, 1)
        body.addLayout(row3)

        row4 = QHBoxLayout()
        row4.setSpacing(4)
        self._start_btn = QPushButton("启动", self._card)
        self._start_btn.setProperty("role", "pill")
        self._start_btn.setProperty("variant", "primary")
        self._start_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._start_btn.clicked.connect(self.start_clicked.emit)
        row4.addWidget(self._start_btn)

        stop_btn = QPushButton("停止", self._card)
        stop_btn.setProperty("role", "pill")
        stop_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        stop_btn.clicked.connect(self.stop_clicked.emit)
        row4.addWidget(stop_btn)

        step_btn = QPushButton("单步", self._card)
        step_btn.setProperty("role", "pill")
        step_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        step_btn.clicked.connect(self.step_clicked.emit)
        row4.addWidget(step_btn)
        row4.addStretch(1)
        body.addLayout(row4)

        root.addWidget(self._card)

    def sync_state(self, state: ChaseRunnerState) -> None:
        self._card.set_badge("RUN" if state.running else "STOP")
        self._card.set_active(state.running)

        self._bpm_spin.blockSignals(True)
        self._bpm_spin.setValue(state.bpm)
        self._bpm_spin.blockSignals(False)

        self._dir_combo.blockSignals(True)
        self._dir_combo.setCurrentText(state.direction)
        self._dir_combo.blockSignals(False)

        self._xfade_fader.blockSignals(True)
        self._xfade_fader.set_value(state.crossfade * 255.0)
        self._xfade_fader.blockSignals(False)

        total = len(state.steps)
        cur = state.current_step_index + 1 if total else 0
        self._step_label.setText(f"步 {cur}/{total}")
