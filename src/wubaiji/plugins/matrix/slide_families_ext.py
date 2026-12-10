"""Extended 284 matrix slide preset handlers (Symmetric Space, Lattice Morph, Asym, Particle, Shape, Rhythm)."""

from __future__ import annotations

import math
from typing import Final

from wubaiji.plugins.matrix.slide_models import (
    ASYMMETRIC_PPT_PRESETS,
    LATTICE_MORPH_PRESETS,
    PARTICLE_PPT_PRESETS,
    RHYTHM_SEQUENCE_PRESETS,
    SHAPE_SEQUENCE_PRESETS,
    SYMMETRIC_SPACE_PRESETS,
    TRANS_FADE,
    MatrixSlide,
)
from wubaiji.plugins.matrix.slide_registry import (
    SlideGenContext,
    det_score,
    grid_points,
    register_slide_effect,
    ring_score,
)


def _preset_index(seq: tuple[str, ...], name: str) -> int:
    try:
        return seq.index(name)
    except ValueError:
        return 0


# ---------------------------------------------------------------------------
# 对称空间 (60 presets)
# ---------------------------------------------------------------------------

_SPACE_MODE_COUNT: Final[int] = 16


@register_slide_effect(*SYMMETRIC_SPACE_PRESETS, category="对称空间")
def _gen_symmetric_space(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    idx = _preset_index(SYMMETRIC_SPACE_PRESETS, name)
    mode = idx % _SPACE_MODE_COUNT
    variant = idx // _SPACE_MODE_COUNT
    _, _, pts = grid_points(ctx.n)
    steps = max(8, min(14, ctx.n))
    slides: list[MatrixSlide] = []

    for step in range(steps):
        ph = step / float(steps)
        th = ph * math.tau
        scores: list[float] = []
        for x, y, r, c in pts:
            ax, ay = abs(x), abs(y)
            rad = math.hypot(x, y)
            ang = math.atan2(y, x)
            if mode == 0:
                val = ring_score((ax + ay) * 0.5, ph, 0.25 + 0.05 * variant)
            elif mode == 1:
                val = max(ring_score((ax + ay) * 0.5, ph, 0.2), ring_score((ax + ay) * 0.5, (ph + 0.5) % 1.0, 0.2))
            elif mode == 2:
                val = ring_score(max(ax, ay), ph, 0.26)
            elif mode == 3:
                val = max(0.0, 1.0 - rad / max(0.15, ph * 1.4))
            elif mode == 4:
                val = 1.0 if abs(max(ax, ay) - (0.3 + 0.5 * math.sin(th))) < 0.22 else 0.0
            elif mode == 5:
                rx = x * math.cos(th) - y * math.sin(th)
                ry = x * math.sin(th) + y * math.cos(th)
                val = ring_score((abs(rx) + abs(ry)) * 0.5, 0.65, 0.28)
            elif mode == 6:
                val = max(1.0 - ax * (2.0 + 0.4 * variant), 1.0 - ay * (2.0 + 0.4 * variant))
            elif mode == 7:
                val = 1.0 if ((ax < 0.25) == (math.sin(th) >= 0.0)) else 0.0
            elif mode in {8, 9}:
                axis = ax if mode == 8 else ay
                val = 0.5 + 0.5 * math.cos((axis * 3.0 - ph) * math.tau)
            elif mode in {10, 11}:
                d = abs(x - y) if mode == 10 else abs(x + y)
                val = 1.0 - min(1.0, abs(d * 0.7 - ph) * 2.5)
            elif mode == 12:
                val = 1.0 if ay >= ax * (0.5 + 0.8 * abs(math.sin(th))) else 0.0
            elif mode == 13:
                val = ring_score(ax, 0.5 + 0.45 * math.cos(th), 0.22)
            elif mode == 14:
                petals = 4 + 2 * (variant % 3)
                val = 0.5 + 0.5 * math.cos(petals * ang + th)
            else:
                cb = 1.0 if (r + c + step) % 2 == 0 else 0.2
                val = cb * (0.5 + 0.5 * math.cos(rad * 3.0 - th))
            scores.append(val)
        slides.append(ctx.mk_scores(f"{name}{step + 1}", scores))
    return slides


# ---------------------------------------------------------------------------
# 点阵变形 (64 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(*LATTICE_MORPH_PRESETS, category="点阵变形")
def _gen_lattice_morph(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    idx = _preset_index(LATTICE_MORPH_PRESETS, name)
    rows, cols, pts = grid_points(ctx.n)
    steps = max(8, min(14, ctx.n))
    mode = idx % 12
    seed = 700 + idx * 17
    slides: list[MatrixSlide] = []

    for step in range(steps):
        ph = step / float(steps)
        scores: list[float] = []
        for i, (x, y, r, c) in enumerate(pts):
            if mode == 0:  # V / triangle flip
                val = 1.0 - min(1.0, abs(y - (abs(x) * 2.0 - 1.0) * math.cos(ph * math.tau)))
            elif mode == 1:  # block stack
                fill_r = rows - 1 - int(ph * rows)
                val = 1.0 if r >= fill_r else 0.1
            elif mode == 2:  # tetris pieces rotation
                arm = round(math.sin(ph * math.tau) * 1.5)
                val = 1.0 if abs(r - rows // 2) <= 1 and abs(c - cols // 2 - arm) <= 1 else 0.0
            elif mode == 3:  # step drift
                val = 1.0 - min(1.0, abs(((c + step) % max(1, cols)) / max(1, cols) - 0.5) * 2.5)
            elif mode == 4:  # tower growth
                h_tgt = 0.5 + 0.5 * math.sin(ph * math.tau + (0.0 if x < 0 else math.pi))
                val = 1.0 if (1.0 - (y + 1.0) * 0.5) <= h_tgt else 0.0
            elif mode == 5:  # snake weave
                val = 0.5 + 0.5 * math.sin(x * 4.0 + ph * math.tau * (1 if r % 2 == 0 else -1))
            elif mode == 6:  # bar offset
                shift = step if r % 2 == 0 else -step
                val = 1.0 if (c + shift) % max(2, cols) < max(1, cols // 2) else 0.0
            elif mode == 7:  # ring lattice
                val = ring_score(math.hypot(x, y), 0.35 + 0.45 * abs(math.sin(ph * math.pi)), 0.25)
            elif mode == 8:  # collapse/gather center
                tgt = 0.15 if idx % 2 == 0 else 0.9
                val = 1.0 - abs(math.hypot(x, y) - (1.0 - ph) * tgt)
            elif mode == 9:  # hourglass / waterfall
                val = 1.0 if abs(x) <= max(0.15, abs(y - (ph * 2.0 - 1.0))) else 0.0
            elif mode == 10:  # honeycomb / molecule jitter
                val = 0.5 + 0.5 * math.sin(det_score(seed, i) * 12.0 + ph * math.tau)
            else:  # domino / page flip
                wave = (c / max(1, cols) + r * 0.15 - ph) % 1.0
                val = 1.0 if wave < 0.35 else 0.0
            scores.append(val)
        slides.append(ctx.mk_scores(f"{name}{step + 1}", scores))
    return slides


# ---------------------------------------------------------------------------
# 非对称运动 (40 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(*ASYMMETRIC_PPT_PRESETS, category="非对称运动")
def _gen_asymmetric_ppt(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    idx = _preset_index(ASYMMETRIC_PPT_PRESETS, name)
    _, _, pts = grid_points(ctx.n)
    steps = max(8, min(14, ctx.n))
    slope = 0.3 + 0.25 * (idx % 5)
    bias_x = -0.35 if "左偏" in name else (0.35 if "右偏" in name else (0.25 * math.cos(idx * 0.7)))
    bias_y = 0.25 * math.sin(idx * 0.9)
    slides: list[MatrixSlide] = []

    for step in range(steps):
        ph = step / float(steps)
        scores: list[float] = []
        for x, y, r, c in pts:
            if idx % 4 == 0:
                proj = ((x + slope * y + 1.5) / 3.0 - ph) % 1.0
                val = 1.0 - min(1.0, proj * 3.0)
            elif idx % 4 == 1:
                dist = math.hypot(x - bias_x, y - bias_y)
                tgt = (1.0 - ph) * 1.4 if "收缩" in name or "吸入" in name else ph * 1.4
                val = ring_score(dist, tgt, 0.28)
            elif idx % 4 == 2:
                val = 1.0 if ((c + step * (1 if r % 2 == 0 else 2)) % 4 == 0) else 0.15
            else:
                ang = (math.atan2(y - bias_y, x - bias_x) / math.tau) % 1.0
                val = 1.0 - min(1.0, ((ang - ph) % 1.0) * 3.0)
            scores.append(val)
        slides.append(ctx.mk_scores(f"{name}{step + 1}", scores))
    return slides


# ---------------------------------------------------------------------------
# 粒子物理 (40 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(*PARTICLE_PPT_PRESETS, category="粒子物理")
def _gen_particle_ppt(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    idx = _preset_index(PARTICLE_PPT_PRESETS, name)
    _, _, pts = grid_points(ctx.n)
    steps = max(8, min(16, ctx.n + 2))
    seed = 1400 + idx * 29
    n_particles = max(2, min(6, 2 + (idx % 4)))
    slides: list[MatrixSlide] = []

    for step in range(steps):
        ph = step / float(steps)
        scores = [0.0] * len(pts)
        for p in range(n_particles):
            base_ang = det_score(seed, p, 1) * math.tau
            p_phase = (ph + det_score(seed, p, 2)) % 1.0
            if "旋涡" in name or "双涡" in name or "环绕" in name:
                rad = 0.2 + 0.65 * (0.5 + 0.5 * math.sin(p_phase * math.tau))
                ang = base_ang + p_phase * math.tau * (1 if p % 2 == 0 or "双涡" not in name else -1)
                px, py = rad * math.cos(ang), rad * math.sin(ang)
            elif "雨" in name or "瀑布" in name or "流沙" in name or "回落" in name:
                px = det_score(seed, p, 3) * 1.8 - 0.9
                py = -1.0 + p_phase * 2.0
                if "左右" in name or "横风" in name:
                    px, py = py, px
            elif "弹跳" in name:
                px = -0.9 + p_phase * 1.8
                py = 1.0 - 1.8 * abs(math.sin(p_phase * math.pi * 2.0))
            else:
                px = p_phase * math.cos(base_ang)
                py = p_phase * math.sin(base_ang)
            for i, (x, y, _r, _c) in enumerate(pts):
                d = math.hypot(x - px, y - py)
                scores[i] = max(scores[i], 0.0, 1.0 - d * 2.2)
        slides.append(ctx.mk_scores(f"{name}{step + 1}", scores))
    return slides


# ---------------------------------------------------------------------------
# 形状变形 (40 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(*SHAPE_SEQUENCE_PRESETS, category="形状变形")
def _gen_shape_sequence(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    idx = _preset_index(SHAPE_SEQUENCE_PRESETS, name)
    _, _, pts = grid_points(ctx.n)
    steps = max(8, min(14, ctx.n))
    slides: list[MatrixSlide] = []

    for step in range(steps):
        ph = step / float(steps)
        morph = 0.5 - 0.5 * math.cos(ph * math.tau)
        scores: list[float] = []
        for x, y, _r, _c in pts:
            rad = math.hypot(x, y)
            box = max(abs(x), abs(y))
            diamond = (abs(x) + abs(y)) * 0.7
            if idx % 5 == 0:
                val = ring_score((1.0 - morph) * rad + morph * box, 0.65, 0.25)
            elif idx % 5 == 1:
                val = ring_score((1.0 - morph) * box + morph * diamond, 0.65, 0.25)
            elif idx % 5 == 2:
                ang = math.atan2(y, x) + ph * math.tau
                petals = 3 + (idx % 5)
                val = ring_score(rad, 0.5 + 0.3 * math.cos(petals * ang), 0.24)
            elif idx % 5 == 3:
                heart = (x * x + (y + 0.15) ** 2 - 0.35) ** 3 - (x * x) * ((y + 0.15) ** 3)
                val = 1.0 if heart <= 0.15 * morph else 0.0
            else:
                val = max(0.0, 1.0 - min(abs(x - (morph * 1.4 - 0.7)), abs(y)) * 2.4)
            scores.append(val)
        slides.append(ctx.mk_scores(f"{name}{step + 1}", scores))
    return slides


# ---------------------------------------------------------------------------
# 节奏编排 (40 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(*RHYTHM_SEQUENCE_PRESETS, category="节奏编排")
def _gen_rhythm_sequence(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    idx = _preset_index(RHYTHM_SEQUENCE_PRESETS, name)
    fids = ctx.fids
    n = len(fids)
    beats = 8 if "八拍" in name else (3 if "三连" in name else 4)
    if "三强" in name or "一强" in name:
        amps = (1.0, 0.35, 0.35, 0.35)
    elif "二强" in name:
        amps = (1.0, 1.0, 0.35, 0.35)
    elif "切分" in name or "反拍" in name:
        amps = (0.2, 1.0, 0.3, 0.9)
    elif "渐密" in name:
        amps = (1.0, 0.0, 0.9, 0.8, 1.0, 0.9, 1.0, 1.0)
    elif "渐疏" in name:
        amps = (1.0, 0.9, 0.8, 0.0, 0.7, 0.0, 0.0, 1.0)
    else:
        amps = (1.0, 0.45, 0.8, 0.3)

    slides: list[MatrixSlide] = []
    for step in range(max(beats, len(amps))):
        amp = amps[step % len(amps)]
        if idx % 3 == 0:
            lvls = [amp if ((i - step) % max(2, n // 2)) < max(1, n // 4) else 0.0 for i in range(n)]
        elif idx % 3 == 1:
            half = n // 2
            left_on = step % 2 == 0
            lvls = [amp if (i < half) == left_on else 0.15 * amp for i in range(n)]
        else:
            lvls = [amp if (i + step) % 2 == 0 else 0.0 for i in range(n)]
        slides.append(ctx.mk_gray(f"{name}{step + 1}", lvls, hold_ratio=0.75, trans_ratio=0.5, trans_mode=TRANS_FADE))
    return slides


__all__: Final[list[str]] = [
    "_gen_asymmetric_ppt",
    "_gen_lattice_morph",
    "_gen_particle_ppt",
    "_gen_rhythm_sequence",
    "_gen_shape_sequence",
    "_gen_symmetric_space",
]
