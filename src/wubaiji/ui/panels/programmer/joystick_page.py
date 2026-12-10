"""Joystick sub-page with XYJoystickWidget, axis bindings, spring-return, and instant R record."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import XYJoystickWidget

from .viewmodel import JoystickAxisBinding


class JoystickPage(QWidget):
    """Thin view for XY joystick control, axis-to-channel binding, and instant `R` recording.

    Strictly omits any 2-beat Pre-Roll / 3-2-1-REC countdown (vetoed).
    """

    position_moved = Signal(float, float)
    record_toggled = Signal()
    axis_bound = Signal(str, str, bool)  # axis, channel_code, invert

    def __init__(self, *, astrolabe_well: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="subpage", repolish=False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self._spring_chk = QCheckBox("回中弹簧", self)
        self._spring_chk.toggled.connect(self._on_spring_toggled)
        controls.addWidget(self._spring_chk)

        self._astro_chk = QCheckBox("星盘井", self)
        self._astro_chk.setChecked(bool(astrolabe_well))
        self._astro_chk.toggled.connect(self._on_astrolabe_toggled)
        controls.addWidget(self._astro_chk)

        self._rec_btn = QPushButton("即时录制 (R)", self)
        self._rec_btn.setCheckable(True)
        set_widget_semantic_props(self._rec_btn, role="pill", variant="danger", active=False, repolish=False)
        self._rec_btn.clicked.connect(self.record_toggled.emit)
        controls.addWidget(self._rec_btn)
        controls.addStretch(1)
        root.addLayout(controls)

        self._pad_host = QWidget(self)
        self._pad_layout = QVBoxLayout(self._pad_host)
        self._pad_layout.setContentsMargins(0, 0, 0, 0)
        self._pad = self._make_pad(astrolabe_well=bool(astrolabe_well))
        self._pad_layout.addWidget(self._pad)
        root.addWidget(self._pad_host, 1)

        bind_row = QHBoxLayout()
        bind_row.setSpacing(4)
        bind_row.addWidget(QLabel("X轴", self))
        self._x_combo = QComboBox(self)
        self._x_invert = QCheckBox("反", self)
        bind_row.addWidget(self._x_combo, 1)
        bind_row.addWidget(self._x_invert)

        bind_row.addWidget(QLabel("Y轴", self))
        self._y_combo = QComboBox(self)
        self._y_invert = QCheckBox("反", self)
        bind_row.addWidget(self._y_combo, 1)
        bind_row.addWidget(self._y_invert)
        root.addLayout(bind_row)

        self._x_combo.currentTextChanged.connect(
            lambda ch: self.axis_bound.emit("x", ch, self._x_invert.isChecked()) if ch else None
        )
        self._x_invert.toggled.connect(
            lambda inv: (
                self.axis_bound.emit("x", self._x_combo.currentText(), inv) if self._x_combo.currentText() else None
            )
        )
        self._y_combo.currentTextChanged.connect(
            lambda ch: self.axis_bound.emit("y", ch, self._y_invert.isChecked()) if ch else None
        )
        self._y_invert.toggled.connect(
            lambda inv: (
                self.axis_bound.emit("y", self._y_combo.currentText(), inv) if self._y_combo.currentText() else None
            )
        )

    def _make_pad(self, *, astrolabe_well: bool) -> XYJoystickWidget:
        pad = XYJoystickWidget(
            spring_return=self._spring_chk.isChecked(),
            astrolabe_well=astrolabe_well,
            parent=self._pad_host,
        )
        pad.position_changed.connect(self.position_moved.emit)
        pad.record_toggled.connect(lambda _rec: self.record_toggled.emit())
        return pad

    def _on_astrolabe_toggled(self, enabled: bool) -> None:
        x, y = self._pad.position()
        rec = self._pad.is_recording()
        self._pad_layout.removeWidget(self._pad)
        self._pad.deleteLater()
        self._pad = self._make_pad(astrolabe_well=enabled)
        self._pad.set_position(x, y, emit_signal=False)
        self._pad.set_recording(rec)
        self._pad_layout.addWidget(self._pad)

    def _on_spring_toggled(self, enabled: bool) -> None:
        self._pad.set_spring_return(enabled)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_R:
            self.record_toggled.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def sync_state(
        self,
        bindings: dict[str, JoystickAxisBinding],
        channel_codes: tuple[str, ...],
        *,
        recording: bool,
    ) -> None:
        self._rec_btn.blockSignals(True)
        self._rec_btn.setChecked(recording)
        self._rec_btn.setText("停止录制 (R)" if recording else "即时录制 (R)")
        set_widget_semantic_props(self._rec_btn, active=recording)
        self._rec_btn.blockSignals(False)

        self._pad.blockSignals(True)
        self._pad.set_recording(recording)
        self._pad.blockSignals(False)

        for combo, invert_chk, axis in (
            (self._x_combo, self._x_invert, "x"),
            (self._y_combo, self._y_invert, "y"),
        ):
            combo.blockSignals(True)
            invert_chk.blockSignals(True)
            combo.clear()
            for code in channel_codes:
                combo.addItem(code)
            b = bindings.get(axis)
            if b is not None and b.channel_code in channel_codes:
                combo.setCurrentText(b.channel_code)
            if b is not None:
                invert_chk.setChecked(b.invert)
            combo.blockSignals(False)
            invert_chk.blockSignals(False)
