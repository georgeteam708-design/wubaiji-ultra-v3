"""Single source of truth for Wubaiji ULTRA visual theme, typography, DPI, and FLIP tokens.

STRICTLY ZERO Qt imports so Tier-1 unit tests and headless tooling can import all palettes,
typography stacks, elevation levels, and DPI scaling helpers without instantiating Qt.
All hex values match `golden_baselines/feature_ui_parity_manifest.json` verbatim.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

# =============================================================================
# Rhine Lab Accents & Geometry Tokens
# =============================================================================

RHINE_RUNNING: Final[str] = "#e9521c"
RHINE_ARCHIVE: Final[str] = "#b0243b"
RHINE_SITE: Final[str] = "#18d1ff"

RHINE_CHAMFER_PX: Final[int] = 8
RHINE_CHAMFER: Final[int] = RHINE_CHAMFER_PX
RHINE_ENTRY_MS: Final[int] = 160
ACCENT_RAIL_WIDTH_PX: Final[int] = 3

RHINE_PALETTE: Final[dict[str, str]] = {
    "root": "#EAE3D7",
    "panel": "#F6F2EA",
    "surface": "#FFFCF7",
    "surface_hover": "#F9EFE1",
    "input": "#EFE9DF",
    "border": "#C2B6A3",
    "border_hover": "#b78564",
    "hairline": "#ddd5c8",
    "card_shadow": "#aca190",
    "ink": "#231F1A",
    "muted": "#645C50",
    "muted_selected": "#453f36",
    "disabled": "#9A9184",
    "accent": "#A8420C",
    "accent_hover": "#933c0e",
    "accent_pressed": "#833810",
    "accent_rail": "#A8420C",
    "accent_fg": "#FFFDF7",
    "focus_ring": "#b84d13",
    "selected_strong": "#F5B873",
    "selected_soft": "#fbdfc0",
    "selected_ink": "#231F1A",
    "badge_bg": "#f9f6ef",
    "badge_border": "#C2B6A3",
    "badge_fg": "#645C50",
    "track_bg": "#e4ddd1",
    "glass_top": "#FFFFFF",
    "glass_rim": "#FFF6E8",
    "rhine_teal": "#2A9D8F",
    "rhine_amber": "#E87A24",
    "rhine_code": "#2E6B78",
    "status_ok": "#1C602B",
    "status_warn": "#704910",
    "status_err": "#991616",
    "status_info": "#28487D",
    "warm_amber": "#FFA028",
    "archive_canvas": "#f9fcf6",
    "archive_paper": "#fcf9f3",
    "archive_ink": "#242b20",
    "archive_ink_muted": "#5b6250",
    "archive_line": "#d2c6b4",
    "archive_amber": "#f4b94e",
    "archive_amber_text": "#a85a10",
    "archive_frosted_top": "#FFFDF7",
    "archive_frosted_front": "#faf7f1",
    "archive_frosted_side": "#E6DEC9",
    "archive_crease_ao": "#c0b5a5",
    "workbench_paper": "#FFFCF7",
    "workbench_ink": "#231F1A",
    "workbench_timeline": "#ee5722",
    "workbench_topview": "#0095b8",
    "workbench_viewer": "#e65966",
}

# =============================================================================
# Spacing, Radii & Elevation Levels
# =============================================================================

SPACE_1: Final[int] = 4
SPACE_2: Final[int] = 8
SPACE_3: Final[int] = 12
SPACE_4: Final[int] = 16
SPACE_6: Final[int] = 24

RADIUS_SM: Final[int] = 4
RADIUS_MD: Final[int] = 6
RADIUS_LG: Final[int] = 8
GLASS_RADIUS: Final[int] = 8
PILL_RADIUS: Final[int] = 11


@dataclass(frozen=True, slots=True)
class ElevationLevel:
    """Single elevation surface specification."""

    level: int
    bg: str
    border: str
    top_highlight: str
    bottom_shadow: str
    radius: int


ELEVATION_LEVELS: Final[dict[int, ElevationLevel]] = {
    0: ElevationLevel(
        level=0,
        bg="#EAE3D7",
        border="#ddd5c8",
        top_highlight="#F6F2EA",
        bottom_shadow="#ddd5c8",
        radius=4,
    ),
    1: ElevationLevel(
        level=1,
        bg="#F6F2EA",
        border="#C2B6A3",
        top_highlight="#FFFCF7",
        bottom_shadow="#aca190",
        radius=6,
    ),
    2: ElevationLevel(
        level=2,
        bg="#FFFCF7",
        border="#C2B6A3",
        top_highlight="#FFFFFF",
        bottom_shadow="#aca190",
        radius=6,
    ),
    3: ElevationLevel(
        level=3,
        bg="#FFFCF7",
        border="#b78564",
        top_highlight="#FFF6E8",
        bottom_shadow="#A8420C",
        radius=8,
    ),
}

# =============================================================================
# Warm Ivory & Liquid Glass Tokens
# =============================================================================

BRAND_ORANGE: Final[str] = "#F27624"
BRAND_ORANGE_INK: Final[str] = "#C95212"
BRAND_ORANGE_TEXT: Final[str] = "#A8420C"
BRAND_ORANGE_SELECTED: Final[str] = "#F5B873"
STATUS_SUCCESS_INK: Final[str] = "#1C602B"
STATUS_WARNING_INK: Final[str] = "#704910"
RECORD_RED: Final[str] = "#E36855"

EDITOR_IVORY: Final[dict[str, str]] = {
    "root": "#EAE3D7",
    "panel": "#F6F2EA",
    "surface": "#FFFCF7",
    "input": "#EFE9DF",
    "hover": "#F9EFE1",
    "border": "#C2B6A3",
    "ink": "#231F1A",
    "muted": "#645C50",
    "accent": "#A8420C",
    "selected": "#F5B873",
    "focus": "#C95212",
    "disabled": "#9A9184",
    "danger": "#C03E31",
    "brand": "#F27624",
}

GLASS_TOKENS: Final[dict[str, str]] = {
    "caustic_amber": "#F7BC73",
    "caustic_cream": "#FFFDF7",
    "caustic_rose": "#F4D2BA",
    "caustic_sand": "#DFD3C1",
    "rim_top": "#FFFFFF",
    "rim_inner": "#FFF6E8",
    "rim_warm": "#F28B38",
    "shade_edge": "#382B1D",
    "shadow_soft": "#382B1D",
    "pill_bg": "#FFFFFF",
    "pill_border": "#CEC2AE",
    "pill_active": "#F8B76E",
    "pill_sheen": "#FFFFFF",
    "sheen_hover": "#FFFCF7",
    "focus_halo": "#F27624",
    "badge_bg": "#E9E1D4",
    "track_rail": "#E8E0D3",
    "scroll_thumb": "#B8AC99",
    "scroll_hover": "#938672",
    "active_top": "#FF9E47",
    "active_mid": "#F27624",
    "active_bot": "#D65A12",
    "active_ink": "#FFFFFF",
    "lane_even": "#F8F4ED",
    "lane_odd": "#EFE9DF",
    "lane_bed": "#ECE5DA",
    "lane_grid": "#DFD6C7",
    "lane_major": "#CFC3B0",
    "hold_bg": "#FBE5C8",
    "hold_border": "#DF9E52",
    "dot_base": "#B6A893",
    "dot_pearl": "#E6BC82",
    "dot_glow": "#F27624",
    "dot_dark_base": "#6E6557",
    "dot_dark_glow": "#FFA028",
    "surface_elevated": "#FFFDF9",
    "surface_glass_bot": "#F3ECE1",
    "mode_track": "#EAE2D5",
    "wire_glow": "#FFAE52",
    "axis_x_bg": "#FBE8E5",
    "axis_y_bg": "#E6F4EA",
    "axis_z_bg": "#E5EFFA",
    "axis_x_ink": "#C84B40",
    "axis_y_ink": "#3C884C",
    "axis_z_ink": "#3B70B8",
    "card_head_tint": "#F4ECE0",
    "score_prog_top": "#EFF5FE",
    "score_prog_bot": "#DCE8FB",
    "score_prog_border": "#8EB1E3",
    "score_prog_accent": "#2E66B8",
    "score_prog_pill": "#D8E6FB",
    "score_rec_top": "#FEF2EC",
    "score_rec_bot": "#FCE2D4",
    "score_rec_border": "#E5A380",
    "score_rec_accent": "#C85624",
    "score_rec_pill": "#FBE0D0",
    "score_fx_top": "#F7F1FE",
    "score_fx_bot": "#EBDDFC",
    "score_fx_border": "#BFA0EA",
    "score_fx_accent": "#7E47C8",
    "score_fx_pill": "#EDE0FC",
    "score_disp_top": "#EEF9F3",
    "score_disp_bot": "#DDF2E6",
    "score_disp_border": "#88C7A1",
    "score_disp_accent": "#298450",
    "score_disp_pill": "#DBF3E5",
    "score_route_top": "#ECF8FA",
    "score_route_bot": "#D9F0F4",
    "score_route_border": "#7EC5D0",
    "score_route_accent": "#1F8291",
    "score_route_pill": "#DDF2F6",
    "score_cmd_top": "#FDF7EA",
    "score_cmd_bot": "#F7EACC",
    "score_cmd_border": "#DEB971",
    "score_cmd_accent": "#A87314",
    "score_cmd_pill": "#F9EDD1",
    "score_fire_a": "#EF6C2E",
    "score_fire_b": "#F7B442",
    "score_wave_a": "#3B82D6",
    "score_wave_b": "#6CC6DF",
    "score_aurora_a": "#7E57C2",
    "score_aurora_b": "#4EB8A8",
    "score_chase_a": "#E06D32",
    "score_motor_a": "#3F6FD1",
    "score_motor_y": "#3A9A68",
    "score_motor_z": "#8A56C9",
    "score_pump_a": "#2F8AC8",
    "score_valve_a": "#D85634",
    "score_post_dir": "#3478D4",
    "score_post_smooth": "#2A9D8F",
    "score_post_motor": "#3B8F5C",
    "score_post_hold": "#D97724",
    "score_post_track": "#8B5CF6",
    "score_post_precharge": "#D94655",
    "score_post_limit": "#A66D3B",
    "score_post_studio": "#5E5CE6",
    "score_map_bg": "#F7F2EA",
    "score_map_border": "#C9BCAE",
    "score_map_peer": "#B5A897",
    "score_map_grid": "#DFD6C7",
    "score_map_core": "#FFFDF9",
    "score_plot_bg": "#FAF6F0",
    "score_plot_grid": "#E5DDD0",
    "rhine_folder_bg": "#F8F5EE",
    "rhine_folder_tab": "#E6DEC9",
    "rhine_sleeve": "#EFEADF",
    "rhine_disc_rim": "#C8CED6",
    "rhine_disc_core": "#25282E",
    "rhine_disc_irid_a": "#36B8C8",
    "rhine_disc_irid_b": "#F28B38",
    "rhine_code_ink": "#2E6B78",
    "skill_branch_dir": "#E87A24",
    "skill_branch_smooth": "#2F74D0",
    "skill_branch_syn": "#2A9D6E",
    "skill_conduit": "#D4C7B2",
    "skill_mastery_gold": "#D89B28",
    "wire_snap_glow": "#F59E0B",
    "wire_cut_laser": "#E14B3C",
    "hex_tile_fill": "#2A2723",
    "hex_tile_bevel": "#3C3630",
    "hex_tile_active": "#3F3324",
    "hex_tile_hover": "#4C4235",
    "hex_rail_glow": "#4CC3F7",
    "fl_meter_lo": "#34B26E",
    "fl_meter_mid": "#EAB308",
    "fl_meter_hi": "#EF4444",
    "fl_led_on": "#22C55E",
    "fl_led_solo": "#F59E0B",
    "fl_auto_fill": "#F59E0B",
    "fl_auto_stroke": "#D97706",
    "fl_playhead": "#EA580C",
    "desk_board_bg": "#E9E1D4",
    "desk_module_face": "#FAF6EE",
    "desk_header_bg": "#EFE8DC",
    "desk_pad_bg": "#26221E",
    "desk_led_active": "#34D399",
    "cad_bg": "#0D1522",
    "cad_grid_minor": "#243449",
    "cad_grid_major": "#3B526E",
    "cad_axis_x": "#E84855",
    "cad_axis_y": "#38C976",
    "cad_snap_ring": "#FF952E",
    "cad_measure_bg": "#F7F2E8",
    "cad_measure_border": "#C9853B",
    "linker_port_out": "#FF8B2E",
    "linker_port_in": "#14B8A6",
    "linker_wire_active": "#F97316",
    "linker_wire_idle": "#9CA3AF",
    "route_badge_bg": "#ECE5D7",
    "glass_card": "#FAF6EE",
    "glass_card_border": "#CFC3B0",
    "glass_hairline": "#DDD3C3",
    "rhine_teal": "#2A9D8F",
    "rhine_amber": "#E87A24",
    "fl_amber": "#F59E0B",
    "fl_mint": "#34D399",
    "holo_cyan": "#22D3EE",
    "holo_violet": "#8B5CF6",
    "holo_gold": "#F4B942",
    "holo_rose": "#FB7185",
    "astro_deep_top": "#191C24",
    "astro_deep_bot": "#25211D",
    "astro_ring_gold": "#EAB756",
    "astro_ring_cyan": "#38BDF8",
    "astro_ring_mint": "#34D399",
    "astro_star_ink": "#F5EBD6",
    "astro_muted_ink": "#A99E8E",
    "hex_side_dark": "#1B1815",
    "hex_side_mid": "#2D2620",
    "hex_side_lit": "#4C3B28",
    "metal_cap_top": "#FDFBF7",
    "metal_cap_mid": "#DDD4C6",
    "metal_cap_bot": "#9B8F7E",
    "crt_grid_line": "#3A332B",
    "laser_beam": "#38BDF8",
}

# =============================================================================
# Blender Dark Canvas Tokens (Warm Ivory runtime projection + Raw Dark fallback)
# =============================================================================

BLENDER_DARK_CANVAS_TOKENS: Final[dict[str, str]] = {
    "BG_ROOT": "#EAE3D7",
    "BG_DEEP": "#F6F2EA",
    "BG_EFFECT_DIM": "#101010",
    "BG_EDITOR": "#F6F2EA",
    "BG_VIEWPORT": "#FFFCF7",
    "BG_PANEL": "#FFFCF7",
    "BG_PANEL_SUB": "#F6F2EA",
    "BG_INPUT": "#EFE9DF",
    "BG_INPUT_EDIT": "#EFE9DF",
    "BG_BOX": "#F6F2EA",
    "BG_BUTTON": "#FFFCF7",
    "BG_BUTTON_HOVER": "#F9EFE1",
    "SELECT_BLUE": "#4772B3",
    "SELECT_BLUE_HOVER": "#5480C5",
    "SELECT_BLUE_PRESSED": "#35507C",
    "SLIDER_BLUE_HOVER": "#4F7BC0",
    "FOCUS_BLUE": "#71A8FF",
    "ACTIVE_ORANGE": "#FFA028",
    "SELECT_ORANGE": "#ED5700",
    "WARN_ORANGE": "#AC8737",
    "ERROR_RED": "#991616",
    "SUCCESS_GREEN": "#188625",
    "INFO_BLUE": "#28487D",
    "TEXT_PRIMARY": "#231F1A",
    "TEXT_SECONDARY": "#645C50",
    "TEXT_TERTIARY": "#645C50",
    "TEXT_DISABLED": "#9A9184",
    "TEXT_SELECTED_FG": "#FFFFFF",
    "BORDER_NORMAL": "#C2B6A3",
    "POPUP_BORDER": "#C2B6A3",
    "SEP_LINE": "#C2B6A3",
    "SEP_LINE_DARK": "#C2B6A3",
    "SEP_LINE_FAINT": "#C2B6A3",
    "BRIGHT_SUCCESS": "#56B65B",
    "BRIGHT_WARN": "#E6B455",
    "BRIGHT_ERROR": "#E36855",
    "BRIGHT_INFO": "#6FA8DC",
    "KEYFRAME_GOLD": "#B29700",
    "ANIM_GREEN": "#38A600",
    "SCROLLBAR_HANDLE": "#C2B6A3",
}

BLENDER_DARK_SURFACE_PALETTE: Final[dict[str, str]] = {
    "root": "#1D1D1D",
    "panel": "#303030",
    "surface": "#3D3D3D",
    "surface_hover": "#4B4B4B",
    "input": "#181818",
    "border": "#3D3D3D",
    "border_hover": "#5480C5",
    "hairline": "#282828",
    "ink": "#E6E6E6",
    "muted": "#999999",
    "disabled": "#8B8B8B",
    "accent": "#F27624",
    "accent_hover": "#FF8B3A",
    "accent_pressed": "#C95212",
    "accent_fg": "#FFFFFF",
    "selected_strong": "#4772B3",
    "selected_soft": "#35507C",
    "selected_ink": "#FFFFFF",
    "status_ok": "#56B65B",
    "status_warn": "#E6B455",
    "status_err": "#E36855",
    "status_info": "#6FA8DC",
}

# =============================================================================
# Canonical v2.0.0 Light Paper Canvas, Modifier Graph, Heatmap & Swatch Tokens
# =============================================================================

CANVAS_PAPER_TOKENS: Final[dict[str, str]] = {
    "bg": "#DDD6C9",
    "bg_top": "#E5DFD4",
    "bg_bottom": "#D8D0C2",
    "bed_topview": "#DFD8CC",
    "bed_oarsmen": "#DFD8CB",
    "bed_route": "#FCF9F4",
    "bed_matrix": "#FCF9F4",
    "bed_clip_studio": "#E2D9CA",
    "bed_monitor": "#EAE3D7",
    "monitor_cell": "#F6F2EA",
    "histogram_bg": "#EAE3D7",
    "grid_minor": "#C8C0B2",
    "grid_major": "#B5AB9A",
    "axis": "#998C78",
    "card": "#F7F2E9",
    "card_bottom": "#E9E1D3",
    "header": "#C9BEAC",
    "border": "#8A7B65",
    "ink": "#2D2B26",
    "muted": "#615748",
    "selection": "#C95212",
    "selection_fill": "#F5B873",
    "crosshair_core": "#EA580C",
    "crosshair_halo": "#FFFDF9",
    "rim_highlight": "#FFFFFF",
    "shadow_soft": "#382B1D",
    "pill_bg": "#F7F2E9",
    "pill_border": "#8A7B65",
    "rail_orange": "#E87A24",
    "ghost_teal": "#2A9D8F",
    "train_red": "#E36855",
    "splitter_idle": "#DAD0C2",
}

CANVAS_STAGE_TOKENS: Final[dict[str, str]] = CANVAS_PAPER_TOKENS

MODIFIER_CANVAS_TOKENS: Final[dict[str, str]] = {
    "graph_bg": "#EFEAE1",
    "grid_minor": "#E7E1D7",
    "grid_major": "#DDD5C8",
    "node_paper": "#FFFCF7",
    "oscilloscope_bg": "#FFFCF7",
    "wire": "#846D53",
    "amber": "#AE551B",
    "ink": "#3B372E",
}

DMX_HEATMAP_STOPS: Final[tuple[tuple[float, tuple[int, int, int]], ...]] = (
    (0.00, (14, 22, 66)),
    (0.20, (26, 66, 134)),
    (0.42, (15, 131, 176)),
    (0.68, (230, 145, 45)),
    (0.86, (247, 187, 63)),
    (1.00, (253, 247, 150)),
)
DMX_HEATMAP_ZERO_RGB: Final[tuple[int, int, int]] = (20, 22, 28)

GROUP_SWATCH_PALETTE: Final[tuple[str, ...]] = (
    "#5B9BD5",
    "#E8833A",
    "#4CAF50",
    "#AB47BC",
    "#26C6DA",
    "#FFCA28",
    "#EF5350",
    "#8D6E63",
)

CAPABILITY_ACCENT_TOKENS: Final[dict[str, str]] = {
    "intensity": "#F27624",
    "color_rgb": "#E85D4A",
    "color_white": "#D8D2C7",
    "hydraulic_pump": "#2A9D8F",
    "hydraulic_valve": "#18A9D4",
    "motor_pan": "#E87A24",
    "motor_tilt": "#C95212",
    "motor_yaw": "#2E6B78",
    "motor_lift": "#3B70B8",
    "fine_16bit": "#7E47C8",
    "function_mode": "#704910",
    "fog": "#7E8C9A",
    "laser": "#B0243B",
    "firework_visual": "#E36855",
    "drone_visual": "#18D1FF",
    "custom": "#A8420C",
}

CHROME_COLOR_TOKENS: Final[dict[str, str]] = {
    "win_caption_ivory": "#F6F2EA",
    "win_caption_light": "#F3F3F3",
    "win_caption_text": "#231F1A",
    "win_caption_border": "#C2B6A3",
    "dock_icon_ink": "#4A433B",
    "white_fader": "#D8D2C7",
    "viewport_standby": "#101010",
    "camera_accent": "#0E86D4",
    "switcher_accent": "#7C5CFA",
    "record_kf_bg": "#F5DFC2",
    "record_kf_hover": "#F2CFA0",
    "record_kf_border": "#D97706",
    "splash_sweep_amber": "#FFAA50",
    "splash_sweep_blue": "#71A8FF",
    "splash_sweep_blue_hi": "#96C3FF",
}

_THEME_COLOR_ALIASES: Final[dict[str, str]] = {
    "accent_bright": BRAND_ORANGE,
    "brand_orange": BRAND_ORANGE,
    "brand_orange_ink": BRAND_ORANGE_INK,
    "brand_orange_text": BRAND_ORANGE_TEXT,
    "brand_orange_selected": BRAND_ORANGE_SELECTED,
    "running": RHINE_RUNNING,
    "archive": RHINE_ARCHIVE,
    "site": RHINE_SITE,
    "record_red": RECORD_RED,
}


def clamp01(value: float) -> float:
    """Clamp a floating-point scalar into the unit interval `[0.0, 1.0]`."""
    return max(0.0, min(1.0, float(value)))


def get_canvas_token(key: str, default: str | None = None) -> str:
    """Look up a canonical light canvas token from `CANVAS_PAPER_TOKENS` or `MODIFIER_CANVAS_TOKENS`."""
    if key in CANVAS_PAPER_TOKENS:
        return CANVAS_PAPER_TOKENS[key]
    if key in MODIFIER_CANVAS_TOKENS:
        return MODIFIER_CANVAS_TOKENS[key]
    if default is not None:
        return default
    raise KeyError(f"Unknown canvas token: {key!r}")


def get_theme_color(
    key: str,
    *,
    variant: str = "warm_ivory",
    default: str | None = None,
) -> str:
    """Resolve a semantic token name (or pass through `#RRGGBB`) from the single token source."""
    raw = str(key or "").strip()
    if raw.startswith("#"):
        return raw
    tk = resolve_theme_tokens(variant=variant)
    for table in (
        tk.palette,
        _THEME_COLOR_ALIASES,
        tk.glass,
        tk.ivory,
        CANVAS_PAPER_TOKENS,
        MODIFIER_CANVAS_TOKENS,
        CHROME_COLOR_TOKENS,
        CAPABILITY_ACCENT_TOKENS,
        tk.blender,
    ):
        if raw in table:
            return table[raw]
    if default is not None:
        return default
    return raw


def evaluate_dmx_heatmap_rgb(value_0_255: int | float) -> tuple[int, int, int]:
    """Map a DMX channel value `[0..255]` through the canonical 6-stop heatmap LUT."""
    val = float(value_0_255)
    if val <= 0.0:
        return DMX_HEATMAP_ZERO_RGB
    t = clamp01(val / 255.0)
    prev_t, prev_rgb = DMX_HEATMAP_STOPS[0]
    for stop_t, stop_rgb in DMX_HEATMAP_STOPS[1:]:
        if t <= stop_t:
            span = max(1e-6, stop_t - prev_t)
            frac = (t - prev_t) / span
            return (
                round(prev_rgb[0] + (stop_rgb[0] - prev_rgb[0]) * frac),
                round(prev_rgb[1] + (stop_rgb[1] - prev_rgb[1]) * frac),
                round(prev_rgb[2] + (stop_rgb[2] - prev_rgb[2]) * frac),
            )
        prev_t, prev_rgb = stop_t, stop_rgb
    return DMX_HEATMAP_STOPS[-1][1]


# =============================================================================
# Typography & Motion / DPI Constants
# =============================================================================

BRAND_FAMILIES: Final[tuple[str, ...]] = (
    "HYWenHei-85W",
    "汉仪文黑-85W",
    "HYWenHei 85W",
    "汉仪文黑 85W",
    "HYWenHei-HEW",
)

BRAND_BUNDLED_FAMILY: Final[str] = "Chill Round Gothic"
BRAND_BUNDLED_FAMILIES: Final = (BRAND_BUNDLED_FAMILY, "寒蝉圆黑体", "寒蟬圓黑體")
BRAND_BODY_WEIGHT: Final = 500
BRAND_TITLE_WEIGHT: Final = 700
_BRAND_STACK: Final = (*BRAND_FAMILIES, *BRAND_BUNDLED_FAMILIES)

UI_FONT_FAMILIES: Final[tuple[str, ...]] = (
    *_BRAND_STACK,
    "Source Han Sans SC",
    "Microsoft YaHei UI",
    "Segoe UI",
    "sans-serif",
)

MONO_FONT_FAMILIES: Final[tuple[str, ...]] = (
    *_BRAND_STACK,
    "Source Han Sans SC",
    "Consolas",
    "DejaVu Sans Mono",
    "monospace",
)

DISPLAY_FONT_FAMILIES: Final[tuple[str, ...]] = (
    *_BRAND_STACK,
    "Georgia",
    "Noto Serif CJK SC",
    "SimSun",
)


def font_stack(families: tuple[str, ...] = UI_FONT_FAMILIES) -> str:
    """Format a tuple of font family names as a QSS `font-family` stack."""
    return ",".join(f"'{name}'" for name in families)


FONT_MAIN: Final[str] = font_stack(UI_FONT_FAMILIES)
FONT_MONO: Final[str] = font_stack(MONO_FONT_FAMILIES)
FONT_DISPLAY: Final[str] = font_stack(DISPLAY_FONT_FAMILIES)

DPI_TARGETS_PERCENT: Final[tuple[int, ...]] = (100, 150, 200)
MOTION_FPS_TARGET_HZ: Final[int] = 120
UI_SOUND_MUTED_BY_DEFAULT: Final[bool] = True


@dataclass(frozen=True, slots=True)
class FlipTransitionSpec:
    """Canonical 380ms FLIP Liquid Glass transition timing and physics contract."""

    full_transition_ms: int = 380
    reduced_motion_ms: int = 160
    busy_frame_budget_ms: float = 25.0
    heroes: tuple[str, ...] = ("scene3d_view", "topview", "dispatch", "timeline", "programmer")
    spring_f: float = 3.2
    spring_z: float = 0.88
    spring_r: float = 0.15
    caustic_wash_ms: float = 110.0
    target_reticle_window_ms: tuple[int, int] = (40, 220)
    leave_fade_ms: int = 110
    arrive_fade_start_ms: int = 160
    arrive_fade_duration_ms: int = 90
    control_reveal_stagger_ms: int = 25
    control_reveal_y_offset_px: float = 10.0


FLIP_TRANSITION_SPEC: Final[FlipTransitionSpec] = FlipTransitionSpec()

# =============================================================================
# DPI Scaling Helpers & Resolved Theme Container
# =============================================================================


def dpi_scale_factor(dpi_percent: float) -> float:
    """Convert a DPI percentage (e.g. 100, 150, 200; 0 => 100%) to a clamped scale factor."""
    raw = float(dpi_percent)
    if raw <= 0.0:
        return 1.0
    return max(1.0, min(4.0, raw / 100.0))


def scale_px(value_px: int | float, dpi_percent: float = 100.0, *, minimum: int = 1) -> int:
    """Scale a logical pixel metric cleanly across 100% / 150% / 200% DPI targets."""
    if value_px <= 0:
        return 0
    return max(minimum, round(float(value_px) * dpi_scale_factor(dpi_percent)))


def scale_pt(value_pt: float, dpi_percent: float = 100.0, *, minimum: float = 7.5) -> float:
    """Scale a typography point size while preserving legibility."""
    return round(max(minimum, float(value_pt) * dpi_scale_factor(dpi_percent)), 2)


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Resolved immutable theme token snapshot for stylesheet generation & custom painting."""

    variant: str
    dpi_percent: float
    palette: Mapping[str, str]
    ivory: Mapping[str, str]
    glass: Mapping[str, str]
    blender: Mapping[str, str]
    font_main: str = FONT_MAIN
    font_mono: str = FONT_MONO
    font_display: str = FONT_DISPLAY
    chamfer_px: int = RHINE_CHAMFER_PX
    entry_ms: int = RHINE_ENTRY_MS
    canvas: Mapping[str, str] = field(default_factory=lambda: CANVAS_PAPER_TOKENS)
    modifier_canvas: Mapping[str, str] = field(default_factory=lambda: MODIFIER_CANVAS_TOKENS)
    chrome: Mapping[str, str] = field(default_factory=lambda: CHROME_COLOR_TOKENS)

    @property
    def scale(self) -> float:
        return dpi_scale_factor(self.dpi_percent)

    def px(self, base: int | float, *, minimum: int = 1) -> int:
        return scale_px(base, self.dpi_percent, minimum=minimum)

    def pt(self, base: float) -> float:
        return scale_pt(base, self.dpi_percent)


def resolve_theme_tokens(
    *,
    variant: str = "warm_ivory",
    dpi_percent: float = 100.0,
) -> ThemeTokens:
    """Return a resolved `ThemeTokens` bundle for `warm_ivory` (default) or `rhine_dark`."""
    normalized = str(variant or "warm_ivory").strip().lower()
    if normalized in ("dark", "blender_dark", "rhine_dark"):
        merged = dict(RHINE_PALETTE)
        merged.update(BLENDER_DARK_SURFACE_PALETTE)
        return ThemeTokens(
            variant="rhine_dark",
            dpi_percent=dpi_percent,
            palette=merged,
            ivory=EDITOR_IVORY,
            glass=GLASS_TOKENS,
            blender=BLENDER_DARK_CANVAS_TOKENS,
        )
    return ThemeTokens(
        variant="warm_ivory",
        dpi_percent=dpi_percent,
        palette=RHINE_PALETTE,
        ivory=EDITOR_IVORY,
        glass=GLASS_TOKENS,
        blender=BLENDER_DARK_CANVAS_TOKENS,
    )


__all__ = [
    "ACCENT_RAIL_WIDTH_PX",
    "BLENDER_DARK_CANVAS_TOKENS",
    "BLENDER_DARK_SURFACE_PALETTE",
    "BRAND_BODY_WEIGHT",
    "BRAND_BUNDLED_FAMILIES",
    "BRAND_BUNDLED_FAMILY",
    "BRAND_FAMILIES",
    "BRAND_ORANGE",
    "BRAND_ORANGE_INK",
    "BRAND_ORANGE_SELECTED",
    "BRAND_ORANGE_TEXT",
    "BRAND_TITLE_WEIGHT",
    "CANVAS_PAPER_TOKENS",
    "CANVAS_STAGE_TOKENS",
    "CAPABILITY_ACCENT_TOKENS",
    "CHROME_COLOR_TOKENS",
    "DISPLAY_FONT_FAMILIES",
    "DMX_HEATMAP_STOPS",
    "DMX_HEATMAP_ZERO_RGB",
    "DPI_TARGETS_PERCENT",
    "EDITOR_IVORY",
    "ELEVATION_LEVELS",
    "FLIP_TRANSITION_SPEC",
    "FONT_DISPLAY",
    "FONT_MAIN",
    "FONT_MONO",
    "GLASS_RADIUS",
    "GLASS_TOKENS",
    "GROUP_SWATCH_PALETTE",
    "MODIFIER_CANVAS_TOKENS",
    "MONO_FONT_FAMILIES",
    "MOTION_FPS_TARGET_HZ",
    "PILL_RADIUS",
    "RADIUS_LG",
    "RADIUS_MD",
    "RADIUS_SM",
    "RECORD_RED",
    "RHINE_ARCHIVE",
    "RHINE_CHAMFER",
    "RHINE_CHAMFER_PX",
    "RHINE_ENTRY_MS",
    "RHINE_PALETTE",
    "RHINE_RUNNING",
    "RHINE_SITE",
    "SPACE_1",
    "SPACE_2",
    "SPACE_3",
    "SPACE_4",
    "SPACE_6",
    "STATUS_SUCCESS_INK",
    "STATUS_WARNING_INK",
    "UI_FONT_FAMILIES",
    "UI_SOUND_MUTED_BY_DEFAULT",
    "ElevationLevel",
    "FlipTransitionSpec",
    "ThemeTokens",
    "clamp01",
    "dpi_scale_factor",
    "evaluate_dmx_heatmap_rgb",
    "font_stack",
    "get_canvas_token",
    "get_theme_color",
    "resolve_theme_tokens",
    "scale_pt",
    "scale_px",
]
