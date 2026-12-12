"""Pure headless ViewModels for GlobalAudioSourceBar, AudioBridgePanel, and AudioModDrawPanel.

STRICTLY ZERO PySide6 / Qt imports.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import msgspec

from wubaiji.domain.audio import (
    AUDIO_INSTRUMENTS,
    AUDIO_MOD_SOURCE_KEYS,
    MUSIC_SECTION_LABELS,
    AudioFeatures,
    AudioModulationRule,
    BeatGrid,
    MusicStructureEvent,
)
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import AudioBridgeDoc, AudioModulationDoc
from wubaiji.ui.panels.audio._vm_mod_draw import (
    AudioModDrawViewModel,
    CurveSamplePoint,
    simplify_curve_points,
)


class AudioSourceMode(StrEnum):
    FILE = "file"
    MICROPHONE = "microphone"
    WASAPI_LOOPBACK = "wasapi_loopback"
    SIMULATE = "simulate"


@dataclass(frozen=True, slots=True)
class AudioDeviceItem:
    device_id: str
    name: str
    is_loopback: bool = False
    sample_rate: int = 48000


@dataclass(frozen=True, slots=True)
class FftBandRoute:
    route_id: str
    band_index: int  # 0..7
    band_name: str
    target_domain: str  # lighting | pump | motor | valve
    target_param: str
    gain: float = 1.0
    threshold: float = 0.05
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class OnsetTriggerRule:
    trigger_id: str
    instrument: str  # kick | snare | hihat | bass | melody | pad
    target_domain: str
    action: str  # flash | pulse | next_cue | bump_dimmer
    sensitivity: float = 0.6
    enabled: bool = True


FFT_BAND_NAMES: tuple[str, ...] = (
    "Sub (20-60Hz)",
    "Bass (60-250Hz)",
    "Low-Mid (250-500Hz)",
    "Mid (500-2kHz)",
    "Upper-Mid (2-4kHz)",
    "Presence (4-6kHz)",
    "Brilliance (6-12kHz)",
    "Air (12-20kHz)",
)

BRIDGE_DOMAINS: tuple[str, ...] = ("lighting", "pump", "motor", "valve")


def _normalize_fft_bands(bands: Sequence[float] | None, gain_lin: float = 1.0) -> tuple[float, ...]:
    """Clamp and pad/truncate an audio spectrum band sequence to 8 normalized energies."""
    n = len(FFT_BAND_NAMES)
    raw = tuple(bands) if bands else ()
    return tuple(max(0.0, min(1.0, float(raw[i]) * gain_lin)) if i < len(raw) else 0.0 for i in range(n))


def apply_audio_bus_event(vm: Any, topic: str, payload: Any) -> bool:
    """Dispatch a GUI-thread EventBus payload onto `AudioSourceViewModel` or `AudioBridgeViewModel`."""
    if topic == "audio.structure_event" and isinstance(payload, MusicStructureEvent):
        vm.ingest_structure_event(payload)
        return True
    if topic == "audio.structure_events" and isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
        latest = next((ev for ev in reversed(payload) if isinstance(ev, MusicStructureEvent)), None)
        if latest is not None:
            vm.ingest_structure_event(latest)
            return True
        return False
    if topic == "audio.features_ready" and isinstance(payload, AudioFeatures):
        if getattr(vm, "features", None) is not payload and hasattr(vm, "ingest_features"):
            vm.ingest_features(payload)
            return True
        return False
    if topic == "playback.telemetry":
        audio = getattr(vm, "audio_engine", None)
        is_playing = bool(audio is not None and hasattr(audio, "is_playing") and audio.is_playing())
        if is_playing and hasattr(vm, "poll_live_structure"):
            return vm.poll_live_structure() is not None
    return False


def make_audio_bus_handler(vm: Any, topic: str) -> Callable[[Any], None]:
    """Create a typed `Callable[[Any], None]` EventBus callback for `QtEventBridge.subscribe`."""

    def _handle(payload: Any) -> None:
        apply_audio_bus_event(vm, topic, payload)

    return _handle


class AudioSourceViewModel:
    """Headless ViewModel for GlobalAudioSourceBar (devices, loopback, VU, BPM, beat_this)."""

    def __init__(self, audio_engine: Any = None, session: Any = None, events: Any = None) -> None:
        self._audio = audio_engine
        self._session = session
        self._events = events
        self._mode: AudioSourceMode = AudioSourceMode.FILE
        self._devices: list[AudioDeviceItem] = [
            AudioDeviceItem("default_in", "默认音频输入", is_loopback=False),
            AudioDeviceItem("wasapi_loopback", "系统回采 (WASAPI Loopback)", is_loopback=True),
        ]
        self._selected_device_id: str = "default_in"
        self._wasapi_loopback: bool = False
        self._loaded_path: str = ""
        self._source_generation = 0
        self._duration_s: float = 0.0
        self._gain_db: float = 0.0
        self._vu_level: float = 0.0
        self._vu_peak: float = 0.0
        self._fft_bands: tuple[float, ...] = (0.0,) * len(FFT_BAND_NAMES)
        self._bpm: float = 120.0
        self._beat_phase: float = 0.0
        self._section_label: str = "unknown"
        self._features: AudioFeatures | None = None
        self._beat_grid: BeatGrid | None = None
        self._analyzing: bool = False
        self._status_text: str = "就绪"
        self._last_polled_event: MusicStructureEvent | None = None
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        if self._session is not None and hasattr(self._session, "document"):
            self._sync_bpm_from_doc(self._session.document)
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _sync_bpm_from_doc(self, doc: ProjectDocument) -> None:
        doc_bpm = getattr(getattr(doc, "metadata", None), "bpm", None)
        if isinstance(doc_bpm, (int, float)) and doc_bpm > 0.0:
            self._bpm = float(doc_bpm)

    def _on_session_changed(self, doc: ProjectDocument) -> None:
        self._sync_bpm_from_doc(doc)
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def mode(self) -> AudioSourceMode:
        return self._mode

    def set_mode(self, mode: AudioSourceMode) -> None:
        self._mode = mode
        self._wasapi_loopback = mode == AudioSourceMode.WASAPI_LOOPBACK

    @property
    def wasapi_loopback(self) -> bool:
        return self._wasapi_loopback

    def set_wasapi_loopback(self, enabled: bool) -> None:
        self._wasapi_loopback = bool(enabled)
        if enabled:
            self._mode = AudioSourceMode.WASAPI_LOOPBACK
        elif self._mode == AudioSourceMode.WASAPI_LOOPBACK:
            self._mode = AudioSourceMode.MICROPHONE

    def list_devices(self) -> tuple[AudioDeviceItem, ...]:
        return tuple(self._devices)

    def set_devices(self, devices: Sequence[AudioDeviceItem]) -> None:
        self._devices = list(devices)

    @property
    def selected_device_id(self) -> str:
        return self._selected_device_id

    def select_device(self, device_id: str) -> None:
        self._selected_device_id = device_id

    @property
    def loaded_path(self) -> str:
        return self._loaded_path

    @property
    def source_generation(self) -> int:
        """Identify one successful file load, including reloads at the same path."""
        return self._source_generation

    @property
    def duration_s(self) -> float:
        return self._duration_s

    @property
    def gain_db(self) -> float:
        return self._gain_db

    def set_gain_db(self, db: float) -> None:
        self._gain_db = max(-24.0, min(24.0, float(db)))

    @property
    def vu_level(self) -> float:
        return self._vu_level

    @property
    def vu_peak(self) -> float:
        return self._vu_peak

    @property
    def bpm(self) -> float:
        return self._bpm

    @property
    def beat_phase(self) -> float:
        return self._beat_phase

    @property
    def section_label(self) -> str:
        return self._section_label

    @property
    def analyzing(self) -> bool:
        return self._analyzing

    @property
    def status_text(self) -> str:
        return self._status_text

    @property
    def audio_engine(self) -> Any:
        return self._audio

    @property
    def fft_bands(self) -> tuple[float, ...]:
        return self._fft_bands

    @property
    def features(self) -> AudioFeatures | None:
        return self._features

    @property
    def beat_grid(self) -> BeatGrid | None:
        return self._beat_grid

    def load_audio_file(self, path: str) -> float:
        clean = path.strip()
        if not clean:
            return 0.0
        if self._audio is not None and hasattr(self._audio, "load_file"):
            self._duration_s = float(self._audio.load_file(clean))
        else:
            self._duration_s = 0.0
        self._loaded_path = clean
        self._source_generation += 1
        self._features = None
        self._beat_grid = None
        self._last_polled_event = None
        self._analyzing = False
        self._bpm = 120.0
        if self._session is not None and hasattr(self._session, "document"):
            self._sync_bpm_from_doc(self._session.document)
        self._section_label = "unknown"
        self._beat_phase = 0.0
        self._vu_level = self._vu_peak = 0.0
        self._fft_bands = (0.0,) * len(FFT_BAND_NAMES)
        self._mode = AudioSourceMode.FILE
        self._wasapi_loopback = False
        self._status_text = f"已加载 ({self._duration_s:.1f}s)"
        if self._events is not None and hasattr(self._events, "publish"):
            self._events.publish("audio.features_cleared", None)
        self._notify()
        return self._duration_s

    def begin_analysis(self, status_text: str = "正在运行 beat_this 节拍与乐段分析…") -> None:
        self._analyzing = True
        self._status_text = status_text
        self._notify()

    def apply_analyzed_features(
        self,
        feats: AudioFeatures | None,
        *,
        error_message: str = "",
        publish: bool = True,
    ) -> AudioFeatures | None:
        """Apply analyzed `AudioFeatures` and publish `audio.features_ready` on the caller thread."""
        self._analyzing = False
        if feats is None:
            self._status_text = error_message or "未指定音频文件或音频引擎不可用"
            self._notify()
            return None
        self._features = feats
        self._beat_grid = feats.beat_grid()
        self._bpm = float(feats.bpm)
        self._status_text = f"beat_this 完成: {self._bpm:.1f} BPM · {len(feats.beat_times)} 拍"
        if publish and self._events is not None and hasattr(self._events, "publish"):
            self._events.publish("audio.features_ready", feats)
        self._notify()
        return feats

    def ingest_features(self, feats: AudioFeatures) -> None:
        self.apply_analyzed_features(feats, publish=False)

    def analyze_beat_this(self, path: str | None = None, *, use_neural: bool = True) -> AudioFeatures | None:
        target = (path or self._loaded_path).strip()
        if not target or self._audio is None or not hasattr(self._audio, "extract_features"):
            return self.apply_analyzed_features(None)
        self._analyzing = True
        try:
            feats: AudioFeatures = self._audio.extract_features(target, use_neural=use_neural)
        except (OSError, RuntimeError, ValueError, TypeError) as exc:
            return self.apply_analyzed_features(None, error_message=f"beat_this 分析失败: {exc}")
        return self.apply_analyzed_features(feats)

    def ingest_structure_event(self, event: MusicStructureEvent) -> None:
        gain_lin = 10.0 ** (self._gain_db / 20.0)
        scaled_rms = max(0.0, min(1.0, event.rms * gain_lin))
        scaled_peak = max(0.0, min(1.0, event.peak * gain_lin))
        self._vu_level = scaled_rms
        self._vu_peak = max(scaled_peak, self._vu_peak * 0.94)
        self._fft_bands = _normalize_fft_bands(event.bands, gain_lin)
        self._bpm = event.bpm
        self._beat_phase = event.beat_phase
        self._section_label = event.section_label if event.section_label in MUSIC_SECTION_LABELS else "unknown"
        self._notify()

    def poll_live_structure(self) -> MusicStructureEvent | None:
        if self._audio is None or not hasattr(self._audio, "current_structure_event"):
            return None
        ev = self._audio.current_structure_event()
        if isinstance(ev, MusicStructureEvent) and ev is not self._last_polled_event:
            self._last_polled_event = ev
            self.ingest_structure_event(ev)
            return ev
        return None


class AudioBridgeViewModel:
    """Headless ViewModel for AudioBridgePanel (FFT band routing, onset triggers, modulation)."""

    def __init__(self, session: Any = None, *, events: Any = None, audio_engine: Any = None) -> None:
        self._session = session
        self._events = events
        self._audio = audio_engine
        self._document: ProjectDocument = (
            session.document if session is not None and hasattr(session, "document") else ProjectDocument()
        )
        self._domain_enabled: dict[str, bool] = dict.fromkeys(BRIDGE_DOMAINS, False)
        self._band_routes: list[FftBandRoute] = []
        self._onset_triggers: list[OnsetTriggerRule] = []
        self._mod_rules: list[AudioModulationRule] = []
        self._fft_energies: tuple[float, ...] = (0.0,) * len(FFT_BAND_NAMES)
        self._bpm: float = 120.0
        self._section_label: str = "unknown"
        self._last_polled_event: MusicStructureEvent | None = None
        self._listeners: list[Callable[[], None]] = []
        self._meter_listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._load_from_document()
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def subscribe_meters(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._meter_listeners.append(listener)

        def _unsub() -> None:
            if listener in self._meter_listeners:
                self._meter_listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _notify_meters(self) -> None:
        for fn in list(self._meter_listeners):
            fn()

    def _on_session_changed(self, doc: ProjectDocument) -> None:
        self._document = doc
        if self._in_self_commit:
            return
        self._load_from_document()
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()
        self._meter_listeners.clear()

    @property
    def audio_engine(self) -> Any:
        return self._audio

    @property
    def fft_energies(self) -> tuple[float, ...]:
        return self._fft_energies

    @property
    def bpm(self) -> float:
        return self._bpm

    @property
    def section_label(self) -> str:
        return self._section_label

    def ingest_structure_event(self, event: MusicStructureEvent) -> None:
        self._fft_energies = _normalize_fft_bands(event.bands)
        self._bpm = float(event.bpm)
        self._section_label = event.section_label if event.section_label in MUSIC_SECTION_LABELS else "unknown"
        self._notify_meters()

    def ingest_features(self, features: AudioFeatures) -> None:
        self._bpm = float(features.bpm)
        if features.band_energy and not any(self._fft_energies):
            lo, mid, hi = features.band_energy[0]
            self._fft_energies = _normalize_fft_bands((lo, lo, mid, mid, mid, hi, hi, hi))
        self._notify_meters()

    def poll_live_structure(self) -> MusicStructureEvent | None:
        if self._audio is None or not hasattr(self._audio, "current_structure_event"):
            return None
        ev = self._audio.current_structure_event()
        if isinstance(ev, MusicStructureEvent) and ev is not self._last_polled_event:
            self._last_polled_event = ev
            self.ingest_structure_event(ev)
            return ev
        return None

    @property
    def document(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            self._document = self._session.document
        return self._document

    def _load_from_document(self) -> None:
        doc = self.document
        bridge: AudioBridgeDoc = doc.substores.audio_bridge_state
        raw_domains = bridge.extra.get("domain_enabled")
        self._domain_enabled = dict.fromkeys(BRIDGE_DOMAINS, False)
        if isinstance(raw_domains, dict):
            for dom in BRIDGE_DOMAINS:
                self._domain_enabled[dom] = bool(raw_domains.get(dom, False))
        elif bridge.enabled:
            mapped_domains = {
                str(row.get("target_domain", ""))
                for row in bridge.mappings
                if str(row.get("target_domain", "")) in BRIDGE_DOMAINS
            }
            if mapped_domains:
                for dom in mapped_domains:
                    self._domain_enabled[dom] = True
            else:
                self._domain_enabled["lighting"] = True
        self._band_routes.clear()
        self._onset_triggers.clear()
        for row in bridge.mappings:
            kind = str(row.get("mapping_kind", "band"))
            if kind == "onset":
                self._onset_triggers.append(
                    OnsetTriggerRule(
                        trigger_id=str(row.get("id", f"ons_{uuid.uuid4().hex[:6]}")),
                        instrument=str(row.get("instrument", AUDIO_INSTRUMENTS[0])),
                        target_domain=str(row.get("target_domain", "lighting")),
                        action=str(row.get("action", "flash")),
                        sensitivity=float(row.get("sensitivity", 0.6)),
                        enabled=bool(row.get("enabled", True)),
                    )
                )
            else:
                band_idx = max(0, min(7, int(row.get("band_index", 0))))
                self._band_routes.append(
                    FftBandRoute(
                        route_id=str(row.get("id", f"bnd_{uuid.uuid4().hex[:6]}")),
                        band_index=band_idx,
                        band_name=FFT_BAND_NAMES[band_idx],
                        target_domain=str(row.get("target_domain", "lighting")),
                        target_param=str(row.get("target_param", "dimmer")),
                        gain=float(row.get("gain", 1.0)),
                        threshold=float(row.get("threshold", 0.05)),
                        enabled=bool(row.get("enabled", True)),
                    )
                )

        mod_doc: AudioModulationDoc = doc.substores.audio_modulation_state
        self._mod_rules.clear()
        for proc in mod_doc.processors:
            src = str(proc.get("source", "energy"))
            if src not in AUDIO_MOD_SOURCE_KEYS:
                src = "energy"
            wet = max(0.0, min(1.0, float(proc.get("wet", 1.0))))
            self._mod_rules.append(
                AudioModulationRule(
                    id=str(proc.get("id", f"mod_{uuid.uuid4().hex[:6]}")),
                    kind=str(proc.get("kind", "accent")),
                    enabled=bool(proc.get("enabled", True)),
                    wet=wet,
                    source=src,
                    targets=tuple(str(t) for t in (proc.get("targets") or ())),
                    params=dict(proc.get("params") or {}),
                )
            )

    def _persist(self, label: str) -> None:
        mappings: list[dict[str, Any]] = []
        for r in self._band_routes:
            mappings.append(
                {
                    "id": r.route_id,
                    "mapping_kind": "band",
                    "band_index": r.band_index,
                    "target_domain": r.target_domain,
                    "target_param": r.target_param,
                    "gain": r.gain,
                    "threshold": r.threshold,
                    "enabled": r.enabled,
                }
            )
        for t in self._onset_triggers:
            mappings.append(
                {
                    "id": t.trigger_id,
                    "mapping_kind": "onset",
                    "instrument": t.instrument,
                    "target_domain": t.target_domain,
                    "action": t.action,
                    "sensitivity": t.sensitivity,
                    "enabled": t.enabled,
                }
            )
        procs = tuple(
            {
                "id": m.id,
                "kind": m.kind,
                "enabled": m.enabled,
                "wet": m.wet,
                "source": m.source,
                "targets": list(m.targets),
                "params": dict(m.params),
            }
            for m in self._mod_rules
        )
        doc = self.document
        new_extra = dict(doc.substores.audio_bridge_state.extra)
        new_extra["domain_enabled"] = {dom: bool(self._domain_enabled.get(dom, False)) for dom in BRIDGE_DOMAINS}
        new_bridge = msgspec.structs.replace(
            doc.substores.audio_bridge_state,
            enabled=any(self._domain_enabled.values()),
            mappings=tuple(mappings),
            extra=new_extra,
        )
        new_mod = msgspec.structs.replace(
            doc.substores.audio_modulation_state,
            enabled=bool(self._mod_rules),
            processors=procs,
        )
        new_sub = msgspec.structs.replace(
            doc.substores,
            audio_bridge_state=new_bridge,
            audio_modulation_state=new_mod,
        )
        new_doc = msgspec.structs.replace(doc, substores=new_sub)
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._in_self_commit = True
            try:
                self._document = self._session.replace_document(new_doc, label=label, record_undo=True)
            finally:
                self._in_self_commit = False
        else:
            self._document = new_doc.with_bumped_revision()

    def is_domain_enabled(self, domain: str) -> bool:
        return self._domain_enabled.get(domain, False)

    def set_domain_enabled(self, domain: str, enabled: bool) -> None:
        if domain in self._domain_enabled:
            self._domain_enabled[domain] = bool(enabled)
            self._persist(f"切换音频桥接域: {domain}")

    def list_band_routes(self, domain: str | None = None) -> tuple[FftBandRoute, ...]:
        if domain is None:
            return tuple(self._band_routes)
        return tuple(r for r in self._band_routes if r.target_domain == domain)

    def add_band_route(
        self,
        *,
        band_index: int,
        target_domain: str,
        target_param: str = "dimmer",
        gain: float = 1.0,
        threshold: float = 0.05,
    ) -> FftBandRoute:
        idx = max(0, min(7, int(band_index)))
        route = FftBandRoute(
            route_id=f"bnd_{uuid.uuid4().hex[:8]}",
            band_index=idx,
            band_name=FFT_BAND_NAMES[idx],
            target_domain=target_domain,
            target_param=target_param,
            gain=float(gain),
            threshold=float(threshold),
        )
        self._band_routes.append(route)
        self._persist("添加 FFT 频段路由")
        return route

    def remove_band_route(self, route_id: str) -> bool:
        before = len(self._band_routes)
        self._band_routes = [r for r in self._band_routes if r.route_id != route_id]
        if len(self._band_routes) == before:
            return False
        self._persist("删除 FFT 频段路由")
        return True

    def list_onset_triggers(self, domain: str | None = None) -> tuple[OnsetTriggerRule, ...]:
        if domain is None:
            return tuple(self._onset_triggers)
        return tuple(t for t in self._onset_triggers if t.target_domain == domain)

    def add_onset_trigger(
        self,
        *,
        instrument: str,
        target_domain: str,
        action: str = "flash",
        sensitivity: float = 0.6,
    ) -> OnsetTriggerRule:
        trig = OnsetTriggerRule(
            trigger_id=f"ons_{uuid.uuid4().hex[:8]}",
            instrument=instrument if instrument in AUDIO_INSTRUMENTS else AUDIO_INSTRUMENTS[0],
            target_domain=target_domain,
            action=action,
            sensitivity=max(0.05, min(1.0, float(sensitivity))),
        )
        self._onset_triggers.append(trig)
        self._persist("添加起音触发规则")
        return trig

    def remove_onset_trigger(self, trigger_id: str) -> bool:
        before = len(self._onset_triggers)
        self._onset_triggers = [t for t in self._onset_triggers if t.trigger_id != trigger_id]
        if len(self._onset_triggers) == before:
            return False
        self._persist("删除起音触发规则")
        return True

    def list_modulation_rules(self) -> tuple[AudioModulationRule, ...]:
        return tuple(self._mod_rules)

    def add_modulation_rule(
        self,
        *,
        kind: str = "accent",
        source: str = "energy",
        wet: float = 1.0,
        targets: Sequence[str] = ("dimmer",),
    ) -> AudioModulationRule:
        rule = AudioModulationRule(
            id=f"mod_{uuid.uuid4().hex[:8]}",
            kind=kind if kind in ("slice", "accent", "motion", "color") else "accent",
            enabled=True,
            wet=max(0.0, min(1.0, float(wet))),
            source=source if source in AUDIO_MOD_SOURCE_KEYS else "energy",
            targets=tuple(targets),
        )
        self._mod_rules.append(rule)
        self._persist("添加音频调制分配")
        return rule

    def remove_modulation_rule(self, rule_id: str) -> bool:
        before = len(self._mod_rules)
        self._mod_rules = [m for m in self._mod_rules if m.id != rule_id]
        if len(self._mod_rules) == before:
            return False
        self._persist("删除音频调制分配")
        return True


__all__ = [
    "BRIDGE_DOMAINS",
    "FFT_BAND_NAMES",
    "AudioBridgeViewModel",
    "AudioDeviceItem",
    "AudioModDrawViewModel",
    "AudioSourceMode",
    "AudioSourceViewModel",
    "CurveSamplePoint",
    "FftBandRoute",
    "OnsetTriggerRule",
    "apply_audio_bus_event",
    "make_audio_bus_handler",
    "simplify_curve_points",
]
