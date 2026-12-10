"""True-audio legacy preset family (`atx_*`, 50 live presets; excludes 2 retired IDs).

Clean pure-Python/Qt-free port of `effect_presets_audio_true.py`,
`effect_presets_audio_true_data.py`, `effect_presets_audio_true_impls.py`,
`effect_audio_schema.py`, and `effect_audio_runtime.py`.
"""

from __future__ import annotations

import copy
import math
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._audit import RETIRED_PRESET_IDS
from wubaiji.plugins.effects.legacy_catalog._base import (
    ALL_CH,
    LegacyComputeFn,
    LegacyFamilyEffectPlugin,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp01 as _clamp01,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_range as _clamp_range,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    smoothstep as _smoothstep,
)
from wubaiji.plugins.effects.registry import EffectFrame, EffectPreset, ParamSpec

_BASE_KEYS = frozenset({"ch_type", "spread", "lo", "hi"})

_VARIANT_KEYS: dict[str, tuple[str, ...]] = {
    "rms_gate": ("threshold",),
    "rms_breath": ("rate",),
    "rms_gradient": (),
    "peak_flash": ("rate",),
    "band_low": (),
    "band_mid": (),
    "band_high": (),
    "beat_pulse": ("decay", "rate"),
    "beat_strobe": ("duty", "rate"),
    "beat_offbeat": ("rate",),
    "onset_accent": ("sensitivity",),
    "energy_meter": (),
    "energy_floor": ("floor",),
    "silence_blackout": (),
    "band_split_zone": (),
    "band_split_interleave": (),
    "band_8_scroll": (),
    "band_8_bars": (),
    "band_centroid_sweep": (),
    "beat_chase_sequential": ("rate",),
    "beat_pingpong": ("rate",),
    "beat_euclid_ring": ("pulses", "steps", "rate"),
    "bpm_sync_wave": ("rate",),
    "bpm_sync_scale": ("rate",),
    "onset_ripple": ("rate",),
    "transient_spark": ("sensitivity",),
    "energy_contour_shape": (),
    "loudness_zone": (),
    "crest_factor": (),
    "spectral_tilt": (),
    "pitch_height": (),
    "pitch_octave_fold": (),
    "pitch_glide_trail": (),
    "pitch_confidence_gate": ("threshold",),
    "chord_root_zone": (),
    "chord_quality_tint": (),
    "chord_change_accent": (),
    "harmonic_tension": (),
    "spectral_centroid_band": (),
    "spectral_flux_sweep": ("rate",),
    "multiband_mosaic": (),
    "dynamic_range_map": (),
    "energy_histogram": (),
    "low_mid_high_cascade": (),
    "melody_contour_track": (),
    "harmony_stack": (),
    "transient_density_heat": (),
    "beat_phase_spiral": ("rate",),
    "energy_slope_detector": (),
    "pitch_stability_hold": (),
    "full_spectrum_waterfall": ("rate",),
    "audio_signature_pulse": ("rate",),
}

_SCHEMA_TEXT: dict[str, tuple[str, str]] = {
    "sensitivity": ("起音阈值", "越高需要越强的起音才触发；降低可捕捉较弱的瞬态。"),
    "spread": ("尾部衰减", "沿设备序列逐渐降低亮度；0 保持亮度，2 使末台衰减到零。"),
    "rate": ("节奏倍率", "调整内部运动或节奏的时间倍率；音频来源和分析不变。"),
}

STATEFUL_AT_IMPLS = frozenset(
    {
        "_f_melody_contour_track",
        "_f_transient_density_heat",
        "_f_pitch_stability_hold",
    }
)


def _f(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _euclid(pulses: int, steps: int) -> list[bool]:
    pulses = max(1, int(pulses))
    steps = max(2, int(steps))
    if pulses >= steps:
        return [True] * steps
    pat = [False] * steps
    for i in range(pulses):
        pat[(i * steps) // pulses] = True
    return pat


def _seq_pos(n: int, i: int) -> float:
    return i / (n - 1) if n > 1 else 0.0


class AudioRead:
    """Read-only snapshot of a single audio analysis frame."""

    __slots__ = (
        "bands",
        "beat_phase",
        "bpm",
        "centroid",
        "chord_quality",
        "chord_root",
        "high",
        "is_beat",
        "low",
        "mid",
        "ok",
        "onset",
        "peak",
        "pitch",
        "pitch_conf",
        "rms",
    )

    def __init__(self, audio: Mapping[str, Any] | None) -> None:
        a = audio if isinstance(audio, Mapping) else {}
        self.ok = bool(a.get("has_audio", False))
        self.rms = _clamp01(_f(a.get("rms", 0.0)))
        self.peak = _clamp01(_f(a.get("peak", 0.0)))
        bands = a.get("bands") or []
        self.bands: list[float] = [_clamp01(_f(b)) for b in list(bands)[:8]]
        self.low = _clamp01(_f(a.get("low", self.bands[0] if self.bands else 0.0)))
        self.mid = _clamp01(_f(a.get("mid", 0.0)))
        self.high = _clamp01(_f(a.get("high", 0.0)))
        self.centroid = max(0.0, _f(a.get("centroid_hz", a.get("centroid", 0.0))))
        self.bpm = max(1.0, _f(a.get("bpm", 120.0)) or 120.0)
        self.beat_phase = _clamp01(_f(a.get("beat_phase", 0.0)))
        self.is_beat = bool(a.get("is_beat", False))
        self.onset = _clamp01(_f(a.get("onset_strength", 0.0)))
        self.pitch = _f(a.get("pitch_midi", -1.0))
        self.pitch_conf = _clamp01(_f(a.get("pitch_confidence", 0.0)))
        try:
            self.chord_root = int(a.get("chord_root", -1))
        except (TypeError, ValueError):
            self.chord_root = -1
        self.chord_quality = str(a.get("chord_quality", "") or "")

    def band(self, i: int) -> float:
        return self.bands[i] if 0 <= i < len(self.bands) else 0.0

    def pitch_norm(self) -> float:
        if self.pitch < 0.0 or self.pitch_conf <= 0.0:
            return 0.0
        return _clamp01((self.pitch - 24.0) / 84.0)

    def chord_tone(self) -> int:
        return self.chord_root if 0 <= self.chord_root <= 11 else -1

    def beat_period(self) -> float:
        return 60.0 / max(1.0, self.bpm)

    def beat_decay(self, t: float, decay: float) -> float:
        per = self.beat_period()
        if per <= 0:
            return 0.0
        ph = (t % per) / per
        return math.exp(-ph / max(0.01, decay))


@dataclass
class AudioEffectState:
    """Short-lived audio effect history owned by a playback consumer."""

    effect_time: float | None = None
    audio_time: float | None = None
    melody: list[float] = field(default_factory=list)
    previous_pitch: float | None = None
    pitch_delta: float = 0.0
    onset_heat: float = 0.0
    last_onset: float = -1.0
    group_history: dict[Any, Any] = field(default_factory=dict)

    def reset(self) -> None:
        self.effect_time = self.audio_time = None
        self.melody.clear()
        self.previous_pitch = None
        self.pitch_delta = self.onset_heat = 0.0
        self.last_onset = -1.0
        self.group_history.clear()

    def begin_frame(self, effect_time: float) -> None:
        if self.effect_time is not None and effect_time < self.effect_time:
            self.reset()
        self.effect_time = effect_time

    def advance(self, audio: AudioRead, audio_time: float) -> None:
        if not audio.ok:
            self.reset()
            return
        if self.audio_time is not None and audio_time < self.audio_time:
            self.reset()
        if self.audio_time == audio_time:
            return
        dt = max(0.0, audio_time - self.audio_time) if self.audio_time is not None else 0.0
        self.audio_time = audio_time
        valid = audio.pitch >= 0 and audio.pitch_conf > 0
        pitch = audio.pitch if valid else None
        self.pitch_delta = (
            abs(pitch - self.previous_pitch) if pitch is not None and self.previous_pitch is not None else 0.0
        )
        self.previous_pitch = pitch
        self.melody.append(audio.pitch_norm() if valid else 0.0)
        del self.melody[:-16]
        self.onset_heat = max(0.0, self.onset_heat - dt * 0.48)
        if audio.onset > 0.35 and audio_time - self.last_onset > 0.05:
            self.last_onset = audio_time
            self.onset_heat = min(1.0, self.onset_heat + 0.25)


class AudioEffectRuntime:
    """Instance-scoped bounded cache for stateful audio effects."""

    def __init__(self, limit: int = 128) -> None:
        self.limit = limit
        self.entries: OrderedDict[tuple[int, str], tuple[Any, Any, Any]] = OrderedDict()

    def acquire(self, owner: Any, preset_id: str, source: Any, factory: Callable[[], Any]) -> Any:
        key = (id(owner), preset_id)
        previous = self.entries.pop(key, None)
        state = previous[2] if previous is not None and previous[0] is owner and previous[1] == source else factory()
        self.entries[key] = (owner, source, state)
        while len(self.entries) > self.limit:
            self.entries.popitem(last=False)
        return state

    def release(self, owner: Any = None) -> None:
        if owner is None:
            self.entries.clear()
            return
        for key, entry in list(self.entries.items()):
            if entry[0] is owner:
                del self.entries[key]


def _f_rms_gate(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    thr = _f(p.get("threshold", 0.12))
    return _smoothstep(thr, min(1.0, thr + 0.25), a.rms)


def _f_rms_breath(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    rate = 1.0 + a.rms * 3.0
    return _clamp01(0.5 + 0.5 * math.sin(t * rate * math.tau * 0.5 + _seq_pos(n, i)))


def _f_rms_gradient(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    steep = 0.5 + a.rms * 4.0
    return _clamp01(math.exp(-_seq_pos(n, i) * steep) * (0.35 + a.rms * 0.65) + a.rms * 0.25)


def _f_peak_flash(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return _clamp01(max(a.peak, a.rms) * (0.55 + 0.45 * a.beat_decay(t, 0.18)))


def _f_band_low(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return _clamp01(a.low * 1.25)


def _f_band_mid(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return _clamp01(a.mid * 1.35)


def _f_band_high(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return _clamp01(a.high * 1.5)


def _f_beat_pulse(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return a.beat_decay(t, _f(p.get("decay", 0.2)))


def _f_beat_strobe(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    duty = _clamp01(_f(p.get("duty", 0.35)))
    per = a.beat_period()
    ph = (t % per) / per if per > 0 else 0.0
    return 1.0 if ph < duty else 0.0


def _f_beat_offbeat(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    per = a.beat_period()
    ph = (t % per) / per if per > 0 else 0.0
    return _clamp01(_smoothstep(0.5, 0.62, ph) * (1.0 - _smoothstep(0.88, 1.0, ph)))


def _f_onset_accent(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    sens = _f(p.get("sensitivity", 0.3))
    return _smoothstep(sens, min(1.0, sens + 0.3), a.onset)


def _f_energy_meter(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    lvl = _clamp01(a.rms * 1.15)
    return 1.0 if _seq_pos(n, i) <= lvl else 0.06


def _f_energy_floor(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    floor = _clamp01(_f(p.get("floor", 0.15)))
    return _clamp01(floor + (1.0 - floor) * a.rms)


def _f_silence_blackout(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return 1.0 if a.ok and a.rms > 0.02 else 0.0


def _f_band_split_zone(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    pos = _seq_pos(n, i)
    v = a.low if pos < 1 / 3 else (a.mid if pos < 2 / 3 else a.high)
    return _clamp01(v * 1.4)


def _f_band_split_interleave(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    v = (a.low, a.mid, a.high)[i % 3]
    return _clamp01(v * 1.4)


def _f_band_8_scroll(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if not a.bands:
        return 0.0
    return _clamp01(a.bands[i % len(a.bands)] * 1.6)


def _f_band_8_bars(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if not a.bands:
        return 0.0
    seg = max(1, n // len(a.bands))
    bi = min(len(a.bands) - 1, i // seg)
    level = _clamp01(a.bands[bi] * 1.5)
    if seg <= 1:
        return level
    inner = (i % seg) / max(1, seg - 1)
    return 1.0 if inner <= level else 0.05


def _f_band_centroid_sweep(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    c = _clamp01(a.centroid / 8000.0)
    return _clamp01(math.exp(-abs(_seq_pos(n, i) - c) * 4.0) * (0.4 + a.rms * 0.8))


def _f_beat_chase_sequential(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    per = a.beat_period()
    k = int(t / per) % max(1, n) if per > 0 else 0
    dist = abs(i - k)
    return _clamp01(math.exp(-dist / 1.6) * (0.45 + 0.55 * a.beat_decay(t, 0.25)))


def _f_beat_pingpong(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if n <= 1:
        return a.beat_decay(t, 0.3)
    k = int(t / a.beat_period()) if a.beat_period() > 0 else 0
    span = max(1, 2 * (n - 1))
    xi = k % span
    target = xi if xi < n else span - xi
    return _clamp01(math.exp(-abs(i - target) / 1.4) * (0.4 + 0.6 * a.beat_decay(t, 0.3)))


def _f_beat_euclid_ring(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    pulses = max(1, int(_f(p.get("pulses", 5))))
    steps = max(2, min(32, int(_f(p.get("steps", 16)))))
    pat = _euclid(pulses, steps)
    half = a.beat_period() / 2.0
    idx = int(t / half) % len(pat) if half > 0 else 0
    on = pat[(idx + i) % len(pat)]
    ph = ((t / half) % 1.0) if half > 0 else 0.0
    return math.exp(-ph / 0.3) if on else 0.0


def _f_bpm_sync_wave(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    per = a.beat_period()
    phase = (t / per) if per > 0 else 0.0
    return _clamp01(0.5 + 0.5 * math.sin((phase - _seq_pos(n, i)) * math.tau))


def _f_bpm_sync_scale(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    per = a.beat_period()
    step = int(t / per) % max(1, n) if per > 0 else 0
    pos = (step + i) % max(1, n)
    return _clamp01(0.15 + 0.85 * (_seq_pos(n, pos) ** 0.6))


def _f_onset_ripple(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if a.onset < 0.05:
        return 0.0
    per = a.beat_period()
    ph = (t % per) / per if per > 0 else 0.0
    radius = ph * 1.6
    return _clamp01(a.onset * math.exp(-abs(_seq_pos(n, i) - radius) * 5.0))


def _f_transient_spark(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if a.onset < _f(p.get("sensitivity", 0.25)):
        return 0.0
    x = (i * 2654435761) & 0xFFFFFFFF
    x = ((x ^ (x >> 13)) * 1274126177) & 0xFFFFFFFF
    r = (x & 0xFFFF) / 65535.0
    return 1.0 if r < 0.35 + a.onset * 0.4 else 0.0


def _f_energy_contour_shape(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    e = _smoothstep(0.05, 0.95, _clamp01(a.rms * 1.2))
    return _clamp01(e * (0.6 + 0.4 * math.cos(_seq_pos(n, i) * math.pi)))


def _f_loudness_zone(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return 1.0 if _seq_pos(n, i) < _clamp01(a.rms * 1.3) else 0.08


def _f_crest_factor(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    crest = _clamp01((a.peak - a.rms) * 2.5)
    return _clamp01(0.25 + crest * 0.75)


def _f_spectral_tilt(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    tot = max(1e-6, a.low + a.mid + a.high)
    tilt = a.high / tot
    want = tilt if _seq_pos(n, i) > 0.5 else (1.0 - tilt)
    return _clamp01(want * (0.5 + a.rms * 0.8))


def _f_pitch_height(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    pn = a.pitch_norm()
    return _clamp01(math.exp(-abs(_seq_pos(n, i) - pn) * 3.5) * (0.4 + a.pitch_conf * 0.6))


def _f_pitch_octave_fold(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if a.pitch < 0:
        return 0.0
    return 1.0 if (i % 12) == (round(a.pitch) % 12) else 0.12


def _f_pitch_glide_trail(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    d = _seq_pos(n, i) - a.pitch_norm()
    return _clamp01(math.exp(-max(0.0, d) * 6.0) * a.pitch_conf) if d >= 0 else 0.0


def _f_pitch_confidence_gate(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    thr = _f(p.get("threshold", 0.35))
    return _smoothstep(thr, min(1.0, thr + 0.3), a.pitch_conf) * (0.35 + a.rms * 0.65)


def _f_chord_root_zone(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    root = a.chord_tone()
    if root < 0:
        return 0.0
    zone = int(_seq_pos(n, i) * 12.0) % 12
    return 1.0 if zone == root else 0.1


def _f_chord_quality_tint(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    odd = (i % 2) == 1
    want = odd if str(a.chord_quality or "") == "minor" else (not odd)
    return _clamp01((1.0 if want else 0.15) * (0.45 + a.rms * 0.7))


def _f_harmonic_tension(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if a.pitch < 0 or a.chord_tone() < 0:
        return 0.2
    dist = min(
        (round(a.pitch) - a.chord_tone()) % 12,
        (a.chord_tone() - round(a.pitch)) % 12,
    )
    return _clamp01(dist / 6.0 * (0.4 + a.rms * 0.7))


def _f_spectral_centroid_band(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    c = a.centroid
    zone = 0 if c < 1500.0 else (1 if c < 4000.0 else 2)
    seg = min(2, int(_seq_pos(n, i) * 3.0))
    return _clamp01((1.0 if seg == zone else 0.12) * (0.5 + a.rms * 0.6))


def _f_spectral_flux_sweep(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    ph = (t * (0.6 + a.bpm / 240.0)) % 1.0
    band = math.exp(-abs(_seq_pos(n, i) - ph) * 5.0)
    return _clamp01(band * (0.35 + a.onset * 0.9))


def _f_multiband_mosaic(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    if not a.bands:
        return 0.0
    return _clamp01(a.bands[(i * 3) % len(a.bands)] * 1.5 + 0.05)


def _f_dynamic_range_map(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return 1.0 if _seq_pos(n, i) >= (1.0 - _clamp01(a.rms * 1.2)) else 0.06


def _f_energy_histogram(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return 1.0 if i <= int(a.rms * max(1, n + 2)) else 0.05


def _f_low_mid_high_cascade(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    pos = _seq_pos(n, i)
    if pos < 1 / 3:
        return _clamp01(a.low * 1.4)
    if pos < 2 / 3:
        return _clamp01(a.mid * 1.4 * _clamp01(a.low * 2.0))
    return _clamp01(a.high * 1.4 * _clamp01(a.mid * 2.0))


def _f_melody_contour_track(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    buf = p["_audio_runtime"].melody
    if not buf:
        return 0.0
    idx = int(_seq_pos(n, i) * (len(buf) - 1))
    return _clamp01(buf[len(buf) - 1 - idx] * (0.45 + a.rms * 0.7))


def _f_harmony_stack(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    root = a.chord_tone()
    if root < 0:
        return 0.1
    minor = str(a.chord_quality or "") == "minor"
    tones = {root % 12, (root + (3 if minor else 4)) % 12, (root + 7) % 12}
    return _clamp01((1.0 if (i % 12) in tones else 0.1) * (0.5 + a.rms * 0.7))


def _f_transient_density_heat(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    return 1.0 if _seq_pos(n, i) < p["_audio_runtime"].onset_heat else 0.04


def _f_beat_phase_spiral(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    per = a.beat_period()
    ph = (t % per) / per if per > 0 else 0.0
    pos = (_seq_pos(n, i) + ph) % 1.0
    return _clamp01(math.exp(-min(pos, 1.0 - pos) * 5.0) * (0.4 + a.rms * 0.8))


def _f_pitch_stability_hold(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    stable = 1.0 - _clamp01(p["_audio_runtime"].pitch_delta / 6.0)
    return _clamp01(stable * a.pitch_conf * (0.35 + a.rms * 0.75))


def _f_full_spectrum_waterfall(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    step = int(t * max(2.0, a.bpm / 30.0))
    bi = (step + i * 3) % max(1, len(a.bands) if a.bands else 1)
    v = a.bands[bi] if a.bands else a.rms
    return _clamp01(v * 1.5 * (0.5 + a.rms * 0.8))


def _f_audio_signature_pulse(a: AudioRead, t: float, i: int, n: int, p: dict[str, Any]) -> float:
    x = int(a.low * 255) * 2654435761 ^ int(a.mid * 255) * 40503 ^ int(a.high * 255) * 2246822519
    x &= 0xFFFFFFFF
    r = ((x ^ (x >> 15)) & 0xFFFF) / 65535.0
    gate = _clamp01(a.rms * 1.4)
    return 1.0 if (r < gate and (i + int(t * 10)) % 2 == 0) else 0.06


_IMPL: dict[str, Callable[[AudioRead, float, int, int, dict[str, Any]], float]] = {
    "rms_gate": _f_rms_gate,
    "rms_breath": _f_rms_breath,
    "rms_gradient": _f_rms_gradient,
    "peak_flash": _f_peak_flash,
    "band_low": _f_band_low,
    "band_mid": _f_band_mid,
    "band_high": _f_band_high,
    "beat_pulse": _f_beat_pulse,
    "beat_strobe": _f_beat_strobe,
    "beat_offbeat": _f_beat_offbeat,
    "onset_accent": _f_onset_accent,
    "energy_meter": _f_energy_meter,
    "energy_floor": _f_energy_floor,
    "silence_blackout": _f_silence_blackout,
    "band_split_zone": _f_band_split_zone,
    "band_split_interleave": _f_band_split_interleave,
    "band_8_scroll": _f_band_8_scroll,
    "band_8_bars": _f_band_8_bars,
    "band_centroid_sweep": _f_band_centroid_sweep,
    "beat_chase_sequential": _f_beat_chase_sequential,
    "beat_pingpong": _f_beat_pingpong,
    "beat_euclid_ring": _f_beat_euclid_ring,
    "bpm_sync_wave": _f_bpm_sync_wave,
    "bpm_sync_scale": _f_bpm_sync_scale,
    "onset_ripple": _f_onset_ripple,
    "transient_spark": _f_transient_spark,
    "energy_contour_shape": _f_energy_contour_shape,
    "loudness_zone": _f_loudness_zone,
    "crest_factor": _f_crest_factor,
    "spectral_tilt": _f_spectral_tilt,
    "pitch_height": _f_pitch_height,
    "pitch_octave_fold": _f_pitch_octave_fold,
    "pitch_glide_trail": _f_pitch_glide_trail,
    "pitch_confidence_gate": _f_pitch_confidence_gate,
    "chord_root_zone": _f_chord_root_zone,
    "chord_quality_tint": _f_chord_quality_tint,
    "harmonic_tension": _f_harmonic_tension,
    "spectral_centroid_band": _f_spectral_centroid_band,
    "spectral_flux_sweep": _f_spectral_flux_sweep,
    "multiband_mosaic": _f_multiband_mosaic,
    "dynamic_range_map": _f_dynamic_range_map,
    "energy_histogram": _f_energy_histogram,
    "low_mid_high_cascade": _f_low_mid_high_cascade,
    "melody_contour_track": _f_melody_contour_track,
    "harmony_stack": _f_harmony_stack,
    "transient_density_heat": _f_transient_density_heat,
    "beat_phase_spiral": _f_beat_phase_spiral,
    "pitch_stability_hold": _f_pitch_stability_hold,
    "full_spectrum_waterfall": _f_full_spectrum_waterfall,
    "audio_signature_pulse": _f_audio_signature_pulse,
}


def _make_true_audio_kernel(variant: str) -> LegacyComputeFn:
    impl = _IMPL.get(str(variant))

    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch = str(params.get("ch_type", "dimmer"))
        lo = int(params.get("lo", 0))
        hi = int(params.get("hi", 255))
        n = max(1, len(sorted_fx))
        raw_audio = params.get("_audio_data") or params.get("_audio_frame") or {}
        audio = AudioRead(raw_audio)
        local_params = params
        if impl is not None and impl.__name__ in STATEFUL_AT_IMPLS:
            state = params.get("_audio_runtime")
            if not isinstance(state, AudioEffectState):
                state = AudioEffectState()
            ts = float(raw_audio.get("t", t)) if isinstance(raw_audio, Mapping) else float(t)
            state.advance(audio, ts)
            local_params = dict(params, _audio_runtime=state)
        live = impl is not None and audio.ok and callable(local_params.get("_audio_provider"))
        t_eff = t * _clamp_range(local_params.get("rate", 1.0), 0.05, 8.0)
        spread = _clamp_range(local_params.get("spread", 0.0), 0.0, 2.0)
        span = hi - lo
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            w = float(impl(audio, t_eff, seq_i, n, local_params)) if (live and impl is not None) else 0.0
            if live and spread > 0.0 and n > 1:
                w *= 1.0 - spread * 0.5 * _seq_pos(n, seq_i)
            ef.values[orig_i][ch] = int(lo + _clamp01(w) * span)

    return _fn


def _base_specs(p: dict[str, Any]) -> list[ParamSpec]:
    return [
        ParamSpec("ch_type", "通道类别", "choice", "dimmer", choices=list(ALL_CH), tooltip="作用的目标通道类别"),
        ParamSpec("rate", "速度倍率", "float", float(p.get("rate", 1.0)), 0.05, 8.0, 0.05),
        ParamSpec("spread", "空间衰减", "float", float(p.get("spread", 0.0)), 0.0, 2.0, 0.05),
        ParamSpec("lo", "低值", "int", int(p.get("lo", 0)), 0, 255, 1),
        ParamSpec("hi", "高值", "int", int(p.get("hi", 255)), 0, 255, 1),
        ParamSpec("threshold", "门限阈值", "float", float(p.get("threshold", 0.12)), 0.0, 1.0, 0.02),
        ParamSpec("sensitivity", "触发灵敏度", "float", float(p.get("sensitivity", 0.3)), 0.0, 1.0, 0.02),
        ParamSpec("decay", "拍衰减", "float", float(p.get("decay", 0.2)), 0.02, 2.0, 0.02),
        ParamSpec("duty", "占空比", "float", float(p.get("duty", 0.35)), 0.05, 0.95, 0.05),
        ParamSpec("floor", "地板亮度", "float", float(p.get("floor", 0.15)), 0.0, 0.9, 0.02),
        ParamSpec("pulses", "欧氏脉冲", "int", int(p.get("pulses", 5)), 1, 16, 1),
        ParamSpec("steps", "欧氏步数", "int", int(p.get("steps", 16)), 2, 32, 1),
    ]


def _audio_params_for(variant: str, specs: list[ParamSpec]) -> list[ParamSpec]:
    keys = _VARIANT_KEYS.get(variant)
    if keys is None:
        raise ValueError(f"true-audio variant lacks a control schema: {variant}")
    allowed = _BASE_KEYS.union(keys)
    out: list[ParamSpec] = []
    for spec in specs:
        if spec.key not in allowed:
            continue
        text = _SCHEMA_TEXT.get(spec.key)
        out.append(replace(spec, label=text[0], tooltip=text[1]) if text else spec)
    return out


def _preset_table() -> list[tuple[str, str, str, str, str, dict[str, Any]]]:
    def _p(**ov: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "rate": 1.0,
            "spread": 0.0,
            "lo": 0,
            "hi": 255,
            "threshold": 0.12,
            "sensitivity": 0.3,
            "decay": 0.2,
            "duty": 0.35,
            "floor": 0.15,
            "pulses": 5,
            "steps": 16,
        }
        base.update(ov)
        return base

    rows: list[tuple[str, str, str, str, str, dict[str, Any]]] = [
        ("rms_gate", "能量闸门", "整体能量过阈值才亮，亮度随能量连续变化", "activity", "基础", {"threshold": 0.12}),
        ("rms_breath", "能量呼吸", "能量越高呼吸越快，弱音缓慢起伏", "wind", "基础", {}),
        ("rms_gradient", "能量坡道", "能量决定亮度坡的陡峭度，强音坡更陡", "trending-up", "基础", {}),
        ("peak_flash", "峰值闪光", "取峰值与能量较大者，配拍衰减，鼓点突出", "flash", "基础", {}),
        ("band_low", "低频驱动", "大鼓/贝斯驱动全场，最常用的重低音反应", "speaker", "基础", {}),
        ("band_mid", "中频驱动", "人声/主旋律驱动全场", "microphone", "基础", {}),
        ("band_high", "高频驱动", "镲片/高频'嘶'声驱动全场，细节敏感", "sparkles", "基础", {}),
        ("beat_pulse", "节拍脉冲", "每拍全组闪一次，衰减可调", "heartbeat", "基础", {"decay": 0.2}),
        ("beat_strobe", "节拍频闪", "每拍前段亮、后段灭的硬切频闪", "flash", "基础", {"duty": 0.35}),
        ("beat_offbeat", "反拍律动", "只在拍与拍之间亮，与正拍互补", "music", "基础", {}),
        ("onset_accent", "起音强调", "只对鼓点/拨弦等瞬态响应，持续音不亮", "arrow-up", "基础", {"sensitivity": 0.3}),
        ("energy_meter", "电平表", "设备序列 = 电平条刻度，随响度伸长", "chart-bar", "基础", {}),
        ("energy_floor", "地板跟随", "最低亮度随能量抬升，弱音不灭强音不爆", "arrow-down", "基础", {"floor": 0.15}),
        ("silence_blackout", "有声即亮", "有声就全亮、静音就全灭（验证真音频接入的最小效果）", "toggle", "基础", {}),
        ("band_split_zone", "三段分频", "设备分三段，分别由低/中/高频驱动", "equalizer", "中级", {}),
        ("band_split_interleave", "三段交错", "设备按下标轮流分配到低/中/高频", "grid-dots", "中级", {}),
        ("band_8_scroll", "八段滚动", "8 个频段沿设备序列滚动铺开", "equalizer", "中级", {}),
        ("band_8_bars", "八段柱状", "8 个频段各占一段序列，段内柱高随能量", "chart-bar", "中级", {}),
        ("band_centroid_sweep", "谱心扫描", "声音'亮度中心'越高，亮区越往后移", "sun", "中级", {}),
        ("beat_chase_sequential", "节拍追逐", "每拍亮点沿序列推进一格", "arrows-right", "中级", {}),
        ("beat_pingpong", "节拍往返", "亮点在序列上往返弹跳", "arrows-left-right", "中级", {}),
        (
            "beat_euclid_ring",
            "欧几里得节奏",
            "脉冲按欧氏图案分布到设备，节奏型丰富",
            "circle-dots",
            "中级",
            {"pulses": 5, "steps": 16},
        ),
        ("bpm_sync_wave", "BPM锁定波", "波速恰好每拍推进一台，快慢曲都自动对齐", "sine-wave", "中级", {}),
        ("bpm_sync_scale", "BPM音阶", "设备映射到音阶级数，按拍上行", "music", "中级", {}),
        ("onset_ripple", "起音涟漪", "每个瞬态从序列一端向外扩散一圈", "ripple", "中级", {}),
        ("transient_spark", "瞬态火花", "只在起音瞬间确定性随机撒点", "sparkles", "中级", {"sensitivity": 0.25}),
        ("energy_contour_shape", "能量轮廓塑形", "能量走 S 曲线塑形后沿序列铺开", "wave-sine", "中级", {}),
        ("loudness_zone", "响度分区", "按响度把序列切成亮区/暗区，边界随响度滑动", "chart-bar", "中级", {}),
        ("crest_factor", "峰均比驱动", "打击乐（峰均比大）整体更亮，持续音偏暗", "activity", "中级", {}),
        ("spectral_tilt", "频谱倾斜", "高频多则亮端亮、低频多则暗端亮", "sliders", "中级", {}),
        ("pitch_height", "音高高度", "音越高亮的设备越靠后（音高→空间高度）", "stairs-up", "高级", {}),
        ("pitch_octave_fold", "八度折叠", "音高按八度折叠成 12 级音阶条", "piano", "高级", {}),
        ("pitch_glide_trail", "音高拖尾", "亮区跟随音高滑动，后方拖一条渐弱尾", "arrow-right", "高级", {}),
        (
            "pitch_confidence_gate",
            "歌声明亮",
            "只在人声/旋律清晰时亮，纯鼓段不亮",
            "microphone",
            "高级",
            {"threshold": 0.35},
        ),
        ("chord_root_zone", "和弦根音分区", "12 个根音映射到序列 12 区，当前和弦区亮", "circle-half", "高级", {}),
        ("chord_quality_tint", "大小调色彩", "大调/小调分别驱动序列的偶/奇位，和声变化可见", "contrast", "高级", {}),
        ("harmonic_tension", "和声张力", "音高离和弦越远（越不和协）越亮——紧张感可视化", "alert-triangle", "高级", {}),
        ("spectral_centroid_band", "谱心分档", "谱心落在低/中/高三档，分别点亮序列三段", "sun", "高级", {}),
        ("spectral_flux_sweep", "频谱通量扫描", "频谱变化越快，亮带扫过越急", "activity", "高级", {}),
        ("multiband_mosaic", "多频段马赛克", "8 频段按二维棋盘铺到序列，各格独立闪烁", "grid-dots", "高级", {}),
        ("dynamic_range_map", "动态范围反转", "响度越大亮区越往前扩（音量条反着长）", "arrows-left", "高级", {}),
        ("energy_histogram", "能量直方图", "每台设备一个刻度，能量扫到才亮", "chart-bar", "高级", {}),
        ("low_mid_high_cascade", "三段级联", "低→中→高依次点亮，低频先动高频跟上", "layers", "高级", {}),
        ("melody_contour_track", "旋律轮廓轨迹", "滚动记录音高走向并映射到序列，'看见'旋律线", "wave-sine", "专家", {}),
        ("harmony_stack", "和声堆叠", "根音+三度+五度在序列上叠成和弦柱", "stack", "专家", {}),
        ("transient_density_heat", "瞬态密度热图", "起音越密点亮的设备越多（密集鼓段铺满）", "flame", "专家", {}),
        ("beat_phase_spiral", "拍相位螺旋", "拍相位同时驱动位置与亮度，形成旋转感", "rotate", "专家", {}),
        ("pitch_stability_hold", "长音保持", "音高稳定（长音）时保持亮，花腔抖音则闪", "minus", "专家", {}),
        ("full_spectrum_waterfall", "全谱瀑布", "时间→序列轴、8 频段→亮度，随音乐滚动", "wave-saw-tool", "专家", {}),
        ("audio_signature_pulse", "音频指纹脉冲", "多频段组合成确定性图案，随音乐变化撒点", "fingerprint", "专家", {}),
    ]
    return [(v, nm, ds, ic, tr, _p(**ov)) for v, nm, ds, ic, tr, ov in rows]


def build_audio_true_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    entries: list[tuple[EffectPreset, LegacyComputeFn]] = []
    for variant, name, desc, icon, tier, defaults in _preset_table():
        pid = f"atx_{variant}"
        if pid in RETIRED_PRESET_IDS:
            continue
        specs = _audio_params_for(variant, _base_specs(defaults))
        preset = EffectPreset(
            id=pid,
            name=name,
            category="通用/音频",
            description=f"{desc}（真音频：受主界面音频来源控制，无音频时输出静态低值）",
            target_channels=list(ALL_CH),
            params=copy.deepcopy(specs),
            icon=icon,
            tags=["真音频", tier, "通用/音频"],
        )
        entries.append((preset, _make_true_audio_kernel(variant)))
    return entries


def create_audio_true_plugin() -> LegacyFamilyEffectPlugin:
    return LegacyFamilyEffectPlugin("legacy_audio_true", build_audio_true_presets())


__all__ = [
    "AudioEffectRuntime",
    "AudioEffectState",
    "AudioRead",
    "build_audio_true_presets",
    "create_audio_true_plugin",
]
