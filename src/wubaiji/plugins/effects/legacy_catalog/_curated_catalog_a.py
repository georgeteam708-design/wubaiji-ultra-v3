"""Legacy curated effect preset metadata catalog (part A)."""

from __future__ import annotations

from typing import Final

from wubaiji.plugins.effects.legacy_catalog._curated_catalog_a1 import CURATED_CATALOG_A1
from wubaiji.plugins.effects.legacy_catalog._curated_catalog_a2 import CURATED_CATALOG_A2
from wubaiji.plugins.effects.legacy_catalog._curated_catalog_a3 import CURATED_CATALOG_A3
from wubaiji.plugins.effects.legacy_catalog._curated_types import CuratedEntry

CURATED_CATALOG_A: Final[tuple[CuratedEntry, ...]] = (
    *CURATED_CATALOG_A1,
    *CURATED_CATALOG_A2,
    *CURATED_CATALOG_A3,
)

__all__ = ["CURATED_CATALOG_A", "CuratedEntry"]
