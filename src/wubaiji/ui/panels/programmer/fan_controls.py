"""Fan / wing / block / mirror / reverse topology toolbar for Programmer."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .viewmodel import FanTopology


class FanTopologyBar(QWidget):
    """Compact 2-row control strip for wings, block size, mirror, reverse, full-open, and clear."""

    topology_changed = Signal(int, int, bool, bool)  # wings, block_size, mirror, reverse
    full_open_clicked = Signal()
    clear_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "toolbar")

        col = QVBoxLayout(self)
        col.setContentsMargins(4, 4, 4, 4)
        col.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        wings_lbl = QLabel("翼 Wing", self)
        wings_lbl.setMinimumWidth(0)
        row1.addWidget(wings_lbl)
        self._wings_spin = QSpinBox(self)
        self._wings_spin.setRange(1, 32)
        self._wings_spin.setValue(1)
        self._wings_spin.setMinimumWidth(48)
        self._wings_spin.valueChanged.connect(self._emit_topology)
        row1.addWidget(self._wings_spin)

        block_lbl = QLabel("块 Block", self)
        block_lbl.setMinimumWidth(0)
        row1.addWidget(block_lbl)
        self._block_spin = QSpinBox(self)
        self._block_spin.setRange(1, 64)
        self._block_spin.setValue(1)
        self._block_spin.setMinimumWidth(48)
        self._block_spin.valueChanged.connect(self._emit_topology)
        row1.addWidget(self._block_spin)
        row1.addStretch(1)
        col.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self._mirror_chk = QCheckBox("镜像", self)
        self._mirror_chk.toggled.connect(self._emit_topology)
        row2.addWidget(self._mirror_chk)

        self._reverse_chk = QCheckBox("反向", self)
        self._reverse_chk.toggled.connect(self._emit_topology)
        row2.addWidget(self._reverse_chk)
        row2.addStretch(1)

        self._full_btn = QPushButton("全亮", self)
        self._full_btn.setProperty("role", "pill")
        self._full_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._full_btn.clicked.connect(self.full_open_clicked.emit)
        row2.addWidget(self._full_btn)

        self._clear_btn = QPushButton("清空", self)
        self._clear_btn.setProperty("role", "pill")
        self._clear_btn.setProperty("variant", "danger")
        self._clear_btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._clear_btn.clicked.connect(self.clear_clicked.emit)
        row2.addWidget(self._clear_btn)
        col.addLayout(row2)

    def sync_topology(self, topo: FanTopology) -> None:
        for w in (self._wings_spin, self._block_spin, self._mirror_chk, self._reverse_chk):
            w.blockSignals(True)
        self._wings_spin.setValue(topo.wings)
        self._block_spin.setValue(topo.block_size)
        self._mirror_chk.setChecked(topo.mirror)
        self._reverse_chk.setChecked(topo.reverse)
        for w in (self._wings_spin, self._block_spin, self._mirror_chk, self._reverse_chk):
            w.blockSignals(False)

    def _emit_topology(self) -> None:
        self.topology_changed.emit(
            self._wings_spin.value(),
            self._block_spin.value(),
            self._mirror_chk.isChecked(),
            self._reverse_chk.isChecked(),
        )
