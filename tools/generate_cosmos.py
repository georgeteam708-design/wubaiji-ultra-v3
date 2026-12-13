"""Author the orrery's closed night sky in local Y-up metres.

Run python -m tools.generate_cosmos. The runtime translates the dome and
its stars together, independently of the selected world.
"""

from __future__ import annotations

import argparse
import struct
from math import asin, cos, exp, pi, sin, sqrt, tau
from pathlib import Path

from tools.cosmos_dust import StarAtlas
from tools.generate_worlds import RGB, Coat, Surface, V, World, Y, add, cross, direction, linear, mul, tint, unit

BASE = Path(__file__).resolve().parents[1] / "assets" / "worlds" / "orbit"
# Portrait views pull the overview camera beyond 200 m. Keep the floor
# above Y=0 after the runtime translates the entire assembly up by 150 m.
RADIUS = 315.0
CEILING = 360.0
NADIR = 146.0
_VELVET: Coat = ("Midnight", 0.0, 1.0, (0.005, 0.002, 0.001))
_DUST: Coat = ("Stardust", 0.0, 0.95, (0.043, 0.055, 0.078))
_ICE: Coat = ("Sirius", 0.0, 0.9, (0.36, 0.45, 0.58))
_AMBER: Coat = ("Arcturus", 0.0, 0.9, (0.57, 0.445, 0.32))


def _latitude(a: float) -> float:
    """A tilted dust lane crossing the horizon, with wider folds at its edges."""
    return -0.125 + 0.19 * sin(2 * a + 0.24) + 0.085 * cos(3 * a + 0.9) + 0.043 * sin(5 * a - 0.2)


def _gas(a: float, b: float) -> RGB:
    # Work in angular coordinates, with only integer harmonics of longitude.
    # Fade the gas towards the poles so all meridians meet at a single colour.
    x = sin(4 * a + 3 * b) + 0.58 * sin(7 * a - 8 * b + 1.5)
    wisps = sin(13 * a - 9 * b + x) + 0.51 * cos(24 * a + 22 * b + 2 * x) + 0.17 * sin(43 * a - 31 * b)
    d = b - _latitude(a) + 0.032 * x + 0.009 * wisps
    veil = exp(-((d / 0.29) ** 2))
    silk = exp(-(((d + 0.035 * sin(9 * a + x)) / 0.093) ** 2))
    dust = exp(-(((d - 0.014 * wisps) / 0.037) ** 2))
    # Keep most of the sky unlit. Narrow, partially obscured ridges catch
    # the warmer light only in a handful of distant emission regions.
    knots = sum(exp((cos(a - lon) - 1) * width) for lon, width in ((2.56, 49), (3.85, 104), (0.36, 24), (5.22, 38)))
    rim = exp(-(((d + 0.068 + 0.011 * wisps) / 0.062) ** 2)) * knots
    mist = (0.29 * veil + 0.66 * silk - 0.41 * dust) * max(0.1, 0.82 + 0.25 * x + 0.17 * wisps)
    fade = min(1.0, 2.4 * cos(b) ** 2)
    # The key light follows the camera. Leave the dark side free of baked
    # directional compensation so it stays dark throughout a full orbit.
    return (
        round(4 + fade * (4 + 90 * mist + 108 * rim)),
        round(5 + fade * (5 + 103 * mist + 57 * rim)),
        round(8 + fade * (6 + 108 * mist + 14 * rim)),
    )


def _shell_radius(y: float) -> float:
    """Intersect a unit sightline with the upper or lower half ellipsoid."""
    height = CEILING if y > 0 else NADIR
    return RADIUS / sqrt(1 + y * y * ((RADIUS / height) ** 2 - 1))


def _firmament() -> Surface:
    """Share smooth inward normals across the equator and the longitude seam."""
    shell = Surface()
    columns = 176

    def vertex(a: float, b: float) -> int:
        ray = (sin(a) * cos(b), sin(b), cos(a) * cos(b)) if abs(b) < pi / 2 else (0.0, sin(b), 0.0)
        red, green, blue = _gas(a, b)
        height = CEILING if b > 0 else NADIR
        point = mul(ray, _shell_radius(ray[1]))
        normal = unit((-ray[0], -ray[1] * (RADIUS / height) ** 2, -ray[2]))
        # Surface.face is flat shaded. Store the smooth shell once per grid
        # point in the same interleaved layout used by World.binary.
        data = struct.pack("<6f4H", *point, *normal, linear(red), linear(green), linear(blue), 65535)
        idx = len(shell.ids)
        shell.ids[data] = idx
        shell.vertices.extend(data)
        return idx

    # Concentrate angular samples near the horizon. One shared vertex per pole.
    south = vertex(0, -pi / 2)
    north = vertex(0, pi / 2)
    prev = [south] * columns
    for row in range(1, 50):
        t = (row - 25) / (25 if row <= 25 else 24)
        b = (pi / 2) * (0.49 * t + 0.51 * t**3)
        band = [vertex(tau * j / columns, b) for j in range(columns)] if row < 49 else [north] * columns
        for j in range(columns):
            if row < 49:
                shell.indices.extend((prev[j - 1], band[j - 1], band[j]))
            if row > 1:
                shell.indices.extend((prev[j - 1], band[j], prev[j]))
        prev = band
    return shell


def _star(surface: Surface, ray: V, distance: float, radius: float, color: RGB) -> None:
    """Preserve each source's angular size as its distance varies with latitude."""
    scale = _shell_radius(ray[1]) / NADIR
    center = mul(ray, distance * scale)
    radius *= scale
    east = unit(cross(Y, ray))
    north = cross(ray, east)
    front, back = add(center, mul(ray, -radius)), add(center, mul(ray, radius))
    ring = [add(center, mul(direction(tau * i / 4, east, north), radius)) for i in range(4)]
    edge = tint(color, 0.18)
    for j, p in enumerate(ring):
        surface.face((front, p, ring[j - 1]), (color, edge, edge))
        surface.face((back, ring[j - 1], p), (color, edge, edge))


def _starfield(world: World) -> None:
    rng = world.random
    dust, ice, amber = Surface(), Surface(), Surface()
    world.parts["Stars / field"] = {_DUST: dust}
    world.parts["Stars / beacons"] = {_ICE: ice, _AMBER: amber}
    for i in range(1220):
        a = rng.uniform(0, tau)
        b = asin(rng.uniform(-1 if i < 460 else -0.65, 0.53))
        bright = i % 11 == 0
        distance = rng.uniform(105, 121) if bright and b < 0 else rng.uniform(122, 139)
        radius = rng.uniform(0.216, 0.31) if bright else rng.uniform(0.116, 0.212)
        ray = sin(a) * cos(b), sin(b), cos(a) * cos(b)
        surface = (amber if i % 5 == 0 else ice) if bright else dust
        color = rng.choice(((135, 165, 190), (211, 210, 218), (152, 187, 219), (185, 184, 197)))
        _star(surface, ray, distance, radius, color)

    # Loose associations are anchored to the gas, with independent distances.
    for _ in range(43):
        center = rng.uniform(0, tau)
        b0 = _latitude(center) + rng.gauss(0, 0.08)
        for j in range(10):
            a, b = center + rng.gauss(0, 0.067), b0 + rng.gauss(0, 0.028)
            ray = sin(a) * cos(b), sin(b), cos(a) * cos(b)
            r = rng.uniform(0.097, 0.176) if j else 0.23
            _star(dust if j else ice, ray, rng.uniform(121, 139), r, (151, 185, 208))


def build_cosmos() -> World:
    world = StarAtlas(seed=51721)
    world.parts["Firmament"] = {_VELVET: _firmament()}
    _starfield(world)
    return world


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BASE)
    args = parser.parse_args()
    payload = build_cosmos().binary()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "sky.glb").write_bytes(payload)


if __name__ == "__main__":
    main()
