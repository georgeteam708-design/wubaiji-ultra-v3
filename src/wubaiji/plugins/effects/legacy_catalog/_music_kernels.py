"""Musical and envelope legacy preset family (`r189_*`, 16 live presets)."""

from __future__ import annotations

import copy
import math
from bisect import bisect_left
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._audio_true import AudioRead
from wubaiji.plugins.effects.legacy_catalog._audit import RETIRED_PRESET_IDS
from wubaiji.plugins.effects.legacy_catalog._base import (
    ALL_CH,
    LegacyComputeFn,
    LegacyFamilyEffectPlugin,
    clamp01,
)
from wubaiji.plugins.effects.registry import EffectFrame, EffectPreset, ParamSpec

AUDIO_MUSIC_IDS = frozenset(
    "r189_audio_" + suffix
    for suffix in (
        "peak_memory",
        "band_envelope",
        "onset_relay",
        "onset_echo",
        "spectrum_memory",
        "interval_open",
        "chord_wipe",
        "bar_steps",
        "phrase_rest",
        "band_dialogue",
        "dynamic_focus",
        "spectral_change",
    )
)

_SPECS: dict[str, tuple[str, int | float, float, float, str]] = {
    "attack": ("进入秒数", 0.25, 0.02, 3.0, "从零到目标值的时间；增大可放慢进入。"),
    "hold": ("保持秒数", 0.6, 0.02, 3.0, "保持满幅或事件记忆的时间。"),
    "release": ("回落秒数", 0.5, 0.02, 3.0, "从目标值回落的时间；增大可延长尾部。"),
    "rest": ("间歇秒数", 0.4, 0.0, 3.0, "退出后保持空场的时间。"),
    "group_size": ("每组台数", 4, 1, 32, "相邻多少台设备一起交接。"),
    "stagger": ("交接间隔", 0.3, 0.02, 2.0, "下一组开始的间隔；短于当前组时长会交叠。"),
    "cycle_a": ("奇数组周期", 0.6, 0.1, 3.0, "奇数设备的独立节拍周期，单位秒。"),
    "cycle_b": ("偶数组周期", 0.9, 0.1, 3.0, "偶数设备的独立节拍周期，单位秒。"),
    "duty_a": ("奇数组亮时", 0.35, 0.05, 0.95, "奇数设备每周期点亮的比例。"),
    "duty_b": ("偶数组亮时", 0.45, 0.05, 0.95, "偶数设备每周期点亮的比例。"),
    "mix": ("两拍混合", 0.15, 0.0, 0.5, "把另一组节拍混入本组；0保持两组独立。"),
    "steps": ("循环步数", 8, 2, 16, "一次编排循环包含多少步。"),
    "accent_every": ("重拍间隔", 4, 2, 8, "每隔多少步出现一个重拍。"),
    "accent_level": ("重拍幅度", 1.0, 0.1, 1.0, "重拍的输出幅度。"),
    "weak_level": ("弱拍幅度", 0.35, 0.0, 1.0, "普通步的输出幅度。"),
    "duty": ("点亮比例", 0.55, 0.05, 0.95, "每步点亮的时间比例。"),
    "rate": ("每秒步数", 3.0, 0.2, 8.0, "每秒向下一步推进多少次。"),
    "band": ("频段序号", 0, 0, 7, "0为最低频，7为最高频；只跟随选定频段。"),
    "threshold": ("触发阈值", 0.35, 0.05, 0.95, "越高需要越强的起音或频段变化才触发。"),
    "travel": ("行进秒数", 0.8, 0.15, 3.0, "一次起音从序列首走到尾的时间。"),
    "width": ("亮带宽度", 0.14, 0.03, 0.6, "亮带占设备序列的比例；与整体效果宽窄独立。"),
    "echo_delay": ("回声间隔", 0.25, 0.08, 1.0, "一次起音之后各次回声的间隔秒数。"),
    "echo_count": ("回声次数", 3, 2, 6, "一次起音形成多少次依次减弱的回声。"),
    "decay": ("尾部衰减", 0.6, 0.08, 0.95, "回声幅度保留比例；谱变效果中为衰减秒数。"),
    "history_seconds": ("回看秒数", 1.0, 0.15, 3.0, "序列尾部展示多久之前的真实频谱。"),
    "band_count": ("展示频段", 8, 2, 8, "按序列交织展示最低开始的多少个频段。"),
    "contrast": ("细节对比", 2.0, 0.3, 5.0, "扩大频谱细节或相对近期背景的音量差。"),
    "interval_scale": ("满幅音程", 12.0, 2.0, 24.0, "达到满幅展开所需的音高跳进，单位半音。"),
    "transition": ("换景秒数", 0.7, 0.1, 2.0, "检测到和弦变化后，新和声图案擦入的时间。"),
    "background": ("背景幅度", 0.12, 0.0, 0.7, "未激活区域保留的输出幅度。"),
    "beats_per_bar": ("每句拍数", 4, 2, 8, "检测到多少次真实拍相位过零后重新从首位开始。"),
    "accent": ("普通拍幅度", 0.55, 0.1, 1.0, "首拍满幅，其余各拍采用此幅度。"),
    "rest_seconds": ("间隙等待", 0.6, 0.1, 2.0, "连续多久没有新起音才开始收束。"),
    "margin": ("对答门槛", 0.1, 0.02, 0.7, "低高频差超过此值才换侧；接近时保留上一侧。"),
    "window": ("背景窗口", 1.0, 0.15, 3.0, "用多久的近期平均音量作为背景参照。"),
    "gain": ("变化增益", 3.0, 0.5, 6.0, "放大真实频谱差分；平稳输入保持无事件。"),
}

_DEFINITIONS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "phrase_envelope",
        "四段呼吸",
        "自由设置进入、保持、退出、间歇，适合安静场景与段落衔接。",
        "通用/渐变",
        "基础",
        "attack hold release rest curve",
    ),
    (
        "group_overlap_relay",
        "交叠接力",
        "相邻组按独立进入与退出时间交接，可留空隙或连续交叠。",
        "通用/编排",
        "进阶",
        "group_size attack hold release stagger",
    ),
    (
        "dual_clock_weave",
        "双拍交织",
        "奇偶设备跟随不同周期，两组节拍可独立或少量混合。",
        "通用/编排",
        "进阶",
        "cycle_a cycle_b duty_a duty_b mix",
    ),
    (
        "accent_step_cycle",
        "重音步进",
        "按步轮流点亮，自由安排重拍间隔与强弱幅度。",
        "通用/编排",
        "进阶",
        "steps accent_every accent_level weak_level duty rate",
    ),
    (
        "audio_peak_memory",
        "峰值记忆",
        "保留真实声音尖峰，再缓缓回落，短促细节不会一闪消失。",
        "通用/音频",
        "基础",
        "hold release",
    ),
    (
        "audio_band_envelope",
        "频段柔响",
        "指定频段控制输出，进入与回落速度分别可调。",
        "通用/音频",
        "基础",
        "band attack release",
    ),
    (
        "audio_onset_relay",
        "音落接力",
        "每次真实起音发出独立亮带，声音结束后继续走完序列。",
        "通用/音频",
        "进阶",
        "threshold travel width",
    ),
    (
        "audio_onset_echo",
        "音落回声",
        "一次真实起音触发多次错位回声，按设定间隔逐次减弱。",
        "通用/音频",
        "进阶",
        "threshold echo_delay echo_count decay",
    ),
    (
        "audio_spectrum_memory",
        "谱纹记忆",
        "把过去的真实频谱铺成时间轨迹，可看出声音纹理的变化。",
        "通用/音频",
        "进阶",
        "history_seconds band_count contrast",
    ),
    (
        "audio_interval_open",
        "音程展开",
        "旋律向上跳进从中心展开，向下跳进从两端收拢。",
        "通用/音频",
        "高级",
        "interval_scale hold",
    ),
    (
        "audio_chord_wipe",
        "和声换景",
        "换和弦时擦入新和声图案；稳定和弦保持静驻。",
        "通用/音频",
        "高级",
        "transition background",
    ),
    (
        "audio_bar_steps",
        "小节接力",
        "跟随真实拍相位逐拍接力，句首重拍，其余拍可调强度。",
        "通用/音频",
        "进阶",
        "beats_per_bar accent width",
    ),
    (
        "audio_phrase_rest",
        "间隙收束",
        "乐句间隙后从两端收束，新的起音重新打开空间。",
        "通用/音频",
        "高级",
        "rest_seconds release threshold",
    ),
    (
        "audio_band_dialogue",
        "音色对答",
        "低频与高频轮流主导两侧，音色接近时保留上一侧。",
        "通用/音频",
        "进阶",
        "margin background",
    ),
    (
        "audio_dynamic_focus",
        "动态聚焦",
        "相对近期背景更突出的声音细节，改变亮带的位置和幅度。",
        "通用/音频",
        "高级",
        "window contrast width",
    ),
    (
        "audio_spectral_change",
        "谱变扫描",
        "真实频段能量突增才产生亮点，平稳声音不会凭空运动。",
        "通用/音频",
        "高级",
        "threshold gain decay",
    ),
)


class MusicHistoryState:
    """Bounded snapshots for musical effects."""

    def __init__(self) -> None:
        self.samples: deque[tuple[float, AudioRead]] = deque(maxlen=256)
        self.effect_time: float | None = None
        self.beats: int = 0
        self.dialogue: dict[float, bool] = {}

    def reset(self) -> None:
        self.samples.clear()
        self.effect_time = None
        self.beats = 0
        self.dialogue.clear()

    def begin_frame(self, t: float) -> None:
        if self.effect_time is not None and t < self.effect_time:
            self.reset()
        self.effect_time = t

    def advance(self, audio: AudioRead, timestamp: float) -> None:
        if not audio.ok:
            self.reset()
            return
        if self.samples and timestamp < self.samples[-1][0]:
            self.reset()
        if not self.samples or timestamp != self.samples[-1][0]:
            if self.samples and audio.beat_phase < self.samples[-1][1].beat_phase - 0.4:
                self.beats += 1
            self.samples.append((timestamp, audio))


def _recent(state: MusicHistoryState, seconds: float) -> list[tuple[float, AudioRead]]:
    if not state.samples:
        return []
    now = state.samples[-1][0]
    return [(now - t, a) for t, a in state.samples if now - t <= seconds]


def _onset_events(state: MusicHistoryState, threshold: float) -> list[tuple[float, float]]:
    events: list[tuple[float, float]] = []
    previous = 0.0
    now = state.samples[-1][0] if state.samples else 0.0
    for t, audio in state.samples:
        if audio.onset >= threshold and previous < threshold:
            events.append((now - t, audio.onset))
        previous = audio.onset
    return events


def _last_change(state: MusicHistoryState, field_fn: Callable[[AudioRead], Any]) -> tuple[float, Any, Any] | None:
    previous: Any = None
    change: tuple[float, Any, Any] | None = None
    now = state.samples[-1][0] if state.samples else 0.0
    for t, audio in state.samples:
        value = field_fn(audio)
        if previous is not None and value is not None and value != previous:
            change = (now - t, previous, value)
        previous = value
    return change


def _sample_at_age(state: MusicHistoryState, age: float) -> AudioRead | None:
    if not state.samples:
        return None
    target = state.samples[-1][0] - age
    index = min(len(state.samples) - 1, bisect_left(state.samples, target, key=lambda sample: sample[0]))
    before = max(0, index - 1)
    selected = min((before, index), key=lambda i: abs(state.samples[i][0] - target))
    return state.samples[selected][1]


def _band_envelope(state: MusicHistoryState, params: dict[str, Any]) -> float:
    value, previous_t = 0.0, None
    band = int(params.get("band", 0))
    for t, audio in state.samples:
        target = audio.band(band)
        dt = max(0.0, t - previous_t) if previous_t is not None else 0.025
        tau = float(params["attack"]) if target > value else float(params["release"])
        value += (target - value) * min(1.0, dt / max(0.02, tau))
        previous_t = t
    return value


def _spectral_changes(state: MusicHistoryState, threshold: float) -> list[tuple[float, list[float]]]:
    output: list[tuple[float, list[float]]] = []
    previous: AudioRead | None = None
    now = state.samples[-1][0] if state.samples else 0.0
    for t, audio in state.samples:
        if previous is not None:
            delta = [max(0.0, v - old - threshold) for v, old in zip(audio.bands, previous.bands, strict=False)]
            output.append((now - t, delta))
        previous = audio
    return output


def _ease(value: float, curve: str = "平滑") -> float:
    v = clamp01(value)
    return v * v * (3.0 - 2.0 * v) if curve == "平滑" else v


def _segment(t: float, params: dict[str, Any]) -> float:
    attack, hold, release = float(params["attack"]), float(params["hold"]), float(params["release"])
    curve = str(params.get("curve", "平滑"))
    if t < 0:
        return 0.0
    if t < attack:
        return _ease(t / max(0.02, attack), curve)
    if t < attack + hold:
        return 1.0
    return 1.0 - _ease((t - attack - hold) / max(0.02, release), curve)


@dataclass
class MusicFrame:
    """Evaluated music frame context shared across fixtures in a render step."""

    t: float
    count: int
    params: dict[str, Any]
    audio: AudioRead
    history: MusicHistoryState
    events: list[tuple[float, float]]
    features: dict[str, Any] = field(default_factory=dict)


def _phrase(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    cycle = float(p["attack"]) + float(p["hold"]) + float(p["release"]) + float(p["rest"])
    return _segment(frame.t % max(0.02, cycle), p)


def _relay(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    size = max(1, int(p["group_size"]))
    groups = max(1, math.ceil(frame.count / size))
    cycle = groups * float(p["stagger"]) + float(p["attack"]) + float(p["hold"]) + float(p["release"])
    local = (frame.t - (index // size) * float(p["stagger"])) % max(0.02, cycle)
    return _segment(local, p)


def _dual_clock(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    a = float((frame.t / float(p["cycle_a"])) % 1.0 < float(p["duty_a"]))
    b = float((frame.t / float(p["cycle_b"])) % 1.0 < float(p["duty_b"]))
    primary, other = (a, b) if index % 2 == 0 else (b, a)
    mix = float(p["mix"])
    return primary * (1.0 - mix) + other * mix


def _accent_cycle(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    steps = max(1, int(p["steps"]))
    step = int(frame.t * float(p["rate"])) % steps
    accent_every = max(1, int(p["accent_every"]))
    level = float(p["accent_level"]) if step % accent_every == 0 else float(p["weak_level"])
    gate = (frame.t * float(p["rate"])) % 1.0 < float(p["duty"])
    return level if gate and index % steps == step else 0.0


def _peak_memory(frame: MusicFrame, pos: float, index: int) -> float:
    peak = float(frame.features["value"])
    return peak if pos <= peak else 0.0


def _peak_value(frame: MusicFrame) -> float:
    p = frame.params
    values = [
        a.peak * clamp01(1.0 - max(0.0, age - float(p["hold"])) / float(p["release"]))
        for age, a in _recent(frame.history, float(p["hold"]) + float(p["release"]))
    ]
    return max(values, default=0.0)


def _band_response(frame: MusicFrame, pos: float, index: int) -> float:
    return float(frame.features["value"])


def _onset_relay(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    travel = float(p["travel"])
    width = float(p["width"])
    waves = [
        strength * math.exp(-(((pos - age / travel) / width) ** 2))
        for age, strength in frame.events
        if age <= travel * 1.15
    ]
    return max(waves, default=0.0)


def _onset_echo(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    echo_count = int(p["echo_count"])
    echo_delay = float(p["echo_delay"])
    decay = float(p["decay"])
    waves = [
        strength * (decay**echo) * math.exp(-max(0.0, age - echo * echo_delay) * 15.0)
        for age, strength in frame.events
        for echo in range(echo_count)
        if 0.0 <= age - echo * echo_delay < 0.3 and index % echo_count == echo
    ]
    return max(waves, default=0.0)


def _spectrum_memory(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    past = _sample_at_age(frame.history, pos * float(p["history_seconds"]))
    return clamp01(past.band(index % int(p["band_count"])) * float(p["contrast"])) if past else 0.0


def _interval_open(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    event = frame.features["value"]
    if event is None:
        return 0.0
    age, before, after = event
    extent = min(1.0, abs(after - before) / float(p["interval_scale"])) * clamp01(1.0 - age / float(p["hold"]))
    distance = abs(pos - 0.5) * 2.0
    return clamp01((extent - distance) * 6.0) if after >= before else clamp01((distance - (1.0 - extent)) * 6.0)


def _chord_wipe(frame: MusicFrame, pos: float, index: int) -> float:
    root = frame.audio.chord_tone()
    quality = frame.audio.chord_quality
    if root < 0 or quality not in {"major", "minor"}:
        return 0.0
    p = frame.params
    event = frame.features["value"]
    progress = min(1.0, event[0] / float(p["transition"])) if event else 1.0
    third = 3 if quality == "minor" else 4
    selected = index % 12 in {root, (root + third) % 12, (root + 7) % 12}
    return 1.0 if selected and pos <= progress else float(p["background"])


def _bar_steps(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    beats_per_bar = int(p["beats_per_bar"])
    step = int(frame.features["value"]) % beats_per_bar
    target = step / max(1, beats_per_bar - 1)
    level = 1.0 if step == 0 else float(p["accent"])
    return level * math.exp(-(((pos - target) / float(p["width"])) ** 2))


def _phrase_rest(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    age = min((age for age, _s in frame.events), default=frame.t)
    opening = clamp01(1.0 - max(0.0, age - float(p["rest_seconds"])) / float(p["release"]))
    return opening if abs(pos - 0.5) * 2.0 <= opening else 0.0


def _band_dialogue(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    side = bool(frame.features["value"])
    active = pos >= 0.5 if side else pos < 0.5
    return (0.5 + frame.audio.rms * 0.5) if active else float(p["background"])


def _dynamic_focus(frame: MusicFrame, pos: float, index: int) -> float:
    p = frame.params
    average = float(frame.features["value"])
    contrast = clamp01(0.5 + (frame.audio.rms - average) * float(p["contrast"]))
    return contrast * math.exp(-(((pos - contrast) / float(p["width"])) ** 2))


def _spectral_change(frame: MusicFrame, pos: float, index: int) -> float:
    return float(frame.features["value"][index % 8])


def _band_side(frame: MusicFrame) -> bool:
    margin = float(frame.params["margin"])
    state = frame.history
    side = state.dialogue.get(margin, False)
    if abs(frame.audio.high - frame.audio.low) > margin:
        side = frame.audio.high >= frame.audio.low
    if margin not in state.dialogue and len(state.dialogue) >= 16:
        del state.dialogue[next(iter(state.dialogue))]
    state.dialogue[margin] = side
    return side


def _average(frame: MusicFrame) -> float:
    values = [a.rms for _age, a in _recent(frame.history, float(frame.params["window"]))]
    return sum(values) / max(1, len(values))


def _spectral_values(frame: MusicFrame) -> list[float]:
    p = frame.params
    changes = _spectral_changes(frame.history, float(p["threshold"]))
    return [
        max(
            (
                delta[band] * float(p["gain"]) * math.exp(-age / float(p["decay"]))
                for age, delta in changes
                if band < len(delta)
            ),
            default=0.0,
        )
        for band in range(8)
    ]


_PREPARERS: dict[str, Callable[[MusicFrame], Any]] = {
    "audio_peak_memory": _peak_value,
    "audio_band_envelope": lambda f: _band_envelope(f.history, f.params),
    "audio_interval_open": lambda f: _last_change(f.history, lambda a: a.pitch if a.pitch_conf > 0 else None),
    "audio_chord_wipe": lambda f: _last_change(
        f.history, lambda a: (a.chord_root, a.chord_quality) if a.chord_root >= 0 else None
    ),
    "audio_bar_steps": lambda f: f.history.beats,
    "audio_band_dialogue": _band_side,
    "audio_dynamic_focus": _average,
    "audio_spectral_change": _spectral_values,
}

_KERNELS: dict[str, Callable[[MusicFrame, float, int], float]] = {
    "phrase_envelope": _phrase,
    "group_overlap_relay": _relay,
    "dual_clock_weave": _dual_clock,
    "accent_step_cycle": _accent_cycle,
    "audio_peak_memory": _peak_memory,
    "audio_band_envelope": _band_response,
    "audio_onset_relay": _onset_relay,
    "audio_onset_echo": _onset_echo,
    "audio_spectrum_memory": _spectrum_memory,
    "audio_interval_open": _interval_open,
    "audio_chord_wipe": _chord_wipe,
    "audio_bar_steps": _bar_steps,
    "audio_phrase_rest": _phrase_rest,
    "audio_band_dialogue": _band_dialogue,
    "audio_dynamic_focus": _dynamic_focus,
    "audio_spectral_change": _spectral_change,
}


def _spec(key: str) -> ParamSpec:
    if key == "curve":
        return ParamSpec(
            key,
            "进入曲线",
            "choice",
            "平滑",
            choices=["平滑", "线性"],
            tooltip="平滑让起落两端变柔；线性保持匀速。",
        )
    label, default, low, high, tooltip = _SPECS[key]
    kind = "int" if isinstance(default, int) else "float"
    return ParamSpec(key, label, kind, default, low, high, 1 if kind == "int" else 0.01, tooltip=tooltip)


def _make_music_kernel(variant: str, defaults: dict[str, Any]) -> LegacyComputeFn:
    kernel = _KERNELS[variant]
    preparer = _PREPARERS.get(variant)

    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        merged = defaults | params
        raw_audio = merged.get("_audio_data") or merged.get("_audio_frame") or {}
        audio = AudioRead(raw_audio)
        musical = variant.startswith("audio_")
        live = (not musical) or (audio.ok and callable(merged.get("_audio_provider")))
        history = merged.get("_audio_runtime")
        if not isinstance(history, MusicHistoryState):
            history = MusicHistoryState()
        ts = float(raw_audio.get("t", t)) if isinstance(raw_audio, Mapping) else float(t)
        if musical:
            history.advance(audio, ts)
        events = _onset_events(history, float(merged.get("threshold", 0.35))) if musical else []
        frame = MusicFrame(float(t), len(sorted_fx), merged, audio, history, events)
        if preparer is not None and live:
            frame.features["value"] = preparer(frame)
        lo, hi, ch = int(merged["lo"]), int(merged["hi"]), str(merged["ch_type"])
        n_denom = max(1, len(sorted_fx) - 1)
        for i, (original, _fixture) in enumerate(sorted_fx):
            weight = kernel(frame, i / n_denom, i) if live else 0.0
            ef.values[original][ch] = int(lo + clamp01(weight) * (hi - lo))

    return _fn


def build_music_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    common = [
        ParamSpec(
            "ch_type", "输出通道", "choice", "dimmer", choices=list(ALL_CH), tooltip="选择这些设备上要驱动的物理通道。"
        ),
        ParamSpec("lo", "输出低值", "int", 0, 0, 255, 1, tooltip="输出范围的低端。"),
        ParamSpec("hi", "输出高值", "int", 255, 0, 255, 1, tooltip="输出范围的高端。"),
    ]
    entries: list[tuple[EffectPreset, LegacyComputeFn]] = []
    for variant, name, description, category, level, keys in _DEFINITIONS:
        pid = f"r189_{variant}"
        if pid in RETIRED_PRESET_IDS:
            continue
        params = copy.deepcopy(common) + [_spec(k) for k in keys.split()]
        preset = EffectPreset(
            id=pid,
            name=name,
            category=category,
            description=description,
            target_channels=list(ALL_CH),
            params=params,
            icon="music" if variant.startswith("audio_") else "wave-sine",
            tags=[level, "音乐编排" if variant.startswith("audio_") else "编排"],
        )
        entries.append((preset, _make_music_kernel(variant, preset.default_params())))
    return entries


def create_music_plugin() -> LegacyFamilyEffectPlugin:
    return LegacyFamilyEffectPlugin("legacy_music_kernels", build_music_presets())


__all__ = ["AUDIO_MUSIC_IDS", "MusicHistoryState", "build_music_presets", "create_music_plugin"]
