"""Pure headless Matrix Slide step family generators & 11 spatial transition kernels (ZERO Qt)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

SlideStepGenerator = Callable[[int, float, int], list[float]]
SLIDE_FAMILY_GENERATORS: dict[str, SlideStepGenerator] = {}


def register_slide_family(family_name: str) -> Callable[[SlideStepGenerator], SlideStepGenerator]:
    def _wrap(fn: SlideStepGenerator) -> SlideStepGenerator:
        SLIDE_FAMILY_GENERATORS[family_name] = fn
        return fn

    return _wrap


@register_slide_family("BUILTIN_PRESETS")
def generate_builtin_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    pos = phase * n
    width = max(1.0, n * 0.25)
    mode = variant % 4
    out: list[float] = []
    for i in range(n):
        if mode == 0:
            out.append(1.0 if abs(i - (pos % n)) <= width * 0.5 else 0.0)
        elif mode == 1:
            out.append(1.0 if ((i + int(phase * 4)) % 2 == 0) else 0.0)
        elif mode == 2:
            dist = abs(i - 0.5 * (n - 1)) / max(1.0, 0.5 * n)
            out.append(1.0 if dist <= phase else 0.0)
        else:
            out.append(0.5 + 0.5 * math.sin(2.0 * math.pi * (i / max(1, n) - phase)))
    return out


@register_slide_family("SPACE_PPT_PRESETS")
def _gen_space_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    freq = 1.0 + (variant % 5)
    return [
        max(0.0, min(1.0, 0.5 + 0.5 * math.cos(2.0 * math.pi * (freq * (i / max(1, n)) - phase)))) for i in range(n)
    ]


@register_slide_family("SYMMETRIC_SPACE_PRESETS")
def _gen_symmetric_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    out: list[float] = []
    for i in range(n):
        sym = abs((2.0 * i / max(1, n - 1)) - 1.0)
        v = 0.5 + 0.5 * math.sin(2.0 * math.pi * (sym * (1.0 + variant % 3) - phase))
        out.append(1.0 if v >= 0.45 else 0.0)
    return out


@register_slide_family("PARTICLE_PPT_PRESETS")
def _gen_particle_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    p_count = max(1, 2 + (variant % 4))
    out = [0.0] * n
    for p in range(p_count):
        center = ((phase * (1.0 + 0.3 * p) + p / p_count) % 1.0) * max(1, n - 1)
        for i in range(n):
            d = abs(i - center)
            if d < 2.0:
                out[i] = max(out[i], 1.0 - 0.5 * d)
    return out


@register_slide_family("ASYMMETRIC_PPT_PRESETS")
def _gen_asym_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    shift = (variant % 7) / 7.0
    return [1.0 if ((i / max(1, n) + phase + shift) % 1.0) < 0.35 else 0.0 for i in range(n)]


@register_slide_family("LATTICE_MORPH_PRESETS")
def _gen_lattice_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    cols = max(1, round(math.sqrt(n)))
    stride = 1 + variant % 2
    return [
        max(
            0.0,
            min(
                1.0,
                0.5 + 0.5 * math.sin(2.0 * math.pi * (((i % cols) + (i // cols) * stride) / max(1, cols) - phase)),
            ),
        )
        for i in range(n)
    ]


@register_slide_family("RHYTHM_SEQUENCE_PRESETS")
def _gen_rhythm_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    beats = 2 + (variant % 4)
    active_group = int(phase * beats) % beats
    return [1.0 if (i % beats) == active_group else 0.15 for i in range(n)]


@register_slide_family("SHAPE_SEQUENCE_PRESETS")
def _gen_shape_slide(n: int, phase: float, variant: int) -> list[float]:
    if n <= 0:
        return []
    radius = 0.2 + 0.7 * (0.5 + 0.5 * math.sin(2.0 * math.pi * phase + variant))
    return [1.0 if abs((i / max(1, n - 1)) - 0.5) * 2.0 <= radius else 0.0 for i in range(n)]


@register_slide_family("EXTENDED_PPT_PRESETS")
def _gen_extended_slide(n: int, phase: float, variant: int) -> list[float]:
    return generate_builtin_slide(n, phase, variant + 1)


def evaluate_transition(
    a: Sequence[float],
    b: Sequence[float],
    t: float,
    mode: str,
    coords: Sequence[tuple[float, float]],
) -> list[float]:
    """Evaluate any of the 11 Matrix Slide transitions between frames `a` and `b`."""
    n = min(len(a), len(b))
    u = max(0.0, min(1.0, float(t)))
    if n == 0:
        return []
    if mode == "cut":
        return list(b[:n] if u >= 1.0 else a[:n])
    if mode == "fade":
        return [a[i] + (b[i] - a[i]) * u for i in range(n)]
    if mode in ("seq_on", "seq_off", "seq_both"):
        out: list[float] = []
        for i in range(n):
            thresh = (i + 0.5) / n
            if mode == "seq_on":
                out.append(b[i] if u >= thresh else max(a[i], b[i] * max(0.0, 1.0 - abs(u - thresh) * n)))
            elif mode == "seq_off":
                out.append(b[i] if u >= thresh else a[i])
            else:
                out.append((a[i] * (1.0 - 2.0 * u)) if u < 0.5 else (b[i] if (u - 0.5) * 2.0 >= thresh else 0.0))
        return out
    out_wipe: list[float] = []
    for i in range(n):
        gx, gy = coords[i] if i < len(coords) else (i / max(1, n - 1), 0.5)
        metric_map = {
            "wipe_lr": gx,
            "wipe_rl": 1.0 - gx,
            "wipe_tb": gy,
            "wipe_bt": 1.0 - gy,
            "wipe_out": math.hypot(gx - 0.5, gy - 0.5) / 0.7072,
            "wipe_in": 1.0 - math.hypot(gx - 0.5, gy - 0.5) / 0.7072,
        }
        pos = metric_map.get(mode, gx)
        out_wipe.append(b[i] if u >= pos else a[i])
    return out_wipe


__all__ = [
    "SLIDE_FAMILY_GENERATORS",
    "SlideStepGenerator",
    "evaluate_transition",
    "generate_builtin_slide",
    "register_slide_family",
]
