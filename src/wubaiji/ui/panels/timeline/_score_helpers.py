"""Pure-Python helpers for Timeline Atmosphere Mode score semantics & TopView minimap geometry.

STRICTLY ZERO Qt imports, ZERO global mutable singletons, ZERO hardcoded `#RRGGBB` literals.
Works natively with v3 immutable `Clip` / `Track` / `ProjectDocument` domain structs.
"""

from __future__ import annotations

import math
import re
import zlib
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from wubaiji.domain.enums import ChannelType

DIR_ZH: Final[dict[str, str]] = {
    "ltr": "从左到右",
    "rtl": "从右到左",
    "ftb": "从前到后",
    "btf": "从后到前",
    "cw": "顺时针",
    "ccw": "逆时针",
    "ctr": "中心向外",
    "rtc": "外圈向心",
    "alt": "奇偶交替",
    "alt_block": "隔块交替",
    "random": "随机顺序",
    "wave": "波浪渐变",
    "cascade": "级联展开",
    "rev_cascade": "逆向级联",
    "zigzag": "折返之字",
}

FORCE_ZH: Final[dict[str, str]] = {
    "gentle": "轻柔",
    "soft": "柔和",
    "natural": "自然",
    "strong": "强劲",
    "blast": "气爆",
}

HOLD_ZH: Final[dict[str, str]] = {
    "last_frame": "保持末帧",
    "last_cycle": "保持末周期",
}

EFFECT_FAMILIES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("fire", ("fire", "flame", "ember", "spark", "热", "火", "焰", "爆")),
    ("wave", ("wave", "ripple", "water", "tide", "ocean", "涟漪", "水波", "波浪", "潮")),
    ("aurora", ("aurora", "rainbow", "prism", "color", "极光", "彩虹", "霓", "渐变")),
    ("chase", ("chase", "pulse", "strobe", "flash", "step", "追光", "跑马", "脉冲", "闪")),
    ("motor", ("swing", "fan", "pendulum", "circle", "sinus", "摆", "扇", "圆", "正弦")),
)

CHANNEL_SHORT_ZH: Final[dict[str, str]] = {
    "motor_x": "电机 X",
    "motor_y": "电机 Y",
    "motor_z": "电机 Z",
    "motor_x_fine": "电机 X微调",
    "motor_y_fine": "电机 Y微调",
    "motor_z_fine": "电机 Z微调",
    "pump": "水泵",
    "valve": "电磁阀",
    "dimmer": "亮度",
    "R": "红",
    "G": "绿",
    "B": "蓝",
    "W": "白",
    "fog": "雾量",
    "laser": "激光",
}

DOMAIN_KINDS: Final[dict[str, str]] = {
    "motor_x": "motor_x",
    "motor_y": "motor_y",
    "motor_z": "motor_z",
    "motor_x_fine": "motor_x",
    "motor_y_fine": "motor_y",
    "motor_z_fine": "motor_z",
    "pump": "pump",
    "valve": "valve",
    "dimmer": "color_light",
    "R": "color_light",
    "G": "color_light",
    "B": "color_light",
    "W": "color_light",
}

_WING_TAG_RE: Final[re.Pattern[str]] = re.compile(r"(\d+\s*[翼块组])")


def clip_sub_attr(clip: Any, sub_name: str, field_name: str, default: Any = None) -> Any:
    """Read a field from v3 decomposed Clip sub-struct, falling back to flat legacy attribute."""
    sub = getattr(clip, sub_name, None)
    if sub is not None and hasattr(sub, field_name):
        return getattr(sub, field_name)
    return getattr(clip, field_name, default)


def enum_str(value: Any, default: str = "") -> str:
    """Convert StrEnum or plain value into a clean string."""
    if value is None:
        return default
    raw = getattr(value, "value", value)
    return str(raw) if raw is not None else default


def channel_label_zh(ch_type: str) -> str:
    """Return concise localized Chinese label for a DMX channel code."""
    key = str(ch_type) if ch_type else ""
    if key in CHANNEL_SHORT_ZH:
        return CHANNEL_SHORT_ZH[key]
    try:
        return ChannelType(key).label().split()[0]
    except ValueError:
        return key or "通道"


def domain_kind_for(ch_type: str) -> str:
    """Map raw channel code to semantic display domain kind."""
    return DOMAIN_KINDS.get(str(ch_type or ""), "other")


def format_score_value(
    norm_val: float,
    raw_dmx: int | None = None,
    display_unit: str = "percent",
    *,
    unit_kind: str = "dmx",
    raw_scale: float = 255.0,
) -> str:
    """Format normalized [0..1] / DMX [0..255] or parameter-scaled value accurately."""
    clamped = max(0.0, min(1.0, float(norm_val or 0.0)))
    if unit_kind == "param":
        val = clamped * float(raw_scale or 1.0)
        txt = f"{val:.2f}".rstrip("0").rstrip(".")
        return txt or "0"
    raw = round(clamped * 255.0) if raw_dmx is None else round(float(raw_dmx))
    dmx = max(0, min(255, raw))
    if str(display_unit or "percent") == "dmx":
        return str(dmx)
    pct = round((dmx / 255.0) * 100.0) if raw_dmx is not None else round(clamped * 100.0)
    return f"{pct}%"


def _sample_at(ordered: Sequence[tuple[float, float]], target_t: float) -> float:
    for idx in range(len(ordered) - 1):
        t0, v0 = ordered[idx]
        t1, v1 = ordered[idx + 1]
        if target_t <= t1 and t1 > t0:
            frac = max(0.0, min(1.0, (target_t - t0) / (t1 - t0)))
            return round(v0 + (v1 - v0) * frac, 4)
    return round(ordered[-1][1], 4)


def resample_points(pts: Sequence[tuple[float, float]], duration: float, count: int = 32) -> list[float]:
    """Resample `(t, norm_val)` points onto `[0, duration]` with `count` uniform samples."""
    n = max(2, int(count))
    if not pts:
        return [0.0] * n
    ordered = sorted((float(t), max(0.0, min(1.0, float(v)))) for t, v in pts)
    if len(ordered) == 1:
        return [round(ordered[0][1], 4)] * n
    span = max(0.05, float(duration or ordered[-1][0] or 1.0))
    return [_sample_at(ordered, span * (i / float(n - 1))) for i in range(n)]


def classify_effect_family(preset_name: str, label: str = "") -> tuple[str, int]:
    """Map effect preset/label to 1 of 5 animation families + deterministic variant `0..2`."""
    text = f"{preset_name} {label}".strip().lower()
    family = next((name for name, toks in EFFECT_FAMILIES if any(t in text for t in toks)), "wave")
    return family, int(zlib.crc32((text or family).encode("utf-8")) % 3)


def _has_two_way_range(trajs: Mapping[str, Any]) -> bool:
    for key, seq in trajs.items():
        if not str(key).startswith("programmer|range|") or not seq:
            continue
        last_entry = seq[-1]
        last_v = last_entry[1] if isinstance(last_entry, (list, tuple)) and len(last_entry) >= 2 else None
        if isinstance(last_v, (list, tuple)) and last_v and str(last_v[0]) == "two_way":
            return True
    return False


def extract_wing_block_tags(clip: Any) -> list[str]:
    """Extract wing/block symmetry tags from clip label, preset name & trajectories."""
    tags: list[str] = []
    label = str(clip_sub_attr(clip, "metadata", "label", "") or "")
    preset = str(clip_sub_attr(clip, "effect", "preset_name", "") or "")
    text = f"{label} {preset}"
    for match in _WING_TAG_RE.finditer(text):
        tok = match.group(1).replace(" ", "")
        if tok not in tags:
            tags.append(tok)
    trajs = clip_sub_attr(clip, "metadata", "trajectories", {}) or {}
    sym = ("镜像" in text) or ("对称" in text) or (isinstance(trajs, Mapping) and _has_two_way_range(trajs))
    if sym and "对称翼" not in tags:
        tags.append("对称翼")
    return tags[:3]


def _project_fixture_profiles(project: Any) -> Sequence[Any]:
    if project is None:
        return ()
    profiles = getattr(project, "fixture_profiles", None)
    if profiles:
        return profiles
    return getattr(project, "fixture_defs", ()) or ()


def _register_fixture(fix: Any, fdef: Any, out: dict[tuple[int, int], tuple[str, str]]) -> None:
    uni = int(getattr(fix, "universe", 1) or 1)
    start = int(getattr(fix, "start_channel", 1) or 1)
    for off, ct_raw in enumerate(getattr(fdef, "channels", ()) or ()):
        ct = enum_str(ct_raw)
        out[(uni, start + off)] = (ct, channel_label_zh(ct))


def build_channel_map(project: Any) -> dict[tuple[int, int], tuple[str, str]]:
    """Map `(universe_1based, ch_1based) -> (channel_type, label_zh)` from project patch."""
    if project is None:
        return {}
    defs = {str(d.id): d for d in _project_fixture_profiles(project)}
    out: dict[tuple[int, int], tuple[str, str]] = {}
    for fix in getattr(project, "fixtures", ()) or ():
        fdef = defs.get(str(getattr(fix, "def_id", "")))
        if fdef is not None:
            _register_fixture(fix, fdef, out)
    return out


# ── Post-Processing Provenance Translation ───────────────────────────────────


def _pick_dir_code(clip: Any) -> str:
    for field_name in ("fade_in_direction", "fade_out_direction", "fade_direction"):
        val = str(clip_sub_attr(clip, "fade", field_name, "none") or "none").lower()
        if val != "none":
            return val
    return "none"


def _direction_post_op(clip: Any) -> dict[str, Any] | None:
    dir_code = _pick_dir_code(clip)
    groups = max(1, int(clip_sub_attr(clip, "sequential", "fade_groups", 1) or 1))
    seq_mode = str(clip_sub_attr(clip, "sequential", "fade_group_sequence_mode", "parallel") or "parallel").lower()
    overrides = clip_sub_attr(clip, "sequential", "fade_group_direction_overrides", ()) or ()
    if dir_code == "none" and groups <= 1 and not overrides:
        return None
    dir_zh = DIR_ZH.get(dir_code, "" if dir_code == "none" else dir_code)
    prefix = f"顺序{groups}组" if seq_mode == "sequential" else (f"分{groups}组" if groups > 1 else "单组")
    lbl = f"{prefix} · {dir_zh}" if dir_zh else prefix
    return {
        "kind": "direction",
        "label": f"{lbl} +{len(overrides)}" if overrides else lbl,
        "meta": {"dir_code": dir_code, "groups": groups, "seq_mode": seq_mode},
    }


def _motor_post_op(clip: Any) -> dict[str, Any] | None:
    mf = str(clip_sub_attr(clip, "post", "motor_force_preset", "") or "").strip().lower()
    if mf and mf not in ("bypass", "none"):
        return {
            "kind": "motor_opt",
            "label": f"力度 · {FORCE_ZH.get(mf, mf)}",
            "meta": {
                "accel": float(clip_sub_attr(clip, "post", "motor_force_accel", 0.2) or 0.2),
                "cruise": float(clip_sub_attr(clip, "post", "motor_force_cruise", 0.6) or 0.6),
                "decel": float(clip_sub_attr(clip, "post", "motor_force_decel", 0.2) or 0.2),
            },
        }
    ph_amt = float(clip_sub_attr(clip, "post", "motor_transition_phase_amount", 0.0) or 0.0)
    if bool(clip_sub_attr(clip, "post", "motor_transition_phase_enabled", False)) and ph_amt > 0.0:
        return {
            "kind": "motor_opt",
            "label": f"相位差 {round(ph_amt * 100)}%",
            "meta": {"accel": 0.2, "cruise": 0.6, "decel": 0.2},
        }
    return None


def _smooth_op(clip: Any) -> dict[str, Any] | None:
    sm = str(
        clip_sub_attr(clip, "post", "smooth_preset_name", "") or clip_sub_attr(clip, "post", "smooth_preset", "") or ""
    ).strip()
    if not sm or sm.lower() in ("bypass", "none"):
        return None
    return {"kind": "smooth", "label": f"平滑 · {sm}", "meta": {"preset": sm}}


def hold_mode_of(clip: Any) -> str:
    """Resolve normalized hold mode string (`none` | `last_frame` | `last_cycle`)."""
    hm = enum_str(clip_sub_attr(clip, "timing", "hold_mode", "none"), "none").lower()
    if hm == "none" and bool(clip_sub_attr(clip, "timing", "hold_last_frame", False)):
        return "last_cycle"
    return hm


def _light_track_op(clip: Any) -> dict[str, Any] | None:
    enabled = bool(
        clip_sub_attr(clip, "light_tracking", "enabled", False) or getattr(clip, "light_tracking_enabled", False)
    )
    if not enabled:
        return None
    raw_src = clip_sub_attr(clip, "light_tracking", "source", None) or getattr(clip, "light_tracking_source", "pump")
    src_zh = "阀" if str(raw_src) == "valve" else "泵"
    color = str(clip_sub_attr(clip, "light_tracking", "color", "") or getattr(clip, "light_tracking_color", "") or "")
    return {"kind": "light_track", "label": f"灯跟踪 · {src_zh}", "meta": {"color": color}}


def _precharge_op(clip: Any) -> dict[str, Any] | None:
    if not bool(clip_sub_attr(clip, "post", "precharge_enabled", False)):
        return None
    raw_ms = clip_sub_attr(clip, "post", "precharge_lead_ms", None)
    ms = 1000.0 if raw_ms is None else max(0.0, float(raw_ms))
    return {"kind": "precharge", "label": f"泵预充 {round(ms)}ms", "meta": {"ms": ms}}


def _fade_op(clip: Any, hm: str) -> dict[str, Any] | None:
    fi = float(clip_sub_attr(clip, "fade", "fade_in", 0.0) or 0.0)
    fo = 0.0 if hm in HOLD_ZH else float(clip_sub_attr(clip, "fade", "fade_out", 0.0) or 0.0)
    if fi <= 0.01 and fo <= 0.01:
        return None
    dur = max(0.05, float(clip_sub_attr(clip, "timing", "duration", 1.0) or 1.0))
    parts = ([f"淡入{fi:.1f}s"] if fi > 0.01 else []) + ([f"淡出{fo:.1f}s"] if fo > 0.01 else [])
    return {
        "kind": "fade",
        "label": " · ".join(parts),
        "meta": {"in_r": min(0.45, fi / dur), "out_r": min(0.45, fo / dur)},
    }


def _limiter_op(clip: Any) -> dict[str, Any] | None:
    ml = float(clip_sub_attr(clip, "post", "motor_limit_scale", 1.0) or 1.0)
    pm = float(clip_sub_attr(clip, "post", "pump_master_scale", 1.0) or 1.0)
    dps = float(clip_sub_attr(clip, "post", "motor_speed_limit_dps", 0.0) or 0.0)
    if ml >= 0.999 and pm >= 0.999 and dps <= 0.0:
        return None
    return {"kind": "limiter", "label": "滤网限幅", "meta": {"motor": ml, "pump": pm}}


def _project_studio_sheets(project: Any) -> Sequence[Any]:
    if project is None:
        return ()
    substores = getattr(project, "substores", None)
    if substores is not None:
        cs = getattr(substores, "clip_studio_state", None)
        if cs is not None and getattr(cs, "sheets", None):
            return cs.sheets
    state = getattr(project, "clip_studio_state", None)
    if isinstance(state, Mapping) and isinstance(state.get("sheets"), Sequence):
        return state["sheets"]
    return getattr(project, "clip_process_sheets", ()) or ()


def _studio_post_op(clip: Any, project: Any) -> dict[str, Any] | None:
    sid = str(clip_sub_attr(clip, "post", "process_sheet_id", "") or "")
    if not sid:
        return None
    name = "绑定方案"
    for sheet in _project_studio_sheets(project):
        sh_id = sheet.get("id") if isinstance(sheet, Mapping) else getattr(sheet, "id", "")
        if str(sh_id) == sid:
            sh_name = sheet.get("name") if isinstance(sheet, Mapping) else getattr(sheet, "name", "")
            name = str(sh_name or name)
            break
    return {"kind": "studio_sheet", "label": f"Studio · {name}", "meta": {"sheet_id": sid}}


def translate_post_ops(clip: Any, project: Any = None) -> list[dict[str, Any]]:
    """Translate clip post-processing fields & bound Clip Studio sheet into score overlay ops."""
    hm = hold_mode_of(clip)
    hold_op = {"kind": "hold", "label": HOLD_ZH[hm], "meta": {"mode": hm}} if hm in HOLD_ZH else None
    ops = (
        _direction_post_op(clip),
        _smooth_op(clip),
        _motor_post_op(clip),
        hold_op,
        _light_track_op(clip),
        _precharge_op(clip),
        _fade_op(clip, hm),
        _limiter_op(clip),
        _studio_post_op(clip, project),
    )
    return [op for op in ops if op is not None]


# ── Pure-Python TopView Fixture Minimap Geometry ─────────────────────────────


def _finite_xy(x: Any, y: Any) -> tuple[float, float] | None:
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError, OverflowError):
        return None
    return (fx, fy) if math.isfinite(fx) and math.isfinite(fy) else None


def _topview_state_of(project: Any) -> Any:
    if project is None:
        return None
    substores = getattr(project, "substores", None)
    if substores is not None and getattr(substores, "topview_state", None) is not None:
        return substores.topview_state
    return getattr(project, "topview_state", None)


def topview_layout_key(project: Any) -> tuple[int, str]:
    """Return lightweight cache key identifying the active TopView layout."""
    state = _topview_state_of(project)
    if state is None:
        return (0, "")
    if isinstance(state, Mapping):
        return (id(state), str(state.get("active_page", 0)))
    return (id(state), str(getattr(state, "active_page_id", "")))


def _ordered_topview_pages(state: Any) -> Sequence[Any]:
    if isinstance(state, Mapping):
        pages = list(state.get("pages") or ())
        active = state.get("active_page")
        if isinstance(active, int) and 0 <= active < len(pages):
            return (pages[active], *pages[:active], *pages[active + 1 :])
        return pages
    pages = list(getattr(state, "pages", ()) or ())
    active_id = str(getattr(state, "active_page_id", "") or "")
    if active_id:
        idx = next(
            (i for i, pg in enumerate(pages) if isinstance(pg, Mapping) and str(pg.get("id", "")) == active_id),
            None,
        )
        if idx is not None:
            return (pages[idx], *pages[:idx], *pages[idx + 1 :])
    return pages


def _page_positions(page: Any, remaining: set[str]) -> list[tuple[str, tuple[float, float]]]:
    if not isinstance(page, Mapping):
        return []
    coords = page.get("fixtures") or {}
    if not isinstance(coords, Mapping):
        return []
    visible = page.get("visible_fixture_ids", coords) or ()
    out: list[tuple[str, tuple[float, float]]] = []
    for fid in remaining.intersection(str(v) for v in visible):
        entry = coords.get(fid)
        if isinstance(entry, Mapping):
            pt = _finite_xy(entry.get("x"), entry.get("y"))
            if pt is not None:
                out.append((fid, pt))
    return out


def topview_fixture_positions(project: Any, fixture_ids: Iterable[str]) -> dict[str, tuple[float, float]]:
    """Use visible authored TopView placements, preferring the active page."""
    state = _topview_state_of(project)
    if state is None:
        return {}
    remaining = {str(fid) for fid in fixture_ids}
    positions: dict[str, tuple[float, float]] = {}
    for page in _ordered_topview_pages(state):
        for fid, pt in _page_positions(page, remaining):
            positions[fid] = pt
            remaining.discard(fid)
        if not remaining:
            break
    return positions


def fixture_thumbnail_xy(fixture: Any) -> tuple[float, float]:
    """Extract canonical 2D plan position `(x, y)` from a FixtureInstance."""
    for k0, k1 in (("pos_x", "pos_y"), ("x", "y"), ("world_x", "world_z")):
        pt = _finite_xy(getattr(fixture, k0, None), getattr(fixture, k1, None))
        if pt is not None and pt != (0.0, 0.0):
            return pt
    return (0.0, 0.0)


def normalize_fixture_thumbnail(
    rows: Sequence[tuple[float, float, int, int, str]],
) -> tuple[list[tuple[float, float, int, int, str]], tuple[float, float]]:
    """Fit fixture coordinates into `[0, 1] x [0, 1]` while preserving aspect ratio."""
    if not rows:
        return [], (0.0, 0.0)
    left = min(r[0] for r in rows)
    right = max(r[0] for r in rows)
    top = min(r[1] for r in rows)
    bottom = max(r[1] for r in rows)
    span_x, span_y = right - left, bottom - top
    span = max(span_x, span_y) or 1.0
    cx, cy = left + span_x * 0.5, top + span_y * 0.5
    normed = [(0.5 + (x - cx) / span, 0.5 + (y - cy) / span, active, order, fid) for x, y, active, order, fid in rows]
    return normed, (span_x / span, span_y / span)


def fit_fixture_thumbnail(width: float, height: float, extent: tuple[float, float]) -> float:
    """Compute uniform pixel scale fitting normalized `extent` inside `(width, height)`."""
    span_x, span_y = extent
    if span_x or span_y:
        sx = width / span_x if span_x else math.inf
        sy = height / span_y if span_y else math.inf
        return min(sx, sy)
    return min(width, height)


def fixture_thumbnail_cells(
    points: Iterable[tuple[Any, ...]],
    cell_size: float,
) -> list[tuple[Any, ...]]:
    """Retain highest-priority point per spatial cell, returning active points last."""
    step = max(1e-6, float(cell_size))
    cells: dict[tuple[int, int], tuple[Any, ...]] = {}
    for pt in points:
        x, y, prio = float(pt[0]), float(pt[1]), pt[2]
        cell = (math.floor(x / step), math.floor(y / step))
        other = cells.get(cell)
        if other is None or prio > other[2]:
            cells[cell] = pt
    return sorted(cells.values(), key=lambda pt: pt[2])


def _fixture_hits_channels(fix: Any, defs: Mapping[str, Any], active_by_uni: Mapping[int, set[int]]) -> bool:
    chs = active_by_uni.get(int(getattr(fix, "universe", 1) or 1))
    if not chs:
        return False
    fdef = defs.get(str(getattr(fix, "def_id", "")))
    span = max(1, len(getattr(fdef, "channels", ()) or ()))
    start = int(getattr(fix, "start_channel", 1) or 1)
    return any((start + i) in chs for i in range(span))


def _active_fixture_ids(clip: Any, project: Any) -> set[str]:
    base_ids = {str(fid) for fid in (clip_sub_attr(clip, "sequential", "base_order_fixture_ids", ()) or ()) if fid}
    if base_ids or project is None:
        return base_ids
    active_by_uni = getattr(clip, "active_channels_by_universe", None) or {}
    if not isinstance(active_by_uni, Mapping) or not active_by_uni:
        return set()
    channels = {int(u): {int(ch) for ch in vals} for u, vals in active_by_uni.items() if vals}
    defs = {str(d.id): d for d in _project_fixture_profiles(project)}
    return {
        str(fix.id) for fix in (getattr(project, "fixtures", ()) or ()) if _fixture_hits_channels(fix, defs, channels)
    }


def _peer_fixtures(fixtures: Sequence[Any], active_ids: set[str], track: Any) -> tuple[list[Any], set[str]]:
    def_ids = {str(f.def_id) for f in fixtures if str(f.id) in active_ids and getattr(f, "def_id", "")}
    if not def_ids and track is not None:
        unis = {int(u) for u in (getattr(track, "universes", ()) or ())}
        def_ids = {
            str(f.def_id) for f in fixtures if int(getattr(f, "universe", 1)) in unis and getattr(f, "def_id", "")
        }
    peers = [f for f in fixtures if str(getattr(f, "def_id", "")) in def_ids] if def_ids else list(fixtures)
    return peers, def_ids


def build_fixture_minimap(clip: Any, track: Any = None, project: Any = None) -> dict[str, Any]:
    """Plot same-type fixtures in project, highlighting clip's active fixtures for the card minimap."""
    fixtures = list(getattr(project, "fixtures", ()) or ()) if project is not None else []
    if not fixtures:
        return {"type_label": "", "active_count": 0, "total_count": 0, "extent": (1.0, 1.0), "dots": []}
    active_ids = _active_fixture_ids(clip, project)
    peers, def_ids = _peer_fixtures(fixtures, active_ids, track)
    if not peers:
        return {"type_label": "", "active_count": 0, "total_count": 0, "extent": (1.0, 1.0), "dots": []}
    base_order = clip_sub_attr(clip, "sequential", "base_order_fixture_ids", ()) or ()
    order_map = {str(fid): idx for idx, fid in enumerate(base_order)}
    positions = topview_fixture_positions(project, (str(f.id) for f in peers))
    rows: list[tuple[float, float, int, int, str]] = []
    for fx in peers:
        fid = str(fx.id)
        x, y = positions[fid] if fid in positions else fixture_thumbnail_xy(fx)
        rows.append((x, y, int(fid in active_ids), order_map.get(fid, -1), fid))
    normed, extent = normalize_fixture_thumbnail(rows)
    cells = fixture_thumbnail_cells(normed, 1.0 / 64.0)
    defs = {str(d.id): str(getattr(d, "name", "")) for d in _project_fixture_profiles(project)}
    names = [defs[did] for did in sorted(def_ids) if defs.get(did)]
    return {
        "type_label": names[0][:10] if names else "",
        "active_count": sum(1 for f in peers if str(f.id) in active_ids),
        "total_count": len(peers),
        "extent": extent,
        "dots": [[round(float(c[0]), 4), round(float(c[1]), 4), int(c[2]), int(c[3])] for c in cells],
    }


__all__ = [
    "CHANNEL_SHORT_ZH",
    "DIR_ZH",
    "DOMAIN_KINDS",
    "EFFECT_FAMILIES",
    "FORCE_ZH",
    "HOLD_ZH",
    "build_channel_map",
    "build_fixture_minimap",
    "channel_label_zh",
    "classify_effect_family",
    "clip_sub_attr",
    "domain_kind_for",
    "enum_str",
    "extract_wing_block_tags",
    "fit_fixture_thumbnail",
    "fixture_thumbnail_cells",
    "fixture_thumbnail_xy",
    "format_score_value",
    "hold_mode_of",
    "normalize_fixture_thumbnail",
    "resample_points",
    "topview_fixture_positions",
    "topview_layout_key",
    "translate_post_ops",
]
