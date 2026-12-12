"""Build original Y-up metre panoramas as self-contained glTF 2.0 binaries.

Offline authoring tool. No image files, third-party code, network or runtime hooks.
Run with --out assets/worlds. Named nodes remain editable in a glTF editor and
the engine merges primitives sharing the same material across all nodes.
"""

from __future__ import annotations

import argparse
import itertools
import json
import struct
from collections.abc import Sequence
from math import cos, pi, sin, sqrt, tau
from pathlib import Path
from random import Random
from typing import Any

type V = tuple[float, float, float]
type RGB = tuple[int, int, int]
type Coat = tuple[str, float, float, V]
type Paint = tuple[Coat, RGB]
type Loop = list[V]
type Profile = Sequence[tuple[float, float]]
X: V = (1, 0, 0)
Y: V = (0, 1, 0)
Z: V = (0, 0, 1)
ZERO: V = (0, 0, 0)
ROCK: Coat = ("Mineral", 0.0, 0.91, ZERO)
TILE: Coat = ("Porcelain", 0.06, 0.53, ZERO)
GILT: Coat = ("Brushed Brass", 0.61, 0.31, (0.045, 0.016, 0.002))
SILVER: Coat = ("Silver Alloy", 0.63, 0.24, (0.045, 0.07, 0.12))
SUN: Coat = ("Solstice", 0.05, 0.33, (1.0, 0.50, 0.105))
AQUA: Coat = ("Azure", 0.08, 0.24, (0.035, 0.57, 0.84))
VIOLET: Coat = ("Iris", 0.12, 0.28, (0.35, 0.155, 0.85))
GOLD: Paint = GILT, (250, 182, 69)
HONEY: Paint = SUN, (255, 228, 133)
BRONZE: Paint = GILT, (166, 88, 48)
PEARL: Paint = TILE, (248, 241, 221)
TEAL: Paint = TILE, (29, 134, 153)
LAPIS: Paint = TILE, (38, 63, 98)
MOON: Paint = SILVER, (203, 229, 251)
CYAN: Paint = AQUA, (119, 251, 255)
IRIS: Paint = VIOLET, (189, 169, 255)


def add(a: V, b: V) -> V:
    return a[0] + b[0], a[1] + b[1], a[2] + b[2]


def mul(a: V, s: float) -> V:
    return a[0] * s, a[1] * s, a[2] * s


def diff(a: V, b: V) -> V:
    return add(a, mul(b, -1))


def cross(a: V, b: V) -> V:
    x, y, z = a
    u, v, w = b
    return y * w - z * v, z * u - x * w, x * v - y * u


def unit(a: V) -> V:
    return mul(a, 1 / sqrt(sum(c * c for c in a)))


def direction(t: float, u: V = X, v: V = (0, 0, -1)) -> V:
    return add(mul(u, cos(t)), mul(v, sin(t)))


def tint(c: RGB, k: float) -> RGB:
    def channel(v: int) -> int:
        return min(255, max(0, round(v * k)))

    return channel(c[0]), channel(c[1]), channel(c[2])


def linear(i: int) -> int:
    s = i / 255
    return round(65535 * (s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4))


def aligned(data: bytes, pad: bytes = b"\0") -> bytes:
    return data + pad * (-len(data) % 4)


class Surface:
    def __init__(self) -> None:
        self.vertices = bytearray()
        self.ids: dict[bytes, int] = {}
        self.indices: list[int] = []

    def face(self, points: Sequence[V], colors: Sequence[RGB]) -> None:
        normal = unit(cross(diff(points[1], points[0]), diff(points[2], points[0])))
        local: list[int] = []
        for p, c in zip(points, colors, strict=True):
            vertex = struct.pack("<6f4H", *p, *normal, linear(c[0]), linear(c[1]), linear(c[2]), 65535)
            idx = self.ids.get(vertex)
            if idx is None:
                idx = len(self.ids)
                self.ids[vertex] = idx
                self.vertices.extend(vertex)
            local.append(idx)
        for j in range(1, len(local) - 1):
            self.indices.extend((local[0], local[j], local[j + 1]))


class World:
    def __init__(self, seed: int) -> None:
        self.random = Random(seed)
        self.parts: dict[str, dict[Coat, Surface]] = {}
        self.name = ""
        self.origin = ZERO
        self.scale = (1.0, 1.0, 1.0)

    def part(self, name: str) -> None:
        self.name = name
        self.parts.setdefault(name, {})

    def face(self, points: Sequence[V], paint: Paint, shades: Sequence[float] = ()) -> None:
        coat, rgb = paint
        group = self.parts[self.name]
        if coat not in group:
            group[coat] = Surface()
        colors = [tint(rgb, s) for s in shades] if shades else [rgb] * len(points)
        if self.scale != (1.0, 1.0, 1.0):
            x, y, z = self.origin
            a, b, d = self.scale
            points = [(x + (px - x) * a, y + (py - y) * b, z + (pz - z) * d) for px, py, pz in points]
        group[coat].face(points, colors)

    def span(self, a: Loop, b: Loop, paint: Paint, shade: tuple[float, float] = (1, 1), *, split: bool = False) -> None:
        s, t = shade
        for j in range(len(a)):
            pts = (a[j - 1], a[j], b[j], b[j - 1])
            if split:
                self.face(pts[:3], paint, (s, s, t))
                self.face((pts[0], pts[2], pts[3]), paint, (s, t, t))
            else:
                self.face(pts, paint, (s, s, t, t))

    def binary(self) -> bytes:
        chunk = bytearray()
        views: list[dict[str, int]] = []
        attrs: list[dict[str, Any]] = []
        mats: list[dict[str, Any]] = []
        coats: list[Coat] = []
        nodes: list[dict[str, Any]] = []
        meshes: list[dict[str, Any]] = []

        def view(buffer: bytes, target: int) -> int:
            record = {"buffer": 0, "byteOffset": len(chunk), "byteLength": len(buffer), "target": target}
            if target == 34962:
                record["byteStride"] = 32
            views.append(record)
            chunk.extend(aligned(buffer))
            return len(views) - 1

        for name, part in self.parts.items():
            prims: list[dict[str, Any]] = []
            for coat, surface in part.items():
                if coat not in coats:
                    coats.append(coat)
                    label, metal, rough, glow = coat
                    mats.append(
                        {
                            "name": label,
                            "pbrMetallicRoughness": {
                                "baseColorFactor": [1, 1, 1, 1],
                                "metallicFactor": metal,
                                "roughnessFactor": rough,
                            },
                            "emissiveFactor": glow,
                        }
                    )
                verts = bytes(surface.vertices)
                pos = list(struct.iter_unpack("<3f20x", verts))
                axes = list(zip(*pos, strict=True))
                base = len(attrs)
                v = {"bufferView": view(verts, 34962), "count": len(pos), "componentType": 5126, "type": "VEC3"}
                attrs.append({**v, "min": list(map(min, axes)), "max": list(map(max, axes))})
                attrs.append({**v, "byteOffset": 12})
                attrs.append({**v, "byteOffset": 24, "type": "VEC4", "normalized": True, "componentType": 5123})
                ids = surface.indices
                ib = struct.pack(f"<{len(ids)}H", *ids)
                attrs.append(
                    {"bufferView": view(ib, 34963), "count": len(ids), "componentType": 5123, "type": "SCALAR"}
                )
                prims.append(
                    {
                        "attributes": {"POSITION": base, "NORMAL": base + 1, "COLOR_0": base + 2},
                        "indices": base + 3,
                        "mode": 4,
                        "material": coats.index(coat),
                    }
                )
            nodes.append({"name": name, "mesh": len(meshes)})
            meshes.append({"name": name, "primitives": prims})
        doc = {
            "asset": {"version": "2.0", "generator": "Wubaiji World Atlas 1"},
            "scene": 0,
            "scenes": [{"nodes": list(range(len(nodes)))}],
            "nodes": nodes,
            "meshes": meshes,
            "materials": mats,
            "buffers": [{"byteLength": len(chunk)}],
            "bufferViews": views,
            "accessors": attrs,
        }
        meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
        return (
            struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(chunk), len(meta), b"JSON")
            + meta
            + struct.pack("<I4s", len(chunk), b"BIN\0")
            + bytes(chunk)
        )


def lathe(w: World, base: V, profile: Profile, paint: Paint, n: int = 8, axis: V = Y, phase: float = 0) -> None:
    """Closed turning with explicit stepped, flared or undercut profile in metres."""
    d = unit(axis)
    u = unit(cross(d, Z if abs(d[2]) < 0.9 else Y))
    v = cross(d, u)
    dirs = [direction(tau * i / n + phase, u, v) for i in range(n)]
    loops = [[add(add(base, mul(d, h)), mul(f, r)) for f in dirs] for h, r in profile]
    w.face(loops[0][::-1], paint)
    for lo, hi in itertools.pairwise(loops):
        w.span(lo, hi, paint, (0.90, 1))
    w.face(loops[-1], paint)


def rod(w: World, a: V, b: V, radius: float, paint: Paint, tip: float | None = None, n: int = 5) -> None:
    end = radius if tip is None else tip
    delta = diff(b, a)
    lathe(w, a, [(0, radius), (sqrt(sum(i * i for i in delta)), end)], paint, n, delta)


def orbit(
    w: World,
    center: V,
    normal: V,
    radius: float,
    width: float,
    depth: float,
    paint: Paint,
    start: float = 0,
    sweep: float = tau,
    n: int = 64,
    *,
    bevel: bool = False,
) -> None:
    d = unit(normal)
    u = unit(cross(d, Y if abs(d[1]) < 0.99 else Z))
    if d[2] > 0:
        u = mul(u, -1)
    v = cross(d, u)
    section = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
    if bevel:
        section = [(-1, -0.72), (-0.72, -1), (0.72, -1), (1, -0.72), (1, 0.72), (0.72, 1), (-0.72, 1), (-1, 0.72)]

    def loop(a: float) -> Loop:
        f = direction(a, u, v)
        return [add(center, add(mul(f, radius + x * width / 2), mul(d, -y * depth / 2))) for x, y in section]

    rings = [loop(start + sweep * i / n) for i in range(n)]
    if sweep == tau:
        rings.append(rings[0])
    else:
        rings.append(loop(start + sweep))
        w.face(rings[0][::-1], paint)
        w.face(rings[-1], paint)
    for a, b in itertools.pairwise(rings):
        w.span(a, b, paint)


def blade(w: World, a: V, b: V, side: V, width: float, depth: float, paint: Paint, waist: float = 0.34) -> None:
    """Ridged spindle, with an asymmetric shoulder and a sharp apex at each end."""
    axis = diff(b, a)
    front = unit(cross(axis, side))
    across = unit(cross(front, axis))
    p = add(a, mul(axis, waist))
    belt = [add(p, mul(v, k)) for v, k in ((across, width), (front, depth), (across, -width), (front, -depth))]
    for i in range(4):
        w.face([a, belt[i], belt[i - 1]], paint, (0.62, 0.95, 0.95))
        w.face([b, belt[i - 1], belt[i]], paint, (1.16, 0.95, 0.95))


def coast(
    w: World,
    polar: float,
    arc: float,
    radius: float,
    amplitude: float,
    palette: Sequence[RGB],
    steps: int,
    *,
    frozen: bool = False,
) -> None:
    """Cut a terraced littoral from radial samples, folding the ledges around the bay."""
    rng = w.random
    sections: list[Loop] = []
    for i in range(steps + 1):
        f = i / steps
        angle = polar + (f - 0.5) * arc
        edge = radius + 3 * sin(10 * angle) + 1.9 * cos(21 * angle) + rng.uniform(-1.25, 1.25)
        high = amplitude * (0.38 + 0.62 * sin(pi * f)) * (0.9 + 0.22 * cos(14 * angle) + rng.uniform(-0.21, 0.22))
        rim = 0.7 + 0.28 * cos(9 * angle)
        if not frozen and abs(angle) < 0.42:
            high *= 0.06 + 0.94 * min(1, abs(angle + 0.06) / 0.41) ** 1.75
            high = max(3.8, high)
        if frozen:
            high *= 0.7 + rng.random() * 0.63
        layers = [
            (0, -3),
            (21, -3),
            (19, high * 0.79),
            (12, high),
            (6, high * 0.9),
            (5.4, high * 0.77),
            (5.8, high * 0.37),
            (3.7, high * 0.32),
            (4, rim),
            (1.5, rim * 0.76),
        ]
        sections.append([((edge + d) * sin(angle), h, -(edge + d) * cos(angle)) for d, h in layers])
    for a, b in itertools.pairwise(sections):
        brightness = rng.uniform(0.85, 1.05)
        for j, rgb in enumerate(palette):
            c = tint(rgb, brightness)
            w.face([a[j - 1], a[j], b[j]], (ROCK, c), (0.84, 1, 0.99))
            w.face([a[j - 1], b[j], b[j - 1]], (ROCK, c), (0.84, 0.99, 0.84))
    for section, sign in ((sections[0], -1), (sections[-1], 1)):
        middle = mul(add(section[1], section[7]), 0.5)
        for i in range(len(section)):
            w.face([middle, section[i - 1], section[i]][::sign], (ROCK, palette[2]))


def beacon(w: World, x: float, z: float, h: float, detail: bool) -> None:
    base = (x, -2, z)
    r = h * 0.134
    lathe(
        w,
        base,
        [
            (0, r * 1.5),
            (0.19 * h, r * 1.2),
            (0.24 * h, r),
            (0.68 * h, 0.61 * r),
            (0.72 * h, 0.94 * r),
            (0.76 * h, 0.92 * r),
        ],
        (ROCK, (205, 122, 81)),
        8,
        phase=pi / 8,
    )
    lathe(w, base, [(0.748 * h, r), (0.78 * h, r), (0.79 * h, 0.7 * r)], GOLD)
    lathe(w, base, [(0.78 * h, 0.52 * r), (0.92 * h, 0.47 * r)], HONEY, 6)
    lathe(w, base, [(0.90 * h, r), (0.94 * h, 0.67 * r), (1.06 * h, 0.18 * r), (1.14 * h, 0.035 * r)], BRONZE)
    if detail:
        for i in range(6):
            p = add(base, mul(direction(i * tau / 6), 0.69 * r))
            rod(w, add(p, mul(Y, 0.77 * h)), add(p, mul(Y, 0.92 * h)), 0.088 * r, LAPIS, n=4)
        for side in (-1, 1):
            blade(w, (x + side * r, -1, z), (x + side * 0.8 * r, 0.72 * h, z), X, 0.31 * r, 0.62 * r, GOLD)
        lathe(w, base, [(h * 0.46, r * 0.83), (h * 0.49, r * 0.84)], GOLD)
        lathe(w, base, [(h * 0.90, r * 1.07), (h * 0.915, r * 1.06)], GOLD)
        lathe(w, base, [(h * 0.235, r * 1.075), (h * 0.263, r * 1.048)], BRONZE)
        for i in range(8):
            d = direction(i * tau / 8)
            side = cross(d, Y)
            for start, end, r1, r2 in ((0.29, 0.431, 0.892, 0.78), (0.515, 0.649, 0.707, 0.596)):
                lo = add(add(base, mul(Y, h * start)), mul(d, r * r1))
                hi = add(add(base, mul(Y, h * end)), mul(d, r * r2))
                blade(w, lo, hi, side, r * 0.085, r * 0.058, LAPIS, 0.61)
        lathe(w, base, [(h * 1.116, r * 0.073), (h * 1.167, r * 0.022)], HONEY, 6)


def solar_gate(w: World) -> None:
    c = (-9, 2, -119)
    w.origin = c
    w.scale = (0.87, 0.68, 1.0)
    w.part("Heliostat / twin archivolts")
    orbit(w, c, Z, 28, 3.8, 6, GOLD, 0, pi, 48, bevel=True)
    orbit(w, add(c, (0, 0, 3.12)), Z, 28, 0.92, 0.43, BRONZE, 0, pi, 48)
    orbit(w, add(c, (0, 0, 3.42)), Z, 28, 0.23, 0.29, HONEY, 0, pi, 48)
    orbit(w, add(c, (0, 0, -7)), Z, 24.9, 1.45, 2.4, BRONZE, 0, pi, 40)
    orbit(w, c, Z, 24.4, 0.48, 1.15, GOLD, 0, pi, 40)
    for i in range(1, 24):
        a = pi * i / 24
        d = direction(a, X, Y)
        p = add(c, mul(d, 28))
        rod(w, add(p, (0, 0, -1)), add(add(c, mul(d, 24.9)), (0, 0, -7)), 0.5, GOLD, n=4)
        if i % 2 == 0:
            projection = 4.0 if i == 12 else 2.7 if i % 4 == 0 else 1.1
            blade(w, add(p, mul(d, 0.8)), add(p, mul(d, projection + 2)), Z, 0.98, 0.65, GOLD)
            blade(
                w, add(p, add(mul(d, -1.75), (0, 0, 3.43))), add(p, add(mul(d, 1.75), (0, 0, 3.43))), Z, 0.41, 0.7, GOLD
            )
    for s in (-1, 1):
        x = c[0] + s * 27
        lathe(w, (x, -3, c[2] - 3), [(0, 9.6), (4, 9), (5, 7.6), (6, 7.5), (7, 6.8)], LAPIS, 8)
        lathe(w, (x, 3.9, c[2] - 3), [(0, 7.1), (0.51, 6.98)], GOLD, 8)
        for i in range(3):
            blade(
                w,
                (x + s * (2 + i * 2.4), 1, -116),
                (x + s * (3 + i * 2.9), 17 - i * 3, -117),
                X,
                1.5,
                3.2,
                BRONZE if i == 1 else GOLD,
            )
    w.scale = (0.68, 0.68, 1.0)
    w.part("Heliostat / suspended sundial")
    sun = add(c, (0, 13, 0))
    orbit(w, sun, Z, 7.55, 0.64, 1.12, GOLD, n=40, bevel=True)
    orbit(w, sun, Z, 5.3, 0.21, 0.55, HONEY, n=36)
    lathe(w, sun, [(-2, 0.45), (-1.38, 3.05), (0, 4.24), (1.38, 3.05), (2, 0.45)], HONEY, 24, Z)
    for i in range(16):
        a = tau * i / 16
        d = direction(a, X, Y)
        blade(w, add(sun, mul(d, 5.6)), add(sun, mul(d, 11.8 if i % 4 == 0 else 8.65)), Z, 0.57, 0.64, GOLD)
    for off in (-5, 0, 5):
        rod(w, (-9 + off, 21 if off == 0 else 20.6, -119), (-9 + off, 27, -119), 0.14, GOLD)
    blade(w, (-9, 1, -119), (-9, 7.9, -119), X, 0.89, 0.91, HONEY, 0.68)


def tide() -> World:
    w = World(1201)
    w.part("Strata / ochre headlands")
    cliff = [
        (183, 104, 83),
        (85, 56, 70),
        (124, 71, 80),
        (219, 140, 103),
        (245, 175, 101),
        (213, 121, 73),
        (133, 70, 71),
        (238, 156, 90),
        (162, 85, 73),
        (251, 184, 112),
    ]
    coast(w, 0, 2.52, 137, 18, cliff, 100)
    for s in (-1, 1):
        coast(w, 1.14 * s, 1.45, 99, 11 if s < 0 else 14, cliff, 55)
        coast(w, 1.6 * s, 0.81, 81, 6.5, cliff, 29)
    solar_gate(w)
    w.scale = (1.0, 1.0, 1.0)
    w.part("Harbour / arcades")
    for side in (-1, 1):
        x0 = -9 + side * 23.49
        count = 3 if side < 0 else 6
        for j in range(count):
            x = x0 + side * (j + 0.5) * 8.7
            arc = (x, 0, -121)
            orbit(w, arc, Z, 4.35, 0.91, 3.2, (ROCK, (179, 101, 67)), 0, pi, 12)
            orbit(w, add(arc, (0, 0, 1.64)), Z, 4.25, 0.21, 0.24, GOLD, 0, pi, 12)
            lathe(w, (x + side * 4.35, -1, -121), [(0, 1.41), (3.3, 1.12), (5.52, 0.61)], LAPIS, 6)
            rod(w, (x - 4.36, 4.73, -121), (x + 4.36, 4.73, -121), 0.49, GOLD, n=4)
    for s in (-1, 1):
        w.part("Cape / west" if s < 0 else "Cape / east")
        for i, (angle, r, h) in enumerate(
            (
                (0.44, 100, 19),
                (0.56, 102, 29),
                (0.69, 103, 21),
                (0.94, 96, 15),
                (1.31, 102, 25),
                (1.61, 83, 15),
                (1.83, 87, 12),
            )
        ):
            beacon(w, s * r * sin(angle), -r * cos(angle), h * (0.72 if s > 0 else 0.65), i < 3 or i == 4)
        for i in (1, 3, 4, 8, 10, 12):
            t = 0.38 + i * 0.068
            r = 146 + w.random.random() * 5
            beacon(w, s * r * sin(t), -r * cos(t), w.random.uniform(13, 23), False)
        for _ in range(32):
            t = w.random.uniform(0.51, 1.62)
            r = 109 + w.random.uniform(-2, 5)
            x, z = s * r * sin(t), -r * cos(t)
            h = 9 + 4 * sin(t * 3) ** 2 + w.random.uniform(-1, 6)
            lathe(w, (x, 0, z), [(0, 0.45), (0.61 * h, 1.5), (0.82 * h, 1.11), (h, 0.08)], (ROCK, (51, 83, 78)), 6)
    return w


def skerry(w: World, p: V, r: float, n: int = 16) -> None:
    """Sheared, fluted inverted crag, with one level turf cap for the city."""
    k = min(0.62 * r, p[1] * 0.65)
    rng = w.random
    rays = [mul(direction(tau * i / n), rng.uniform(0.86, 1.12)) for i in range(n)]
    bands: list[Loop] = []
    for y, radius in ((-1, 0.09), (-0.62, 0.5), (-0.29, 0.81), (-0.14, 0.98), (-0.05, 1), (0, 0.93)):
        ring: Loop = []
        for v in rays:
            rad = radius
            noise = rng.uniform(-0.11, 0.11) * min(1, -2.1 * y)
            if y == -0.62:
                rad = 0.36 + 0.21 * sin(len(ring) * 2.41)
            if y == -0.29:
                rad = 0.79 + 0.12 * cos(len(ring) * 1.88)
            ring.append(add(p, ((rad * v[0] + y * 0.14) * r, (y + noise) * k, v[2] * rad * r * 0.78)))
        bands.append(ring)
    hues = [(61, 68, 115), (84, 102, 148), (131, 162, 185), (214, 212, 181), (65, 158, 141)]
    for j, col in enumerate(hues):
        w.span(bands[j], bands[j + 1], (ROCK, col), (0.72, 1.05), split=True)
    for i in range(n):
        for rim, sign, rgb in ((bands[0], -1, (61, 68, 115)), (bands[-1], 1, (92, 181, 146))):
            center = add(p, (-0.14 * r, -k, 0)) if sign < 0 else p
            w.face([center, rim[i - 1], rim[i]][::sign], (ROCK, rgb))
        if i % 3 == 1:
            root = bands[3][i]
            blade(
                w,
                add(root, (-r * 0.084, -k * rng.uniform(0.41, 0.86), r * 0.041)),
                add(root, (0, k * 0.09, 0)),
                X,
                0.066 * r,
                0.12 * r,
                (ROCK, (119, 142, 172)),
                0.81,
            )
    if r > 10:
        for i in (-0.42, -0.38, 0.61):
            edge = add(p, (i * r, -0.4, 0.56 * r))
            blade(w, add(edge, (0, -k * 1.14, 0)), edge, X, 0.018 * r, 0.027 * r, CYAN, 0.9)
    if r < 10:
        for j in (-1, 0, 1):
            ground = add(p, (r * 0.28 * j, 0, -r * 0.3))
            lathe(
                w,
                ground,
                [(-0.15, 0.09 * r), (0.22 * r, 0.143 * r), ((0.51 - 0.16 * abs(j)) * r, 0.023 * r)],
                (ROCK, (19, 125, 117)),
                5,
            )


def minaret(w: World, p: V, h: float, r: float, tall: bool) -> None:
    lathe(w, p, [(-0.12, r * 1.11), (h * 0.15, r), (h * 0.94, r * 0.94), (h, 1.06 * r)], PEARL, 8)
    lathe(w, p, [(0.68 * h, r * 1.02), (0.77 * h, r * 1.03)], LAPIS, 8)
    lathe(w, p, [(0.98 * h, r * 1.12), (h + r * 0.14, r * 1.14)], GOLD)
    if tall:
        lathe(w, p, [(h, r), (h + r * 0.42, 0.89 * r), (h + r * 1.5, 0.25 * r), (h + r * 1.81, 0.08 * r)], TEAL, 8)
        rod(w, add(p, (0, h + 1.6 * r, 0)), add(p, (0, h + 2.5 * r, 0)), r * 0.091, GOLD, r * 0.024)
    else:
        lathe(w, p, [(h, r), (h + r * 0.5, r * 0.93), (h + r * 0.85, r * 0.58), (h + r * 0.99, r * 0.23)], TEAL, 8)


def citadel(w: World, p: V, r: float, towers: int) -> None:
    skerry(w, p, r)
    minaret(w, p, 0.63 * r, 0.185 * r, True)
    # Oval curtain wall around a raised inner courtyard, with a lapis parapet.
    for y, h, pa in ((0, 0.19, PEARL), (0.19, 0.22, TEAL), (0.22, 0.235, GOLD)):
        rings = []
        for elev in (y, h):
            rings.append(
                [add(p, (0.56 * r * cos(tau * i / 16), elev * r, -0.405 * r * sin(tau * i / 16))) for i in range(16)]
            )
        w.span(rings[0], rings[1], pa, (0.68, 1))
        if pa == GOLD:
            w.face(rings[1], (TILE, (216, 203, 175)))
    for i in range(8):
        d = direction(tau * i / 8)
        base = add(p, mul(d, 0.187 * r))
        rod(w, add(base, mul(Y, 0.2 * r)), add(base, mul(Y, 0.43 * r)), 0.017 * r, LAPIS, n=4)
    for i in range(towers):
        v = direction(tau * i / towers + 0.28)
        t = add(p, (v[0] * 0.53 * r, 0, v[2] * 0.38 * r))
        minaret(w, t, w.random.uniform(0.29, 0.53) * r, w.random.uniform(0.09, 0.15) * r, i % 3 == 1)
        if i % 2 == 0:
            base = add(p, mul(direction(tau * (i + 0.44) / towers + 0.28), r * 0.54))
            lathe(
                w, base, [(-0.16, 0.033 * r), (0.24 * r, 0.087 * r), (0.57 * r, 0.008 * r)], (ROCK, (19, 111, 114)), 5
            )


def causeway(w: World, a: V, b: V) -> None:
    """A shallow hanging bridge, two cables and a continuous line of balusters."""
    side = unit(cross(diff(b, a), Y))
    points = [add(add(a, mul(diff(b, a), i / 14)), (0, -1.65 * sin(pi * i / 14), 0)) for i in range(15)]
    for i, p in enumerate(points):
        if i > 0:
            rod(w, points[i - 1], p, 0.78, PEARL, n=4)
        for s in (-1, 1):
            u = mul(side, 0.56 * s)
            length = 1.2 + 2.35 * abs(1 - i / 7) ** 3
            rod(w, add(p, u), add(add(p, u), mul(Y, length)), 0.082, GOLD, n=4)
            if i > 0:
                rod(
                    w,
                    add(add(points[i - 1], u), mul(Y, 1.2 + 2.35 * abs(1 - (i - 1) / 7) ** 3)),
                    add(add(p, u), mul(Y, length)),
                    0.092,
                    TEAL,
                    n=4,
                )


def sanctuary(w: World) -> None:
    w.part("Sanctuary / levitating garden")
    p = (5, 11, -134)
    skerry(w, p, 23, 30)
    lathe(w, p, [(-0.15, 19), (0.5, 19), (0.6, 18), (0.94, 18), (1, 17.4), (1.42, 17.4)], PEARL, 40)
    lathe(w, p, [(1.39, 17.55), (1.68, 17.56)], GOLD, 40)
    w.part("Sanctuary / marble peristyle")
    for i in range(24):
        d = direction(tau * (i + 0.5) / 24)
        at = add(p, mul(d, 15.73))
        lathe(w, at, [(1.6, 0.99), (2.23, 0.99), (2.62, 0.61), (8.8, 0.51), (9.27, 0.96), (9.68, 0.96)], PEARL, 6)
        lathe(w, at, [(8.51, 0.59), (8.79, 0.58)], GOLD, 6)
    for y, r, thick, depth, pa in (
        (9.9, 15.7, 3.7, 1.1, PEARL),
        (10.71, 15.7, 4.1, 0.53, TEAL),
        (11.21, 15.7, 4.7, 0.52, GOLD),
        (11.65, 15.7, 4, 0.4, PEARL),
    ):
        orbit(w, add(p, mul(Y, y)), Y, r, thick, depth, pa, n=48)
    lathe(w, p, [(1.6, 9), (3, 9), (3.1, 7.5), (5, 7.5), (6.6, 6.5)], PEARL, 28)
    lathe(w, p, [(6.53, 7.2), (8.8, 6.83), (10.72, 5.4), (12.4, 2.88), (12.81, 0.9)], TEAL, 24)
    lathe(w, p, [(12.76, 1.3), (13.26, 0.64), (14.77, 0.17)], GOLD, 12)
    w.part("Sanctuary / meridian crown")
    for j in range(12):
        d = direction(tau * j / 12)
        a = add(add(p, mul(d, 15.68)), (0, 11.78, 0))
        blade(w, a, add(a, add(mul(d, 1.48), (0, 2.45 if j % 3 == 0 else 1.34, 0))), Y, 0.63, 0.65, GOLD)
    crown = add(p, (0, 13.09, 0))
    orbit(w, crown, (0.066, 1, 0.039), 20.7, 0.68, 0.55, GOLD, n=64, bevel=True)
    orbit(w, crown, (0.066, 1, 0.039), 21.76, 0.22, 0.3, CYAN, n=64)
    for s in (-1, 1):
        causeway(w, add(p, (s * 14, 1, -2)), (5 + s * 42, 11, -126))


def cloud() -> World:
    w = World(1202)
    sanctuary(w)
    for s in (-1, 1):
        w.part("Borough / west" if s < 0 else "Borough / east")
        citadel(w, (5 + s * 47, 11, -126), 11, 6)
        citadel(w, (5 + s * 69, 7.5, -101), 13 if s < 0 else 11, 6)
        citadel(w, (s * 99, 13, -68), 15, 6)
        citadel(w, (s * 91, 10, 1), 12, 4)
        for x, y, z, r in ((38, 15, -151, 5), (34, 6, -94, 5), (73, 12, -66, 6), (82, 8, -39, 6), (82, 14, 19, 6)):
            skerry(w, (x * s, y, z), r, 11)
            if x in (38, 82):
                minaret(w, (x * s, y, z), r * 0.74, r * 0.32, True)
        w.part("Updraft / west" if s < 0 else "Updraft / east")
        for i in range(6):
            t = 0.48 + i * 0.234
            p = (s * 151 * sin(t), w.random.uniform(5.2, 13.2), -151 * cos(t))
            skerry(w, p, w.random.uniform(7, 12), 11)
            if i % 3 == 1:
                minaret(w, p, 9, 2.2, False)
    return w


def massif(w: World, p: V, h: float, r: float) -> None:
    rng = w.random
    n = 14
    rays = [
        mul(direction(i * tau / n), rng.uniform(0.74, 1.13) if i % 2 else rng.uniform(0.42, 0.79)) for i in range(n)
    ]
    lean = rng.uniform(-0.31, 0.31)
    shoulders = [rng.uniform(0.43, 0.78) for _ in rays]
    bands: list[Loop] = []
    for j in range(4):
        ring: Loop = []
        for i, v in enumerate(rays):
            f = (0, 0.29, shoulders[i], 0.89 + 0.07 * sin(i * 3.1))[j]
            s = (1 - f) ** 1.25
            ring.append(add(p, ((lean * f + v[0] * s) * r, h * f, v[2] * s * r * 0.68)))
        bands.append(ring)
    for j, rgb in enumerate(((30, 51, 91), (71, 102, 154), (188, 220, 253))):
        w.span(bands[j], bands[j + 1], (ROCK, rgb), (0.56, 1.16), split=True)
    peak = add(p, (lean * r, h, 0))
    for i in range(n):
        w.face((peak, bands[-1][i - 1], bands[-1][i]), (ROCK, (236, 245, 255)))


def geode(w: World, p: V, h: float, axis: V, r: float, violet: bool) -> None:
    """Oblique hexagonal prism with a broken crown and an inset luminous vein."""
    d = unit(axis)
    u = unit(cross(d, Z))
    v = cross(d, u)
    rays = [direction(i * tau / 6 + 0.18, u, v) for i in range(6)]
    foot = [add(p, mul(f, r * 0.68)) for f in rays]
    belt = [add(add(p, mul(d, 0.29 * h)), mul(f, r)) for f in rays]
    top = [add(add(p, mul(d, (0.76 + 0.09 * f[0]) * h)), mul(f, r * 0.83)) for f in rays]
    apex = add(add(p, mul(d, h)), mul(u, -r * 0.21))
    paint = IRIS if violet else CYAN
    hues = (
        ((91, 65, 189), (162, 138, 238), (92, 123, 211)) if violet else ((27, 125, 182), (67, 196, 201), (51, 150, 206))
    )
    w.face(foot[::-1], LAPIS)
    for i in range(6):
        tone = TILE, hues[i % 3]
        w.face([foot[i - 1], foot[i], belt[i], belt[i - 1]], tone, (0.28, 0.42, 0.75, 0.63))
        w.face([belt[i - 1], belt[i], top[i], top[i - 1]], tone, (0.63, 0.75, 1.22, 0.98))
        w.face([top[i - 1], top[i], apex], paint if i % 3 == 1 else tone, (0.89, 1.02, 1.42))
        if i in (0, 4) and h > 6:
            a = add(belt[i], mul(rays[i], 0.012))
            b = add(top[i], mul(rays[i], 0.012))
            rod(w, a, b, r * 0.049, paint, r * 0.017, 4)


def cluster(w: World, x: float, z: float, h: float, sign: int) -> None:
    foot = (x, -1, z)
    lathe(w, foot, [(0, h * 0.57), (1.28, h * 0.5), (1.77, h * 0.4)], (ROCK, (112, 152, 197)), 7)
    for i, (offset, size, lean) in enumerate(
        ((0, 1, 0.12), (-0.17, 0.65, -0.24), (0.19, 0.76, 0.36), (0.27, 0.42, 0.56), (-0.29, 0.37, -0.41))
    ):
        base = add(foot, (offset * h * sign, 0, (i % 2) * 0.1 * h))
        geode(w, base, h * size, (lean * sign, 1, w.random.uniform(-0.19, 0.15)), h * size * 0.129, i in (1, 3))


def astrolabe(w: World) -> None:
    w.part("Sidereal clock / plinth")
    base = (7, -2, -139)
    lathe(w, base, [(0, 23), (2.3, 21), (2.6, 19), (2.9, 18), (3.3, 16.5)], LAPIS, 40)
    for i in range(3):
        orbit(w, add(base, (0, 2.35 + i * 0.4, 0)), Y, 20 - i * 1.78, 0.63, 0.24, MOON if i != 1 else CYAN, n=44)
    for i in range(10):
        d = direction(i * tau / 10 + 0.31)
        point = add(base, mul(d, 15))
        blade(w, add(point, (0, 3, 0)), add(add(point, mul(d, 2.6)), (0, 6.54, 0)), d, 0.86, 0.74, MOON)
    w.part("Sidereal clock / ecliptic")
    c = add(base, (0, 16.3, 0))
    orbit(w, c, Z, 12.67, 0.71, 0.98, MOON, n=76, bevel=True)
    orbit(w, c, Z, 13.58, 0.19, 0.27, CYAN, n=76)
    orbit(w, c, (0.26, 0.81, 0.41), 15.8, 0.54, 0.64, MOON, n=80, bevel=True)
    orbit(w, c, (0.26, 0.81, 0.41), 16.57, 0.15, 0.3, IRIS, n=80)
    orbit(w, c, (-0.89, 0.38, 0.36), 11.73, 0.42, 0.52, MOON, n=60)
    for i in range(48):
        d = direction(tau * i / 48, X, Y)
        a = add(c, mul(d, 12.4))
        b = add(c, mul(d, 14.48 if i % 6 == 0 else 13.59))
        rod(w, a, b, 0.151 if i % 6 == 0 else 0.068, MOON, n=4)
        if i % 6 == 0:
            blade(w, add(a, mul(d, -1.37)), add(b, mul(d, 0.05)), Z, 0.55, 0.52, CYAN)
    pole = unit((-0.26, 0.9, 0.15))
    rod(w, add(c, mul(pole, -13)), add(c, mul(pole, 13)), 0.145, MOON, n=6)
    for i in range(8):
        d = direction(i * tau / 8, X, Y)
        blade(w, c, add(c, mul(d, 7.6 if i % 2 == 0 else 4.6)), Z, 1.16, 1.13, IRIS if i % 2 else CYAN, 0.32)
    orbit(w, c, Z, 5.5, 0.23, 0.46, MOON, n=36)
    lathe(w, c, [(-2, 0.47), (0, 2.4), (2, 0.47)], CYAN, 12, Z)


def aurora() -> World:
    w = World(1203)
    w.part("Caldera / glacial shelf")
    palette = [
        (65, 128, 181),
        (19, 40, 83),
        (33, 60, 105),
        (127, 179, 213),
        (214, 235, 255),
        (94, 176, 205),
        (38, 81, 139),
        (173, 213, 235),
        (49, 99, 145),
        (146, 221, 243),
    ]
    for s in (-1, 1):
        coast(w, s * 1.08, 1.77, 104, 7, palette, 58, frozen=True)
        coast(w, s * 1.56, 0.83, 84, 3, palette, 25, frozen=True)
    w.part("Caldera / serrated ridge")
    for s in (-1, 1):
        for i in range(14):
            t = 0.238 + i * 0.095
            size = 12 + 12 * sin(i * 1.7 + s) + w.random.uniform(6, 14)
            h = min(size, 11 + i * 4)
            massif(w, (s * 146 * sin(t), -2, -146 * cos(t)), h, w.random.uniform(12, 23))
    astrolabe(w)
    for s in (-1, 1):
        w.part("Geodes / west" if s < 0 else "Geodes / east")
        for j, (t, r, h) in enumerate(
            (
                (0.31, 115, 12),
                (0.49, 96, 19),
                (0.64, 91, 10),
                (0.82, 118, 17),
                (1.17, 100, 24),
                (1.34, 89, 11),
                (1.65, 86, 15),
                (1.87, 87, 7),
            )
        ):
            cluster(w, s * r * sin(t), -r * cos(t), h * (1 + s * 0.11 * cos(j * 1.7)), s)
            for i in range(3):
                a = t + 0.067 + i * 0.028
                b = r - w.random.uniform(3, 8)
                geode(
                    w,
                    (s * b * sin(a), -0.34, -b * cos(a)),
                    w.random.uniform(1.7, 4.3),
                    (s * 0.29, 1, 0.12),
                    0.73,
                    False,
                )
    return w


def bough(w: World, p: V, width: float, height: float, color: RGB) -> None:
    """Offset rings break up the silhouette and leave the underside in shade."""
    phase = w.random.uniform(0, 0.88)
    rings = []
    for y, r in ((-0.68, 0.61), (-0.17, 1), (0.51, 0.74)):
        ring = []
        for i in range(7):
            d = direction(phase + i * tau / 7 + 0.35 * y)
            f = r * width * w.random.uniform(0.82, 1.12)
            ring.append(add(p, (d[0] * f, (y + w.random.uniform(-0.11, 0.11)) * height, d[2] * f * 0.88)))
        rings.append(ring)
    for a, b in itertools.pairwise(rings):
        w.span(a, b, (ROCK, color), (0.78, 1.04), split=True)
    for i in range(7):
        w.face([rings[0][i], rings[0][i - 1], add(p, (0, -height, 0))], (ROCK, tint(color, 0.69)))
        w.face([rings[2][i - 1], rings[2][i], add(p, (0.15 * width, height, 0))], (ROCK, tint(color, 1.14)))


FERN: Paint = ROCK, (33, 127, 80)
BARK: Paint = ROCK, (121, 72, 50)
MARBLE: Paint = ROCK, (247, 225, 177)
MIST: Paint = ("Glacial spray", 0.04, 0.24, (0.16, 0.43, 0.51)), (194, 250, 243)


def vine(w: World, p: V, length: float) -> None:
    """A hanging strand, with leaves on alternating sides."""
    last = p
    for i in range(5):
        q = add(p, (0.33 * sin(1.67 * i), -length * (i + 1) / 5, 0.24 * cos(i)))
        rod(w, last, q, 0.13, FERN, n=3)
        tip = add(q, ((-1) ** i * 0.64, -0.67, 0.18))
        blade(w, q, tip, X, 0.32, 0.14, (ROCK, (121, 190, 57)))
        last = q
    if length > 7:
        blade(w, last, add(last, (0, -1.75, 0)), X, 0.42, 0.42, HONEY, 0.45)


def cascade(w: World, p: V, r: float) -> None:
    """Parallel ribbons flare away from the island before falling into the lake."""
    for i in range(-4, 5):
        x, y, z = add(p, (r * 0.079 * i, 0.18, r * 0.47))
        d = r * (0.31 + 0.024 * cos(i * 2.1))
        course = [(y, z), (y - 0.24, z + d * 0.64), (y - 1.35, z + d), (y * 0.51, z + 1.32 * d), (-0.4, z + 1.63 * d)]
        for j, ((hi, near), (lo, far)) in enumerate(itertools.pairwise(course)):
            a, b = r * 0.041 * (1 + j * 0.04), r * 0.041 * (1 + (j + 1) * 0.04)
            tone = MIST if i % 3 == 0 or j == 0 else CYAN
            w.face(
                [(x - b, lo, far), (x + b, lo, far), (x + a, hi, near), (x - a, hi, near)], tone, (1.2, 1.2, 0.76, 0.76)
            )
        lathe(w, (x, -0.42, z + 1.63 * d), [(0, r * 0.106), (0.83, r * 0.102), (1.37 + 0.39 * cos(i), 0.18)], MIST, 6)


def grove(w: World, p: V, s: float, *, elder: bool = False) -> None:
    """A tree with fluted buttress roots, a forked trunk and overlapping crowns."""

    def point(x: float, y: float, z: float) -> V:
        return add(p, mul((x, y, z), s))

    rod(w, p, point(-2, 11, 0), 5 * s, BARK, 3.3 * s, 9)
    rod(w, point(-2, 9, 0), point(3, 19, -1), 3.75 * s, BARK, 2.15 * s, 8)
    if elder:
        for j in range(11):
            t = j * tau / 11
            tip = point(13 * cos(t), -0.3, 10 * sin(t))
            rod(w, point(-1, 8, 0), tip, 2.8, BARK, 0.8, 6)
            bough(w, tip, 3.9, 2.65, (65, 150, 70))
        w.part("Verdant canopy")
    rod(w, point(3, 18, -1), point(-1, 31, 0), 2.45 * s, BARK, 1.6 * s, 7)
    palette = ((26, 125, 90), (63, 157, 86), (26, 159, 124), (109, 184, 73), (163, 204, 85))
    for j in range(11 if elder else 4):
        angle = 2.4 * j
        r = (18 if j < 5 else 12) + w.random.uniform(-2, 2)
        x, z = r * cos(angle), 0.64 * r * sin(angle)
        end = point(x, 20 + j * 1.14, z)
        joint = point(x * 0.73, 14 + j * 1.12, z * 0.7)
        rod(w, point(-1 if j < 4 else 2, 10 + j, 0), joint, 1.85 * s, BARK, 1.18 * s, 6)
        rod(w, joint, end, 1.27 * s, BARK, 0.8 * s, 5)
        bough(w, end, 9.3 * s, 5.5 * s, palette[j % 4])
        if elder:
            for dx in (-6, 6):
                bough(w, add(end, (dx, -1.24, 3.8)), 6.15, 3.85, palette[(j + 1) % 5])
            vine(w, add(end, (2, -3, 3)), 8 + sin(3 * j) * 3)
    for x, y, z, r in ((-4, 33, 1, 11.2), (6, 32, 1, 8), (-1, 36, -1, 8.4)):
        bough(w, point(x, y, z), s * r, s * r * 0.52, palette[3 if y < 34 else 4])


def colonnade(w: World, p: V, count: int) -> None:
    """Broken arcade with an ivy ledge and metal collars."""
    for j in range(count + 1):
        foot = add(p, ((j - count / 2) * 7, 0, 0))
        lathe(w, foot, [(-0.65, 1.64), (0.76, 1.64), (1, 1.13), (7.2, 0.94), (7.64, 1.46), (8.1, 1.46)], MARBLE, 7)
        lathe(w, foot, [(6.36, 1.13), (6.89, 1.13)], GOLD, 7)
        bough(w, foot, 2.31, 1.61, (39, 127, 75))
        if j < count:
            mid = add(foot, (3.5, 7.9, 0))
            orbit(w, mid, Z, 3.5, 1.28, 1.86, MARBLE, 0, pi, 10)
            bough(w, add(mid, (0, 3.55, 0)), 3.54, 1.38, (120, 171, 73))
            vine(w, add(mid, (1.49, 3.7, 1.03)), 5.2)


def forest() -> World:
    w = World(1204)
    w.part("Orchard / sanctuary")
    base = (-5, 6, -127)
    skerry(w, base, 25, 24)
    lathe(w, base, [(-9, 17), (-2, 18), (0.12, 16)], FERN, 16)
    grove(w, base, 1, elder=True)
    w.part("Verdant canopy / hanging fruit")
    for i in range(17):
        x = i * 2.5 - 20
        y = 20 + 3 * cos(i * 3.42)
        fruit = add(base, (x, y - 8, 10 + 4 * cos(i * 0.52)))
        rod(w, fruit, add(fruit, (0, 11, 0)), 0.074, FERN, n=3)
        blade(w, add(fruit, (0, -1.76, 0)), fruit, X, 0.5, 0.57, HONEY, 0.39)
    cascade(w, add(base, (2, 0.04, 12)), 13)
    for s in (-1, 1):
        w.part("Orchard / cloister " + str(s))
        p = (s * 23, 3, -110)
        lathe(w, p, [(-5, 14.3), (-0.34, 14.8), (0, 14)], FERN, 11)
        colonnade(w, p, 3)
        w.part("Grove / hanging terraces " + str(s))
        for x, y, z, r in (
            (41, 21 + 3 * s, -107, 13),
            (75, 26 - 5 * s, -103, 16),
            (87, 12, -61, 11),
            (97, 21, -11, 12),
        ):
            p = (s * x, y, z)
            skerry(w, p, r, 14)
            cascade(w, p, r)
            if x == 75:
                colonnade(w, p, 2)
            else:
                grove(w, p, 0.38)
            for i in (-1, 1):
                vine(w, add(p, (i * r * 0.62, -0.9, r * 0.48)), y * 0.56)
        w.part("Grove / lakeside " + str(s))
        for x, z, r, h in ((59, -95, 12, 5), (72, -79, 19, 6), (87, -56, 16, 4), (97, -34, 15, 8), (96, 3, 14, 4)):
            p = (x * s, h, z)
            lathe(w, p, [(-h - 2, r * 0.87), (-1, r), (0, r * 0.91)], FERN, 8)
            grove(w, p, w.random.uniform(0.48, 0.72))
            for i in range(6):
                q = add(p, mul(direction(i * tau / 6), r * 0.83))
                bough(w, q, 5.4, 3.61, (39 + i * 11, 149, 79))
        w.part("Grove / far ridge " + str(s))
        for i in range(9):
            d = direction(0.31 + i * 0.14)
            p = (s * d[0] * 146, -3, d[2] * 146)
            h = 17 + 9 * cos(i * 1.83 + s)
            lathe(w, p, [(0, 14), (11, 11), (h + 4, 3)], (ROCK, (72, 120, 112)), 7)
            bough(w, add(p, (0, h + 5, 0)), 11, 5.2, (63, 159, 119))
    return w


OBSIDIAN: Coat = ("Basalt", 0.25, 0.42, (0.036, 0.014, 0.052))
HOT: Paint = ("Basalt fissure", 0.09, 0.52, (1.0, 0.073, 0.007)), (255, 83, 15)
CORE: Paint = ("Fire opal", 0.065, 0.34, (1.0, 0.36, 0.019)), (255, 180, 26)
SHALE: Paint = OBSIDIAN, (68, 44, 71)
RUST: Paint = GILT, (181, 93, 63)


def vent(w: World, p: V, r: float, h: float) -> None:
    """A faceted crater. Each molten channel shares vertices with the rock banks."""
    n = 64
    steps = ((1, -0.15), (0.97, 0.13), (0.73, 0.27), (0.52, 0.58), (0.34, 0.91), (0.28, 1), (0.21, 0.93), (0.17, 0.82))
    rays = [w.random.uniform(0.89, 1.1) for _ in range(n)]
    streams = (6, 19, 32, 38, 44, 46, 49, 54, 61)
    terraces = []
    for j, (radius, height) in enumerate(steps):
        rim: Loop = []
        for i in range(n):
            drain = i in streams or (i + 1) in streams
            a = tau * i / n + 0.094 * sin(3 * i / n + 2.9 * j)
            d = radius * r * rays[i]
            y = h * (height + (0.0 if drain else w.random.uniform(0.01, 0.108)))
            rim.append(add(p, (cos(a) * d, y, -sin(a) * d)))
        terraces.append(rim)
    grades = ((76, 52, 85), (105, 65, 82), (81, 54, 94), (88, 57, 102), (134, 61, 69), (71, 43, 75), (156, 51, 54))
    for j, (a, b) in enumerate(itertools.pairwise(terraces)):
        for i in range(n):
            pts = [a[i - 1], a[i], b[i], b[i - 1]]
            if i in streams:
                left, right = pts[0], pts[3]
                for t, coat in ((0.29, HOT), (0.65, CORE), (1.0, HOT)):
                    u = add(pts[0], mul(diff(pts[1], pts[0]), t))
                    v = add(pts[3], mul(diff(pts[2], pts[3]), t))
                    w.face((left, u, v), coat)
                    w.face((left, v, right), coat)
                    left, right = u, v
                continue
            paint = OBSIDIAN, tint(grades[j], w.random.uniform(0.65, 1.27))
            w.face(pts[:3], paint, (0.83, 0.78, 1))
            w.face((pts[0], pts[2], pts[3]), paint, (0.83, 1, 1.08))
    for i in range(n):
        w.face((add(p, (0, 0.8 * h, 0)), terraces[-1][i - 1], terraces[-1][i]), CORE)
    for _ in range(19):
        x, y, z = w.random.uniform(-0.23, 0.23) * r, h * w.random.uniform(1, 1.54), w.random.uniform(-0.16, 0.16) * r
        blade(w, add(p, (x, y, z)), add(p, (x + 0.22, y + 1.26, z - 0.16)), Z, 0.19, 0.22, CORE, 0.42)


def basalt(w: World, p: V, h: float, r: float, tilt: float) -> None:
    """Leaning hexagonal basalt with offset glowing strata."""
    axis = (tilt, 1.0, 0.08)
    belt = w.random.uniform(0.32, 0.81) * h
    lathe(w, p, [(0, r), (belt, r * 0.96), (h, 0.59 * r), (h + r * 0.96, r * 0.09)], SHALE, 6, axis)
    if h > 12:
        lathe(w, p, [(belt - 0.7, r * 0.982), (belt, r * 0.974)], HOT, 6, axis)
        lathe(w, p, [(h - 0.21, r * 0.65), (h + 0.27, r * 0.60)], RUST, 6, axis)
        off = -1 if tilt < 0 else 1
        peak = add(p, (tilt * h + off * r * 0.28, h + r * 0.78, 0.08 * h))
        tip = add(p, (tilt * belt + off * r * 0.82, belt, 0.08 * belt + r * 0.72))
        blade(w, tip, peak, X, 0.28 * r, 0.14 * r, RUST, 0.57)
        blade(w, add(tip, (0, 0, 0.18 * r)), peak, X, 0.083 * r, 0.09 * r, CORE, 0.49)


def remnant(w: World) -> None:
    """A broken mill of concentric orbit segments, torn spokes and a suspended coal."""
    c = (-5, 16, -134)
    normal = unit((0.15, 0.19, 1))
    u = unit(cross(Y, normal))
    v = cross(normal, u)
    w.part("Furnace / broken rim")
    for j, (start, sweep) in enumerate(((0.14, 0.78), (1.11, 0.79), (1.97, 0.31), (2.47, 0.97), (3.76, 2.42))):
        radius = 24.6 + (j % 2) * 1.8
        segments = int(17 * sweep)
        orbit(w, c, normal, radius, 3.8, 4.2, SHALE, start, sweep, segments, bevel=True)
        for offset, size, coat in ((1.89, 0.49, RUST), (-1.96, 0.44, CORE), (0, 0.69, HOT)):
            orbit(w, add(c, mul(normal, 2.23)), normal, radius + offset, size, 0.52, coat, start, sweep, segments)
        for i in range(segments // 3 + 1):
            d = direction(start + i * sweep / (segments // 3), u, v)
            height = w.random.uniform(3.6, 8.5)
            blade(w, add(c, mul(d, radius - 1)), add(c, mul(d, radius + height)), normal, 1.5, 1.03, RUST)
    w.part("Furnace / heart")
    h = add(c, (0, 2.1, 7.7))
    for j in range(8):
        d = direction(tau * j / 8, X, Y)
        blade(w, add(h, mul(d, 1.8)), add(h, mul(d, 6.5 if j % 2 else 8.5)), Z, 1.12, 0.81, CORE)
    lathe(w, h, [(-3, 0.24), (-1, 3.56), (1, 3.56), (3, 0.24)], HOT, 8, Z)
    orbit(w, h, (0.11, 0.22, 1.0), 5.14, 0.91, 0.81, RUST, n=28)


def ember() -> World:
    w = World(1205)
    remnant(w)
    w.part("Vents / central caldera")
    vent(w, (-5, 0, -115), 28, 13)
    for s in (-1, 1):
        w.part("Vents / faults " + str(s))
        for x, z, r, h in ((59, -118, 30, 25), (94, -67, 27, 20), (115, -19, 27, 14)):
            vent(w, (s * x, 0, z), r, h * (1.17 if s < 0 else 0.93))
        w.part("Basalt / colonnade " + str(s))
        for i in range(46):
            angle = 0.25 + i * 0.031
            r = w.random.uniform(86, 99)
            p = (s * r * sin(angle), -2, -r * cos(angle))
            h = 2 + 4 * (0.5 + 0.5 * cos(i * 0.86)) + w.random.uniform(-1, 4)
            if i in (1, 2, 5, 17, 19, 34):
                h += w.random.uniform(8, 21)
            basalt(w, p, h, w.random.uniform(1.6, 4.3), s * w.random.uniform(-0.21, 0.24))
        w.part("Basalt / foothills " + str(s))
        for i in range(18):
            a = 0.23 + i * 0.079
            r = 142 + 6 * sin(2 * i)
            basalt(w, (s * r * sin(a), -3, -r * cos(a)), w.random.uniform(24, 46), w.random.uniform(6, 10), -0.19 * s)
    return w


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for make in (tide, cloud, aurora, forest, ember):
        (args.out / f"{make.__name__}.glb").write_bytes(make().binary())


if __name__ == "__main__":
    main()
