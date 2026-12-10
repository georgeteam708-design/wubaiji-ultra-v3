"""Commercial-grade release packaging, hygiene verification, and SBOM tools for 雾白纪 ULTRA."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tools.release.build_release import build_release
    from tools.release.generate_sbom import generate_sbom

__all__ = ["build_release", "generate_sbom"]


def __getattr__(name: str) -> object:
    if name == "build_release":
        return importlib.import_module("tools.release.build_release").build_release
    if name == "generate_sbom":
        return importlib.import_module("tools.release.generate_sbom").generate_sbom
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
