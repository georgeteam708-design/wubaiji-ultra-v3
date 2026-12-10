"""Decorator-registered dispatch table and context for all 427 matrix slide presets."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from wubaiji.plugins.effects.ordering import WING_DIRECTION_LOW_TO_HIGH, build_wing_block_units
from wubaiji.plugins.matrix.shaper_lut import GRAY_MAX, normalize_wing_direction, state_level
from wubaiji.plugins.matrix.slide_models import (
    TRANS_CUT,
    TRANS_FADE,
    MatrixSlide,
    normalize_sequence_options,
)

SlideEffectHandler = Callable[["SlideGenContext", str], list[MatrixSlide]]

SLIDE_EFFECT_REGISTRY: dict[str, SlideEffectHandler] = {}
SLIDE_EFFECT_CATEGORIES: dict[str, str] = {}


def register_slide_effect(
    *names: str,
    category: str = "",
) -> Callable[[SlideEffectHandler], SlideEffectHandler]:
    """Register one or more slide preset IDs onto a handler without if/elif waterfalls."""

    def _decorator(fn: SlideEffectHandler) -> SlideEffectHandler:
        for name in names:
            SLIDE_EFFECT_REGISTRY[name] = fn
            if category:
                SLIDE_EFFECT_CATEGORIES[name] = category
        return fn

    return _decorator


def ring_score(value: float, center: float, width: float) -> float:
    return 1.0 - min(1.0, abs(value - center) / max(0.001, width))


def det_score(seed: int, a: int, b: int = 0) -> float:
    k = (seed * 374761393 + a * 668265263 + b * 2246822519) & 0xFFFFFFFFFFFFFFFF
    k = ((k ^ (k >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    k = ((k ^ (k >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 31)) & 0xFFFFFFFFFFFFFFFF
    return (k & 0xFFFFFFFF) / 4294967296.0


def grid_points(n: int) -> tuple[int, int, list[tuple[float, float, int, int]]]:
    cols = max(1, math.ceil(math.sqrt(max(1, n))))
    rows = max(1, math.ceil(n / cols))
    pts: list[tuple[float, float, int, int]] = []
    for i in range(n):
        r = i // cols
        c = i % cols
        x = 0.0 if cols <= 1 else (c / (cols - 1)) * 2.0 - 1.0
        y = 0.0 if rows <= 1 else (r / (rows - 1)) * 2.0 - 1.0
        pts.append((x, y, r, c))
    return rows, cols, pts


def top_density_ids(fids: Sequence[str], scores: Sequence[float], density: float) -> list[str]:
    if not fids:
        return []
    d = max(0.02, min(1.0, float(density)))
    k = max(1, min(len(fids), round(len(fids) * d)))
    ranked = sorted(range(len(fids)), key=lambda i: (scores[i], -i), reverse=True)
    return [fids[i] for i in ranked[:k] if scores[i] > -999999.0]


@dataclass
class SlideGenContext:
    """Shared normalized evaluation context passed to registered slide preset handlers."""

    fixture_ids: list[str]
    fids: list[str]
    logic_groups: dict[str, list[str]]
    hold: float = 0.5
    trans: float = 0.2
    density: float = 0.35
    wings: int = 1
    block_size: int = 1
    wing_direction: str = WING_DIRECTION_LOW_TO_HIGH
    sequence_options: dict[str, Any] = field(default_factory=normalize_sequence_options)

    @property
    def n(self) -> int:
        return len(self.fids)

    @property
    def units(self) -> list[list[str]]:
        return build_wing_block_units(
            self.fixture_ids,
            wings=max(1, int(self.wings)),
            block_size=max(1, int(self.block_size)),
            direction=normalize_wing_direction(self.wing_direction),
        )

    def expand_ids(self, on_ids: Sequence[str]) -> list[str]:
        expanded: list[str] = []
        seen: set[str] = set()
        for oid in on_ids:
            for physical_id in self.logic_groups.get(oid, [oid]):
                if physical_id not in seen:
                    expanded.append(physical_id)
                    seen.add(physical_id)
        return expanded

    def mk(
        self,
        name: str,
        on_ids: Sequence[str] | float | None = None,
        hold: float | None = None,
        trans: float | None = None,
        trans_mode: str = TRANS_CUT,
    ) -> MatrixSlide:
        h = self.hold if hold is None else float(hold)
        t = self.trans if trans is None else float(trans)
        if on_ids is None:
            resolved_on: list[str] = []
        elif isinstance(on_ids, (int, float)):
            h = float(on_ids)
            resolved_on = list(self.fixture_ids)
        else:
            resolved_on = self.expand_ids(on_ids)
        on_set = set(resolved_on)
        return MatrixSlide(
            name=name,
            states={fid: (fid in on_set) for fid in self.fixture_ids},
            hold_time=h,
            transition_time=t,
            transition_mode=trans_mode,
        )

    def mk_gray(
        self,
        name: str,
        levels: Sequence[float],
        *,
        units: Sequence[Sequence[str]] | None = None,
        hold_ratio: float = 1.0,
        trans_ratio: float = 1.0,
        trans_mode: str = TRANS_FADE,
    ) -> MatrixSlide:
        slide = self.mk(
            name,
            (),
            hold=self.hold * hold_ratio,
            trans=self.trans * trans_ratio,
            trans_mode=trans_mode,
        )
        u_list = units if units is not None else [[fid] for fid in self.fids]
        for unit, lvl in zip(u_list, levels, strict=False):
            gray = max(0, min(GRAY_MAX, round(GRAY_MAX * max(0.0, min(1.0, float(lvl))))))
            for fid in self.expand_ids(list(unit)):
                slide.states[fid] = gray
        return slide

    def mk_scores(
        self,
        name: str,
        scores: Sequence[float],
        *,
        hold: float | None = None,
        trans: float | None = None,
        trans_mode: str = TRANS_FADE,
    ) -> MatrixSlide:
        ids = top_density_ids(self.fids, scores, self.density)
        return self.mk(name, ids, hold=hold, trans=trans, trans_mode=trans_mode)

    def steps_frame_count(self, minimum: int = 6, maximum: int = 12) -> int:
        return max(minimum, min(maximum, self.n))


def gray_level_of(value: Any) -> int:
    return state_level(value)


__all__: Final[list[str]] = [
    "SLIDE_EFFECT_CATEGORIES",
    "SLIDE_EFFECT_REGISTRY",
    "SlideEffectHandler",
    "SlideGenContext",
    "det_score",
    "gray_level_of",
    "grid_points",
    "register_slide_effect",
    "ring_score",
    "top_density_ids",
]
