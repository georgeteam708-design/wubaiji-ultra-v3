"""Spatial group matrix trigger presets (`matrix_*_v29`, 51 live presets; zero global singleton state)."""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._audit import RETIRED_PRESET_IDS
from wubaiji.plugins.effects.legacy_catalog._base import LegacyComputeFn, LegacyFamilyEffectPlugin
from wubaiji.plugins.effects.registry import EffectFrame, EffectPreset, ParamSpec


def _shape_triangle_up(size: int = 2) -> list[tuple[int, int]]:
    return [(c, size - r) for r in range(size + 1) for c in range(-r, r + 1)]


def _shape_triangle_down(size: int = 2) -> list[tuple[int, int]]:
    return [(c, r - size) for r in range(size + 1) for c in range(-r, r + 1)]


def _shape_diamond(size: int = 2) -> list[tuple[int, int]]:
    return [(c, r) for r in range(-size, size + 1) for c in range(-size, size + 1) if abs(r) + abs(c) <= size]


def _shape_square(size: int = 2) -> list[tuple[int, int]]:
    return [(c, r) for r in range(-size, size + 1) for c in range(-size, size + 1)]


def _shape_cross(size: int = 2) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    for i in range(-size, size + 1):
        cells.append((i, 0))
        cells.append((0, i))
    return list(set(cells))


def _shape_star(size: int = 2) -> list[tuple[int, int]]:
    cells = _shape_cross(size)
    for i in range(-size, size + 1):
        if i != 0:
            cells.append((i, i))
            cells.append((i, -i))
    return list(set(cells))


def _shape_ring(size: int = 2) -> list[tuple[int, int]]:
    return [(c, r) for r in range(-size, size + 1) for c in range(-size, size + 1) if abs(r) + abs(c) == size]


def _shape_l_shape(size: int = 2) -> list[tuple[int, int]]:
    return [(0, i) for i in range(size + 1)] + [(i, 0) for i in range(1, size + 1)]


def _shape_spiral_arm(size: int = 2) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = [(0, 0)]
    for i in range(1, size + 1):
        for arm in range(3):
            angle = arm * 2 * math.pi / 3
            cells.append((round(i * math.cos(angle)), round(i * math.sin(angle))))
    return list(set(cells))


def _shape_hexagon(size: int = 2) -> list[tuple[int, int]]:
    return [
        (c, r)
        for r in range(-size, size + 1)
        for c in range(-size, size + 1)
        if abs(r) <= size and abs(c) <= size and abs(r + c) <= size
    ]


def _shape_arrow_right(size: int = 2) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = [(0, i) for i in range(-size, size + 1)]
    for i in range(1, size + 1):
        cells.append((i, i))
        cells.append((i, -i))
    return list(set(cells))


def _shape_v_shape(size: int = 2) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    for i in range(size + 1):
        cells.append((-i, i))
        cells.append((i, i))
    return list(set(cells))


def _shape_zigzag(size: int = 3) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    for i in range(size):
        cells.append((i * 2, 0))
        cells.append((i * 2 + 1, 1))
    return cells


def _shape_triangle_group(size: int = 1) -> list[tuple[int, int]]:
    cells = [(0, 0), (-1, 1), (1, 1)]
    if size >= 2:
        cells += [(0, 2), (-2, 2), (2, 2)]
    return cells


def _shape_wave_line(size: int = 3) -> list[tuple[int, int]]:
    return [(i - size, round(math.sin(i * math.pi / 2))) for i in range(size * 2 + 1)]


SHAPES: dict[str, Callable[[int], list[tuple[int, int]]]] = {
    "triangle_up": _shape_triangle_up,
    "triangle_down": _shape_triangle_down,
    "diamond": _shape_diamond,
    "square": _shape_square,
    "cross": _shape_cross,
    "star": _shape_star,
    "ring": _shape_ring,
    "l_shape": _shape_l_shape,
    "spiral_arm": _shape_spiral_arm,
    "hexagon": _shape_hexagon,
    "arrow_right": _shape_arrow_right,
    "v_shape": _shape_v_shape,
    "zigzag": _shape_zigzag,
    "triangle_group": _shape_triangle_group,
    "wave_line": _shape_wave_line,
}


def _anim_ripple(progress: float, cell_dist: float, max_dist: float) -> float:
    return max(0.0, 1.0 - abs(cell_dist - progress * (max_dist + 1)) * 1.5)


def _anim_fill_expand(progress: float, cell_dist: float, max_dist: float) -> float:
    threshold = progress * (max_dist + 1)
    if cell_dist <= threshold:
        return 1.0
    if cell_dist <= threshold + 1:
        return threshold + 1 - cell_dist
    return 0.0


def _anim_pulse_fade(progress: float, cell_dist: float, max_dist: float) -> float:
    appear = min(1.0, progress * 4)
    fade = max(0.0, 1.0 - (progress - 0.5) * 2) if progress > 0.5 else 1.0
    return appear * fade


def _anim_explode(progress: float, cell_dist: float, max_dist: float) -> float:
    brightness = max(0.0, 1.0 - abs(cell_dist - progress * (max_dist + 2)))
    fade = max(0.0, 1.0 - progress * 1.5)
    return brightness * fade + (1.0 - progress) * 0.3


def _anim_implode(progress: float, cell_dist: float, max_dist: float) -> float:
    return max(0.0, 1.0 - abs(cell_dist - (1.0 - progress) * (max_dist + 1)) * 1.5)


def _anim_strobe_appear(progress: float, cell_dist: float, max_dist: float) -> float:
    if cell_dist > progress * (max_dist + 1):
        return 0.0
    return 1.0 if int(progress * 10) % 2 == 0 else 0.5


def _anim_wave_sweep(progress: float, cell_dist: float, max_dist: float) -> float:
    return max(0.0, 1.0 - abs(cell_dist - progress * (max_dist * 2)))


def _anim_breathe_in_out(progress: float, cell_dist: float, max_dist: float) -> float:
    return math.sin(progress * math.pi)


ANIMATIONS: dict[str, Callable[[float, float, float], float]] = {
    "ripple": _anim_ripple,
    "fill_expand": _anim_fill_expand,
    "pulse_fade": _anim_pulse_fade,
    "explode": _anim_explode,
    "implode": _anim_implode,
    "strobe_appear": _anim_strobe_appear,
    "wave_sweep": _anim_wave_sweep,
    "breathe": _anim_breathe_in_out,
}


class MatrixV29StateStore:
    """Instance-owned state map for v29 triggered matrix shapes (no global singleton)."""

    def __init__(self) -> None:
        self._states: dict[str, dict[str, Any]] = {}

    def get(self, effect_id: str, cols: int, rows: int, params: dict[str, Any], t: float) -> dict[str, Any]:
        tag = params.get("_subset_state_tag")
        key = f"{effect_id}_{cols}_{rows}" + (f"#{tag}" if tag else "")
        st = self._states.get(key)
        if st is None:
            st = {"groups": [], "last_beat": -1.0, "rng": random.Random(42), "max_t": float("-inf")}
            self._states[key] = st
        if t < float(st["max_t"]) - 1e-6:
            st["groups"].clear()
            st["last_beat"] = -1.0
            st["rng"] = random.Random(42)
            st["max_t"] = float("-inf")
        st["max_t"] = max(float(st["max_t"]), t)
        return st

    def clear(self, effect_id: str) -> None:
        for k in [k for k in self._states if k.startswith(effect_id + "_")]:
            del self._states[k]


def _render_groups(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    params: dict[str, Any],
    state: dict[str, Any],
    shape_name: str,
    anim_name: str,
    *,
    ch: str,
    lo: int,
    hi: int,
    cols: int,
) -> None:
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    shape_fn = SHAPES.get(shape_name, _shape_diamond)
    anim_fn = ANIMATIONS.get(anim_name, _anim_ripple)
    max_groups = max(1, int(params.get("max_groups", 3)))
    group_duration = float(params.get("group_duration", 2.0))
    trigger_bpm = float(params.get("trigger_bpm", 60.0))
    shape_size = max(1, int(params.get("shape_size", 2)))
    rng: random.Random = state["rng"]

    beat_phase = (t * trigger_bpm / 60.0) % 1.0
    beat_idx = int(t * trigger_bpm / 60.0)
    if beat_idx != state["last_beat"] and beat_phase < 0.3:
        state["last_beat"] = beat_idx
        if len(state["groups"]) < max_groups:
            anim_variants = list(ANIMATIONS.keys())
            state["groups"].append(
                {
                    "cx": rng.randint(0, cols - 1),
                    "cy": rng.randint(0, rows - 1),
                    "start_t": t,
                    "anim_name": anim_variants[beat_idx % len(anim_variants)],
                    "shape_cells": shape_fn(shape_size),
                }
            )

    state["groups"] = [g for g in state["groups"] if t - float(g["start_t"]) < group_duration]
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = lo

    for group in state["groups"]:
        progress = max(0.0, min(1.0, (t - float(group["start_t"])) / max(1e-6, group_duration)))
        cx, cy = int(group["cx"]), int(group["cy"])
        cells: list[tuple[int, int]] = group["shape_cells"]
        group_anim = ANIMATIONS.get(str(group["anim_name"]), anim_fn)
        max_dist = max((abs(dc) + abs(dr) for dc, dr in cells), default=1)
        for dc, dr in cells:
            col, row = cx + dc, cy + dr
            if 0 <= col < cols and 0 <= row < rows:
                seq_i = row * cols + col
                if seq_i < n:
                    orig_i, _fi = sorted_fx[seq_i]
                    brightness = group_anim(progress, abs(dc) + abs(dr), max_dist)
                    val = max(0, min(255, int(lo + brightness * (hi - lo))))
                    ef.values[orig_i][ch] = max(int(ef.values[orig_i][ch]), val)


def _common_params() -> list[ParamSpec]:
    ch_choices = ["dimmer", "R", "G", "B", "W", "level", "speed"]
    return [
        ParamSpec("ch_type", "通道", "choice", "dimmer", choices=ch_choices),
        ParamSpec("cols", "列数", "int", 4, 2, 16, 1),
        ParamSpec("max_groups", "最大同时组数", "int", 3, 1, 20, 1),
        ParamSpec("group_duration", "组持续时间(秒)", "float", 2.0, 0.3, 10.0, 0.1),
        ParamSpec("trigger_bpm", "触发BPM", "float", 60.0, 10.0, 300.0, 5.0),
        ParamSpec("shape_size", "形状大小", "int", 2, 1, 5, 1),
        ParamSpec("lo", "低值", "int", 0, 0, 255, 1),
        ParamSpec("hi", "高值", "int", 255, 0, 255, 1),
    ]


_V29_SPECS: tuple[tuple[str, str, str, str, str, str, list[str]], ...] = (
    (
        "triangle_up",
        "ripple",
        "matrix_tri_up_ripple_v29",
        "三角涟漪",
        "向上三角形组随机触发，涟漪扩散动画",
        "△≈",
        ["matrix", "triangle", "ripple", "group", "spatial"],
    ),
    (
        "triangle_up",
        "fill_expand",
        "matrix_tri_up_fill_v29",
        "三角填充",
        "向上三角形组随机触发，从中心向外填充",
        "△▶",
        ["matrix", "triangle", "fill", "expand", "group"],
    ),
    (
        "triangle_up",
        "explode",
        "matrix_tri_up_explode_v29",
        "三角爆炸",
        "向上三角形组随机触发，爆炸消退动画",
        "△💥",
        ["matrix", "triangle", "explode", "burst", "group"],
    ),
    (
        "triangle_up",
        "pulse_fade",
        "matrix_tri_up_pulse_v29",
        "三角脉冲",
        "向上三角形组随机触发，脉冲消退动画",
        "△∿",
        ["matrix", "triangle", "pulse", "fade", "group"],
    ),
    (
        "triangle_down",
        "ripple",
        "matrix_tri_down_ripple_v29",
        "倒三角涟漪",
        "向下三角形组随机触发，涟漪扩散动画",
        "▽≈",
        ["matrix", "triangle", "ripple", "down", "group"],
    ),
    (
        "triangle_down",
        "implode",
        "matrix_tri_down_implode_v29",
        "倒三角内爆",
        "向下三角形组随机触发，内爆收缩动画",
        "▽◀",
        ["matrix", "triangle", "implode", "down", "group"],
    ),
    (
        "triangle_group",
        "ripple",
        "matrix_tri_group_ripple_v29",
        "喷头三角组涟漪",
        "前1后2三角形喷头组随机触发，涟漪扩散",
        "△△△≈",
        ["matrix", "triangle", "group", "nozzle", "ripple", "spatial"],
    ),
    (
        "triangle_group",
        "fill_expand",
        "matrix_tri_group_fill_v29",
        "喷头三角组填充",
        "前1后2三角形喷头组随机触发，填充扩展",
        "△△△▶",
        ["matrix", "triangle", "group", "nozzle", "fill"],
    ),
    (
        "triangle_group",
        "pulse_fade",
        "matrix_tri_group_pulse_v29",
        "喷头三角组脉冲",
        "前1后2三角形喷头组随机触发，脉冲消退",
        "△△△∿",
        ["matrix", "triangle", "group", "nozzle", "pulse"],
    ),
    (
        "diamond",
        "ripple",
        "matrix_diamond_ripple_v29",
        "菱形涟漪",
        "菱形组随机触发，涟漪从中心向外扩散",
        "◇≈",
        ["matrix", "diamond", "ripple", "group", "spatial"],
    ),
    (
        "diamond",
        "fill_expand",
        "matrix_diamond_fill_v29",
        "菱形填充",
        "菱形组随机触发，从中心向外逐渐填满",
        "◇▶",
        ["matrix", "diamond", "fill", "expand", "group"],
    ),
    (
        "diamond",
        "explode",
        "matrix_diamond_explode_v29",
        "菱形爆炸",
        "菱形组随机触发，爆炸消退动画",
        "◇💥",
        ["matrix", "diamond", "explode", "burst", "group"],
    ),
    (
        "diamond",
        "implode",
        "matrix_diamond_implode_v29",
        "菱形内爆",
        "菱形组随机触发，内爆收缩动画",
        "◇◀",
        ["matrix", "diamond", "implode", "group"],
    ),
    (
        "diamond",
        "breathe",
        "matrix_diamond_breathe_v29",
        "菱形呼吸",
        "菱形组随机触发，整体呼吸动画",
        "◇∿",
        ["matrix", "diamond", "breathe", "group"],
    ),
    (
        "diamond",
        "strobe_appear",
        "matrix_diamond_strobe_v29",
        "菱形频闪出现",
        "菱形组随机触发，频闪出现动画",
        "◇✦",
        ["matrix", "diamond", "strobe", "appear", "group"],
    ),
    (
        "square",
        "ripple",
        "matrix_square_ripple_v29",
        "方形涟漪",
        "方形组随机触发，涟漪从中心向外扩散",
        "□≈",
        ["matrix", "square", "ripple", "group", "spatial"],
    ),
    (
        "square",
        "fill_expand",
        "matrix_square_fill_v29",
        "方形填充",
        "方形组随机触发，从中心向外逐渐填满",
        "□▶",
        ["matrix", "square", "fill", "expand", "group"],
    ),
    (
        "square",
        "explode",
        "matrix_square_explode_v29",
        "方形爆炸",
        "方形组随机触发，爆炸消退动画",
        "□💥",
        ["matrix", "square", "explode", "burst", "group"],
    ),
    (
        "square",
        "wave_sweep",
        "matrix_square_wave_v29",
        "方形波扫",
        "方形组随机触发，波浪从一端扫过",
        "□〜",
        ["matrix", "square", "wave", "sweep", "group"],
    ),
    (
        "square",
        "breathe",
        "matrix_square_breathe_v29",
        "方形呼吸",
        "方形组随机触发，整体呼吸动画",
        "□∿",
        ["matrix", "square", "breathe", "group"],
    ),
    (
        "cross",
        "ripple",
        "matrix_cross_ripple_v29",
        "十字涟漪",
        "十字形组随机触发，涟漪从中心向外扩散",
        "✚≈",
        ["matrix", "cross", "ripple", "group", "spatial"],
    ),
    (
        "cross",
        "fill_expand",
        "matrix_cross_fill_v29",
        "十字填充",
        "十字形组随机触发，从中心向外填充",
        "✚▶",
        ["matrix", "cross", "fill", "expand", "group"],
    ),
    (
        "cross",
        "explode",
        "matrix_cross_explode_v29",
        "十字爆炸",
        "十字形组随机触发，爆炸消退动画",
        "✚💥",
        ["matrix", "cross", "explode", "burst", "group"],
    ),
    (
        "cross",
        "pulse_fade",
        "matrix_cross_pulse_v29",
        "十字脉冲",
        "十字形组随机触发，脉冲消退动画",
        "✚∿",
        ["matrix", "cross", "pulse", "fade", "group"],
    ),
    (
        "star",
        "ripple",
        "matrix_star_ripple_v29",
        "星形涟漪",
        "星形组随机触发，涟漪从中心向外扩散",
        "★≈",
        ["matrix", "star", "ripple", "group", "spatial"],
    ),
    (
        "star",
        "fill_expand",
        "matrix_star_fill_v29",
        "星形填充",
        "星形组随机触发，从中心向外填充",
        "★▶",
        ["matrix", "star", "fill", "expand", "group"],
    ),
    (
        "star",
        "explode",
        "matrix_star_explode_v29",
        "星形爆炸",
        "星形组随机触发，爆炸消退动画",
        "★💥",
        ["matrix", "star", "explode", "burst", "group"],
    ),
    (
        "star",
        "breathe",
        "matrix_star_breathe_v29",
        "星形呼吸",
        "星形组随机触发，整体呼吸动画",
        "★∿",
        ["matrix", "star", "breathe", "group"],
    ),
    (
        "star",
        "strobe_appear",
        "matrix_star_strobe_v29",
        "星形频闪",
        "星形组随机触发，频闪出现动画",
        "★✦",
        ["matrix", "star", "strobe", "appear", "group"],
    ),
    (
        "ring",
        "ripple",
        "matrix_ring_ripple_v29",
        "环形涟漪",
        "环形组随机触发，涟漪扩散动画",
        "○≈",
        ["matrix", "ring", "ripple", "group", "spatial"],
    ),
    (
        "ring",
        "pulse_fade",
        "matrix_ring_pulse_v29",
        "环形脉冲",
        "环形组随机触发，脉冲消退动画",
        "○∿",
        ["matrix", "ring", "pulse", "fade", "group"],
    ),
    (
        "ring",
        "wave_sweep",
        "matrix_ring_wave_v29",
        "环形波扫",
        "环形组随机触发，波浪扫过动画",
        "○〜",
        ["matrix", "ring", "wave", "sweep", "group"],
    ),
    (
        "l_shape",
        "fill_expand",
        "matrix_l_fill_v29",
        "L形填充",
        "L形组随机触发，从中心向外填充",
        "L▶",
        ["matrix", "l-shape", "fill", "expand", "group"],
    ),
    (
        "l_shape",
        "ripple",
        "matrix_l_ripple_v29",
        "L形涟漪",
        "L形组随机触发，涟漪扩散动画",
        "L≈",
        ["matrix", "l-shape", "ripple", "group"],
    ),
    (
        "l_shape",
        "explode",
        "matrix_l_explode_v29",
        "L形爆炸",
        "L形组随机触发，爆炸消退动画",
        "L💥",
        ["matrix", "l-shape", "explode", "group"],
    ),
    (
        "spiral_arm",
        "ripple",
        "matrix_spiral_ripple_v29",
        "螺旋臂涟漪",
        "三臂螺旋组随机触发，涟漪扩散动画",
        "✳≈",
        ["matrix", "spiral", "ripple", "group", "spatial"],
    ),
    (
        "spiral_arm",
        "fill_expand",
        "matrix_spiral_fill_v29",
        "螺旋臂填充",
        "三臂螺旋组随机触发，从中心向外填充",
        "✳▶",
        ["matrix", "spiral", "fill", "expand", "group"],
    ),
    (
        "spiral_arm",
        "breathe",
        "matrix_spiral_breathe_v29",
        "螺旋臂呼吸",
        "三臂螺旋组随机触发，整体呼吸动画",
        "✳∿",
        ["matrix", "spiral", "breathe", "group"],
    ),
    (
        "hexagon",
        "ripple",
        "matrix_hex_ripple_v29",
        "六边形涟漪",
        "六边形组随机触发，涟漪扩散动画",
        "⬡≈",
        ["matrix", "hexagon", "ripple", "group", "spatial"],
    ),
    (
        "hexagon",
        "fill_expand",
        "matrix_hex_fill_v29",
        "六边形填充",
        "六边形组随机触发，从中心向外填充",
        "⬡▶",
        ["matrix", "hexagon", "fill", "expand", "group"],
    ),
    (
        "hexagon",
        "explode",
        "matrix_hex_explode_v29",
        "六边形爆炸",
        "六边形组随机触发，爆炸消退动画",
        "⬡💥",
        ["matrix", "hexagon", "explode", "group"],
    ),
    (
        "hexagon",
        "breathe",
        "matrix_hex_breathe_v29",
        "六边形呼吸",
        "六边形组随机触发，整体呼吸动画",
        "⬡∿",
        ["matrix", "hexagon", "breathe", "group"],
    ),
    (
        "arrow_right",
        "ripple",
        "matrix_arrow_ripple_v29",
        "箭头涟漪",
        "箭头形组随机触发，涟漪扩散动画",
        "→≈",
        ["matrix", "arrow", "ripple", "group"],
    ),
    (
        "arrow_right",
        "fill_expand",
        "matrix_arrow_fill_v29",
        "箭头填充",
        "箭头形组随机触发，从中心向外填充",
        "→▶",
        ["matrix", "arrow", "fill", "group"],
    ),
    (
        "arrow_right",
        "wave_sweep",
        "matrix_arrow_wave_v29",
        "箭头波扫",
        "箭头形组随机触发，波浪扫过动画",
        "→〜",
        ["matrix", "arrow", "wave", "sweep", "group"],
    ),
    (
        "v_shape",
        "ripple",
        "matrix_v_ripple_v29",
        "V形涟漪",
        "V形组随机触发，涟漪扩散动画",
        "V≈",
        ["matrix", "v-shape", "ripple", "group"],
    ),
    (
        "v_shape",
        "fill_expand",
        "matrix_v_fill_v29",
        "V形填充",
        "V形组随机触发，从中心向外填充",
        "V▶",
        ["matrix", "v-shape", "fill", "group"],
    ),
    (
        "v_shape",
        "explode",
        "matrix_v_explode_v29",
        "V形爆炸",
        "V形组随机触发，爆炸消退动画",
        "V💥",
        ["matrix", "v-shape", "explode", "group"],
    ),
    (
        "wave_line",
        "ripple",
        "matrix_waveline_ripple_v29",
        "波浪线涟漪",
        "波浪线形组随机触发，涟漪扩散动画",
        "〜≈",
        ["matrix", "wave-line", "ripple", "group"],
    ),
    (
        "wave_line",
        "fill_expand",
        "matrix_waveline_fill_v29",
        "波浪线填充",
        "波浪线形组随机触发，从中心向外填充",
        "〜▶",
        ["matrix", "wave-line", "fill", "group"],
    ),
    (
        "wave_line",
        "breathe",
        "matrix_waveline_breathe_v29",
        "波浪线呼吸",
        "波浪线形组随机触发，整体呼吸动画",
        "〜∿",
        ["matrix", "wave-line", "breathe", "group"],
    ),
)


def build_matrix_v29_presets(store: MatrixV29StateStore | None = None) -> list[tuple[EffectPreset, LegacyComputeFn]]:
    state_store = store or MatrixV29StateStore()
    targets = ["dimmer", "R", "G", "B", "W", "level", "speed"]
    entries: list[tuple[EffectPreset, LegacyComputeFn]] = []
    for shape_name, anim_name, pid, name, desc, icon, tags in _V29_SPECS:
        if pid in RETIRED_PRESET_IDS:
            continue

        def _make_fn(s_name: str = shape_name, a_name: str = anim_name, eid: str = pid) -> LegacyComputeFn:
            def _fn(
                ef: EffectFrame,
                t: float,
                sorted_fx: list[tuple[int, Any]],
                fdefs: dict[str, Any],
                params: dict[str, Any],
                fps: float,
            ) -> None:
                cols = max(1, int(params.get("cols", 4)))
                rows = max(1, (len(sorted_fx) + cols - 1) // cols)
                owner = params.get("_v29_state_store")
                active_store = owner if isinstance(owner, MatrixV29StateStore) else state_store
                st = active_store.get(eid, cols, rows, params, t)
                _render_groups(
                    ef,
                    t,
                    sorted_fx,
                    params,
                    st,
                    s_name,
                    a_name,
                    ch=str(params.get("ch_type", "dimmer")),
                    lo=int(params.get("lo", 0)),
                    hi=int(params.get("hi", 255)),
                    cols=cols,
                )

            return _fn

        entries.append(
            (
                EffectPreset(
                    id=pid,
                    name=name,
                    category="矩阵/空间编组",
                    description=desc,
                    target_channels=list(targets),
                    params=_common_params(),
                    icon=icon,
                    tags=list(tags),
                ),
                _make_fn(),
            )
        )
    return entries


def create_matrix_v29_plugin() -> LegacyFamilyEffectPlugin:
    return LegacyFamilyEffectPlugin("legacy_matrix_v29", build_matrix_v29_presets())


__all__ = ["MatrixV29StateStore", "build_matrix_v29_presets", "create_matrix_v29_plugin"]
