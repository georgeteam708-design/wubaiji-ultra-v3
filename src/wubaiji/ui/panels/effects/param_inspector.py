"""Effect parameter inspector with live intensity preview strip and timeline/vault actions."""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QLinearGradient, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.plugins.effects.ordering import build_wing_block_units
from wubaiji.ui.theme.painting import qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .preset_card import PresetCard
from .viewmodel import EffectPlaybackParams


class _IntensityPreviewBars(QWidget):
    """Warm-Ivory dynamic intensity preview bar graph matching `v2_effect_browser.png`."""

    _BARS = 12

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._speed = 1.0
        self._amp = 1.0
        self._levels = [0.0] * self._BARS
        self.setFixedHeight(48)
        self.setToolTip("按当前分组和相位显示强度示意，不发送设备数据。")

    def set_params(self, params: EffectPlaybackParams) -> None:
        self._speed = params.bpm / 60.0 if params.bpm_sync else params.speed_hz
        self._amp = params.amplitude
        units = build_wing_block_units(
            range(self._BARS),
            wings=params.wings,
            block_size=params.block_size,
            mirror=params.mirror,
            reverse=params.reverse,
        )
        for index, members in enumerate(units):
            phase = index / len(units) + params.phase
            level = (0.5 + 0.5 * math.sin(phase * math.tau)) * self._amp
            for member in members:
                self._levels[member] = level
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
            f"{self._speed:.2f} Hz · {round(self._amp * 100)}%",
        )

        plot = rect.adjusted(10.0, 20.0, -10.0, -6.0)
        col_w = plot.width() / float(self._BARS)
        grad = QLinearGradient(plot.left(), plot.top(), plot.left(), plot.bottom())
        grad.setColorAt(0.0, qcolor("brand_orange"))
        grad.setColorAt(1.0, qcolor("warm_amber"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        for i, level in enumerate(self._levels):
            if level <= 0:
                continue
            bh = plot.height() * min(1.0, level)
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
        root.setSpacing(4)

        self._preview_bars = _IntensityPreviewBars(self)
        root.addWidget(self._preview_bars)

        self._card = PresetCard(self, accent_color="rhine_teal")
        body = self._card.content_layout()

        form = QGridLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(5)
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)

        def field(row: int, col: int, title: str | QCheckBox, editor: QSpinBox | QDoubleSpinBox) -> None:
            if isinstance(title, str):
                label = QLabel(title, self._card)
                set_widget_semantic_props(label, role="muted", repolish=False)
                label.setBuddy(editor)
            else:
                label = title
            editor.setKeyboardTracking(False)
            # The Windows style reserves extra width for spin arrows inside scroll areas.
            editor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            editor.setMinimumWidth(89)
            form.addWidget(label, row, col)
            form.addWidget(editor, row, col + 1)

        self._speed_spin = QDoubleSpinBox(self._card)
        self._speed_spin.setRange(0.05, 32.0)
        self._speed_spin.setSingleStep(0.1)
        self._speed_spin.setValue(1.0)
        self._speed_spin.valueChanged.connect(lambda v: self.params_changed.emit({"speed_hz": v}))
        field(0, 0, "速度 (Hz)", self._speed_spin)

        self._bpm_spin = QDoubleSpinBox(self._card)
        self._bpm_spin.setRange(20.0, 320.0)
        self._bpm_spin.setValue(120.0)
        self._bpm_spin.valueChanged.connect(lambda v: self.params_changed.emit({"bpm": v}))
        self._bpm_spin.setAccessibleName("节拍 BPM")
        self._bpm_sync = QCheckBox("BPM 同步", self._card)
        self._bpm_sync.setToolTip("按 BPM 同步速度")
        self._bpm_sync.setAccessibleName("BPM 同步")
        self._bpm_sync.toggled.connect(lambda v: self.params_changed.emit({"bpm_sync": v}))
        field(0, 2, self._bpm_sync, self._bpm_spin)

        self._amp_spin = QDoubleSpinBox(self._card)
        self._amp_spin.setRange(0.0, 2.0)
        self._amp_spin.setSingleStep(0.05)
        self._amp_spin.setValue(1.0)
        self._amp_spin.valueChanged.connect(lambda v: self.params_changed.emit({"amplitude": v}))
        field(1, 0, "幅度", self._amp_spin)

        self._phase_spin = QDoubleSpinBox(self._card)
        self._phase_spin.setRange(-1.0, 1.0)
        self._phase_spin.setSingleStep(0.05)
        self._phase_spin.setValue(0.0)
        self._phase_spin.valueChanged.connect(lambda v: self.params_changed.emit({"phase": v}))
        field(1, 2, "相位", self._phase_spin)

        self._wings_spin = QSpinBox(self._card)
        self._wings_spin.setRange(1, 32)
        self._wings_spin.valueChanged.connect(lambda v: self.params_changed.emit({"wings": v}))
        field(2, 0, "翼数", self._wings_spin)
        self._block_spin = QSpinBox(self._card)
        self._block_spin.setRange(1, 64)
        self._block_spin.valueChanged.connect(lambda v: self.params_changed.emit({"block_size": v}))
        field(2, 2, "块大小", self._block_spin)
        flags = QHBoxLayout()
        flags.setSpacing(4)
        self._mirror_chk = QCheckBox("镜像", self._card)
        self._mirror_chk.toggled.connect(lambda v: self.params_changed.emit({"mirror": v}))
        flags.addWidget(self._mirror_chk)
        self._reverse_chk = QCheckBox("反向", self._card)
        self._reverse_chk.toggled.connect(lambda v: self.params_changed.emit({"reverse": v}))
        flags.addWidget(self._reverse_chk)
        form.addLayout(flags, 3, 2, 1, 2)

        self._bake_dur_spin = QDoubleSpinBox(self._card)
        self._bake_dur_spin.setRange(0.5, 120.0)
        self._bake_dur_spin.setValue(4.0)
        field(3, 0, "烘焙 (s)", self._bake_dur_spin)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        self._preview_btn = QPushButton("实时预览", self._card)
        self._preview_btn.setCheckable(True)
        set_widget_semantic_props(self._preview_btn, role="pill", active=False, repolish=False)
        self._preview_btn.toggled.connect(self.preview_toggled.emit)
        actions.addWidget(self._preview_btn)
        body.addLayout(form)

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
        kind = preset.kind if preset is not None else ""
        self._card.set_details(
            preset.name if preset is not None else "请选择预设",
            preset.description if preset is not None else "请从左侧目录选择预设或使用 AI 生成",
            {"builtin": "内置", "data": "数据", "": "待选择"}.get(kind, kind.upper()),
        )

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
        self._speed_spin.setEnabled(not params.bpm_sync)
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
