"""Single-source ordering, 21 effect directions, spatial scope, wings/block, and width scaling.

Zero Qt imports, zero global mutable singletons, 100% parity with legacy
`effect_engine` + `effect_directions` + `effect_spatial_semantics` + `wing_block`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final, TypeVar

import numpy as np

T = TypeVar("T")

SORT_MODES: Final[tuple[str, ...]] = ("index", "linear_x", "linear_y", "radial", "grid_row", "grid_col")

EFFECT_DIRECTIONS: Final[tuple[str, ...]] = (
    "default",
    "reverse",
    "left_to_right",
    "right_to_left",
    "front_to_back",
    "back_to_front",
    "diag_tl_br",
    "diag_br_tl",
    "diag_bl_tr",
    "diag_tr_bl",
    "center_out",
    "edge_in",
    "clockwise",
    "counterclockwise",
    "alternate",
    "alternate_block",
    "wave",
    "cascade",
    "reverse_cascade",
    "zigzag",
    "random",
)

ADVANCED_DIRECTIONS: Final[tuple[str, ...]] = (
    "clockwise",
    "counterclockwise",
    "alternate",
    "alternate_block",
    "wave",
    "cascade",
    "reverse_cascade",
    "zigzag",
    "random",
)
ORDER_DIRECTIONS: Final[tuple[str, ...]] = ("clockwise", "counterclockwise")
PHASE_DIRECTIONS: Final[tuple[str, ...]] = tuple(d for d in ADVANCED_DIRECTIONS if d not in ORDER_DIRECTIONS)

DIRECTION_ALIASES: Final[dict[str, str]] = {
    "cw": "clockwise",
    "ccw": "counterclockwise",
    "anti_clockwise": "counterclockwise",
    "anticlockwise": "counterclockwise",
    "alt": "alternate",
    "alt_block": "alternate_block",
    "rev_cascade": "reverse_cascade",
}

EFFECT_APPLICATION_SCOPES: Final[tuple[str, ...]] = ("both", "whole", "sequence")
EFFECT_SPATIAL_SCOPES: Final[tuple[str, ...]] = ("per_shape", "global")

_EFFECT_DIRECTION_AXIS: Final[dict[str, tuple[str, bool]]] = {
    "left_to_right": ("x", False),
    "right_to_left": ("x", True),
    "front_to_back": ("y", False),
    "back_to_front": ("y", True),
    "diag_tl_br": ("x", False),
    "diag_bl_tr": ("x", False),
    "diag_br_tl": ("x", True),
    "diag_tr_bl": ("x", True),
}

_EFFECT_DIRECTION_COORD: Final[frozenset[str]] = frozenset(_EFFECT_DIRECTION_AXIS) | {"center_out", "edge_in"}
_EFFECT_DIRECTION_ALL: Final[frozenset[str]] = _EFFECT_DIRECTION_COORD | {"reverse"} | frozenset(ADVANCED_DIRECTIONS)

_PHASE_MIRROR: Final[dict[str, str]] = {
    "left_to_right": "right_to_left",
    "right_to_left": "left_to_right",
    "front_to_back": "back_to_front",
    "back_to_front": "front_to_back",
    "diag_tl_br": "diag_br_tl",
    "diag_br_tl": "diag_tl_br",
    "diag_bl_tr": "diag_tr_bl",
    "diag_tr_bl": "diag_bl_tr",
    "center_out": "edge_in",
    "edge_in": "center_out",
    "clockwise": "counterclockwise",
    "counterclockwise": "clockwise",
    "reverse": "left_to_right",
}

_WIDTH_INVERSE_PARAMS: Final[tuple[str, ...]] = (
    "phase_step",
    "phase_diff",
    "fan_phase",
    "fan_phase_diff",
    "spatial_freq",
)
_WIDTH_DIRECT_PARAMS: Final[tuple[str, ...]] = ("width", "pulse_width", "density")

PHASE_ADVANCE_PRESETS: Final[frozenset[str]] = frozenset(
    {
        "chase_strobe_random",
        "color_aurora",
        "color_fire",
        "color_ocean",
        "combo_breathe_chase",
        "cur_adv_ca110s1",
        "cur_adv_ca184s1",
        "cur_adv_firewalls1",
        "cur_adv_geysers1",
        "cur_adv_shepards1",
        "cur_adv_tidemodels1",
        "cur_adv_turings1",
        "cur_adv_voronois1",
        "cur_amb_fire_s42",
        "cur_amb_fire_s43",
        "cur_arr_breathe_grps141",
        "cur_arr_breathe_grps143",
        "cur_arr_cascades141",
        "cur_arr_cascades143",
        "cur_breathe_breathe_s19",
        "cur_color2_colorpulse_s83",
        "cur_color2_sparkles_s86",
        "cur_color2_starfield_s85",
        "cur_color_fire_s29",
        "cur_fan_fan_steps1",
        "cur_fnt2_tide_s103",
        "cur_form_bronze_bells_y",
        "cur_form_compass_rose_y",
        "cur_form_compass_roses1",
        "cur_form_dnas1",
        "cur_form_dualwave_y",
        "cur_form_fireworks_rings1",
        "cur_form_flutter_y",
        "cur_form_funnels1",
        "cur_form_galaxy_y",
        "cur_form_galaxys1",
        "cur_form_glissando_y",
        "cur_form_hexagon_breath_y",
        "cur_form_hexagon_breaths1",
        "cur_form_horns1",
        "cur_form_jellyfishs1",
        "cur_form_moon_phasess1",
        "cur_form_mountains_y",
        "cur_form_mountainss1",
        "cur_form_peacock_closes1",
        "cur_form_phyllo_y",
        "cur_form_phyllos1",
        "cur_form_satellite_y",
        "cur_form_satellites1",
        "cur_form_school_y",
        "cur_form_schools1",
        "cur_form_silk_ribbon_y",
        "cur_form_silk_ribbons1",
        "cur_form_spiral_in_y",
        "cur_form_spiral_ins1",
        "cur_form_spreads1",
        "cur_form_star_trails_y",
        "cur_form_star_trailss1",
        "cur_form_tides1",
        "cur_form_turns1",
        "cur_form_water_wheel_y",
        "cur_form_water_wheels1",
        "cur_form_waterfall_y",
        "cur_form_waterfalls1",
        "cur_form_weaves1",
        "cur_form_windmill_y",
        "cur_form_windmills1",
        "cur_fseq_bloom_seq",
        "cur_fseq_bloom_seq_slow",
        "cur_fseq_butterfly_love",
        "cur_fseq_butterfly_love_slow",
        "cur_fseq_celestial",
        "cur_fseq_celestial_slow",
        "cur_fseq_daybreak",
        "cur_fseq_daybreak_slow",
        "cur_fseq_four_seasons",
        "cur_fseq_four_seasons_slow",
        "cur_fseq_galaxy_flow",
        "cur_fseq_galaxy_flow_slow",
        "cur_fseq_hundred_birds",
        "cur_fseq_hundred_birds_slow",
        "cur_fseq_kaleido",
        "cur_fseq_kaleido_slow",
        "cur_fseq_nine_heavens",
        "cur_fseq_star_odyssey",
        "cur_fseq_star_odyssey_slow",
        "cur_fseq_tornado",
        "cur_fseq_tornado_slow",
        "cur_fseq_wings",
        "cur_fseq_wings_slow",
        "cur_motor2_precess_fan",
        "cur_motor2_rwalk_fan",
        "cur_motor2_square_path_fan",
        "cur_motor2_star_fan",
        "cur_motor_ballyhoo_fan",
        "cur_motor_circle_fan",
        "cur_motor_ellipse_fan",
        "cur_motor_fig8_fan",
        "cur_motor_lissajous_fan",
        "cur_motor_lissajous_fan_85",
        "cur_motor_sweep_fan",
        "cur_mphys_damped_X",
        "cur_mphys_damped_Y",
        "cur_mphys_inertia_X",
        "cur_mphys_inertia_Y",
        "cur_mphys_overshoot_X",
        "cur_mphys_overshoot_Y",
        "cur_nadv_fracbands1",
        "cur_nadv_wavepackets1",
        "cur_nch_jumpseqs147",
        "cur_nch_jumpseqs148",
        "cur_nch_marquees147",
        "cur_nch_marquees148",
        "cur_nrand_lightnings152",
        "cur_ov_notch",
        "cur_pf_crowns1",
        "cur_pf_geysers1",
        "cur_pf_peakss1",
        "cur_pf_stair_waters1",
        "cur_pf_willows1",
        "cur_r8_noise_flow",
        "cur_r8_plasma",
        "cur_r8a_afterglow",
        "cur_r8a_bandmap",
        "cur_r8a_bassdrive",
        "cur_r8a_breath",
        "cur_r8c_huetour",
        "cur_r8c_moire",
        "cur_r8c_spectral",
        "cur_r8w_gallop",
        "cur_r8w_rings",
        "cur_r8x_quadrant",
        "cur_r8x_spiral",
        "cur_rand2_sparkle_s129",
        "cur_seq_color_journey",
        "cur_valve2_step_water_s128",
        "cur_vg_euclids1",
        "cur_vg_probgates1",
        "cur_vg_sparkles1",
        "cur_wc_crowns153",
        "cur_wc_crowns154",
        "cur_wc_geysers153",
        "cur_wc_geysers154",
        "cur_ws_lotus_water",
        "cur_ws_lotus_water_slow",
        "cur_ws_overture",
        "cur_ws_overture_slow",
        "cur_ws_peacock_show",
        "cur_ws_peacock_show_slow",
        "dynamic_bpm_divider",
        "dynamic_crescendo",
        "joystick_wave_scan",
        "matrix_scroll_v",
        "motor_accel_dragon_v26",
        "motor_breath_layer_v25",
        "motor_breath_open_close_v26",
        "motor_caterpillar_dragon_v27",
        "motor_circle_chase_v35",
        "motor_cross44_fan_v35",
        "motor_cross_half_split_v26",
        "motor_cross_interleave_v26",
        "motor_cross_progressive_v26",
        "motor_cross_quad_v26",
        "motor_cross_wave_v25",
        "motor_dragon_rotate_v26",
        "motor_dual_axis_dragon_v26",
        "motor_elastic_bounce_v28",
        "motor_elastic_dragon_v26",
        "motor_ellipse_chase_v35",
        "motor_fan_spread_gather_v35",
        "motor_figure8_chase_v35",
        "motor_gradient_dragon_v26",
        "motor_matrix_noise_v32",
        "motor_matrix_row_wave_v32",
        "motor_matrix_surge_v32",
        "motor_multi_fan_v26",
        "motor_open_close_screen",
        "motor_spiral_decay_v26",
        "motor_spiral_rise_v25",
        "motor_spiral_spread_v35",
        "motor_swan_lake_v25",
        "motor_triple_dragon_v26",
        "motor_xy_alt_open_v35",
        "pos_heart",
        "pos_linear_scan",
        "pump_matrix_noise_v31",
        "pump_matrix_plaid_v28",
        "pump_matrix_row_wave_v31",
        "pump_matrix_surge_v31",
        "pump_pressure_wave",
        "random_sparkle",
        "wave_bounce",
        "wave_cosine",
        "wave_expo",
        "wave_random",
        "wave_sawtooth",
        "wave_sine",
        "wave_square",
        "wave_triangle",
    }
)

# -----------------------------------------------------------------------------
# Wing & Block Single-Source Topology
# -----------------------------------------------------------------------------

WING_DIRECTION_LOW_TO_HIGH: Final[str] = "low_to_high"
WING_DIRECTION_HIGH_TO_LOW: Final[str] = "high_to_low"
WING_DIRECTION_HIGH_LOW: Final[str] = "high_low"
WING_DIRECTION_LOW_HIGH: Final[str] = "low_high"
WING_DIRECTION_CENTER_OUT: Final[str] = "center_out"
WING_DIRECTION_EDGES_IN: Final[str] = "edges_in"
WING_DIRECTION_MODES: Final[tuple[str, ...]] = (
    WING_DIRECTION_LOW_TO_HIGH,
    WING_DIRECTION_HIGH_TO_LOW,
    WING_DIRECTION_HIGH_LOW,
    WING_DIRECTION_LOW_HIGH,
    WING_DIRECTION_CENTER_OUT,
    WING_DIRECTION_EDGES_IN,
)

_WING_DIR_ALIASES: Final[dict[str, str]] = {
    "": WING_DIRECTION_LOW_TO_HIGH,
    "/": WING_DIRECTION_LOW_TO_HIGH,
    "up": WING_DIRECTION_LOW_TO_HIGH,
    "asc": WING_DIRECTION_LOW_TO_HIGH,
    "ascending": WING_DIRECTION_LOW_TO_HIGH,
    "ltr": WING_DIRECTION_LOW_TO_HIGH,
    "low_high": WING_DIRECTION_LOW_HIGH,
    "low_to_high_then_high_to_low": WING_DIRECTION_LOW_HIGH,
    "\\": WING_DIRECTION_HIGH_TO_LOW,
    "down": WING_DIRECTION_HIGH_TO_LOW,
    "desc": WING_DIRECTION_HIGH_TO_LOW,
    "descending": WING_DIRECTION_HIGH_TO_LOW,
    "rtl": WING_DIRECTION_HIGH_TO_LOW,
    "<": WING_DIRECTION_HIGH_LOW,
    "high_then_low": WING_DIRECTION_HIGH_LOW,
    "high_low": WING_DIRECTION_HIGH_LOW,
    "high_low_high": WING_DIRECTION_HIGH_LOW,
    ">": WING_DIRECTION_LOW_HIGH,
    "low_then_high": WING_DIRECTION_LOW_HIGH,
    "low_high_low": WING_DIRECTION_LOW_HIGH,
    "><": WING_DIRECTION_CENTER_OUT,
    "center_out": WING_DIRECTION_CENTER_OUT,
    "centre_out": WING_DIRECTION_CENTER_OUT,
    "mid_out": WING_DIRECTION_CENTER_OUT,
    "middle_out": WING_DIRECTION_CENTER_OUT,
    "center_to_edges": WING_DIRECTION_CENTER_OUT,
    "center_out_(mid_to_ends)": WING_DIRECTION_CENTER_OUT,
    "<>": WING_DIRECTION_EDGES_IN,
    "edges_in": WING_DIRECTION_EDGES_IN,
    "edge_in": WING_DIRECTION_EDGES_IN,
    "ends_in": WING_DIRECTION_EDGES_IN,
    "outside_in": WING_DIRECTION_EDGES_IN,
    "edges_to_center": WING_DIRECTION_EDGES_IN,
    "edges_in_(ends_to_mid)": WING_DIRECTION_EDGES_IN,
}


def normalize_wing_direction(value: object) -> str:
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    raw = _WING_DIR_ALIASES.get(raw, raw)
    return raw if raw in WING_DIRECTION_MODES else WING_DIRECTION_LOW_TO_HIGH


def chunk_blocks[T](items: Sequence[T], block_size: int) -> list[list[T]]:
    bs = max(1, int(block_size or 1))
    return [list(items[start : start + bs]) for start in range(0, len(items), bs)]


def split_wings[T](blocks: Sequence[list[T]], wings: int) -> list[list[list[T]]]:
    block_list = [list(block) for block in blocks if block]
    if not block_list:
        return []
    wing_count = max(1, min(int(wings or 1), len(block_list)))
    base_len = len(block_list) // wing_count
    remainder = len(block_list) % wing_count
    out: list[list[list[T]]] = []
    cursor = 0
    for wing_idx in range(wing_count):
        count = base_len + (1 if wing_idx < remainder else 0)
        wing = block_list[cursor : cursor + count]
        if wing:
            out.append(wing)
        cursor += count
    return out


def _center_out_order(count: int) -> list[int]:
    if count <= 0:
        return []
    order: list[int] = []
    if count % 2 == 1:
        mid = count // 2
        order.append(mid)
        lo, hi = mid - 1, mid + 1
    else:
        lo, hi = count // 2 - 1, count // 2
    while lo >= 0 or hi < count:
        if hi < count:
            order.append(hi)
            hi += 1
        if lo >= 0:
            order.append(lo)
            lo -= 1
    return order


def _edges_in_order(count: int) -> list[int]:
    if count <= 0:
        return []
    lo, hi = 0, count - 1
    order: list[int] = []
    while lo <= hi:
        order.append(lo)
        lo += 1
        if lo <= hi:
            order.append(hi)
            hi -= 1
    return order


def _direction_order(count: int, direction: object) -> list[int]:
    if count <= 0:
        return []
    mode = normalize_wing_direction(direction)
    if mode == WING_DIRECTION_HIGH_TO_LOW:
        return list(range(count - 1, -1, -1))
    if mode == WING_DIRECTION_LOW_HIGH:
        split = (count + 1) // 2
        return list(range(split)) + list(range(count - 1, split - 1, -1))
    if mode == WING_DIRECTION_HIGH_LOW:
        split = (count + 1) // 2
        return list(range(split - 1, -1, -1)) + list(range(split, count))
    if mode == WING_DIRECTION_CENTER_OUT:
        return _center_out_order(count)
    if mode == WING_DIRECTION_EDGES_IN:
        return _edges_in_order(count)
    return list(range(count))


def build_wing_block_layout[T](
    items: Sequence[T],
    wings: int = 1,
    block_size: int = 1,
    direction: object = WING_DIRECTION_LOW_TO_HIGH,
    *,
    mirror: bool = False,
    reverse: bool = False,
) -> list[tuple[list[list[T]], list[list[T]]]]:
    """Build per-wing block slices with mirror (alternating wing reflection) and reverse."""
    originals = split_wings(chunk_blocks(list(items), block_size), wings)
    orders = [_direction_order(len(wing), direction) for wing in originals]
    for wing_idx, order in enumerate(orders):
        if bool(reverse) != (bool(mirror) and wing_idx % 2 == 1):
            order.reverse()
    return [(wing, [wing[idx] for idx in order]) for wing, order in zip(originals, orders, strict=True)]


def build_wing_block_units[T](
    items: Sequence[T],
    wings: int = 1,
    block_size: int = 1,
    direction: object = WING_DIRECTION_LOW_TO_HIGH,
    *,
    mirror: bool = False,
    reverse: bool = False,
) -> list[list[T]]:
    """Group equal-phase elements across wings/blocks into synchronized virtual units."""
    layout = build_wing_block_layout(items, wings, block_size, direction, mirror=mirror, reverse=reverse)
    unit_count = max((len(wing) for _original, wing in layout), default=0)
    units: list[list[T]] = []
    for pos in range(unit_count):
        unit: list[T] = []
        for _original, wing in layout:
            if pos < len(wing):
                unit.extend(wing[pos])
        if unit:
            units.append(unit)
    return units


# -----------------------------------------------------------------------------
# Spatial Direction, Phase Shaping & Width Helpers
# -----------------------------------------------------------------------------


def normalize_direction(direction: Any) -> str:
    d = str(direction or "").strip().lower()
    return DIRECTION_ALIASES.get(d, d)


def is_phase_advance(preset_id: Any) -> bool:
    return str(preset_id or "") in PHASE_ADVANCE_PRESETS


def effective_params(preset_id: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(params)
    if not is_phase_advance(preset_id):
        return out
    d = str(out.get("_app_direction", "default") or "default")
    mirrored = _PHASE_MIRROR.get(d, d)
    if mirrored != d:
        out["_app_direction"] = mirrored
    return out


def width_factor(params: Any) -> float:
    if not isinstance(params, Mapping):
        return 1.0
    try:
        w = float(params.get("effect_width", 1.0))
    except (TypeError, ValueError):
        return 1.0
    if w >= 0.999:
        return 1.0
    return max(0.001, w)


def narrowed_params(params: Mapping[str, Any]) -> dict[str, Any]:
    w = width_factor(params)
    out = dict(params)
    if w >= 0.999:
        return out
    inv = 1.0 / w
    for key in _WIDTH_INVERSE_PARAMS:
        if key in out:
            try:
                out[key] = float(out[key]) * inv
            except (TypeError, ValueError):
                continue
    for key in _WIDTH_DIRECT_PARAMS:
        if key in out:
            try:
                out[key] = float(out[key]) * w
            except (TypeError, ValueError):
                continue
    return out


def normalize_spatial_scope(scope: Any, light_control_mode: Any = None) -> str:
    s = str(scope or "").strip().lower()
    aliases = {
        "shape": "per_shape",
        "local": "per_shape",
        "group": "per_shape",
        "fixture_group": "per_shape",
        "overall": "global",
        "world": "global",
    }
    s = aliases.get(s, s)
    if s in ("follow", "follow_global", ""):
        mode = str(light_control_mode or "").strip().lower()
        if not mode:
            return "global"
        return "global" if mode == "whole" else "per_shape"
    return s if s in ("per_shape", "global") else "global"


def _xy_of(positions: Mapping[str, Any], fi: Any) -> tuple[float, float]:
    if not positions:
        return 0.0, 0.0
    fid = str(getattr(fi, "id", "") or "")
    p = positions.get(fid)
    if isinstance(p, Mapping):
        try:
            return float(p.get("pos_x", 0.0) or 0.0), float(p.get("pos_y", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0, 0.0
    try:
        return float(getattr(fi, "pos_x", 0.0) or 0.0), float(getattr(fi, "pos_y", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0, 0.0


def sort_fixtures(
    fixtures: Sequence[Any],
    positions: Mapping[str, Any],
    mode: str = "index",
    base_order_ids: Sequence[str] | None = None,
    skip_base_order: bool = False,
) -> list[tuple[int, Any]]:
    indexed = list(enumerate(fixtures))
    effective_base = None if skip_base_order else base_order_ids
    if effective_base:
        by_id = {str(getattr(fi, "id", "")): (idx, fi) for idx, fi in indexed}
        ordered: list[tuple[int, Any]] = []
        present: set[str] = set()
        for raw_fid in effective_base:
            fid = str(raw_fid)
            item = by_id.get(fid)
            if item is not None and fid not in present:
                ordered.append(item)
                present.add(fid)
        if ordered:
            ordered.extend((idx, fi) for idx, fi in indexed if str(getattr(fi, "id", "")) not in present)
            return ordered

    def _pos(fi: Any) -> tuple[float, float]:
        return _xy_of(positions, fi)

    if mode == "linear_x":
        indexed.sort(key=lambda iv: (_pos(iv[1])[0], _pos(iv[1])[1], iv[0]))
    elif mode == "linear_y":
        indexed.sort(key=lambda iv: (_pos(iv[1])[1], _pos(iv[1])[0], iv[0]))
    elif mode == "radial":
        indexed.sort(key=lambda iv: (math.atan2(_pos(iv[1])[1], _pos(iv[1])[0]), _pos(iv[1])[0], _pos(iv[1])[1], iv[0]))
    elif mode == "grid_row":
        indexed.sort(key=lambda iv: (round(_pos(iv[1])[1] / 50.0), _pos(iv[1])[0], iv[0]))
    elif mode == "grid_col":
        indexed.sort(key=lambda iv: (round(_pos(iv[1])[0] / 50.0), _pos(iv[1])[1], iv[0]))
    elif skip_base_order:
        indexed.sort(key=lambda iv: (_pos(iv[1])[0], _pos(iv[1])[1], iv[0]))
    return indexed


def direction_positions(direction: Any, k: int) -> list[float]:
    if k <= 1:
        return [0.5]
    d = normalize_direction(direction)
    pos = np.linspace(0.0, 1.0, k, dtype=np.float32)
    if d == "counterclockwise":
        out = 1.0 - pos
    elif d == "alternate":
        out = np.array([float(i % 2) for i in range(k)], dtype=np.float32)
    elif d == "alternate_block":
        w = max(1, k // 4)
        out = np.array([float((i // w) % 2) for i in range(k)], dtype=np.float32)
    elif d == "zigzag":
        quarter = k // 4 if k >= 4 else 1
        zz = np.zeros(k, dtype=np.float32)
        for i in range(k):
            seg = i // quarter
            local = (i % quarter) / max(1, quarter - 1)
            zz[i] = local if seg % 2 == 0 else 1.0 - local
        mn, mx = float(zz.min()), float(zz.max())
        out = (zz - mn) / (mx - mn) if mx > mn else np.zeros(k, dtype=np.float32)
    elif d == "random":
        rng = np.random.default_rng(seed=k * 42 + 7)
        order = np.arange(k, dtype=np.float32)
        rng.shuffle(order)
        out = order / max(1, k - 1)
    elif d == "wave":
        out = (np.sin(pos * np.pi * 2.0 - np.pi / 2.0) + 1.0) / 2.0
    elif d == "cascade":
        out = pos**2.0
    elif d == "reverse_cascade":
        out = 1.0 - (1.0 - pos) ** 2.0
    else:
        out = pos
    return [float(v) for v in np.asarray(out, dtype=np.float32)]


def direction_phases(direction: Any, keys: Sequence[str], n: int = 0) -> dict[str, float]:
    d = normalize_direction(direction)
    if d not in PHASE_DIRECTIONS or len(keys) <= 1:
        return {}
    span = float(max(1, n - 1)) if n else 1.0
    vals = direction_positions(d, len(keys))
    return {str(fid): float(v) * span for fid, v in zip(keys, vals, strict=True)}


def _effect_direction_blocks(
    items: list[tuple[int, Any]],
    unit_groups: Sequence[Sequence[str]] | None,
) -> list[list[tuple[int, Any]]]:
    if not unit_groups:
        return [list(items)]
    fid_unit: dict[str, int] = {}
    for ui, group in enumerate(unit_groups):
        for f in group or ():
            sf = str(f)
            if sf:
                fid_unit.setdefault(sf, ui)
    blocks: list[list[tuple[int, Any]]] = []
    cur: list[tuple[int, Any]] = []
    cur_key: int | tuple[str, int] | None = None
    for it in items:
        fid = str(getattr(it[1], "id", "") or "")
        key: int | tuple[str, int] = fid_unit.get(fid, ("__solo__", id(it[1])))
        if cur and key != cur_key:
            blocks.append(cur)
            cur = []
        cur.append(it)
        cur_key = key
    if cur:
        blocks.append(cur)
    return blocks


def _direction_block_order(
    block: list[tuple[int, Any]],
    positions: Mapping[str, Any],
    direction: str,
) -> list[tuple[int, Any]]:
    if len(block) <= 1:
        return list(block)
    if direction == "reverse":
        return list(reversed(block))
    d_norm = normalize_direction(direction)
    if d_norm in ORDER_DIRECTIONS:
        pts = [_xy_of(positions, it[1]) for it in block]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        angles = [math.atan2(p[1] - cy, p[0] - cx) for p in pts]
        sign = -1.0 if d_norm == "clockwise" else 1.0
        order = sorted(range(len(block)), key=lambda i: (sign * angles[i], i))
        return [block[i] for i in order]
    if d_norm in PHASE_DIRECTIONS:
        return list(block)
    xy = [_xy_of(positions, it[1]) for it in block]
    if direction in _EFFECT_DIRECTION_AXIS:
        axis, rev = _EFFECT_DIRECTION_AXIS[direction]
        primary = 0 if axis == "x" else 1
        span = max(p[primary] for p in xy) - min(p[primary] for p in xy)
        if span <= 1e-6:
            primary = 1 - primary
        secondary = 1 - primary
        order = sorted(
            range(len(block)),
            key=lambda i: (-xy[i][primary] if rev else xy[i][primary], xy[i][secondary], i),
        )
        return [block[i] for i in order]
    cx = sum(p[0] for p in xy) / len(xy)
    cy = sum(p[1] for p in xy) / len(xy)
    order = sorted(
        range(len(block)),
        key=lambda i: (
            -math.hypot(xy[i][0] - cx, xy[i][1] - cy)
            if direction == "edge_in"
            else math.hypot(xy[i][0] - cx, xy[i][1] - cy),
            i,
        ),
    )
    return [block[i] for i in order]


def apply_effect_direction(
    sorted_fixtures: Sequence[tuple[int, Any]],
    positions: Mapping[str, Any],
    direction: str,
    unit_groups: Sequence[Sequence[str]] | None = None,
) -> list[tuple[int, Any]]:
    direction = str(direction or "default")
    items = list(sorted_fixtures)
    if len(items) <= 1 or direction == "default" or normalize_direction(direction) not in _EFFECT_DIRECTION_ALL:
        return items
    has_coords = bool(positions) and any(str(getattr(it[1], "id", "") or "") in positions for it in items)
    if normalize_direction(direction) in ADVANCED_DIRECTIONS:
        out: list[tuple[int, Any]] = []
        for blk in _effect_direction_blocks(items, unit_groups):
            out.extend(_direction_block_order(blk, positions, direction))
        return out
    if not has_coords:
        if direction in {"reverse", "right_to_left", "back_to_front", "diag_br_tl", "diag_tr_bl"}:
            return list(reversed(items))
        if direction in {"left_to_right", "front_to_back", "diag_tl_br", "diag_bl_tr"}:
            return items
        center = (len(items) - 1) / 2.0
        return [
            item
            for _, item in sorted(
                enumerate(items),
                key=lambda pair: (abs(pair[0] - center), pair[0]),
                reverse=(direction == "edge_in"),
            )
        ]
    if direction == "reverse":
        return list(reversed(items))
    out = []
    for blk in _effect_direction_blocks(items, unit_groups):
        out.extend(_direction_block_order(blk, positions, direction))
    return out


def prepare_phase_params(
    params: Mapping[str, Any],
    positions: Mapping[str, Any],
    ordered: Sequence[tuple[int, Any]] | None = None,
) -> dict[str, Any]:
    """Derive per-call `_matrix_coords` / `_matrix_x_span` without mutating caller params."""
    result = dict(params)
    result.pop("_matrix_coords", None)
    result.pop("_matrix_x_span", None)
    direction = normalize_direction(result.get("_app_direction", "default") or "default")
    if ordered is not None and direction in PHASE_DIRECTIONS:
        keys = [str(getattr(fi, "id", "")) for _, fi in ordered]
        phases = direction_phases(direction, keys, n=len(keys))
        if phases:
            result["_matrix_coords"] = phases
            result["_matrix_x_span"] = (min(phases.values()), max(phases.values()))
        return result
    project_coords = (
        direction not in ORDER_DIRECTIONS
        and normalize_spatial_scope(result.get("spatial_scope")) == "global"
        and (bool(result.get("_skip_base_order", False)) or direction != "default")
    )
    if project_coords and positions:
        xy_map = {str(fid): _xy_of(positions, type("_Tmp", (), {"id": fid})()) for fid in positions}
        if xy_map:
            axis, rev = _EFFECT_DIRECTION_AXIS.get(direction, ("x", direction == "reverse"))
            coords: dict[str, float] = {}
            if direction in ("center_out", "edge_in"):
                cx = sum(p[0] for p in xy_map.values()) / len(xy_map)
                cy = sum(p[1] for p in xy_map.values()) / len(xy_map)
                for fid, (x, y) in xy_map.items():
                    d = math.hypot(x - cx, y - cy)
                    coords[fid] = -d if direction == "edge_in" else d
            else:
                for fid, (x, y) in xy_map.items():
                    v = x if axis == "x" else y
                    coords[fid] = -v if rev else v
            lo, hi = min(coords.values()), max(coords.values())
            span = max(1e-9, hi - lo)
            norm_coords = {fid: ((v - lo) / span) * max(1, len(coords) - 1) for fid, v in coords.items()}
            result["_matrix_coords"] = norm_coords
            result["_matrix_x_span"] = (0.0, float(max(1, len(coords) - 1)))
    return result


def spatial_phase_index(params: Mapping[str, Any], fid: str, seq_i: int, n: int) -> float:
    coords = params.get("_matrix_coords")
    if isinstance(coords, Mapping) and fid in coords:
        return float(coords[fid])
    _ = n
    return float(seq_i)


__all__ = [
    "ADVANCED_DIRECTIONS",
    "DIRECTION_ALIASES",
    "EFFECT_APPLICATION_SCOPES",
    "EFFECT_DIRECTIONS",
    "EFFECT_SPATIAL_SCOPES",
    "ORDER_DIRECTIONS",
    "PHASE_ADVANCE_PRESETS",
    "PHASE_DIRECTIONS",
    "SORT_MODES",
    "WING_DIRECTION_CENTER_OUT",
    "WING_DIRECTION_EDGES_IN",
    "WING_DIRECTION_HIGH_LOW",
    "WING_DIRECTION_HIGH_TO_LOW",
    "WING_DIRECTION_LOW_HIGH",
    "WING_DIRECTION_LOW_TO_HIGH",
    "WING_DIRECTION_MODES",
    "apply_effect_direction",
    "build_wing_block_layout",
    "build_wing_block_units",
    "chunk_blocks",
    "direction_phases",
    "direction_positions",
    "effective_params",
    "is_phase_advance",
    "narrowed_params",
    "normalize_direction",
    "normalize_spatial_scope",
    "normalize_wing_direction",
    "prepare_phase_params",
    "sort_fixtures",
    "spatial_phase_index",
    "split_wings",
    "width_factor",
]
