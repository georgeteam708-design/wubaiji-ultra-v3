"""Direct 512-channel fader tester panel (`DmxLayerId.TESTER`)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.patch.viewmodel import ChannelControllerViewModel
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class ChannelControllerPanel(QWidget):
    """512-channel direct DMX fader bank submitting to `ILiveMixerService`."""

    channel_changed = Signal(int, int, int)  # universe, channel_1based, value

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = ChannelControllerViewModel(mixer=getattr(ctx, "mixer", None))
        self._page_start = 1
        self._faders: list[tuple[QLabel, QSlider, QLabel]] = []
        self.setObjectName("workspace_channel_controller")
        self.setWindowTitle("通道直接测试")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._sync_page()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("宇宙:", self))
        self._uni_spin = QSpinBox(self)
        self._uni_spin.setRange(1, 63999)
        self._uni_spin.valueChanged.connect(self._on_universe_changed)
        bar.addWidget(self._uni_spin)

        bar.addWidget(QLabel("起始通道:", self))
        self._page_spin = QSpinBox(self)
        self._page_spin.setRange(1, 512 - 15)
        self._page_spin.setSingleStep(16)
        self._page_spin.valueChanged.connect(self._on_page_changed)
        bar.addWidget(self._page_spin)

        bar.addStretch(1)
        release_btn = QPushButton("全部释放", self)
        set_widget_semantic_props(release_btn, role="pill", variant="danger", repolish=False)
        release_btn.clicked.connect(self._on_release_all)
        bar.addWidget(release_btn)
        root.addLayout(bar)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        bank = QWidget(scroll)
        set_widget_semantic_props(bank, role="subpage", repolish=False)
        bank_lay = QHBoxLayout(bank)
        bank_lay.setSpacing(6)
        for slot in range(16):
            card = QFrame(bank)
            set_widget_semantic_props(card, role="card", repolish=False)
            col = QVBoxLayout(card)
            col.setContentsMargins(6, 6, 6, 6)
            col.setSpacing(4)
            ch_lbl = QLabel(f"CH{slot + 1}", card)
            ch_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            set_widget_semantic_props(ch_lbl, role="channel-name", repolish=False)
            slider = QSlider(Qt.Orientation.Vertical, card)
            set_widget_semantic_props(slider, role="fader", repolish=False)
            slider.setRange(0, 255)
            slider.setMinimumHeight(140)
            val_lbl = QLabel("0", card)
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            set_widget_semantic_props(val_lbl, role="readout", repolish=False)
            slider.valueChanged.connect(lambda v, s=slot: self._on_fader_moved(s, v))
            col.addWidget(ch_lbl)
            col.addWidget(slider, 1, Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(val_lbl)
            bank_lay.addWidget(card)
            self._faders.append((ch_lbl, slider, val_lbl))
        scroll.setWidget(bank)
        root.addWidget(scroll, 1)

    def _on_universe_changed(self, uni: int) -> None:
        self._vm.set_universe(uni)
        self._sync_page()

    def _on_page_changed(self, start_ch: int) -> None:
        self._page_start = max(1, min(512 - 15, int(start_ch)))
        self._sync_page()

    def _on_fader_moved(self, slot: int, value: int) -> None:
        ch = self._page_start + slot
        self._vm.set_channel(ch, value)
        self._faders[slot][2].setText(str(value))
        self.channel_changed.emit(self._vm.universe, ch, value)

    def _on_release_all(self) -> None:
        self._vm.release_all()
        self._sync_page()

    def _sync_page(self) -> None:
        for slot, (ch_lbl, slider, val_lbl) in enumerate(self._faders):
            ch = self._page_start + slot
            val = self._vm.get_channel(ch)
            ch_lbl.setText(f"CH{ch}")
            slider.blockSignals(True)
            slider.setValue(val)
            slider.blockSignals(False)
            val_lbl.setText(str(val))
