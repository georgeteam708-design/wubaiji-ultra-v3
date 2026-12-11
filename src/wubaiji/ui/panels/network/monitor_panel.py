"""High-speed Warm-Ivory QPainter 512-channel DMX universe grid, waveform strip & histogram."""

from __future__ import annotations

from collections import deque
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QLinearGradient, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QSplitter,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, ZERO_UNIVERSE_BYTES
from wubaiji.ui.panels.network.viewmodel import MonitorSnapshotMode, MonitorViewModel
from wubaiji.ui.theme.painting import mono_font, paint_canvas_bed, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import (
    BRAND_ORANGE,
    BRAND_ORANGE_INK,
    BRAND_ORANGE_SELECTED,
    CANVAS_PAPER_TOKENS,
    GLASS_TOKENS,
    RHINE_PALETTE,
    evaluate_dmx_heatmap_rgb,
)


def _lerp_color(c0: QColor, c1: QColor, t: float) -> QColor:
    f = max(0.0, min(1.0, float(t)))
    return QColor(
        round(c0.red() + (c1.red() - c0.red()) * f),
        round(c0.green() + (c1.green() - c0.green()) * f),
        round(c0.blue() + (c1.blue() - c0.blue()) * f),
    )


class DmxUniverseGridWidget(QWidget):
    """HiDPI Warm-Ivory QPainter 32x16 512-channel DMX grid (Numeric default + Heatmap toggle)."""

    channel_selected = Signal(int)

    def __init__(self, vm: MonitorViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._values: bytes = ZERO_UNIVERSE_BYTES
        self._peaks: bytes = ZERO_UNIVERSE_BYTES
        self._heatmap_mode = False
        self._show_labels = True
        self._selected_channel: int | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(360, 220)

    def set_heatmap_mode(self, enabled: bool) -> None:
        self._heatmap_mode = bool(enabled)
        self.update()

    def set_show_labels(self, enabled: bool) -> None:
        self._show_labels = bool(enabled)
        self.update()

    @property
    def selected_channel(self) -> int | None:
        return self._selected_channel

    def update_frames(self, values: bytes, peaks: bytes) -> None:
        self._values = values
        self._peaks = peaks
        self.update()

    def _channel_at(self, x: float, y: float) -> int | None:
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        col = int(x * 32.0 / w)
        row = int(y * 16.0 / h)
        if not (0 <= col < 32 and 0 <= row < 16):
            return None
        return row * 32 + col + 1

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            ch = self._channel_at(event.position().x(), event.position().y())
            if ch is not None:
                self._selected_channel = None if self._selected_channel == ch else ch
                self.channel_selected.emit(self._selected_channel or 0)
                self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        ch = self._channel_at(event.position().x(), event.position().y())
        if ch is not None:
            info = self._vm.channel_owner_info(ch)
            owner = f"{info.owner_layer} ({info.owner_source})" if info.owner_layer else "空闲"
            tip = (
                f"CH{info.channel_1based:03d} | 虚拟(Pre-GM): {info.virtual_value} | "
                f"物理(Post-GM): {info.physical_value}\n归属: {owner}"
            )
            QToolTip.showText(event.globalPosition().toPoint(), tip, self)
        super().mouseMoveEvent(event)

    def _cell_colors_ivory(self, val: int, selected: bool) -> tuple[QColor, QColor, QColor]:
        if val > 0:
            t = val / 255.0
            low = QColor(RHINE_PALETTE["selected_soft"])
            mid = QColor(BRAND_ORANGE_SELECTED)
            high = QColor(BRAND_ORANGE)
            fill = _lerp_color(low, mid, t * 2.0) if t < 0.5 else _lerp_color(mid, high, (t - 0.5) * 2.0)
            val_fg = QColor(GLASS_TOKENS["active_ink"]) if val > 185 else QColor(RHINE_PALETTE["ink"])
        else:
            fill = QColor(RHINE_PALETTE["surface_hover"] if selected else CANVAS_PAPER_TOKENS["monitor_cell"])
            val_fg = QColor(RHINE_PALETTE["disabled"])
        border = QColor(BRAND_ORANGE_INK if selected else RHINE_PALETTE["border"])
        return fill, border, val_fg

    def _paint_heatmap_legend(self, painter: QPainter, w: int, h: int) -> None:
        bar_w, bar_h, pad = 84.0, 9.0, 8.0
        x = w - bar_w - pad - 24.0
        y = h - bar_h - pad
        if x <= 32.0 or y <= 16.0:
            return
        painter.save()
        painter.setOpacity(0.85)
        box = QRectF(x - 24.0, y - 4.0, bar_w + 50.0, bar_h + 8.0)
        painter.fillRect(box, QColor(RHINE_PALETTE["panel"]))
        painter.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1))
        painter.drawRect(box)
        grad = QLinearGradient(x, 0.0, x + bar_w, 0.0)
        for idx in range(0, 256, 32):
            grad.setColorAt(idx / 255.0, QColor(*evaluate_dmx_heatmap_rgb(idx)))
        grad.setColorAt(1.0, QColor(*evaluate_dmx_heatmap_rgb(255)))
        painter.fillRect(QRectF(x, y, bar_w, bar_h), grad)
        painter.setFont(mono_font(7))
        painter.setPen(QColor(RHINE_PALETTE["muted"]))
        painter.drawText(QRectF(x - 24.0, y - 1.0, 24.0, bar_h + 2.0), Qt.AlignmentFlag.AlignCenter, "0")
        painter.drawText(QRectF(x + bar_w, y - 1.0, 26.0, bar_h + 2.0), Qt.AlignmentFlag.AlignCenter, "255")
        painter.restore()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = max(1, self.width())
        h = max(1, self.height())
        paint_canvas_bed(painter, QRectF(0.0, 0.0, float(w), float(h)), style="monitor", top_rim=False)

        cols, rows = 32, 16
        cell_w = w / cols
        cell_h = h / rows
        show_peak = self._vm.peak_hold_enabled
        idx_font = mono_font(7)
        val_font = mono_font(8)
        idx_pen = QColor(RHINE_PALETTE["muted"])
        sel_idx_pen = QColor(BRAND_ORANGE_INK)
        peak_pen = QPen(QColor(BRAND_ORANGE), 1.5)

        for idx in range(DMX_CHANNELS_PER_UNIVERSE):
            ch_1 = idx + 1
            r = idx // cols
            c = idx % cols
            val = self._values[idx] if idx < len(self._values) else 0
            pk = self._peaks[idx] if idx < len(self._peaks) else 0
            rect = QRectF(c * cell_w + 1.0, r * cell_h + 1.0, max(1.0, cell_w - 2.0), max(1.0, cell_h - 2.0))
            is_sel = self._selected_channel == ch_1

            if self._heatmap_mode:
                fill = QColor(*evaluate_dmx_heatmap_rgb(val))
                painter.fillRect(rect, fill)
                if is_sel or val >= 230:
                    ring_col = QColor(BRAND_ORANGE_INK if is_sel else RHINE_PALETTE["ink"])
                    painter.setPen(QPen(ring_col, 1.5 if is_sel else 1.0))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRect(rect)
            else:
                fill, border, val_fg = self._cell_colors_ivory(val, is_sel)
                painter.setPen(QPen(border, 1.5 if is_sel else 1.0))
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, 2.5, 2.5)
                if show_peak and pk > 0:
                    peak_y = rect.top() + rect.height() * (1.0 - pk / 255.0)
                    painter.setPen(peak_pen)
                    painter.drawLine(QPointF(rect.left() + 1.0, peak_y), QPointF(rect.right() - 1.0, peak_y))
                if self._show_labels and cell_w >= 20 and cell_h >= 20:
                    painter.setFont(idx_font)
                    painter.setPen(sel_idx_pen if is_sel else idx_pen)
                    idx_rect = rect.adjusted(2.0, 1.0, -2.0, -rect.height() * 0.45)
                    painter.drawText(idx_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, str(ch_1))
                    painter.setFont(val_font)
                    painter.setPen(val_fg)
                    val_rect = rect.adjusted(1.0, rect.height() * 0.36, -1.0, -1.0)
                    painter.drawText(val_rect, Qt.AlignmentFlag.AlignCenter, str(val))
                elif self._show_labels and cell_w >= 14 and cell_h >= 12:
                    painter.setFont(idx_font)
                    painter.setPen(val_fg)
                    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(val))

        if self._heatmap_mode:
            self._paint_heatmap_legend(painter, w, h)
        painter.end()


class DmxWaveStripWidget(QWidget):
    """Warm-Ivory 512-channel dense level bar strip matching v2 monitor bottom strip."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: bytes = ZERO_UNIVERSE_BYTES
        self.setFixedHeight(38)

    def set_values(self, values: bytes) -> None:
        self._values = values
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        rect = QRectF(0.5, 0.5, max(1.0, self.width() - 1.0), max(1.0, self.height() - 1.0))
        painter.fillRect(rect, QColor(RHINE_PALETTE["panel"]))
        painter.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1.0))
        painter.drawRect(rect)

        left_pad = 44.0
        plot_w = max(10.0, rect.width() - left_pad - 6.0)
        base_y = rect.bottom() - 4.0
        usable_h = max(6.0, rect.height() - 8.0)

        painter.setFont(ui_font(7.5))
        painter.setPen(QColor(RHINE_PALETTE["muted"]))
        align_lv = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(4.0, 2.0, left_pad - 6.0, 14.0), align_lv, "OUT")
        painter.drawText(QRectF(4.0, 16.0, left_pad - 6.0, 16.0), align_lv, "512ch")

        idle_pen = QPen(QColor(RHINE_PALETTE["ink"]), 1.0)
        active_pen = QPen(QColor(BRAND_ORANGE), 1.5)
        step = plot_w / DMX_CHANNELS_PER_UNIVERSE
        for i in range(DMX_CHANNELS_PER_UNIVERSE):
            x = left_pad + i * step
            val = self._values[i] if i < len(self._values) else 0
            if val > 0:
                bh = (val / 255.0) * usable_h
                painter.setPen(active_pen)
                painter.drawLine(QPointF(x, base_y), QPointF(x, base_y - bh))
            elif i % 2 == 0:
                painter.setPen(idle_pen)
                painter.drawLine(QPointF(x, base_y), QPointF(x, base_y - 2.0))
        painter.end()


class DmxHistogramWidget(QWidget):
    """Pure Warm-Ivory QPainter 16-bin DMX channel level distribution histogram."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bins: tuple[int, ...] = (512,) + (0,) * 15
        self.setMinimumSize(160, 120)

    def set_bins(self, bins: tuple[int, ...]) -> None:
        self._bins = bins
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = max(1, self.width())
        h = max(1, self.height())
        rect = QRectF(0.0, 0.0, float(w), float(h))
        paint_canvas_bed(painter, rect, style="monitor", top_rim=False)
        painter.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1.0))
        painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        if not self._bins:
            painter.end()
            return
        max_count = max(1, *self._bins)
        n = len(self._bins)
        left_pad = 10.0
        bar_w = max(2.0, (w - left_pad * 2.0) / n)
        base_y = h - 22.0
        usable_h = max(12.0, h - 38.0)

        painter.setPen(QPen(QColor(RHINE_PALETTE["hairline"]), 1.0))
        for frac in (0.25, 0.5, 0.75, 1.0):
            gy = base_y - usable_h * frac
            painter.drawLine(QPointF(left_pad, gy), QPointF(w - left_pad, gy))

        zero_col = QColor(RHINE_PALETTE["disabled"])
        mid_col = QColor(RHINE_PALETTE["rhine_code"])
        hi_col = QColor(RHINE_PALETTE["warm_amber"])
        for idx, count in enumerate(self._bins):
            bh = (count / max_count) * usable_h
            bar_rect = QRectF(left_pad + idx * bar_w + 1.0, base_y - bh, max(2.0, bar_w - 2.0), bh)
            col = zero_col if idx == 0 else (hi_col if idx == n - 1 else mid_col)
            painter.fillRect(bar_rect, col)

        painter.setFont(ui_font(8.0))
        painter.setPen(QColor(RHINE_PALETTE["muted"]))
        painter.drawText(QRectF(8.0, h - 19.0, w - 16.0, 16.0), Qt.AlignmentFlag.AlignCenter, "亮度分布 · 0..255")
        painter.end()


class DmxChannelHistoryWidget(QWidget):
    """Warm-Ivory 10s rolling sparkline for the selected DMX channel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._samples: deque[int] = deque([0] * 80, maxlen=80)
        self._channel: int | None = None
        self.setMinimumSize(160, 86)

    def push_sample(self, channel_1based: int | None, value: int) -> None:
        if channel_1based != self._channel:
            self._channel = channel_1based
            self._samples = deque([0] * 80, maxlen=80)
        self._samples.append(max(0, min(255, int(value))))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = max(1, self.width())
        h = max(1, self.height())
        rect = QRectF(0.0, 0.0, float(w), float(h))
        paint_canvas_bed(painter, rect, style="monitor", top_rim=False)
        painter.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1.0))
        painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        left, top, right, bot = 8.0, 18.0, float(w) - 8.0, float(h) - 8.0
        span_w = max(4.0, right - left)
        span_h = max(4.0, bot - top)

        painter.setFont(ui_font(8.0))
        painter.setPen(QColor(RHINE_PALETTE["muted"]))
        title = f"CH{self._channel:03d} 历史 (10s)" if self._channel else "选中通道历史 (10s)"
        align_lv = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(left, 2.0, span_w, 14.0), align_lv, title)

        if self._channel and self._samples:
            pts = [
                QPointF(left + (i / max(1, len(self._samples) - 1)) * span_w, bot - (v / 255.0) * span_h)
                for i, v in enumerate(self._samples)
            ]
            fill_path = QPainterPath(QPointF(left, bot))
            for pt in pts:
                fill_path.lineTo(pt)
            fill_path.lineTo(QPointF(pts[-1].x(), bot))
            fill_path.closeSubpath()
            fill_col = QColor(BRAND_ORANGE_SELECTED)
            fill_col.setAlpha(85)
            painter.fillPath(fill_path, fill_col)

            line_path = QPainterPath(pts[0])
            for pt in pts[1:]:
                line_path.lineTo(pt)
            painter.setPen(QPen(QColor(BRAND_ORANGE_INK), 1.75))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(line_path)
        painter.end()


class MonitorPanel(QWidget):
    """Warm-Ivory DMX Universe Monitor with pre/post-GM, heatmap toggle, wave strip & histogram."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = MonitorViewModel(
            mixer=getattr(ctx, "mixer", None),
            session=getattr(ctx, "session", None),
        )
        self.setObjectName("workspace_monitor")
        self.setWindowTitle("输出监视")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()

        self._timer = QTimer(self)
        self._timer.setInterval(50)  # 20Hz read-only UI snapshot refresh
        self._timer.timeout.connect(self.refresh)
        self._unsub = self._vm.subscribe(self.refresh)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._timer.stop()
        self._unsub()
        self._vm.dispose()
        super().closeEvent(event)

    def _make_pill_toggle(self, text: str, checked: bool = False) -> QToolButton:
        btn = QToolButton(self)
        btn.setText(text)
        btn.setCheckable(True)
        btn.setChecked(checked)
        set_widget_semantic_props(btn, role="pill", repolish=False)
        return btn

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        bar.addWidget(QLabel("域 Universe:", self))
        self._uni_spin = QSpinBox(self)
        self._uni_spin.setRange(1, 63999)
        self._uni_spin.valueChanged.connect(self._on_universe_changed)
        bar.addWidget(self._uni_spin)

        self._mode_combo = QComboBox(self)
        self._mode_combo.addItem("虚拟混音 (Pre-GM)", MonitorSnapshotMode.VIRTUAL_PRE_GM)
        self._mode_combo.addItem("物理输出 (Post-GM)", MonitorSnapshotMode.PHYSICAL_POST_GM)
        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        bar.addWidget(self._mode_combo)
        bar.addStretch(1)

        self._freeze_btn = self._make_pill_toggle("冻结", False)
        self._freeze_btn.toggled.connect(self._vm.set_frozen)
        bar.addWidget(self._freeze_btn)

        self._labels_btn = self._make_pill_toggle("标注", True)
        self._labels_btn.toggled.connect(self._on_labels_toggled)
        bar.addWidget(self._labels_btn)

        self._peak_btn = self._make_pill_toggle("峰值", False)
        self._peak_btn.toggled.connect(self._on_peak_toggled)
        bar.addWidget(self._peak_btn)

        self._heatmap_btn = self._make_pill_toggle("热图", False)
        self._heatmap_btn.toggled.connect(self._on_heatmap_toggled)
        bar.addWidget(self._heatmap_btn)

        reset_pk = QPushButton("清峰值", self)
        set_widget_semantic_props(reset_pk, role="pill", repolish=False)
        reset_pk.clicked.connect(self._on_reset_peaks)
        bar.addWidget(reset_pk)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        left_box = QWidget(splitter)
        left_lay = QVBoxLayout(left_box)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(4)
        self._grid = DmxUniverseGridWidget(self._vm, left_box)
        self._grid.channel_selected.connect(self._on_channel_selected)
        left_lay.addWidget(self._grid, 1)
        self._wave_strip = DmxWaveStripWidget(left_box)
        left_lay.addWidget(self._wave_strip)
        splitter.addWidget(left_box)

        right_box = QWidget(splitter)
        set_widget_semantic_props(right_box, role="card", repolish=False)
        right_lay = QVBoxLayout(right_box)
        right_lay.setContentsMargins(6, 6, 6, 6)
        right_lay.setSpacing(6)
        self._hist = DmxHistogramWidget(right_box)
        right_lay.addWidget(self._hist, 1)
        self._history_plot = DmxChannelHistoryWidget(right_box)
        right_lay.addWidget(self._history_plot)
        splitter.addWidget(right_box)
        splitter.setSizes([540, 200])
        root.addWidget(splitter, 1)

        self._footer_lbl = QLabel("未选择通道 | min 0 | max 0 | avg 0.0 | 活动 0/512", self)
        set_widget_semantic_props(self._footer_lbl, role="readout", repolish=False)
        root.addWidget(self._footer_lbl)

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event: Any) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _on_universe_changed(self, uni: int) -> None:
        self._vm.set_universe(uni)
        self.refresh()

    def _on_mode_changed(self) -> None:
        mode = self._mode_combo.currentData()
        if isinstance(mode, MonitorSnapshotMode):
            self._vm.set_snapshot_mode(mode)
            self.refresh()

    def _on_labels_toggled(self, enabled: bool) -> None:
        self._grid.set_show_labels(enabled)

    def _on_heatmap_toggled(self, enabled: bool) -> None:
        self._grid.set_heatmap_mode(enabled)

    def _on_peak_toggled(self, enabled: bool) -> None:
        self._vm.set_peak_hold_enabled(enabled)
        self.refresh()

    def _on_reset_peaks(self) -> None:
        self._vm.reset_peaks()
        self.refresh()

    def _on_channel_selected(self, _ch: int) -> None:
        self.refresh()

    def refresh(self) -> None:
        values = self._vm.refresh_from_mixer()
        self._grid.update_frames(values, self._vm.peak_values())
        self._wave_strip.set_values(values)
        self._hist.set_bins(self._vm.histogram(16))

        sel_ch = self._grid.selected_channel
        sel_val = values[sel_ch - 1] if (sel_ch is not None and 1 <= sel_ch <= len(values)) else 0
        self._history_plot.push_sample(sel_ch, sel_val)

        if values:
            vmin = min(values)
            vmax = max(values)
            avg = sum(values) / len(values)
            active = sum(1 for v in values if v > 0)
        else:
            vmin, vmax, avg, active = 0, 0, 0.0, 0
        sel_txt = f"CH{sel_ch:03d}={sel_val}" if sel_ch else "未选择通道"
        self._footer_lbl.setText(f"{sel_txt} | min {vmin} | max {vmax} | avg {avg:.1f} | 活动 {active}/512")
