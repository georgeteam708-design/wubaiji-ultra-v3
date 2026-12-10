"""Programmer panel package (Qt-lazy so `viewmodel` imports with zero Qt)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .viewmodel import (
    ChannelGroupState,
    CueEntry,
    EnvelopeBinding,
    FanTopology,
    JoystickAxisBinding,
    ProgrammerViewModel,
    compute_fan_phases,
    evaluate_fan_values,
)

if TYPE_CHECKING:
    from .panel import ProgrammerPanel, register_panels


def __getattr__(name: str) -> Any:
    if name in ("ProgrammerPanel", "register_panels"):
        from .panel import ProgrammerPanel, register_panels

        return {"ProgrammerPanel": ProgrammerPanel, "register_panels": register_panels}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ChannelGroupState",
    "CueEntry",
    "EnvelopeBinding",
    "FanTopology",
    "JoystickAxisBinding",
    "ProgrammerPanel",
    "ProgrammerViewModel",
    "compute_fan_phases",
    "evaluate_fan_values",
    "register_panels",
]
