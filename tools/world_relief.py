"""Deterministic strata, talus and normal patches baked into the five built-in scenes."""

from __future__ import annotations

from math import cos, floor, sin, sqrt

type Vector = tuple[float, float, float]
type Color = tuple[int, int, int]


def lattice(x: int, y: int) -> float:
    """Stable signed noise, independent of process hash salt or the scene's random stream."""
    h = (x * 76957 + y * 134363 + 125837) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 0xD168AAAD) & 0xFFFFFFFF
    return ((h >> 11) ^ (h & 0x1FFFFF)) / 1048576 - 1


def noise(u: float, v: float) -> float:
    x, y = floor(u), floor(v)
    a, b = u - x, v - y
    a, b = a * a * (3 - 2 * a), b * b * (3 - 2 * b)
    low = lattice(x, y) * (1 - a) + lattice(x + 1, y) * a
    high = lattice(x, y + 1) * (1 - a) + lattice(x + 1, y + 1) * a
    return low * (1 - b) + high * b


def bedding(u: float, v: float) -> float:
    """Tilted bands of varying width cut by shorter, oblique faults."""
    s = v + u * 0.16 + 2.5 * noise(u * 0.16, v * 0.24)
    bedding = noise(u * 0.24, s * 0.93)
    fault = noise(u * 0.96 - v * 0.49, v * 0.58)
    return 0.62 * bedding + 0.38 * fault


def dot(a: Vector, b: Vector) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def blend(a: Color, b: Color, k: float) -> Color:
    k = min(1, max(0, k))
    return round(a[0] * (1 - k) + b[0] * k), round(a[1] * (1 - k) + b[1] * k), round(a[2] * (1 - k) + b[2] * k)


def limestone(x: float, y: float, depth: float) -> tuple[Vector, Color]:
    """Cut inclined, jointed limestone beds through the entire width of the arch."""
    seam = y + 0.17 * x + 0.83 * noise(x * 0.08, y * 0.054)
    stratum = noise(0.049 * x, 0.30 * seam)
    layer = noise(0.19 * x, 1.12 * seam)
    dip = x + 0.23 * y + 0.65 * stratum
    joint = noise(0.16 * dip, 0.039 * y)
    recess = max(0.0, 1.0 - abs(joint) * 4.5)
    ledge = max(-1.0, min(1.0, 3.5 * stratum))
    apron = noise(x * 0.052, y * 0.09)
    p = (
        x + 0.39 * ledge + 0.33 * layer,
        y + 0.55 * joint + 0.44 * apron,
        -98 + depth + 1.9 * ledge + 0.52 * layer + 3.0 * apron - 2.2 * recess,
    )
    rock = blend((158, 112, 87), (239, 210, 163), 0.58 + 0.37 * ledge + 0.22 * layer)
    shade = 0.90 + 0.09 * layer - 0.34 * recess + 0.045 * ledge
    return p, blend((18, 15, 15), rock, shade)


def relief_color(material: str, f: float, y: float, grain: float, groove: float, fault: float) -> tuple[Color, float]:
    """Bake dark joints, wind-scoured ridges, scree and frost into vertex colours."""
    shadow = 0.91 + 0.54 * grain + 0.26 * groove + 0.23 * fault
    cap = f + 0.18 * groove + 0.14 * grain
    if material == "karst":
        color = blend((116, 114, 99), (154, 162, 151), 0.5 + grain)
        return blend(color, (49, 85, 52), (cap - 0.7) * 9), shadow * (0.61 if f < 0.25 else 1)
    if material == "gneiss":
        return blend((35, 38, 44), (181, 188, 202), max(0, (grain + groove * 0.49 - 0.42) * 1.56)), shadow
    if material == "ice":
        ice = blend((100, 176, 196), (43, 83, 128), 0.65 + 0.6 * groove - abs(fault))
        return blend(ice, (193, 225, 243), (cap - 0.57) * 3.4), shadow + 0.18
    if material == "moraine":
        return blend(
            (75, 88, 103), (165, 183, 198), max((cap - 0.79) * 5.8, (grain - 0.25) * 1.2)
        ), 0.88 + 0.46 * grain + 0.2 * groove
    if material == "peak":
        exposed = blend((85, 100, 110), (161, 132, 119), (y - 32) / 16)
        snow = blend((149, 188, 214), (255, 207, 177), (y - 30 + 18 * fault) / 16)
        return blend(exposed, snow, (cap + 0.004 * y - 1 + 0.63 * fault) * 5.2), shadow
    bed = blend((43, 49, 55), (100, 101, 102), 0.4 + grain)
    return blend(bed, (154, 181, 206), max((cap - 0.86) * 6, (0.18 - abs(f - 0.5) + grain * 0.22) * 2.9)), shadow


def escarpment(t: float, h: float, radius: float, slope: float, material: str) -> list[tuple[Vector, Color, float]]:
    """Sample a cylinder in metres. Cross-cutting faults split the slope into ledges."""
    u = radius * t
    points = []
    for level in (-0.05, 0.09, 0.17, 0.25, 0.32, 0.46, 0.52, 0.57, 0.66, 0.71, 0.78, 0.88, 0.94, 1.0):
        f = level + (0.02 * noise(0.24 * u, level * 5) if 0 < level < 1 else 0)
        y = f * h if level > 0 else -1.6
        v = y - 0.15 * u
        fault = noise((u - 0.3 * y) * 0.22, 0.08 * y)
        groove = noise(u * 0.09, 0.16 * v)
        grain = bedding(u, y)
        jut = 0.84 * abs(fault) + 0.58 * groove + 0.22 * grain
        gouge = max(0, 1.0 - abs(fault) * 4.0)
        r = radius + slope * y - min(1, h / 9) * (1.72 * jut + 0.57 * grain - gouge)
        slip = 0.0015 if material == "peak" else 0.0024
        angle = t + y * slip * (0.66 + 0.7 * sin(t * 5 + 0.2)) + 0.005 * grain
        if material == "gneiss":
            r += 1.6 * groove - 0.54 * grain
            angle = t + 0.0022 * y - 0.046 * sin(y * 0.15) + 0.014 * grain
        color, factor = relief_color(material, f, y, grain, groove, fault)
        points.append(((r * sin(angle), y, -r * cos(angle)), color, factor * (1 - 0.29 * gouge)))
    return points


class Patch:
    """One side of a crease. Bound every incident corner, including those added first."""

    __slots__ = ("color", "members", "normal", "pigment", "total")

    def __init__(self, n: Vector, c: Color) -> None:
        self.members = [n]
        self.total = self.normal = n
        self.color = self.pigment = c

    def include(self, n: Vector, c: Color) -> bool:
        if dot(n, self.normal) < 0.84 or abs(sum(c) - sum(self.color)) > 102:
            return False
        x, y, z = self.total
        total = (x + n[0], y + n[1], z + n[2])
        length = sqrt(dot(total, total))
        normal = (total[0] / length, total[1] / length, total[2] / length)
        if dot(normal, n) < 0.956 or any(dot(normal, m) < 0.956 for m in self.members):
            return False
        self.total, self.normal = total, normal
        self.members.append(n)
        self.pigment = r, g, b = self.pigment[0] + c[0], self.pigment[1] + c[1], self.pigment[2] + c[2]
        size = len(self.members)
        self.color = round(r / size), round(g / size), round(b / size)
        return True
