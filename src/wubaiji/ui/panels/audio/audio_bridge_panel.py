"""AudioBridgePanel cleanly replacing legacy 2,786-LOC audio_bridge_panel.py."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, override

from PySide6.QtCore import QRectF, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QHideEvent, QPainter, QPaintEvent, QPen, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.domain.audio import AUDIO_INSTRUMENTS, AUDIO_MOD_SOURCE_KEYS
from wubaiji.ui.panels.audio.viewmodel import (
    BRIDGE_DOMAINS,
    FFT_BAND_NAMES,
    AudioBridgeViewModel,
    make_audio_bus_handler,
)
from wubaiji.ui.qt_bridge import QtEventBridge
from wubaiji.ui.theme.painting import paint_canvas_bed, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE, BRAND_ORANGE_SELECTED, RHINE_PALETTE


def _populate_mapping_list(
    list_widget: QListWidget,
    rows: Sequence[tuple[str, str]],
    on_delete: Callable[[str], None],
) -> None:
    """Populate a QListWidget with semantic Warm-Ivory rows carrying per-mapping delete buttons."""
    list_widget.clear()
    for row_id, label_text in rows:
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, row_id)
        item.setToolTip(label_text)

        row_w = QWidget(list_widget)
        set_widget_semantic_props(row_w, role="channel_row", repolish=False)
        row_lay = QHBoxLayout(row_w)
        row_lay.setContentsMargins(6, 2, 4, 2)
        row_lay.setSpacing(6)

        lbl = QLabel(label_text, row_w)
        set_widget_semantic_props(lbl, role="channel_name", repolish=False)
        row_lay.addWidget(lbl, 1)

        del_btn = QPushButton("删除", row_w)
        set_widget_semantic_props(del_btn, role="pill", variant="danger", repolish=False)
        del_btn.setProperty("mapping_id", row_id)
        del_btn.clicked.connect(lambda _checked=False, mid=row_id: on_delete(mid))
        row_lay.addWidget(del_btn)

        item.setSizeHint(row_w.sizeHint().expandedTo(QSize(0, 28)))
        list_widget.addItem(item)
        list_widget.setItemWidget(item, row_w)


class _FftBandPreviewStrip(QWidget):
    """Warm-Ivory 8-band FFT energy strip for AudioBridge domain tabs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._energies: tuple[float, ...] = (0.0,) * len(FFT_BAND_NAMES)
        self.setFixedHeight(44)

    @property
    def energies(self) -> tuple[float, ...]:
        return self._energies

    def set_energies(self, energies: tuple[float, ...]) -> None:
        self._energies = energies
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = max(1, self.width()), max(1, self.height())
        rect = QRectF(0.0, 0.0, float(w), float(h))
        paint_canvas_bed(p, rect, style="monitor", top_rim=False)
        p.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1.0))
        p.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        n = len(FFT_BAND_NAMES)
        slot_w = max(8.0, (w - 12.0) / n)
        p.setFont(ui_font(7.0))
        for i, name in enumerate(FFT_BAND_NAMES):
            val = max(0.0, min(1.0, self._energies[i] if i < len(self._energies) else 0.0))
            bx = 6.0 + i * slot_w + 2.0
            bw = max(4.0, slot_w - 4.0)
            bar_area = h - 18.0
            p.fillRect(QRectF(bx, 4.0, bw, bar_area), QColor(RHINE_PALETTE["track_bg"]))
            if val > 0.01:
                fh = bar_area * val
                bar_col = QColor(BRAND_ORANGE if val > 0.65 else BRAND_ORANGE_SELECTED)
                p.fillRect(QRectF(bx, 4.0 + bar_area - fh, bw, fh), bar_col)
            p.setPen(QColor(RHINE_PALETTE["muted"]))
            short = name.split(" ", 1)[0]
            p.drawText(QRectF(bx, h - 14.0, bw, 12.0), Qt.AlignmentFlag.AlignCenter, short)
        p.end()


class _DomainBridgeTab(QWidget):
    """Per-domain (lighting / pump / motor / valve) FFT band + onset trigger tab."""

    def __init__(self, domain: str, vm: AudioBridgeViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._domain = domain
        self._vm = vm
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        self._enable_chk = QCheckBox(f"启用 {domain} 音频响应", self)
        self._enable_chk.toggled.connect(lambda on: self._vm.set_domain_enabled(self._domain, on))
        top.addWidget(self._enable_chk)
        top.addStretch(1)
        lay.addLayout(top)

        # FFT band add bar
        band_bar = QHBoxLayout()
        self._band_combo = QComboBox(self)
        for i, name in enumerate(FFT_BAND_NAMES):
            self._band_combo.addItem(name, i)
        band_bar.addWidget(self._band_combo)

        self._gain_spin = QDoubleSpinBox(self)
        self._gain_spin.setRange(0.1, 5.0)
        self._gain_spin.setValue(1.0)
        band_bar.addWidget(self._gain_spin)

        add_band = QPushButton("添加频段路由", self)
        set_widget_semantic_props(add_band, role="pill", variant="primary", repolish=False)
        add_band.clicked.connect(self._add_band)
        band_bar.addWidget(add_band)
        lay.addLayout(band_bar)

        self._fft_strip = _FftBandPreviewStrip(self)
        lay.addWidget(self._fft_strip)

        self._band_list = QListWidget(self)
        lay.addWidget(self._band_list, 1)

        # Onset trigger add bar
        onset_bar = QHBoxLayout()
        self._inst_combo = QComboBox(self)
        self._inst_combo.addItems(list(AUDIO_INSTRUMENTS))
        onset_bar.addWidget(self._inst_combo)

        self._action_combo = QComboBox(self)
        self._action_combo.addItems(["flash", "pulse", "next_cue", "bump_dimmer"])
        onset_bar.addWidget(self._action_combo)

        add_onset = QPushButton("添加起音触发", self)
        set_widget_semantic_props(add_onset, role="pill", repolish=False)
        add_onset.clicked.connect(self._add_onset)
        onset_bar.addWidget(add_onset)
        lay.addLayout(onset_bar)

        self._onset_list = QListWidget(self)
        lay.addWidget(self._onset_list, 1)

    def set_fft_energies(self, energies: tuple[float, ...]) -> None:
        self._fft_strip.set_energies(energies)

    def refresh(self) -> None:
        with QSignalBlocker(self._enable_chk):
            self._enable_chk.setChecked(self._vm.is_domain_enabled(self._domain))

        band_rows = [
            (r.route_id, f"{r.band_name} → {r.target_param} (gain={r.gain:.2f})")
            for r in self._vm.list_band_routes(self._domain)
        ]
        _populate_mapping_list(self._band_list, band_rows, self._remove_band)

        onset_rows = [
            (t.trigger_id, f"{t.instrument} → {t.action} (sens={t.sensitivity:.2f})")
            for t in self._vm.list_onset_triggers(self._domain)
        ]
        _populate_mapping_list(self._onset_list, onset_rows, self._remove_onset)
        self._fft_strip.set_energies(self._vm.fft_energies)

    def _add_band(self) -> None:
        idx = int(self._band_combo.currentData() or 0)
        self._vm.add_band_route(
            band_index=idx,
            target_domain=self._domain,
            gain=self._gain_spin.value(),
        )
        self.refresh()

    def _remove_band(self, route_id: str) -> None:
        if self._vm.remove_band_route(route_id):
            self.refresh()

    def _add_onset(self) -> None:
        self._vm.add_onset_trigger(
            instrument=self._inst_combo.currentText(),
            target_domain=self._domain,
            action=self._action_combo.currentText(),
        )
        self.refresh()

    def _remove_onset(self, trigger_id: str) -> None:
        if self._vm.remove_onset_trigger(trigger_id):
            self.refresh()


class AudioBridgePanel(QWidget):
    """Music-to-Effect Bridge & Audio Modulation assignments panel."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = AudioBridgeViewModel(
            session=getattr(ctx, "session", None),
            events=getattr(ctx, "events", None),
            audio_engine=getattr(ctx, "audio", None),
        )
        self._closed = False
        self._domain_tabs: list[_DomainBridgeTab] = []
        self._event_bridge = QtEventBridge(getattr(ctx, "events", None), parent=self)
        self._event_unsubs: list[Callable[[], None]] = []
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(50)
        self._poll_timer.timeout.connect(self._poll_live_audio)
        self.setObjectName("workspace_audio_mod_editor")
        self.setWindowTitle("音频调制编辑")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self._meter_unsub = self._vm.subscribe_meters(self._refresh_meters)
        self._bind_event_bus()
        self.refresh()

    @property
    def view_model(self) -> AudioBridgeViewModel:
        return self._vm

    def _bind_event_bus(self) -> None:
        for topic in ("audio.structure_event", "audio.structure_events", "audio.features_ready", "playback.telemetry"):
            unsub = self._event_bridge.subscribe(topic, make_audio_bus_handler(self._vm, topic))
            self._event_unsubs.append(unsub)

    def _poll_live_audio(self) -> None:
        if self._closed:
            return
        audio = self._vm.audio_engine
        if audio is not None and hasattr(audio, "is_playing") and audio.is_playing():
            self._vm.poll_live_structure()

    def _refresh_meters(self) -> None:
        energies = self._vm.fft_energies
        for tab in self._domain_tabs:
            tab.set_fft_energies(energies)

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._closed and not self._poll_timer.isActive():
            self._poll_timer.start()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._poll_timer.stop()
        super().hideEvent(event)

    @override
    def closeEvent(self, event: Any) -> None:
        self._closed = True
        self._poll_timer.stop()
        for unsub in self._event_unsubs:
            unsub()
        self._event_unsubs.clear()
        self._event_bridge.close()
        self._unsub()
        self._meter_unsub()
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        tabs = QTabWidget(self)
        set_widget_semantic_props(tabs, role="subtabs", repolish=False)
        for domain, title in zip(BRIDGE_DOMAINS, ("灯光", "水泵", "电机", "阀门"), strict=True):
            page = _DomainBridgeTab(domain, self._vm, tabs)
            self._domain_tabs.append(page)
            tabs.addTab(page, title)

        mod_page = QWidget(tabs)
        mod_lay = QVBoxLayout(mod_page)
        mod_bar = QHBoxLayout()
        self._mod_src = QComboBox(mod_page)
        self._mod_src.addItems(list(AUDIO_MOD_SOURCE_KEYS))
        mod_bar.addWidget(QLabel("调制源:", mod_page))
        mod_bar.addWidget(self._mod_src)

        self._mod_kind = QComboBox(mod_page)
        self._mod_kind.addItems(["slice", "accent", "motion", "color"])
        mod_bar.addWidget(self._mod_kind)

        self._mod_wet = QDoubleSpinBox(mod_page)
        self._mod_wet.setRange(0.0, 1.0)
        self._mod_wet.setSingleStep(0.1)
        self._mod_wet.setValue(1.0)
        mod_bar.addWidget(QLabel("Wet:", mod_page))
        mod_bar.addWidget(self._mod_wet)

        add_mod = QPushButton("添加调制分配", mod_page)
        set_widget_semantic_props(add_mod, role="pill", variant="primary", repolish=False)
        add_mod.clicked.connect(self._add_mod_rule)
        mod_bar.addWidget(add_mod)
        mod_lay.addLayout(mod_bar)

        self._mod_list = QListWidget(mod_page)
        mod_lay.addWidget(self._mod_list, 1)
        tabs.addTab(mod_page, "自动调制分配")
        root.addWidget(tabs, 1)

    def refresh(self) -> None:
        for tab in self._domain_tabs:
            tab.refresh()
        mod_rows = [
            (rule.id, f"[{rule.kind}] {rule.source} → {', '.join(rule.targets)} (wet={rule.wet:.2f})")
            for rule in self._vm.list_modulation_rules()
        ]
        _populate_mapping_list(self._mod_list, mod_rows, self._remove_mod_rule)

    def _add_mod_rule(self) -> None:
        self._vm.add_modulation_rule(
            kind=self._mod_kind.currentText(),
            source=self._mod_src.currentText(),
            wet=self._mod_wet.value(),
        )
        self.refresh()

    def _remove_mod_rule(self, rule_id: str) -> None:
        if self._vm.remove_modulation_rule(rule_id):
            self.refresh()
