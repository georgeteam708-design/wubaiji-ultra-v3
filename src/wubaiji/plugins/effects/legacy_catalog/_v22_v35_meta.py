"""Exact metadata specs for v22-v35 legacy effect presets (non-curated family batches)."""

from __future__ import annotations

from wubaiji.plugins.effects.legacy_catalog._base import EffectPreset
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta_p1 import LEGACY_218_PRESETS_P1
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta_p2 import LEGACY_218_PRESETS_P2
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta_p3 import LEGACY_218_PRESETS_P3
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta_p4 import LEGACY_218_PRESETS_P4
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta_p5 import LEGACY_218_PRESETS_P5

LEGACY_218_PRESETS: dict[str, EffectPreset] = {
    **LEGACY_218_PRESETS_P1,
    **LEGACY_218_PRESETS_P2,
    **LEGACY_218_PRESETS_P3,
    **LEGACY_218_PRESETS_P4,
    **LEGACY_218_PRESETS_P5,
}

__all__ = ["LEGACY_218_PRESETS"]
