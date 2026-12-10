"""Deduplicated ParamSpec schemas for legacy curated effect presets."""

from __future__ import annotations

from wubaiji.plugins.effects.legacy_catalog._base import ParamSpec
from wubaiji.plugins.effects.legacy_catalog._curated_schemas_p1 import CURATED_SCHEMAS_P1
from wubaiji.plugins.effects.legacy_catalog._curated_schemas_p2 import CURATED_SCHEMAS_P2
from wubaiji.plugins.effects.legacy_catalog._curated_schemas_p3 import CURATED_SCHEMAS_P3

CURATED_SCHEMAS: tuple[tuple[ParamSpec, ...], ...] = (
    *CURATED_SCHEMAS_P1,
    *CURATED_SCHEMAS_P2,
    *CURATED_SCHEMAS_P3,
)

__all__ = ["CURATED_SCHEMAS"]
