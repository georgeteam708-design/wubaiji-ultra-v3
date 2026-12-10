"""Effect parameter inspector with live intensity preview strip and timeline/vault actions."""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QLinearGradient, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.ui.theme.painting import qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import ChamferCard

from .viewmodel import EffectPlaybackParams


class _IntensityPreviewBars(QWidget):
    """Warm-Ivory dynamic intensity preview bar graph matching `v2_effect_browser.png`."""

    _BARS = 12

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._speed = 1.0
        self._amp = 1.0
        self._phase = 0.0
        self._wings = 1
        self._mirror = False
        self.setFixedHeight(58)

    def set_params(self, params: EffectPlaybackParams) -> None:
        self._speed = params.speed_hz
        self._amp = params.amplitude
        self._phase = params.phase
        self._wings = max(1, params.wings)
        self._mirror = params.mirror
        self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, max(4.0, self.width() - 2.0), max(4.0, self.height() - 2.0))
        p.setPen(QPen(qcolor("glass_card_border"), 1.0))
        p.setBrush(qcolor("surface"))
        p.drawRoundedRect(rect, 7.0, 7.0)

        p.setFont(ui_font(7.5, bold=False))
        p.setPen(qcolor("muted"))
        p.drawText(
            rect.adjusted(8.0, 3.0, -8.0, -4.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            "● 强度示意",
        )
        p.drawText(
            rect.adjusted(8.0, 3.0, -8.0, -4.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            f"{self._speed:.1f}x · {round(self._amp * 100)}%",
        )

        plot = rect.adjusted(10.0, 20.0, -10.0, -6.0)
        col_w = plot.width() / float(self._BARS)
        grad = QLinearGradient(plot.left(), plot.top(), plot.left(), plot.bottom())
        grad.setColorAt(0.0, qcolor("brand_orange"))
        grad.setColorAt(1.0, qcolor("warm_amber"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        for i in range(self._BARS):
            u = i / max(1, self._BARS - 1)
            if self._mirror:
                u = abs(u * 2.0 - 1.0)
            wave = 0.5 + 0.5 * math.sin((u * self._wings + self._phase) * math.tau)
            level = max(0.12, min(1.0, wave * max(0.15, min(1.0, self._amp))))
            bh = max(4.0, plot.height() * level)
            bw = max(4.0, col_w - 6.0)
            bx = plot.left() + i * col_w + 3.0
            p.drawRoundedRect(QRectF(bx, plot.bottom() - bh, bw, bh), 3.0, 3.0)
        p.end()


class EffectParamInspector(QWidget):
    """Thin view inspecting speed/BPM/amplitude/phase/wings/block/mirror/reverse & export actions."""

    params_changed = Signal(dict)
    preview_toggled = Signal(bool)
    bake_requested = Signal(float)  # duration_s
    save_vault_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="inspector", repolish=False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self._preview_bars = _IntensityPreviewBars(self)
        root.addWidget(self._preview_bars)

        self._card = ChamferCard("效果参数检查器", badge="LIVE", accent_color="rhine_teal", parent=self)
        body = self._card.content_layout()

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(4)

        self._speed_spin = QDoubleSpinBox(self._card)
        self._speed_spin.setRange(0.05, 32.0)
        self._speed_spin.setSingleStep(0.1)
        self._speed_spin.setValue(1.0)
        self._speed_spin.valueChanged.connect(lambda v: self.params_changed.emit({"speed_hz": v}))
        form.addRow("速度 (Hz)", self._speed_spin)

        bpm_row = QHBoxLayout()
        self._bpm_spin = QDoubleSpinBox(self._card)
        self._bpm_spin.setRange(20.0, 320.0)
        self._bpm_spin.setValue(120.0)
        self._bpm_spin.valueChanged.connect(lambda v: self.params_changed.emit({"bpm": v}))
        bpm_row.addWidget(self._bpm_spin, 1)
        self._bpm_sync = QCheckBox("BPM同步", self._card)
        self._bpm_sync.toggled.connect(lambda v: self.params_changed.emit({"bpm_sync": v}))
        bpm_row.addWidget(self._bpm_sync)
        form.addRow("节拍 BPM", bpm_row)

        self._amp_spin = QDoubleSpinBox(self._card)
        self._amp_spin.setRange(0.0, 2.0)
        self._amp_spin.setSingleStep(0.05)
        self._amp_spin.setValue(1.0)
        self._amp_spin.valueChanged.connect(lambda v: self.params_changed.emit({"amplitude": v}))
        form.addRow("幅度", self._amp_spin)

        self._phase_spin = QDoubleSpinBox(self._card)
        self._phase_spin.setRange(-1.0, 1.0)
        self._phase_spin.setSingleStep(0.05)
        self._phase_spin.setValue(0.0)
        self._phase_spin.valueChanged.connect(lambda v: self.params_changed.emit({"phase": v}))
        form.addRow("相位", self._phase_spin)

        topo_row = QHBoxLayout()
        self._wings_spin = QSpinBox(self._card)
        self._wings_spin.setRange(1, 32)
        self._wings_spin.valueChanged.connect(lambda v: self.params_changed.emit({"wings": v}))
        topo_row.addWidget(QLabel("翼", self._card))
        topo_row.addWidget(self._wings_spin)
        self._block_spin = QSpinBox(self._card)
        self._block_spin.setRange(1, 64)
        self._block_spin.valueChanged.connect(lambda v: self.params_changed.emit({"block_size": v}))
        topo_row.addWidget(QLabel("块", self._card))
        topo_row.addWidget(self._block_spin)
        self._mirror_chk = QCheckBox("镜像", self._card)
        self._mirror_chk.toggled.connect(lambda v: self.params_changed.emit({"mirror": v}))
        topo_row.addWidget(self._mirror_chk)
        self._reverse_chk = QCheckBox("反向", self._card)
        self._reverse_chk.toggled.connect(lambda v: self.params_changed.emit({"reverse": v}))
        topo_row.addWidget(self._reverse_chk)
        form.addRow("拓扑", topo_row)

        self._bake_dur_spin = QDoubleSpinBox(self._card)
        self._bake_dur_spin.setRange(0.5, 120.0)
        self._bake_dur_spin.setValue(4.0)
        form.addRow("烘焙时长(s)", self._bake_dur_spin)

        body.addLayout(form)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        self._preview_btn = QPushButton("实时预览", self._card)
        self._preview_btn.setCheckable(True)
        set_widget_semantic_props(self._preview_btn, role="pill", active=False, repolish=False)
        self._preview_btn.toggled.connect(self.preview_toggled.emit)
        actions.addWidget(self._preview_btn)

        bake_btn = QPushButton("烘焙到时间线", self._card)
        set_widget_semantic_props(bake_btn, role="pill", variant="primary", repolish=False)
        bake_btn.clicked.connect(lambda: self.bake_requested.emit(self._bake_dur_spin.value()))
        actions.addWidget(bake_btn)

        vault_btn = QPushButton("存入存储台", self._card)
        set_widget_semantic_props(vault_btn, role="pill", repolish=False)
        vault_btn.clicked.connect(self.save_vault_requested.emit)
        actions.addWidget(vault_btn)
        body.addLayout(actions)

        root.addWidget(self._card)

    def sync_state(
        self,
        preset: EffectPresetMeta | None,
        params: EffectPlaybackParams,
        *,
        preview_enabled: bool,
    ) -> None:
        self._preview_bars.set_params(params)
        self._card.set_title(
            preset.name if preset is not None else "请选择预设",
            preset.description if preset is not None else "请从左侧目录选择预设或使用 AI 生成",
        )
        self._card.set_badge(preset.kind.upper() if preset is not None else "IDLE")

        widgets = (
            self._speed_spin,
            self._bpm_spin,
            self._bpm_sync,
            self._amp_spin,
            self._phase_spin,
            self._wings_spin,
            self._block_spin,
            self._mirror_chk,
            self._reverse_chk,
            self._preview_btn,
        )
        for w in widgets:
            w.blockSignals(True)
        self._speed_spin.setValue(params.speed_hz)
        self._bpm_spin.setValue(params.bpm)
        self._bpm_sync.setChecked(params.bpm_sync)
        self._amp_spin.setValue(params.amplitude)
        self._phase_spin.setValue(params.phase)
        self._wings_spin.setValue(params.wings)
        self._block_spin.setValue(params.block_size)
        self._mirror_chk.setChecked(params.mirror)
        self._reverse_chk.setChecked(params.reverse)
        self._preview_btn.setChecked(preview_enabled)
        set_widget_semantic_props(self._preview_btn, active=preview_enabled)
        for w in widgets:
            w.blockSignals(False)
