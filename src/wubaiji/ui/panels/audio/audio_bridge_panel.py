"""AudioBridgePanel cleanly replacing legacy 2,786-LOC audio_bridge_panel.py."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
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
)
from wubaiji.ui.theme.painting import paint_canvas_bed, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import BRAND_ORANGE, BRAND_ORANGE_SELECTED, RHINE_PALETTE


class _FftBandPreviewStrip(QWidget):
    """Warm-Ivory 8-band FFT energy strip for AudioBridge domain tabs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._energies: tuple[float, ...] = (0.0,) * len(FFT_BAND_NAMES)
        self.setFixedHeight(44)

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

    def refresh(self) -> None:
        self._enable_chk.blockSignals(True)
        self._enable_chk.setChecked(self._vm.is_domain_enabled(self._domain))
        self._enable_chk.blockSignals(False)

        self._band_list.clear()
        for r in self._vm.list_band_routes(self._domain):
            it = QListWidgetItem(f"{r.band_name} → {r.target_param} (gain={r.gain:.2f})")
            it.setData(Qt.ItemDataRole.UserRole, r.route_id)
            self._band_list.addItem(it)

        self._onset_list.clear()
        for t in self._vm.list_onset_triggers(self._domain):
            it = QListWidgetItem(f"{t.instrument} → {t.action} (sens={t.sensitivity:.2f})")
            it.setData(Qt.ItemDataRole.UserRole, t.trigger_id)
            self._onset_list.addItem(it)

    def _add_band(self) -> None:
        idx = int(self._band_combo.currentData() or 0)
        self._vm.add_band_route(
            band_index=idx,
            target_domain=self._domain,
            gain=self._gain_spin.value(),
        )
        self.refresh()

    def _add_onset(self) -> None:
        self._vm.add_onset_trigger(
            instrument=self._inst_combo.currentText(),
            target_domain=self._domain,
            action=self._action_combo.currentText(),
        )
        self.refresh()


class AudioBridgePanel(QWidget):
    """Music-to-Effect Bridge & Audio Modulation assignments panel."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = AudioBridgeViewModel(session=getattr(ctx, "session", None))
        self._domain_tabs: list[_DomainBridgeTab] = []
        self.setObjectName("workspace_audio_mod_editor")
        self.setWindowTitle("音频调制编辑")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self.refresh()

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        self._unsub()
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
        self._mod_list.clear()
        for rule in self._vm.list_modulation_rules():
            self._mod_list.addItem(f"[{rule.kind}] {rule.source} → {', '.join(rule.targets)} (wet={rule.wet:.2f})")

    def _add_mod_rule(self) -> None:
        self._vm.add_modulation_rule(
            kind=self._mod_kind.currentText(),
            source=self._mod_src.currentText(),
            wet=self._mod_wet.value(),
        )
        self.refresh()
