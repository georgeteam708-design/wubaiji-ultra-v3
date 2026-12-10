"""Core 143 builtin + r189 detail/composition matrix slide effect handlers."""

from __future__ import annotations

import math
from typing import Final

from wubaiji.plugins.matrix.slide_models import (
    DAMPED_BOUNCE_ID,
    DUAL_CLOCK_ID,
    ECHO_PHRASE_SEQUENCE_ID,
    EUCLIDEAN_PHRASE_ID,
    GATHER_RELEASE_SEQUENCE_ID,
    GRAY_TRAIL_SEQUENCE_ID,
    OVERLAP_WEAVE_ID,
    SOFT_PEAK_SEQUENCE_ID,
    TRANS_FADE,
    TRANS_SEQ_ON,
    TRANS_WIPE_IN,
    TRANS_WIPE_LR,
    TRANS_WIPE_OUT,
    TRANS_WIPE_RL,
    MatrixSlide,
)
from wubaiji.plugins.matrix.slide_registry import (
    SlideGenContext,
    det_score,
    grid_points,
    register_slide_effect,
)


def _active_width(n: int, frac: float = 0.25) -> int:
    return max(1, round(n * frac))


def _tail_width(count: int, density: float) -> int:
    val = float(density)
    if not math.isfinite(val):
        raise ValueError("尾迹密度必须是有限数值")
    return max(1, min(count, round(count * min(1.0, max(0.02, val)))))


# ---------------------------------------------------------------------------
# r189 Detail & Composition Grayscale Sequences (8 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(GRAY_TRAIL_SEQUENCE_ID, category="高级序列")
def _gen_gray_trail(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    width = _tail_width(n, ctx.density)
    return [
        ctx.mk_gray(
            f"灰度余辉 {head + 1}",
            [max(0.0, 1.0 - ((head - i) % n) / width) for i in range(n)],
            units=units,
        )
        for head in range(n)
    ]


@register_slide_effect(SOFT_PEAK_SEQUENCE_ID, category="高级序列")
def _gen_soft_peak(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    radius = max(1.0, _tail_width(n, ctx.density) / 2.0)
    slides: list[MatrixSlide] = []
    for head in range(n):
        dists = [min((head - i) % n, (i - head) % n) for i in range(n)]
        lvls = [0.5 + 0.5 * math.cos(math.pi * d / radius) if d < radius else 0.0 for d in dists]
        slides.append(ctx.mk_gray(f"柔峰推进 {head + 1}", lvls, units=units))
    return slides


@register_slide_effect(GATHER_RELEASE_SEQUENCE_ID, category="高级序列")
def _gen_gather_release(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    width = _tail_width(n, ctx.density)
    slides = [
        ctx.mk_gray(
            f"蓄势 {head + 1}",
            [max(0.0, min(1.0, (head - i + 1) / width)) for i in range(n)],
            units=units,
            hold_ratio=0.4,
            trans_ratio=0.5,
        )
        for head in range(n + width - 1)
    ]
    for label, level, ratio in (("齐放", 1.0, 2.0), ("余音", 0.25, 0.4), ("留白", 0.0, 1.0)):
        slides.append(ctx.mk_gray(label, [level] * n, units=units, hold_ratio=ratio))
    return slides


@register_slide_effect(ECHO_PHRASE_SEQUENCE_ID, category="高级序列")
def _gen_echo_phrase(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    split = (n + 1) // 2
    sector = _tail_width(split, ctx.density)
    phrases = (
        (1.0, 0.0, 1.0),
        (0.45, 0.0, 0.5),
        (0.8, 0.55, 1.0),
        (0.0, 0.25, 0.5),
        (0.0, 0.44, 1.0),
        (0.65, 0.65, 2.0),
        (0.0, 0.0, 1.0),
    )
    slides: list[MatrixSlide] = []
    for idx, (left, right, ratio) in enumerate(phrases):
        first = [left if (i - idx) % split < sector else 0.0 for i in range(split)]
        rem = max(0, n - split)
        second = [right if rem > 0 and (i - idx) % rem < min(sector, rem) else 0.0 for i in range(rem)]
        slides.append(ctx.mk_gray(f"回声对答 {idx + 1}", first + second, units=units, hold_ratio=ratio))
    return slides


@register_slide_effect(DUAL_CLOCK_ID, category="高级序列")
def _gen_dual_clock(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    width = _tail_width(n, ctx.density)
    radius = max(1.0, width / 2.0)
    ratio = int(ctx.sequence_options.get("clock_ratio", 2))
    slides: list[MatrixSlide] = []
    for step in range(n):
        heads = (step, (n // 2 + ratio * step) % n)
        lvls: list[float] = []
        for idx in range(n):
            dists = [min((idx - h) % n, (h - idx) % n) for h in heads]
            peaks = [
                amp * (0.5 + 0.5 * math.cos(math.pi * d / radius)) if d < radius else 0.0
                for amp, d in zip((0.95, 0.70), dists, strict=True)
            ]
            lvls.append(max(peaks))
        slides.append(ctx.mk_gray(f"双速交汇 {step + 1}", lvls, units=units))
    return slides


@register_slide_effect(OVERLAP_WEAVE_ID, category="高级序列")
def _gen_overlap_weave(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    width = _tail_width(n, ctx.density)
    starts = (0, n // 3, (2 * n) // 3)
    slides: list[MatrixSlide] = []
    for step in range(12):
        envelopes = [
            amp * (0.5 + 0.5 * math.cos(2.0 * math.pi * (step - offset) / 12.0))
            for amp, offset in zip((0.8, 0.6, 0.4), (0, 4, 8), strict=True)
        ]
        lvls = [
            min(
                1.0,
                sum(lvl for s, lvl in zip(starts, envelopes, strict=True) if (idx - s) % n < width),
            )
            for idx in range(n)
        ]
        slides.append(ctx.mk_gray(f"三层交叠 {step + 1}", lvls, units=units))
    return slides


@register_slide_effect(EUCLIDEAN_PHRASE_ID, category="高级序列")
def _gen_euclidean_phrase(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    width = _tail_width(n, ctx.density)
    steps = int(ctx.sequence_options.get("meter_steps", 16))
    pulses = int(ctx.sequence_options.get("rhythm_pulses", 5))
    hit = 0
    slides: list[MatrixSlide] = []
    for step in range(steps):
        if ((step + 1) * pulses) // steps > (step * pulses) // steps:
            amp = (1.0, 0.55, 0.7)[hit % 3]
            lvls = [amp if (idx - hit) % n < width else 0.0 for idx in range(n)]
            hit += 1
        else:
            lvls = [0.0] * n
        slides.append(ctx.mk_gray(f"均布切分 {step + 1}", lvls, units=units, trans_ratio=0.5))
    return slides


@register_slide_effect(DAMPED_BOUNCE_ID, category="高级序列")
def _gen_damped_bounce(ctx: SlideGenContext, _name: str) -> list[MatrixSlide]:
    units = ctx.units
    n = len(units)
    width = _tail_width(n, ctx.density)
    damping = float(ctx.sequence_options.get("damping", 0.72))
    slides: list[MatrixSlide] = []
    for step in range(8):
        amp = damping**step
        center = round((n - 1) * (0.5 + ((-1) ** step) * 0.5 * amp))
        lvls = [amp if abs(idx - center) <= width / 2.0 else 0.0 for idx in range(n)]
        slides.append(ctx.mk_gray(f"弹落 {step + 1}", lvls, units=units, hold_ratio=0.25, trans_ratio=0.25))
        slides.append(ctx.mk_gray(f"间歇 {step + 1}", [0.0] * n, units=units, hold_ratio=1.0 / amp, trans_ratio=0.25))
    return slides


# ---------------------------------------------------------------------------
# 跑泉类 (19 presets)
# ---------------------------------------------------------------------------

_RUN_SIMPLE_SPEC: Final[dict[str, tuple[int, bool, int, str]]] = {
    "正跑": (1, False, 1, "跑"),
    "正跑双": (2, False, 1, "双跑"),
    "正跑三": (3, False, 1, "三跑"),
    "反跑": (1, True, 1, "反跑"),
    "反跑双": (2, True, 1, "反双"),
    "正跑半": (1, False, 2, "半正"),
    "反跑半": (1, True, 2, "半反"),
}


@register_slide_effect(*_RUN_SIMPLE_SPEC.keys(), category="跑泉类")
def _gen_run_simple(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    width, reverse, divisor, label = _RUN_SIMPLE_SPEC[name]
    fids = ctx.fids
    n = len(fids)
    steps = max(1, n // divisor)
    slides: list[MatrixSlide] = []
    for step in range(steps):
        base = (steps - 1 - step) if reverse else step
        on = [fids[(base + off) % n] for off in range(min(width, n))]
        slides.append(ctx.mk(f"{label}{step + 1}", on))
    return slides


@register_slide_effect("对跑", "对跑合", category="跑泉类")
def _gen_dual_meet(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    half = (n + 1) // 2
    slides = [ctx.mk(f"{name}{i + 1}", [fids[i], fids[n - 1 - i]]) for i in range(half)]
    if name == "对跑合":
        slides.append(ctx.mk("合全", fids, hold=ctx.hold * 1.5, trans=ctx.trans, trans_mode=TRANS_FADE))
    return slides


@register_slide_effect("增加跑", "减少跑", "跑一次", category="跑泉类")
def _gen_accum_run(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name == "增加跑":
        return [ctx.mk(f"增{i + 1}", fids[: i + 1]) for i in range(n)]
    if name == "减少跑":
        return [ctx.mk(f"减{i + 1}", fids[: n - i]) for i in range(n)]
    slides = [ctx.mk(f"步{i + 1}", [fids[i]]) for i in range(n)]
    slides.append(ctx.mk("停", [], hold=ctx.hold * 2.0))
    return slides


@register_slide_effect("放射跑", "收缩跑", "中心放射", "边缘收缩", category="跑泉类")
def _gen_radial_run(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    half = (n + 1) // 2
    inward = name in {"收缩跑", "边缘收缩"}
    order = range(half - 1, -1, -1) if inward else range(half)
    accum = name in {"中心放射", "边缘收缩"}
    slides: list[MatrixSlide] = []
    for k, step in enumerate(order):
        if accum:
            on = [
                fids[j]
                for j in range(n)
                if (min(j, n - 1 - j) >= step if inward else abs(j - (n - 1) / 2.0) <= step + 0.5)
            ]
        else:
            lo = (n - 1) // 2 - step
            hi = n // 2 + step
            on = list(dict.fromkeys([fids[lo], fids[hi]]))
        slides.append(ctx.mk(f"{name}{k + 1}", on))
    return slides


@register_slide_effect("追逐跑", "三点追逐", "四点追逐", category="跑泉类")
def _gen_multipoint_chase(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    heads = {"追逐跑": 2, "三点追逐": 3, "四点追逐": 4}[name]
    slides: list[MatrixSlide] = []
    for step in range(n):
        on = [fids[(step + round(h * n / heads)) % n] for h in range(heads)]
        slides.append(ctx.mk(f"{name}{step + 1}", on))
    return slides


# ---------------------------------------------------------------------------
# 波浪类 (8 presets)
# ---------------------------------------------------------------------------

_WAVE_SPEC: Final[dict[str, tuple[int, int, float, bool]]] = {
    "波浪跑": (1, 1, 0.25, False),
    "双波浪": (2, 1, 0.20, False),
    "三波浪": (3, 1, 0.16, False),
    "宽波浪": (1, 1, 0.45, False),
    "窄波浪": (1, 1, 0.12, False),
    "反向波浪": (1, -1, 0.25, False),
    "双向波浪": (2, 1, 0.22, True),
    "呼吸波浪": (1, 1, 0.30, False),
}


@register_slide_effect(*_WAVE_SPEC.keys(), category="波浪类")
def _gen_waves(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    waves, direction, duty, bounce = _WAVE_SPEC[name]
    fids = ctx.fids
    n = len(fids)
    steps = max(4, min(16, n))
    is_breath = name == "呼吸波浪"
    seq = list(range(steps)) + (list(range(steps - 2, 0, -1)) if bounce else [])
    slides: list[MatrixSlide] = []
    for step in seq:
        lvls: list[float] = []
        for idx in range(n):
            phase = ((idx / max(1, n)) * waves - direction * (step / steps)) % 1.0
            val = 0.5 + 0.5 * math.cos(2.0 * math.pi * phase)
            if is_breath:
                val *= 0.4 + 0.6 * (0.5 + 0.5 * math.sin(2.0 * math.pi * step / steps))
            lvls.append(val if (val >= (1.0 - duty * 1.4) or is_breath) else 0.0)
        slides.append(ctx.mk_gray(f"{name}{step + 1}", lvls, trans_mode=TRANS_FADE))
    return slides


# ---------------------------------------------------------------------------
# 山型/锯齿 (8 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(
    "山型跑",
    "锯齿跑",
    "三角跑",
    "双山型",
    "锯齿双",
    "锯齿反",
    "阶梯跑",
    "反阶梯跑",
    category="山型/锯齿",
)
def _gen_mountain_saw(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name in {"山型跑", "双山型", "三角跑"}:
        peaks = 2 if name == "双山型" else 1
        slides: list[MatrixSlide] = []
        steps = max(4, min(12, n))
        for step in range(steps):
            lvls = []
            for idx in range(n):
                u = ((idx / max(1, n - 1)) * peaks - step / steps) % 1.0
                tri = 1.0 - abs(2.0 * u - 1.0)
                lvls.append(tri)
            slides.append(ctx.mk_gray(f"{name}{step + 1}", lvls))
        return slides
    if name in {"阶梯跑", "反阶梯跑"}:
        rev = name == "反阶梯跑"
        steps = 4
        slides = []
        for step in range(steps + 1):
            frac = step / steps
            on = [fid for i, fid in enumerate(fids) if ((n - 1 - i) if rev else i) < round(n * frac)]
            slides.append(ctx.mk(f"{name}{step + 1}", on))
        return slides
    # Sawtooth variants: 锯齿跑 / 锯齿双 / 锯齿反
    teeth = 2 if name == "锯齿双" else 1
    rev = name == "锯齿反"
    steps = max(4, min(10, n))
    slides = []
    for step in range(steps):
        lvls = [(((n - 1 - idx if rev else idx) / max(1, n)) * teeth + step / steps) % 1.0 for idx in range(n)]
        slides.append(ctx.mk_gray(f"{name}{step + 1}", lvls))
    return slides


# ---------------------------------------------------------------------------
# 矩形/旗帜 (9 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(
    "矩形正跑",
    "矩形反跑",
    "矩形闪",
    "旗帜跑",
    "向两边旗帜",
    "向中间旗帜",
    "三旗帜",
    "旗帜追逐",
    "旗帜展开",
    category="矩形/旗帜",
)
def _gen_rect_flag(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    w = max(2, _active_width(n, 0.3))
    if name == "矩形闪":
        half = n // 2
        return [
            ctx.mk("左块", fids[:half]),
            ctx.mk("右块", fids[half:]),
            ctx.mk("全块", fids),
            ctx.mk("暗", ()),
        ]
    if name in {"矩形正跑", "矩形反跑", "旗帜跑", "旗帜追逐"}:
        rev = name == "矩形反跑"
        count = 2 if name == "旗帜追逐" else 1
        slides: list[MatrixSlide] = []
        for step in range(n):
            base = (n - 1 - step) if rev else step
            on: list[str] = []
            for k in range(count):
                off = (base + k * (n // max(1, count))) % n
                on.extend(fids[(off + j) % n] for j in range(min(w, n)))
            slides.append(ctx.mk(f"{name}{step + 1}", list(dict.fromkeys(on))))
        return slides
    if name == "三旗帜":
        third = max(1, n // 3)
        return [ctx.mk(f"旗{k + 1}", fids[k * third : min(n, (k + 1) * third)]) for k in range(3)]
    half = (n + 1) // 2
    inward = name == "向中间旗帜"
    steps = max(2, half)
    return [
        ctx.mk(
            f"{name}{s + 1}",
            fids[max(0, half - 1 - s) : min(n, half + s + 1)] if not inward else (fids[: s + 1] + fids[n - s - 1 :]),
        )
        for s in range(steps)
    ]


# ---------------------------------------------------------------------------
# 渐变类 (9 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(
    "渐开",
    "渐关",
    "反向渐开",
    "反向渐关",
    "中心渐开",
    "边缘渐开",
    "慢升快降",
    "快升慢降",
    "交替渐变",
    category="渐变类",
)
def _gen_gradients(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name in {"慢升快降", "快升慢降"}:
        slow_up = name == "慢升快降"
        return [
            ctx.mk("全亮", fids, hold=ctx.hold, trans=ctx.trans * (2.0 if slow_up else 0.4), trans_mode=TRANS_FADE),
            ctx.mk("全暗", (), hold=ctx.hold, trans=ctx.trans * (0.4 if slow_up else 2.0), trans_mode=TRANS_FADE),
        ]
    if name == "交替渐变":
        even = [fids[i] for i in range(0, n, 2)]
        odd = [fids[i] for i in range(1, n, 2)]
        return [
            ctx.mk("偶渐亮", even, trans_mode=TRANS_FADE),
            ctx.mk("奇渐亮", odd, trans_mode=TRANS_FADE),
        ]
    closing = name in {"渐关", "反向渐关"}
    rev = name in {"反向渐开", "反向渐关"}
    center_mode = name == "中心渐开"
    edge_mode = name == "边缘渐开"
    steps = min(8, max(3, n))
    slides: list[MatrixSlide] = []
    for s in range(steps):
        lvls: list[float] = []
        frac = s / max(1, steps - 1)
        for idx in range(n):
            if center_mode:
                dist = abs(idx - (n - 1) / 2.0) / max(0.5, (n - 1) / 2.0)
                v = max(0.0, min(1.0, (frac - dist * 0.6) / 0.4))
            elif edge_mode:
                dist = 1.0 - abs(idx - (n - 1) / 2.0) / max(0.5, (n - 1) / 2.0)
                v = max(0.0, min(1.0, (frac - dist * 0.6) / 0.4))
            else:
                pos = (n - 1 - idx if rev else idx) / max(1, n - 1)
                v = max(0.0, min(1.0, (frac - pos * 0.6) / 0.4))
                if closing:
                    v = 1.0 - v
            lvls.append(v)
        slides.append(ctx.mk_gray(f"{name}{s + 1}", lvls))
    return slides


# ---------------------------------------------------------------------------
# 间隔类 (7 presets)
# ---------------------------------------------------------------------------

_INTERVAL_GAP: Final[dict[str, int]] = {"间1跑": 2, "间2跑": 3, "间3跑": 4, "间4跑": 5}


@register_slide_effect(*_INTERVAL_GAP.keys(), "间隔追逐", "间隔渐开", "间隔渐关", category="间隔类")
def _gen_intervals(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name in _INTERVAL_GAP:
        step = _INTERVAL_GAP[name]
        return [ctx.mk(f"{name}{p + 1}", fids[p::step]) for p in range(step)]
    if name == "间隔追逐":
        return [ctx.mk(f"间隔追{i + 1}", fids[i % 2 :: 2]) for i in range(n)]
    accum_close = name == "间隔渐关"
    order = fids[0::2] + fids[1::2]
    if accum_close:
        return [ctx.mk(f"间关{i + 1}", order[i:], trans_mode=TRANS_FADE) for i in range(len(order))]
    return [ctx.mk(f"间开{i + 1}", order[: i + 1], trans_mode=TRANS_FADE) for i in range(len(order))]


# ---------------------------------------------------------------------------
# 开合类 (10 presets)
# ---------------------------------------------------------------------------


@register_slide_effect(
    "正开",
    "反开",
    "边开",
    "中开",
    "正关",
    "反关",
    "边关",
    "中关",
    "开合循环",
    "对开对关",
    category="开合类",
)
def _gen_open_close(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name in {"开合循环", "对开对关"}:
        mode = TRANS_WIPE_OUT if name == "对开对关" else TRANS_SEQ_ON
        return [
            ctx.mk("全开", fids, trans_mode=mode),
            ctx.mk("全关", (), trans_mode=TRANS_WIPE_IN if name == "对开对关" else mode),
        ]
    close = name.endswith("关")
    mode_map = {
        "正开": TRANS_WIPE_LR,
        "正关": TRANS_WIPE_LR,
        "反开": TRANS_WIPE_RL,
        "反关": TRANS_WIPE_RL,
        "边开": TRANS_WIPE_IN,
        "边关": TRANS_WIPE_IN,
        "中开": TRANS_WIPE_OUT,
        "中关": TRANS_WIPE_OUT,
    }
    tm = mode_map.get(name, TRANS_WIPE_LR)
    half = max(1, (n + 1) // 2)
    slides: list[MatrixSlide] = []
    for k in range(half + 1):
        frac = k / half
        count = round(n * (1.0 - frac if close else frac))
        if "反" in name:
            on = fids[max(0, n - count) :]
        elif "中" in name:
            lo = max(0, (n - count) // 2)
            on = fids[lo : lo + count]
        elif "边" in name:
            side = count // 2
            on = fids[:side] + (fids[n - side :] if side > 0 else [])
        else:
            on = fids[:count]
        slides.append(ctx.mk(f"{name}{k + 1}", on, trans_mode=tm))
    return slides


# ---------------------------------------------------------------------------
# 特殊类 (15 presets) & 空间编组 (10 presets)
# ---------------------------------------------------------------------------

_ROTATE_GROUPS: Final[dict[str, int]] = {"三组轮换": 3, "四组轮换": 4, "五组轮换": 5, "六组轮换": 6}


@register_slide_effect(*_ROTATE_GROUPS.keys(), "全开全关", "奇偶交替", "奇偶追逐", "三组追逐", category="特殊类")
def _gen_groups_special(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name == "全开全关":
        return [ctx.mk("全开", fids), ctx.mk("全关", ())]
    if name in {"奇偶交替", "奇偶追逐"}:
        steps = 2 if name == "奇偶交替" else min(6, max(2, n))
        return [ctx.mk(f"奇偶{i + 1}", fids[i % 2 :: 2]) for i in range(steps)]
    if name == "三组追逐":
        return [ctx.mk(f"三追{i + 1}", fids[i % 3 :: 3]) for i in range(min(9, max(3, n)))]
    k = _ROTATE_GROUPS[name]
    return [ctx.mk(f"第{g + 1}组", fids[g::k]) for g in range(k)]


@register_slide_effect("随机闪烁", "随机闪烁2", "随机单点", "随机双点", "全闪", "慢闪", "节奏闪", category="特殊类")
def _gen_flash_special(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    if name in {"全闪", "慢闪", "节奏闪"}:
        h = ctx.hold * (2.5 if name == "慢闪" else (0.35 if name == "节奏闪" else 0.5))
        t = 0.02 if name != "慢闪" else ctx.trans
        if name == "节奏闪":
            return [
                ctx.mk("强拍", fids, hold=h * 1.4, trans=t),
                ctx.mk("休", (), hold=h * 0.6, trans=t),
                ctx.mk("半拍", fids[::2], hold=h, trans=t),
                ctx.mk("休", (), hold=h, trans=t),
            ]
        return [ctx.mk("闪亮", fids, hold=h, trans=t), ctx.mk("闪灭", (), hold=h, trans=t)]
    seed = sum(ord(ch) for ch in name)
    k_pts = 1 if name == "随机单点" else (2 if name == "随机双点" else max(1, round(n * 0.4)))
    slides: list[MatrixSlide] = []
    for step in range(8):
        ranked = sorted(range(n), key=lambda i: det_score(seed + step * 31, i), reverse=True)
        slides.append(ctx.mk(f"{name}{step + 1}", [fids[i] for i in ranked[: min(k_pts, n)]], trans=0.05))
    return slides


@register_slide_effect(
    "前后交替",
    "前后追逐",
    "三段轮流",
    "四段轮流",
    "三段追逐",
    "四段追逐",
    "前后渐开",
    "分段闪烁",
    "分段渐亮",
    "分段渐灭",
    category="空间编组",
)
def _gen_spatial_groups(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    segs = 2 if "前后" in name else (3 if "三段" in name else (4 if "四段" in name else 3))
    buckets: list[list[str]] = [[] for _ in range(segs)]
    for i, fid in enumerate(fids):
        buckets[min(segs - 1, (i * segs) // max(1, n))].append(fid)
    if name in {"前后渐开", "分段渐亮"}:
        acc: list[str] = []
        slides: list[MatrixSlide] = []
        for b_idx, blk in enumerate(buckets):
            acc = acc + blk
            slides.append(ctx.mk(f"{name}{b_idx + 1}", acc, trans_mode=TRANS_FADE))
        return slides
    if name == "分段渐灭":
        slides = [ctx.mk("全亮", fids, trans_mode=TRANS_FADE)]
        for b_idx in range(segs):
            rem = [fid for k, blk in enumerate(buckets) if k > b_idx for fid in blk]
            slides.append(ctx.mk(f"渐灭{b_idx + 1}", rem, trans_mode=TRANS_FADE))
        return slides
    return [ctx.mk(f"段{i + 1}", blk) for i, blk in enumerate(buckets) if blk]


# ---------------------------------------------------------------------------
# 高级序列 (remaining 40 geometric/spatial/organic non-r189 presets)
# ---------------------------------------------------------------------------

_ADVANCED_NON_R189: Final[tuple[str, ...]] = (
    "螺旋跑",
    "对角跑",
    "Z字跑",
    "棋盘闪",
    "十字展开",
    "菱形展开",
    "百叶窗",
    "像素雨",
    "涟漪扩散",
    "心跳脉冲",
    "呼吸渐变",
    "随机填充",
    "蛇形跑",
    "双螺旋",
    "星形展开",
    "螺旋反",
    "螺旋宽",
    "对角反",
    "Z字反",
    "螺旋开合",
    "涟漪反",
    "涟漪全",
    "双心跳",
    "呼吸慢",
    "呼吸快",
    "随机呼吸",
    "棋盘追逐",
    "棋盘渐开",
    "棋盘波浪",
    "棋盘闪2",
    "星形收缩",
    "星形闪",
    "双星展开",
    "蛇形双",
    "蛇形宽",
    "双螺旋反",
    "双螺旋宽",
    "随机填充2",
    "随机清除",
    "随机爆炸",
)


@register_slide_effect(*_ADVANCED_NON_R189, category="高级序列")
def _gen_advanced_legacy(ctx: SlideGenContext, name: str) -> list[MatrixSlide]:
    fids = ctx.fids
    n = len(fids)
    _rows, cols, pts = grid_points(n)
    steps = max(6, min(12, n))
    seed = sum((idx + 1) * ord(c) for idx, c in enumerate(name))

    if "棋盘" in name:
        p0 = [fids[i] for i in range(n) if (pts[i][2] + pts[i][3]) % 2 == 0]
        p1 = [fids[i] for i in range(n) if (pts[i][2] + pts[i][3]) % 2 == 1]
        if name == "棋盘渐开":
            return [ctx.mk("棋偶", p0, trans_mode=TRANS_FADE), ctx.mk("全格", fids, trans_mode=TRANS_FADE)]
        if name == "棋盘波浪":
            return [
                ctx.mk_gray(f"棋波{s + 1}", [0.5 + 0.5 * math.sin(s * 0.9 + (pts[i][2] + pts[i][3])) for i in range(n)])
                for s in range(6)
            ]
        return [ctx.mk("黑格", p0), ctx.mk("白格", p1)]

    if "呼吸" in name or "心跳" in name:
        mult = 2.0 if name == "呼吸慢" else (0.5 if name == "呼吸快" else 1.0)
        beats = (1.0, 0.25, 0.85, 0.1) if "心跳" in name else (0.15, 0.5, 0.9, 1.0, 0.6, 0.2)
        return [
            ctx.mk_gray(
                f"{name}{s + 1}",
                [lvl * (0.4 + 0.6 * det_score(seed + s, i) if name == "随机呼吸" else 1.0) for i in range(n)],
                hold_ratio=mult * 0.6,
                trans_ratio=mult,
            )
            for s, lvl in enumerate(beats)
        ]

    if "随机填充" in name or name in {"随机清除", "随机爆炸"}:
        order = sorted(range(n), key=lambda i: det_score(seed, i))
        if name == "随机清除":
            return [ctx.mk(f"清{s + 1}", [fids[i] for i in order[s:]]) for s in range(n + 1)]
        if name == "随机爆炸":
            c_idx = sorted(range(n), key=lambda i: math.hypot(pts[i][0], pts[i][1]))
            return [ctx.mk(f"爆{s + 1}", [fids[i] for i in c_idx[: max(1, round((s + 1) * n / 5))]]) for s in range(5)]
        return [ctx.mk(f"填{s + 1}", [fids[i] for i in order[: s + 1]]) for s in range(n)]

    slides: list[MatrixSlide] = []
    for step in range(steps):
        ph = step / max(1, steps)
        scores: list[float] = []
        for _i, (x, y, r, c) in enumerate(pts):
            rad = math.hypot(x, y)
            ang = (math.atan2(y, x) / math.tau) % 1.0
            if "螺旋" in name:
                arms = 2.0 if "双螺旋" in name else 1.0
                direction = -1.0 if "反" in name else 1.0
                val = 0.5 + 0.5 * math.cos(math.tau * ((ang * arms + rad * 0.6 - direction * ph) % 1.0))
                if name == "螺旋开合":
                    val *= math.sin(ph * math.pi)
            elif "对角" in name:
                u = (x + y + 2.0) / 4.0
                tgt = 1.0 - ph if "反" in name else ph
                val = 1.0 - min(1.0, abs(u - tgt) * 3.0)
            elif "Z字" in name:
                z_order = r * cols + (c if r % 2 == 0 else cols - 1 - c)
                u = z_order / max(1, n - 1)
                tgt = 1.0 - ph if "反" in name else ph
                val = 1.0 - min(1.0, abs(u - tgt) * 3.5)
            elif name == "十字展开":
                val = max(0.0, 1.0 - min(abs(x), abs(y)) / max(0.15, ph + 0.15))
            elif name == "菱形展开":
                val = 1.0 - min(1.0, abs((abs(x) + abs(y)) * 0.5 - ph) * 3.0)
            elif name == "百叶窗":
                val = 1.0 if (r + step) % 2 == 0 else 0.0
            elif name == "像素雨":
                col_phase = (det_score(seed, c) + ph) % 1.0
                val = 1.0 - min(1.0, abs((y + 1.0) * 0.5 - col_phase) * 3.0)
            elif "涟漪" in name:
                tgt = 1.0 - ph if "反" in name else ph
                val = 1.0 - min(1.0, abs(rad / 1.42 - tgt) * 3.0)
            elif "星形" in name or "双星" in name:
                petals = 5.0
                star_r = 0.45 + 0.35 * math.cos(petals * ang * math.tau + ph * math.tau)
                tgt = (1.0 - ph) * 1.1 if "收缩" in name else ph * 1.1
                val = 1.0 - min(1.0, abs(rad - star_r * max(0.2, tgt)) * 3.0)
            else:
                # 蛇形 variants
                s_idx = r * cols + (c if r % 2 == 0 else cols - 1 - c)
                dist = min(abs(s_idx - round(ph * (n - 1))), n)
                w_lim = 3.0 if "宽" in name else 1.5
                val = max(0.0, 1.0 - dist / w_lim)
            scores.append(val)
        slides.append(ctx.mk_scores(f"{name}{step + 1}", scores))
    return slides


__all__: Final[list[str]] = ["_gen_advanced_legacy"]
