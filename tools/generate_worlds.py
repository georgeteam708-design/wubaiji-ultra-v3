"""Build original Y-up metre panoramas as self-contained glTF 2.0 binaries.

Offline authoring tool. Surface maps live in tools/asset_pipeline/terrain.
Run with --out assets/worlds. Named nodes remain editable in a glTF editor and
the engine merges primitives sharing the same material across all nodes.
"""

from __future__ import annotations

import argparse
import itertools
import json
import struct
from collections.abc import Sequence
from math import cos, pi, radians, sin, sqrt, tau
from pathlib import Path
from random import Random
from typing import Any

if __package__:
    from . import world_profiles as profiles
    from .world_cascades import forest_falls
    from .world_furnace import channel
    from .world_range import watershed
    from .world_relief import Patch, bedding, blend, escarpment, noise
    from .world_surface import bake_surface
else:
    import world_profiles as profiles
    from world_cascades import forest_falls
    from world_furnace import channel
    from world_range import watershed
    from world_relief import Patch, bedding, blend, escarpment, noise
    from world_surface import bake_surface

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
GLACIAL: Coat = ("Ice bounce", 0.025, 0.82, (0.016, 0.039, 0.058))
TILE: Coat = ("Porcelain", 0.06, 0.53, ZERO)
GILT: Coat = ("Brushed Brass", 0.61, 0.31, (0.045, 0.016, 0.002))
SILVER: Coat = ("Patinated silver", 0.58, 0.46, (0.012, 0.025, 0.04))
SUN: Coat = ("Solstice", 0.05, 0.33, (1.0, 0.50, 0.105))
GOLD: Paint = GILT, (250, 182, 69)
HONEY: Paint = SUN, (255, 228, 133)
BRONZE: Paint = GILT, (166, 88, 48)
PEARL: Paint = TILE, (175, 166, 145)
MOON: Paint = SILVER, (141, 174, 182)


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

    def face(self, points: Sequence[V], colors: Sequence[RGB], normals: Sequence[V] = ()) -> None:
        if not normals:
            normal = unit(cross(diff(points[1], points[0]), diff(points[2], points[0])))
            normals = [normal] * len(points)
        local: list[int] = []
        for p, c, normal in zip(points, colors, normals, strict=True):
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
    def __init__(self, seed: int, *, landscape: str = "") -> None:
        self.landscape = landscape
        self.random = Random(seed)
        self.parts: dict[str, dict[Coat, Surface]] = {}
        self.name = ""
        self.origin = ZERO
        self.scale = (1.0, 1.0, 1.0)

    def part(self, name: str) -> None:
        self.name = name
        self.parts.setdefault(name, {})

    def surface(self, coat: Coat) -> Surface:
        group = self.parts[self.name]
        if coat not in group:
            group[coat] = Surface()
        return group[coat]

    def face(self, points: Sequence[V], paint: Paint, shades: Sequence[float] = ()) -> None:
        coat, rgb = paint
        colors = [tint(rgb, s) for s in shades] if shades else [rgb] * len(points)
        if self.scale != (1.0, 1.0, 1.0):
            x, y, z = self.origin
            a, b, d = self.scale
            points = [(x + (px - x) * a, y + (py - y) * b, z + (pz - z) * d) for px, py, pz in points]
        self.surface(coat).face(points, colors)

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
        doc: dict[str, Any] = {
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
        if self.landscape:
            bake_surface(doc, chunk, self.landscape)
        meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
        return (
            struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(chunk), len(meta), b"JSON")
            + meta
            + struct.pack("<I4s", len(chunk), b"BIN\0")
            + bytes(chunk)
        )


class Outcrop(Surface):
    """Smooth only compatible corners of the built-in terrain, keeping authored normals intact."""

    def __init__(self) -> None:
        super().__init__()
        self.corners: dict[V, list[Patch]] = {}
        self.faces: list[tuple[Sequence[V], list[Patch]]] = []

    def face(self, points: Sequence[V], colors: Sequence[RGB], normals: Sequence[V] = ()) -> None:
        if normals:
            super().face(points, colors, normals)
            return
        n = unit(cross(diff(points[1], points[0]), diff(points[2], points[0])))
        patches = []
        for p, c in zip(points, colors, strict=True):
            bank = self.corners.setdefault(p, [])
            for patch in bank:
                if patch.include(n, c):
                    break
            else:
                patch = Patch(n, c)
                bank.append(patch)
            patches.append(patch)
        self.faces.append((points, patches))

    def bake(self) -> None:
        for (x, y, z), bank in self.corners.items():
            u, v = x - 0.72 * z + 0.15 * y, y - 0.2 * x + 0.31 * z
            erosion = 1 + 0.29 * bedding(u, v) + 0.14 * noise(1.72 * u, 1.27 * v)
            for patch in bank:
                patch.color = tint(patch.color, erosion)
        for points, patches in self.faces:
            super().face(points, [p.color for p in patches], [p.normal for p in patches])
        self.corners.clear()
        self.faces.clear()


class Panorama(World):
    def surface(self, coat: Coat) -> Surface:
        surfaces = self.parts[self.name]
        if coat in (ROCK, OBSIDIAN, GLACIAL) and coat not in surfaces:
            surfaces[coat] = Outcrop()
        return super().surface(coat)

    def finish(self) -> World:
        for part in self.parts.values():
            for surface in part.values():
                if isinstance(surface, Outcrop):
                    surface.bake()
        return self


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


type Shore = tuple[RGB, RGB, RGB, RGB, RGB]


def headland(
    w: World, bearing: float, distance: float, width: float, depth: float, height: float, stone: Shore
) -> None:
    """An eroded spur, from the submerged apron through wet rock to a broken, sloping crown."""
    t = radians(bearing)
    ray = (sin(t), 0, -cos(t))
    along = (cos(t), 0, sin(t))
    center = mul(ray, distance)
    rng = w.random
    n = 7 if width < 3 else max(12, round(width * 1.8))
    phase = rng.uniform(0, tau)
    profile = ((1.12, -1.4), (1, 0.06), (0.83, height * 0.21), (0.65, height * 0.7), (0.36, height * 0.92))
    contours: list[Loop] = [[] for _ in profile]
    for i in range(n):
        a = i * tau / n
        spine = add(mul(along, width * cos(a)), mul(ray, depth * sin(a)))
        r = 0.93 + 0.12 * sin(3 * a + phase) + 0.06 * cos(7 * a) + rng.uniform(-0.06, 0.06)
        lift = 0.9 + 0.24 * cos(a + phase) + 0.12 * sin(4 * a) + rng.uniform(-0.1, 0.1)
        for j, (radius, y) in enumerate(profile):
            point = add(center, mul(spine, radius * r))
            contours[j].append(add(point, (0, lift * y, 0)))
    rock = w.surface(ROCK)
    for j, (low, high) in enumerate(itertools.pairwise(contours)):
        for i in range(n):
            shade = rng.uniform(0.85, 1.1)
            lo, hi = tint(stone[j], shade), tint(stone[j + 1], shade)
            rock.face((low[i - 1], low[i], high[i]), (lo, lo, hi))
            rock.face((low[i - 1], high[i], high[i - 1]), (lo, hi, hi))
    for i, p in enumerate(contours[-1]):
        rock.face((contours[-1][i - 1], p, add(center, (0, height, 0))), stone[-1:] * 3)


def talus(w: World, stone: Shore, banks: Profile) -> None:
    """Gather wave-washed scree below the exposed headlands, leaving inlets between fans."""
    for angle, radius in banks:
        for _ in range(10):
            size = w.random.uniform(0.65, 2.85)
            t = angle + w.random.uniform(-7, 7)
            r = radius + w.random.uniform(-3, 5)
            headland(w, t, r, size, size * 0.76, size * w.random.uniform(0.34, 1.16), stone)


def tidal_arch(w: World) -> None:
    """Trace both edges of an eroded headland from the western pier to the outer stack."""
    outline = (
        (-94, -3, -121, -3),
        (-91, 6, -122, 23),
        (-88, 14, -121, 45),
        (-81, 22, -112, 63),
        (-77, 25, -98, 69),
        (-70, 27, -81, 67),
        (-65, 31, -68, 70),
        (-58, 33, -49, 68),
        (-52, 35, -36, 71),
        (-45, 33, -30, 60),
        (-39, 28, -26, 48),
        (-35, 21, -27, 38),
        (-34, 16, -23, 30),
        (-35, 10, -20, 22),
        (-38, 3, -15, 7),
        (-40, -3, -12, -3),
    )
    # Spend most samples on the exposed outer face. The back wall closes the tunnel.
    section = (
        (0, -11),
        (-0.011, -4),
        (0.012, 3),
        (0, 6),
        (0.033, 8.5),
        (0.064, 9.4),
        (0.093, 9.8),
        (0.15, 10.3),
        (0.22, 11),
        (0.29, 10.7),
        (0.33, 10.3),
        (0.375, 11.1),
        (0.42, 11.6),
        (0.47, 12),
        (0.53, 12),
        (0.595, 11.7),
        (0.68, 11.5),
        (0.78, 11.2),
        (0.9, 10),
        (1, 5),
        (0.96, -8),
        (0.67, -14),
        (0.23, -14),
    )
    rng = Random(751)
    sections = []
    for span, (a, b) in enumerate(itertools.pairwise(outline)):
        n = 11 if 2 <= span <= 11 else 6
        for i in range(n):
            t = (i + rng.uniform(-0.14, 0.14)) / n if i else 0
            x, y, u, v = (s + t * (e - s) for s, e in zip(a, b, strict=True))
            bed = -97 + 2.1 * sin(0.82 * (span + t))
            line = []
            for j, (f, depth) in enumerate(section):
                k = f + 0.039 * sin(1.34 * (span + t) + f) + rng.uniform(-0.006, 0.006)
                px = x + (u - x) * k + rng.uniform(-0.09, 0.09)
                py = y + (v - y) * k + rng.uniform(-0.09, 0.09)
                joint = noise(0.44 * px + py * 0.17, 0.13 * py)
                band = bedding(px, 0.66 * py - 0.4 * px)
                fissure = max(0, -joint - 0.31) + 0.55 * max(0, -band - 0.26)
                p = (px, py, bed + depth + 0.87 * band + 0.39 * joint - fissure)
                shade = (0.92 + 0.13 * joint + 0.25 * band - 0.57 * fissure) * rng.uniform(0.82, 1.14)
                color = (212, 197, 177) if band > -0.26 else (166, 152, 135)
                if j < 5:
                    color = (232, 143, 77) if j < 3 else (230, 179, 110)
                    shade += 0.16 * joint
                line.append((p, tint(color, shade)))
            sections.append(line + line[:1])
    tidal_stone(w.surface(ROCK), sections)
    for px, py, length in ((-78, 25, 10), (-73, 27, 5), (-62, 34, 3), (-49, 35, 2)):
        for _ in range(6):
            root = (px + rng.uniform(-2, 2), py + 3, -89 + rng.uniform(-2, 2))
            tip = add(root, (rng.uniform(-0.5, 0.5), -3 - length * rng.uniform(0.48, 1), 0))
            rod(w, root, tip, rng.uniform(0.12, 0.4), (ROCK, (114, 83, 56)), 0.024, 4)


def tidal_stone(rock: Surface, sections: list[list[tuple[V, RGB]]]) -> None:
    """Keep adjacent slabs watertight and let the common mineral pass smooth their normals."""
    for left, right in itertools.pairwise(sections):
        for j in range(len(left) - 1):
            a, b, c, d = left[j], right[j], right[j + 1], left[j + 1]
            for i, k, m in ((a, b, c), (a, c, d)):
                rock.face((i[0], k[0], m[0]), (i[1], k[1], m[1]))


def sea_stack(w: World, x: float, z: float, h: float, width: float, depth: float, stone: Shore | None = None) -> None:
    """Cut windward cliffs along dipping beds and tighten the waterline into splintered stacks."""
    rng = w.random
    rock = w.surface(ROCK)
    n = max(6, round(width * 1.66))
    profile = ((1.1, -1.6), (1, 0.07), (0.76, h * 0.26), (0.51, h * 0.76), (0.22, h))
    colors = ((49, 48, 46), (142, 142, 126), (84, 74, 68), (164, 121, 99), (191, 167, 145))
    if h > 9:
        profile = (
            *profile[:2],
            (0.92, h * 0.12),
            (0.76, h * 0.23),
            (0.7, h * 0.4),
            (0.67, h * 0.53),
            (0.59, h * 0.57),
            (0.55, h * 0.72),
            (0.56, h * 0.77),
            (0.49, h * 0.92),
            (0.36, h),
        )
        colors = (
            *colors[:2],
            (104, 93, 87),
            (195, 151, 104),
            (150, 128, 122),
            (193, 160, 138),
            (93, 84, 78),
            (161, 128, 105),
            (225, 179, 128),
            (166, 153, 106),
            (117, 110, 62),
        )
    if stone:
        dark, wet, base, vein, cap = stone
        colors = (dark, wet, base, vein, base, vein, base, vein, cap, base, cap) if h > 9 else stone
    columns = []
    for i in range(n):
        bearing = i * tau / n
        a = bearing - 0.44 * cos(bearing) - x / 164
        r = 0.91 + 0.11 * cos(a * 3) + 0.084 * sin(9 * a + x) + rng.uniform(-0.056, 0.056)
        lift = 1 + 0.05 * sin(a * 4) + rng.uniform(-0.036, 0.036)
        fissure = abs(cos(7 * a + 0.3 * x)) ** 8
        shade = (0.93 - 0.35 * fissure - 0.16 * cos(a + 0.55)) * rng.uniform(0.83, 1.21)
        column = []
        for j, (radius, y) in enumerate(profile):
            t = max(0, y / h)
            d = (r - 0.089 * fissure) * radius * rng.uniform(0.94, 1.06)
            dip = 0.2 * (1 - t) * sin(2 * a + x * 0.42)
            angle = a + 0.17 * radius + 0.047 * sin(4 * t + a)
            px = x + width * (cos(angle) * d - 0.23 * (1 - t))
            py = y * lift * (1 + dip)
            p = (px, py, z - sin(angle) * depth * d)
            grain = bedding(px - p[2] * 0.45, py - 0.18 * px)
            sun = 0.27 * max(0, -cos(a)) if j > 1 else 0
            color = tint(colors[j], (shade + sun + grain * 0.49) * rng.uniform(0.85, 1.16))
            column.append((p, color))
        columns.append(column)
    tidal_stone(rock, columns + columns[:1])
    for i, right in enumerate(columns):
        left = columns[i - 1]
        rock.face((left[-1][0], right[-1][0], (x, h, z)), (left[-1][1], right[-1][1], colors[-1]))
        if h > 9 and right[1][0][2] > z:
            anchor, fleck = right[2 + i % 6]
            extent = 1.3 + 1.85 * abs(sin(x + i * 0.7))
            toe = add(anchor, (-0.38 * extent, -extent, -0.69))
            crest = add(anchor, (0.33 * extent, extent, -0.74))
            front = add(anchor, (0, -0.28, 0.94))
            for side in (-1, 1):
                shoulder = add(anchor, (side * 0.95, 0.54, -0.53))
                for triangle in ((toe, shoulder, front), (front, shoulder, crest)):
                    w.face(triangle[::side], (ROCK, fleck), (0.7, 0.94, 1.25))


def copper_dome(w: World, crown: V, r: float, copper: Coat, *, polar: bool = False) -> None:
    metal = w.surface(copper)
    rings = []
    for j, angle in enumerate((0, 0.22, 0.43, 0.64, 0.84, 1.04, 1.26, 1.5)):
        ring = []
        for i in range(28):
            d = direction(i * tau / 28)
            position = add(add(crown, mul(d, 0.96 * r * cos(angle))), (0, 0.84 * r * sin(angle), 0))
            n = unit(add(mul(d, cos(angle)), (0, 1.14 * sin(angle), 0)))
            wear = sin(3 * i + 0.8 * j) + cos(i * 0.66 - j * 1.6)
            hue = (59, 180, 163) if wear + 0.22 * (j - 2) > 0.14 else (241, 143, 59)
            if polar:
                hue = blend((101, 53, 41), (254, 170, 112), 0.4 + 0.25 * wear + 0.18 * sin(0.72 * i))
            ring.append((position, tint(hue, 0.88 - 0.24 * cos(i * tau / 28)), n))
        rings.append(ring)
    for low, high in itertools.pairwise(rings):
        for i in range(28):
            points, hues, normals = zip(low[i - 1], low[i], high[i], high[i - 1], strict=True)
            metal.face(points, hues, normals)
    metal.face([item[0] for item in rings[-1]], [(204, 126, 65)] * 28)
    if r > 3:
        for i in range(0, 28, 4):
            for low, high in itertools.pairwise(rings):
                rod(w, low[i][0], high[i][0], 0.015 * r, BRONZE, n=3)


def observatory(w: World, p: V, r: float) -> None:
    """Copper panels with patina on their rolled edges above an arcaded limestone drum."""
    chalk = ROCK, (255, 237, 193)
    copper: Coat = ("Weathered copper", 0.52, 0.36, (0.081, 0.056, 0.032))
    dark = TILE, (47, 39, 34)
    lathe(
        w,
        p,
        [(-1.38 * r, 1.39 * r), (-0.09 * r, 1.35 * r), (0.18 * r, 1.24 * r), (0.34 * r, r), (1.21 * r, r)],
        chalk,
        20,
    )
    lathe(w, p, [(1.15 * r, 1.055 * r), (1.22 * r, 1.07 * r), (1.28 * r, 1.02 * r)], (ROCK, (202, 163, 124)), 20)
    crown = add(p, (0, 1.27 * r, 0))
    copper_dome(w, crown, r, copper)
    for i in range(16):
        d = direction(i * tau / 16)
        sill = add(add(p, mul(d, r)), (0, r * 0.66, 0))
        rod(w, sill, add(sill, (0, 0.32 * r, 0)), 0.053 * r, dark, n=4)
        if r > 5:
            arcade = add(add(p, mul(d, 1.345 * r)), (0, -0.43 * r, 0))
            lintel = add(arcade, (0, 0.31 * r, 0))
            rod(w, arcade, lintel, 0.085 * r, dark, n=6)
            rod(w, lintel, add(lintel, (0, 0.13 * r, 0)), 0.085 * r, dark, 0.018 * r, 6)
    for side in (-1, 1):
        foot = add(p, (side * r * 0.75, 0, r * 0.79))
        lathe(
            w,
            foot,
            [(-0.64 * r, 0.53 * r), (0.36 * r, 0.25 * r), (1.49 * r, 0.175 * r), (1.59 * r, 0.07 * r)],
            chalk,
            8,
        )
        rod(w, add(foot, (0, 0.73 * r, 0.17 * r)), add(foot, (0, 1.28 * r, 0.17 * r)), 0.052 * r, dark)


def tide_span(w: World, a: V, b: V) -> None:
    """A narrow crossing with bowed deck and twin hanging cables."""
    iron = ROCK, (87, 75, 65)
    side = unit(cross(diff(b, a), Y))
    pairs = []
    for i in range(35):
        t = i / 34
        dip = 4 * t * (1 - t)
        deck = add(add(a, mul(diff(b, a), t)), (0, -6.2 * dip, 0))
        cable = add(deck, (0, 1.3 + 4 * (1 - dip), 0))
        pairs.append((deck, cable))
        for sign in (-1, 1):
            u = mul(side, sign * 0.58)
            rod(w, add(deck, u), add(cable, u), 0.104, iron, n=3)
    for (p, u), (q, v) in itertools.pairwise(pairs):
        rod(w, p, q, 0.29, iron, n=4)
        for sign in (-1, 1):
            offset = mul(side, sign * 0.58)
            rod(w, add(u, offset), add(v, offset), 0.15, iron, n=3)


def tide() -> World:
    w = Panorama(1201, landscape="tide")
    w.part("Estuary / sunset layers")
    haze: Coat = ("Golden mist", 0, 1, (0.068, 0.032, 0.017))
    far = profiles.TIDE_SKYLINE
    ridge(w, far, 165, 0.1, 0.66, (249, 235, 204), (160, 138, 154), coat=haze)
    near = profiles.TIDE_BLUFFS
    ridge(w, near, 154, 0.29, 1.03, (249, 226, 192), (194, 146, 117))
    w.part("Estuary / tidal arch")
    tidal_arch(w)
    w.part("Estuary / fault scarps")
    for shape in profiles.TIDAL_OUTCROPS:
        sea_stack(w, *shape)
    w.part("Estuary / intertidal stacks")
    for x, z, width, scale in profiles.REEFS:
        for _ in range(9):
            r = w.random.uniform(1, 4.3)
            sea_stack(
                w,
                x + w.random.uniform(-width, width),
                z + w.random.uniform(-4, 4),
                w.random.uniform(0.32, scale),
                r,
                r * 0.76,
            )
    w.part("Heliostat / western transit")
    observatory(w, (-16, 16, -119), 3.43)
    w.part("Estuary / meridian dome")
    observatory(w, (77, 27, -93), 6.94)
    observatory(w, (29, 8, -133), 1.64)
    w.part("Estuary / suspension bridge")
    tide_span(w, (-14, 16.8, -117), (74, 28, -89))
    w.part("Estuary / fault scarps")
    sea_stack(w, 77, -81, 21, 15, 9)
    sea_stack(w, -18, -88, 8, 8, 6)
    return w.finish()


def skerry(w: World, p: V, r: float) -> None:
    """Hanging limestone outcrop marked by weathering, roots and a crown of dwarf fir."""
    rng = w.random
    n = 23
    rays = [mul(direction(tau * i / n), rng.uniform(0.82, 1.15)) for i in range(n)]
    levels = ((-2.58, 0.09), (-1.66, 0.29), (-1.41, 0.45), (-1.08, 0.4), (-0.48, 0.89), (-0.15, 0.76), (0, 0.56))
    rock = (78, 91, 103)
    colors = (rock, (103, 113, 120), rock, (149, 153, 142), (95, 110, 102), (53, 89, 61), (65, 110, 66))
    bands = []
    for y, rad in levels:
        ring = []
        for v in rays:
            h = y + rng.uniform(-0.26, 0.26) * min(1, -2.1 * y)
            scale = rad * (1 + 0.34 * bedding(5 * v[0], 3 * h))
            ring.append(add(p, mul((scale * v[0] + y * 0.11, h, v[2] * scale * 0.79), r)))
        bands.append(ring)
    for j, (lo, hi) in enumerate(itertools.pairwise(bands)):
        w.span(lo, hi, (ROCK, colors[j]), (0.73, 1), split=True)
    for i, v in enumerate(bands[-1]):
        w.face((p, bands[-1][i - 1], v), (ROCK, colors[-1]))
        if i % 3 == 0:
            hemlock(w, add(p, mul(rays[i], 0.43 * r)), rng.uniform(0.44, 1) * r)
    root = add(p, (-0.28 * r, -2.82 * r, 0))
    for j, v in enumerate(bands[0]):
        w.face((root, v, bands[0][j - 1]), (ROCK, rock))


def sail_pavilion(w: World, p: V, r: float) -> None:
    """Stretch curved fabric panels from a high, off-centre mast to a colonnaded terrace."""
    lathe(w, p, [(-r, 0.9 * r), (-0.14 * r, r), (-0.08 * r, 1.16 * r), (0, 1.18 * r)], (ROCK, (97, 112, 89)), 24)
    orbit(w, p, Y, 1.15 * r, 0.16 * r, 0.07 * r, PEARL, n=36)
    for i in range(14):
        a = i * tau / 14
        out = direction(a)
        footing = add(p, add(mul(out, 1.08 * r), (0, -0.26 * r, 0)))
        pillar = add(footing, mul(direction(a + pi / 2), -0.24 * r))
        rod(w, add(pillar, (0, -r, 0)), pillar, 0.051 * r, PEARL, n=6)
        orbit(w, footing, out, 0.245 * r, 0.071 * r, 0.054 * r, PEARL, 0, pi, 10)
    eave = add(p, (0, 0.48 * r, 0))
    orbit(w, eave, Y, r, 0.21 * r, 0.075 * r, PEARL, n=36)
    for j in range(12):
        foot = add(p, mul(direction(j * tau / 12), r))
        lathe(w, foot, [(0, 0.055 * r), (0.32 * r, 0.027 * r), (0.48 * r, 0.092 * r)], PEARL, 8)
    crown = add(p, (-0.58 * r, 1.62 * r, 0))
    rod(w, add(p, (-0.58 * r, 0, 0)), add(crown, (0, 0.16 * r, 0)), 0.015 * r, GOLD)
    for panel in range(8):
        seams = []
        for i in range(6):
            a = (panel + i / 5) * tau / 8
            corner = add(eave, mul(direction(a), r * (1.17 - 0.09 * sin(pi * i / 5))))
            seam = []
            for j in range(6):
                t = j / 6
                lift = t**2 * (1.1 * r + 0.15 * r * sin(pi * i / 5))
                seam.append(add(corner, ((crown[0] - corner[0]) * t, lift, (crown[2] - corner[2]) * t)))
            seams.append(seam)
        for left, right in itertools.pairwise(seams):
            for j in range(5):
                w.face((left[j], right[j], right[j + 1]), PEARL, (1.22, 1.05, 1.12))
                w.face((left[j], right[j + 1], left[j + 1]), PEARL, (1.22, 1.12, 1.24))
            w.face((left[-1], right[-1], crown), PEARL)
        for u, v in itertools.pairwise([*seams[0], crown]):
            rod(w, u, v, r * 0.011, GOLD, n=3)


def cloud() -> World:
    w = Panorama(1202, landscape="cloud")
    w.part("Updraft / distant escarpment")
    horizon = profiles.CLOUD_HORIZON
    haze: Coat = ("Marine haze", 0, 1, (0.031, 0.055, 0.074))
    ridge(w, horizon, 161, 0.12, 1.52, (144, 164, 183), (62, 80, 90), coat=haze)
    near = profiles.CLOUD_FOOTHILLS
    ridge(w, near, 146, 0.32, 1.02, (99, 110, 132), (25, 45, 59), coat=haze)
    w.part("Lagoon / limestone bluffs")
    cliff = profiles.CLOUD_LEDGE
    crag(w, cliff, 117, 0.45, 0.8, "karst")
    for angle, h in ridge_samples(cliff, 117, 1.06, 0.8):
        if 0.06 < angle < 1 and w.random.random() < 0.55:
            peak = escarpment(angle, max(0.6, h), 117, 0.45, "karst")[-1][0]
            hemlock(w, add(peak, (0, -0.64, 0)), w.random.uniform(3.2, 8.9))
    karst = ((50, 76, 80), (132, 154, 138), (74, 101, 102), (113, 132, 111), (40, 100, 79))
    for shape in profiles.LAGOON_SPURS:
        headland(w, *shape, karst)
    talus(w, karst, ((-48, 86), (-36, 91), (21, 102), (43, 90)))
    w.part("Lagoon / windward grove")
    for deg, distance, height in profiles.LAGOON_GROVE:
        for _ in range(4):
            t = radians(deg + w.random.uniform(-3, 3))
            hemlock(w, (distance * sin(t), 1.6, -distance * cos(t)), height * w.random.uniform(0.63, 1.14))
    w.part("Updraft / hanging gardens")
    for x, y, z, r in ((-43, 45, -124, 7.4), (-73, 31, -127, 2.5), (-18, 38, -137, 1.7), (-101, 34, -17, 5)):
        skerry(w, (x, y, z), r)
    w.part("Sanctuary / west sail")
    sail_pavilion(w, (38, 9, -112), 8)
    w.part("Terraces / high sail")
    sail_pavilion(w, (76, 21, -87), 12)
    for i in range(4):
        x = 43 + 8 * i
        foot = (x, 7.2 + 2.8 * i, -105 + 3 * i)
        orbit(w, foot, Z, 4.12, 0.78, 1.1, PEARL, 0, pi, 18)
        rod(w, add(foot, (-4, -11, 0)), add(foot, (-4, 0, 0)), 0.68, PEARL)
        rod(w, add(foot, (-4, 3.2, -1.5)), add(foot, (4, 6, 1.5)), 0.58, PEARL, n=5)
    w.part("Lagoon / plunge pools")
    cascade(w, -12, 5.2, 2.5)
    cascade(w, 26, 11, 1.6)
    cascade(w, 46, 19, 2.3)
    for x, z, h, width in ((61, -80, 9, 11), (74, -80, 13, 9), (-77, -65, 7, 9), (25, -106, 5, 9)):
        sea_stack(w, x, z, h, width, 8, karst)
    return w.finish()


def ridge_samples(profile: Profile, seed: int, roughness: float, spacing: float) -> list[tuple[float, float]]:
    """Displace the saddles at successively smaller scales, preserving authored peaks."""
    rng = Random(seed)
    line: list[tuple[float, float]] = []

    def divide(a: float, h: float, b: float, k: float) -> None:
        if b - a <= spacing:
            line.append((radians(a), h))
            return
        f = rng.uniform(0.39, 0.61)
        angle = a + (b - a) * f
        height = h + (k - h) * f + rng.uniform(-1, 1) * roughness * (b - a) ** 0.67
        divide(a, h, angle, height)
        divide(angle, height, b, k)

    for x, y in itertools.pairwise(profile):
        divide(*x, *y)
    line.append((radians(profile[-1][0]), profile[-1][1]))
    return line


def ridge(
    w: World,
    profile: Profile,
    radius: int,
    slope: float,
    roughness: float,
    foot: RGB,
    crest: RGB,
    *,
    valley: bool = False,
    coat: Coat = ROCK,
) -> None:
    """Grade the low passes and connect the far skyline to its reverse slopes."""
    surface = w.surface(coat)
    sections = []
    for t, height in ridge_samples(profile, radius, roughness, 0.86):
        h = max(0.4, height)
        u = t * radius
        base = tint(foot, 0.57 + 0.43 * min(1, abs(t) / 0.34) if valley else 1.0)
        vein = noise(0.13 * u, 0.09 * h)
        angular = 0.15 * vein + 0.08 * bedding(u, height)
        section = []
        for y, color, twist in (
            (-2, base, 0.0),
            (h * (0.45 + 0.14 * vein), tint(blend(base, crest, 0.55), 1 + angular), 0.04),
            (h, tint(crest, 1 + 0.6 * angular), 0.0),
        ):
            angle = t + twist * sin(8 * t) * min(0.12, h * 0.002)
            r = radius + y * slope
            section.append(((r * sin(angle), y, -r * cos(angle)), color, unit((-sin(angle), slope, cos(angle)))))
        sections.append(section)
    for left, right in itertools.pairwise(sections):
        for j in range(len(left) - 1):
            points, colors, normals = zip(left[j], right[j], right[j + 1], left[j + 1], strict=True)
            surface.face(points, colors, normals)
    if radius >= 159:
        watershed(w, [(s[-1][0], s[-1][1]) for s in sections], GLACIAL if valley else ROCK)


def crag(w: World, profile: Profile, radius: int, slope: float, spacing: float, material: str) -> None:
    """Join displaced sections with a varying diagonal so the erosion does not form a grid."""
    surface = w.surface(ROCK if material == "karst" else GLACIAL)
    sections = []
    for t, height in ridge_samples(profile, radius, 1.06, spacing):
        vertices = escarpment(t, max(0.6, height), radius, slope, material)
        sections.append([(p, tint(c, s)) for p, c, s in vertices])
    for left, right in itertools.pairwise(sections):
        for j, (p, q) in enumerate(itertools.pairwise(left)):
            a, b = right[j], right[j + 1]
            triangles = ((p, a, q), (a, b, q)) if p[0][1] < a[0][1] else ((p, a, b), (p, b, q))
            for corners in triangles:
                positions, colors = zip(*corners, strict=True)
                surface.face(positions, colors)


def icefield(w: World) -> None:
    """Receding snowfields with a saddle between an overhang and tidewater glacier."""
    w.part("Boreal / divide")
    skyline = profiles.BOREAL_DIVIDE
    ridge(w, skyline, 164, 0.12, 0.65, (124, 167, 162), (64, 86, 111), valley=True, coat=GLACIAL)

    w.part("Boreal / snowfields")
    peaks = profiles.BOREAL_PEAKS
    crag(w, peaks, 136, 0.39, 0.83, "peak")
    w.part("Boreal / moraine")
    foothills = profiles.BOREAL_MORAINE
    crag(w, foothills, 117, 0.65, 1.42, "moraine")

    w.part("Boreal / tidewater glacier")
    upper = profiles.GLACIER_HEAD
    crag(w, upper, 123, 0.56, 0.48, "ice")
    crag(w, profiles.GLACIER_TOE, 94, 0.49, 0.39, "ice")
    w.part("Boreal / sea cliffs")
    bluff = profiles.FJORD_WEST
    crag(w, bluff, 90, -0.06, 0.62, "gneiss")
    gneiss = ((25, 57, 71), (57, 79, 97), (34, 44, 51), (65, 71, 78), (176, 196, 214))
    for shape in profiles.FJORD_SPURS:
        headland(w, *shape, gneiss)
    talus(w, gneiss, ((-48, 83), (-38, 84), (-31, 88), (37, 91), (46, 86)))
    for x, z, h, width, depth in (
        (-82, -49, 42, 14, 9),
        (-72, -58, 23, 10, 8),
        (-79, -42, 12, 8, 6),
        (80, -83, 25, 17, 14),
        (74, -82, 21, 14, 13),
        (57, -99, 10, 12, 9),
    ):
        sea_stack(w, x, z, h, width, depth, gneiss)
    right = profiles.FJORD_EAST
    crag(w, right, 97, 0.37, 0.62, "cliff")
    w.part("Boreal / hanging ice")
    for _ in range(19):
        t = radians(w.random.uniform(-60, -49))
        h = w.random.uniform(30.4, 33.2)
        p = (87 * sin(t), h, -87 * cos(t))
        rod(
            w,
            p,
            add(p, (0, -w.random.uniform(1, 7), 0)),
            w.random.uniform(0.12, 0.37),
            (ROCK, (100, 146, 167)),
            0.024,
            4,
        )


def brash_ice(w: World, angle: float, distance: float, size: float) -> None:
    """A broken tongue of glacial ice with a submerged foot and a snow crust."""
    rng = w.random
    for _ in range(10):
        t = angle + rng.uniform(-0.1, 0.1)
        radius = distance + rng.uniform(-4, 4)
        scale = size * (1 - 5 * abs(t - angle)) * rng.uniform(0.24, 0.59)
        p = (radius * sin(t), -0.5, -radius * cos(t))
        up = unit((rng.uniform(-0.78, 0.65), 1, rng.uniform(-0.36, 0.54)))
        u = unit(cross(up, Z))
        v = cross(up, u)
        rays = [mul(direction(i * tau / 6, u, v), scale * rng.uniform(0.15, 0.49)) for i in range(6)]
        base = [add(p, ray) for ray in rays]
        crown = add(p, mul(up, scale))
        lip = [add(add(crown, mul(ray, 0.7)), mul(up, rng.uniform(-0.36, -0.12) * scale)) for ray in rays]
        ice = tint((74, 145, 153), rng.uniform(0.7, 1.15))
        w.span(base, lip, (ROCK, ice), (0.32, 0.9), split=True)
        for i in range(6):
            w.face((lip[i - 1], lip[i], crown), (ROCK, (149, 185, 190)), (0.69, 0.65, 1))


def meridian_dome(w: World, base: V, r: float) -> None:
    """Copper dome on a rock socket, a meridian rib and small lit bays beneath the drum."""
    stone = ROCK, (63, 62, 67)
    lathe(
        w,
        base,
        [(-2.35 * r, 1.53 * r), (-0.18 * r, 1.41 * r), (-0.065 * r, 1.46 * r), (0, 1.42 * r)],
        (ROCK, (93, 101, 113)),
        24,
    )
    lathe(w, base, [(0, 1.12 * r), (0.12 * r, 1.04 * r), (0.48 * r, 1.04 * r)], stone, 26)
    spring = add(base, (0, 0.49 * r, 0))
    orbit(w, spring, Y, 1.045 * r, 0.16 * r, 0.055 * r, MOON, n=32)
    copper_dome(w, spring, r, GILT, polar=True)
    orbit(w, base, Y, 1.41 * r, 0.09 * r, 0.06 * r, (ROCK, (214, 218, 229)), n=28)
    for i in range(18):
        t = i * tau / 18
        mid = add(add(base, mul(direction(t), 1.05 * r)), (0, r * 0.16, 0))
        half = mul(direction(t + pi / 2), 0.071 * r)
        a, b = diff(mid, half), add(mid, half)
        w.face((a, b, add(b, mul(Y, 0.19 * r)), add(a, mul(Y, 0.19 * r))), HONEY)
        post = add(base, mul(direction(t), 1.39 * r))
        rod(w, post, add(post, (0, 0.15 * r, 0)), 0.014 * r, MOON, n=4)
    orbit(w, add(base, (0, 0.15 * r, 0)), Y, 1.39 * r, 0.025 * r, 0.026 * r, MOON, n=22)


def aurora() -> World:
    w = Panorama(1203, landscape="aurora")
    icefield(w)
    w.part("Sidereal clock / meridian observatory")
    meridian_dome(w, (56, 10.4, -107), 5.7)
    w.part("Boreal / upper station")
    meridian_dome(w, (80, 25, -83), 4.5)
    w.part("Boreal / drift ice")
    for t, r, h in profiles.DRIFT_ICE:
        brash_ice(w, t, r, h)
    return w.finish()


def hemlock(w: World, p: V, h: float) -> None:
    """Overlapping radial sprays droop at the tips, opening gaps in the lower crown."""
    rng = w.random
    sway = mul(direction(tau * rng.random()), h * 0.025)
    stem = add((0, h, 0), sway)
    rod(w, add(p, (0, -2.5, 0)), add(p, stem), 0.017 * h, (ROCK, (58, 50, 35)), 0.002 * h, 4)
    color = rng.choice(((39, 65, 49), (49, 77, 49), (66, 85, 42), (39, 70, 52)))
    width = h * rng.uniform(0.12, 0.19)
    old_growth = h >= 29
    count = 213 if old_growth else 85 if h > 20 else 28
    foliage = w.surface(ROCK)
    for i in range(count):
        f = (i + 0.3) / count
        angle = i * 2.4 + rng.uniform(-0.23, 0.23)
        ray = direction(angle)
        reach = width * rng.uniform(0.54, 1.49) * (1.0 - f) ** 0.52
        shoulder = add(p, mul(stem, 0.24 + 0.76 * f))
        outer = add(shoulder, mul(ray, reach))
        drop = rng.uniform(0.22, 0.79)
        tip = add(outer, (0, -drop * reach, 0))
        side = mul(cross(Y, ray), rng.uniform(0.31, 0.68) * reach * (0.47 if old_growth else 1))
        sag = drop * 0.56 + 0.17 if old_growth else 0.72
        midpoint = add(add(shoulder, mul(ray, reach * 0.6)), (0, -reach * sag, 0))
        shade = tint(color, 0.56 + f * 0.37)
        fresh = tint(color, 0.96 + f * 0.48)
        leaf = tint(color, rng.uniform(0.78, 1.29))
        foliage.face((shoulder, diff(midpoint, side), tip), (shade, leaf, fresh))
        foliage.face((shoulder, tip, add(midpoint, side)), (shade, fresh, leaf))


def redcedar(w: World, p: V, h: float) -> None:
    """Fluted roots flow into the trunk, then break into irregular fans along the leader."""
    rng = w.random
    drift = mul(direction(rng.uniform(0, tau)), h * 0.087)
    bend = mul(cross(Y, drift), 0.57)

    def leader(t: float) -> V:
        return add(add(p, (0, t * h, 0)), add(mul(drift, t), mul(bend, sin(4.1 * t))))

    tree = w.surface(ROCK)
    prev = []
    for t, radius in ((-0.36, 0.092), (0.045, 0.059), (0.21, 0.032), (0.41, 0.025), (0.73, 0.018), (1, 0.004)):
        ring = []
        for i in range(10):
            angle = i * tau / 10 + 0.26 * t
            r = radius * h * (1 + (0.52 if t < 0.1 else 0.11) * cos(5 * angle))
            q = add(leader(t), mul(direction(angle), r))
            bark = (71, 76, 39) if t <= 0.05 else (109, 73, 43)
            ring.append((q, tint(bark, rng.uniform(0.69, 1.15) * (0.89 + 0.24 * cos(5 * angle)))))
        if prev:
            for i in range(10):
                for tri in ((prev[i - 1], prev[i], ring[i]), (prev[i - 1], ring[i], ring[i - 1])):
                    pos, colors = zip(*tri, strict=True)
                    tree.face(pos, colors)
        prev = ring
    for i in range(14):
        t = 0.19 + i * 0.057 + rng.uniform(-0.018, 0.018)
        ray = direction(i * 2.39 + rng.uniform(-0.69, 0.69))
        side = cross(Y, ray)
        reach = h * rng.uniform(0.118, 0.198) * (1.16 - t * 0.61)
        base = leader(t)
        limb = add(mul(ray, reach), (0, reach * rng.uniform(0.08, 0.61), 0))
        end = add(base, limb)
        elbow = add(add(base, mul(limb, 0.55)), add(mul(side, rng.uniform(-0.21, 0.21) * reach), (0, -reach * 0.17, 0)))
        bark_paint: Paint = ROCK, (93, 72, 42)
        rod(w, base, elbow, h * 0.009, bark_paint, h * 0.005, 3)
        rod(w, elbow, end, h * 0.005, bark_paint, 0.033, 3)
        for j in range(6):
            s = (j + 1) / 3
            start = add(base, mul(diff(elbow, base), s)) if s <= 1 else add(elbow, mul(diff(end, elbow), s - 1))
            off = rng.uniform(0.33, 0.95) * (-1 if j % 2 else 1)
            span = h * rng.uniform(0.047, 0.087)
            leaf = tint((92, 126, 64), rng.uniform(0.83, 1.45))
            last = start
            for k in range(6):
                d = direction(off + (k - 2.5) * 0.25, ray, side)
                length = span * rng.uniform(0.43, 1.35) * (0.74 if k % 2 else 1)
                drop = length * (rng.uniform(0.21, 0.89) + 0.17 * abs(k - 2.5))
                tip = add(add(start, mul(d, length)), (0, -drop, 0))
                if k:
                    tree.face((start, last, tip), ((24, 46, 29), tint(leaf, 0.73), leaf))
                last = tip
            if j == 5 and i % 2 == 0:
                low = last
                for segment in range(3):
                    high = low
                    low = add(high, (0.14 * sin(i + segment), -0.44 * span, 0.15 * cos(i)))
                    edge = mul(side, 0.067 * span)
                    tree.face((high, add(low, edge), low), ((64, 85, 37), leaf, (91, 116, 53)))


def treeline(w: World, slopes: Profile) -> None:
    """Small overlapping crowns follow the distant drainage divides."""
    surface = w.surface(ROCK)
    for t, h in ridge_samples(slopes, 133, 1.26, 0.8):
        if abs(t) > 1.04:
            continue
        ray = (sin(t), 0, -cos(t))
        side = (cos(t), 0, sin(t))
        for dx in (-0.37, 0.37):
            high = w.random.uniform(0.21, 2.32)
            p = add(add(mul(ray, 132 + h * 0.58), mul(side, dx)), (0, h, 0))
            root = add(p, (0, -2.3, 0))
            leaf = tint((42, 78, 68), 1.12 - 0.08 * high)
            top = add(add(p, mul(side, 0.18 * sin(h))), (0, high, 0))
            surface.face((diff(root, side), add(root, side), top), (leaf, leaf, (55, 84, 65)))


def tufa_offset(t: float) -> float:
    return 6 * sin(8 * t + 1.6) + 2.3 * sin(23 * t)


def karst_bank(w: World, profile: Profile) -> None:
    """Moss on ledges, exposed limestone in the cut, wet and undercut at lake level."""
    rng = w.random
    shore = []
    for i, (t, height) in enumerate(ridge_samples(profile, 112, 0.79, 0.84)):
        if abs(t) > 1.04 and i % 6:
            continue
        h = max(0.8, height)
        r = 112 + tufa_offset(t)
        dry = not (-0.54 < t < -0.35 or 0.28 < t < 0.44)
        slope = (1 + 0.39 * sin(17 * t)) if dry else 0.16
        section = []
        for y, spread, tone in (
            (-1, -7, (23, 38, 32)),
            (0.1, -5.7, (45, 61, 45)),
            (0.16 * h, -4.6, (65, 82, 39)),
            (0.24 * h, -3.9, (47, 57, 40)),
            (0.44 * h, -3.8, (103, 100, 80)),
            (0.48 * h, -3.5, (61, 75, 41)),
            (0.52 * h, -2.2, (47, 60, 39)),
            (0.76 * h, -1.3, (78, 81, 58)),
            (0.84 * h, -1.4, (59, 77, 43)),
            (h, 0, (81, 100, 49)),
            (h * 0.63, 9, (52, 76, 47)),
            (-1.6, 14, (42, 68, 51)),
        ):
            fold = sin(21 * t + y * 0.29) + 0.53 * sin(49 * t - y * 0.54)
            lift = y + min(h, 12) * (1 - y / h) * y / h * 0.42 * fold if 0 < y < h else y
            relief = slope * (spread + fold * 1.45) if spread < 0 else spread
            angle = t + (0.009 * sin(24 * t + 0.33 * y) + 0.007 * cos(0.47 * y)) * sin(y * pi / h)
            ray = (sin(angle), 0, -cos(angle))
            pos = add(mul(ray, r + relief + rng.uniform(-0.39, 0.39)), (0, lift, 0))
            light = 0.85 + 0.16 * fold + 0.17 * sin(85 * t + 0.86 * y)
            section.append((pos, tint(tone, light * rng.uniform(0.69, 1.28))))
        shore.append(section)
        if -0.91 < t < 0.92 and dry and rng.random() < 0.44:
            tree = rng.uniform(5, 14) * min(1, 0.33 + 3 * abs(t))
            hemlock(w, section[9][0], tree)
    surface = w.surface(ROCK)
    for left, right in itertools.pairwise(shore):
        for j in range(len(left) - 1):
            for tri in ((left[j], right[j], right[j + 1]), (left[j], right[j + 1], left[j + 1])):
                xyz, colors = zip(*tri, strict=True)
                surface.face(xyz, colors)


def cascade(w: World, bearing: float, height: float, half_width: float) -> None:
    """Split rivulets accelerate away from the lip, throwing spray onto the plunge pool."""
    rng = w.random
    spray = w.surface(("Tufa spray", 0.0, 0.37, (0.035, 0.048, 0.055)))
    for _ in range(round(half_width * 11)):
        t = radians(bearing + rng.uniform(-half_width, half_width))
        ray = (sin(t), 0, -cos(t))
        side = (cos(t), 0, sin(t))
        r = 112 + tufa_offset(t)
        drift = rng.uniform(-1.25, 1.25)
        width = rng.uniform(0.065, 0.39)
        shade = rng.uniform(0.48, 0.93)
        course = []
        for f, reach in ((0, -1.6), (0.01, 0.5), (0.1, 1.55), (0.41, 2.6), (0.52, 4.4), (0.92, 6.7), (1.04, 7.1)):
            center = add(
                add(mul(ray, r - reach + 0.34 * drift), mul(side, (drift + 1.15) * f)), (0, (1 - f) * height, 0)
            )
            span = width * (1 + 0.88 * f + 0.4 * sin(15 * f + drift))
            color = tint((181, 213, 206), shade * rng.uniform(0.8, 1.18))
            course.append((add(center, mul(side, -span)), add(center, mul(side, span)), color))
        for (a, b, u), (c, d, v) in itertools.pairwise(course):
            spray.face((c, d, b, a), (v, v, u, u))
        p = add(mul(ray, r - 7.3), mul(side, drift + 1.15))
        for _ in range(3):
            center = add(p, mul(ray, rng.uniform(-2.25, 0.85)))
            edge = mul(side, rng.uniform(0.4, 1.6))
            top = add(center, (0, rng.uniform(0.14, 1.55), 0))
            foam = (179, 212, 198)
            spray.face((diff(center, edge), add(center, edge), top), (foam, foam, (143, 177, 169)))


def aqueduct(w: World) -> None:
    """A broken channel traverses the notch above the springs."""
    stone = ROCK, (108, 105, 83)
    for i in range(5):
        x = -78 + i * 13
        top = 23.3 + 1.3 * i
        lathe(w, (x, 0, -123), ((0, 2.18), (top - 1.2, 1.04), (top - 0.5, 1.52), (top, 1.49)), stone, 6)
        n = 4 if i == 4 else 11
        span = pi * n / 11
        orbit(w, (x + 6.5, top, -123), Z, 6.5, 1.33, 2.5, stone, pi - span, span, n)
        end = x + (4.3 if i == 4 else 13)
        a, b = (x - 0.9, top + 7.1, -123), (end, top + 8.4, -123)
        rod(w, a, b, 1.37, stone, n=4)
        rod(w, add(a, Y), add(b, Y), 0.48, (ROCK, (55, 78, 38)), n=4)
        for _ in range(7):
            p = add(a, (w.random.uniform(0, end - x), 0.9, 1.13))
            rod(w, p, add(p, (0.18, -w.random.uniform(1, 4), 0.48)), 0.24, (ROCK, (49, 73, 39)), 0.018, 3)


def conservatory(w: World, center: V, size: float) -> None:
    """Bronze ribs, smoky panes and warm light inside the lakeside glasshouse."""
    stone = ROCK, (137, 126, 98)
    frame = GILT, (95, 81, 51)
    lathe(w, center, ((-6, 1.1 * size), (0, 1.08 * size), (0.2, size)), stone, 16)
    eave = 1.12 * size
    lathe(w, center, ((0, size * 0.88), (eave, size * 0.88)), (TILE, (63, 73, 57)), 16)
    lathe(w, center, ((eave - 0.42, size), (eave, 1.08 * size)), stone, 16)
    roof = [(eave + size * sin(a), size * cos(a)) for a in (0, 0.35, 0.66, 0.99, 1.31)]
    lathe(w, center, roof, (TILE, (87, 116, 109)), 16)
    for height, radius in (roof[1], roof[3]):
        orbit(w, add(center, mul(Y, height)), Y, radius, 0.21, 0.15, frame, n=16)
    for j in range(16):
        d = direction(tau * j / 16)
        p = add(center, mul(d, size))
        rod(w, p, add(p, mul(Y, eave)), 0.25, stone if j % 2 else frame, n=5)
        if j % 3 and d[2] > -0.8:
            light = add(center, mul(direction(tau * (j + 0.5) / 16), size * 0.9))
            rod(w, add(light, (0, 1, 0)), add(light, (0, eave - 0.83, 0)), 0.31, HONEY, n=4)
        arc = [add(add(center, mul(Y, h)), mul(d, r + 0.04)) for h, r in roof]
        for a, b in itertools.pairwise(arc):
            rod(w, a, b, 0.12, frame, n=3)
    lathe(
        w,
        center,
        ((2 * size, 1.9), (2 * size + 1.75, 1.61), (2 * size + 1.9, 1.92), (2 * size + 2.45, 0.17)),
        frame,
        10,
    )


def orangery(w: World) -> None:
    """A barrel-vaulted winter garden and steps set into the west side of the rotunda."""
    stone = ROCK, (129, 119, 91)
    bronze = GILT, (74, 73, 56)
    for j in range(9):
        x = 45 + j * 2.4
        post = (x, 2.2, -71.9)
        rod(w, post, (x, 8.7, -71.9), 0.18, bronze, n=4)
        orbit(w, (x, 8.2, -75), X, 3.12, 0.22, 0.19, bronze, pi, pi, 10)
        if j == 8:
            break
        for lo, hi, tone in ((-1, 3.25, stone), (3.25, 8.2, (TILE, (57, 72, 55)))):
            w.face(((x, lo, -72), (x + 2.4, lo, -72), (x + 2.4, hi, -72), (x, hi, -72)), tone, (0.55, 0.83, 0.97, 1.1))
        for k in range(10):
            a, b = k * pi / 10, (k + 1) * pi / 10
            p, q = (x, 8.2 + 3 * sin(a), -75 + 3 * cos(a)), (x, 8.2 + 3 * sin(b), -75 + 3 * cos(b))
            run = (2.4, 0, 0)
            shade = 0.76 + 0.4 * sin(0.9 * j + k * 0.55)
            w.face((p, add(p, run), add(q, run), q), (TILE, (101, 132, 128)), (0.54, 0.71, shade, 0.72))
        if j % 3 != 0:
            rod(w, (x + 1.2, 4, -71.88), (x + 1.2, 6.4, -71.88), 0.42, HONEY, n=4)
        w.face(((x + 2.4, -1, -78), (x, -1, -78), (x, 8.2, -78), (x + 2.4, 8.2, -78)), (TILE, (42, 56, 42)))
    w.face(((45, -1, -78), (45, -1, -72), (45, 8.2, -72), (45, 8.2, -78)), (TILE, (72, 90, 78)))
    w.face([(45, 8.2 + 3 * sin(j * pi / 10), -75 + 3 * cos(j * pi / 10)) for j in range(11)], (TILE, (74, 101, 91)))
    for y in (3.25, 5.8, 8.2):
        rod(w, (45, y, -71.83), (64, y, -71.83), 0.13, bronze, n=4)
    for j in range(11):
        y, z = 3.35 - j * 0.31, -71.4 + j * 0.48
        rod(w, (45, y, z), (50, y, z), 0.41, stone, n=4)


def forest_bank(w: World) -> None:
    moss = ((27, 38, 33), (47, 51, 39), (67, 65, 48), (43, 63, 35), (73, 88, 51))
    for shape in profiles.MOSSY_SPURS:
        headland(w, *shape, moss)
    for d, r, y, h in profiles.CEDARS:
        t = radians(d)
        p = (r * sin(t), y, -r * cos(t))
        redcedar(w, p, h)
        for _ in range(2):
            hemlock(w, add(p, (w.random.uniform(-6, 6), -1, w.random.uniform(-3, 3))), w.random.uniform(5, 12))
    for d, r, h in ((-51, 83, 3.2), (-37, 81, 1.55), (35, 81, 1.4), (48, 86, 2.25)):
        headland(w, d, r, 4.6, 2.9, h, moss)
        t = radians(d + w.random.uniform(-1.1, 1.1))
        hemlock(w, (r * sin(t), h * 0.67, -r * cos(t)), w.random.uniform(1.4, 4.9))
    talus(w, moss, ((-56, 85), (-47, 82), (-33, 82), (33, 84), (49, 85)))


def forest() -> World:
    w = Panorama(1204, landscape="forest")
    w.part("Ravine / mist")
    summits = profiles.FOREST_CREST
    ridge(w, summits, 159, 0.14, 0.85, (176, 191, 177), (103, 129, 133))
    w.part("Ravine / headwaters")
    slopes = profiles.FOREST_SLOPES
    ridge(w, slopes, 133, 0.58, 1.26, (130, 158, 133), (42, 78, 68))
    w.part("Grove / travertine")
    shelf = profiles.TRAVERTINE
    karst_bank(w, shelf)
    w.part("Verdant canopy / old growth")
    for x, y, z, h in ((-58, 22, -97, 21), (-33, 9, -109, 16), (53, 12, -104, 24), (64, 13, -98, 19)):
        hemlock(w, (x, y, z), h)
    foam: Coat = ("Tufa spray", 0.0, 0.54, (0.021, 0.044, 0.048))
    w.part("Grove / upper falls")
    forest_falls(w.surface(ROCK), w.surface(foam), tufa_offset)
    w.part("Orchard / spring")
    forest_falls(w.surface(ROCK), w.surface(foam), tufa_offset, east=True)
    w.part("Grove / littoral")
    treeline(w, slopes)
    forest_bank(w)
    w.part("Grove / aqueduct")
    aqueduct(w)
    w.part("Grove / glasshouse")
    conservatory(w, (66, 4.5, -73), 6.8)
    orangery(w)
    return w.finish()


ASH: Coat = ("Volcanic ash", 0, 0.98, (0.064, 0.022, 0.021))
OBSIDIAN: Coat = ("Vitreous basalt", 0.21, 0.51, (0.039, 0.015, 0.029))
HOT: Paint = ("Basalt fissure", 0.09, 0.52, (1.0, 0.073, 0.007)), (255, 83, 15)
CORE: Paint = ("Fire opal", 0.065, 0.34, (1.0, 0.36, 0.019)), (255, 180, 26)


def vent(w: World, p: V, r: float, h: float) -> None:
    """A breached cinder cone. Exposed melt follows the folds of the rock down to the delta."""
    n, levels = 144, 22
    bands = []
    for j in range(levels + 1):
        t = j / levels
        ring = []
        for i in range(n):
            a = tau * i / n
            phase = 9 * t + 2 * sin(4 * a)
            angle = a + 0.074 * sin(phase) + 0.022 * cos(18 * t + 3 * a)
            fold = 0.09 * sin(3 * a) + 0.04 * cos(8 * a - t) + 0.016 * sin(19 * a + t)
            height = h * t * (0.43 + 0.57 * t)
            d = r * (1 - 0.79 * t) * (1 + fold)
            y = height * (0.978 + 0.068 * sin(3 * a) + 0.045 * cos(8 * a + t)) - 1.5
            y -= 3.9 * t**5 * max(0, cos(a + 1.53)) ** 11
            point = add(p, (d * cos(angle) - 6.3 * t, y, -d * sin(angle)))
            normal = unit((cos(angle), 0.79 * r / (h * (0.43 + 1.14 * t)), -sin(angle)))
            shade = 0.89 + 0.19 * sin(19 * a - t) + 0.14 * cos(41 * a + t) + w.random.uniform(-0.14, 0.15)
            fissure = max(0.0, cos(12 * a + 1.8 * t)) ** 7
            color = tint((round(90 + 120 * t**5 + 38 * fissure), 74, 68), shade)
            ring.append((point, normal, color))
        bands.append(ring)
    rock = w.surface(OBSIDIAN)
    vein = ASH, (202, 65, 24)
    for j, (bottom, top) in enumerate(itertools.pairwise(bands)):
        for i in range(n):
            corners = (bottom[i - 1], bottom[i], top[i], top[i - 1])
            if channel(w, i, j, tuple(row[0] for row in corners), vein, HOT, CORE):
                continue
            for k in (1, 2):
                points, normals, colors = zip(corners[0], corners[k], corners[k + 1], strict=True)
                face = unit(cross(diff(points[1], points[0]), diff(points[2], points[0])))
                smooth = [v if sum(x * y for x, y in zip(v, face, strict=True)) > 0.953 else face for v in normals]
                rock.face(points, colors, smooth)
    w.part("Furnace / heart")
    center = add(p, (-6.3, h * 0.76, 0))
    for i, (top, _, _) in enumerate(bands[-1]):
        previous = bands[-1][i - 1][0]
        a = add(center, mul(diff(previous, center), 0.78))
        b = add(center, mul(diff(top, center), 0.78))
        floor = ((a[0], center[1], a[2]), (b[0], center[1], b[2]))
        w.face((previous, top, floor[1]), vein, (0.69, 0.76, 1.35))
        w.face((previous, floor[1], floor[0]), vein, (0.69, 1.35, 1.24))
        w.face((center, *floor), HOT if i % 7 else CORE)


def basalt(w: World, p: V, h: float, r: float, tilt: float) -> None:
    """A salt-stained, wave-cut slab. The wet lower lip sinks below the lake."""
    count = 15 if r > 7 else 6
    phase = w.random.uniform(0, tau)
    rays = [mul(direction(phase + i * tau / count), r * w.random.uniform(0.76, 1.06)) for i in range(count)]
    rings = []
    for level, scale in ((-0.19, 1), (0.17, 0.96), (0.73, 0.69), (1, 0.4)):
        row = []
        for dx, _, dz in rays:
            y = level * h + dx * tilt + h * w.random.uniform(-0.19, 0.19)
            row.append(add(p, (dx * scale - tilt * level * r, y, 0.76 * dz * scale)))
        rings.append(row)
    shale = tint((124, 102, 94), w.random.uniform(0.74, 1.31))
    for j, (bottom, top) in enumerate(itertools.pairwise(rings)):
        w.span(bottom, top, (OBSIDIAN if j == 0 else ROCK, shale), (0.35 + 0.22 * j, 0.71 + 0.22 * j), split=True)
    for i in range(count):
        w.face((rings[-1][i - 1], rings[-1][i], add(p, (0, h * 1.05, 0))), (ROCK, shale), (1, 1, 1.17))


def remnant(w: World) -> None:
    """Columnar basalt slopes, a cliffside viaduct and the domes of a geothermal station."""
    w.part("Basalt / jointed capes")
    rng = Random(1984)
    stone = w.surface(ROCK)
    for start, end, distance, peak in ((-1.23, -0.19, 113, 20), (-1.11, -0.43, 89, 24), (0.37, 1.08, 101, 14)):
        n = round((end - start) * distance / 1.86)
        for i in range(n + 1):
            t = i / n
            a = start + (end - start) * t
            r = distance + 5 * sin(11 * a) + rng.uniform(-2.6, 2.6)
            h = peak * (t if start > 0 else 1 - t) ** 1.19 * (1.1 + 0.29 * cos(18 * a))
            h = max(0.45, h * rng.uniform(0.72, 1.31) + rng.uniform(-0.6, 2.4))
            p = (r * sin(a), -2, -r * cos(a))
            width = rng.uniform(1.26, 2.48)
            tone = tint((121, 100, 92), rng.uniform(0.67, 1.17))
            axis = (0.035 + 0.063 * sin(7 * a), 1, rng.uniform(-0.16, -0.03))
            phase = rng.uniform(0, 1)
            rays = [mul(direction(phase + j * tau / 6), width * rng.uniform(0.8, 1.15)) for j in range(6)]
            rings = []
            for y, scale in ((0, 1.75), (h * 0.21, 1.56), (h * 0.57, 1.27), (h * 0.91, 0.99), (h + 1.8, 0.85)):
                row = []
                for ray in rays:
                    at = add(p, add(mul(axis, y), mul(ray, scale * rng.uniform(0.92, 1.09))))
                    pt = add(at, (0, rng.uniform(-0.043, 0.042) * h, 0))
                    ore = 0.19 * sin(1.4 * pt[1] + 0.32 * pt[0] - 0.31 * pt[2])
                    light = 0.58 + 0.41 * y / (h + 1.8) + ore + rng.uniform(-0.19, 0.22)
                    row.append((pt, tint(tone, light)))
                rings.append(row)
            for index, (low, high) in enumerate(itertools.pairwise(rings)):
                band = stone if index > 0 else w.surface(OBSIDIAN)
                for j in range(6):
                    corners = (low[j - 1], low[j], high[j], high[j - 1])
                    for k in (1, 2):
                        points, colors = zip(corners[0], corners[k], corners[k + 1], strict=True)
                        band.face(points, colors)
            for j in range(6):
                stone.face(
                    (rings[-1][j - 1][0], rings[-1][j][0], add(p, mul(axis, h + 2))), (tone, tone, tint(tone, 1.25))
                )
    w.part("Geothermal / aqueduct")
    alloy = OBSIDIAN, (190, 153, 128)
    for i in range(5):
        base = (50.0 + 5.4 * i, 0, -90)
        deck = 10.5 + i * 1.28
        rod(w, base, add(base, (0, deck, 0)), 0.39, alloy, n=6)
        if i < 4:
            orbit(w, add(base, (2.7, deck - 2.26, 0)), Z, 2.7, 0.51, 0.89, alloy, 0.23, pi, 10)
    rod(w, (49, 10.26, -90), (73, 15.95, -90), 0.42, alloy, n=6)
    rod(w, (49, 11.18, -89.6), (73, 16.87, -89.6), 0.092, alloy, n=5)
    for i in range(9):
        x = 50.0 + 2.7 * i
        y = 10.5 + i * 0.64
        rod(w, (x, y, -89.6), (x, y + 0.96, -89.6), 0.084, alloy, n=4)
    w.part("Geothermal / turbine houses")
    for x, y, z, scale in ((48, 9, -91, 0.66), (71, 15, -91, 0.91), (94, 22, -96, 0.72)):
        p = (x, y, z)
        w.origin = p
        w.scale = (scale, scale, scale)
        lathe(w, p, [(-y / scale - 2, 8), (-1, 6.4), (1.5, 7.25)], (ROCK, (105, 88, 91)), 17)
        lathe(w, p, [(0.4, 7.3), (0.62, 7.66), (1.7, 7.53)], alloy, 24)
        lathe(w, p, [(1.6, 7.16), (2.58, 7.16)], CORE, 24)
        dome = [(2.57, 7.81), (3.2, 7.5), (4.25, 5.4), (4.9, 2.9), (5, 0.5)]
        lathe(w, p, dome, alloy, 24)
        lathe(w, p, [(4.62, 1.29), (8.88, 1.21), (9.2, 1.49), (9.42, 1.49)], alloy, 16)
        lathe(w, p, [(8.5, 1.24), (8.75, 1.25)], CORE, 16)
        for rib in range(8):
            axis = direction(tau * rib / 8)
            rib_points = [add(p, add(mul(axis, r), (0, h + 0.10, 0))) for h, r in dome[1:]]
            for a, b in itertools.pairwise(rib_points):
                rod(w, a, b, 0.116, (ASH, (223, 162, 116)), n=4)
        for i in range(24):
            q = add(p, mul(direction(i * tau / 24), 7.22))
            rod(w, add(q, (0, 1.4, 0)), add(q, (0, 2.85, 0)), 0.17 if i % 3 else 0.31, alloy, n=4)
        w.scale = (1.0, 1.0, 1.0)


def ember() -> World:
    w = Panorama(1205, landscape="ember")
    w.part("Ash / caldera divide")
    back = profiles.EMBER_SKYLINE
    ridge(w, back, 163, 0.108, 0.88, (194, 118, 97), (71, 51, 75), coat=ASH)
    w.part("Ash / eroded escarpments")
    mid = profiles.EMBER_FOOTHILLS
    ridge(w, mid, 134, 0.65, 1.15, (154, 93, 89), (69, 48, 51), coat=OBSIDIAN)
    w.part("Furnace / broken rim")
    vent(w, (37, 0, -120), 35, 23.5)
    remnant(w)
    w.part("Basalt / lava deltas")
    for x, z, radius, height in profiles.BASALT_DELTAS:
        basalt(w, (x, -0.6, z), height, radius, 0.08)
        for _ in range(6):
            a = w.random.uniform(0, tau)
            d = radius * w.random.uniform(0.6, 1.4)
            size = radius * w.random.uniform(0.05, 0.34)
            px, pz = x + d * cos(a), z + d * sin(a)
            if px * px + pz * pz >= (77 + 1.3 * size) ** 2:
                basalt(
                    w, (px, -0.25 * size, pz), size * w.random.uniform(0.32, 1.03), size, w.random.uniform(-0.24, 0.22)
                )
    return w.finish()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for make in (tide, cloud, aurora, forest, ember):
        (args.out / f"{make.__name__}.glb").write_bytes(make().binary())


if __name__ == "__main__":
    main()
