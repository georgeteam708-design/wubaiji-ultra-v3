"""Headless TrackLinkerEngine with all 40 builtin link presets, idle digest cache, and blend modes.

Zero Qt / QObject imports, zero global mutable singletons.
"""

from __future__ import annotations

import hashlib
import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np


@dataclass(frozen=True, slots=True)
class LinkParamSpec:
    """Parameter descriptor for a Track Linker preset."""

    key: str
    label: str
    minimum: float
    maximum: float
    default: Any
    scale: float = 1.0
    unit: str = ""


LinkEvalFn = Callable[[float, Mapping[str, Any]], float]


@dataclass(frozen=True, slots=True)
class LinkPresetSpec:
    """Descriptor and pure evaluator for a single Track Linker preset."""

    id: str
    name: str
    category: str
    desc: str
    src_type_hint: str
    dst_type_hint: str
    params_def: tuple[LinkParamSpec, ...]
    evaluator: LinkEvalFn
    dst_group: str = ""

    def default_params(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.params_def}


def _p(
    key: str,
    label: str,
    minimum: float,
    maximum: float,
    default: Any,
    scale: float = 1.0,
    unit: str = "",
) -> LinkParamSpec:
    return LinkParamSpec(
        key=key,
        label=label,
        minimum=float(minimum),
        maximum=float(maximum),
        default=default,
        scale=float(scale),
        unit=unit,
    )


def _clamp255(val: float) -> float:
    return max(0.0, min(255.0, float(val)))


def _eval_motor_color_whiten(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    span = max(1.0, float(p.get("span", 128.0)))
    prog = min(1.0, abs(src - center) / span)
    if float(p.get("invert", 0.0)) >= 0.5:
        prog = 1.0 - prog
    return _clamp255(prog * float(p.get("white", 255.0)))


def _eval_vario_pump_linear(src: float, p: Mapping[str, Any]) -> float:
    s_min = float(p.get("src_min", 0.0))
    s_max = float(p.get("src_max", 255.0))
    p_min = float(p.get("pump_min", 0.0))
    p_max = float(p.get("pump_max", 255.0))
    span = s_max - s_min
    t = 0.0 if abs(span) < 1e-9 else max(0.0, min(1.0, (src - s_min) / span))
    if float(p.get("invert", 0.0)) < 0.5:
        t = 1.0 - t
    return _clamp255(p_min + (p_max - p_min) * t)


def _eval_vario_pump_curve(src: float, p: Mapping[str, Any]) -> float:
    s_min = float(p.get("src_min", 0.0))
    s_max = float(p.get("src_max", 255.0))
    p_min = float(p.get("pump_min", 0.0))
    p_max = float(p.get("pump_max", 255.0))
    gamma = max(0.05, float(p.get("gamma", 50.0)) * 0.01)
    span = s_max - s_min
    t = 0.0 if abs(span) < 1e-9 else max(0.0, min(1.0, (src - s_min) / span))
    if float(p.get("invert", 0.0)) < 0.5:
        t = 1.0 - t
    return _clamp255(p_min + (p_max - p_min) * (t**gamma))


def _eval_motor_pump_cosine(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_pump = float(p.get("max_pump", 255.0))
    dev = abs(src - center)
    return 0.0 if dev >= cutoff else _clamp255(max_pump * (math.cos(0.5 * math.pi * dev / cutoff) ** 2))


def _eval_motor_pump_linear(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_pump = float(p.get("max_pump", 255.0))
    dev = abs(src - center)
    return 0.0 if dev >= cutoff else _clamp255(max_pump * (1.0 - dev / cutoff))


def _eval_motor_pump_step(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_pump = float(p.get("max_pump", 255.0))
    return _clamp255(max_pump) if abs(src - center) <= cutoff else 0.0


def _eval_motor_pump_gaussian(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    sigma = max(1.0, float(p.get("sigma", 40.0)))
    max_pump = float(p.get("max_pump", 255.0))
    d = (src - center) / sigma
    return _clamp255(max_pump * math.exp(-0.5 * d * d))


def _eval_motor_pump_bidir_pos(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_pump = float(p.get("max_pump", 255.0))
    delta = src - center
    return 0.0 if delta <= 0.0 else _clamp255(max_pump * min(1.0, delta / cutoff))


def _eval_motor_pump_bidir_neg(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_pump = float(p.get("max_pump", 255.0))
    delta = center - src
    return 0.0 if delta <= 0.0 else _clamp255(max_pump * min(1.0, delta / cutoff))


def _eval_motor_valve_linear(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    scale = float(p.get("scale", 200.0)) * 0.01
    base = float(p.get("base", 128.0))
    delta = src - center
    if float(p.get("invert", 0.0)) >= 0.5:
        delta = -delta
    return _clamp255(base + delta * scale)


def _eval_motor_valve_cosine(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_val = float(p.get("max_val", 255.0))
    dev = abs(src - center)
    return 0.0 if dev >= cutoff else _clamp255(max_val * (math.cos(0.5 * math.pi * dev / cutoff) ** 2))


def _eval_pump_dimmer_linear(src: float, p: Mapping[str, Any]) -> float:
    scale = float(p.get("scale", 100.0)) * 0.01
    offset = float(p.get("offset", 0.0))
    return _clamp255(src * scale + offset)


def _eval_pump_dimmer_sqrt(src: float, p: Mapping[str, Any]) -> float:
    scale = float(p.get("scale", 100.0)) * 0.01
    norm = max(0.0, min(1.0, src / 255.0))
    return _clamp255(255.0 * math.sqrt(norm) * scale)


def _eval_pump_dimmer_power(src: float, p: Mapping[str, Any]) -> float:
    gamma = max(0.05, float(p.get("gamma", 200.0)) * 0.01)
    norm = max(0.0, min(1.0, src / 255.0))
    return _clamp255(255.0 * (norm**gamma))


def _eval_motor_color_hue(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    scale = float(p.get("scale", 100.0)) * 0.01
    phase_rad = math.radians(float(p.get("phase", 0.0)))
    angle = ((src - center) / 128.0) * math.pi * scale + phase_rad
    return _clamp255(127.5 + 127.5 * math.sin(angle))


def _eval_intensity_threshold(src: float, p: Mapping[str, Any]) -> float:
    threshold = float(p.get("threshold", 128.0))
    max_out = float(p.get("max_pump", p.get("max", 255.0)))
    return _clamp255(max_out) if src >= threshold else 0.0


def _eval_invert(src: float, _p: Mapping[str, Any]) -> float:
    return _clamp255(255.0 - src)


def _eval_clamp(src: float, p: Mapping[str, Any]) -> float:
    lo = float(p.get("lo", 0.0))
    hi = float(p.get("hi", 255.0))
    if lo > hi:
        lo, hi = hi, lo
    return _clamp255(max(lo, min(hi, src)))


def _eval_sine_modulate(src: float, p: Mapping[str, Any]) -> float:
    freq = float(p.get("freq", 100.0)) * 0.01
    depth = float(p.get("depth", 64.0))
    center = float(p.get("center", 128.0))
    return _clamp255(center + depth * math.sin(2.0 * math.pi * freq * (src / 255.0)))


def _eval_center_scale(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    scale = float(p.get("scale", 100.0)) * 0.01
    return _clamp255(center + (src - center) * scale)


def _eval_mirror_map(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    return _clamp255(2.0 * center - src)


def _eval_deviation_map(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 128.0))
    cutoff = max(1.0, float(p.get("cutoff", 64.0)))
    max_v = float(p.get("max", 255.0))
    return _clamp255(max_v * min(1.0, abs(src - center) / cutoff))


def _eval_home_drive(src: float, p: Mapping[str, Any]) -> float:
    threshold = float(p.get("threshold", 60.0))
    center = float(p.get("center", 128.0))
    max_speed = float(p.get("max_speed", 255.0))
    if src <= threshold:
        return _clamp255(center)
    ratio = (src - threshold) / max(1.0, 255.0 - threshold)
    return _clamp255(center + ratio * (max_speed - center))


def _eval_pump_light_track(src: float, p: Mapping[str, Any]) -> float:
    threshold = float(p.get("threshold", 30.0))
    smooth = max(0.0, float(p.get("smooth", 20.0)))
    gain = max(0.0, min(1.0, float(p.get("gain", 100.0)) * 0.01))
    if src <= threshold:
        return 0.0
    if smooth <= 0.0 or src >= threshold + smooth:
        return _clamp255(255.0 * gain)
    return _clamp255(255.0 * gain * ((src - threshold) / smooth))


def _eval_pump_light_track_linear(src: float, p: Mapping[str, Any]) -> float:
    threshold = float(p.get("threshold", 30.0))
    max_pump = max(threshold + 1.0, float(p.get("max_pump", 255.0)))
    gain = max(0.0, min(1.0, float(p.get("gain", 100.0)) * 0.01))
    if src <= threshold:
        return 0.0
    return _clamp255(255.0 * gain * min(1.0, (src - threshold) / (max_pump - threshold)))


def _eval_pump_light_track_step(src: float, p: Mapping[str, Any]) -> float:
    threshold = float(p.get("threshold", 30.0))
    gain = max(0.0, min(1.0, float(p.get("gain", 100.0)) * 0.01))
    return _clamp255(255.0 * gain) if src >= threshold else 0.0


def _eval_pump_light_track_pulse(src: float, p: Mapping[str, Any]) -> float:
    center = float(p.get("center", 200.0))
    width = max(1.0, float(p.get("width", 40.0)))
    gain = max(0.0, min(1.0, float(p.get("gain", 100.0)) * 0.01))
    return _clamp255(255.0 * gain) if abs(src - center) <= width else 0.0


BUILTIN_LINK_PRESETS: Final[tuple[LinkPresetSpec, ...]] = (
    LinkPresetSpec(
        "motor_color_whiten",
        "电机→颜色（偏离偏白）",
        "电机→颜色",
        "电机归中保持原色，偏离推向白色",
        "motor_x",
        "R",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("span", "满偏偏差", 1, 255, 128),
            _p("white", "白色强度", 0, 255, 255),
            _p("invert", "反转关系", 0, 1, 0),
        ),
        _eval_motor_color_whiten,
        dst_group="device_rgbw",
    ),
    LinkPresetSpec(
        "vario_pump_linear",
        "百变→水（线性）",
        "百变→水",
        "Zoom/电机最小→泵最大（支持 invert）",
        "function_1",
        "pump",
        (
            _p("src_min", "电机最小端", 0, 255, 0),
            _p("src_max", "电机最大端", 0, 255, 255),
            _p("pump_max", "泵最大值", 0, 255, 255),
            _p("pump_min", "泵最小值", 0, 255, 0),
            _p("invert", "反转关系", 0, 1, 0),
        ),
        _eval_vario_pump_linear,
    ),
    LinkPresetSpec(
        "vario_pump_curve",
        "百变→水（非线性·欧姆刻度）",
        "百变→水",
        "Gamma 非均匀补偿泵小值迟钝",
        "function_1",
        "pump",
        (
            _p("src_min", "电机最小端", 0, 255, 0),
            _p("src_max", "电机最大端", 0, 255, 255),
            _p("pump_max", "泵最大值", 0, 255, 255),
            _p("pump_min", "泵最小值", 0, 255, 0),
            _p("gamma", "曲线指数", 30, 300, 50, 0.01),
            _p("invert", "反转关系", 0, 1, 0),
        ),
        _eval_vario_pump_curve,
    ),
    LinkPresetSpec(
        "motor_pump_cosine",
        "电机→泵（余弦衰减）",
        "电机→泵",
        "归中最大，偏离按余弦平方衰减",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "截止偏差", 1, 127, 64),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_cosine,
    ),
    LinkPresetSpec(
        "motor_pump_linear",
        "电机→泵（线性衰减）",
        "电机→泵",
        "归中最大，偏离线性衰减至零",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "截止偏差", 1, 127, 64),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_linear,
    ),
    LinkPresetSpec(
        "motor_pump_step",
        "电机→泵（阶跃）",
        "电机→泵",
        "截止范围内全开，超出全关",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "截止偏差", 1, 127, 64),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_step,
    ),
    LinkPresetSpec(
        "motor_pump_gaussian",
        "电机→泵（高斯曲线）",
        "电机→泵",
        "高斯分布平滑衰减，无硬截止",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("sigma", "标准差σ", 1, 127, 40),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_gaussian,
    ),
    LinkPresetSpec(
        "motor_pump_bidir_pos",
        "电机→泵（双向正向）",
        "电机→泵",
        "右偏激活泵，左偏无输出",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "最大偏差", 1, 127, 64),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_bidir_pos,
    ),
    LinkPresetSpec(
        "motor_pump_bidir_neg",
        "电机→泵（双向负向）",
        "电机→泵",
        "左偏激活泵，右偏无输出",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "最大偏差", 1, 127, 64),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_bidir_neg,
    ),
    LinkPresetSpec(
        "motor_xy_pump",
        "电机XY偏离→泵下降（兼容）",
        "电机→泵",
        "兼容旧项目 XY 合成偏离曲线",
        "motor_x",
        "pump",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "最大偏差", 1, 180, 90),
            _p("max_pump", "最大泵值", 0, 255, 255),
        ),
        _eval_motor_pump_cosine,
    ),
    LinkPresetSpec(
        "motor_valve_linear",
        "电机→阀门（线性映射）",
        "电机→阀门",
        "电机偏差线性映射阀门开度",
        "motor_x",
        "valve",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("scale", "映射系数", -500, 500, 200, 0.01),
            _p("base", "基础阀值", 0, 255, 128),
            _p("invert", "反向(0/1)", 0, 1, 0),
        ),
        _eval_motor_valve_linear,
    ),
    LinkPresetSpec(
        "motor_valve_cosine",
        "电机→阀门（余弦，归中最大）",
        "电机→阀门",
        "归中阀门全开，偏离后关闭",
        "motor_x",
        "valve",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("cutoff", "截止偏差", 1, 127, 64),
            _p("max_val", "最大阀值", 0, 255, 255),
        ),
        _eval_motor_valve_cosine,
    ),
    LinkPresetSpec(
        "pump_dimmer_linear",
        "泵→亮度（线性）",
        "泵→灯光",
        "泵强度线性映射灯光亮度",
        "pump",
        "dimmer",
        (_p("scale", "系数", 0, 200, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "pump_dimmer_sqrt",
        "泵→亮度（平方根）",
        "泵→灯光",
        "低泵值亮度提升，高泵值渐缓",
        "pump",
        "dimmer",
        (_p("scale", "系数", 0, 200, 100, 0.01),),
        _eval_pump_dimmer_sqrt,
    ),
    LinkPresetSpec(
        "pump_dimmer_power",
        "泵→亮度（幂次）",
        "泵→灯光",
        "幂次响应曲线",
        "pump",
        "dimmer",
        (_p("gamma", "γ 指数", 10, 500, 200, 0.01),),
        _eval_pump_dimmer_power,
    ),
    LinkPresetSpec(
        "motor_color_hue",
        "电机→颜色（色相映射）",
        "电机→颜色",
        "电机角度映射色相相位",
        "motor_x",
        "R",
        (
            _p("center", "归中值", 0, 255, 128),
            _p("scale", "角度系数", -500, 500, 100, 0.01),
            _p("phase", "相位偏移", 0, 360, 0, 1.0, "°"),
        ),
        _eval_motor_color_hue,
    ),
    LinkPresetSpec(
        "intensity_pump_linear",
        "亮度→泵（线性）",
        "亮度→泵",
        "亮度通道驱动泵强度",
        "dimmer",
        "pump",
        (_p("scale", "系数", 0, 200, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "intensity_pump_threshold",
        "亮度→泵（阈值触发）",
        "亮度→泵",
        "超过亮度阈值后开泵",
        "dimmer",
        "pump",
        (_p("threshold", "触发阈值", 0, 255, 128), _p("max_pump", "最大泵值", 0, 255, 255)),
        _eval_intensity_threshold,
    ),
    LinkPresetSpec(
        "passthrough",
        "直通（缩放+偏移）",
        "通用",
        "源值乘系数加偏移",
        "",
        "",
        (_p("scale", "系数", -500, 500, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec("invert", "反转（255 - 源值）", "通用", "255 减去源值", "", "", (), _eval_invert),
    LinkPresetSpec(
        "clamp_range",
        "限幅到范围",
        "通用",
        "将源值限制在上下限内",
        "",
        "",
        (_p("lo", "下限", 0, 255, 0), _p("hi", "上限", 0, 255, 255)),
        _eval_clamp,
    ),
    LinkPresetSpec(
        "sine_modulate",
        "正弦调制",
        "通用",
        "以源值为相位输出正弦波形",
        "",
        "",
        (
            _p("freq", "频率", 1, 1000, 100, 0.01, "Hz"),
            _p("depth", "深度", 0, 255, 64),
            _p("center", "中心值", 0, 255, 128),
        ),
        _eval_sine_modulate,
    ),
    LinkPresetSpec(
        "motor_x_to_y_rotate",
        "X→Y（平移联动旋转）",
        "电机XYZ联动",
        "X 轴偏移按比例驱动 Y 轴",
        "motor_x",
        "motor_y",
        (_p("center", "归中值", 0, 255, 128), _p("scale", "联动系数", -500, 500, 100, 0.01)),
        _eval_center_scale,
    ),
    LinkPresetSpec(
        "motor_y_to_x_mirror",
        "Y→X（镜像联动）",
        "电机XYZ联动",
        "Y 轴镜像到 X 轴",
        "motor_y",
        "motor_x",
        (_p("center", "归中值", 0, 255, 128),),
        _eval_mirror_map,
    ),
    LinkPresetSpec(
        "motor_z_to_xy_sync",
        "Z→XY（旋转驱动平移）",
        "电机XYZ联动",
        "Z 轴旋转同步驱动 X/Y 轴",
        "motor_z",
        "motor_x",
        (_p("center", "归中值", 0, 255, 128), _p("scale", "联动系数", -500, 500, 100, 0.01)),
        _eval_center_scale,
    ),
    LinkPresetSpec(
        "motor_xy_to_z",
        "XY→Z（归中抬升）",
        "电机XYZ联动",
        "偏离归中位越远 Z 越低",
        "motor_x",
        "motor_z",
        (_p("center", "归中值", 0, 255, 128), _p("cutoff", "截止偏差", 1, 127, 64), _p("max", "最大Z值", 0, 255, 255)),
        _eval_deviation_map,
    ),
    LinkPresetSpec(
        "dimmer_to_rgb_mix",
        "亮度→颜色（强度混合）",
        "颜色联动",
        "亮度按比例映射到颜色通道",
        "dimmer",
        "R",
        (_p("scale", "系数", 0, 200, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "r_to_gb_tint",
        "红→绿/蓝（暖色调）",
        "颜色联动",
        "红色强度驱动绿/蓝通道",
        "R",
        "G",
        (_p("scale", "系数", 0, 200, 60, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "b_to_rg_depth",
        "蓝→红/绿（冷色调）",
        "颜色联动",
        "蓝色强度驱动红/绿通道",
        "B",
        "R",
        (_p("scale", "系数", 0, 200, 60, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "dimmer_to_white",
        "亮度→白（W 跟随）",
        "颜色联动",
        "亮度通道同步驱动白通道",
        "dimmer",
        "W",
        (_p("scale", "系数", 0, 200, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "pump_to_valve_linear",
        "泵→阀门（线性开度）",
        "泵↔阀",
        "泵强度线性映射阀门开度",
        "pump",
        "valve",
        (_p("scale", "系数", 0, 200, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "pump_to_valve_pulse",
        "泵→阀门（阈值脉冲）",
        "泵↔阀",
        "超过阈值按比例开阀",
        "pump",
        "valve",
        (_p("threshold", "触发阈值", 0, 255, 30), _p("max", "最大开度", 0, 255, 255)),
        _eval_intensity_threshold,
    ),
    LinkPresetSpec(
        "valve_to_pump_linear",
        "阀门→泵（开阀供水）",
        "泵↔阀",
        "阀门开度线性映射泵强度",
        "valve",
        "pump",
        (_p("scale", "系数", 0, 200, 100, 0.01), _p("offset", "偏移量", -255, 255, 0)),
        _eval_pump_dimmer_linear,
    ),
    LinkPresetSpec(
        "motor_to_dimmer_follow",
        "电机→亮度（位置跟随）",
        "电机↔亮度",
        "电机位置按比例映射到亮度",
        "motor_x",
        "dimmer",
        (_p("center", "归中值", 0, 255, 128), _p("scale", "联动系数", -500, 500, 100, 0.01)),
        _eval_center_scale,
    ),
    LinkPresetSpec(
        "motor_deviation_dimmer",
        "电机偏差→亮度（越偏越亮）",
        "电机↔亮度",
        "偏离归中越远灯越亮",
        "motor_x",
        "dimmer",
        (_p("center", "归中值", 0, 255, 128), _p("cutoff", "截止偏差", 1, 127, 64), _p("max", "最大亮度", 0, 255, 255)),
        _eval_deviation_map,
    ),
    LinkPresetSpec(
        "dimmer_to_motor_home",
        "亮度→电机（归中驱动）",
        "电机↔亮度",
        "亮度超阈值驱动电机偏离，否则归中",
        "dimmer",
        "motor_x",
        (
            _p("threshold", "触发阈值", 0, 255, 60),
            _p("center", "归中值", 0, 255, 128),
            _p("max_speed", "最大偏移", 0, 255, 255),
        ),
        _eval_home_drive,
    ),
    LinkPresetSpec(
        "pump_light_track",
        "泵→灯跟踪（平滑）",
        "泵→灯",
        "泵超阈值平滑点亮灯具 RGBW+Dimmer",
        "pump",
        "dimmer",
        (
            _p("threshold", "触发阈值", 0, 255, 30),
            _p("smooth", "平滑宽度", 0, 128, 20),
            _p("gain", "增益", 0, 100, 100, 0.01),
            _p("dimmer", "Dimmer", 0, 255, 255),
            _p("R", "R（红）", 0, 255, 255),
            _p("G", "G（绿）", 0, 255, 255),
            _p("B", "B（蓝）", 0, 255, 255),
            _p("W", "W（白）", 0, 255, 0),
        ),
        _eval_pump_light_track,
        dst_group="device_light",
    ),
    LinkPresetSpec(
        "pump_light_track_linear",
        "泵→灯跟踪（线性）",
        "泵→灯",
        "泵从阈值线性增长点亮灯光",
        "pump",
        "dimmer",
        (
            _p("threshold", "触发阈值", 0, 255, 30),
            _p("max_pump", "满量程泵值", 1, 255, 255),
            _p("gain", "增益", 0, 100, 100, 0.01),
            _p("dimmer", "Dimmer", 0, 255, 255),
            _p("R", "R（红）", 0, 255, 255),
            _p("G", "G（绿）", 0, 255, 255),
            _p("B", "B（蓝）", 0, 255, 255),
            _p("W", "W（白）", 0, 255, 0),
        ),
        _eval_pump_light_track_linear,
        dst_group="device_light",
    ),
    LinkPresetSpec(
        "pump_light_track_step",
        "泵→灯跟踪（阶跃）",
        "泵→灯",
        "泵超阈值立即开灯，低于立即关灯",
        "pump",
        "dimmer",
        (
            _p("threshold", "触发阈值", 0, 255, 30),
            _p("gain", "增益", 0, 100, 100, 0.01),
            _p("dimmer", "Dimmer", 0, 255, 255),
            _p("R", "R（红）", 0, 255, 255),
            _p("G", "G（绿）", 0, 255, 255),
            _p("B", "B（蓝）", 0, 255, 255),
            _p("W", "W（白）", 0, 255, 0),
        ),
        _eval_pump_light_track_step,
        dst_group="device_light",
    ),
    LinkPresetSpec(
        "pump_light_track_pulse",
        "泵→灯跟踪（脉冲窗口）",
        "泵→灯",
        "泵在中心±宽度范围内点亮灯光",
        "pump",
        "dimmer",
        (
            _p("center", "触发中心值", 0, 255, 200),
            _p("width", "触发宽度", 1, 128, 40),
            _p("gain", "增益", 0, 100, 100, 0.01),
            _p("dimmer", "Dimmer", 0, 255, 255),
            _p("R", "R（红）", 0, 255, 255),
            _p("G", "G（绿）", 0, 255, 255),
            _p("B", "B（蓝）", 0, 255, 255),
            _p("W", "W（白）", 0, 255, 0),
        ),
        _eval_pump_light_track_pulse,
        dst_group="device_light",
    ),
)

LINK_PRESET_REGISTRY: dict[str, LinkPresetSpec] = {p.id: p for p in BUILTIN_LINK_PRESETS}
LINK_PRESETS: Final[tuple[LinkPresetSpec, ...]] = BUILTIN_LINK_PRESETS
LINK_PRESET_BY_ID: Final[dict[str, LinkPresetSpec]] = LINK_PRESET_REGISTRY
PresetParamSpec = LinkParamSpec


@dataclass
class LinkRule:
    """Headless channel-to-channel linking rule."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = "联动规则"
    enabled: bool = True
    preset_id: str = "passthrough"
    src_channels: list[str] = field(default_factory=list)
    dst_channels: list[str] = field(default_factory=list)
    src_fixture_ids: list[str] = field(default_factory=list)
    dst_fixture_ids: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    blend_mode: str = "ltp"  # ltp | htp | add | avg | min | max
    stagger_delay_ms: float = 0.0
    spray_delay_ms: float = 0.0
    spacing_profile: str = "uniform"

    def has_timing(self) -> bool:
        return (
            float(self.spray_delay_ms or 0.0) > 0.0
            or float(self.stagger_delay_ms or 0.0) > 0.0
            or str(self.spacing_profile or "uniform") != "uniform"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": bool(self.enabled),
            "preset_id": self.preset_id,
            "src_channels": list(self.src_channels),
            "dst_channels": list(self.dst_channels),
            "src_fixture_ids": list(self.src_fixture_ids),
            "dst_fixture_ids": list(self.dst_fixture_ids),
            "params": dict(self.params),
            "blend_mode": self.blend_mode,
            "stagger_delay_ms": float(self.stagger_delay_ms),
            "spray_delay_ms": float(self.spray_delay_ms),
            "spacing_profile": self.spacing_profile,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> LinkRule:
        return cls(
            id=str(raw.get("id") or uuid.uuid4().hex[:8]),
            name=str(raw.get("name") or "联动规则"),
            enabled=bool(raw.get("enabled", True)),
            preset_id=str(raw.get("preset_id") or "passthrough"),
            src_channels=[str(c) for c in (raw.get("src_channels") or ())],
            dst_channels=[str(c) for c in (raw.get("dst_channels") or ())],
            src_fixture_ids=[str(f) for f in (raw.get("src_fixture_ids") or ())],
            dst_fixture_ids=[str(f) for f in (raw.get("dst_fixture_ids") or ())],
            params=dict(raw.get("params") or {}),
            blend_mode=str(raw.get("blend_mode") or "ltp").lower(),
            stagger_delay_ms=float(raw.get("stagger_delay_ms", 0.0) or 0.0),
            spray_delay_ms=float(raw.get("spray_delay_ms", 0.0) or 0.0),
            spacing_profile=str(raw.get("spacing_profile") or "uniform"),
        )


def _blend_values(prev: float | None, val: float, mode: str) -> int:
    if prev is None or mode == "ltp":
        return max(0, min(255, round(val)))
    if mode in {"htp", "max"}:
        return max(0, min(255, round(max(prev, val))))
    if mode == "min":
        return max(0, min(255, round(min(prev, val))))
    if mode == "add":
        return max(0, min(255, round(prev + val)))
    if mode == "avg":
        return max(0, min(255, round(0.5 * (prev + val))))
    return max(0, min(255, round(val)))


class TrackLinkerEngine:
    """Zero-Qt, zero-singleton channel-to-channel linking evaluator across all 40 presets."""

    def __init__(self, *, presets: Mapping[str, LinkPresetSpec] | None = None) -> None:
        self._presets: dict[str, LinkPresetSpec] = dict(LINK_PRESET_REGISTRY)
        if presets is not None:
            self._presets.update(presets)
        self._rules: list[LinkRule] = []
        self._enabled: bool = True
        self._idle_digest: bytes | None = None
        self._last_writes: dict[str, dict[str, int]] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._idle_digest = None

    def register_preset(self, spec: LinkPresetSpec) -> None:
        self._presets[spec.id] = spec

    def get_preset(self, preset_id: str) -> LinkPresetSpec | None:
        return self._presets.get(preset_id)

    def list_presets(self) -> tuple[LinkPresetSpec, ...]:
        return tuple(self._presets.values())

    def add_rule(self, rule: LinkRule) -> None:
        self._rules.append(rule)
        self._idle_digest = None

    def remove_rule(self, rule_id: str) -> bool:
        before = len(self._rules)
        self._rules = [r for r in self._rules if r.id != rule_id]
        self._idle_digest = None
        return len(self._rules) < before

    def update_rule(self, rule: LinkRule) -> bool:
        for i, existing in enumerate(self._rules):
            if existing.id == rule.id:
                self._rules[i] = rule
                self._idle_digest = None
                return True
        return False

    def get_rules(self) -> list[LinkRule]:
        return list(self._rules)

    def clear_rules(self) -> None:
        self._rules.clear()
        self._idle_digest = None
        self._last_writes.clear()

    def evaluate_scalar(self, preset_id: str, src_val: float, params: Mapping[str, Any] | None = None) -> float:
        spec = self._presets.get(preset_id)
        if spec is None:
            raise KeyError(f"Unknown TrackLinker preset: {preset_id!r}")
        merged = spec.default_params()
        if params:
            merged.update(params)
        return float(spec.evaluator(float(src_val), merged))

    def _snapshot_digest(self, rules: Sequence[LinkRule], snapshot: Mapping[str, Mapping[str, int | float]]) -> bytes:
        h = hashlib.blake2b(digest_size=16)
        for r in rules:
            h.update(f"{r.id}:{r.preset_id}:{r.blend_mode}:".encode())
            h.update(f"{r.src_channels!r}:{r.dst_channels!r}:{r.src_fixture_ids!r}:{r.dst_fixture_ids!r}:".encode())
            for k in sorted(r.params):
                h.update(f"{k}={r.params[k]!r};".encode())
        for fid in sorted(snapshot):
            ch_map = snapshot[fid]
            h.update(fid.encode())
            for ch in sorted(ch_map):
                h.update(f":{ch}={round(float(ch_map[ch]), 3)}".encode())
        return h.digest()

    def process_tick(
        self,
        snapshot: Mapping[str, Mapping[str, int | float]],
        *,
        idle_tick: bool = False,
    ) -> tuple[dict[str, dict[str, int]], bool]:
        """Evaluate all enabled rules over `{fixture_id: {channel: value}}` snapshot.

        Returns `(writes_by_fixture, skipped_via_idle_digest)`.
        """
        if not self._enabled:
            self._last_writes = {}
            self._idle_digest = None
            return {}, False
        enabled_rules = [r for r in self._rules if r.enabled]
        if not enabled_rules:
            self._last_writes = {}
            self._idle_digest = None
            return {}, False

        can_idle = idle_tick and not any(r.has_timing() for r in enabled_rules)
        if can_idle:
            dig = self._snapshot_digest(enabled_rules, snapshot)
            if self._idle_digest is not None and dig == self._idle_digest:
                return {fid: dict(chs) for fid, chs in self._last_writes.items()}, True
        else:
            dig = b""

        writes: dict[str, dict[str, int]] = {}
        for rule in enabled_rules:
            spec = self._presets.get(rule.preset_id)
            if spec is None:
                continue
            merged = {**spec.default_params(), **rule.params}
            src_fids = rule.src_fixture_ids or list(snapshot.keys())
            dst_fids = rule.dst_fixture_ids or list(src_fids)
            src_chs = rule.src_channels or ([spec.src_type_hint] if spec.src_type_hint else ["dimmer"])
            dst_chs = rule.dst_channels or ([spec.dst_type_hint] if spec.dst_type_hint else ["dimmer"])
            for idx, dst_fid in enumerate(dst_fids):
                src_fid = src_fids[idx % len(src_fids)] if src_fids else dst_fid
                src_map = snapshot.get(src_fid, {})
                src_vals = [float(src_map.get(c, 0.0)) for c in src_chs]
                agg_src = float(np.mean(src_vals)) if src_vals else 0.0
                out_val = float(spec.evaluator(agg_src, merged))
                dst_row = writes.setdefault(dst_fid, {})
                for dst_ch in dst_chs:
                    dst_row[dst_ch] = _blend_values(dst_row.get(dst_ch), out_val, rule.blend_mode)

        self._last_writes = {fid: dict(chs) for fid, chs in writes.items()}
        self._idle_digest = dig if can_idle else None
        return writes, False

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self._enabled),
            "rules": [r.to_dict() for r in self._rules],
        }

    def from_dict(self, raw: Mapping[str, Any]) -> None:
        self._enabled = bool(raw.get("enabled", True))
        self._rules = [LinkRule.from_dict(r) for r in (raw.get("rules") or ()) if isinstance(r, Mapping)]
        self._idle_digest = None
        self._last_writes.clear()


__all__: Final[list[str]] = [
    "BUILTIN_LINK_PRESETS",
    "LINK_PRESETS",
    "LINK_PRESET_BY_ID",
    "LINK_PRESET_REGISTRY",
    "LinkEvalFn",
    "LinkParamSpec",
    "LinkPresetSpec",
    "LinkRule",
    "PresetParamSpec",
    "TrackLinkerEngine",
]
