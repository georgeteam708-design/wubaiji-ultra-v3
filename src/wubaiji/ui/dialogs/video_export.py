"""Depence R4 3D offline video export dialog (720p-4K, 24-120fps, QSV/SW, Rec.709/HDR10 PQ)."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.infrastructure.video.pyav_exporter import (
    CODEC_PRESET_CHOICES as CODEC_PRESETS,
)
from wubaiji.infrastructure.video.pyav_exporter import (
    FPS_PRESET_CHOICES as FPS_PRESETS,
)
from wubaiji.infrastructure.video.pyav_exporter import (
    RESOLUTION_PRESET_CHOICES as RESOLUTION_PRESETS,
)
from wubaiji.ports.services import OfflineRenderSpec
from wubaiji.ui.dialogs.task_progress import TaskContext, TaskProgressDialog


@dataclass(frozen=True, slots=True)
class VideoExportConfig:
    """Typed export specification handed off to headless PyAV exporter."""

    output_path: str
    width: int
    height: int
    fps: float
    codec_preset: str
    backend_mode: str  # qsv | sw
    dynamic_range: str  # sdr_rec709 | hdr10_pq
    start_s: float
    end_s: float
    freeze_xess_fg: bool = True
    include_audio: bool = True

    def to_offline_render_spec(self, frame_index: int, show_seconds: float) -> OfflineRenderSpec:
        return OfflineRenderSpec(
            width=self.width,
            height=self.height,
            pixel_format="rgb10a2_pq" if self.dynamic_range == "hdr10_pq" else "rgba8",
            frame_index=frame_index,
            show_seconds=show_seconds,
            authored_seconds=show_seconds,
            freeze_xess_fg=self.freeze_xess_fg,
            advance_history=True,
        )


class VideoExportDialog(QDialog):
    """Depence R4-grade 3D offline video export configuration & non-blocking launcher."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._progress_dlg: TaskProgressDialog | None = None
        self.setObjectName("VideoExport")
        self.setWindowTitle("导出三维渲染视频 (Depence R4)")
        self.setMinimumWidth(520)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        form = QFormLayout()

        path_row = QHBoxLayout()
        self._path_edit = QLineEdit("output_show.mp4", self)
        path_row.addWidget(self._path_edit, 1)
        browse_btn = QPushButton("浏览…", self)
        browse_btn.clicked.connect(self._browse_output)
        path_row.addWidget(browse_btn)
        form.addRow("输出文件:", path_row)

        self._res_combo = QComboBox(self)
        for label, dims in RESOLUTION_PRESETS:
            self._res_combo.addItem(label, dims)
        self._res_combo.setCurrentIndex(1)  # 1080p default
        form.addRow("分辨率 (720p–4K):", self._res_combo)

        self._fps_combo = QComboBox(self)
        for label, fps in FPS_PRESETS:
            self._fps_combo.addItem(label, fps)
        self._fps_combo.setCurrentIndex(6)  # 60fps default
        form.addRow("帧率 (24–120fps):", self._fps_combo)

        self._codec_combo = QComboBox(self)
        for label, key in CODEC_PRESETS:
            self._codec_combo.addItem(label, key)
        form.addRow("视频编码:", self._codec_combo)

        self._hw_combo = QComboBox(self)
        self._hw_combo.addItem("Intel QSV 硬件加速 (自动回退软件)", "qsv")
        self._hw_combo.addItem("纯软件编码 (SW)", "sw")
        form.addRow("编码后端 (QSV / SW):", self._hw_combo)

        self._range_combo = QComboBox(self)
        self._range_combo.addItem("SDR Rec.709 (8-bit)", "sdr_rec709")
        self._range_combo.addItem("HDR10 PQ BT.2020 (10-bit)", "hdr10_pq")
        form.addRow("色彩空间:", self._range_combo)

        self._start_spin = QDoubleSpinBox(self)
        self._start_spin.setRange(0.0, 36000.0)
        self._start_spin.setValue(0.0)
        form.addRow("起始秒 (s):", self._start_spin)

        self._end_spin = QDoubleSpinBox(self)
        self._end_spin.setRange(0.1, 36000.0)
        self._end_spin.setValue(10.0)
        form.addRow("结束秒 (s):", self._end_spin)

        self._freeze_xess = QCheckBox("确定性逐帧步进 (冻结 XeSS-FG 帧生成)", self)
        self._freeze_xess.setChecked(True)
        form.addRow(self._freeze_xess)

        self._audio_chk = QCheckBox("混入节目伴音轨", self)
        self._audio_chk.setChecked(True)
        form.addRow(self._audio_chk)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setText("开始导出")
        buttons.accepted.connect(self.start_export)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "选择导出视频路径",
            self._path_edit.text(),
            "MP4 Video (*.mp4);;QuickTime MOV (*.mov);;All Files (*)",
        )
        if path:
            self._path_edit.setText(path)

    def build_config(self) -> VideoExportConfig:
        dims = self._res_combo.currentData()
        width, height = dims if isinstance(dims, tuple) else (1920, 1080)
        fps = float(self._fps_combo.currentData() or 60.0)
        return VideoExportConfig(
            output_path=self._path_edit.text().strip() or "output_show.mp4",
            width=int(width),
            height=int(height),
            fps=fps,
            codec_preset=str(self._codec_combo.currentData() or "h264_qsv_or_sw"),
            backend_mode=str(self._hw_combo.currentData() or "qsv"),
            dynamic_range=str(self._range_combo.currentData() or "sdr_rec709"),
            start_s=self._start_spin.value(),
            end_s=max(self._start_spin.value() + 0.1, self._end_spin.value()),
            freeze_xess_fg=self._freeze_xess.isChecked(),
            include_audio=self._audio_chk.isChecked(),
        )

    def start_export(self) -> None:
        cfg = self.build_config()
        exporter = getattr(self._ctx, "video_exporter", None)
        render_host = getattr(self._ctx, "render3d", None) or getattr(self._ctx, "render_3d", None)

        def _on_exporter_progress(prog: Any) -> None:
            frac = float(prog) if isinstance(prog, (int, float)) else float(getattr(prog, "progress", 0.0))
            task_ctx_ref[0].report(frac, f"导出视频 {int(frac * 100)}%")

        task_ctx_ref: list[TaskContext] = []

        def _run_export(task_ctx: TaskContext) -> str:
            task_ctx_ref.clear()
            task_ctx_ref.append(task_ctx)
            if exporter is not None and hasattr(exporter, "export"):
                from wubaiji.infrastructure.video.pyav_exporter import PyAvVideoExporter, VideoExportSettings

                if isinstance(exporter, PyAvVideoExporter):
                    fps_frac = Fraction(cfg.fps).limit_denominator(1001)
                    preset_map = {
                        "h264_qsv_or_sw": "h264_hw" if cfg.backend_mode == "qsv" else "h264_sw",
                        "hevc_10bit": "hevc_hw" if cfg.backend_mode == "qsv" else "hevc_sw",
                        "prores_422_hq": "prores_422_hq",
                    }
                    abs_out = str(Path(cfg.output_path).expanduser().resolve())
                    settings = VideoExportSettings(
                        output_path=abs_out,
                        width=cfg.width,
                        height=cfg.height,
                        fps_num=fps_frac.numerator,
                        fps_den=fps_frac.denominator,
                        start_seconds=cfg.start_s,
                        end_seconds=cfg.end_s,
                        format_preset=preset_map.get(cfg.codec_preset, "h264_hw"),
                        color_space=cfg.dynamic_range,
                        prefer_hardware=cfg.backend_mode == "qsv",
                    )
                    exporter.export(
                        settings,
                        on_progress=_on_exporter_progress,
                        is_cancelled=task_ctx.is_cancelled,
                    )
                    return abs_out
                exporter.export(
                    cfg,
                    on_progress=_on_exporter_progress,
                    is_cancelled=task_ctx.is_cancelled,
                )
                return cfg.output_path

            total_frames = max(1, round((cfg.end_s - cfg.start_s) * cfg.fps))
            for frame_idx in range(total_frames):
                if task_ctx.is_cancelled():
                    return ""
                show_s = cfg.start_s + frame_idx / cfg.fps
                if render_host is not None and hasattr(render_host, "render_offline_frame"):
                    render_host.render_offline_frame(cfg.to_offline_render_spec(frame_idx, show_s), ())
                task_ctx.report((frame_idx + 1) / total_frames, f"渲染帧 {frame_idx + 1}/{total_frames}")
            return cfg.output_path

        dlg = TaskProgressDialog("正在导出 Depence R4 3D 视频", "正在初始化离线编码管线…", parent=self)
        self._progress_dlg = dlg
        dlg.task_succeeded.connect(lambda _res: self.accept())
        dlg.start_task(_run_export)
