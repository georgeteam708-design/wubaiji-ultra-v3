"""Matrix Pixel mode browser (51 modes), parameter inspector & media/screen-capture controls."""

from __future__ import annotations

import logging
from typing import Any, override

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QHideEvent, QImage, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import SearchFilterBar

from .viewmodel import MatrixSlideshowViewModel, MediaInputConfig, MediaInputKind, PixelModeParams

_LOG = logging.getLogger(__name__)


def _qimage_to_rgb_buffer(image: QImage, max_dim: int = 128) -> tuple[int, int, list[tuple[int, int, int]]]:
    """Convert a QImage into a bounded `(width, height, rgb_pixels)` list for matrix sampling."""
    if image.isNull():
        return (0, 0, [])
    w, h = image.width(), image.height()
    scaled = (
        image.scaled(
            min(w, max_dim),
            min(h, max_dim),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        if (w > max_dim or h > max_dim)
        else image
    )
    rgb = scaled.convertToFormat(QImage.Format.Format_RGB888)
    sw, sh = rgb.width(), rgb.height()
    bpl = rgb.bytesPerLine()
    raw = bytes(rgb.constBits())
    pixels: list[tuple[int, int, int]] = []
    for y in range(sh):
        row_off = y * bpl
        for x in range(sw):
            idx = row_off + x * 3
            pixels.append((raw[idx], raw[idx + 1], raw[idx + 2]))
    return (sw, sh, pixels)


def _sample_image_file(path: str) -> QImage | None:
    if not path:
        return None
    img = QImage(path)
    return None if img.isNull() else img


def _sample_video_file(path: str, time_s: float = 0.0) -> QImage | None:
    if not path:
        return None
    try:
        import av
        import av.error

        with av.open(path) as container:
            stream = next((s for s in container.streams if s.type == "video"), None)
            if stream is None:
                return None
            if time_s > 0.0 and stream.time_base is not None:
                try:
                    pts = round(time_s / float(stream.time_base))
                    container.seek(max(0, pts), stream=stream, any_frame=True, backward=True)
                except (av.error.FFmpegError, ValueError, ZeroDivisionError):
                    _LOG.debug("Skipping non-seekable video seek at %ss for %s", time_s, path)
            for frame in container.decode(stream):
                if not isinstance(frame, av.VideoFrame):
                    continue
                arr = frame.to_rgb().to_ndarray()
                fh, fw = int(arr.shape[0]), int(arr.shape[1])
                return QImage(arr.tobytes(), fw, fh, fw * 3, QImage.Format.Format_RGB888).copy()
    except (ImportError, OSError, RuntimeError, ValueError, TypeError):
        return _sample_image_file(path)
    return _sample_image_file(path)


def _capture_screen_qimage(cfg: MediaInputConfig) -> tuple[QImage | None, bool]:
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return (None, False)
    pix = screen.grabWindow(0)
    if pix.isNull():
        return (None, False)
    img = pix.toImage()
    if img.isNull():
        return (None, False)
    rx = max(0, min(img.width() - 1, cfg.region_x))
    ry = max(0, min(img.height() - 1, cfg.region_y))
    rw = max(1, min(cfg.region_w, img.width() - rx))
    rh = max(1, min(cfg.region_h, img.height() - ry))
    cropped = img.copy(rx, ry, rw, rh)
    return (cropped if not cropped.isNull() else img, True)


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

        src_row = QHBoxLayout()
        self._media_path = QLineEdit(self)
        self._media_path.setPlaceholderText("选择图像或视频文件路径…")
        self._media_path.setText(vm.media_input.source_path)
        self._media_path.editingFinished.connect(self._apply_media_config)
        src_row.addWidget(self._media_path, 1)

        self._browse_btn = QPushButton("浏览…", self)
        set_widget_semantic_props(self._browse_btn, role="pill", repolish=False)
        self._browse_btn.clicked.connect(self._browse_media_file)
        src_row.addWidget(self._browse_btn)
        media_layout.addRow("媒体文件", src_row)

        cap_row = QHBoxLayout()
        self._sample_btn = QPushButton("采集 / 采样帧", self)
        set_widget_semantic_props(self._sample_btn, role="pill", variant="primary", repolish=False)
        self._sample_btn.clicked.connect(self.sample_current_media)
        cap_row.addWidget(self._sample_btn)

        self._live_capture_chk = QCheckBox("持续采样", self)
        self._live_capture_chk.toggled.connect(self._on_live_capture_toggled)
        cap_row.addWidget(self._live_capture_chk)
        cap_row.addStretch(1)
        media_layout.addRow("采集控制", cap_row)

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

        self._media_status = QLabel("未采集", self)
        set_widget_semantic_props(self._media_status, role="status_label", repolish=False)
        media_layout.addRow("采集状态", self._media_status)
        root.addWidget(media_box)
        root.addStretch(1)

        self._capture_timer = QTimer(self)
        self._capture_timer.setInterval(100)
        self._capture_timer.timeout.connect(self.sample_current_media)
        self._closed = False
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

    def current_media_kind(self) -> str:
        return str(self._media_kind.currentData() or "none")

    def set_media_source(self, kind: MediaInputKind, source_path: str = "") -> list[float]:
        """Programmatically configure media kind and source path, then sample immediately."""
        idx = self._media_kind.findData(kind)
        with QSignalBlocker(self._media_kind), QSignalBlocker(self._media_path):
            if idx >= 0:
                self._media_kind.setCurrentIndex(idx)
            if source_path:
                self._media_path.setText(source_path)
        self._apply_media_config()
        return list(self.vm.current_levels)

    def _browse_media_file(self) -> None:
        kind = self.current_media_kind()
        filt = (
            "Video Files (*.mp4 *.mov *.avi *.mkv *.webm);;All Files (*)"
            if kind == "video"
            else "Image Files (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)"
        )
        path, _ = QFileDialog.getOpenFileName(self, "选择媒体文件", self._media_path.text(), filt)
        if not path:
            return
        if kind == "none":
            idx = self._media_kind.findData("image")
            if idx >= 0:
                with QSignalBlocker(self._media_kind):
                    self._media_kind.setCurrentIndex(idx)
        self._media_path.setText(path)
        self._apply_media_config()

    def _on_live_capture_toggled(self, checked: bool) -> None:
        kind = self.current_media_kind()
        if checked and not self._closed and self.isVisible() and kind in ("screen_capture", "video"):
            self._capture_timer.start()
        else:
            self._capture_timer.stop()

    def sample_current_media(self) -> list[float]:
        """Sample active image, screen_capture, or video source into `vm.sample_media_buffer(...)`."""
        cfg = self.vm.media_input
        if cfg.kind == "none":
            self._media_status.setText("未启用媒体输入")
            return []
        self.vm.source_mode = "media"
        if cfg.kind == "screen_capture":
            img, ok = _capture_screen_qimage(cfg)
            if ok and img is not None:
                w, h, pixels = _qimage_to_rgb_buffer(img)
                lvls = self.vm.sample_media_buffer(w, h, pixels)
                self._media_status.setText(f"已采集屏幕区域 {w}×{h} → {len(lvls)} 单元")
                return lvls
            lvls = self.vm.sample_media_buffer(2, 2, [(0, 0, 0)] * 4)
            self._media_status.setText("屏幕采集不可用（已使用安全回退）")
            return lvls

        img = (
            _sample_video_file(cfg.source_path, self.vm.playhead_s)
            if cfg.kind == "video"
            else _sample_image_file(cfg.source_path)
        )
        if img is None:
            self._media_status.setText("请选择有效视频文件" if cfg.kind == "video" else "请选择有效图像文件")
            return self.vm.sample_media_buffer(0, 0, [])
        w, h, pixels = _qimage_to_rgb_buffer(img)
        lvls = self.vm.sample_media_buffer(w, h, pixels)
        label = "视频帧" if cfg.kind == "video" else "图像"
        self._media_status.setText(f"已采样{label} {w}×{h} → {len(lvls)} 单元")
        return lvls

    def _apply_media_config(self) -> None:
        kind_raw = str(self._media_kind.currentData() or "none")
        kind: MediaInputKind = kind_raw  # type: ignore[assignment]
        cfg = self.vm.media_input
        src_path = self._media_path.text().strip()
        self.vm.media_input = MediaInputConfig(
            kind=kind,
            source_path=src_path,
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
        self._browse_btn.setEnabled(kind != "screen_capture")
        if kind != "none":
            self.vm.source_mode = "media"
            if kind == "screen_capture" or src_path:
                self.sample_current_media()
            else:
                self._media_status.setText("待采样（请选择文件或点击采集）")
        else:
            self._capture_timer.stop()
            self._media_status.setText("已关闭")

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if (
            not self._closed
            and self._live_capture_chk.isChecked()
            and self.current_media_kind() in ("screen_capture", "video")
        ):
            self._capture_timer.start()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._capture_timer.stop()
        super().hideEvent(event)

    @override
    def closeEvent(self, event: Any) -> None:
        self._closed = True
        self._capture_timer.stop()
        super().closeEvent(event)


__all__ = ["MatrixPixelParamsPanel"]
