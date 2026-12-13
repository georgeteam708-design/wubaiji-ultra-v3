"""A slender, tilted surveying limb for the custom cartographic globe."""

from __future__ import annotations

from math import radians

from tools.generate_worlds import ZERO, Paint, V, World, orbit

_BRASS: Paint = ("Survey brass", 0.44, 0.33, (0.19, 0.091, 0.023)), (237, 191, 113)
_ENAMEL: Paint = ("Survey enamel", 0.12, 0.39, (0.079, 0.21, 0.24)), (161, 233, 241)


def add_scale(w: World) -> None:
    """Mark five-degree divisions with longer ticks every fifteen and thirty degrees."""
    w.part("Survey / graduated limb")
    axis: V = (-0.24, 1.0, 0.11)
    radius = 5.655
    orbit(w, ZERO, axis, radius, 0.034, 0.027, _BRASS, n=216)
    for degrees in range(0, 360, 5):
        angle = radians(degrees)
        if degrees % 30 == 0:
            # The short outer shoes pick out the principal divisions at grazing angles.
            orbit(w, ZERO, axis, 5.813, 0.021, 0.030, _ENAMEL, angle - radians(4), radians(8), n=4)
            length, thickness, paint = 0.158, 0.056, _ENAMEL
        elif degrees % 15 == 0:
            length, thickness, paint = 0.115, 0.042, _BRASS
        else:
            length, thickness, paint = 0.067, 0.026, _BRASS
        arc = thickness / radius
        orbit(w, ZERO, axis, radius + length / 2, length, thickness, paint, angle - arc / 2, arc, n=1)
