"""GlobalAudioSourceBar: device selector, WASAPI loopback, file loader, VU meter, beat/BPM & beat_this."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, override

import shiboken6
from PySide6.QtCore import QObject, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QHideEvent, QPainter, QPaintEvent, QPen, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QWidget,
)

from wubaiji.ui.panels.audio.viewmodel import (
    AudioSourceMode,
    AudioSourceViewModel,
    apply_audio_bus_event,
    make_audio_bus_handler,
)
from wubaiji.ui.qt_bridge import QtEventBridge
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import GLASS_TOKENS, RHINE_PALETTE


class VuMeterWidget(QWidget):
    """Lightweight Warm-Ivory HiDPI QPainter stereo/mono VU meter with peak hold."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._level = 0.0
        self._peak = 0.0
        self.setFixedSize(96, 14)

    @property
    def level(self) -> float:
        return self._level

    @property
    def peak(self) -> float:
        return self._peak

    def set_levels(self, level: float, peak: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))
        self._peak = max(0.0, min(1.0, float(peak)))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        _ = event
        p = QPainter(self)
        w, h = self.width(), self.height()
        rect = QRectF(0.5, 0.5, max(1.0, w - 1.0), max(1.0, h - 1.0))
        p.fillRect(rect, QColor(RHINE_PALETTE["track_bg"]))
        p.setPen(QPen(QColor(RHINE_PALETTE["border"]), 1.0))
        p.drawRect(rect)
        bar_w = int(self._level * max(0, w - 2))
        if bar_w > 0:
            g_w = min(bar_w, int((w - 2) * 0.7))
            p.fillRect(1, 1, g_w, h - 2, QColor(GLASS_TOKENS["fl_meter_lo"]))
            if bar_w > g_w:
                y_w = min(bar_w - g_w, int((w - 2) * 0.2))
                p.fillRect(1 + g_w, 1, y_w, h - 2, QColor(GLASS_TOKENS["fl_meter_mid"]))
                if bar_w > g_w + y_w:
                    p.fillRect(1 + g_w + y_w, 1, bar_w - g_w - y_w, h - 2, QColor(GLASS_TOKENS["fl_meter_hi"]))
        if self._peak > 0.01:
            px = 1 + int(self._peak * (w - 2))
            p.setPen(QPen(QColor(RHINE_PALETTE["ink"]), 1.5))
            p.drawLine(px, 1, px, h - 2)
        p.end()


class _AnalyzeSignals(QObject):
    done = Signal(int, object, str)
    received = Signal(int, object)


class _BeatThisTask(QRunnable):
    """Background MIR runner; emits features back to GUI thread without mutating VM or EventBus."""

    def __init__(self, audio_engine: Any, path: str, signals: _AnalyzeSignals, *, generation: int = 0) -> None:
        super().__init__()
        self._audio = audio_engine
        self._path = path
        self._signals = signals
        self._generation = generation

    def run(self) -> None:
        if not self._path or self._audio is None or not hasattr(self._audio, "extract_features"):
            if shiboken6.isValid(self._signals):
                self._signals.done.emit(self._generation, None, "未指定音频文件或音频引擎不可用")
            return
        try:
            feats = self._audio.extract_features(self._path, use_neural=True)
            if shiboken6.isValid(self._signals):
                self._signals.done.emit(self._generation, feats, "")
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            if shiboken6.isValid(self._signals):
                self._signals.done.emit(self._generation, None, f"beat_this 分析失败: {exc}")


class GlobalAudioSourceBar(QWidget):
    """Global audio source switcher, WASAPI loopback toggle, VU meter, BPM readout, and beat_this."""

    source_changed = Signal(str)
    analysis_finished = Signal(str)

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = AudioSourceViewModel(
            audio_engine=getattr(ctx, "audio", None),
            session=getattr(ctx, "session", None),
            events=getattr(ctx, "events", None),
        )
        self._closed = False
        self._signals = _AnalyzeSignals(self)
        self._signals.done.connect(self._on_analyze_done)
        self._signals.received.connect(self._on_features_received)
        self._event_bridge = QtEventBridge(getattr(ctx, "events", None), parent=self)
        self._event_unsubs: list[Callable[[], None]] = []
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(50)
        self._poll_timer.timeout.connect(self._poll_live_audio)
        self.setObjectName("global_audio_source_bar")
        self._build_ui()
        self._unsub = self._vm.subscribe(self.refresh)
        self._bind_event_bus()
        self.refresh()

    @property
    def view_model(self) -> AudioSourceViewModel:
        return self._vm

    def _bind_event_bus(self) -> None:
        for topic in ("audio.structure_event", "audio.structure_events", "playback.telemetry"):
            unsub = self._event_bridge.subscribe(topic, make_audio_bus_handler(self._vm, topic))
            self._event_unsubs.append(unsub)
        bus = self._event_bridge.event_bus
        if bus is not None:
            self._event_unsubs.append(bus.subscribe("audio.features_ready", self._forward_features))

    def _forward_features(self, payload: object) -> None:
        # Stamp incoming results before crossing the GUI queue, including our own publication.
        if not self._closed and shiboken6.isValid(self._signals):
            self._signals.received.emit(self._vm.source_generation, payload)

    def _on_features_received(self, generation: int, payload: object) -> None:
        if not self._closed and generation == self._vm.source_generation:
            apply_audio_bus_event(self._vm, "audio.features_ready", payload)

    def _poll_live_audio(self) -> None:
        if self._closed:
            return
        audio = self._vm.audio_engine
        is_live_mode = self._vm.mode in (AudioSourceMode.MICROPHONE, AudioSourceMode.WASAPI_LOOPBACK)
        is_playing = bool(audio is not None and hasattr(audio, "is_playing") and audio.is_playing())
        if is_live_mode or is_playing:
            self._vm.poll_live_structure()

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
        self._vm.dispose()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(6)

        self._mode_combo = QComboBox(self)
        self._mode_combo.addItem("时间线文件", AudioSourceMode.FILE)
        self._mode_combo.addItem("麦克风输入", AudioSourceMode.MICROPHONE)
        self._mode_combo.addItem("WASAPI 内录", AudioSourceMode.WASAPI_LOOPBACK)
        self._mode_combo.addItem("模拟信号", AudioSourceMode.SIMULATE)
        self._mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        lay.addWidget(self._mode_combo)

        self._device_combo = QComboBox(self)
        for dev in self._vm.list_devices():
            self._device_combo.addItem(dev.name, dev.device_id)
        self._device_combo.currentIndexChanged.connect(
            lambda: self._vm.select_device(str(self._device_combo.currentData() or ""))
        )
        lay.addWidget(self._device_combo)

        self._loopback_chk = QCheckBox("WASAPI Loopback", self)
        self._loopback_chk.toggled.connect(self._on_loopback_toggled)
        lay.addWidget(self._loopback_chk)

        load_btn = QPushButton("载入音频…", self)
        set_widget_semantic_props(load_btn, role="pill", repolish=False)
        load_btn.clicked.connect(self._choose_file)
        lay.addWidget(load_btn)

        lay.addWidget(QLabel("增益:", self))
        self._gain_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._gain_slider.setRange(-24, 24)
        self._gain_slider.setValue(0)
        self._gain_slider.setFixedWidth(72)
        self._gain_slider.valueChanged.connect(lambda v: self._vm.set_gain_db(float(v)))
        lay.addWidget(self._gain_slider)

        self._vu = VuMeterWidget(self)
        lay.addWidget(self._vu)

        self._bpm_lbl = QLabel("120.0 BPM", self)
        set_widget_semantic_props(self._bpm_lbl, role="readout", repolish=False)
        lay.addWidget(self._bpm_lbl)

        self._analyze_btn = QPushButton("beat_this 分析 (<5s)", self)
        set_widget_semantic_props(self._analyze_btn, role="pill", repolish=False)
        self._analyze_btn.clicked.connect(self._run_beat_this)
        lay.addWidget(self._analyze_btn)

        self._status_lbl = QLabel("就绪", self)
        set_widget_semantic_props(self._status_lbl, role="status_label", repolish=False)
        lay.addWidget(self._status_lbl)

    def refresh(self) -> None:
        self._analyze_btn.setEnabled(not self._vm.analyzing)
        self._vu.set_levels(self._vm.vu_level, self._vm.vu_peak)
        self._bpm_lbl.setText(f"{self._vm.bpm:.1f} BPM · {self._vm.section_label}")
        self._status_lbl.setText(self._vm.status_text)

    def _on_mode_changed(self) -> None:
        mode = self._mode_combo.currentData()
        if isinstance(mode, AudioSourceMode):
            self._vm.set_mode(mode)
            self._loopback_chk.blockSignals(True)
            self._loopback_chk.setChecked(self._vm.wasapi_loopback)
            self._loopback_chk.blockSignals(False)
            self.source_changed.emit(mode.value)

    def _on_loopback_toggled(self, checked: bool) -> None:
        self._vm.set_wasapi_loopback(checked)
        idx = self._mode_combo.findData(self._vm.mode)
        if idx >= 0:
            self._mode_combo.blockSignals(True)
            self._mode_combo.setCurrentIndex(idx)
            self._mode_combo.blockSignals(False)
        self.source_changed.emit(self._vm.mode.value)

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择音频文件",
            "",
            "Audio Files (*.wav *.mp3 *.flac *.ogg *.m4a);;All Files (*)",
        )
        if path:
            self._vm.load_audio_file(path)
            self._mode_combo.setCurrentIndex(self._mode_combo.findData(self._vm.mode))

    def _run_beat_this(self) -> None:
        if not self._vm.loaded_path:
            self._choose_file()
        if not self._vm.loaded_path:
            return
        self._vm.begin_analysis("正在运行 beat_this 节拍与乐段分析…")
        task = _BeatThisTask(
            self._vm.audio_engine, self._vm.loaded_path, self._signals, generation=self._vm.source_generation
        )
        QThreadPool.globalInstance().start(task)

    def _on_analyze_done(self, generation: int, feats: Any, error_message: str) -> None:
        if self._closed or generation != self._vm.source_generation:
            return
        self._vm.apply_analyzed_features(feats, error_message=error_message)
        self.analysis_finished.emit(self._vm.status_text)
