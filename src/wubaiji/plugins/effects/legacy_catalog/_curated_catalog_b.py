"""Legacy curated effect preset metadata catalog (part B)."""

from __future__ import annotations

from typing import Final

from wubaiji.plugins.effects.legacy_catalog._curated_catalog_b1 import CURATED_CATALOG_B1
from wubaiji.plugins.effects.legacy_catalog._curated_catalog_b2 import CURATED_CATALOG_B2
from wubaiji.plugins.effects.legacy_catalog._curated_catalog_b3 import CURATED_CATALOG_B3
from wubaiji.plugins.effects.legacy_catalog._curated_types import CuratedEntry

CURATED_CATALOG_B: Final[tuple[CuratedEntry, ...]] = (
    *CURATED_CATALOG_B1,
    *CURATED_CATALOG_B2,
    *CURATED_CATALOG_B3,
)

__all__ = ["CURATED_CATALOG_B", "CuratedEntry"]
