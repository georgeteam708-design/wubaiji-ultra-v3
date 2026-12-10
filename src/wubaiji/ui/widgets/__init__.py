"""Shared reusable PySide6 HiDPI QPainter console widgets & commercial UI chrome primitives."""

from __future__ import annotations

from .canvas_base import PanZoomCanvasWidget, paint_canvas_bed, paint_floating_pill
from .card import ChamferCard
from .color_picker import ColorWheelWidget
from .common_chrome import (
    BadgeLabel,
    EmptyStateBanner,
    SearchFilterBar,
    SimplePanelRegistration,
    register_simple_panel,
)
from .curve_editor import BezierCurveEditorWidget
from .envelope_editor import EnvelopeEditorWidget
from .fader import RangeFaderWidget
from .joystick import XYJoystickWidget

__all__ = [
    "BadgeLabel",
    "BezierCurveEditorWidget",
    "ChamferCard",
    "ColorWheelWidget",
    "EmptyStateBanner",
    "EnvelopeEditorWidget",
    "PanZoomCanvasWidget",
    "RangeFaderWidget",
    "SearchFilterBar",
    "SimplePanelRegistration",
    "XYJoystickWidget",
    "paint_canvas_bed",
    "paint_floating_pill",
    "register_simple_panel",
]
