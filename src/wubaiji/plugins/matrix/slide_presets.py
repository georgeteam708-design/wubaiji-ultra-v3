"""Unified BuiltinSequenceGenerator backed by decorator-registered SLIDE_EFFECT_REGISTRY."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.plugins.effects.ordering import WING_DIRECTION_LOW_TO_HIGH, build_wing_block_units
from wubaiji.plugins.matrix import (
    slide_families_core as _slide_families_core,
)
from wubaiji.plugins.matrix import (
    slide_families_ext as _slide_families_ext,
)
from wubaiji.plugins.matrix.shaper_lut import normalize_wing_direction, remap_slides
from wubaiji.plugins.matrix.slide_models import (
    ALL_PRESET_NAMES,
    BUILTIN_PRESETS,
    BUILTIN_SEQUENCES,
    MatrixSlide,
    normalize_sequence_options,
)
from wubaiji.plugins.matrix.slide_registry import (
    SLIDE_EFFECT_CATEGORIES,
    SLIDE_EFFECT_REGISTRY,
    SlideGenContext,
    register_slide_effect,
)

# Force package module registration side-effects cleanly.
_LOADED_FAMILIES: Final[tuple[Any, ...]] = (_slide_families_core, _slide_families_ext)


@dataclass
class _RowWrapper:
    rows: int
    cols: int
    states: list[list[int | bool]]
    grayscale: bool = True


class BuiltinSequenceGenerator:
    """Zero-Qt sequence generator with O(1) dictionary dispatch across all 427 slide presets."""

    @staticmethod
    def available_presets() -> tuple[str, ...]:
        return ALL_PRESET_NAMES

    @staticmethod
    def _remap_ids(
        fixture_ids: Sequence[str],
        *,
        wings: int = 1,
        block_size: int = 1,
        wing_direction: str = WING_DIRECTION_LOW_TO_HIGH,
    ) -> list[str]:
        ids = [str(fid) for fid in fixture_ids]
        if not ids:
            return ids
        units = build_wing_block_units(
            ids,
            wings=max(1, wings),
            block_size=max(1, block_size),
            direction=normalize_wing_direction(wing_direction),
        )
        if not units:
            return ids
        pos_map = {fid: idx for idx, fid in enumerate(ids)}
        remapped = list(ids)
        for unit in units:
            rep = unit[0]
            for fid in unit:
                idx = pos_map.get(fid)
                if idx is not None:
                    remapped[idx] = rep
        return remapped

    @classmethod
    def generate(
        cls,
        preset_name: str,
        fixture_ids: Sequence[str],
        hold: float = 0.5,
        trans: float = 0.2,
        *,
        wings: int = 1,
        block_size: int = 1,
        wing_direction: str = WING_DIRECTION_LOW_TO_HIGH,
        density: float = 0.35,
        sequence_options: Mapping[str, Any] | None = None,
        wing_mirror: bool = False,
        wing_reverse: bool = False,
    ) -> list[MatrixSlide]:
        ids = [str(fid) for fid in fixture_ids]
        if not ids:
            return []
        fids = cls._remap_ids(
            ids,
            wings=wings,
            block_size=block_size,
            wing_direction=wing_direction,
        )
        logic_groups: dict[str, list[str]] = {}
        for logical_id, physical_id in zip(fids, ids, strict=True):
            logic_groups.setdefault(logical_id, []).append(physical_id)

        ctx = SlideGenContext(
            fixture_ids=ids,
            fids=fids,
            logic_groups=logic_groups,
            hold=float(hold),
            trans=float(trans),
            density=float(density),
            wings=max(1, wings),
            block_size=max(1, block_size),
            wing_direction=normalize_wing_direction(wing_direction),
            sequence_options=normalize_sequence_options(sequence_options),
        )
        handler = SLIDE_EFFECT_REGISTRY.get(preset_name)
        if handler is None:
            return [ctx.mk(preset_name or "默认", fids)]
        slides = handler(ctx, preset_name)
        if wing_mirror or wing_reverse:
            return cls._apply_mirror_reverse(
                slides,
                ids,
                wings=ctx.wings,
                block_size=ctx.block_size,
                wing_direction=ctx.wing_direction,
                wing_mirror=wing_mirror,
                wing_reverse=wing_reverse,
            )
        return slides

    @staticmethod
    def _apply_mirror_reverse(
        slides: list[MatrixSlide],
        ids: list[str],
        *,
        wings: int,
        block_size: int,
        wing_direction: str,
        wing_mirror: bool,
        wing_reverse: bool,
    ) -> list[MatrixSlide]:
        out: list[MatrixSlide] = []
        for s in slides:
            row = [s.states.get(fid, 0) for fid in ids]
            mapped_rows = remap_slides(
                [_RowWrapper(rows=1, cols=len(ids), states=[row], grayscale=True)],
                len(ids),
                wings=wings,
                block_size=block_size,
                wing_mirror=wing_mirror,
                wing_reverse=wing_reverse,
                wing_direction=wing_direction,
            )
            if mapped_rows and isinstance(mapped_rows[0], list) and mapped_rows[0]:
                new_row = mapped_rows[0][0]
                cloned = s.clone()
                cloned.states = {fid: new_row[i] for i, fid in enumerate(ids)}
                out.append(cloned)
            else:
                out.append(s)
        return out


__all__: Final[list[str]] = [
    "ALL_PRESET_NAMES",
    "BUILTIN_PRESETS",
    "BUILTIN_SEQUENCES",
    "SLIDE_EFFECT_CATEGORIES",
    "SLIDE_EFFECT_REGISTRY",
    "BuiltinSequenceGenerator",
    "SlideGenContext",
    "register_slide_effect",
]
