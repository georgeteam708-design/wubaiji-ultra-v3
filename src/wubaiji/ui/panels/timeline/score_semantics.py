"""Trajectory-first semantic score translator & bounded LRU cache for Timeline Atmosphere Mode.

STRICTLY ZERO Qt imports, ZERO global mutable singletons, ZERO hardcoded `#RRGGBB` literals.
Computes unit-neutral choreography score metadata prioritizing raw control trajectories
(`clip.metadata.trajectories`) over DMX output frames (`clip.frames`), deriving:
- 6 color-coded source-provenance families (`编程器`, `录制 FX`, `效果`, `调度台`, `路径`, `命令`)
- Dynamic `% | DMX` semantic headlines (`电机 X 20% → 85%`, `水泵 0% → 92%`, etc.)
- RGB color swatch & origin/action provenance
- Embedded TopView fixture footprint summary & post-processing provenance pills
"""

from __future__ import annotations

import hashlib
import itertools
import math
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from typing import Any, Final

from wubaiji.domain.effects import VALID_MACRO_KEYS

from ._score_helpers import (
    build_channel_map,
    build_fixture_minimap,
    channel_label_zh,
    classify_effect_family,
    clip_sub_attr,
    domain_kind_for,
    extract_wing_block_tags,
    format_score_value,
    hold_mode_of,
    resample_points,
    topview_layout_key,
    translate_post_ops,
)

SCHEMA_VERSION: Final[int] = 5
DEFAULT_MAX_CACHE: Final[int] = 1024

ORIGIN_META_KEYS: Final[tuple[str, ...]] = (
    "origin_module",
    "origin_action_id",
    "origin_parent_id",
)

SOURCE_LABELS: Final[dict[str, str]] = {
    "programmer_step": "编程器",
    "recorded_fx": "录制 FX",
    "effect": "效果",
    "dispatch": "调度台",
    "route": "路径",
    "command": "命令",
}

RGB_CHANNEL_MAP: Final[dict[str, tuple[int, int, int]]] = {
    "R": (235, 78, 78),
    "G": (72, 200, 118),
    "B": (74, 152, 240),
    "W": (232, 224, 198),
    "dimmer": (242, 168, 56),
}

PARAM_ZH: Final[dict[str, str]] = {
    "amplitude": "幅度",
    "speed": "速度",
    "global_speed": "总速度",
    "master_speed": "主控速度",
    "phase": "相位",
    "brightness": "亮度",
}

FX_KEYWORDS: Final[tuple[str, ...]] = (
    "火",
    "涟漪",
    "水波",
    "极光",
    "彩虹",
    "追光",
    "跑马",
    "fire",
    "wave",
    "aurora",
    "chase",
    "sinus",
)

SIMPLE_SOURCE_HEADLINES: Final[dict[str, tuple[str, str]]] = {
    "dispatch": ("调度台", "控制台录制"),
    "route": ("路径", "轨迹运行"),
    "command": ("命令", "编排"),
}

_FP_NUM_SPECS: Final[tuple[tuple[str, str, float, int], ...]] = (
    ("fade", "fade_in", 0.0, 3),
    ("fade", "fade_out", 0.0, 3),
    ("timing", "playback_rate", 1.0, 3),
    ("sequential", "fade_group_pause", 0.0, 3),
    ("post", "motor_limit_scale", 1.0, 3),
    ("post", "pump_master_scale", 1.0, 3),
    ("post", "motor_speed_limit_dps", 0.0, 2),
    ("post", "motor_transition_phase_amount", 0.0, 3),
)


def macro_display_name(key: str, name: str = "") -> str:
    """Keep the same human-readable names on the clip and in its expanded lanes."""
    short = key.rsplit(":", 1)[-1]
    label = name or PARAM_ZH.get(short, short) or "宏"
    return f"宏 {label[-1]}" if label in VALID_MACRO_KEYS else label


def extract_clip_origin_meta(clip: Any) -> dict[str, str]:
    """Read persisted origin/action provenance keys from `clip.metadata.score_meta`."""
    meta = clip_sub_attr(clip, "metadata", "score_meta", None)
    if not isinstance(meta, Mapping):
        return {}
    return {k: str(meta[k]) for k in ORIGIN_META_KEYS if meta.get(k)}


def _parse_rgb_hex(raw: str) -> tuple[int, int, int] | None:
    cleaned = str(raw or "").strip().lstrip("#")
    if len(cleaned) != 6:
        return None
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return None


def _derive_rgb_swatch(clip: Any, series: Sequence[Mapping[str, Any]]) -> tuple[int, int, int] | None:
    by_ch: dict[str, int] = {}
    for entry in series:
        key = str(entry.get("key") or "")
        for code in ("R", "G", "B", "W"):
            if key == code or key.endswith(f"_{code}") or key == f"ctrl_{code}":
                by_ch[code] = max(by_ch.get(code, 0), int(entry.get("max_dmx", 0)))
    if any(by_ch.get(c, 0) > 0 for c in ("R", "G", "B")):
        return (by_ch.get("R", 0), by_ch.get("G", 0), by_ch.get("B", 0))
    if bool(clip_sub_attr(clip, "light_tracking", "enabled", False)):
        parsed = _parse_rgb_hex(str(clip_sub_attr(clip, "light_tracking", "color", "") or ""))
        if parsed is not None:
            return parsed
    return None


def _is_step_curve(samples: Sequence[float]) -> bool:
    if len(samples) <= 2 or max(samples) - min(samples) <= 0.015:
        return True
    deltas = [b - a for a, b in itertools.pairwise(samples)]
    reversals = sum(1 for a, b in itertools.pairwise(deltas) if a * b < -0.0025)
    return reversals <= 1 and sum(abs(d) for d in deltas) <= abs(samples[-1] - samples[0]) + 0.05


def _build_series_entry(
    key: str,
    label: str,
    kind: str,
    pts_and_dur: tuple[str, Sequence[tuple[float, float]], float],
    rgb: list[int] | None = None,
    *,
    unit_kind: str = "dmx",
    raw_scale: float = 255.0,
) -> dict[str, Any]:
    origin, pts, duration = pts_and_dur
    samples = resample_points(pts, duration, count=32)
    dmx_vals = [round(s * 255.0) for s in samples]
    return {
        "key": key,
        "label": label,
        "kind": kind,
        "origin": origin,
        "samples": samples,
        "min_dmx": min(dmx_vals),
        "max_dmx": max(dmx_vals),
        "start_dmx": dmx_vals[0],
        "end_dmx": dmx_vals[-1],
        "prev_dmx": None,
        "is_step": _is_step_curve(samples),
        "rgb": rgb,
        "unit_kind": unit_kind,
        "raw_scale": float(raw_scale),
    }


def _norm_joystick_axis(vals: Sequence[float]) -> list[float]:
    if not vals:
        return []
    lo, hi = min(vals), max(vals)
    if -1.05 <= lo < 0.0 and hi <= 1.05:
        return [max(0.0, min(1.0, (v + 1.0) * 0.5)) for v in vals]
    scale = 255.0 if hi > 1.05 else 1.0
    return [max(0.0, min(1.0, v / scale)) for v in vals]


def _extract_joyamp_series(seq: Sequence[Any], duration: float, out: list[dict[str, Any]]) -> bool:
    axis_pts: dict[str, list[tuple[float, float]]] = {}
    for t, val in seq:
        if isinstance(val, Mapping):
            for ak in ("joy_amplitude_x", "joy_amplitude_y", "joy_amplitude_z"):
                if val.get(ak) is not None:
                    axis_pts.setdefault(ak, []).append((float(t), max(0.0, min(1.0, float(val[ak])))))
    found = False
    for ak, raw_pts in axis_pts.items():
        if len(raw_pts) > 1 or abs(raw_pts[0][1]) >= 1e-4:
            axis = ak[-1].lower()
            out.append(
                _build_series_entry(
                    f"joyamp_{axis}",
                    f"摇杆{axis.upper()}·幅度",
                    f"motor_{axis}",
                    ("control_trajectory", raw_pts, duration),
                )
            )
            found = True
    return found


def _extract_xyz_series(seq: Sequence[Any], duration: float, out: list[dict[str, Any]]) -> None:
    times = [float(t) for t, _ in seq]
    for idx, axis in enumerate(("x", "y", "z")):
        raw = [float(v[idx]) for _, v in seq if isinstance(v, (list, tuple)) and len(v) > idx]
        if len(raw) != len(times):
            continue
        norm = _norm_joystick_axis(raw)
        if max(norm) - min(norm) >= 1e-3 or abs(norm[0] - 0.5) >= 1e-3:
            out.append(
                _build_series_entry(
                    f"joy_{axis}",
                    f"摇杆 {axis.upper()}",
                    f"motor_{axis}",
                    ("control_trajectory", list(zip(times, norm, strict=False)), duration),
                )
            )


def _extract_strip_or_range(sk: str, seq: Sequence[Any], duration: float, out: list[dict[str, Any]]) -> None:
    ct = sk.split("|")[-1]
    if sk.startswith(("programmer|strip|", "programmer|master|")):
        pts = [(float(t), max(0.0, min(1.0, float(v) / 255.0))) for t, v in seq if isinstance(v, (int, float))]
        lbl, key = channel_label_zh(ct), f"ctrl_{ct}"
    else:
        pts = [
            (float(t), max(0.0, min(1.0, float(v[2]) / 255.0)))
            for t, v in seq
            if isinstance(v, (list, tuple)) and len(v) >= 3
        ]
        lbl, key = f"{channel_label_zh(ct)}·范围", f"range_{ct}"
    if pts:
        rgb = list(RGB_CHANNEL_MAP[ct]) if ct in RGB_CHANNEL_MAP else None
        out.append(_build_series_entry(key, lbl, domain_kind_for(ct), ("control_trajectory", pts, duration), rgb=rgb))


def _extract_effect_param_traj(sk: str, seq: Sequence[Any], duration: float, out: list[dict[str, Any]]) -> None:
    pkey = sk.split("|")[-1]
    pts = [(float(t), float(v)) for t, v in seq if isinstance(v, (int, float))]
    if not pts:
        return
    hi = max(abs(p[1]) for p in pts) or 1.0
    scale = 255.0 if hi > 10.0 else (max(2.0, float(math.ceil(hi))) if hi > 1.05 else 1.0)
    npts = [(t, max(0.0, min(1.0, v / scale))) for t, v in pts]
    out.append(
        _build_series_entry(
            f"fx_{pkey}",
            PARAM_ZH.get(pkey, pkey),
            "effect_param",
            ("control_trajectory", npts, duration),
            unit_kind="param",
            raw_scale=scale,
        )
    )


def _extract_traj_key(sk: str, seq: Sequence[Any], duration: float, out: list[dict[str, Any]]) -> tuple[bool, bool]:
    if sk == "programmer|joyamp":
        return _extract_joyamp_series(seq, duration, out), False
    if sk == "programmer|joystick|xyz":
        _extract_xyz_series(seq, duration, out)
        return False, False
    if sk.startswith(("programmer|strip|", "programmer|master|", "programmer|range|")):
        _extract_strip_or_range(sk, seq, duration, out)
        return False, False
    if sk.startswith("effect|"):
        _extract_effect_param_traj(sk, seq, duration, out)
        return False, True
    return False, False


def _series_from_trajectories(clip: Any, duration: float) -> tuple[list[dict[str, Any]], bool, bool]:
    trajs = clip_sub_attr(clip, "metadata", "trajectories", None)
    if not isinstance(trajs, Mapping) or not trajs:
        return [], False, False
    series: list[dict[str, Any]] = []
    amp_mode = False
    has_fx = False
    for key, seq in trajs.items():
        if not seq:
            continue
        is_amp, is_fx = _extract_traj_key(str(key), seq, duration, series)
        amp_mode = amp_mode or is_amp
        has_fx = has_fx or is_fx
    if amp_mode:
        joy_only = [s for s in series if str(s["key"]).startswith(("joyamp_", "joy_"))]
        series = joy_only or series
    return series[:8], amp_mode, has_fx


def _collect_universe_buckets(
    flist: Sequence[Any],
    uni: int,
    explicit: set[int],
    cmap: Mapping[tuple[int, int], tuple[str, str]],
    buckets: dict[str, dict[str, Any]],
) -> None:
    sampled = list(flist[:: max(1, len(flist) // 40)])
    if flist[-1] is not sampled[-1]:
        sampled.append(flist[-1])
    for off0 in range(512):
        ch1 = off0 + 1
        vals = [int(fr.data[off0]) if off0 < len(fr.data) else 0 for fr in sampled]
        if ch1 not in explicit and max(vals) == 0:
            continue
        ct, lbl = cmap.get((uni, ch1), (f"ch_{ch1}", f"CH{ch1}"))
        bk = f"u{uni}_{ct}" if ct.startswith("ch_") else ct
        entry = buckets.setdefault(bk, {"label": lbl, "ct": ct, "pts": {}, "nz": False})
        for fr, val in zip(sampled, vals, strict=False):
            ts = round(float(fr.timestamp), 4)
            entry["pts"][ts] = max(entry["pts"].get(ts, 0.0), val / 255.0)
            entry["nz"] = entry["nz"] or val > 0


def _bucket_entries(buckets: Mapping[str, Mapping[str, Any]], duration: float) -> list[dict[str, Any]]:
    keep = ("motor_x", "motor_y", "pump", "valve", "dimmer")
    out: list[dict[str, Any]] = []
    for bk, b in buckets.items():
        ct = str(b["ct"])
        if not b["nz"] and ct not in keep:
            continue
        rgb = list(RGB_CHANNEL_MAP[ct]) if ct in RGB_CHANNEL_MAP else None
        out.append(
            _build_series_entry(
                bk,
                str(b["label"]),
                domain_kind_for(ct),
                ("dmx_fallback", sorted(b["pts"].items()), duration),
                rgb=rgb,
            )
        )
    return out


def _series_from_frames(clip: Any, project: Any, duration: float) -> list[dict[str, Any]]:
    frames = getattr(clip, "frames", ()) or ()
    if not frames:
        return []
    cmap = build_channel_map(project)
    active_by_uni = getattr(clip, "active_channels_by_universe", None) or {}
    by_uni: dict[int, list[Any]] = {}
    for fr in frames:
        by_uni.setdefault(int(fr.universe), []).append(fr)
    buckets: dict[str, dict[str, Any]] = {}
    for uni, flist in sorted(by_uni.items()):
        raw_exp = active_by_uni.get(uni) or active_by_uni.get(str(uni)) or ()
        explicit = {int(c) for c in raw_exp}
        _collect_universe_buckets(flist, uni, explicit, cmap, buckets)
    return _bucket_entries(buckets, duration)[:8]


def _pick_domain_kind(axes: Sequence[str], kinds: set[str]) -> str:
    if len(axes) >= 2:
        return "motor_xy"
    if axes:
        return "motor_x"
    for k in ("pump", "color_light"):
        if k in kinds:
            return k
    return "mixed"


def _summarize_recorded_domain(series: Sequence[Mapping[str, Any]], clip: Any) -> tuple[str, str]:
    kinds = {str(s["kind"]) for s in series}
    axes = [ax for ax in ("x", "y", "z") if f"motor_{ax}" in kinds]
    parts = [f"电机 {''.join(a.upper() for a in axes)}"] if axes else []
    parts.extend(zh for k, zh in (("pump", "水泵"), ("valve", "电磁阀"), ("color_light", "RGBW 灯光")) if k in kinds)
    if "valve" in kinds and len(parts) == 1:
        return "电磁阀 脉冲录制 FX", "valve"
    if not parts:
        lbl = str(series[0]["label"]) if series else str(clip_sub_attr(clip, "metadata", "label", "") or "录制")
        return f"{lbl} 录制 FX", "mixed"
    return f"{' · '.join(parts[:3])} 通道录制 FX", _pick_domain_kind(axes, kinds)


def _match_tagged_source(text: str) -> str | None:
    for sk, toks in (
        ("dispatch", ("调度", "场景", "dispatch", "scene")),
        ("route", ("路径", "火车", "route", "train")),
    ):
        if any(tok in text for tok in toks):
            return sk
    return None


def _is_effect_preset(clip: Any, preset: str, amp_mode: bool, has_fx: bool) -> bool:
    if amp_mode or has_fx or clip_sub_attr(clip, "effect", "effect_program_v3", None) is not None:
        return True
    return preset.lower() not in ("", "cmd", "recording", "programmer")


def _is_step_record(label: str, series: Sequence[Mapping[str, Any]]) -> bool:
    if not series or label.startswith(("Recording", "REC")):
        return False
    return all(bool(s.get("is_step")) for s in series)


def _classify_source(clip: Any, track: Any, series: Sequence[Mapping[str, Any]], flags: tuple[bool, bool]) -> str:
    amp_mode, has_fx = flags
    label = str(clip_sub_attr(clip, "metadata", "label", "") or "")
    preset = str(clip_sub_attr(clip, "effect", "preset_name", "") or "")
    scene_id = str(clip_sub_attr(clip, "metadata", "scene_id", "") or "")
    is_preset = bool(clip_sub_attr(clip, "effect", "is_preset_clip", False))
    clip_text = f"{label} {preset}".lower()
    track_text = str(getattr(track, "name", "") or "").lower()

    if is_preset or preset.lower() == "cmd":
        return "command"
    if scene_id:
        return "dispatch"
    tagged = _match_tagged_source(clip_text) or _match_tagged_source(track_text)
    if tagged is not None:
        return tagged
    text = f"{clip_text} {track_text}"
    if _is_effect_preset(clip, preset, amp_mode, has_fx) or any(tok in text for tok in FX_KEYWORDS):
        return "effect"
    return "programmer_step" if _is_step_record(label, series) else "recorded_fx"


def _clip_timing_sig(clip: Any) -> list[str]:
    frames = getattr(clip, "frames", ()) or ()
    last_ts = f"{float(frames[-1].timestamp):.3f}" if frames else ""
    sm = str(
        clip_sub_attr(clip, "post", "smooth_preset_name", "") or clip_sub_attr(clip, "post", "smooth_preset", "") or ""
    )
    ac = getattr(clip, "active_channels_by_universe", None)
    ac_sig = (
        ",".join(f"{k}:{len(v)}" for k, v in sorted(ac.items(), key=lambda x: str(x[0])))
        if isinstance(ac, Mapping)
        else ""
    )
    vals = [
        str(clip_sub_attr(clip, "fade", "fade_out_direction", "none")),
        str(clip_sub_attr(clip, "sequential", "fade_group_sequence_mode", "parallel")),
        sm,
        last_ts,
        ac_sig,
        str(bool(clip_sub_attr(clip, "timing", "hold_last_frame", False))),
        str(bool(clip_sub_attr(clip, "post", "motor_transition_phase_enabled", False))),
    ]
    for sub, attr, default, prec in _FP_NUM_SPECS:
        val = float(clip_sub_attr(clip, sub, attr, default) or default)
        vals.append(f"{val:.{prec}f}")
    return vals


def _score_fingerprint(clip: Any, prev_clip: Any, project: Any, series_hint: str) -> str:
    parts = [
        str(SCHEMA_VERSION),
        str(getattr(clip, "id", "")),
        str(clip_sub_attr(clip, "metadata", "label", "")),
        str(clip_sub_attr(clip, "effect", "preset_name", "")),
        str(bool(clip_sub_attr(clip, "effect", "is_preset_clip", False))),
        f"{float(clip_sub_attr(clip, 'timing', 'duration', 0.0) or 0.0):.3f}",
        str(len(getattr(clip, "frames", ()) or ())),
        str(clip_sub_attr(clip, "post", "process_sheet_id", "")),
        str(clip_sub_attr(clip, "fade", "fade_in_direction", "none")),
        str(clip_sub_attr(clip, "sequential", "fade_groups", 1)),
        hold_mode_of(clip),
        str(bool(clip_sub_attr(clip, "light_tracking", "enabled", False))),
        str(bool(clip_sub_attr(clip, "post", "precharge_enabled", False))),
        str(clip_sub_attr(clip, "post", "motor_force_preset", "")),
        str(len(clip_sub_attr(clip, "sequential", "base_order_fixture_ids", ()) or ())),
        str(getattr(prev_clip, "id", "") if prev_clip is not None else ""),
        str(getattr(project, "patch_rev", 0) if project is not None else 0),
        series_hint,
        *_clip_timing_sig(clip),
    ]
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def format_score_headline(score: Mapping[str, Any], display_unit: str = "percent") -> str:
    """Return dynamic unit-aware headline for a resolved clip score (`%` or `DMX`)."""
    if score.get("source_kind") != "programmer_step":
        return str(score.get("base_headline") or score.get("headline") or "Clip")
    ch = str(score.get("step_channel") or "通道")
    to_dmx = score.get("step_to_dmx")
    from_dmx = score.get("step_from_dmx")
    if to_dmx is not None and from_dmx is not None and from_dmx != to_dmx:
        a = format_score_value(float(from_dmx) / 255.0, int(from_dmx), display_unit)
        b = format_score_value(float(to_dmx) / 255.0, int(to_dmx), display_unit)
        return f"{ch}  {a} → {b}"
    if to_dmx is not None:
        return f"{ch}  → {format_score_value(float(to_dmx) / 255.0, int(to_dmx), display_unit)}"
    return ch


def _step_headline(series: Sequence[Mapping[str, Any]]) -> tuple[str, str, str, int | None, int]:
    p = series[0]
    to_v = int(p["end_dmx"])
    s_v = int(p["start_dmx"])
    from_v = int(p["prev_dmx"]) if p.get("prev_dmx") is not None else (s_v if s_v != to_v else None)
    return str(p["label"]), str(p["kind"]), str(p["label"]), from_v, to_v


def _simple_headline(prefix: str, fallback: str, lbl: str) -> str:
    core = lbl or fallback
    return core if prefix in core else f"{prefix} · {core}"


def _compose_headline_and_kind(
    clip: Any,
    source_kind: str,
    series: Sequence[Mapping[str, Any]],
    flags: tuple[bool, str],
) -> tuple[str, str, str | None, int | None, int | None]:
    amp_mode, fx_family = flags
    if source_kind == "programmer_step" and series:
        return _step_headline(series)
    if source_kind == "recorded_fx":
        hl, dk = _summarize_recorded_domain(series, clip)
        return hl, dk, None, None, None
    if source_kind == "effect":
        preset = str(clip_sub_attr(clip, "effect", "preset_name", "") or "")
        label = str(clip_sub_attr(clip, "metadata", "label", "") or "")
        base = preset or label or "动态效果"
        if amp_mode and series:
            return f"{base} · {series[0]['label']}", str(series[0]["kind"]), None, None, None
        return base, fx_family, None, None, None
    prefix, fallback = SIMPLE_SOURCE_HEADLINES.get(source_kind, ("片段", "片段"))
    dk = source_kind if source_kind != "dispatch" else (str(series[0]["kind"]) if series else "mixed")
    lbl = str(clip_sub_attr(clip, "metadata", "label", "") or "")
    return _simple_headline(prefix, fallback, lbl), dk, None, None, None


def _attach_prev_context(series: list[dict[str, Any]], prev_clip: Any, project: Any) -> None:
    if prev_clip is None or not series:
        return
    pd = max(0.05, float(clip_sub_attr(prev_clip, "timing", "duration", 1.0) or 1.0))
    ps = _series_from_trajectories(prev_clip, pd)[0] or _series_from_frames(prev_clip, project, pd)
    pmap = {str(s["key"]): int(s["end_dmx"]) for s in ps}
    for s in series:
        s["prev_dmx"] = pmap.get(str(s["key"]))


def _extract_series_and_source(
    clip: Any,
    track: Any,
    project: Any,
    duration: float,
) -> tuple[list[dict[str, Any]], str, bool]:
    series, amp_mode, has_fx = _series_from_trajectories(clip, duration)
    preset = str(clip_sub_attr(clip, "effect", "preset_name", "") or "")
    if not series and preset.lower() in ("", "cmd", "recording", "programmer"):
        series = _series_from_frames(clip, project, duration)
    sk = _classify_source(clip, track, series, (amp_mode, has_fx))
    if sk == "effect" and not amp_mode and not has_fx:
        series = [s for s in series if s.get("origin") == "control_trajectory"]
    return series, sk, amp_mode


def _clip_timing_dict(clip: Any) -> dict[str, Any]:
    dur = max(0.05, float(clip_sub_attr(clip, "timing", "duration", 1.0) or 1.0))
    fi = max(0.0, float(clip_sub_attr(clip, "fade", "fade_in", 0.0) or 0.0))
    fo = max(0.0, float(clip_sub_attr(clip, "fade", "fade_out", 0.0) or 0.0))
    return {"in_r": min(0.45, fi / dur), "out_r": min(0.45, fo / dur), "hold_mode": hold_mode_of(clip), "duration": dur}


class ClipScoreCache:
    """Instance-owned bounded LRU cache for resolved Atmosphere clip scores (zero globals)."""

    def __init__(self, max_entries: int = DEFAULT_MAX_CACHE) -> None:
        self._max_entries = max(16, int(max_entries))
        self._entries: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()

    def get(self, key: tuple[Any, ...]) -> dict[str, Any] | None:
        hit = self._entries.get(key)
        if hit is not None:
            self._entries.move_to_end(key)
        return hit

    def put(self, key: tuple[Any, ...], payload: dict[str, Any]) -> None:
        self._entries[key] = payload
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def invalidate(self, clip_id: str | None = None) -> None:
        if clip_id is None:
            self._entries.clear()
            return
        for key in [k for k in self._entries if k and k[0] == clip_id]:
            self._entries.pop(key, None)

    def __len__(self) -> int:
        return len(self._entries)


def resolve_clip_score(
    clip: Any,
    track: Any = None,
    project: Any = None,
    prev_clip: Any = None,
    display_unit: str = "percent",
    *,
    cache: ClipScoreCache | None = None,
) -> dict[str, Any]:
    """Resolve semantic choreography score for Atmosphere Mode (trajectory-first, DMX-fallback)."""
    trajs = clip_sub_attr(clip, "metadata", "trajectories", {}) or {}
    traj_sig = ";".join(f"{k}:{len(v)}" for k, v in sorted(trajs.items())) if isinstance(trajs, Mapping) else ""
    fp = _score_fingerprint(clip, prev_clip, project, traj_sig)
    clip_id = str(getattr(clip, "id", id(clip)))
    mem_key = (
        clip_id,
        fp,
        getattr(track, "id", None),
        clip_sub_attr(prev_clip, "timing", "duration", None),
        id(project),
        topview_layout_key(project),
        len(clip_sub_attr(clip, "sequential", "base_order_fixture_ids", ()) or ()),
    )

    if cache is not None:
        cached = cache.get(mem_key)
        if cached is not None:
            return {**cached, "headline": format_score_headline(cached, display_unit), "display_unit": display_unit}

    persisted = clip_sub_attr(clip, "metadata", "score_meta", None)
    if isinstance(persisted, Mapping) and persisted.get("v") == SCHEMA_VERSION and persisted.get("fp") == fp:
        hydrated = {**persisted, "fixture_map": build_fixture_minimap(clip, track, project)}
        if cache is not None:
            cache.put(mem_key, hydrated)
        return {**hydrated, "headline": format_score_headline(hydrated, display_unit), "display_unit": display_unit}

    dur = max(0.05, float(clip_sub_attr(clip, "timing", "duration", 1.0) or 1.0))
    series, source_kind, amp_mode = _extract_series_and_source(clip, track, project, dur)
    _attach_prev_context(series, prev_clip, project)
    preset = str(clip_sub_attr(clip, "effect", "preset_name", "") or "")
    label = str(clip_sub_attr(clip, "metadata", "label", "") or "")
    fx_family, fx_variant = classify_effect_family(preset, label)
    wing_tags = extract_wing_block_tags(clip)
    if amp_mode and "幅度控制" not in wing_tags:
        wing_tags.insert(0, "幅度控制")
    base_hl, dk, st_ch, st_from, st_to = _compose_headline_and_kind(clip, source_kind, series, (amp_mode, fx_family))
    origin_meta = extract_clip_origin_meta(clip)
    rgb_swatch = _derive_rgb_swatch(clip, series)

    score: dict[str, Any] = {
        "v": SCHEMA_VERSION,
        "fp": fp,
        "source_kind": source_kind,
        "source_label": SOURCE_LABELS.get(source_kind, "片段"),
        "base_headline": base_hl,
        "step_channel": st_ch,
        "step_from_dmx": st_from,
        "step_to_dmx": st_to,
        "data_kind": dk,
        "effect_family": fx_family,
        "effect_variant": fx_variant,
        "amp_control_mode": amp_mode,
        "wing_block_tags": wing_tags,
        "channel_series": series,
        "rgb_swatch": list(rgb_swatch) if rgb_swatch is not None else None,
        "timing": _clip_timing_dict(clip),
        "post_ops": translate_post_ops(clip, project),
        "fixture_map": build_fixture_minimap(clip, track, project),
        **origin_meta,
    }
    if cache is not None:
        cache.put(mem_key, score)
    return {**score, "headline": format_score_headline(score, display_unit), "display_unit": display_unit}


__all__ = [
    "DEFAULT_MAX_CACHE",
    "ORIGIN_META_KEYS",
    "SCHEMA_VERSION",
    "SOURCE_LABELS",
    "ClipScoreCache",
    "extract_clip_origin_meta",
    "format_score_headline",
    "format_score_value",
    "macro_display_name",
    "resolve_clip_score",
]
