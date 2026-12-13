"""Original stage assemblies. Metres, Y up. The curtain rail hangs above its outlet.

Only the brass Comet insert uses catalogue dimensions. The plinths, lamps, service
closures and manifolds are artist-authored display geometry, not construction plans.
https://www.oase.com/en/fountain-technology/comet-10-12-t-int
https://fogco.com/product/stainless-steel-5-nozzle-cluster/
"""

from __future__ import annotations

from math import cos, sin, tau
from typing import Final

from tools.generate_landscape import block
from tools.generate_worlds import ZERO, Paint, V, X, Y, add, lathe, mul, orbit, rod
from tools.landscape_materials import Brush

KITS: Final = (
    ("jet_valve", "阀控直射", "valve_jet", 0.26),
    ("jet_mist", "五芯雾森", "mist", 0.26),
    ("jet_flame", "环冠水火", "water_flame", 0.26),
    ("jet_curtain", "数码水帘", "water_curtain", 0.0),
)
_STEEL: Final[Paint] = ("Satin stainless", 0.81, 0.31, ZERO), (158, 173, 182)
_LIP: Final[Paint] = ("Machined edge", 0.89, 0.21, ZERO), (212, 220, 223)
_SEAL: Final[Paint] = ("Elastomer", 0.03, 0.74, ZERO), (25, 31, 36)
_CASE: Final[Paint] = ("Marine enamel", 0.35, 0.40, ZERO), (45, 58, 68)
_BRASS: Final[Paint] = ("Turned brass", 0.84, 0.28, ZERO), (211, 156, 80)
_GLASS: Final[Paint] = ("Sapphire window", 0.25, 0.12, ZERO), (101, 157, 178)
_EMITTER: Final[Paint] = ("Emitter ceramic", 0.1, 0.22, ZERO), (202, 219, 222)


def _ring(count: int, r: float, y: float) -> list[V]:
    return [(r * cos(tau * i / count), y, r * sin(tau * i / count)) for i in range(count)]


def _deck(b: Brush, detail: bool) -> None:
    # Shared cylindrical service cassette with a separate lipped faceplate.
    lathe(
        b,
        ZERO,
        [(0, 0.094), (0.004, 0.098), (0.012, 0.098), (0.016, 0.092), (0.087, 0.092), (0.093, 0.096)],
        _CASE,
        48 if detail else 12,
    )
    lathe(b, ZERO, [(0.093, 0.101), (0.096, 0.105), (0.104, 0.105), (0.107, 0.102)], _STEEL, 56 if detail else 12)
    if not detail:
        return
    for i in range(6):
        orbit(b, (0, 0.022 + 0.011 * i, 0), Y, 0.093, 0.007, 0.005, _STEEL, n=48, bevel=True)
    orbit(b, (0, 0.108, 0), Y, 0.096, 0.003, 0.002, _LIP, n=56)
    for p in _ring(8, 0.09, 0.107):
        rod(b, p, add(p, (0, 0.004, 0)), 0.0038, _LIP, n=6)
        rod(b, add(p, (0, 0.004, 0)), add(p, (0, 0.0041, 0)), 0.0019, _SEAL, n=6)
    for p in _ring(4, 0.067, 0.107):
        lathe(b, p, [(0, 0.020), (0.009, 0.020), (0.012, 0.018)], _CASE, 24)
        orbit(b, add(p, (0, 0.012, 0)), Y, 0.016, 0.004, 0.004, _LIP, n=28, bevel=True)
        rod(b, add(p, (0, 0.0119, 0)), add(p, (0, 0.013, 0)), 0.014, _GLASS, n=24)
        for c in _ring(3, 0.006, 0.013):
            rod(b, add(p, c), add(p, add(c, (0, 0.0004, 0))), 0.0036, _EMITTER, n=16)


def _valve(b: Brush, detail: bool) -> None:
    lathe(
        b,
        (0, 0.107, 0),
        [(0, 0.04), (0.004, 0.041), (0.021, 0.038), (0.026, 0.026), (0.035, 0.026)],
        _CASE,
        32 if detail else 10,
    )
    # OASE Comet 10-12 T. Brass insert Ø47 x 118 mm with a 12 mm orifice.
    base: V = (0, 0.142, 0)
    n = 48 if detail else 10
    lathe(
        b,
        base,
        [
            (0, 0.016),
            (0.018, 0.016),
            (0.023, 0.021),
            (0.038, 0.021),
            (0.045, 0.018),
            (0.051, 0.012),
            (0.085, 0.011),
            (0.115, 0.0085),
        ],
        _BRASS,
        n,
    )
    lathe(b, base, [(0.018, 0.021), (0.020, 0.0235), (0.035, 0.0235), (0.037, 0.021)], _BRASS, 6)
    orbit(b, (0, 0.258, 0), Y, 0.00725, 0.0025, 0.004, _BRASS, n=n, bevel=detail)
    rod(b, (0, 0.257, 0), (0, 0.2572, 0), 0.006, _SEAL, n=n)
    if detail:
        for i in range(7):
            orbit(b, (0, 0.1445 + i * 0.0023, 0), Y, 0.016, 0.0016, 0.001, _BRASS, n=36)
        orbit(b, (0, 0.189, 0), Y, 0.015, 0.002, 0.003, _SEAL, n=32)
        lathe(b, (0.028, 0.128, 0), [(0, 0.012), (0.008, 0.012), (0.011, 0.015), (0.046, 0.015)], _CASE, 20, X)
        block(b, (0.078, 0.13, 0), (0.022, 0.041, 0.023), _CASE)
        rod(b, (0.078, 0.149, 0), (0.078, 0.154, 0), 0.008, _STEEL, n=6)


def _mist(b: Brush, detail: bool) -> None:
    n = 36 if detail else 8
    lathe(
        b,
        (0, 0.107, 0),
        [(0, 0.038), (0.012, 0.038), (0.018, 0.019), (0.088, 0.019), (0.097, 0.031), (0.12, 0.031), (0.126, 0.018)],
        _STEEL,
        n,
    )
    if detail:
        for y in (0.139, 0.174):
            lathe(b, (0, y, 0), [(0, 0.023), (0.009, 0.023)], _BRASS, 6)
    for axis in [Y, *_ring(4, 0.8, 0.6)]:
        p = add((0, 0.215, 0), mul(axis, 0.022))
        lathe(
            b,
            p,
            [(0, 0.010), (0.013, 0.010), (0.015, 0.008), (0.021, 0.008), (0.022, 0.006)],
            _BRASS,
            n if detail else 6,
            axis,
        )
        rod(b, add(p, mul(axis, 0.022)), add(p, mul(axis, 0.023)), 0.004, _SEAL, n=16 if detail else 6)
        if detail:
            orbit(b, add(p, mul(axis, 0.016)), axis, 0.008, 0.001, 0.002, _SEAL, n=20)
            lathe(b, p, [(0.006, 0.0115), (0.012, 0.0115)], _LIP, 6, axis)


def _crown(b: Brush, detail: bool) -> None:
    # External ornamental fluting only. No combustion or electrical internals.
    n = 56 if detail else 12
    lathe(
        b,
        (0, 0.107, 0),
        [(0, 0.038), (0.014, 0.043), (0.032, 0.036), (0.086, 0.044), (0.121, 0.07), (0.131, 0.07)],
        _CASE,
        n,
    )
    orbit(b, (0, 0.24, 0), Y, 0.065, 0.012, 0.014, _STEEL, n=n, bevel=detail)
    orbit(b, (0, 0.251, 0), Y, 0.036, 0.009, 0.018, _BRASS, n=n, bevel=detail)
    if detail:
        for p in _ring(16, 0.037, 0.141):
            end = add(mul(p, 1.85), (0, -0.031, 0))
            rod(b, p, end, 0.004, _STEEL, n=10)
        for p in _ring(16, 0.052, 0.238):
            rod(b, p, add(p, (0, 0.006, 0)), 0.003, _LIP, n=10)
        orbit(b, (0, 0.137, 0), Y, 0.038, 0.006, 0.004, _BRASS, n=n, bevel=True)


def _curtain(b: Brush, detail: bool) -> None:
    # One addressable cell. A repeated bank forms the suspended rail.
    block(b, (0, 0.115, 0), (0.086, 0.046, 0.064), _CASE)
    block(b, (0, 0.142, 0), (0.088, 0.008, 0.068), _STEEL)
    lathe(
        b,
        ZERO,
        [(0, 0.009), (0.019, 0.013), (0.025, 0.02), (0.041, 0.02), (0.048, 0.027), (0.092, 0.027)],
        _STEEL,
        32 if detail else 6,
    )
    rod(b, (0, -0.00001, 0), (0, 0.0001, 0), 0.006, _SEAL, n=24 if detail else 6)
    if detail:
        lathe(b, ZERO, [(0.022, 0.021), (0.033, 0.021)], _BRASS, 6)
        orbit(b, (0, 0.04, 0), Y, 0.021, 0.004, 0.003, _SEAL, n=28)
        for sign in (-1, 1):
            block(b, (0, 0.114, sign * 0.032), (0.082, 0.016, 0.003), _STEEL)
            for x in (-0.033, 0.033):
                rod(b, (x, 0.089, 0.021 * sign), (x, 0.094, 0.021 * sign), 0.004, _LIP, n=6)
        for y in (0.055, 0.068, 0.081):
            orbit(b, (0, y, 0), Y, 0.027, 0.003, 0.005, _CASE, n=32)


def build(key: str, *, detail: bool) -> bytes:
    b = Brush(0)
    b.part(key)
    if key != "jet_curtain":
        _deck(b, detail)
    {"jet_valve": _valve, "jet_flame": _crown, "jet_mist": _mist, "jet_curtain": _curtain}[key](b, detail)
    return b.geometry_binary()
