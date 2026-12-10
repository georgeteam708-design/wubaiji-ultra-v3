"""5-in-1 Modifier Studio panel package (Qt-lazy so `viewmodel` imports with zero Qt)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .viewmodel import (
    MODIFIER_DOMAINS,
    MODIFIER_NODE_CATALOG,
    ModifierNodeSpec,
    ModifierNodeState,
    ModifierStudioViewModel,
)

if TYPE_CHECKING:
    from .panel import ModifierStudioPanel, register_panels


def __getattr__(name: str) -> Any:
    if name in ("ModifierStudioPanel", "register_panels"):
        from .panel import ModifierStudioPanel, register_panels

        return {"ModifierStudioPanel": ModifierStudioPanel, "register_panels": register_panels}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "MODIFIER_DOMAINS",
    "MODIFIER_NODE_CATALOG",
    "ModifierNodeSpec",
    "ModifierNodeState",
    "ModifierStudioPanel",
    "ModifierStudioViewModel",
    "register_panels",
]
