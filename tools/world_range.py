"""Solid, receding mountain watersheds behind the five original waterfronts.

The crest of each section is shared exactly with the authored front. A falling
backslope, broken second ridge and outer drainage catch high and reverse views.
"""

from __future__ import annotations

import itertools
from math import atan2, cos, hypot, sin
from typing import TYPE_CHECKING

if __package__:
    from .world_relief import blend, noise
else:
    from world_relief import blend, noise

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tools.generate_worlds import RGB, Coat, V, World

type Point = tuple[tuple[float, float, float], tuple[int, int, int]]
type Section = list[Point]

# Stone, summit cap and height of the next watershed relative to the local divide.
_PALETTE = {
    "tide": ((86, 59, 54), (171, 131, 104), 1.05),
    "cloud": ((65, 87, 87), (169, 179, 160), 0.90),
    "aurora": ((61, 82, 112), (216, 234, 245), 1.15),
    "forest": ((46, 67, 57), (130, 146, 127), 0.98),
    "ember": ((67, 46, 57), (155, 106, 89), 1.10),
}


def _column(crown: Point, landscape: str) -> Section:
    (x, h, z), _ = crown
    angle, radius = atan2(x, -z), hypot(x, z)
    rock, cap, gain = _PALETTE[landscape]
    # Shift the passes with distance so the mountain silhouettes never form copies.
    basin = noise(5.5 * angle, 17.4)
    offset = 19 * basin + 8 * noise(17.1 * angle, 2.06)
    broad = 1.0 - abs(noise(9.7 * angle, 0.54))
    peak = max(10.0, 0.48 * h + 16 * broad + 7 * basin + 3)
    section = [crown]
    for distance, level in (
        (8, 0.74),
        (21, 0.30),
        (34, 0.20),
        (51, 0.42),
        (77, 0.86),
        (92, 1.10),
        (116, 0.66),
        (145, 0.42),
        (176, 0.61),
        (219, 1.26),
        (253, 1.69),
        (300, 1.20),
        (344, 0.84),
        (412, 0.48),
        (500, 0.0),
    ):
        phase = angle + 0.022 * sin(angle * 13 + 0.027 * distance)
        ridge = 1.0 - abs(noise(phase * 14, distance * 0.006))
        shelf = noise(phase * 35, 0.019 * distance)
        granite = noise(phase * 84, distance * 0.073)
        offset_r = min(1, distance / 77) * offset
        r = radius + distance + offset_r
        relief = 0.74 + ridge * 0.40 + shelf * 0.11 + granite * 0.045
        y = max(1.2, peak * gain * level * relief)
        if distance <= 34:
            y = h * level * (1 + 0.12 * shelf) + 0.42 * granite
        if not level:
            y = -5
        color = blend(rock, cap, min(1.0, max(0.0, 0.10 + y / 59 + shelf * 0.21)))
        section.append(((r * sin(angle), y, -r * cos(angle)), color))
    return section


def _join(world: World, coat: Coat, left: Section, right: Section) -> None:
    surface = world.surface(coat)
    for (p, q), (a, b) in zip(itertools.pairwise(left), itertools.pairwise(right), strict=True):
        for tri in ((p, a, q), (q, a, b)):
            points, colors = zip(*tri, strict=True)
            surface.face(points, colors)


def _seal(world: World, coat: Coat, section: Section, *, east: bool) -> None:
    """Two irregular return slopes reach beneath the ocean at the ends of the massif."""
    angle = atan2(section[0][0][0], -section[0][0][2]) + (0.17 if east else -0.17)
    rim: Section = []
    for (x, _, z), color in section:
        radius = hypot(x, z) + 11.0
        rim.append(((radius * sin(angle), -6, -radius * cos(angle)), color))
    if east:
        _join(world, coat, section, rim)
    else:
        _join(world, coat, rim, section)


def watershed(world: World, crest: Sequence[tuple[V, RGB]], coat: Coat) -> None:
    original = world.name
    world.part("Outer range / watershed")

    # Filter the crest driving the isolated outer peaks across a 6–10 degree arc.
    # Preserve every original vertex at the join so the foreground stays watertight.
    def rolling(i: int) -> Section:
        (x, h, z), c = crest[i]
        local = crest[max(0, i - 8) : i + 9]
        mean = sum(p[1] for p, _ in local) / len(local)
        ground = _column(((x, mean, z), c), world.landscape)
        ground[0] = crest[i]
        for j in (1, 2):
            (px, py, pz), rgb = ground[j]
            ground[j] = ((px, py + (h - mean) * (0.96 - 0.31 * j), pz), rgb)
        return ground

    previous = rolling(0)
    _seal(world, coat, previous, east=False)
    for i in range(1, len(crest)):
        current = rolling(i)
        _join(world, coat, previous, current)
        previous = current
    _seal(world, coat, previous, east=True)
    world.part(original)
