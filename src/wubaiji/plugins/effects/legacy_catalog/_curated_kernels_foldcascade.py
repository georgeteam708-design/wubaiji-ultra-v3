"""Foldcascade curated kernels (R172)."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import LegacyComputeFn, clamp01, smooth01, vnoise
from wubaiji.plugins.effects.legacy_catalog._curated_kernels_base import _wrapdist
from wubaiji.plugins.effects.registry import EffectFrame

_FC_FRONT_FNS: dict[str, Callable[[float, float], float]] = {
    "exp": lambda d, wd: math.exp(-d / max(0.02, wd)),
    "band": lambda d, wd: max(0.0, 1.0 - d / max(0.02, wd * 2.0)),
    "sharp": lambda d, wd: 1.0 if d < wd else (math.exp(-(d - wd) / max(0.02, wd * 0.4)) if d < wd * 2.5 else 0.0),
    "cos": lambda d, wd: max(0.0, math.cos(min(1.0, d / max(0.02, wd * 2.0)) * math.pi * 0.5)) if d < wd * 2.0 else 0.0,
}

_FC_KIND_CFG: dict[str, dict[str, Any]] = {
    "fold": {"front": "exp"},
    "slide": {"front": "exp"},
    "bounce": {"front": "exp"},
    "chasef": {"front": "sharp"},
    "surge": {"front": "cos"},
    "layer": {"front": "band"},
    "arch": {"front": "exp", "arch": True},
    "ripple": {"front": "exp", "ret": True},
    "fold3": {"front": "exp"},
    "bloomc": {"front": "exp"},
    "bloomedge": {"front": "exp"},
    "dual": {"front": "exp"},
    "pingpong": {"front": "exp"},
    "trianchor": {"front": "exp"},
    "meetbloom": {"front": "exp"},
    "decay": {"front": "exp"},
    "echofol": {"front": "exp"},
    "elevator": {"front": "sharp"},
    "trough": {"front": "exp"},
    "wallpush": {"front": "band"},
    "interleave": {"front": "cos"},
    "ringfold": {"front": "cos"},
    "microbloom": {"front": "exp"},
}


def _fc_fronts(st: dict[str, Any], k: int, p: float) -> list[float]:
    kind = st["kind"]
    oneway = st["oneway"]
    o_fold = 0.0 if (k % 2 == 0 or oneway) else 1.0
    l_fold = 1.0 - o_fold
    if kind == "trianchor":
        o, l_end = [(0.0, 0.5), (0.5, 1.0), (1.0, 0.0)][k % 3]
        return [o + (l_end - o) * p]
    if kind == "meetbloom":
        if k % 2 == 0:
            return [p * 0.5, 1.0 - p * 0.5]
        d = p * 0.5
        return [0.5 - d, 0.5 + d, 0.5 - d * 0.45, 0.5 + d * 0.45]
    if kind == "decay":
        e = 0.78 ** (k % 5)
        st["amp"] = 0.12 + 0.88 * e
        w0 = st.get("w0") or st["width"]
        st["w0"] = w0
        st["width"] = max(0.03, w0 * (0.35 + 0.65 * e))
        return [o_fold + (l_fold - o_fold) * p]
    if kind == "echofol":
        st["ej"] = (o_fold, l_fold)
        return [o_fold + (l_fold - o_fold) * p]
    if kind == "elevator":
        step = math.floor(p * 4.0)
        pq = (step + min(1.0, (p * 4.0 - step) / 0.6)) / 4.0
        return [o_fold + (l_fold - o_fold) * pq]
    if kind == "wallpush":
        st["pdir"] = 1.0 if o_fold < 0.5 else -1.0
        return [o_fold + (l_fold - o_fold) * p]
    if kind == "interleave":
        o, l_end = (1.0 / 3.0, 1.0) if k % 2 == 0 else (2.0 / 3.0, 0.0)
        return [o + (l_end - o) * p]
    if kind == "ringfold":
        f = (k * 0.25 + p * 0.5) % 1.0
        ring = ((f - p * 0.5) % 1.0, (f + p * 0.5) % 1.0)
        st["ring"] = ring
        return [ring[0], ring[1]]
    if kind == "microbloom":
        o = 0.1 + 0.8 * vnoise(k * 9 + 2, st["seed"] + 3)
        d = p * 0.22
        return [max(0.0, o - d), min(1.0, o + d)]
    if kind == "bloomc":
        o = 0.5 if k == 0 else (1.0 if k % 2 == 1 else 0.0)
        d = p * max(o, 1.0 - o)
        return [max(0.0, o - d), min(1.0, o + d)]
    if kind == "bloomedge":
        o = 0.0 if (k % 2 == 0 or oneway) else 1.0
        d = p * max(o, 1.0 - o)
        d2 = d * (0.7 + 0.6 * vnoise(k * 3, st["seed"] + 2)) if st["seed"] else d
        return [max(0.0, o - d), min(1.0, o + d2)]
    if kind == "dual":
        if k % 2 == 0 or oneway:
            return [p * 0.5, 1.0 - p * 0.5]
        return [max(0.0, 0.5 - p * 0.5), min(1.0, 0.5 + p * 0.5)]
    if kind == "pingpong":
        return [p, 1.0 - p]
    if kind == "fold3":
        seg = k % 3
        lo_s, hi_s = seg / 3.0, (seg + 1) / 3.0
        o, l_end = (lo_s, hi_s) if ((k // 3) % 2 == 0 or oneway) else (hi_s, lo_s)
        return [o + (l_end - o) * p]
    if st.get("ret"):
        p = 1.0 - abs(2.0 * p - 1.0)
    return [o_fold + (l_fold - o_fold) * p]


def _fc_device(st: dict[str, Any], x: float) -> float:
    kind = st["kind"]
    wf = _FC_FRONT_FNS[st["front"]]
    if kind == "echofol":
        o, l_end = st["ej"]
        return clamp01(
            max(
                wf(abs(x - (o + (l_end - o) * st["p"])), st["width"]),
                0.45 * wf(abs(x - (o + (l_end - o) * (st["p"] * 0.55))), st["width"] * 0.8),
            )
        )
    if kind == "wallpush":
        w = max((wf(abs(x - front), st["width"]) for front in st["fronts"]), default=0.0)
        for front in st["fronts"]:
            if x < front if st["pdir"] > 0 else x > front:
                w = max(w, 0.82)
        return clamp01(w)
    if kind == "ringfold":
        return clamp01(max((wf(_wrapdist(x, front), st["width"]) for front in st["ring"]), default=0.0))
    w = max((wf(abs(x - front), st["width"]) for front in st["fronts"]), default=0.0)
    if st["arch"]:
        w *= math.sin(min(1.0, st["p"]) * math.pi)
    if st["amp"] < 1.0:
        w *= st["amp"]
    if kind == "trough":
        out = 0.9 - 0.9 * w
        if st["v"] > 0.0 and st["bc"]:
            vv = smooth01(st["v"])
            for front in st["bc"]:
                out = min(out, 0.9 - 0.9 * _FC_FRONT_FNS["exp"](abs(x - front), st["width"] * 0.7) * vv)
        return clamp01(out)
    v = st["v"]
    if v <= 0.0:
        return w
    if st["handoff"] == "淡接":
        return w * (1.0 - smooth01(v))
    if st["handoff"] == "花开":
        vv = smooth01(v)
        dspan = vv * 0.35
        wb = 0.0
        for front in st["bc"]:
            wb = max(wb, _FC_FRONT_FNS["exp"](abs(x - (front - dspan)), st["width"] * 0.7))
            wb = max(wb, _FC_FRONT_FNS["exp"](abs(x - (front + dspan)), st["width"] * 0.7))
        return max(w * (1.0 - 0.6 * vv), wb)
    return w


def _foldcascade_kernel(kind: str) -> LegacyComputeFn:
    cfg = _FC_KIND_CFG.get(kind) or _FC_KIND_CFG["fold"]

    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        n = max(1, len(sorted_fx))
        speed = max(0.01, float(params.get("speed", 0.5)))
        tw = 1.0 / speed
        tp = tw * (1.0 + max(0.0, float(params.get("pause", 0.12))))
        k = int(t / tp)
        u = max(0.0, (t - k * tp) / tw)
        if u >= 1.0:
            for orig_i, _fi in sorted_fx:
                ef.values[orig_i][ch] = lo
            return
        handoff, accel = str(params.get("handoff", "硬接")), clamp01(float(params.get("accel", 0.35)))
        st: dict[str, Any] = {
            "kind": kind,
            "seed": int(params.get("seed", 0)),
            "oneway": str(params.get("direction", "往返")) == "单向",
            "width": max(0.02, float(params.get("width", 0.14))),
            "front": cfg.get("front", "exp"),
            "arch": bool(cfg.get("arch")),
            "ret": bool(cfg.get("ret")),
            "amp": 0.35 + 0.65 * (0.72 ** (k % 6)) if kind == "bounce" else 1.0,
            "handoff": handoff,
            "v": 0.0,
            "bc": [],
        }
        p = u ** (1.0 + 2.2 * accel)
        hh = 0.0 if handoff == "硬接" else 0.22
        if hh > 0.0 and u > 1.0 - hh:
            st["v"] = (u - (1.0 - hh)) / hh
        pr = p * (1.0 - smooth01(st["v"])) if handoff == "回卷" else p
        st["p"] = pr
        st["fronts"] = _fc_fronts(st, k, pr)
        if st["v"] > 0.0 and handoff == "花开":
            st["bc"] = _fc_fronts(st, k, 1.0)
        groups = max(1, int(params.get("groups", 1)))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            x = pos if groups <= 1 else (math.floor(pos * groups) + 0.5) / groups
            ef.values[orig_i][ch] = int(lo + clamp01(_fc_device(st, x)) * (hi - lo))

    return fn
