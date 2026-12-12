"""Matrix Slide preset browser (427 presets), playlist sequencer, and transition controls."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import SearchFilterBar

from .viewmodel import (
    SLIDE_PLAY_MODES,
    SLIDE_SUPPORTED_CHANNELS,
    SLIDE_TRANSITION_MODES,
    MatrixSlideshowViewModel,
)


class MatrixSlideEditor(QWidget):
    """Browse 427 slide presets, sequence playlist slides, and edit timing/transitions."""

    def __init__(self, vm: MatrixSlideshowViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.setObjectName("matrixSlideEditor")
        set_widget_semantic_props(self, role="inspector", repolish=False)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        filter_row = QHBoxLayout()
        self._family_combo = QComboBox(self)
        self._family_combo.addItem("全部家族 (427)", "")
        for fam in vm.list_slide_families():
            self._family_combo.addItem(fam, fam)
        self._family_combo.currentIndexChanged.connect(self._refresh_presets)
        filter_row.addWidget(self._family_combo)

        self._search = SearchFilterBar("搜索幻灯片预设…", show_count_badge=True, parent=self)
        self._search.text_changed.connect(self._refresh_presets)
        filter_row.addWidget(self._search, 1)
        root.addLayout(filter_row)

        preset_row = QHBoxLayout()
        self._preset_combo = QComboBox(self)
        preset_row.addWidget(self._preset_combo, 1)
        btn_gen = QPushButton("生成序列", self)
        set_widget_semantic_props(btn_gen, role="pill", variant="primary", repolish=False)
        btn_gen.clicked.connect(self._on_generate_preset)
        preset_row.addWidget(btn_gen)
        root.addLayout(preset_row)

        self._playlist = QListWidget(self)
        self._playlist.currentRowChanged.connect(self._on_slide_selected)
        root.addWidget(self._playlist, 1)

        btn_row = QHBoxLayout()
        for label, cb in (
            ("+ 添加", lambda: self.vm.add_slide(f"Slide {len(self.vm.slides) + 1}")),
            ("上移", lambda: self.vm.move_slide(self._playlist.currentRow(), max(0, self._playlist.currentRow() - 1))),
            (
                "下移",
                lambda: self.vm.move_slide(
                    self._playlist.currentRow(),
                    min(len(self.vm.slides) - 1, self._playlist.currentRow() + 1),
                ),
            ),
            ("删除", lambda: self.vm.remove_slide(self._playlist.currentRow())),
        ):
            b = QPushButton(label, self)
            set_widget_semantic_props(b, role="pill", repolish=False)
            b.clicked.connect(cb)
            btn_row.addWidget(b)
        root.addLayout(btn_row)

        form = QFormLayout()
        self._play_mode = QComboBox(self)
        for k, label in SLIDE_PLAY_MODES.items():
            self._play_mode.addItem(label, k)
        self._play_mode.currentIndexChanged.connect(
            lambda: setattr(self.vm, "play_mode", str(self._play_mode.currentData()))
        )
        form.addRow("播放模式", self._play_mode)

        self._trans_mode = QComboBox(self)
        for k, label in SLIDE_TRANSITION_MODES.items():
            self._trans_mode.addItem(label, k)
        self._trans_mode.currentIndexChanged.connect(self._apply_slide_timing)
        form.addRow("过渡模式", self._trans_mode)

        self._channel_combo = QComboBox(self)
        for ch in SLIDE_SUPPORTED_CHANNELS:
            self._channel_combo.addItem(ch, ch)
        self._channel_combo.currentIndexChanged.connect(
            lambda: setattr(self.vm, "channel_type", str(self._channel_combo.currentData()))
        )
        form.addRow("输出通道", self._channel_combo)

        self._hold_spin = QDoubleSpinBox(self)
        self._hold_spin.setRange(0.05, 60.0)
        self._hold_spin.setValue(0.45)
        self._hold_spin.valueChanged.connect(self._apply_slide_timing)
        form.addRow("停留 (s)", self._hold_spin)

        self._trans_spin = QDoubleSpinBox(self)
        self._trans_spin.setRange(0.0, 30.0)
        self._trans_spin.setValue(0.25)
        self._trans_spin.valueChanged.connect(self._apply_slide_timing)
        form.addRow("过渡 (s)", self._trans_spin)
        root.addLayout(form)

        self._rendered_playlist_sig: tuple[tuple[str, str, float], ...] = ()
        self._refresh_presets()
        self._unsub = vm.add_listener(self._sync_playlist)
        self._sync_playlist()

    @override
    def closeEvent(self, event: Any) -> None:
        self._unsub()
        super().closeEvent(event)

    def _refresh_presets(self) -> None:
        fam = str(self._family_combo.currentData() or "")
        q = self._search.text()
        presets = self.vm.list_slide_presets(family=fam, query=q)
        self._search.set_count(len(presets))
        self._preset_combo.blockSignals(True)
        self._preset_combo.clear()
        for name in presets:
            self._preset_combo.addItem(name, name)
        self._preset_combo.blockSignals(False)

    def _on_generate_preset(self) -> None:
        name = str(self._preset_combo.currentData() or self._preset_combo.currentText())
        if name:
            self.vm.source_mode = "slide"
            self.vm.generate_slides_from_preset(name)

    def _sync_playlist(self) -> None:
        sig = tuple((sl.slide_id, sl.name, round(sl.hold_s, 3)) for sl in self.vm.slides)
        if sig != self._rendered_playlist_sig:
            with QSignalBlocker(self._playlist):
                self._playlist.clear()
                for idx, sl in enumerate(self.vm.slides):
                    self._playlist.addItem(f"{idx + 1}. {sl.name} ({sl.hold_s:.2f}s)")
            self._rendered_playlist_sig = sig
        if (
            0 <= self.vm.active_slide_index < self._playlist.count()
            and self._playlist.currentRow() != self.vm.active_slide_index
        ):
            with QSignalBlocker(self._playlist):
                self._playlist.setCurrentRow(self.vm.active_slide_index)
        self._sync_timing_widgets()

    def _sync_timing_widgets(self) -> None:
        with QSignalBlocker(self._play_mode):
            p_idx = self._play_mode.findData(self.vm.play_mode)
            if p_idx >= 0:
                self._play_mode.setCurrentIndex(p_idx)
        with QSignalBlocker(self._channel_combo):
            c_idx = self._channel_combo.findData(self.vm.channel_type)
            if c_idx >= 0:
                self._channel_combo.setCurrentIndex(c_idx)
        idx = self.vm.active_slide_index
        if not 0 <= idx < len(self.vm.slides):
            return
        sl = self.vm.slides[idx]
        with QSignalBlocker(self._hold_spin), QSignalBlocker(self._trans_spin), QSignalBlocker(self._trans_mode):
            self._hold_spin.setValue(sl.hold_s)
            self._trans_spin.setValue(sl.transition_s)
            t_idx = self._trans_mode.findData(sl.transition_mode)
            if t_idx >= 0:
                self._trans_mode.setCurrentIndex(t_idx)

    def _on_slide_selected(self, row: int) -> None:
        if self.vm.select_slide(row):
            self._sync_timing_widgets()

    def _apply_slide_timing(self) -> None:
        idx = self.vm.active_slide_index
        self.vm.update_slide_timing(
            idx,
            hold_s=self._hold_spin.value(),
            transition_s=self._trans_spin.value(),
            transition_mode=str(self._trans_mode.currentData() or "fade"),
        )


__all__ = ["MatrixSlideEditor"]
