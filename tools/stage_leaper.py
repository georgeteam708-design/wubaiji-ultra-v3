"""Sectioned display of a submerged jumping fountain, Y up in metres.

CN111229529A figs. 1, 3 and 4 inform the layout. The common skid, inspection
openings, finishes and dimensions are illustrative, not a factory drawing.
"""

from __future__ import annotations

from math import cos, pi, sin, tau
from typing import Final

from tools.generate_landscape import block
from tools.generate_worlds import ZERO, Paint, V, X, Y, Z, add, lathe, mul, orbit, rod
from tools.landscape_materials import Brush

OUTLET: Final = (0.0, 0.94, 0.0)
_SATIN: Final[Paint] = ("Satin stainless", 0.72, 0.34, ZERO), (165, 179, 188)
_EDGE: Final[Paint] = ("Polished rim", 0.83, 0.22, ZERO), (220, 226, 228)
_BODY: Final[Paint] = ("Marine enamel", 0.35, 0.36, ZERO), (42, 67, 88)
_DARK: Final[Paint] = ("Elastomer", 0.04, 0.67, ZERO), (24, 31, 37)
_GOLD: Final[Paint] = ("Bronze union", 0.77, 0.28, ZERO), (215, 149, 75)
_LENS: Final[Paint] = ("Colour lamp", 0.1, 0.14, (0.04, 0.23, 0.52)), (116, 206, 249)


def _bolt(b: Brush, p: V, d: V = Y) -> None:
    lathe(b, p, [(-0.001, 0.008), (0.001, 0.008), (0.002, 0.006)], _SATIN, 14, d)
    lathe(b, p, [(0.001, 0.0059), (0.005, 0.0059), (0.006, 0.005)], _EDGE, 6, d)
    rod(b, add(p, mul(d, 0.0059)), add(p, mul(d, 0.0061)), 0.0026, _DARK, n=6)


def _flange(b: Brush, x: float, y: float, r: float, count: int) -> None:
    orbit(b, (x, y, 0), Y, r, 0.024, 0.012, _EDGE, n=72, bevel=True)
    orbit(b, (x, y - 0.008, 0), Y, r - 0.002, 0.022, 0.005, _DARK, n=72)
    for i in range(count):
        a = (i + 0.5) * tau / count
        _bolt(b, (x + r * cos(a), y + 0.006, r * sin(a)))


def _frame(b: Brush) -> None:
    for z in (-0.145, 0.145):
        block(b, (0, 0.027, z), (0.86, 0.034, 0.047), _SATIN)
        for x in (-0.399, -0.12, 0.12, 0.399):
            lathe(b, (x, 0, z), [(0, 0.022), (0.007, 0.022), (0.011, 0.019)], _DARK, 24)
            _bolt(b, (x, 0.044, z))
    for x in (-0.307, -0.083, 0.083, 0.307):
        block(b, (x, 0.051, 0), (0.069 if abs(x) < 0.2 else 0.174, 0.014, 0.35), _BODY)
        for z in (-0.144, 0.144):
            _bolt(b, (x, 0.058, z))
        if abs(x) < 0.2:
            for z in (-0.079, 0.079):
                block(b, (x, 0.079, z), (0.045, 0.044, 0.031), _SATIN)


def _head(b: Brush) -> None:
    # The cutaway exposes the gate and motor under the discharge tube.
    lathe(b, ZERO, [(0.098, 0.133), (0.103, 0.145), (0.114, 0.148), (0.454, 0.148), (0.464, 0.145)], _SATIN, 96)
    _flange(b, 0, 0.113, 0.15, 16)
    for h in (0.14, 0.427):
        orbit(b, (0, h, 0), Y, 0.148, 0.006, 0.008, _EDGE, n=96, bevel=True)
    for h in (0.461, 0.692):
        _flange(b, 0, h, 0.171, 16)
        orbit(b, (0, h, 0), Y, 0.099, 0.126, 0.0108, _SATIN, n=96)
    orbit(b, (0, 0.576, 0), Y, 0.17, 0.006, 0.223, _BODY, -0.46, pi + 0.92, 76)
    for x in (-0.116, 0.116):
        for z in (-0.086, 0.086):
            rod(b, (x, 0.465, z), (x, 0.692, z), 0.006, _EDGE, n=16)
            for y in (0.472, 0.682):
                lathe(b, (x, y, z), [(-0.006, 0.011), (0.006, 0.011)], _GOLD, 6)
    orbit(b, (0, 0.698, 0), Y, 0.141, 0.005, 0.004, _BODY, n=96)
    for y, r, width, h, paint in (
        (0.481, 0.033, 0.024, 0.03, _GOLD),
        (0.497, 0.025, 0.012, 0.008, _EDGE),
        (0.698, 0.039, 0.028, 0.012, _BODY),
        (0.713, 0.031, 0.024, 0.022, _GOLD),
        (0.82, 0.024, 0.01, 0.212, _EDGE),
        (0.736, 0.029, 0.004, 0.005, _BODY),
        (0.912, 0.029, 0.004, 0.005, _BODY),
        (OUTLET[1] - 0.009, 0.025, 0.012, 0.018, _GOLD),
    ):
        orbit(b, (0, y, 0), Y, r, width, h, paint, n=72, bevel=True)
    for i in range(6):
        a = tau * i / 6
        _bolt(b, (0.044 * cos(a), 0.704, 0.044 * sin(a)))
    # Central lamp and its optical guide. Leave the top bore completely open.
    lathe(b, (0, 0.096, 0), [(0, 0.038), (0.025, 0.042), (0.035, 0.03)], _BODY, 40)
    lathe(b, (0, 0.117, 0), [(0, 0.031), (0.362, 0.019), (0.375, 0.018), (0.38, 0.013)], _LENS, 48)
    block(b, (-0.088, 0.534, 0), (0.106, 0.008, 0.154), _EDGE)
    for z in (-0.061, 0.061):
        for x in (-0.058, -0.123):
            rod(b, (x, 0.467, z), (x, 0.538, z), 0.005, _SATIN, n=12)
            _bolt(b, (x, 0.538, z))
    lathe(
        b, (-0.083, 0.538, 0), [(0, 0.046), (0.009, 0.046), (0.013, 0.041), (0.101, 0.041), (0.108, 0.034)], _BODY, 48
    )
    for y in (0.55, 0.624, 0.637):
        orbit(b, (-0.083, y, 0), Y, 0.041, 0.005, 0.004, _EDGE, n=40)
    rod(b, (-0.083, 0.507, 0), (-0.083, 0.538, 0), 0.008, _GOLD, n=24)
    block(b, (-0.083, 0.516, 0.042), (0.031, 0.004, 0.103), _SATIN)
    _bolt(b, (-0.083, 0.518, 0))


def _return(b: Brush, y: float, r: float, x: float, bottom: float, paint: Paint) -> None:
    # Sweep a quarter-circle so each hose meets the tank without a butt joint.
    bend = 0.032
    rod(b, (0.164, y, 0), (x - bend, y, 0), r, paint, n=24)
    last: list[V] = []
    for j in range(17):
        a = pi * j / 32
        ring = []
        for i in range(24):
            t = tau * i / 24
            radius = bend + r * cos(t)
            ring.append((x - bend + radius * sin(a), y - bend + radius * cos(a), r * sin(t)))
        if last:
            b.span(last, ring, paint)
        last = ring
    rod(b, (x, y - bend, 0), (x, bottom, 0), r, paint, n=24)
    lathe(b, (0.17, y, 0), [(0, 1.5 * r), (0.016, 1.5 * r), (0.02, 1.14 * r)], _GOLD, 8, X)
    lathe(b, (x, bottom, 0), [(0, 1.55 * r), (0.017, 1.55 * r), (0.02, 1.2 * r)], _GOLD, 8)
    for a in (0.193, x - bend - 0.01):
        orbit(b, (a, y, 0), X, r, 0.003, 0.006, _EDGE, n=24)


def _services(b: Brush) -> None:
    for x, r, h in ((-0.307, 0.074, 0.334), (0.307, 0.089, 0.432)):
        body = _BODY if x < 0 else _SATIN
        lathe(b, (x, 0, 0), [(0.058, r), (0.069, r + 0.004), (0.079, r), (h, r), (h + 0.009, r - 0.009)], body, 64)
        _flange(b, x, h - 0.001, r, 10)
        _flange(b, x, 0.09, r, 10)
        for y in (0.115, h - 0.032):
            orbit(b, (x, y, 0), Y, r, 0.006, 0.008, _EDGE, n=64, bevel=True)
        if x < 0:
            for s in (-1, 1):
                rod(b, (x + s * 0.046, h, 0), (x + s * 0.046, h + 0.046, 0), 0.007, _EDGE, n=16)
            rod(b, (x - 0.053, h + 0.046, 0), (x + 0.053, h + 0.046, 0), 0.008, _EDGE, n=16)
    for i in range(32):
        a = tau * i / 32
        x, z = -0.307 + 0.074 * cos(a), 0.074 * sin(a)
        rod(b, (x, 0.125, z), (x, 0.27, z), 0.004, _SATIN, n=8)
    rod(b, (-0.138, 0.287, 0), (-0.248, 0.287, 0), 0.015, _DARK, n=32)
    for a in (-0.235, -0.165):
        lathe(b, (a, 0.287, 0), [(0, 0.024), (0.013, 0.024), (0.02, 0.018)], _GOLD, 8, X)
    _return(b, 0.508, 0.02, 0.273, 0.438, _BODY)
    _return(b, 0.641, 0.009, 0.348, 0.438, _DARK)
    for h in (0.483, 0.583):
        orbit(b, (0.348, h, 0), Y, 0.009, 0.004, 0.005, _EDGE, n=24)
    # Service cable passes into a watertight gland on the rear of the motor.
    rod(b, (-0.082, 0.598, -0.031), (-0.082, 0.598, -0.105), 0.007, _DARK, n=16)
    rod(b, (-0.082, 0.598, -0.105), (-0.082, 0.454, -0.105), 0.007, _DARK, n=16)
    lathe(b, (-0.082, 0.465, -0.105), [(0, 0.013), (0.013, 0.013), (0.018, 0.009)], _GOLD, 8)


def _drain(b: Brush) -> None:
    # Pump 305 sits inside the drain can. Its check valve faces the pool.
    lathe(b, (0.307, 0.067, 0), [(0, 0.052), (0.021, 0.052), (0.027, 0.041), (0.132, 0.041)], _BODY, 32)
    rod(b, (0.307, 0.188, 0), (0.307, 0.252, 0), 0.014, _SATIN, n=24)
    seat = (0.307, 0.24, 0)
    rod(b, seat, add(seat, (0, 0, 0.092)), 0.017, _DARK, n=32)
    lathe(b, seat, [(0.084, 0.028), (0.096, 0.028), (0.1, 0.024)], _GOLD, 8, Z)
    orbit(b, (0.307, 0.24, 0.119), Z, 0.019, 0.012, 0.042, _BODY, n=48, bevel=True)
    orbit(b, (0.307, 0.24, 0.131), Z, 0.025, 0.005, 0.007, _EDGE, n=48)
    orbit(b, (0.307, 0.24, 0.15), Z, 0.017, 0.008, 0.026, _SATIN, n=48, bevel=True)
    rod(b, (0.307, 0.24, 0.1), (0.307, 0.24, 0.102), 0.014, _DARK, n=32)


def build() -> bytes:
    """Return one static indexed glTF mesh with separate PBR finishes."""
    body = Brush(0)
    body.part("Submerged laminar leaper")
    _frame(body)
    _head(body)
    _services(body)
    _drain(body)
    return body.geometry_binary()
