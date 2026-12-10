"""Headless Lattice sequence pattern presets (`图案/序列`, 11 live presets) extracted from v23."""

from __future__ import annotations

import math
from typing import Any, Final

from ._base import CH_TYPES, EffectFrame, EffectPreset, LegacyComputeFn, ParamSpec, clamp01

_BUILTIN_SEQ_FIRST_FRAMES: Final[dict[str, dict[str, Any]]] = {
    "中心环形层级": {"pattern": "Lattice_Circle_Rings", "density": 0.28, "size": 1.0, "phase_speed": 0.010},
    "菱形窗格结构": {"pattern": "Lattice_Diamond_Rings", "density": 0.28, "size": 1.0, "phase_speed": 0.010},
    "十字轴线拓扑": {"pattern": "Lattice_Cross_Axis", "density": 0.26, "size": 1.0, "phase_speed": 0.010},
    "雪花六轴": {"pattern": "Lattice_Snowflake", "density": 0.26, "size": 1.0, "phase_speed": 0.010},
    "螺旋臂阵": {"pattern": "Lattice_Spiral_Arms", "density": 0.26, "size": 1.0, "phase_speed": 0.009},
    "象限镜像": {"pattern": "Lattice_Quadrant_Mirror", "density": 0.28, "size": 1.0, "phase_speed": 0.012},
    "稀疏网格": {"pattern": "Lattice_Grid_Sparse", "density": 0.22, "size": 1.0, "phase_speed": 0.010},
    "层级级联": {"pattern": "Lattice_Layer_Cascade", "density": 0.30, "size": 1.0, "phase_speed": 0.010},
    "音频频谱级联": {"pattern": "Lattice_Spectrum_Cascade", "density": 0.30, "size": 1.0, "phase_speed": 0.008},
    "音频低中高": {"pattern": "Lattice_Spectrum_LowMidHigh", "density": 0.32, "size": 1.0, "phase_speed": 0.007},
    "双模式对照": {"pattern": "Lattice_Window_Flower", "density": 0.30, "size": 1.0, "phase_speed": 0.010},
}


def _pat_line(val: float, target: float, half_width: float) -> float:
    d = abs(val - target)
    w = max(1e-4, half_width)
    return max(0.0, 1.0 - d / w) if d <= w else 0.0


def _pat_periodic_line(val: float, period: float, half_width: float, offset: float = 0.0) -> float:
    p = max(1e-4, period)
    m = ((val + offset) % p) / p
    d = min(m, 1.0 - m) * p
    return max(0.0, 1.0 - d / max(1e-4, half_width))


def _normalize_xy(fixtures: list[dict[str, Any]]) -> tuple[list[float], list[float]]:
    xs = [float(f.get("pos_x", 0.0) or 0.0) for f in fixtures]
    ys = [float(f.get("pos_y", 0.0) or 0.0) for f in fixtures]
    if not xs:
        return [], []
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    sx = max_x - min_x
    sy = max_y - min_y
    nxs = [(x - min_x) / sx if sx > 1e-6 else 0.5 for x in xs]
    nys = [(y - min_y) / sy if sy > 1e-6 else 0.5 for y in ys]
    return nxs, nys


def _spatial_gate(
    nx0: float, ny0: float, idx: int, eff_density: float, seed_extra: int = 0, min_keep: float = 0.10
) -> float:
    keep = max(min_keep, min(0.92, eff_density))
    gx = round(nx0 * 24.0)
    gy = round(ny0 * 24.0)
    h = ((gx * 73856093) ^ (gy * 19349663) ^ (idx * 83492791) ^ (seed_extra * 2654435761)) & 0xFFFFFFFF
    return 1.0 if (h % 1000) < keep * 1000.0 else 0.0


def _window_petals(angle: float, sym: int, twist: float, eff_density: float) -> float:
    a = ((angle + math.pi) / (2.0 * math.pi) * sym + twist) % 1.0
    a = min(a, 1.0 - a)
    return _pat_line(a, 0.0, 0.10 + 0.04 * (1.0 - eff_density))


def _eval_lattice_point(
    name: str,
    idx: int,
    nx: float,
    ny: float,
    nx0: float,
    ny0: float,
    params: dict[str, Any],
) -> float:
    density = float(params.get("density", 0.8))
    phase = float(params.get("phase", 0.0))
    size = max(0.01, float(params.get("size", 1.0)))
    layers = max(1, int(params.get("layers", 6)))
    hollow = max(0.0, min(0.95, float(params.get("hollow", 0.0))))
    edge_width = max(0.05, min(12.0, float(params.get("edge_width", 1.0))))
    branch_count = max(1, min(96, int(params.get("branch_count", 8))))
    expand_dir = max(0, min(3, int(params.get("expand_dir", 0))))
    circle_diamond_mix = max(0.0, min(1.0, float(params.get("circle_diamond_mix", 0.5))))
    spectrum_zone_strength = max(0.0, min(8.0, float(params.get("spectrum_zone_strength", 0.7))))
    step_speed = max(0.0, min(16.0, float(params.get("step_speed", 1.0))))
    audio_mode = bool(params.get("audio_mode", False))
    audio_rms = float(params.get("audio_rms", 0.0)) if audio_mode else 0.0
    audio_beat = float(params.get("audio_beat", 0.0)) if audio_mode else 0.0
    audio_bands = [clamp01(float(v)) for v in (params.get("audio_bands") or [0.0] * 8)[:8]]
    while len(audio_bands) < 8:
        audio_bands.append(0.0)

    eff_density = clamp01(density + (audio_rms * 0.12 if audio_mode else 0.0))
    eff_phase = phase + (audio_beat * 0.12 if audio_mode else 0.0)
    dist = math.hypot(nx, ny)
    angle = math.atan2(ny, nx)
    a_norm = (angle + math.pi) / (2.0 * math.pi)
    man = abs(nx) + abs(ny)
    max_man = 1.02
    r = dist / 0.7072
    seq = (eff_phase * step_speed) % 1.0
    width = ((0.026 + (1.0 - eff_density) * 0.018) * edge_width) / max(0.55, size)
    layer = int(seq * layers)
    gate = _spatial_gate(nx0, ny0, idx, eff_density, layer, min_keep=max(0.04, eff_density * 0.35))
    radial_metric = circle_diamond_mix * r + (1.0 - circle_diamond_mix) * (man / max_man)
    hollow_ok = 1.0 if r >= hollow else 0.0

    if name == "Lattice_Circle_Rings":
        target = (layer + 1) / (layers + 1.0) * 0.96
        return _pat_line(r, target, width * 2.0) * gate * hollow_ok
    if name in ("Lattice_Diamond_Layers", "Lattice_Diamond_Rings"):
        target = (layer + 1) / (layers + 1.0) * 0.94
        return _pat_line(man, target, width * 1.8) * gate * (0.0 if (man / max_man) < hollow else 1.0)
    if name == "Lattice_Cross_Axis":
        axis = max(_pat_line(nx, 0.0, width * 1.5), _pat_line(ny, 0.0, width * 1.5))
        rings = _pat_periodic_line(man, max(0.08, max_man / (layers + 1)), width * 1.3, -seq * 0.08)
        return max(axis, rings * 0.8) * gate * (0.0 if (man / max_man) < hollow else 1.0)
    if name == "Lattice_Snowflake":
        petals = max(
            _window_petals(angle, 6, 0.0, eff_density), _window_petals(angle, 12, seq * 0.12, eff_density) * 0.75
        )
        branch = _pat_periodic_line(r, max(0.08, 0.90 / (layers + 1)), width * 1.35, -seq * 0.05)
        spine = max(
            _pat_line(nx, 0.0, width),
            _pat_line(nx * 0.5 + ny * 0.866, 0.0, width),
            _pat_line(nx * 0.5 - ny * 0.866, 0.0, width),
        )
        return max(petals * branch, spine * 0.65) * gate * hollow_ok
    if name == "Lattice_Spiral_Arms":
        arm = (a_norm * branch_count + r * (1.8 + size) - seq * 1.2) % 1.0
        arm = min(arm, 1.0 - arm)
        spiral = _pat_line(arm, 0.0, 0.06 + width * 1.2)
        rings = _pat_periodic_line(r, max(0.10, 0.84 / (layers + 1)), width * 1.1, -seq * 0.04)
        return spiral * max(0.35, rings) * gate * hollow_ok
    if name == "Lattice_Quadrant_Mirror":
        q = 0 if nx >= 0 and ny >= 0 else 1 if nx < 0 <= ny else 2 if nx < 0 and ny < 0 else 3
        if q not in {layer % 4, (layer + 2) % 4}:
            return 0.0
        contour = max(
            _pat_periodic_line(abs(nx), 0.18, width, -seq * 0.05), _pat_periodic_line(abs(ny), 0.18, width, -seq * 0.05)
        )
        return contour * gate * (0.0 if radial_metric < hollow else 1.0)
    if name == "Lattice_Grid_Sparse":
        gx = _pat_periodic_line(abs(nx), max(0.07, 0.86 / (layers + 1)), width, -seq * 0.03)
        gy = _pat_periodic_line(abs(ny), max(0.07, 0.86 / (layers + 1)), width, seq * 0.03)
        return (
            max(gx, gy)
            * _spatial_gate(nx0, ny0, idx, eff_density, layer + 43, min_keep=0.06)
            * (0.0 if radial_metric < hollow else 1.0)
        )
    if name == "Lattice_Layer_Cascade":
        metric = (
            radial_metric
            if expand_dir == 0
            else (abs(nx) if expand_dir == 1 else abs(ny) if expand_dir == 2 else man / max_man)
        )
        target = (layer + 1) / (layers + 1.0)
        return (
            _pat_line(metric, target, width * 2.0)
            * _spatial_gate(nx0, ny0, idx, eff_density, layer + 17, min_keep=0.06)
            * (0.0 if radial_metric < hollow else 1.0)
        )
    if name == "Lattice_Spectrum_Cascade":
        bands = (
            audio_bands if audio_mode else [0.5 + 0.45 * math.sin((seq + i / 8.0) * 2.0 * math.pi) for i in range(8)]
        )
        band_idx = min(7, int(clamp01(radial_metric) * 8.0))
        amp = clamp01(bands[band_idx] * spectrum_zone_strength)
        cascade = _pat_line(radial_metric, (band_idx + 0.5) / 8.0 + (amp - 0.5) * 0.08, width * 2.0)
        return (
            cascade
            * clamp01(0.25 + amp)
            * _spatial_gate(nx0, ny0, idx, eff_density, band_idx + layer + 300, min_keep=0.06)
        )
    if name == "Lattice_Spectrum_LowMidHigh":
        low = (audio_bands[0] + audio_bands[1]) * 0.5
        mid = (audio_bands[2] + audio_bands[3] + audio_bands[4]) / 3.0
        high = (audio_bands[5] + audio_bands[6] + audio_bands[7]) / 3.0
        low_eff, mid_eff, high_eff = (
            (low, mid, high)
            if audio_mode
            else (
                0.5 + 0.4 * math.sin(seq * 2.0 * math.pi),
                0.5 + 0.4 * math.sin((seq + 0.33) * 2.0 * math.pi),
                0.5 + 0.4 * math.sin((seq + 0.66) * 2.0 * math.pi),
            )
        )
        low_eff, mid_eff, high_eff = (clamp01(v * spectrum_zone_strength) for v in (low_eff, mid_eff, high_eff))
        low_part = _pat_line(man, 0.18 + low_eff * 0.28, width * 2.1)
        mid_part = _pat_line(r, 0.38 + mid_eff * 0.22, width * 1.9)
        high_part = _window_petals(angle, max(branch_count, 12), seq * 0.08, eff_density) * _pat_line(
            r, 0.66 + high_eff * 0.20, width * 2.0
        )
        return max(low_part * low_eff, mid_part * mid_eff, high_part * high_eff) * gate
    # Lattice_Window_Flower
    petals = _window_petals(angle, branch_count, 0.0, eff_density) * _pat_periodic_line(
        man, max(0.08, max_man / (layers + 1)), width * 1.3, -seq * 0.08
    )
    core = _pat_line(man, 0.10 + seq * 0.62, width * 2.0)
    axes = max(
        _pat_line(nx, 0.0, width),
        _pat_line(ny, 0.0, width),
        _pat_line(nx - ny, 0.0, width * 1.4),
        _pat_line(nx + ny, 0.0, width * 1.4),
    )
    return max(petals, core, axes * 0.75) * gate * (0.0 if (man / max_man) < hollow else 1.0)


def evaluate_lattice_pattern(name: str, fixtures: list[dict[str, Any]], params: dict[str, Any]) -> list[float]:
    if not fixtures:
        return []
    nxs, nys = _normalize_xy(fixtures)
    cx_off = float(params.get("cx", 0.0))
    cy_off = float(params.get("cy", 0.0))
    rotation = float(params.get("rotation", 0.0))
    cos_r = math.cos(rotation) if rotation != 0.0 else None
    sin_r = math.sin(rotation) if rotation != 0.0 else None
    out: list[float] = []
    for idx in range(len(fixtures)):
        nx0, ny0 = nxs[idx], nys[idx]
        nx, ny = nx0 - 0.5 - cx_off, ny0 - 0.5 - cy_off
        if cos_r is not None and sin_r is not None:
            nx, ny = nx * cos_r - ny * sin_r, nx * sin_r + ny * cos_r
        out.append(clamp01(_eval_lattice_point(name, idx, nx, ny, nx0, ny0, params)))
    return out


def build_lattice_sequence_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    """Build all 11 live `图案/序列` presets (`seq_*_frame1`)."""
    ch_choices = [*CH_TYPES[:5], "valve", "pump", "motor_x", "motor_y", "motor_z", "strobe"]
    out: list[tuple[EffectPreset, LegacyComputeFn]] = []

    def _make_fn(pattern_name: str) -> LegacyComputeFn:
        def _fn(
            ef: EffectFrame,
            t: float,
            sorted_fx: list[tuple[int, Any]],
            _fdefs: dict[str, Any],
            params: dict[str, Any],
            fps: float,
        ) -> None:
            ch = str(params.get("ch_type", "dimmer"))
            lo = int(params.get("min_val", 0))
            hi = int(params.get("max_val", 255))
            phase = (
                float(params.get("phase_start", 0.0))
                + float(t) * float(params.get("phase_speed", 0.02)) * float(fps) * 0.04
            )
            fx_list = [
                {
                    "id": getattr(fi, "id", str(orig_i)),
                    "pos_x": float(getattr(fi, "pos_x", 0.0)),
                    "pos_y": float(getattr(fi, "pos_y", 0.0)),
                }
                for orig_i, fi in sorted_fx
            ]
            weights = evaluate_lattice_pattern(pattern_name, fx_list, {**params, "phase": phase})
            for seq_i, (orig_i, _) in enumerate(sorted_fx):
                w = weights[seq_i] if seq_i < len(weights) else 0.0
                ef.values[orig_i][ch] = max(0, min(255, int(lo + w * (hi - lo))))

        return _fn

    for seq_name, first in _BUILTIN_SEQ_FIRST_FRAMES.items():
        pat = str(first["pattern"])
        preset_id = f"seq_{seq_name}_frame1"
        preset = EffectPreset(
            id=preset_id,
            name=f"序列/{seq_name}（首帧）",
            category="图案/序列",
            description=f"内置序列「{seq_name}」的首帧图案：{pat}",
            target_channels=ch_choices,
            icon="🎞",
            tags=["pattern", "sequence", seq_name],
            params=[
                ParamSpec("ch_type", "通道类别", "choice", "dimmer", choices=ch_choices),
                ParamSpec("density", "密度", "float", float(first["density"]), 0.0, 1.0, 0.05),
                ParamSpec("size", "尺寸", "float", float(first["size"]), 0.1, 5.0, 0.1),
                ParamSpec("phase_start", "相位起始", "float", 0.0, 0.0, 10.0, 0.1),
                ParamSpec("phase_speed", "相位速度", "float", float(first["phase_speed"]), 0.0, 0.5, 0.005),
                ParamSpec("group_size", "分组大小", "int", 3, 1, 50, 1),
                ParamSpec("min_val", "最小值", "int", 0, 0, 255, 1),
                ParamSpec("max_val", "最大值", "int", 255, 0, 255, 1),
            ],
        )
        out.append((preset, _make_fn(pat)))
    return out


__all__ = ["build_lattice_sequence_presets", "evaluate_lattice_pattern"]
