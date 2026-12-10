"""Effect Browser panel package (Qt-lazy so `viewmodel` imports with zero Qt)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .viewmodel import (
    CUSTOM_CATEGORY,
    FAVORITES_CATEGORY,
    EffectBrowserViewModel,
    EffectPlaybackParams,
)

if TYPE_CHECKING:
    from .panel import EffectBrowserPanel, register_panels


def __getattr__(name: str) -> Any:
    if name in ("EffectBrowserPanel", "register_panels"):
        from .panel import EffectBrowserPanel, register_panels

        return {"EffectBrowserPanel": EffectBrowserPanel, "register_panels": register_panels}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CUSTOM_CATEGORY",
    "FAVORITES_CATEGORY",
    "EffectBrowserPanel",
    "EffectBrowserViewModel",
    "EffectPlaybackParams",
    "register_panels",
]
