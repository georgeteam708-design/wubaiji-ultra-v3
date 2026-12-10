"""Boat Oarsmen 2D/3D Spatial Choreography Stage panel package."""

from __future__ import annotations

from .panel import SpatialChoreographyPanel, register_panels
from .viewmodel import (
    FORMATION_GENERATORS,
    INVERSION_MODES,
    QUALITY_PRESETS,
    TRANSITION_STYLES,
    FormationKind,
    InversionMode,
    MotionRail,
    SecondOrderDynamics,
    SpatialChoreographyViewModel,
    TransitionStyle,
    apply_inversion,
    assign_anti_crossing,
    generate_formation,
)

__all__ = [
    "FORMATION_GENERATORS",
    "INVERSION_MODES",
    "QUALITY_PRESETS",
    "TRANSITION_STYLES",
    "FormationKind",
    "InversionMode",
    "MotionRail",
    "SecondOrderDynamics",
    "SpatialChoreographyPanel",
    "SpatialChoreographyViewModel",
    "TransitionStyle",
    "apply_inversion",
    "assign_anti_crossing",
    "generate_formation",
    "register_panels",
]
