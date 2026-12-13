"""Author a forked garden maple and its original, alpha-tested twig texture."""

from __future__ import annotations

from math import atan2, cos, pi, sin, tau
from random import Random

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import distance_transform_edt

from tools.generate_worlds import (
    ROCK,
    ZERO,
    Coat,
    Loop,
    Paint,
    V,
    World,
    Y,
    add,
    cross,
    diff,
    direction,
    mul,
    unit,
)

BARK: Coat = "Maple bark", 0.0, 0.93, ZERO
FOLIAGE: Coat = "Maple foliage", 0.0, 0.98, ZERO
WOOD: Paint = BARK, (137, 114, 91)
type Shoot = tuple[V, V]
type Image = NDArray[np.uint8]
type Point = tuple[float, float]


def _foot(w: World) -> None:
    """Seat flat-bottomed field stones and small sedge tufts directly on the terrain."""
    for x, z, size in ((0.68, 0.73, 0.25), (-0.71, 0.11, 0.16)):
        bed: Loop = []
        top: Loop = []
        for i in range(5):
            a = 2 * pi * i / 5 + x
            r = size * (0.97 + 0.12 * sin(3 * a))
            dx, dz = r * cos(a), -r * 0.74 * sin(a)
            bed.append((x + dx, 0, z + dz))
            top.append((x + dx * 0.67, size * 0.52 + dx * 0.13, z + dz * 0.61))
        stone: Paint = ROCK, (144, 141, 127)
        w.face(bed[::-1], stone)
        w.span(bed, top, stone, (0.45, 0.95), split=True)
        w.face(top, stone)
        for i in range(3):
            a = i * 2.38 + z
            base = add((x - size, 0, z - 0.13), mul(direction(a), 0.031))
            h = 0.147 + 0.054 * sin(a + x)
            knee = add(base, (0.07 * cos(a), h, -0.07 * sin(a)))
            tip = add(knee, (0.108 * cos(a), h * 0.23, -0.108 * sin(a)))
            across = mul(direction(a + pi / 2), 0.014)
            blade = [diff(base, across), add(base, across), add(knee, across), diff(knee, across)]
            reed: Paint = ROCK, (106 + i * 10, 133, 75)
            for sign in (1, -1):
                w.face(blade[::sign], reed, (0.5, 0.5, 0.97, 0.97)[::sign])
                w.face([blade[3], blade[2], tip][::sign], reed, (0.97, 0.97, 1.1)[::sign])


def _roots(w: World) -> None:
    """Taper low root ridges from inside the trunk to a flush ground contact."""
    for angle, length in ((0.18, 0.53), (1.64, 0.43), (3.29, 0.49), (4.87, 0.61)):
        along, side = direction(angle), direction(angle + pi / 2)
        inner = mul(along, 0.098)
        outer = add(mul(along, 0.30), mul(side, 0.043 * sin(angle + 1)))
        peak = add(inner, (0, length * 0.45, 0))
        ridge = add(outer, (0, length * 0.112, 0))
        end = mul(along, length)
        for sign in (1, -1):
            a = add(inner, mul(side, -0.084 * sign))
            b = add(outer, mul(side, -0.054 * sign))
            w.face([a, b, ridge][::sign], WOOD, (0.58, 0.52, 0.80)[::sign])
            w.face([a, ridge, peak][::sign], WOOD, (0.58, 0.80, 1.0)[::sign])
            w.face([b, end, ridge][::sign], WOOD, (0.52, 0.49, 0.80)[::sign])


def _trunk(w: World) -> None:
    shaft: tuple[tuple[V, float], ...] = (
        (ZERO, 0.195),
        ((0.01, 0.20, 0.01), 0.146),
        ((0.08, 0.70, -0.04), 0.112),
        ((-0.03, 1.19, 0.03), 0.096),
        ((-0.20, 1.70, 0.13), 0.081),
        ((-0.17, 2.20, 0.08), 0.065),
        ((0.09, 2.82, -0.14), 0.044),
        ((0.15, 3.52, -0.06), 0.011),
    )
    ring: Loop = []
    for i, (point, radius) in enumerate(shaft):
        above = [add(point, mul(direction(j * tau / 7), radius)) for j in range(7)]
        if not ring:
            w.face(above[::-1], WOOD)
        else:
            w.span(ring, above, WOOD, (0.64 if i == 1 else 1.0, 1.0))
        ring = above
    w.face(ring, WOOD)


def _shoot(w: World, start: V, tip: V, elbow: V | None = None) -> None:
    """Taper to a point. The open base is buried in the parent branch."""
    axis = unit(diff(tip, start))
    x = unit(cross(axis, Y))
    z = cross(axis, x)
    if elbow is not None:
        dirs = [direction(i * tau / 4, x, z) for i in range(4)]
        radius = min(0.059, 0.09 - 0.022 * start[1])
        shoulder = add(add(start, mul(diff(elbow, start), 0.42)), add(mul(x, 0.074), (0, 0.09, 0)))
        lower = [add(start, mul(d, radius)) for d in dirs]
        middle = [add(shoulder, mul(d, radius * 0.80)) for d in dirs]
        ring = [add(elbow, mul(d, radius * 0.53)) for d in dirs]
        w.span(lower, middle, WOOD, (0.80, 0.94))
        w.span(middle, ring, WOOD, (0.94, 0.97))
    else:
        ring = [add(start, mul(direction(i * tau / 3, x, z), 0.014)) for i in range(3)]
    for i in range(len(ring)):
        w.face([ring[i - 1], ring[i], tip], WOOD, (0.97, 0.97, 0.76))


def _fork(w: World, start: V, end: V, heading: float) -> list[Shoot]:
    """Grow staggered lateral twigs, leaving sightlines between the main limbs."""
    shoots = [(start, end)]
    for i, sign in enumerate((-1, 1, -1)):
        base = add(start, mul(diff(end, start), 0.12 + 0.25 * i))
        angle = heading + sign * (1.42 - 0.22 * i)
        side = mul(direction(angle), w.random.uniform(0.34, 0.54))
        tip = add(base, add(side, (0, w.random.uniform(0.11, 0.43), 0)))
        _shoot(w, base, tip)
        shoots.append((base, tip))
    return shoots


def _spray(w: World, start: V, tip: V, count: int) -> None:
    """Each leaf card has four consecutive vertices, starting at its lower left."""
    rng = w.random
    forward = unit(diff(tip, start))
    phase = rng.uniform(0, tau)
    for i in range(count):
        t = (i + 1) / count
        base = add(start, mul(diff(tip, start), t))
        heading = phase + i * 2.39996
        splay = add(direction(heading), (0, rng.uniform(-0.89, 0.62), 0))
        axis = unit(add(mul(forward, 0.47 + 0.55 * t), splay))
        across = unit(cross(axis, Y))
        roll = rng.uniform(-1.2, 1.2)
        length = rng.uniform(0.37, 0.53)
        width = mul(direction(roll, across, cross(axis, across)), length * rng.uniform(0.38, 0.52))
        end = add(base, mul(axis, length))
        # Sunlit tips stay warm. Interior foliage picks up cooler ambient light.
        light = min(1.0, 0.78 + 0.10 * (base[1] - 1.7) + rng.uniform(-0.06, 0.08))
        tint: Paint = FOLIAGE, (rng.randint(223, 255), 250, rng.randint(211, 249))
        quad = [diff(base, width), add(base, width), add(end, width), diff(end, width)]
        w.face(quad, tint, (light * 0.84, light * 0.84, light, light))


def grow_maple(w: World) -> None:
    w.part("Maple / forest floor")
    _foot(w)
    w.part("Maple / scaffold and twigs")
    _trunk(w)
    _roots(w)
    limbs: tuple[tuple[V, V, V], ...] = (
        ((0.01, 1.03, 0.01), (0.56, 1.62, 0.19), (1.32, 2.10, 0.42)),
        ((-0.05, 1.25, 0.04), (-0.69, 1.83, -0.28), (-1.18, 2.22, -0.59)),
        ((-0.14, 1.54, 0.10), (-0.41, 2.01, 0.73), (-0.48, 2.55, 1.34)),
        ((-0.18, 1.62, 0.11), (0.34, 2.09, -0.49), (0.74, 2.60, -1.19)),
        ((-0.19, 1.90, 0.11), (-0.83, 2.43, 0.23), (-1.32, 2.92, 0.38)),
        ((-0.17, 2.20, 0.08), (0.44, 2.64, 0.36), (0.94, 3.03, 0.84)),
        ((-0.10, 2.36, 0.02), (-0.46, 2.82, -0.46), (-0.83, 3.35, -0.62)),
        ((0.03, 2.68, -0.09), (0.55, 3.07, -0.36), (0.98, 3.32, -0.51)),
    )
    shoots: list[Shoot] = []
    for base, elbow, tip in limbs:
        _shoot(w, base, tip, elbow)
        shoots.extend(_fork(w, elbow, tip, atan2(-tip[2], tip[0])))
    crown = _fork(w, (0.09, 2.82, -0.14), (0.15, 3.52, -0.06), 0.94)
    leader = ((0.12, 3.22, -0.09), (-0.32, 3.51, 0.39))
    _shoot(w, *leader)
    crown.append(leader)
    w.part("Maple / sprays")
    for start, tip in shoots:
        _spray(w, start, tip, 8)
    for start, tip in crown:
        _spray(w, start, tip, 9)


def _stem(image: Image, a: Point, b: Point, radius: float) -> None:
    x, y = a
    dx, dy = b[0] - x, b[1] - y
    u = np.arange(max(0, int(min(x, b[0]) - radius)), min(512, int(max(x, b[0]) + radius + 1)))
    v = np.arange(max(0, int(min(y, b[1]) - radius)), min(512, int(max(y, b[1]) + radius + 1)))
    px, py = np.meshgrid(u, v)
    t = np.clip(((px - x) * dx + (py - y) * dy) / (dx * dx + dy * dy), 0, 1)
    mask = np.hypot(px - x - dx * t, py - y - dy * t) < radius * (1 - 0.45 * t)
    image[py[mask], px[mask]] = (112, 88, 56, 255)


def _leaf(image: Image, base: Point, angle: float, length: float, warmth: float) -> None:
    """Paint five tapering maple lobes, their veins and a finely serrated edge."""
    x, y = base
    extent = length * 1.05
    tile = np.s_[max(0, int(y - extent)) : int(y + extent + 1), max(0, int(x - extent)) : int(x + extent + 1)]
    patch = image[tile]
    v, u = np.indices(patch.shape[:2], dtype=np.float64)
    u += tile[1].start - x
    v += tile[0].start - y
    r = np.hypot(u, v) / length
    theta = (np.arctan2(v, u) - angle + pi) % tau - pi
    lobe = np.clip(np.rint(theta / 0.66), -2, 2)
    phase = theta - 0.66 * lobe
    edge = (1 - 0.18 * np.abs(lobe)) * (1 - 1.53 * np.abs(phase))
    mask = r < edge + 0.026 * np.sin(56 * theta + 0.5)
    tone = 0.72 + 0.39 * r + 0.12 * np.sin(phase * 9) + 0.21 * np.exp(-((r * phase * length / 1.4) ** 2))
    rgb = np.array([83 + 75 * warmth, 124 + 39 * warmth, 77 + 13 * warmth])
    patch[mask, :3] = np.clip(rgb * tone[mask, None], 0, 255).astype(np.uint8)
    patch[mask, 3] = 255


def leaf_texture() -> Image:
    """Bake an original 256² RGBA spray. The basal stem meets UV (0.5, 1)."""
    image = np.zeros((512, 512, 4), dtype=np.uint8)
    rng = Random(47)
    prev = (256.0, 514.0)
    leaves: list[tuple[Point, float, float, float]] = []
    for i in range(10):
        sign = (-1) ** i
        node = (256 + 17 * sin(i * 0.77), 459.0 - 40 * i)
        _stem(image, prev, node, 5.2 - 0.32 * i)
        prev = node
        reach = 103 + 72 * sin(i * pi / 9)
        dx = sign * reach
        dy = rng.uniform(-93, -42)
        _stem(image, node, (node[0] + dx, node[1] + dy), 2.9)
        for j in range(5):
            t = 0.18 + j * 0.20
            base = (node[0] + t * dx, node[1] + t * dy)
            turn = (-1) ** j * rng.uniform(0.65, 1.39) if j != 4 else 0
            angle = atan2(dy, dx) + sign * turn
            length = rng.uniform(61, 91)
            # Leave a transparent margin for bilinear sampling with a repeating sampler.
            length = min(length, base[0] - 6, base[1] - 6, 506 - base[0], 506 - base[1])
            leaves.append((base, angle, length, rng.uniform(0.03, 0.89)))
    rng.shuffle(leaves)
    for leaf in leaves:
        _leaf(image, *leaf)
    # Extend the nearest leaf colour under transparent texels to keep mip edges free of black.
    nearest = np.empty((2, *image.shape[:2]), dtype=np.int32)
    distance_transform_edt(image[:, :, 3] == 0, return_distances=False, return_indices=True, indices=nearest)
    image[:, :, :3] = image[nearest[0], nearest[1], :3]
    return image.reshape(256, 2, 256, 2, 4).mean(axis=(1, 3)).astype(np.uint8)
