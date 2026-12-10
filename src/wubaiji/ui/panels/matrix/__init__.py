"""Matrix Slideshow & Pixel Engine panel package."""

from __future__ import annotations

from wubaiji.plugins.matrix import (
    PIXEL_MODES,
    SLIDE_ALL_PRESET_NAMES,
    SLIDE_PLAY_MODES,
    SLIDE_PRESET_FAMILIES,
    SLIDE_SUPPORTED_CHANNELS,
    SLIDE_TRANSITION_MODES,
    MatrixSlide,
)

from .panel import MatrixSlideshowPanel, register_panels
from .viewmodel import (
    MatrixCell,
    MatrixSlideshowViewModel,
    MatrixSlideStep,
    MatrixSourceMode,
    MediaInputConfig,
    MediaInputKind,
    PixelModeParams,
    evaluate_transition,
    register_slide_family,
)

__all__ = [
    "PIXEL_MODES",
    "SLIDE_ALL_PRESET_NAMES",
    "SLIDE_PLAY_MODES",
    "SLIDE_PRESET_FAMILIES",
    "SLIDE_SUPPORTED_CHANNELS",
    "SLIDE_TRANSITION_MODES",
    "MatrixCell",
    "MatrixSlide",
    "MatrixSlideStep",
    "MatrixSlideshowPanel",
    "MatrixSlideshowViewModel",
    "MatrixSourceMode",
    "MediaInputConfig",
    "MediaInputKind",
    "PixelModeParams",
    "evaluate_transition",
    "register_panels",
    "register_slide_family",
]
