"""Live Console Dispatch panel package (Qt-lazy so `viewmodel` imports with zero Qt)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .viewmodel import (
    CHASE_DIRECTIONS,
    CORNER_KEYS,
    CORNER_LABELS,
    TRIGGER_MODES,
    ChaseRunnerState,
    DispatchSceneItem,
    DispatchViewModel,
    EffectStateProjection,
    EffectStateProjectionRow,
    bilinear_corner_weights,
    blend_scene_corners,
)

if TYPE_CHECKING:
    from .panel import DispatchPanel, register_panels
    from .scene_blend_pad import SceneLookBlendPad
    from .scene_grid import SCENE_MIME_TYPE


def __getattr__(name: str) -> Any:
    if name in ("DispatchPanel", "register_panels"):
        from .panel import DispatchPanel, register_panels

        return {"DispatchPanel": DispatchPanel, "register_panels": register_panels}[name]
    if name == "SceneLookBlendPad":
        from .scene_blend_pad import SceneLookBlendPad

        return SceneLookBlendPad
    if name == "SCENE_MIME_TYPE":
        from .scene_grid import SCENE_MIME_TYPE

        return SCENE_MIME_TYPE
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CHASE_DIRECTIONS",
    "CORNER_KEYS",
    "CORNER_LABELS",
    "SCENE_MIME_TYPE",
    "TRIGGER_MODES",
    "ChaseRunnerState",
    "DispatchPanel",
    "DispatchSceneItem",
    "DispatchViewModel",
    "EffectStateProjection",
    "EffectStateProjectionRow",
    "SceneLookBlendPad",
    "bilinear_corner_weights",
    "blend_scene_corners",
    "register_panels",
]
