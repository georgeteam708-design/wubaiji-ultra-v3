"""Curated legacy preset builder expanding the 545 catalog tuples via CURATED_KERNELS."""

from __future__ import annotations

from wubaiji.plugins.effects.legacy_catalog._base import EffectPreset, LegacyComputeFn
from wubaiji.plugins.effects.legacy_catalog._curated_catalog_a import CURATED_CATALOG_A
from wubaiji.plugins.effects.legacy_catalog._curated_catalog_b import CURATED_CATALOG_B
from wubaiji.plugins.effects.legacy_catalog._curated_kernels_adv import CURATED_KERNELS
from wubaiji.plugins.effects.legacy_catalog._curated_kernels_base import icon_glyph
from wubaiji.plugins.effects.legacy_catalog._curated_schemas import CURATED_SCHEMAS


def build_curated_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    """Build all 545 live curated effect presets with 100% legacy ID/category/param parity."""
    out: list[tuple[EffectPreset, LegacyComputeFn]] = []
    for pid, name, category, desc, kernel_key, variant, channels, icon, tags, schema_idx in (
        CURATED_CATALOG_A + CURATED_CATALOG_B
    ):
        kernel_factory = CURATED_KERNELS[kernel_key]
        compute_fn = kernel_factory(variant)
        preset = EffectPreset(
            id=pid,
            name=name,
            category=category,
            description=desc,
            target_channels=list(channels),
            icon=icon_glyph(icon),
            tags=list(tags),
            params=list(CURATED_SCHEMAS[schema_idx]),
        )
        out.append((preset, compute_fn))
    return out
