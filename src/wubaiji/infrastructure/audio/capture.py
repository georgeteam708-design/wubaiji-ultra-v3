"""Unified headless `AudioEngine` implementing `IAudioEngine` with pluggable Rust WASAPI / PortAudio capture.

ZERO `pygame`, ZERO raw `ctypes` COM vtable WASAPI, ZERO Qt, ZERO global singletons!
- File loading & resampling via `soundfile` + `soxr` (+ LGPL PyAV fallback via `mir_analyzer.load_mono_audio`).
- Pluggable live capture backend protocol (`ILiveCaptureBackend`) aligned 1-to-1 with
  `crates/wubaiji_io::wasapi` (`enumerate_devices`, `start_capture`, `SpscAudioRing`) and
  an optional `sounddevice` (PortAudio) fallback.
- Deterministic window-normalized 8-band FFT spectrum (`normalized_bands`) and `BPMDetector`.
- Injectable `IClock` for 100% deterministic headless playback & unit testing.
"""

from __future__ import annotations

import importlib
import logging
import math
import threading
import time
from collections.abc import Sequence
from functools import lru_cache
from typing import Any, Final, Protocol, runtime_checkable

import msgspec
import numpy as np
from numpy.typing import NDArray

from wubaiji.domain.audio import AUDIO_INSTRUMENTS, AudioFeatures, BeatGrid, MusicStructureEvent
from wubaiji.ports.services import IClock

from .mir_analyzer import MirAnalyzer, load_mono_audio

_LOG = logging.getLogger(__name__)

FREQ_RANGES: Final[tuple[tuple[float, float], ...]] = (
    (20.0, 60.0),
    (60.0, 250.0),
    (250.0, 500.0),
    (500.0, 2000.0),
    (2000.0, 4000.0),
    (4000.0, 6000.0),
    (6000.0, 12000.0),
    (12000.0, 20000.0),
)
FREQ_BAND_NAMES: Final[tuple[str, ...]] = (
    "Sub",
    "Bass",
    "LowMid",
    "Mid",
    "HighMid",
    "Presence",
    "Brilliance",
    "Air",
)


class AudioCaptureUnavailableError(RuntimeError):
    """Raised when no live audio capture backend (Rust WASAPI or sounddevice) is available."""


class AudioDeviceInfo(msgspec.Struct, frozen=True):
    """Metadata describing an audio capture/loopback endpoint (parity with `wubaiji_io::wasapi`)."""

    id: str
    name: str
    is_default_capture: bool = False
    is_default_render: bool = False
    is_loopback_capable: bool = False
    default_sample_rate: int = 48000
    channels: int = 2


class CaptureStats(msgspec.Struct, frozen=True):
    """Live telemetry snapshot for an active capture stream (parity with `wubaiji_io::wasapi`)."""

    sample_rate: int = 48000
    channels: int = 1
    period_frames: int = 480
    frames_captured: int = 0
    samples_dropped: int = 0
    active: bool = False


@runtime_checkable
class ILiveCaptureSession(Protocol):
    """Active live mono float32 audio capture ring reader."""

    def read_samples(self, max_samples: int) -> NDArray[np.float32]: ...

    def stats(self) -> CaptureStats: ...

    def stop(self) -> None: ...


@runtime_checkable
class ILiveCaptureBackend(Protocol):
    """Pluggable live capture backend (Rust `wubaiji_io::wasapi` or `sounddevice`/PortAudio)."""

    @property
    def backend_name(self) -> str: ...

    def enumerate_devices(self) -> tuple[AudioDeviceInfo, ...]: ...

    def start_capture(
        self,
        *,
        device_id: str | None = None,
        loopback: bool = False,
        sample_rate: int = 48000,
        ring_capacity: int = 16384,
    ) -> ILiveCaptureSession: ...


# =============================================================================
# Spectrum & Real-Time BPM Utilities (Pure NumPy, Zero Qt)
# =============================================================================


@lru_cache(maxsize=16)
def hann_window(size: int) -> NDArray[np.float64]:
    """Immutable cached Hann analysis window."""
    window = np.hanning(size).astype(np.float64)
    window.setflags(write=False)
    return window


@lru_cache(maxsize=32)
def _band_layout(rate: float, size: int) -> tuple[tuple[tuple[int, int], ...], float]:
    freqs = np.fft.rfftfreq(size, 1.0 / rate)
    spans = tuple((int(np.searchsorted(freqs, lo)), int(np.searchsorted(freqs, hi))) for lo, hi in FREQ_RANGES)
    denom = float(size * np.sum(hann_window(size) ** 2))
    return spans, max(denom, float(np.finfo(np.float64).tiny))


def normalized_bands(spectrum: NDArray[np.floating[Any]], rate: float, size: int) -> NDArray[np.float64]:
    """Compute window-normalized 8-band RMS energies in [0, 1] from one-sided RFFT magnitudes."""
    mag = np.asarray(spectrum, dtype=np.float64)
    if size < 2 or rate <= 0 or mag.ndim not in (1, 2):
        raise ValueError("Invalid audio spectrum dimensions or sample rate")
    if mag.shape[-1] != size // 2 + 1:
        raise ValueError("RFFT size does not match analysis window size")
    mag = np.where(np.isfinite(mag) & (mag >= 0.0), mag, 0.0)
    power = np.square(mag)
    power[..., 1 : (-1 if size % 2 == 0 else None)] *= 2.0
    spans, denom = _band_layout(float(rate), int(size))
    energy = np.stack([power[..., lo:hi].sum(axis=-1) for lo, hi in spans], axis=-1)
    return np.clip(np.sqrt(energy / denom), 0.0, 1.0)


def _fold_bpm_range(bpm: float) -> float:
    if not math.isfinite(bpm) or bpm <= 0.0:
        return 0.0
    while bpm < 70.0:
        bpm *= 2.0
    while bpm > 180.0:
        bpm *= 0.5
    return bpm


def _hist_mode_bpm(values: Sequence[float]) -> float:
    if not values:
        return 120.0
    lo = 60
    bins = [0.0] * 141
    for val in values:
        idx = round(val) - lo
        if 0 <= idx < len(bins):
            bins[idx] += 1.0
    smooth = [bins[max(0, i - 1)] + bins[i] + bins[min(len(bins) - 1, i + 1)] for i in range(len(bins))]
    peak = max(range(len(smooth)), key=lambda i: smooth[i])
    if smooth[peak] <= 0.0:
        return 120.0
    num = den = 0.0
    for k in (peak - 1, peak, peak + 1):
        if 0 <= k < len(bins) and bins[k] > 0.0:
            num += (lo + k) * bins[k]
            den += bins[k]
    return num / den if den > 0.0 else float(lo + peak)


class BPMDetector:
    """Lightweight real-time BPM & beat phase tracker with octave folding & manual tap tempo."""

    def __init__(self, *, history_len: int = 32, octave_fold: bool = True) -> None:
        self._beat_times: list[float] = []
        self._history_len = max(4, int(history_len))
        self._last_onset_t: float = float("-inf")
        self._last_t: float | None = None
        self._min_interval_s: float = 0.25
        self._bpm: float = 120.0
        self._phase: float = 0.0
        self._last_beat_t: float = 0.0
        self._octave_fold = bool(octave_fold)

    def reset_timeline(self) -> None:
        """Reset monotonic onset/beat timestamps after backward seek, loop wrap, or stop."""
        self._beat_times.clear()
        self._last_onset_t = float("-inf")
        self._last_t = None
        self._last_beat_t = 0.0
        self._phase = 0.0

    @property
    def bpm(self) -> float:
        return self._bpm

    @property
    def beat_phase(self) -> float:
        return self._phase

    def _fold(self, candidate: float) -> float:
        if not math.isfinite(candidate) or candidate <= 0.0:
            return self._bpm
        if not self._octave_fold:
            return candidate
        bpm = _fold_bpm_range(candidate)
        if bpm <= 0.0:
            return self._bpm
        best = bpm
        for option in (bpm * 0.5, bpm, bpm * 2.0):
            if 50.0 <= option <= 250.0 and abs(option - self._bpm) < abs(best - self._bpm):
                best = option
        return best

    def update(self, t: float, onset_strength: float, *, threshold: float = 0.3) -> bool:
        if not math.isfinite(t):
            return False
        if (self._last_t is not None and t < self._last_t - 1e-6) or (
            math.isfinite(self._last_onset_t) and t < self._last_onset_t - 1e-6
        ):
            self.reset_timeline()
        self._last_t = t
        is_beat = False
        if onset_strength > threshold and (t - self._last_onset_t) > self._min_interval_s:
            self._last_onset_t = t
            self._beat_times.append(t)
            if len(self._beat_times) > self._history_len:
                self._beat_times.pop(0)
            if len(self._beat_times) >= 4:
                ivs = [b - a for a, b in zip(self._beat_times, self._beat_times[1:], strict=False) if b > a]
                folded = [v for iv in ivs if (v := _fold_bpm_range(60.0 / iv)) > 0.0]
                if folded:
                    self._bpm = max(40.0, min(300.0, self._fold(_hist_mode_bpm(folded))))
            self._last_beat_t = t
            is_beat = True
        period = 60.0 / max(1.0, self._bpm)
        self._phase = ((t - self._last_beat_t) % period) / period
        return is_beat

    def tap(self, t: float) -> float:
        if not math.isfinite(t):
            return self._bpm
        if self._beat_times and t < self._beat_times[-1]:
            self.reset_timeline()
        self._beat_times.append(t)
        if len(self._beat_times) > 8:
            self._beat_times.pop(0)
        if len(self._beat_times) >= 2:
            ivs = [b - a for a, b in zip(self._beat_times, self._beat_times[1:], strict=False) if b > a]
            if ivs:
                self._bpm = max(40.0, min(300.0, 60.0 / (sum(ivs) / len(ivs))))
        self._last_beat_t = t
        self._last_t = t
        self._phase = 0.0
        return self._bpm


# =============================================================================
# Pluggable Live Capture Backends (Rust `wubaiji_io::wasapi` + PortAudio)
# =============================================================================


class _RustWasapiSessionAdapter:
    """Thin typed adapter wrapping a Rust `wubaiji_io::wasapi::WasapiCaptureSession` handle."""

    def __init__(self, native_session: Any) -> None:
        self._native = native_session

    def read_samples(self, max_samples: int) -> NDArray[np.float32]:
        raw = self._native.read_samples(int(max_samples))
        if isinstance(raw, (bytes, bytearray, memoryview)):
            return np.frombuffer(raw, dtype=np.float32).copy()
        return np.ascontiguousarray(raw, dtype=np.float32).reshape(-1)

    def stats(self) -> CaptureStats:
        st = self._native.stats()
        if isinstance(st, CaptureStats):
            return st
        if isinstance(st, dict):
            return CaptureStats(
                sample_rate=int(st.get("sample_rate", 48000)),
                channels=int(st.get("channels", 1)),
                period_frames=int(st.get("period_frames", 480)),
                frames_captured=int(st.get("frames_captured", 0)),
                samples_dropped=int(st.get("samples_dropped", 0)),
                active=bool(st.get("active", False)),
            )
        return CaptureStats(
            sample_rate=int(getattr(st, "sample_rate", 48000)),
            channels=int(getattr(st, "channels", 1)),
            period_frames=int(getattr(st, "period_frames", 480)),
            frames_captured=int(getattr(st, "frames_captured", 0)),
            samples_dropped=int(getattr(st, "samples_dropped", 0)),
            active=bool(getattr(st, "active", False)),
        )

    def stop(self) -> None:
        self._native.stop()


class RustWasapiCaptureBackend:
    """Adapter binding Rust `wubaiji_io::wasapi` via `_wubaiji_core.io`/`wasapi` or an injected module."""

    def __init__(self, native_wasapi: Any | None = None) -> None:
        self._native = native_wasapi
        if self._native is None:
            try:
                core_mod = importlib.import_module("_wubaiji_core")
                io_mod = getattr(core_mod, "io", None)
                if io_mod is not None and hasattr(io_mod, "enumerate_wasapi_devices"):
                    self._native = io_mod
                else:
                    self._native = getattr(core_mod, "wasapi", None)
            except ImportError:
                self._native = None

    @property
    def backend_name(self) -> str:
        return "rust_wasapi"

    @property
    def is_available(self) -> bool:
        if self._native is None:
            return False
        has_enum = hasattr(self._native, "enumerate_devices") or hasattr(self._native, "enumerate_wasapi_devices")
        has_start = hasattr(self._native, "start_capture") or hasattr(self._native, "WasapiCaptureSession")
        return has_enum and has_start

    def enumerate_devices(self) -> tuple[AudioDeviceInfo, ...]:
        native = self._native
        if native is None or not self.is_available:
            return ()
        enum_fn = getattr(native, "enumerate_wasapi_devices", None) or native.enumerate_devices
        devices: list[AudioDeviceInfo] = []
        for item in enum_fn():
            if isinstance(item, AudioDeviceInfo):
                devices.append(item)
            elif isinstance(item, dict):
                devices.append(
                    AudioDeviceInfo(
                        id=str(item["id"]),
                        name=str(item["name"]),
                        is_default_capture=bool(item.get("is_default_capture", False)),
                        is_default_render=bool(item.get("is_default_render", False)),
                        is_loopback_capable=bool(item.get("is_loopback_capable", False)),
                        default_sample_rate=int(item.get("default_sample_rate", 48000)),
                        channels=int(item.get("channels", 2)),
                    )
                )
            else:
                devices.append(
                    AudioDeviceInfo(
                        id=str(item.id),
                        name=str(item.name),
                        is_default_capture=bool(item.is_default_capture),
                        is_default_render=bool(item.is_default_render),
                        is_loopback_capable=bool(item.is_loopback_capable),
                        default_sample_rate=int(item.default_sample_rate),
                        channels=int(item.channels),
                    )
                )
        return tuple(devices)

    def start_capture(
        self,
        *,
        device_id: str | None = None,
        loopback: bool = False,
        sample_rate: int = 48000,
        ring_capacity: int = 16384,
    ) -> ILiveCaptureSession:
        native = self._native
        if native is None or not self.is_available:
            raise AudioCaptureUnavailableError("Rust _wubaiji_core WASAPI module is not loaded")
        starter = getattr(native, "start_capture", None)
        if starter is not None:
            native_session = starter(
                device_id=device_id,
                loopback=bool(loopback),
                sample_rate=int(sample_rate),
                ring_capacity=int(ring_capacity),
            )
        else:
            session_cls = native.WasapiCaptureSession
            native_session = session_cls(
                device_id=device_id,
                loopback=bool(loopback),
                sample_rate=int(sample_rate),
                ring_capacity=int(ring_capacity),
            )
        return _RustWasapiSessionAdapter(native_session)


class _SoundDeviceSession:
    """Thread-safe bounded ring session over PortAudio (`sounddevice.InputStream`)."""

    def __init__(self, sd_mod: Any, *, device: int | str | None, sample_rate: int, ring_capacity: int) -> None:
        self._lock = threading.Lock()
        self._cap = max(1024, int(ring_capacity))
        self._ring = np.zeros(self._cap, dtype=np.float32)
        self._write_idx = 0
        self._read_idx = 0
        self._frames_captured = 0
        self._samples_dropped = 0
        self._sample_rate = int(sample_rate)
        self._active = True

        def _callback(indata: Any, frames: int, _time_info: Any, _status: Any) -> None:
            mono = np.asarray(indata, dtype=np.float32)
            if mono.ndim > 1:
                mono = mono.mean(axis=1)
            mono = mono.reshape(-1)
            with self._lock:
                used = self._write_idx - self._read_idx
                free = self._cap - used
                take = min(mono.size, free)
                if mono.size > take:
                    self._samples_dropped += int(mono.size - take)
                for idx in range(take):
                    self._ring[(self._write_idx + idx) % self._cap] = mono[idx]
                self._write_idx += take
                self._frames_captured += int(frames)

        self._stream = sd_mod.InputStream(
            device=device,
            channels=1,
            samplerate=self._sample_rate,
            dtype="float32",
            callback=_callback,
        )
        self._stream.start()

    def read_samples(self, max_samples: int) -> NDArray[np.float32]:
        with self._lock:
            avail = self._write_idx - self._read_idx
            take = min(max(0, int(max_samples)), avail)
            if take == 0:
                return np.zeros(0, dtype=np.float32)
            out = np.empty(take, dtype=np.float32)
            for idx in range(take):
                out[idx] = self._ring[(self._read_idx + idx) % self._cap]
            self._read_idx += take
            return out

    def stats(self) -> CaptureStats:
        with self._lock:
            return CaptureStats(
                sample_rate=self._sample_rate,
                channels=1,
                period_frames=256,
                frames_captured=self._frames_captured,
                samples_dropped=self._samples_dropped,
                active=self._active,
            )

    def stop(self) -> None:
        self._active = False
        try:
            self._stream.stop()
            self._stream.close()
        except (OSError, RuntimeError) as exc:
            _LOG.debug("Ignoring sounddevice stream close error: %s", exc)


class SoundDeviceCaptureBackend:
    """Optional `sounddevice` (PortAudio) fallback capture backend (zero `ctypes`, zero `pygame`)."""

    def __init__(self, sd_module: Any | None = None) -> None:
        self._sd = sd_module
        if self._sd is None:
            try:
                self._sd = importlib.import_module("sounddevice")
            except ImportError:
                self._sd = None

    @property
    def backend_name(self) -> str:
        return "sounddevice"

    @property
    def is_available(self) -> bool:
        return self._sd is not None

    def enumerate_devices(self) -> tuple[AudioDeviceInfo, ...]:
        if self._sd is None:
            return ()
        devices: list[AudioDeviceInfo] = []
        default_in = None
        try:
            default_pair = getattr(self._sd.default, "device", None)
            if isinstance(default_pair, (list, tuple)) and default_pair:
                default_in = default_pair[0]
        except (AttributeError, TypeError):
            default_in = None
        for idx, info in enumerate(self._sd.query_devices()):
            max_in = int(info.get("max_input_channels", 0) or 0)
            if max_in <= 0:
                continue
            devices.append(
                AudioDeviceInfo(
                    id=str(idx),
                    name=str(info.get("name", f"Input {idx}")),
                    is_default_capture=(idx == default_in),
                    default_sample_rate=round(float(info.get("default_samplerate", 48000) or 48000)),
                    channels=max_in,
                )
            )
        return tuple(devices)

    def start_capture(
        self,
        *,
        device_id: str | None = None,
        loopback: bool = False,
        sample_rate: int = 48000,
        ring_capacity: int = 16384,
    ) -> ILiveCaptureSession:
        if self._sd is None:
            raise AudioCaptureUnavailableError("Optional 'sounddevice' backend is not installed")
        if loopback:
            raise AudioCaptureUnavailableError("Loopback capture requires Rust wubaiji_io::wasapi backend")
        dev: int | str | None = int(device_id) if device_id is not None and device_id.isdigit() else device_id
        return _SoundDeviceSession(self._sd, device=dev, sample_rate=sample_rate, ring_capacity=ring_capacity)


def select_default_capture_backend(native_wasapi: Any | None = None) -> ILiveCaptureBackend | None:
    """Prefer Rust `wubaiji_io::wasapi`, falling back cleanly to `sounddevice` if installed."""
    rust_backend = RustWasapiCaptureBackend(native_wasapi)
    if rust_backend.is_available:
        return rust_backend
    sd_backend = SoundDeviceCaptureBackend()
    if sd_backend.is_available:
        return sd_backend
    return None


# =============================================================================
# Unified Headless `AudioEngine` (`IAudioEngine`)
# =============================================================================


class AudioEngine:
    """Unified headless audio engine satisfying L1 `IAudioEngine` (zero Qt, zero `pygame`)."""

    def __init__(
        self,
        *,
        mir_analyzer: MirAnalyzer | None = None,
        capture_backend: ILiveCaptureBackend | None = None,
        clock: IClock | None = None,
        target_sample_rate: int | None = None,
        fft_size: int = 1024,
    ) -> None:
        self._mir = mir_analyzer or MirAnalyzer()
        self._owns_mir = mir_analyzer is None
        self._capture_backend = capture_backend if capture_backend is not None else select_default_capture_backend()
        self._clock = clock
        self._target_sr = target_sample_rate
        self._fft_size = max(256, int(fft_size))

        self._loaded_path: str = ""
        self._samples: NDArray[np.float32] | None = None
        self._sample_rate: int = 44100
        self._duration_s: float = 0.0
        self._playing: bool = False
        self._anchor_pos_s: float = 0.0
        self._anchor_mono_s: float = 0.0

        self._features: AudioFeatures | None = None
        self._feature_lock = threading.Lock()
        self._source_generation = 0
        self._bpm_detector = BPMDetector()
        self._prev_mag: NDArray[np.float64] | None = None
        self._capture_session: ILiveCaptureSession | None = None
        self._last_event: MusicStructureEvent | None = None
        self._closed: bool = False

    def _now_s(self) -> float:
        return self._clock.monotonic_s() if self._clock is not None else time.monotonic()

    @property
    def capture_backend(self) -> ILiveCaptureBackend | None:
        return self._capture_backend

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def duration_s(self) -> float:
        return self._duration_s

    @property
    def loaded_path(self) -> str:
        with self._feature_lock:
            return self._loaded_path

    def load_file(self, path: str) -> float:
        """Load an audio file using `soundfile` + `soxr` and return total duration in seconds."""
        samples, sr, duration_s = load_mono_audio(path, target_sr=self._target_sr)
        with self._feature_lock:
            self._loaded_path = str(path)
            self._source_generation += 1
            self._features = None
        self._samples = samples
        self._sample_rate = sr
        self._duration_s = duration_s
        self._playing = False
        self._anchor_pos_s = 0.0
        self._anchor_mono_s = self._now_s()
        self._prev_mag = None
        self._last_event = None
        self._bpm_detector.reset_timeline()
        return duration_s

    def play(self, start_time_s: float = 0.0) -> None:
        raw_start = max(0.0, float(start_time_s))
        clamped = min(self._duration_s, raw_start) if self._duration_s > 0.0 else raw_start
        if clamped < self._anchor_pos_s:
            self._bpm_detector.reset_timeline()
            self._prev_mag = None
        self._anchor_pos_s = clamped
        self._anchor_mono_s = self._now_s()
        self._playing = True

    def pause(self) -> None:
        if self._playing:
            self._anchor_pos_s = self.position_s()
            self._playing = False

    def stop(self) -> None:
        self._playing = False
        self._anchor_pos_s = 0.0
        self._anchor_mono_s = self._now_s()
        self._prev_mag = None
        self._bpm_detector.reset_timeline()

    def seek(self, position_s: float) -> None:
        clamped = max(0.0, float(position_s))
        if self._duration_s > 0.0:
            clamped = min(self._duration_s, clamped)
        self._anchor_pos_s = clamped
        self._anchor_mono_s = self._now_s()
        self._prev_mag = None
        self._bpm_detector.reset_timeline()

    def position_s(self) -> float:
        if not self._playing:
            return self._anchor_pos_s
        elapsed = max(0.0, self._now_s() - self._anchor_mono_s)
        pos = self._anchor_pos_s + elapsed
        if self._duration_s > 0.0 and pos >= self._duration_s:
            self._anchor_pos_s = self._duration_s
            self._playing = False
            return self._duration_s
        return pos

    def is_playing(self) -> bool:
        _ = self.position_s()
        return self._playing

    def extract_features(self, path: str, *, use_neural: bool = True) -> AudioFeatures:
        """Keep offline results available to the caller, attaching only the active source's grid."""
        with self._feature_lock:
            generation = self._source_generation
        features = self._mir.analyze_file(path, use_neural=use_neural)
        with self._feature_lock:
            if generation == self._source_generation and (not self._loaded_path or self._loaded_path == str(path)):
                self._features = features
        return features

    def beat_grid(self) -> BeatGrid | None:
        features = self._features
        return features.beat_grid() if features is not None else None

    # ── Live Capture Supervision ─────────────────────────────────────────────
    def enumerate_capture_devices(self) -> tuple[AudioDeviceInfo, ...]:
        if self._capture_backend is None:
            return ()
        return self._capture_backend.enumerate_devices()

    def start_live_capture(
        self,
        *,
        device_id: str | None = None,
        loopback: bool = False,
        sample_rate: int = 48000,
        ring_capacity: int = 16384,
    ) -> CaptureStats:
        if self._capture_backend is None:
            raise AudioCaptureUnavailableError("No live capture backend configured")
        self.stop_live_capture()
        session = self._capture_backend.start_capture(
            device_id=device_id,
            loopback=loopback,
            sample_rate=sample_rate,
            ring_capacity=ring_capacity,
        )
        self._capture_session = session
        self._prev_mag = None
        self._bpm_detector.reset_timeline()
        return session.stats()

    def stop_live_capture(self) -> None:
        if self._capture_session is not None:
            self._capture_session.stop()
            self._capture_session = None

    def poll_live_frame(self, *, max_samples: int = 2048) -> MusicStructureEvent | None:
        """Drain mono PCM from the active live capture backend and analyze an 8-band frame."""
        if self._capture_session is None:
            return None
        chunk = self._capture_session.read_samples(max_samples)
        if chunk.size == 0:
            return self._last_event
        stats = self._capture_session.stats()
        ev = self._analyze_window(chunk, stats.sample_rate, self._now_s())
        self._last_event = ev
        return ev

    def current_structure_event(self) -> MusicStructureEvent | None:
        """Return live captured frame if capturing, or sample loaded file at `position_s()`."""
        if self._capture_session is not None:
            return self.poll_live_frame()
        if self._samples is None or self._samples.size == 0:
            return self._last_event
        pos = self.position_s()
        center = round(pos * self._sample_rate)
        half = self._fft_size // 2
        start = max(0, min(self._samples.size - self._fft_size, center - half))
        window = self._samples[start : start + self._fft_size]
        ev = self._analyze_window(window, self._sample_rate, pos)
        self._last_event = ev
        return ev

    def _analyze_window(self, pcm: NDArray[np.float32], sr: int, t: float) -> MusicStructureEvent:
        size = self._fft_size
        if pcm.size < size:
            buf = np.pad(pcm.astype(np.float64), (0, size - pcm.size))
        else:
            buf = pcm[-size:].astype(np.float64)
        rms = float(np.sqrt(np.mean(buf * buf))) if buf.size else 0.0
        peak = float(np.max(np.abs(buf))) if buf.size else 0.0
        has_audio = rms > 1e-6 or peak > 1e-5
        mag = np.abs(np.fft.rfft(buf * hann_window(size)))
        bands = normalized_bands(mag, float(sr), size)

        if self._prev_mag is not None and self._prev_mag.shape == mag.shape:
            diff = np.maximum(mag - self._prev_mag, 0.0)
            onset = float(min(1.0, np.mean(diff) / (float(np.mean(mag)) + 1e-6)))
        else:
            onset = 0.0
        self._prev_mag = mag

        is_beat = self._bpm_detector.update(t, onset)
        features = self._features
        bpm = features.bpm if features is not None else self._bpm_detector.bpm
        beat_phase = self._bpm_detector.beat_phase
        b_list = tuple(float(v) for v in bands.tolist())
        instruments = {
            "kick": min(1.0, b_list[0] + b_list[1]),
            "snare": min(1.0, (b_list[2] + b_list[3]) * 0.5),
            "hihat": min(1.0, (b_list[6] + b_list[7]) * 0.5),
            "bass": b_list[1],
            "melody": b_list[3],
            "pad": (b_list[2] + b_list[4]) * 0.5,
        }
        instruments = {k: float(instruments.get(k, 0.0)) for k in AUDIO_INSTRUMENTS}
        return MusicStructureEvent(
            t=t,
            event_type="beat" if is_beat else "tick",
            rms=min(1.0, rms),
            peak=min(1.0, peak),
            bands=b_list,
            bpm=float(bpm),
            beat_phase=float(beat_phase),
            is_beat=is_beat,
            instruments=instruments,
            energy_short=min(1.0, rms),
            novelty=onset,
            has_audio=has_audio,
        )

    def close(self) -> None:
        self._closed = True
        self._playing = False
        self.stop_live_capture()
        if self._owns_mir:
            self._mir.close()

    def __enter__(self) -> AudioEngine:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


__all__ = [
    "FREQ_BAND_NAMES",
    "FREQ_RANGES",
    "AudioCaptureUnavailableError",
    "AudioDeviceInfo",
    "AudioEngine",
    "BPMDetector",
    "CaptureStats",
    "ILiveCaptureBackend",
    "ILiveCaptureSession",
    "RustWasapiCaptureBackend",
    "SoundDeviceCaptureBackend",
    "hann_window",
    "normalized_bands",
    "select_default_capture_backend",
]
