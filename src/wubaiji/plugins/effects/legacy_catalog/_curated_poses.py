"""Formation and sequence pose generators for curated motor choreography presets."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import clamp01, smooth01, vnoise
from wubaiji.plugins.effects.legacy_catalog._math_helpers import TWO_PI as _TWO
from wubaiji.plugins.effects.legacy_catalog._math_helpers import gaussian_wave as _gaussian_wave


def _pose_common(
    t: float, p: dict[str, Any], pos: float, seq_i: int
) -> tuple[float, int, float, float, float, float, float, int]:
    speed = float(p.get("speed", 0.5))
    groups = max(1, int(p.get("groups", 1)))
    ph = t * speed
    gi = int(pos * groups)
    gk = gi / max(1, groups - 1)
    gpos = (pos * groups) % 1.0
    gu = gpos * 2.0 - 1.0
    sg = 1.0 if gi % 2 == 0 else -1.0
    par = 1.0 if seq_i % 2 == 0 else -1.0
    return ph, gi, gk, gpos, gu, sg, par, groups


def _p_whirlpool(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    sws = smooth01(ph % 1.0)
    a = gi * _TWO / groups + ph * _TWO / (0.35 + 0.85 * gpos) * 0.45 + gpos * 0.55 * math.sin(ph * _TWO + gpos * 5.0)
    r = (0.3 + 0.68 * (1.0 - sws)) * (1.0 - 0.22 * gpos * sws)
    return (math.cos(a) * r * 0.9, math.sin(a) * r - 0.34 * sws * (1.0 - gpos))


def _p_snowfall(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    nz = vnoise(seq_i, 11)
    sc = smooth01((ph * 0.5 + gk * 0.47 + nz * 0.09) % 1.0)
    x = 0.88 * math.sin(ph * _TWO * 0.55 + nz * 3.6 + gpos * 4.2) * (0.3 + 0.7 * (1.0 - sc)) + 0.06 * math.sin(
        ph * _TWO * 0.2 + gk * 1.5
    )
    return (x, 1.0 - 2.0 * sc)


def _p_taiji(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    half = 1.0 if u >= 0 else -1.0
    th = (
        (gu + 1.0) * 0.5 * math.pi
        + (0.0 if u >= 0 else math.pi)
        + ph * _TWO * 0.5 * half * (0.7 + 0.4 * gk)
        + gpos * 0.45 * math.sin(ph * _TWO * 1.3)
    )
    r = 0.6 * (1.0 - 0.22 * gk) * (1.0 + 0.18 * math.sin(ph * _TWO * 0.5 + gpos * 1.7))
    return (math.cos(th) * r, math.sin(th) * r * half)


def _p_windchime(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, _gpos, gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    f = 1.0 + gk * 1.3 + gu * 0.35
    w = _gaussian_wave((pos * 1.4 - ph * 1.1) % 1.0, 0.16)
    return (
        math.sin(f * ph * _TWO) * (0.5 + 0.5 * w),
        -0.4 + 0.22 * math.cos(f * ph * _TWO * 1.05 + 0.7) * (0.5 + 0.5 * w),
    )


def _p_dandelion(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    b = smooth01((ph * 0.5 + gk * 0.45) % 1.0)
    a = seq_i * 2.39996 + gpos * 0.9 * math.sin(ph * _TWO + seq_i * 0.7)
    r = 0.16 + 0.78 * b * (0.5 + 0.5 * gpos)
    return (math.cos(a) * r, math.sin(a) * r * 0.92 - 0.24 * (1.0 - b) + 0.1 * math.sin(ph * _TWO + seq_i * 1.7))


def _p_star_trails(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    r = 0.22 + gk * 0.72
    a = gpos * _TWO + ph * _TWO * (0.55 - 0.32 * gk) * sg + gpos * 0.35 * math.sin(ph * _TWO * 0.45)
    tw = 0.05 * (vnoise(seq_i, 3) - 0.5) * math.sin(ph * _TWO * 0.4)
    return (
        math.cos(a) * (r + tw) * (1.0 + 0.1 * math.sin(ph * _TWO * 0.13)),
        math.sin(a) * (r + tw) * (1.0 - 0.1 * math.sin(ph * _TWO * 0.13)),
    )


def _p_meteor_rain(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    s = (ph * 0.8 + gk * 0.61 + gpos * 0.12) % 1.0
    return ((s * 2.0 - 1.0) * 0.92 - gpos * 0.18 * (1.0 - s), 0.74 - 3.4 * s * (0.85 - s))


def _p_moon_phases(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    sun = ph * 0.5 * _TWO
    a = pos * _TWO + gpos * 0.6 * math.sin(ph * _TWO * 0.3 + gi)
    da = abs(((a - sun + math.pi) % _TWO) - math.pi) / math.pi
    w = 0.5 + 0.5 * math.sin(ph * _TWO * 0.5)
    lit = smooth01(clamp01((w * 0.92 - da) / 0.18 + 0.5))
    r = 0.66 + 0.06 * (vnoise(seq_i, 8) - 0.5)
    return (math.cos(a) * r, math.sin(a) * r - 0.2 + 0.42 * lit * (0.7 + 0.3 * gpos))


def _p_hexagon_breath(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    a = pos * _TWO + ph * 0.12 * _TWO
    r = (
        0.62
        * (1.0 + 0.2 * math.cos(a * groups))
        * (1.0 + 0.13 * math.sin(ph * _TWO + gi * _TWO / groups))
        * (0.94 + 0.06 * gpos)
    )
    return (math.cos(a) * r * (1.0 + 0.06 * math.sin(ph * _TWO * 0.5 + gpos * 2.0)), math.sin(a) * r * 0.92)


def _p_constellation(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    morph = 0.5 - 0.5 * math.cos(ph * _TWO * 0.38)
    th = gi * math.pi / groups * (0.6 + 0.8 * morph) + gpos * math.pi / max(1, groups) * 0.5
    ln = (0.5 + 0.35 * math.sin(gpos * math.pi)) * (1.0 + 0.25 * math.sin(ph * _TWO * 0.5 + gi * 0.8))
    tw = 0.045 * (vnoise(seq_i, 13) - 0.5) * (1.0 + 0.5 * math.sin(ph * _TWO * 1.6 + seq_i))
    ra = ph * 0.1 * _TWO
    px, py = gpos * math.cos(th) * ln, gpos * math.sin(th) * ln * 0.85
    return (math.cos(ra) * px - math.sin(ra) * py + tw, math.sin(ra) * px + math.cos(ra) * py + tw)


def _p_waterfall(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, gk, gpos, _gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    col = (gi - (groups - 1) * 0.5) / max(1, groups - 1) * 0.85
    cyc = (ph * 0.55 + gk * 0.4 + _gu_from_pos(pos, groups) * 0.1) % 1.0
    sc = smooth01(cyc)
    x = col * (1.0 + 0.1 * math.sin(ph * _TWO * 0.4 + gi * 1.1)) + 0.12 * math.sin(ph * _TWO * 0.8 + gpos * 4.0)
    return (x, 1.0 - 2.0 * sc - 0.18 * math.exp(-((((cyc - 0.06) % 1.0) * 9.0) ** 2)))


def _gu_from_pos(pos: float, groups: int) -> float:
    return ((pos * groups) % 1.0) * 2.0 - 1.0


def _p_aurora_dance(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    x = (gk - 0.5) * 0.75 + 0.3 * math.sin(ph * _TWO * 1.15 * sg + pos * 6.8)
    hc = (ph * 0.5 + gk * 0.35) % 1.0
    hump = math.exp(-(((pos - hc) * 3.6) ** 2)) * (0.75 + 0.25 * gk)
    return (x, 0.12 + 0.72 * hump + 0.12 * math.sin(ph * _TWO * 0.45 + gpos * 2.4) * (0.5 + hump))


def _p_tide_wash(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    cyc = (ph * 0.42 + gk * 0.35) % 1.0
    val = clamp01(smooth01(clamp01((cyc - gpos * 0.08) * 2.6)) - smooth01(clamp01((cyc - 0.35) * 1.8)))
    bow = 0.7 + 0.3 * math.sin(gpos * math.pi)
    return ((gk - 0.5) * 1.4 + val * 0.62 * bow, -0.5 + 0.55 * val * (0.6 + 0.4 * bow))


def _p_silk_ribbon(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, gu, _sg, par, _groups = _pose_common(t, p, pos, seq_i)
    seg = math.sin(gpos * math.pi)
    x = gu * 0.72 + 0.18 * math.sin(ph * _TWO * 1.35 + pos * 4.5) + 0.12 * math.sin(ph * _TWO * 0.3 + gk * 2.6) * seg
    y = (
        0.38 * math.sin(ph * _TWO * 0.42 + gk * 1.9) * (0.4 + 0.6 * seg)
        - 0.16 * math.sin(ph * _TWO * 1.15 + pos * 5.2) * (0.5 + 0.5 * seg)
        + par * 0.07 * math.sin(ph * _TWO * 0.25 + gk)
    )
    return (x, y)


def _p_bronze_bells(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    f = 1.0 + gk * 1.1 + gu * 0.3
    env = math.exp(-((ph * 0.85 + gk * 0.26 + gpos * 0.1) % 1.0) * 5.5)
    return (math.sin(f * ph * _TWO) * env * 0.5, -0.42 + 0.26 * math.cos(f * ph * _TWO + 0.6) * env)


def _p_water_wheel(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    a = pos * _TWO + ph * _TWO * 0.55
    r = 0.68 * (1.0 - 0.16 * math.sin(2.0 * a + gpos * 1.2)) + 0.06 * math.sin(ph * _TWO + gi * 1.4)
    return (math.cos(a) * r, math.sin(a) * r * 0.86 + 0.1 * math.sin(ph * _TWO * 1.6 + gpos * 3.0))


def _p_kite_line(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    la = smooth01((ph * 0.55 + gk * 0.43) % 1.0)
    ax = (gk - 0.5) * 1.55 + 0.4 * math.sin(ph * _TWO * 0.11 + gk * 2.0)
    x = ax + 0.3 * math.sin(ph * _TWO * 1.1 + gpos * 2.0) * la
    y = 0.62 * la - 0.18 - 0.26 * math.sin(ph * _TWO * 0.75 + gpos * 1.7) * la + 0.08 * math.sin(ph * _TWO * 0.23 + gk)
    return (x, y)


def _p_fireworks_ring(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, _par, _groups = _pose_common(t, p, pos, seq_i)
    bp = clamp01((ph * 0.6 + gk * 0.33 - 0.12) * 1.5)
    r = 0.9 * math.sqrt(bp) * (0.55 + 0.45 * gpos)
    a = pos * _TWO + ph * _TWO * 0.5 * (0.4 + gpos) * (1.0 - bp * 0.5)
    return (math.cos(a) * r * (1.0 + 0.07 * (vnoise(seq_i, 5) - 0.5)), math.sin(a) * r * 0.95 - 0.75 * bp * bp + 0.3)


def _p_glissando(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, _gpos, gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    sweep = 0.5 - 0.5 * math.cos(ph * _TWO * 0.6)
    nw = _gaussian_wave((pos * groups - sweep * groups + gk * 0.4) % 1.0, 0.1)
    y = 0.78 * nw * (1.0 - 0.25 * gk) + 0.1 * math.sin(ph * _TWO * 2.1 + pos * 6.0) * nw
    return (gu * 0.8 + 0.1 * math.sin(ph * _TWO * 0.32 + gk * 2.2), y)


def _p_jellyfish(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    pulse = _gaussian_wave((abs(u) - ph * 0.8) % 1.0, 0.2)
    a = (gi + gpos) * _TWO / groups + gpos * 0.5 * math.sin(ph * _TWO + gi)
    r = 0.48 + 0.3 * pulse + 0.12 * (1.0 - gpos)
    return (math.cos(a) * r, math.sin(a) * r * 0.5 - 0.35 * gpos - 0.05 + 0.28 * math.sin(ph * _TWO * 0.32))


def _p_eagle(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, _gi, gk, gpos, _gu, _sg, par, _groups = _pose_common(t, p, pos, seq_i)
    a = ph * _TWO + 0.52 * math.sin(ph * _TWO * 0.5 + gpos * 2.4)
    radius = 0.7 + 0.13 * math.sin(ph * _TWO * 0.37)
    return (
        math.cos(a) * radius * (0.9 + 0.1 * gk),
        math.sin(a) * radius * 0.6 + par * 0.17 * math.sin(ph * _TWO * 2.0 + gpos * 3.2) * (0.35 + 0.65 * gpos),
    )


def _p_compass_rose(t: float, p: dict[str, Any], u: float, pos: float, seq_i: int, n: int) -> tuple[float, float]:
    ph, gi, _gk, gpos, _gu, _sg, _par, groups = _pose_common(t, p, pos, seq_i)
    qd = gi % 4
    qsign = 1.0 if qd % 2 == 0 else -1.0
    a = (gi + gpos) * _TWO / groups * qsign + ph * _TWO * 0.16 * qsign
    br = 0.5 + 0.5 * math.cos(ph * _TWO * 0.5 + qd * math.pi / 2.0)
    r = (0.42 + 0.5 * br) * (0.8 + 0.2 * math.sin(gpos * math.pi))
    return (math.cos(a) * r, math.sin(a) * r * 0.9)


_EXT_POSE_FN: dict[str, Callable[[float, dict[str, Any], float, float, int, int], tuple[float, float]]] = {
    "whirlpool": _p_whirlpool,
    "snowfall": _p_snowfall,
    "taiji": _p_taiji,
    "windchime": _p_windchime,
    "dandelion": _p_dandelion,
    "star_trails": _p_star_trails,
    "meteor_rain": _p_meteor_rain,
    "moon_phases": _p_moon_phases,
    "hexagon_breath": _p_hexagon_breath,
    "constellation": _p_constellation,
    "waterfall": _p_waterfall,
    "aurora_dance": _p_aurora_dance,
    "tide_wash": _p_tide_wash,
    "silk_ribbon": _p_silk_ribbon,
    "bronze_bells": _p_bronze_bells,
    "water_wheel": _p_water_wheel,
    "kite_line": _p_kite_line,
    "fireworks_ring": _p_fireworks_ring,
    "glissando": _p_glissando,
    "jellyfish": _p_jellyfish,
    "eagle": _p_eagle,
    "compass_rose": _p_compass_rose,
}


def _prog_wave(phase: float, x_env: float, y_base: float, y_env: float) -> tuple[float, float]:
    return (math.sin(phase) * x_env, y_base + math.cos(phase) * y_env)


def _fan_pose(kind: str, u: float, pos: float, ph: float, groups: int) -> tuple[float, float]:
    gu = ((pos * groups) % 1.0) * 2.0 - 1.0
    gp = pos * groups
    if kind == "fan_traverse":
        x = (1.0 - abs(((gp - ph) % 1.0) * 2.0 - 1.0)) * 2.0 - 1.0
    elif kind == "fan_breathe":
        x = gu * (0.5 - 0.5 * math.cos(ph * _TWO))
    elif kind == "fan_wave":
        x = gu * (0.5 - 0.5 * math.cos((pos * groups - ph) * _TWO))
    elif kind == "fan_cross":
        sgn = 1.0 if int(pos * groups) % 2 == 0 else -1.0
        x = gu * (0.5 - 0.5 * math.cos(ph * _TWO)) * sgn
    elif kind == "fan_sweep":
        x = gu + math.sin(ph * _TWO) * 0.6
    elif kind == "fan_relay":
        x = gu * max(0.0, math.sin((ph - int(pos * groups) * 0.5) * math.pi))
    elif kind == "fan_bidir":
        dir_s = 1.0 if int(pos * groups) % 2 == 0 else -1.0
        x = (1.0 - abs(((gp - ph * dir_s) % 1.0) * 2.0 - 1.0)) * 2.0 - 1.0
    elif kind == "fan_drift":
        x = gu + math.sin(ph * 0.5) * 0.5
    elif kind == "fan_step":
        x = gu * (math.floor((ph % 1.0) * groups) / max(1, groups - 1))
    elif kind == "fan_ripple":
        grp_idx = abs(int(pos * groups) - groups / 2.0) / max(1.0, groups / 2.0)
        x = gu * (0.5 - 0.5 * math.cos((ph - grp_idx) * _TWO))
    elif kind == "fan_mirror":
        x = abs(gu) * (1.0 if u >= 0 else -1.0) * (0.5 - 0.5 * math.cos(ph * _TWO))
    else:
        x = gu * (0.5 + 0.5 * math.cos(ph * _TWO))
    return (x, -abs(x) * 0.4)


_POSE_WING_KINDS: frozenset[str] = frozenset(
    {
        "seagull",
        "vee",
        "butterfly",
        "dragonfly",
        "peacock",
        "peacock_close",
        "arch",
        "wheat",
        "dualwave",
        "heart",
        "crown",
    }
)
_POSE_FLOW_KINDS: frozenset[str] = frozenset(
    {
        "fountain",
        "fan_open",
        "phyllo",
        "pendarray",
        "seesaw",
        "mirrordance",
        "funnel",
        "zipper",
        "dna",
        "ripple_out",
        "dragon",
    }
)
_POSE_PATTERN_KINDS: frozenset[str] = frozenset(
    {
        "horn",
        "mountains",
        "checker",
        "windmill",
        "fishtail",
        "satellite",
        "weave",
        "domino",
        "scissors",
        "cascade",
        "school",
    }
)


def _pose_wing_arc(
    kind: str, u: float, pos: float, ph: float, au: float, par: float, groups: int
) -> tuple[float, float]:
    if kind == "seagull":
        return (u, -au * (0.2 + 0.8 * math.cos(ph * _TWO)) - 0.05)
    if kind == "vee":
        return (u, -au + 0.2 * math.sin(ph * _TWO))
    if kind == "butterfly":
        wing = 0.5 + 0.5 * math.cos(ph * _TWO)
        return (u * (0.4 + 0.6 * wing), au * wing * par * 0.3 + au * 0.4)
    if kind == "dragonfly":
        return (u, au * 0.5 + 0.4 * par * math.sin(ph * _TWO * 2.0))
    if kind == "peacock":
        oa = 0.5 - 0.5 * math.cos(ph * _TWO)
        return (u * oa, -au * oa + (1.0 - oa) * 0.2)
    if kind == "peacock_close":
        oa = 0.5 + 0.5 * math.cos(ph * _TWO)
        return (u * oa, -au * oa)
    if kind == "arch":
        return (u, (1.0 - u * u) * (0.5 + 0.5 * math.sin(ph * _TWO)) - 0.3)
    if kind == "wheat":
        return (u * 0.3, math.sin((pos * 2.0 - ph) * _TWO))
    if kind == "dualwave":
        return (math.sin((pos - ph) * _TWO) * 0.6, math.sin((pos + ph) * _TWO) * 0.6)
    if kind == "heart":
        a = pos * _TWO
        hx = 16.0 * math.sin(a) ** 3 / 16.0
        hy = (13.0 * math.cos(a) - 5.0 * math.cos(2 * a) - 2.0 * math.cos(3 * a) - math.cos(4 * a)) / 16.0
        beat = 0.85 + 0.15 * math.exp(-(((ph % 1.0) - 0.1) ** 2) / 0.01)
        return (hx * beat, hy * beat)
    a = pos * _TWO
    r = 0.7 + 0.3 * math.sin(ph * _TWO + pos * _TWO * groups)
    return (math.cos(a) * r, math.sin(a) * r)


def _pose_flow_geo(
    kind: str, u: float, pos: float, seq_i: int, ph: float, au: float, par: float, groups: int
) -> tuple[float, float]:
    if kind == "fountain":
        sh = 0.5 - 0.5 * math.cos(ph * _TWO)
        return (u * (0.3 + 0.7 * sh), -1.0 + au * 0.6 + 0.4 * sh)
    if kind == "fan_open":
        oa = 0.5 - 0.5 * math.cos(ph * _TWO)
        return (u * oa, -au * oa * 0.5)
    if kind == "phyllo":
        a = seq_i * 2.39996 + ph * _TWO
        r = math.sqrt(pos)
        return (math.cos(a) * r, math.sin(a) * r)
    if kind == "pendarray":
        period = 1.0 + pos * 0.8
        return (math.sin(ph * _TWO / period), -0.3 + 0.2 * abs(math.sin(ph * _TWO / period)))
    if kind == "seesaw":
        return (u, par * math.sin(ph * _TWO) * (0.4 + 0.6 * au))
    if kind == "mirrordance":
        s = math.sin(ph * _TWO + au * 2.0)
        return (u * (0.6 + 0.4 * s), s * 0.5)
    if kind == "funnel":
        k = 0.5 + 0.5 * math.cos(ph * _TWO)
        return (u * k, -au * (1.0 - k))
    if kind == "zipper":
        op = 1.0 if au < (0.5 - 0.5 * math.cos(ph * _TWO)) else 0.0
        return (u * (0.3 + 0.7 * op), au * op * 0.5 - 0.2)
    if kind == "dna":
        a = pos * _TWO * groups + ph * _TWO
        return (math.cos(a) * 0.5, par * math.sin(a) * 0.6)
    if kind == "ripple_out":
        return (u * 0.3, math.sin((au - ph) * _TWO * groups))
    return _prog_wave((pos * 2.0 - ph) * _TWO, 0.2 + 0.8 * pos, u * 0.3, 0.15 + 0.6 * pos)


def _pose_motion_pattern(
    kind: str, u: float, pos: float, seq_i: int, ph: float, au: float, par: float, groups: int
) -> tuple[float, float]:
    if kind == "horn":
        op = 0.5 - 0.5 * math.cos(ph * _TWO)
        return (u, math.copysign(math.sqrt(au), u) * op - 0.2)
    if kind == "mountains":
        return (u * 0.2, math.sin(pos * _TWO * groups + ph * _TWO) * (0.5 + 0.5 * au))
    if kind == "checker":
        return (par * math.sin(ph * _TWO) * 0.6, par * math.cos(ph * _TWO) * 0.4)
    if kind == "windmill":
        a = ph * _TWO + pos * _TWO
        return (math.cos(a) * au, math.sin(a) * au)
    if kind == "fishtail":
        return _prog_wave((pos - ph) * _TWO, 0.2 + 0.8 * pos, u * 0.2, 0.15 + 0.5 * pos)
    if kind == "satellite":
        if au < 1e-3:
            return (0.0, 0.0)
        a = ph * _TWO + pos * _TWO * 2.0
        return (math.cos(a) * 0.8, math.sin(a) * 0.8)
    if kind == "weave":
        return (u + par * math.sin(ph * _TWO) * 0.4, par * math.cos(ph * _TWO) * 0.4)
    if kind == "domino":
        fall = clamp01(((ph % 1.0) * 1.2 - pos) * 4.0)
        return (u, -fall * 0.8 + 0.4)
    if kind == "scissors":
        return (u * 0.4, par * math.sin(ph * _TWO) * (0.3 + 0.7 * au))
    if kind == "cascade":
        return (u * 0.2, 0.5 - 0.5 * math.cos((pos * groups - ph) * _TWO))
    wob = 0.3 * (vnoise(seq_i, 7) - 0.5)
    return (math.sin(ph * _TWO + pos * 3.0) + wob, math.cos(ph * _TWO + pos * 2.0) * 0.5 + wob)


def _pose_swirl_tail(kind: str, u: float, pos: float, ph: float, au: float, groups: int) -> tuple[float, float]:
    if kind == "turn":
        return (math.sin(ph * _TWO) * (1.0 - 0.3 * pos), math.cos(ph * _TWO) * 0.3)
    if kind == "tide":
        return _prog_wave(ph * _TWO + pos * 1.5, 0.5 + 0.5 * au, -0.2, 0.25)
    if kind == "galaxy":
        arms = max(1, groups)
        a = pos * _TWO * arms + ph * _TWO + pos * 3.0
        return (math.cos(a) * pos, math.sin(a) * pos)
    if kind == "spread":
        k = 0.5 - 0.5 * math.cos(ph * _TWO)
        return (u * k, (au * 2.0 - 1.0) * k * 0.5)
    if kind == "bow":
        return (u, math.sin((u - math.sin(ph)) * math.pi) * 0.6)
    if kind == "flutter":
        return (u * 0.3, 0.4 * math.sin(ph * _TWO * 3.0 + pos * 6.0))
    if kind == "spiral_in":
        a = pos * _TWO + ph * _TWO
        r = 0.5 + 0.5 * math.cos(ph * 0.5 * _TWO)
        return (math.cos(a) * r, math.sin(a) * r)
    if kind == "swing":
        return (math.sin(ph * _TWO) * (0.6 + 0.4 * au), -0.3 + math.cos(ph * _TWO) * 0.25)
    if kind == "vortex_form":
        a = ph * _TWO * (0.5 + au) + pos * _TWO
        return (math.cos(a) * au, math.sin(a) * au)
    a = ph * _TWO + pos * _TWO
    return (math.cos(a), math.sin(a))


def formation_pose(
    kind: str, u: float, pos: float, seq_i: int, n: int, t: float, p: dict[str, Any]
) -> tuple[float, float]:
    """Evaluate 2D `(x, y)` normalized pan/tilt pose for formation kind."""
    ext_fn = _EXT_POSE_FN.get(kind)
    if ext_fn is not None:
        return ext_fn(t, p, u, pos, seq_i, n)
    speed = float(p.get("speed", 0.5))
    groups = max(1, int(p.get("groups", 1)))
    ph = t * speed
    au = abs(u)
    par = 1.0 if seq_i % 2 == 0 else -1.0
    if kind.startswith("fan_") and kind != "fan_open":
        return _fan_pose(kind, u, pos, ph, groups)
    if kind in _POSE_WING_KINDS:
        return _pose_wing_arc(kind, u, pos, ph, au, par, groups)
    if kind in _POSE_FLOW_KINDS:
        return _pose_flow_geo(kind, u, pos, seq_i, ph, au, par, groups)
    if kind in _POSE_PATTERN_KINDS:
        return _pose_motion_pattern(kind, u, pos, seq_i, ph, au, par, groups)
    return _pose_swirl_tail(kind, u, pos, ph, au, groups)


FORMSEQ_LIB: dict[str, list[str]] = {
    "birds_dawn": ["vee", "seagull", "spread", "phyllo"],
    "butterfly_love": ["butterfly", "phyllo", "peacock"],
    "tide_cycle": ["tide", "wheat", "arch", "funnel"],
    "parade": ["turn", "checker", "windmill", "swing"],
    "ceremony": ["funnel", "fountain", "crown", "peacock"],
    "twin_dragons": ["dragon", "dna", "weave", "fishtail"],
    "shanhaijing": ["mountains", "tide", "ripple_out", "galaxy"],
    "ballet": ["swing", "scissors", "mirrordance", "spread"],
    "peacock_tour": ["peacock", "fan_open", "crown", "peacock_close"],
    "storm": ["flutter", "vortex_form", "school", "cascade"],
    "daybreak": ["arch", "fountain", "spread", "phyllo"],
    "galaxy_flow": ["galaxy", "spiral_in", "windmill", "phyllo"],
    "review": ["vee", "turn", "checker", "swing"],
    "hundred_birds": ["school", "vee", "seagull", "crown"],
    "tornado": ["vortex_form", "spiral_in", "funnel", "galaxy"],
    "ripple_sym": ["ripple_out", "crown", "dualwave", "tide"],
    "fan_show": ["fan_breathe", "fan_wave", "fan_traverse", "fan_cross"],
    "wings": ["seagull", "butterfly", "dragonfly", "flutter"],
    "bloom_seq": ["funnel", "spread", "heart", "phyllo"],
    "ocean": ["tide", "wheat", "dualwave", "fountain"],
    "march_wave": ["domino", "cascade", "zipper", "mountains"],
    "celestial": ["galaxy", "phyllo", "crown", "ripple_out"],
    "courtship": ["peacock", "butterfly", "dragonfly", "heart"],
    "machine": ["checker", "windmill", "scissors", "turn"],
    "serpent": ["dragon", "fishtail", "dna", "weave"],
    "phoenix": ["fountain", "peacock", "crown", "flutter"],
    "carnival": ["fan_wave", "windmill", "school", "spread"],
    "meditation": ["tide", "swing", "arch", "spread"],
    "victory": ["vee", "crown", "fountain", "peacock"],
    "kaleido": ["mirrordance", "phyllo", "galaxy", "windmill"],
    "star_odyssey": ["star_trails", "constellation", "meteor_rain", "galaxy"],
    "four_seasons": ["dandelion", "ripple_out", "windchime", "snowfall"],
    "nine_heavens": ["eagle", "meteor_rain", "moon_phases", "fireworks_ring"],
}

__all__ = ["FORMSEQ_LIB", "formation_pose"]
