"""Solid, receding mountain watersheds behind the five original waterfronts.

The crest of each section is shared exactly with the authored front. A falling
backslope, broken second ridge and outer drainage catch high and reverse views.
"""

from __future__ import annotations

import itertools
from math import atan2, cos, hypot, sin
from typing import TYPE_CHECKING

if __package__:
    from .world_relief import bedding, blend, noise
else:
    from world_relief import bedding, blend, noise

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tools.generate_worlds import RGB, Coat, V, World

type Point = tuple[tuple[float, float, float], tuple[int, int, int]]
type Section = list[Point]

# Stone, summit cap and height of the next watershed relative to the local divide.
_PALETTE = {
    "tide": ((86, 59, 54), (171, 131, 104), 1.05),
    "cloud": ((50, 83, 79), (138, 155, 160), 1.13),
    "aurora": ((61, 82, 112), (216, 234, 245), 1.15),
    "forest": ((46, 67, 57), (130, 146, 127), 0.98),
    "ember": ((67, 46, 57), (155, 106, 89), 1.10),
}


def _slope(landscape: str, angle: float, h: float, radius: int, slope: float, foot: RGB, crest: RGB) -> Section:
    """Eroded buttresses and gullies. Their divides meander progressively downhill."""
    u = radius * angle
    rock, cap, _ = _PALETTE[landscape]
    steep = landscape in ("cloud", "aurora")
    extent = min(26, 2.5 + h * (0.42 if steep else 0.68))
    shoulder = noise(u * 0.047, 1.7 * radius)
    # The end of each column stays on the authored silhouette; the front can
    # advance towards the viewer without cutting into the 75 m build disc.
    distant = radius >= 159
    # Keep the two slopes in separate annuli, even on a steep shared bearing.
    # Otherwise the outer toe can punch a contrasting patch through the front.
    summit = min(169.3, radius + h * slope) if distant else min(151.0, radius + h * slope)
    section: Section = []
    for step in (0.0, 0.08, 0.17, 0.29, 0.41, 0.54, 0.66, 0.75, 0.84, 0.91, 0.965, 1.0):
        f = step + 0.015 * sin(0.26 * u + 9 * step) if 0 < step < 1 else step
        y = -2 if not step else h * f
        run = u + (1 - f) * (7.8 * shoulder + 1.4 * sin(0.12 * u + f * 3))
        fan = 1 - abs(noise(0.086 * run, 0.032 * y))
        chute = abs(noise(0.21 * run + 0.055 * y, 0.071 * y))
        bed = bedding(0.66 * u, 0.65 * y)
        # Split a broad spur into smaller fans at its foot, then expose
        # the rock ribs where the intermittent gullies deepen.
        relief = 0.67 * fan + 0.28 * chute + 0.16 * bed
        reach = extent * (1 - f) ** 0.73 * (0.54 + relief)
        if distant:
            width = summit - 153.0
            reach = width * reach / (0.61 * width + reach)
        r = summit - reach
        if not step:
            r -= 0.7
        opening = max(0.0, 0.72 - relief)
        exposure = 0.82 + 0.19 * shoulder + 0.16 * bed + 0.21 * f - 0.49 * opening
        rock_tone = blend(rock, cap, 0.33 + 0.54 * f + 0.16 * bed)
        color = blend(blend(foot, crest, f), rock_tone, 0.52 if distant else 0.38)
        if landscape == "aurora":
            color = blend(color, (209, 230, 247), (y - 17 + bed * 6 + 8 * opening) / 22)
        elif landscape in ("cloud", "forest"):
            moss = 0.52 - f * 0.63 + 0.24 * shoulder + 0.54 * bed - 0.33 * chute
            color = blend(color, (47, 88, 53), moss)
        pigment = blend((0, 0, 0), color, min(1, exposure))
        section.append(((r * sin(angle), y, -r * cos(angle)), pigment))
    return section


def foothills(
    world: World, samples: Sequence[tuple[float, float]], radius: int, slope: float, foot: RGB, crest: RGB, coat: Coat
) -> list[Point]:
    previous: Section = []
    skyline: list[Point] = []
    for t, height in samples:
        current = _slope(world.landscape, t, max(0.4, height), radius, slope, foot, crest)
        if previous:
            _join(world, coat, previous, current)
        previous = current
        skyline.append(current[-1])
    return skyline


def _column(crown: Point, landscape: str) -> Section:
    (x, h, z), _ = crown
    angle, radius = atan2(x, -z), hypot(x, z)
    rock, cap, gain = _PALETTE[landscape]
    # Shift the passes with distance so the mountain silhouettes never form copies.
    basin = noise(5.5 * angle, 17.4)
    offset = 19 * basin + 8 * noise(17.1 * angle, 2.06)
    broad = 1.0 - abs(noise(9.7 * angle, 0.54))
    peak = max(23.0 if landscape == "cloud" else 10.0, 0.48 * h + 16 * broad + 7 * basin + 3)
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
        (210, 1.13),
        (229, 1.44),
        (253, 1.69),
        (274, 1.32),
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
        relief = 0.66 + ridge * 0.46 + shelf * 0.16 + granite * 0.075
        y = max(1.2, peak * gain * level * relief)
        if distance <= 34:
            y = h * level * (1 + 0.12 * shelf) + 0.42 * granite
        if not level:
            y = -5
        color = blend(rock, cap, 0.05 + y / 71 + shelf * 0.32 + granite * 0.14)
        section.append(((r * sin(angle), y, -r * cos(angle)), color))
    return section


def _join(world: World, coat: Coat, left: Section, right: Section) -> None:
    surface = world.surface(coat)
    for (p, q), (a, b) in zip(itertools.pairwise(left), itertools.pairwise(right), strict=True):
        for u, v, w in ((p, a, q), (q, a, b)):
            surface.face((u[0], v[0], w[0]), (u[1], v[1], w[1]))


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
