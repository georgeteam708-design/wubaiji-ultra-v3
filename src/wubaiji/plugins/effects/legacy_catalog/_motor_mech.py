"""Motor group/parity/phase-shift legacy preset family (`motor_grp_*`, 12 live presets)."""

from __future__ import annotations

from typing import Any

from wubaiji.plugins.effects.legacy_catalog._audit import RETIRED_PRESET_IDS
from wubaiji.plugins.effects.legacy_catalog._base import LegacyComputeFn, LegacyFamilyEffectPlugin
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_r as _clamp,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    sine_raw as _sine_raw,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    wave_bipolar as _waveshape,
)
from wubaiji.plugins.effects.ordering import width_factor
from wubaiji.plugins.effects.registry import EffectFrame, EffectPreset, ParamSpec

_CAT = "电机/编组"
_MOTOR_CH = ["motor_x", "motor_y", "motor_z"]
_WAVE_CHOICES = ["正弦", "三角", "平滑"]
_ORIGIN_CHOICES = ["左→右", "右→左", "中心→两边", "两边→中心"]
_ORIGIN_MAP = {
    "左→右": "left_right",
    "右→左": "right_left",
    "中心→两边": "center_out",
    "两边→中心": "edge_in",
}
_TAG_BASIC = ["motor", "mech", "r173", "基础"]
_TAG_MID = ["motor", "mech", "r173", "中级"]
_TAG_ADV = ["motor", "mech", "r173", "高级"]


def _origin_pos(seq_i: int, n: int, origin_label: str) -> float:
    code = _ORIGIN_MAP.get(origin_label, "left_right")
    if code == "right_left":
        return float(n - 1 - seq_i)
    if n <= 1:
        return 0.0
    mid = (n - 1) / 2.0
    dist = abs(seq_i - mid)
    if code == "center_out":
        return dist
    if code == "edge_in":
        return mid - dist
    return float(seq_i)


def _group_of(pos: float, group_size: int) -> tuple[int, float]:
    gs = max(1, int(group_size))
    group_idx = int(pos // gs)
    return group_idx, pos - group_idx * gs


def _read_common(params: dict[str, Any]) -> tuple[float, float, float, str, str]:
    return (
        float(params.get("speed", 1.0)),
        float(params.get("amplitude", 60.0)),
        float(params.get("center", 128.0)),
        str(params.get("waveform", "正弦")),
        str(params.get("ch", "motor_x")),
    )


def _read_xy(
    params: dict[str, Any], amp_x_def: float, amp_y_def: float
) -> tuple[float, float, float, float, float, str]:
    return (
        float(params.get("speed", 1.0)),
        float(params.get("amp_x", amp_x_def)),
        float(params.get("amp_y", amp_y_def)),
        float(params.get("center_x", 128.0)),
        float(params.get("center_y", 128.0)),
        str(params.get("waveform", "正弦")),
    )


def _breathing_envelope(t: float, n: int, params: dict[str, Any]) -> list[float]:
    group_size = int(params.get("group_size", 3))
    speed = float(params.get("breath_speed", 0.3))
    degrees = float(params.get("breath_phase_deg", 60.0))
    values = [0.5 + 0.5 * _sine_raw(t * speed + degrees / 360.0 * _group_of(float(i), group_size)[0]) for i in range(n)]
    wf = width_factor(params)
    if wf >= 0.999 or len(values) <= 1:
        return values
    half = wf / 2.0
    out: list[float] = []
    for idx, val in enumerate(values):
        ph = idx / max(1, len(values) - 1)
        if ph < 0.5 - half or ph > 0.5 + half:
            out.append(0.0)
        else:
            out.append(val)
    return out


def _oddeven(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    invert = bool(params.get("invert", False))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        sign = -1.0 if (seq_i % 2 == 1) else 1.0
        if invert:
            sign = -sign
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed) * sign)


def _cluster_step(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    group_size, out_deg = int(params.get("group_size", 4)), float(params.get("group_phase_deg", 45.0))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, _pig = _group_of(float(seq_i), group_size)
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed + out_deg / 360.0 * group_idx))


def _mirror_invert(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    invert = bool(params.get("invert", False))
    band = max(1, int(params.get("mirror_band", 3)))
    mid = (len(sorted_fx) - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        band_idx = int(abs(seq_i - mid) // band)
        sign = -1.0 if (band_idx % 2 == 1) else 1.0
        if invert:
            sign = -sign
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed) * sign)


def _center_alt(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    group_size, out_deg = int(params.get("group_size", 3)), float(params.get("group_phase_deg", 20.0))
    origin, invert = str(params.get("origin", "中心→两边")), bool(params.get("invert", False))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, _pig = _group_of(_origin_pos(seq_i, n, origin), group_size)
        sign = -1.0 if (group_idx % 2 == 1) else 1.0
        if invert:
            sign = -sign
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed + out_deg / 360.0 * group_idx) * sign)


def _wave_step(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    group_size, in_deg, origin = (
        int(params.get("group_size", 4)),
        float(params.get("in_group_phase_deg", 30.0)),
        str(params.get("origin", "左→右")),
    )
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        _gidx, pig = _group_of(_origin_pos(seq_i, n, origin), group_size)
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed + in_deg / 360.0 * pig))


def _origin_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    out_deg, origin = float(params.get("phase_step_deg", 15.0)), str(params.get("origin", "中心→两边"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        pos = _origin_pos(seq_i, n, origin)
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed + out_deg / 360.0 * pos))


def _breathing_groups(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    envs = _breathing_envelope(t, len(sorted_fx), params)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = _clamp(center + amp * envs[seq_i] * _waveshape(shape, t * speed))


def _cross_weave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp_x, amp_y, center_x, center_y, shape = _read_xy(params, 60.0, 40.0)
    group_size = int(params.get("group_size", 2))
    out_deg, in_deg = float(params.get("group_phase_deg", 90.0)), float(params.get("in_group_phase_deg", 60.0))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, pig = _group_of(float(seq_i), group_size)
        sign = -1.0 if (group_idx % 2 == 1) else 1.0
        base_phase = t * speed + out_deg / 360.0 * group_idx + in_deg / 360.0 * pig
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp(center_x + amp_x * _waveshape(shape, base_phase) * sign)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp(center_y + amp_y * _waveshape(shape, base_phase + 0.25) * sign)


def _parity_autoswap(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    group_size = int(params.get("group_size", 2))
    swap_period = max(0.5, float(params.get("swap_period", 4.0)))
    swap_sign = -1.0 if (int(t // swap_period) % 2 == 1) else 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, _pig = _group_of(float(seq_i), group_size)
        base_sign = -1.0 if (group_idx % 2 == 1) else 1.0
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed) * base_sign * swap_sign)


def _phase_morph(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    group_size, morph_period, max_deg = (
        int(params.get("group_size", 3)),
        max(1.0, float(params.get("morph_period", 8.0))),
        float(params.get("max_phase_deg", 180.0)),
    )
    out_deg = (1.0 - abs(((t / morph_period) % 2.0) - 1.0)) * max_deg
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, _pig = _group_of(float(seq_i), group_size)
        ef.values[orig_i][ch] = _clamp(center + amp * _waveshape(shape, t * speed + out_deg / 360.0 * group_idx))


def _relay(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp, center, shape, ch = _read_common(params)
    group_size = int(params.get("group_size", 4))
    relay_period = max(0.2, float(params.get("relay_period", 2.0)))
    rest_scale = max(0.0, min(1.0, float(params.get("rest_scale", 0.25))))
    group_count = max(1, -(-len(sorted_fx) // max(1, group_size)))
    lead = int(t // relay_period) % group_count
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, _pig = _group_of(float(seq_i), group_size)
        weight = 1.0 if group_idx == lead else rest_scale
        ef.values[orig_i][ch] = _clamp(center + amp * weight * _waveshape(shape, t * speed))


def _dragon_relay(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, amp_x, amp_y, center_x, center_y, shape = _read_xy(params, 60.0, 30.0)
    group_size = int(params.get("group_size", 3))
    morph_period, max_deg = max(1.0, float(params.get("morph_period", 10.0))), float(params.get("max_phase_deg", 200.0))
    relay_period = max(0.2, float(params.get("relay_period", 2.5)))
    rest_scale = max(0.0, min(1.0, float(params.get("rest_scale", 0.35))))
    en_y = bool(params.get("enable_y", True))
    group_count = max(1, -(-len(sorted_fx) // max(1, group_size)))
    lead = int(t // relay_period) % group_count
    out_deg = (1.0 - abs(((t / morph_period) % 2.0) - 1.0)) * max_deg
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx, _pig = _group_of(float(seq_i), group_size)
        weight = 1.0 if group_idx == lead else rest_scale
        phase = t * speed + out_deg / 360.0 * group_idx
        ef.values[orig_i]["motor_x"] = _clamp(center_x + amp_x * weight * _waveshape(shape, phase))
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp(center_y + amp_y * weight * _waveshape(shape, phase + 0.25))


def _p_ch(default: str = "motor_x") -> ParamSpec:
    return ParamSpec("ch", "通道", "choice", default, choices=list(_MOTOR_CH))


def _p_speed() -> ParamSpec:
    return ParamSpec("speed", "速度", "float", 1.0, 0.0, 10.0, 0.1)


def _p_amp(default: float = 60.0) -> ParamSpec:
    return ParamSpec("amplitude", "幅度(度)", "float", default, 0.0, 180.0, 1.0)


def _p_center() -> ParamSpec:
    return ParamSpec("center", "中心值", "float", 128.0, 0.0, 255.0, 1.0)


def _p_wave() -> ParamSpec:
    return ParamSpec("waveform", "波形", "choice", "正弦", choices=list(_WAVE_CHOICES))


def _p_group(default: int = 4) -> ParamSpec:
    return ParamSpec("group_size", "每组大小", "int", default, 1, 16, 1)


def _p_invert() -> ParamSpec:
    return ParamSpec("invert", "反转", "bool", False)


def _p_origin(default: str = "左→右") -> ParamSpec:
    return ParamSpec("origin", "起点方向", "choice", default, choices=list(_ORIGIN_CHOICES))


def _p_deg(key: str, label: str, default: float) -> ParamSpec:
    return ParamSpec(key, label, "float", default, 0.0, 360.0, 1.0, unit="度")


def _p_float(key: str, label: str, default: float, *, lo: float, hi: float, step: float, unit: str = "") -> ParamSpec:
    return ParamSpec(key, label, "float", default, lo, hi, step, unit=unit)


def build_motor_mech_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    defs: list[tuple[EffectPreset, LegacyComputeFn]] = [
        (
            EffectPreset(
                "motor_grp_oddeven",
                "奇偶反相摆动",
                _CAT,
                "喷头按位置序逐台判断奇偶：偶数台与奇数台反相摆动。同一条正弦波，只靠奇偶分组产生左右交替水型。",
                list(_MOTOR_CH),
                [_p_ch(), _p_speed(), _p_amp(), _p_center(), _p_wave(), _p_invert()],
                icon="±1",
                tags=list(_TAG_BASIC),
            ),
            _oddeven,
        ),
        (
            EffectPreset(
                "motor_grp_cluster_step",
                "分组相位步进",
                _CAT,
                "按位置序每 N 台分为一组，组内同相、组间按度数递增相位，形成阶梯式行波（不反相，纯相位差）。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(4),
                    _p_deg("group_phase_deg", "组间相位差(度)", 45.0),
                ],
                icon="⊞N",
                tags=list(_TAG_BASIC),
            ),
            _cluster_step,
        ),
        (
            EffectPreset(
                "motor_grp_mirror_invert",
                "中心镜像反相",
                _CAT,
                "以中点为轴按距中心带宽分同心带交替反相，带宽默认3台，非简单两分，呈现中心对称的多层水型。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_invert(),
                    ParamSpec("mirror_band", "镜像带宽", "int", 3, 1, 8, 1),
                ],
                icon="⇋|",
                tags=list(_TAG_BASIC),
            ),
            _mirror_invert,
        ),
        (
            EffectPreset(
                "motor_grp_center_alt",
                "中心扩散交替分组",
                _CAT,
                "按起点方向（默认中心→两边）重排位置序后做组级奇偶反相，再叠加组间相位差，形成从中心向两端扩散的交替水型。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(3),
                    _p_origin("中心→两边"),
                    _p_invert(),
                    _p_deg("group_phase_deg", "组间相位差(度)", 20.0),
                ],
                icon="◎⇋",
                tags=list(_TAG_MID),
            ),
            _center_alt,
        ),
        (
            EffectPreset(
                "motor_grp_wave_step",
                "组内行波步进",
                _CAT,
                "组内按位置递增相位形成小行波，组与组之间保持同步——与'分组相位步进'互补：那个是组间步进，这个是组内步进。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(4),
                    _p_origin("左→右"),
                    _p_deg("in_group_phase_deg", "组内相位差(度)", 30.0),
                ],
                icon="≋N",
                tags=list(_TAG_MID),
            ),
            _wave_step,
        ),
        (
            EffectPreset(
                "motor_grp_origin_wave",
                "起点方向行波",
                _CAT,
                "不分组，按起点方向对每台设备施加连续相位步进，默认中心→两边：水型从中心向两端连续扩散（可切换四种起点方向）。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_origin("中心→两边"),
                    _p_deg("phase_step_deg", "逐台相位差(度)", 15.0),
                ],
                icon="⇢◎",
                tags=list(_TAG_MID),
            ),
            _origin_wave,
        ),
        (
            EffectPreset(
                "motor_grp_breathing_groups",
                "分组呼吸振幅",
                _CAT,
                "全组共享同一相位摆动，只有振幅按组做慢速呼吸并组间错相——振幅域分组，区别于本族其余预设的相位域分组。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(3),
                    _p_float("breath_speed", "呼吸速度", 0.3, lo=0.0, hi=2.0, step=0.05),
                    _p_deg("breath_phase_deg", "组间呼吸相位差(度)", 60.0),
                ],
                icon="◐N",
                tags=list(_TAG_MID),
            ),
            _breathing_groups,
        ),
        (
            EffectPreset(
                "motor_grp_cross_weave",
                "分组交叉编织",
                _CAT,
                "组级奇偶反相 + 组间相位差 + 组内相位差三者叠加，XY 双轴联动，呈现较复杂的交叉编织水型。",
                ["motor_x", "motor_y"],
                [
                    _p_speed(),
                    _p_float("amp_x", "X幅度(度)", 60.0, lo=0.0, hi=180.0, step=1.0),
                    _p_float("amp_y", "Y幅度(度)", 40.0, lo=0.0, hi=180.0, step=1.0),
                    _p_float("center_x", "X中心值", 128.0, lo=0.0, hi=255.0, step=1.0),
                    _p_float("center_y", "Y中心值", 128.0, lo=0.0, hi=255.0, step=1.0),
                    _p_wave(),
                    _p_group(2),
                    _p_deg("group_phase_deg", "组间相位差(度)", 90.0),
                    _p_deg("in_group_phase_deg", "组内相位差(度)", 60.0),
                    ParamSpec("enable_x", "启用X轴", "bool", True),
                    ParamSpec("enable_y", "启用Y轴", "bool", True),
                ],
                icon="⇄◇",
                tags=list(_TAG_ADV),
            ),
            _cross_weave,
        ),
        (
            EffectPreset(
                "motor_grp_parity_autoswap",
                "奇偶自动交替演变",
                _CAT,
                "组级奇偶反相的'哪一组为正'每隔固定周期整体互换，呈现周期性的整体极性翻转（区别于静态奇偶反相）。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(2),
                    _p_float("swap_period", "交替周期(秒)", 4.0, lo=0.5, hi=30.0, step=0.5, unit="秒"),
                ],
                icon="⇄T",
                tags=list(_TAG_ADV),
            ),
            _parity_autoswap,
        ),
        (
            EffectPreset(
                "motor_grp_phase_morph",
                "相位演变：同步→龙形→交叉",
                _CAT,
                (
                    "组间相位差按三角包络随时间从 0°(同步)升到最大值(交叉/近似整组反相)再回落，"
                    "中间过程呈现行波式龙形摆动。"
                ),
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(3),
                    _p_float("morph_period", "演变周期(秒)", 8.0, lo=1.0, hi=30.0, step=0.5, unit="秒"),
                    _p_deg("max_phase_deg", "最大相位差(度)", 180.0),
                ],
                icon="∿⇌",
                tags=list(_TAG_ADV),
            ),
            _phase_morph,
        ),
        (
            EffectPreset(
                "motor_grp_relay",
                "分组接力",
                _CAT,
                "全体同相摆动，但'接力棒'按周期在各组之间轮转：接力组振幅全开，其余组振幅降至设定比例。",
                list(_MOTOR_CH),
                [
                    _p_ch(),
                    _p_speed(),
                    _p_amp(),
                    _p_center(),
                    _p_wave(),
                    _p_group(4),
                    _p_float("relay_period", "接力周期(秒)", 2.0, lo=0.2, hi=10.0, step=0.1, unit="秒"),
                    _p_float("rest_scale", "非接力组幅度比例", 0.25, lo=0.0, hi=1.0, step=0.05),
                ],
                icon="▶N",
                tags=list(_TAG_ADV),
            ),
            _relay,
        ),
        (
            EffectPreset(
                "motor_grp_dragon_relay",
                "龙形接力演变",
                _CAT,
                "相位差扫描(同步→龙形→交叉)与分组接力振幅同时叠加，XY 双轴联动——展示编组+相位差+演变的复杂水型。",
                ["motor_x", "motor_y"],
                [
                    _p_speed(),
                    _p_float("amp_x", "X幅度(度)", 60.0, lo=0.0, hi=180.0, step=1.0),
                    _p_float("amp_y", "Y幅度(度)", 30.0, lo=0.0, hi=180.0, step=1.0),
                    _p_float("center_x", "X中心值", 128.0, lo=0.0, hi=255.0, step=1.0),
                    _p_float("center_y", "Y中心值", 128.0, lo=0.0, hi=255.0, step=1.0),
                    _p_wave(),
                    _p_group(3),
                    _p_float("morph_period", "演变周期(秒)", 10.0, lo=1.0, hi=30.0, step=0.5, unit="秒"),
                    _p_deg("max_phase_deg", "最大相位差(度)", 200.0),
                    _p_float("relay_period", "接力周期(秒)", 2.5, lo=0.2, hi=10.0, step=0.1, unit="秒"),
                    _p_float("rest_scale", "非接力组幅度比例", 0.35, lo=0.0, hi=1.0, step=0.05),
                    ParamSpec("enable_y", "启用Y轴", "bool", True),
                ],
                icon="龍▶",
                tags=list(_TAG_ADV),
            ),
            _dragon_relay,
        ),
    ]
    return [(p, fn) for p, fn in defs if p.id not in RETIRED_PRESET_IDS]


def create_motor_mech_plugin() -> LegacyFamilyEffectPlugin:
    return LegacyFamilyEffectPlugin("legacy_motor_mech", build_motor_mech_presets())


__all__ = ["build_motor_mech_presets", "create_motor_mech_plugin"]
