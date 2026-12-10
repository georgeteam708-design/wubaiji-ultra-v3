"""Matrix Pixel mode browser (51 modes), parameter inspector & media/screen-capture controls."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import SearchFilterBar

from .viewmodel import MatrixSlideshowViewModel, MediaInputConfig, MediaInputKind, PixelModeParams


class MatrixPixelParamsPanel(QWidget):
    """Parameter controls for all 51 Matrix Pixel modes plus image/screen-capture inputs."""

    def __init__(self, vm: MatrixSlideshowViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.setObjectName("matrixPixelParams")
        set_widget_semantic_props(self, role="inspector", repolish=False)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)

        mode_box = QGroupBox("像素效果模式 (51)", self)
        mode_layout = QFormLayout(mode_box)
        self._search = SearchFilterBar("筛选像素模式…", show_count_badge=True, parent=self)
        self._search.text_changed.connect(self._refresh_modes)
        mode_layout.addRow("筛选", self._search)

        self._mode_combo = QComboBox(self)
        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        mode_layout.addRow("模式", self._mode_combo)

        self._speed = QDoubleSpinBox(self)
        self._speed.setRange(0.05, 10.0)
        self._speed.setValue(vm.pixel_params.speed)
        self._speed.valueChanged.connect(self._apply_pixel_params)
        mode_layout.addRow("速度", self._speed)

        self._density = QDoubleSpinBox(self)
        self._density.setRange(0.0, 1.0)
        self._density.setSingleStep(0.05)
        self._density.setValue(vm.pixel_params.density)
        self._density.valueChanged.connect(self._apply_pixel_params)
        mode_layout.addRow("密度", self._density)

        self._threshold = QDoubleSpinBox(self)
        self._threshold.setRange(0.0, 1.0)
        self._threshold.setSingleStep(0.05)
        self._threshold.setValue(vm.pixel_params.threshold)
        self._threshold.valueChanged.connect(self._apply_pixel_params)
        mode_layout.addRow("阈值", self._threshold)

        self._amplitude = QDoubleSpinBox(self)
        self._amplitude.setRange(0.0, 2.0)
        self._amplitude.setSingleStep(0.05)
        self._amplitude.setValue(vm.pixel_params.amplitude)
        self._amplitude.valueChanged.connect(self._apply_pixel_params)
        mode_layout.addRow("幅度", self._amplitude)

        self._invert = QCheckBox("反转输出", self)
        self._invert.setChecked(vm.pixel_params.invert)
        self._invert.toggled.connect(self._apply_pixel_params)
        mode_layout.addRow(self._invert)
        root.addWidget(mode_box)

        media_box = QGroupBox("图像 / 录屏采集输入", self)
        media_layout = QFormLayout(media_box)
        self._media_kind = QComboBox(self)
        for kind, label in (
            ("none", "关闭"),
            ("image", "静态图像"),
            ("screen_capture", "屏幕区域采集"),
            ("video", "视频采样"),
        ):
            self._media_kind.addItem(label, kind)
        self._media_kind.currentIndexChanged.connect(self._apply_media_config)
        media_layout.addRow("输入源", self._media_kind)

        self._region_w = QSpinBox(self)
        self._region_w.setRange(16, 7680)
        self._region_w.setValue(vm.media_input.region_w)
        self._region_w.valueChanged.connect(self._apply_media_config)
        media_layout.addRow("采集宽度", self._region_w)

        self._region_h = QSpinBox(self)
        self._region_h.setRange(16, 4320)
        self._region_h.setValue(vm.media_input.region_h)
        self._region_h.valueChanged.connect(self._apply_media_config)
        media_layout.addRow("采集高度", self._region_h)

        self._brightness = QDoubleSpinBox(self)
        self._brightness.setRange(-1.0, 1.0)
        self._brightness.setSingleStep(0.05)
        self._brightness.setValue(vm.media_input.brightness)
        self._brightness.valueChanged.connect(self._apply_media_config)
        media_layout.addRow("亮度偏移", self._brightness)

        self._contrast = QDoubleSpinBox(self)
        self._contrast.setRange(0.1, 4.0)
        self._contrast.setSingleStep(0.1)
        self._contrast.setValue(vm.media_input.contrast)
        self._contrast.valueChanged.connect(self._apply_media_config)
        media_layout.addRow("对比度", self._contrast)

        self._gamma = QDoubleSpinBox(self)
        self._gamma.setRange(0.2, 3.0)
        self._gamma.setSingleStep(0.1)
        self._gamma.setValue(vm.media_input.gamma)
        self._gamma.valueChanged.connect(self._apply_media_config)
        media_layout.addRow("Gamma", self._gamma)
        root.addWidget(media_box)
        root.addStretch(1)

        self._refresh_modes()

    def _refresh_modes(self) -> None:
        modes = self.vm.list_pixel_modes(query=self._search.text())
        self._search.set_count(len(modes))
        self._mode_combo.blockSignals(True)
        self._mode_combo.clear()
        for m in modes:
            tag = "[音频]" if m.get("is_audio") else "[空间]"
            self._mode_combo.addItem(f"{tag} {m['id']}", str(m["id"]))
        self._mode_combo.blockSignals(False)

    def _on_mode_changed(self) -> None:
        mode_id = str(self._mode_combo.currentData() or "")
        if mode_id:
            self.vm.select_pixel_mode(mode_id)

    def _apply_pixel_params(self) -> None:
        p = self.vm.pixel_params
        self.vm.pixel_params = PixelModeParams(
            speed=self._speed.value(),
            density=self._density.value(),
            threshold=self._threshold.value(),
            amplitude=self._amplitude.value(),
            wave_width=p.wave_width,
            wave_twist=p.wave_twist,
            symmetry_mix=p.symmetry_mix,
            invert=self._invert.isChecked(),
            audio_reactive=p.audio_reactive,
            bar_dir=p.bar_dir,
            color_rgb=p.color_rgb,
        )
        if self.vm.source_mode == "pixel":
            self.vm.evaluate_pixel_frame(self.vm.playhead_s)

    def _apply_media_config(self) -> None:
        kind_raw = str(self._media_kind.currentData() or "none")
        kind: MediaInputKind = kind_raw  # type: ignore[assignment]
        cfg = self.vm.media_input
        self.vm.media_input = MediaInputConfig(
            kind=kind,
            source_path=cfg.source_path,
            region_x=cfg.region_x,
            region_y=cfg.region_y,
            region_w=self._region_w.value(),
            region_h=self._region_h.value(),
            capture_fps=cfg.capture_fps,
            brightness=self._brightness.value(),
            contrast=self._contrast.value(),
            gamma=self._gamma.value(),
            threshold_lo=cfg.threshold_lo,
            threshold_hi=cfg.threshold_hi,
            smooth=cfg.smooth,
            invert=cfg.invert,
        )
        if kind != "none":
            self.vm.source_mode = "media"

    @override
    def closeEvent(self, event: Any) -> None:
        super().closeEvent(event)


__all__ = ["MatrixPixelParamsPanel"]
