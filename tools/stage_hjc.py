"""HJC rotary fan assembly, static bind pose in metres, +Y up, +Z front.

CN209715542U defines the shaft, rotating fork, lateral swivel and axial fan.
CN204769372U is a different two-axis mechanism. Dimensions and skid fittings
are illustrative, not a manufacturer's dimensioned or installation drawing.
"""

from __future__ import annotations

from itertools import pairwise
from math import cos, pi, sin, tau
from typing import Final

from tools.generate_worlds import (
    ZERO,
    Loop,
    Paint,
    Profile,
    V,
    X,
    Y,
    Z,
    add,
    cross,
    diff,
    direction,
    lathe,
    mul,
    orbit,
    rod,
    unit,
)
from tools.landscape_materials import Brush
from tools.stage_hardware import _fillet

OUTLET: Final = (0.0, 0.712, 0.115)
_STEEL: Final[Paint] = ("Satin stainless", 0.79, 0.29, ZERO), (181, 192, 199)
_BRIGHT: Final[Paint] = ("Turned rim", 0.86, 0.19, ZERO), (217, 225, 229)
_CAST: Final[Paint] = ("Cast alloy", 0.63, 0.39, ZERO), (116, 134, 144)
_MOTOR: Final[Paint] = ("Graphite enamel", 0.42, 0.32, ZERO), (54, 75, 87)
_SEAL: Final[Paint] = ("EPDM", 0.04, 0.62, ZERO), (21, 28, 31)
_BUSH: Final[Paint] = ("Bronze bearing", 0.75, 0.28, ZERO), (184, 135, 78)
_LENS: Final[Paint] = ("Reflective lens preview", 0.24, 0.12, ZERO), (87, 147, 171)
_BACK: Final[V] = (0, 0, -1)
_LEFT: Final[V] = (-1, 0, 0)


def _basis(axis: V) -> tuple[V, V]:
    u = unit(cross(axis, Z if abs(axis[2]) < 0.9 else Y))
    return u, cross(axis, u)


def _turn(w: Brush, p: V, axis: V, profile: Profile, paint: Paint, n: int = 40) -> None:
    """Turn an axial section with smooth radial normals but sharp milled steps."""
    u, v = _basis(axis)
    directions = [direction(i * tau / n, u, v) for i in range(n)]
    rings = [[add(add(p, mul(axis, h)), mul(d, r)) for d in directions] for h, r in profile]
    surface = w.surface(paint[0])
    w.face(rings[0][::-1], paint)
    for (lo, hi), ((a, r), (b, s)) in zip(pairwise(rings), pairwise(profile), strict=True):
        normals = [unit(add(mul(d, b - a), mul(axis, r - s))) for d in directions]
        for i, normal in enumerate(normals):
            prev = normals[i - 1]
            surface.face((lo[i - 1], lo[i], hi[i], hi[i - 1]), (paint[1],) * 4, (prev, normal, normal, prev))
    w.face(rings[-1], paint)


def _studs(w: Brush, p: V, axis: V, radius: float, n: int, size: float = 0.004) -> None:
    u, v = _basis(axis)
    for i in range(n):
        a = add(p, mul(direction((i + 0.5) * tau / n, u, v), radius))
        lathe(w, a, [(-0.0006, size * 1.25), (0.0008, size * 1.25)], _CAST, 12, axis)
        lathe(w, a, [(0.0007, size), (size * 0.78, size), (size, size * 0.82)], _BRIGHT, 6, axis)
        rod(w, add(a, mul(axis, size * 0.96)), add(a, mul(axis, size * 1.06)), size * 0.38, _SEAL, n=6)


def _pipe(w: Brush, path: list[V], r: float, bend: float, paint: Paint = _STEEL, n: int = 24) -> None:
    """Sweep circular sections around tangent quarter bends without mitre seams."""
    joints = [(path[0], unit(diff(path[1], path[0])))]
    for a, b, c in zip(path, path[1:], path[2:], strict=False):
        u, v = unit(diff(b, a)), unit(diff(c, b))
        center = add(b, mul(diff(v, u), bend))
        for k in range(11):
            t = k * pi / 20
            point = add(center, mul(add(mul(u, sin(t)), mul(v, -cos(t))), bend))
            joints.append((point, direction(t, u, v)))
    joints.append((path[-1], unit(diff(path[-1], path[-2]))))
    side = _basis(joints[0][1])[0]
    old: Loop = []
    previous: Loop = []
    for center, tangent in joints:
        other = unit(cross(tangent, side))
        side = cross(other, tangent)
        normals = [direction(i * tau / n, side, other) for i in range(n)]
        ring = [add(center, mul(d, r)) for d in normals]
        if old:
            for i in range(n):
                w.surface(paint[0]).face(
                    (old[i - 1], old[i], ring[i], ring[i - 1]),
                    (paint[1],) * 4,
                    (previous[i - 1], previous[i], normals[i], normals[i - 1]),
                )
        else:
            w.face(ring[::-1], paint)
        old, previous = ring, normals
    w.face(old, paint)


def _drive(w: Brush, p: V, axis: V, length: float, radius: float) -> None:
    section = [(0, 1.08), (0.06, 1.14), (0.23, 1.14), (0.27, 1), (0.32, 0.91), (0.89, 0.91), (0.95, 0.88), (1, 0.72)]
    _turn(w, p, axis, [(h * length, r * radius) for h, r in section], _MOTOR)
    for h, r in ((0.075, 1.14), (0.24, 1.10), (0.335, 0.917), (0.86, 0.92)):
        orbit(w, add(p, mul(axis, h * length)), axis, r * radius, 0.003, 0.005, _STEEL, n=36)
    u, v = _basis(axis)
    for i in range(18):
        q = add(p, mul(direction(i * tau / 18, u, v), 0.906 * radius))
        rod(w, add(q, mul(axis, length * 0.34)), add(q, mul(axis, length * 0.855)), radius * 0.056, _CAST, n=8)
    end = add(p, mul(axis, length))
    _turn(w, end, axis, [(-0.001, radius * 0.57), (0.003, radius * 0.57), (0.005, radius * 0.49)], _CAST, 32)
    _studs(w, end, axis, radius * 0.63, 6, 0.0026)
    orbit(w, add(end, mul(axis, 0.005)), axis, radius * 0.32, 0.003, 0.002, _BRIGHT, n=24)


def _base(w: Brush) -> None:
    for side in (-1, 1):
        x = side * 0.238
        _fillet(w, (x, 0.036, -0.054), (0.059, 0.038, 0.586), 0.006, _STEEL)
        for z in (-0.31, 0.204):
            _fillet(w, (x, 0.009, z), (0.128, 0.018, 0.071), 0.006, _CAST)
            for dx in (-0.046, 0.046):
                lathe(w, (x + dx, 0.017, z), [(0, 0.011), (0.003, 0.011), (0.004, 0.008), (0.012, 0.008)], _BRIGHT, 6)
        _fillet(w, (0, 0.068, side * 0.135 - 0.101), (0.536, 0.028, 0.065), 0.006, _STEEL)
    _fillet(w, (0, 0.256, -0.054), (0.077, 0.359, 0.073), 0.007, _STEEL)
    _fillet(w, (0, 0.059, -0.058), (0.19, 0.028, 0.193), 0.009, _CAST)
    _fillet(w, (0, 0.077, -0.058), (0.158, 0.012, 0.156), 0.004, _STEEL)
    for s in (-1, 1):
        for z in (-0.115, 0.002):
            lathe(w, (s * 0.061, 0.082, z), [(0, 0.01), (0.005, 0.01), (0.009, 0.008)], _BRIGHT, 6)
    _fillet(w, (0.036, 0.427, -0.087), (0.249, 0.021, 0.113), 0.008, _STEEL)
    _fillet(w, (0, 0.446, -0.088), (0.144, 0.028, 0.068), 0.005, _CAST)
    for s in (-1, 1):
        _fillet(w, (s * 0.035, 0.117, -0.054), (0.012, 0.073, 0.11), 0.004, _CAST)
        for z in (-0.126, -0.051):
            lathe(w, (s * 0.076, 0.437, z), [(0, 0.007), (0.005, 0.007), (0.007, 0.006)], _BRIGHT, 6)
    # Horizontal wet-end pump with an inlet cage and two clamped saddles.
    _drive(w, (0, 0.165, -0.193), X, 0.216, 0.066)
    for x in (0.04, 0.175, -0.054):
        _fillet(w, (x, 0.093, -0.193), (0.035, 0.064, 0.14), 0.006, _CAST)
        orbit(w, (x, 0.165, -0.193), X, 0.065, 0.009, 0.014, _BRIGHT, n=44)
    _turn(
        w,
        (0, 0.165, -0.193),
        _LEFT,
        [(-0.009, 0.052), (0.003, 0.082), (0.023, 0.091), (0.058, 0.091), (0.075, 0.064), (0.081, 0.056)],
        _CAST,
        56,
    )
    _studs(w, (-0.058, 0.165, -0.193), _LEFT, 0.081, 10)
    _turn(w, (-0.08, 0.165, -0.193), _LEFT, [(0, 0.051), (0.125, 0.051)], _SEAL)
    for i in range(30):
        p = add((-0.08, 0.165, -0.193), mul(direction(tau * i / 30, Y, Z), 0.053))
        rod(w, p, add(p, mul(_LEFT, 0.13)), 0.003, _STEEL, n=8)
    for x in (-0.087, -0.147, -0.205):
        orbit(w, (x, 0.165, -0.193), X, 0.054, 0.009, 0.011, _STEEL, n=36)
    _pipe(
        w,
        [
            (0, 0.212, -0.193),
            (0, 0.312, -0.193),
            (0, 0.312, -0.328),
            (0, 0.49, -0.328),
            (0, 0.49, -0.225),
        ],
        0.026,
        0.045,
    )
    _turn(w, (0, 0.25, -0.193), Y, [(-0.011, 0.036), (-0.006, 0.049), (0.01, 0.049), (0.014, 0.035)], _STEEL)
    _studs(w, (0, 0.26, -0.193), Y, 0.042, 6)
    for y in (0.365, 0.432):
        orbit(w, (0, y, -0.328), Y, 0.027, 0.005, 0.009, _CAST, n=32, bevel=True)


def _gear(w: Brush, x: float, r: float, n: int, phase: float) -> None:
    center = (x, 0.49, -0.155)
    _turn(w, center, Z, [(-0.009, r * 0.97), (-0.007, r), (0.007, r), (0.009, r * 0.97)], _CAST, n * 2)
    orbit(w, (x, 0.49, -0.164), Z, r * 0.79, 0.006, 0.004, _BRIGHT, n=n * 2)
    for i in range(n):
        t = phase + i * tau / n
        points = [
            add(center, mul(direction(t + d * tau / n, X, Y), rr))
            for d, rr in ((-0.33, r - 0.001), (-0.17, r + 0.005), (0.17, r + 0.005), (0.33, r - 0.001))
        ]
        lo = [add(p, mul(Z, -0.007)) for p in points]
        hi = [add(p, mul(Z, 0.007)) for p in points]
        w.face(lo[::-1], _STEEL)
        w.span(lo, hi, _STEEL)
        w.face(hi, _STEEL)


def _fork(w: Brush) -> None:
    _turn(
        w,
        (0, 0.49, 0),
        Z,
        [
            (-0.279, 0.032),
            (-0.264, 0.043),
            (-0.232, 0.043),
            (-0.224, 0.038),
            (-0.18, 0.038),
            (-0.175, 0.031),
            (-0.133, 0.031),
            (-0.13, 0.063),
            (-0.064, 0.063),
            (-0.059, 0.047),
            (-0.027, 0.047),
        ],
        _STEEL,
        48,
    )
    for z in (-0.267, -0.241, -0.177, -0.133, -0.066):
        orbit(w, (0, 0.49, z), Z, 0.044 if z < -0.18 else 0.041, 0.009, 0.009, _BUSH, n=40)
    _gear(w, 0, 0.072, 36, 0)
    _gear(w, 0.111, 0.036, 18, pi / 18)
    _drive(w, (0.111, 0.49, -0.174), _BACK, 0.202, 0.046)
    _fillet(w, (0.111, 0.456, -0.169), (0.08, 0.05, 0.061), 0.006, _CAST)
    rod(w, (0.111, 0.49, -0.174), (0.111, 0.49, -0.133), 0.016, _BUSH, n=24)
    _fillet(w, (0, 0.49, -0.025), (0.218, 0.101, 0.021), 0.012, _CAST)
    _studs(w, (0, 0.49, -0.0145), Z, 0.041, 8)
    for s in (-1, 1):
        x = s * 0.101
        _fillet(w, (x, 0.49, 0.058), (0.018, 0.1, 0.171), 0.006, _STEEL)
        _turn(w, (x, 0.49, 0.115), X, [(-0.012, 0.049), (-0.01, 0.056), (0.01, 0.056), (0.012, 0.049)], _CAST)
        _studs(w, (x + s * 0.012, 0.49, 0.115), mul(X, s), 0.046, 8, 0.0034)
        _fillet(w, (s * 0.111, 0.49, 0.025), (0.005, 0.017, 0.075), 0.002, _BRIGHT)
    _turn(
        w,
        (0, 0.49, 0.115),
        X,
        [(-0.172, 0.032), (-0.15, 0.041), (-0.118, 0.041), (-0.108, 0.028), (0.126, 0.028)],
        _STEEL,
    )
    _drive(w, (0.114, 0.49, 0.115), X, 0.186, 0.044)
    _pipe(w, [(0, 0.49, -0.205), (-0.225, 0.49, -0.205), (-0.225, 0.49, 0.115), (-0.16, 0.49, 0.115)], 0.024, 0.046)
    for z in (-0.132, 0.041):
        orbit(w, (-0.225, 0.49, z), Z, 0.025, 0.006, 0.016, _CAST, n=32, bevel=True)
    for x in (-0.147, -0.119, -0.075, 0.075):
        orbit(w, (x, 0.49, 0.115), X, 0.04 if x < -0.11 else 0.029, 0.006, 0.009, _BUSH, n=32)


def _fan(w: Brush) -> None:
    """Two curved cheeks enclose a recessed slot. Its centreline meets OUTLET."""
    p = (0, 0.49, OUTLET[2])
    _turn(
        w,
        p,
        Y,
        [(-0.052, 0.035), (-0.042, 0.048), (0.031, 0.048), (0.042, 0.044), (0.047, 0.033), (0.074, 0.033)],
        _STEEL,
        48,
    )
    _drive(w, (0, 0.44, OUTLET[2]), (0, -1, 0), 0.132, 0.036)
    for dy, r in ((-0.043, 0.047), (0.038, 0.044), (0.052, 0.034), (0.071, 0.034)):
        orbit(w, add(p, mul(Y, dy)), Y, r, 0.004, 0.006, _BRIGHT if dy != 0.052 else _BUSH, n=44)
    _turn(w, p, Y, [(0.072, 0.033), (0.078, 0.034), (0.096, 0.027), (0.103, 0.022)], _BRIGHT)
    # Follow the outer contour upward and return down the wet interior.
    sections = [
        (0.569, 0.021, 0.014, 0.001),
        (0.583, 0.025, 0.013, 0.002),
        (0.680, 0.091, 0.007, 0.017),
        (0.694, 0.097, 0.006, 0.021),
        (0.697, 0.099, 0.008, 0.022),
        (0.709, 0.101, 0.008, 0.025),
        (0.712, 0.101, 0.006, 0.025),
        (0.712, 0.098, 0.0024, 0.025),
        (0.697, 0.095, 0.0024, 0.022),
    ]

    def edge(y: float, width: float, depth: float, curve: float) -> Loop:
        a = [(k - 16) / 16 for k in range(33)]
        return [
            (s * depth, y - curve * t * t, OUTLET[2] + width * t) for s in (1, -1) for t in (a[::-1] if s == 1 else a)
        ]

    loops = [edge(*row) for row in sections]
    for j, (a, b) in enumerate(pairwise(loops)):
        paint = _SEAL if j == 7 else _BRIGHT if j >= 3 else _STEEL
        w.span(a, b, paint, split=True)
    for hoop, paint in ((loops[0], _CAST), (loops[-1], _SEAL)):
        for i in range(32):
            quad = (hoop[i], hoop[65 - i], hoop[64 - i], hoop[i + 1])
            w.face(quad if paint == _CAST else quad[::-1], paint)
    for x in (-0.005, 0.005):
        for dz in (-0.067, -0.035, 0.035, 0.067):
            rod(w, (x * 2.15, 0.586, 0.115 + dz * 0.29), (x, 0.694 - 2 * dz * dz, 0.115 + dz), 0.002, _BRIGHT, n=10)


def _lamp(w: Brush, s: int) -> None:
    x = s * 0.238
    _fillet(w, (x, 0.106, 0.205), (0.043, 0.111, 0.049), 0.008, _CAST)
    _fillet(w, (x, 0.154, 0.205), (0.16, 0.014, 0.046), 0.005, _STEEL)
    for dx in (-0.074, 0.074):
        _fillet(w, (x + dx, 0.196, 0.205), (0.01, 0.096, 0.041), 0.004, _STEEL)
    _turn(w, (x, 0.225, 0.205), X, [(-0.084, 0.012), (-0.081, 0.017), (0.081, 0.017), (0.084, 0.012)], _CAST, 24)
    for d in (-1, 1):
        rod(w, (x + d * 0.082, 0.225, 0.205), (x + d * 0.09, 0.225, 0.205), 0.011, _BRIGHT, n=6)
    axis = unit((-0.42 * s, 1, -0.25))
    p = (x, 0.225, 0.205)
    _turn(
        w,
        p,
        axis,
        [
            (-0.046, 0.033),
            (-0.041, 0.044),
            (-0.015, 0.06),
            (0.004, 0.062),
            (0.006, 0.067),
            (0.018, 0.067),
            (0.021, 0.064),
        ],
        _CAST,
        56,
    )
    orbit(w, add(p, mul(axis, 0.019)), axis, 0.059, 0.015, 0.009, _BRIGHT, n=56, bevel=True)
    _studs(w, add(p, mul(axis, 0.023)), axis, 0.06, 8, 0.003)
    _turn(w, p, axis, [(0.020, 0.052), (0.023, 0.052)], _SEAL, 48)
    u, v = _basis(axis)
    for i in range(10):
        center = add(p, mul(direction(tau * i / 9, u, v), 0.036 if i else 0))
        _turn(w, center, axis, [(0.022, 0.011), (0.025, 0.011), (0.026, 0.009)], _BRIGHT, 18)
        _turn(w, center, axis, [(0.025, 0.0086), (0.027, 0.0086), (0.029, 0.007), (0.030, 0.004)], _LENS, 20)
    _pipe(w, [(x, 0.211, 0.192), (x, 0.211, 0.143), (x, 0.079, 0.143), (x, 0.079, 0.034)], 0.005, 0.018, _SEAL, 12)


def build() -> bytes:
    """Produce one indexed mesh, grouped by finish, without external dependencies."""
    w = Brush(0)
    w.part("HJC rotary fan assembly")
    _base(w)
    _fork(w)
    _fan(w)
    for side in (-1, 1):
        _lamp(w, side)
    return w.geometry_binary()
