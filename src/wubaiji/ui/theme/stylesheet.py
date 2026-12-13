"""Deterministic master QSS stylesheet generator parameterized exclusively by `tokens.py`.

Single runtime QSS source of truth (`app.setStyleSheet(...)`) covering PySide6 widgets,
PySide6-QtAds dock chrome, v2.0.0 Warm-Ivory Liquid Glass workspace/viewport chrome, and
every semantic `role="..."` dynamic property across all panels and reusable widgets.

Note: Qt QSS uses `rgba(r, g, b, 0..255)` (integer alpha byte) and forbids `#AARRGGBB`.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from .fonts import current_brand_face, preferred_families
from .tokens import (
    BRAND_BODY_WEIGHT,
    BRAND_ORANGE,
    BRAND_ORANGE_INK,
    BRAND_TITLE_WEIGHT,
    GLASS_RADIUS,
    MONO_FONT_FAMILIES,
    PILL_RADIUS,
    RADIUS_MD,
    RADIUS_SM,
    RECORD_RED,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    UI_FONT_FAMILIES,
    ThemeTokens,
    font_stack,
    resolve_theme_tokens,
)


def hex_to_qss_rgba(hex_color: str, alpha_byte: int) -> str:
    """Convert `#RRGGBB` + alpha byte (0..255) into a Qt-valid `rgba(r, g, b, a)` literal."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    r = int(cleaned[0:2], 16)
    g = int(cleaned[2:4], 16)
    b = int(cleaned[4:6], 16)
    a = max(0, min(255, int(alpha_byte)))
    return f"rgba({r}, {g}, {b}, {a})"


def build_master_stylesheet(
    tokens: ThemeTokens | None = None,
    *,
    variant: str = "warm_ivory",
    dpi_percent: float = 100.0,
    brand_weight: int | None = None,
) -> str:
    """Generate the deterministic master QSS stylesheet for PySide6 + PySide6-QtAds."""
    tk = tokens if tokens is not None else resolve_theme_tokens(variant=variant, dpi_percent=dpi_percent)
    p = tk.palette
    g = tk.glass
    c = tk.canvas
    ch = tk.chrome

    root_bg = p["root"]
    panel_bg = p["panel"]
    surface_bg = p["surface"]
    surface_elevated = g["surface_elevated"]
    surface_hover = p["surface_hover"]
    input_bg = p["input"]
    border = p["border"]
    hairline = p["hairline"]
    glass_hairline = g["glass_hairline"]
    glass_card = g["glass_card"]
    glass_card_border = g["glass_card_border"]
    pill_border = g["pill_border"]
    pill_active = g["pill_active"]
    hold_bg = g["hold_bg"]
    hold_border = g["hold_border"]
    ink = p["ink"]
    muted = p["muted"]
    disabled = p["disabled"]
    accent = p["accent"]
    # Both themes share the bright glass gradient. Dark mode also uses a light hover fill.
    primary_ink = tk.ivory["ink"]
    accent_hover = p["accent_hover"]
    primary_hover_ink = primary_ink if tk.variant == "rhine_dark" else g["active_ink"]
    accent_pressed = tk.ivory["accent"] if tk.variant == "rhine_dark" else p["accent_pressed"]
    selected_strong = p["selected_strong"]
    selected_soft = p["selected_soft"]
    selected_ink = p["selected_ink"]
    focus_ring = p.get("focus_ring", BRAND_ORANGE)
    status_ok = p["status_ok"]
    status_warn = p["status_warn"]
    status_err = p["status_err"]
    status_info = p["status_info"]
    viewport_standby = tk.blender["BG_EFFECT_DIM"]
    card_head_tint = g["card_head_tint"]
    desk_header_bg = g["desk_header_bg"]
    active_top = g["active_top"]
    active_mid = g["active_mid"]
    active_ink = g["active_ink"]

    r_sm = tk.px(RADIUS_SM)
    r_md = tk.px(RADIUS_MD)
    r_glass = tk.px(GLASS_RADIUS)
    r_pill = tk.px(PILL_RADIUS)
    sp1 = tk.px(SPACE_1)
    sp2 = tk.px(SPACE_2)
    sp3 = tk.px(SPACE_3)
    font_px = tk.px(12)
    font_sm_px = tk.px(11)
    font_xs_px = tk.px(10)
    font_lg_px = tk.px(13)
    body = brand_weight or BRAND_BODY_WEIGHT
    semibold = bold = brand_weight or BRAND_TITLE_WEIGHT

    ok_bg = hex_to_qss_rgba(status_ok, 28)
    warn_bg = hex_to_qss_rgba(status_warn, 32)
    err_bg = hex_to_qss_rgba(status_err, 32)
    info_bg = hex_to_qss_rgba(status_info, 28)
    clear_pressed_bg = hex_to_qss_rgba(status_err, 72)
    clear_pressed_bd = hex_to_qss_rgba(RECORD_RED, 140)
    splitter_idle = hex_to_qss_rgba(c["splitter_idle"], 220)
    scroll_thumb = g["scroll_thumb"]
    scroll_hover = g["scroll_hover"]
    track_rail = g["track_rail"]

    return f"""/* Wubaiji ULTRA Master QSS — variant={tk.variant}, dpi={round(tk.dpi_percent)}% */
QWidget {{
    background-color: {root_bg};
    color: {ink};
    font-family: {tk.font_main};
    font-size: {font_px}px;
    font-weight: {body};
    selection-background-color: {selected_strong};
    selection-color: {selected_ink};
}}

QMainWindow, QDialog {{
    background-color: {root_bg};
    color: {ink};
}}

/* ── Top Menu Bar (Warm Ivory) ─────────────────────────────────────────── */
QMenuBar {{
    background-color: {panel_bg};
    color: {ink};
    border-bottom: 1px solid {glass_hairline};
    min-height: {tk.px(28)}px;
    padding: 0px {sp2}px;
    spacing: {sp1}px;
    font-size: {font_sm_px}px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 3px {sp2}px;
    border-radius: {r_sm}px;
}}

QMenuBar::item:selected, QMenuBar::item:pressed {{
    background-color: {surface_hover};
    color: {BRAND_ORANGE_INK};
}}

QMenu {{
    background-color: {surface_bg};
    color: {ink};
    border: 1px solid {border};
    border-radius: {r_md}px;
    padding: {sp1}px;
}}

QMenu::item {{
    padding: {sp1}px {sp3}px;
    border-radius: {r_sm}px;
}}

QMenu::item:selected {{
    background-color: {selected_soft};
    color: {selected_ink};
}}

QMenu::item:disabled {{
    color: {muted};
    font-weight: {semibold};
}}

QMenu::separator {{
    height: 1px;
    background-color: {hairline};
    margin: {sp1}px {sp2}px;
}}

/* ── Top Workspace Bar (`Main_Work_Areas`, 32px single bar) ────────────── */
QToolBar {{
    background-color: {panel_bg};
    border: none;
    border-bottom: 1px solid {glass_hairline};
    spacing: {sp1}px;
    padding: 2px {sp2}px;
}}

QToolBar[role="toolbar"], QToolBar#Main_Work_Areas {{
    background-color: {panel_bg};
    border: none;
    border-bottom: 1px solid {glass_hairline};
    min-height: {tk.px(32)}px;
    padding: 2px {sp2}px;
    spacing: {sp1}px;
}}

QToolBar::separator {{
    width: 1px;
    background-color: {hairline};
    margin: {sp1}px {sp1}px;
}}

/* ── Slim v2 Status Bar (24px) ─────────────────────────────────────────── */
QStatusBar {{
    background-color: {panel_bg};
    color: {muted};
    border-top: 1px solid {glass_hairline};
    min-height: {tk.px(24)}px;
    max-height: {tk.px(24)}px;
    padding: 0px {sp2}px;
    font-size: {font_sm_px}px;
}}

QStatusBar::item {{
    border: none;
}}

QLabel[role="status_indicator"], QPushButton[role="status_indicator"] {{
    background: transparent;
    border: none;
    color: {muted};
    font-size: {font_sm_px}px;
    padding: 0px {tk.px(6)}px;
}}

QPushButton[role="status_indicator"]:hover {{
    color: {ink};
    background-color: {surface_hover};
    border-radius: {r_sm}px;
}}

QLabel[role="status_indicator"][variant="success"],
QPushButton[role="status_indicator"][variant="success"] {{
    color: {status_ok};
    font-weight: {semibold};
}}

QLabel[role="status_indicator"][variant="warning"],
QPushButton[role="status_indicator"][variant="warning"] {{
    color: {status_warn};
    font-weight: {semibold};
}}

QLabel[role="status_indicator"][variant="danger"],
QPushButton[role="status_indicator"][variant="danger"] {{
    color: {status_err};
    font-weight: {bold};
}}

QFrame[role="status_divider"] {{
    background-color: {hairline};
    border: none;
    min-width: 1px;
    max-width: 1px;
    margin: {tk.px(4)}px 0px;
}}

/* ── Standard Buttons & Semantic Variants ──────────────────────────────── */
QPushButton, QToolButton {{
    background-color: {surface_elevated};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: {tk.px(3)}px {sp2}px;
}}

QToolButton#timelineAddTrackBtn, QToolButton#timelineLoopBtn,
QToolButton#timelineMagneticSnapBtn, QToolButton#musicImport {{
    padding-left: {tk.px(5)}px;
    padding-right: {tk.px(22)}px;
}}

QToolButton::menu-button {{
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: {tk.px(17)}px;
    background-color: transparent;
    border: none;
    border-left: 1px solid {hex_to_qss_rgba(ink, 70)};
}}

QToolButton::menu-button:hover {{
    background-color: {hex_to_qss_rgba(ink, 22)};
}}

QPushButton:hover, QToolButton:hover {{
    background-color: {surface_hover};
    border-color: {BRAND_ORANGE};
}}

QPushButton:pressed, QToolButton:pressed {{
    background-color: {selected_soft};
    border-color: {accent};
}}

QPushButton:checked, QToolButton:checked,
QPushButton[active="true"], QToolButton[active="true"] {{
    background-color: {selected_strong};
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

QPushButton:disabled, QToolButton:disabled {{
    background-color: {panel_bg};
    color: {disabled};
    border-color: {hairline};
}}

QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid {focus_ring};
}}

QPushButton[variant="primary"]:enabled, QToolButton[variant="primary"]:enabled {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {active_top}, stop:1 {active_mid});
    color: {primary_ink};
    border-color: {BRAND_ORANGE_INK};
    font-weight: {semibold};
}}

QPushButton[variant="primary"]:enabled:hover, QToolButton[variant="primary"]:enabled:hover {{
    background: {accent_hover};
    color: {primary_hover_ink};
}}

QPushButton[variant="primary"]:enabled:pressed, QToolButton[variant="primary"]:enabled:pressed {{
    background: {accent_pressed};
    color: {active_ink};
}}

QPushButton[variant="danger"], QToolButton[variant="danger"] {{
    background-color: {err_bg};
    color: {status_err};
    border-color: {status_err};
    font-weight: {semibold};
}}

QPushButton[variant="success"], QToolButton[variant="success"] {{
    background-color: {ok_bg};
    color: {status_ok};
    border-color: {status_ok};
}}

QPushButton[variant="warning"], QToolButton[variant="warning"] {{
    background-color: {warn_bg};
    color: {status_warn};
    border-color: {status_warn};
}}

QPushButton[variant="info"], QToolButton[variant="info"] {{
    background-color: {info_bg};
    color: {status_info};
    border-color: {status_info};
}}

QPushButton[variant="ghost"], QToolButton[variant="ghost"] {{
    background-color: transparent;
    border-color: transparent;
}}

QPushButton[variant="ghost"]:hover, QToolButton[variant="ghost"]:hover {{
    background-color: {surface_hover};
    border-color: {hairline};
}}

/* ── Classic <-> Minimal Capsule Pill & Top Workspace Tabs ─────────────── */
QPushButton[role="mode_toggle"], QToolButton[role="mode_toggle"] {{
    border-radius: {r_pill}px;
    padding: 2px {sp3}px;
    min-height: {tk.px(22)}px;
    max-height: {tk.px(24)}px;
    font-size: {font_sm_px}px;
    font-weight: {bold};
    background-color: {surface_bg};
    color: {ink};
    border: 1px solid {pill_border};
}}

QPushButton[role="mode_toggle"]:hover, QToolButton[role="mode_toggle"]:hover {{
    background-color: {surface_hover};
    border-color: {BRAND_ORANGE};
}}

QPushButton[role="mode_toggle"][active="true"], QToolButton[role="mode_toggle"][active="true"],
QPushButton[role="mode_toggle"]:checked, QToolButton[role="mode_toggle"]:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {hold_bg}, stop:1 {selected_strong});
    color: {BRAND_ORANGE_INK};
    border: 1px solid {BRAND_ORANGE_INK};
}}

QToolButton[role="workspace_tab"] {{
    background-color: {surface_elevated};
    color: {muted};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: 2px {tk.px(10)}px;
    min-height: {tk.px(22)}px;
    max-height: {tk.px(24)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QToolButton[role="workspace_tab"]:hover {{
    background-color: {surface_hover};
    color: {ink};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="workspace_tab"][active="true"], QToolButton[role="workspace_tab"]:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {selected_strong}, stop:1 {pill_active});
    color: {BRAND_ORANGE_INK};
    border: 1px solid {BRAND_ORANGE};
    font-weight: {bold};
}}

/* ── Top Bar Audio 3-Segment Pill & Live Utility Controls ──────────────── */
QWidget#workspace_audio_source_group {{
    background: transparent;
}}

QToolButton[role="audio_segment"] {{
    background-color: {surface_elevated};
    color: {muted};
    border: 1px solid {pill_border};
    border-radius: 0px;
    padding: 1px {tk.px(7)}px;
    min-height: {tk.px(22)}px;
    max-height: {tk.px(24)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QToolButton[role="audio_segment"][segment="first"] {{
    border-top-left-radius: {r_md}px;
    border-bottom-left-radius: {r_md}px;
}}

QToolButton[role="audio_segment"][segment="last"] {{
    border-top-right-radius: {r_md}px;
    border-bottom-right-radius: {r_md}px;
}}

QToolButton[role="audio_segment"]:hover {{
    background-color: {surface_hover};
    color: {ink};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="audio_segment"]:checked, QToolButton[role="audio_segment"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {selected_strong}, stop:1 {pill_active});
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

/* ── Timeline Atmosphere Segmented Switch (`编程 | 氛围`, `% | DMX`) ─────── */
QToolButton[role="score_segment"] {{
    background-color: {surface_elevated};
    color: {muted};
    border: 1px solid {pill_border};
    border-radius: 0px;
    padding: 1px {tk.px(8)}px;
    min-height: {tk.px(22)}px;
    max-height: {tk.px(24)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QToolButton[role="score_segment"][segment="first"] {{
    border-top-left-radius: {r_pill}px;
    border-bottom-left-radius: {r_pill}px;
    border-right: none;
}}

QToolButton[role="score_segment"][segment="last"] {{
    border-top-right-radius: {r_pill}px;
    border-bottom-right-radius: {r_pill}px;
}}

QToolButton[role="score_segment"]:hover {{
    background-color: {surface_hover};
    color: {ink};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="score_segment"]:checked, QToolButton[role="score_segment"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {active_top}, stop:1 {active_mid});
    color: {active_ink};
    border-color: {BRAND_ORANGE_INK};
    font-weight: {bold};
}}

/* ── Dispatch 4-Corner Scene Blend Pad Chrome ──────────────────────────── */
QFrame[role="blend_pad"] {{
    background-color: {panel_bg};
    border: 1px solid {glass_hairline};
    border-radius: {r_md}px;
}}

QPushButton[role="blend_corner"] {{
    background-color: {surface_elevated};
    color: {muted};
    border: 1px solid {pill_border};
    border-radius: {r_sm}px;
    padding: 1px {tk.px(6)}px;
    min-height: {tk.px(18)}px;
    font-size: {font_xs_px}px;
    font-weight: {semibold};
}}

QPushButton[role="blend_corner"]:hover {{
    background-color: {surface_hover};
    color: {ink};
    border-color: {BRAND_ORANGE};
}}

QPushButton[role="blend_corner"][active="true"] {{
    background-color: {hold_bg};
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="live_toggle"] {{
    background-color: {surface_elevated};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: 2px {sp2}px;
    min-height: {tk.px(22)}px;
    max-height: {tk.px(24)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QToolButton[role="live_toggle"]:checked, QToolButton[role="live_toggle"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {selected_strong}, stop:1 {pill_active});
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="clear_all"] {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    padding: 0px;
}}

QToolButton[role="clear_all"]:hover {{
    background-color: {surface_hover};
    border-color: {pill_border};
}}

QToolButton[role="clear_all"]:pressed {{
    background-color: {clear_pressed_bg};
    border-color: {clear_pressed_bd};
}}

/* ── Density Tokens ────────────────────────────────────────────────────── */
QWidget[density="compact"] QPushButton,
QWidget[density="compact"] QToolButton {{
    padding: 2px {tk.px(6)}px;
    font-size: {font_sm_px}px;
}}

QWidget[density="compact"] QToolButton[role="clear_all"] {{
    padding: 0px;
    min-width: {tk.px(22)}px;
    min-height: {tk.px(22)}px;
}}

QWidget[density="comfortable"] QPushButton,
QWidget[density="comfortable"] QToolButton {{
    padding: {sp2}px {sp3}px;
    font-size: {font_lg_px}px;
}}

/* ── Commercial 3D Viewport Toolbar & Floating Gizmo Rail ──────────────── */
QWidget[role="viewport"] {{
    background-color: {viewport_standby};
    border: 1px solid {glass_card_border};
}}

QWidget[role="viewport_toolbar"] {{
    background-color: {panel_bg};
    border-bottom: 1px solid {glass_hairline};
    min-height: {tk.px(32)}px;
}}

QWidget[role="gizmo_rail"] {{
    background-color: {panel_bg};
    border-right: 1px solid {glass_hairline};
}}

QToolButton[role="gizmo_tool"] {{
    background-color: {surface_elevated};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: {tk.px(4)}px;
    min-width: {tk.px(26)}px;
    min-height: {tk.px(26)}px;
}}

QToolButton[role="gizmo_tool"]:checked, QToolButton[role="gizmo_tool"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {selected_strong}, stop:1 {pill_active});
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="viewport_overlay_btn"], QPushButton[role="viewport_overlay_btn"] {{
    background-color: {surface_elevated};
    color: {muted};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: 2px {tk.px(8)}px;
    min-height: {tk.px(22)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QToolButton[role="viewport_overlay_btn"]:checked, QPushButton[role="viewport_overlay_btn"]:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {active_top}, stop:1 {active_mid});
    color: {active_ink};
    border-color: {BRAND_ORANGE_INK};
}}

QPushButton[role="render_mode_pill"], QToolButton[role="render_mode_pill"] {{
    background-color: {surface_elevated};
    color: {muted};
    border: 1px solid {pill_border};
    border-radius: {r_pill}px;
    padding: 2px {tk.px(8)}px;
    min-height: {tk.px(22)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QPushButton[role="render_mode_pill"]:checked, QToolButton[role="render_mode_pill"]:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {selected_strong}, stop:1 {pill_active});
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

QToolButton[role="axis_chip"] {{
    border-radius: {r_sm}px;
    font-size: {font_xs_px}px;
    font-weight: {bold};
    padding: 1px {tk.px(4)}px;
    min-width: {tk.px(24)}px;
    min-height: {tk.px(20)}px;
}}

QToolButton[role="axis_chip"][axis="x"] {{
    background-color: {g["axis_x_bg"]};
    color: {g["axis_x_ink"]};
    border: 1px solid {g["axis_x_ink"]};
}}

QToolButton[role="axis_chip"][axis="y"] {{
    background-color: {g["axis_y_bg"]};
    color: {g["axis_y_ink"]};
    border: 1px solid {g["axis_y_ink"]};
}}

QToolButton[role="axis_chip"][axis="z"] {{
    background-color: {g["axis_z_bg"]};
    color: {g["axis_z_ink"]};
    border: 1px solid {g["axis_z_ink"]};
}}

QToolButton[role="axis_chip"]:checked {{
    border-width: 2px;
}}

/* ── Semantic Containers, Cards, Headers, Badges & ALL 38+ Dynamic Roles ─ */
QFrame[role="card"], QWidget[role="card"] {{
    background-color: {surface_bg};
    border: 1px solid {glass_card_border};
    border-radius: {r_glass}px;
}}

QWidget[role="panel"], QFrame[role="panel"] {{
    background-color: {panel_bg};
    color: {ink};
}}

QWidget[role="panel_header"] {{
    background-color: {card_head_tint};
    border-bottom: 1px solid {glass_hairline};
}}

QLabel[role="panel-subtitle"], QLabel[role="panel_subtitle"],
QLabel[role="card-subtitle"], QLabel[role="card_subtitle"],
QLabel[role="muted"] {{
    background: transparent;
    color: {muted};
    font-size: {font_sm_px}px;
}}

QLabel[role="card-title"], QLabel[role="card_title"] {{
    background: transparent;
    color: {ink};
    font-size: {font_lg_px}px;
    font-weight: {bold};
}}

QLabel[role="zone-header"], QLabel[role="zone_header"],
QWidget[role="zone-header"], QWidget[role="zone_header"] {{
    background-color: {desk_header_bg};
    color: {ink};
    border-bottom: 1px solid {glass_hairline};
    padding: {sp1}px {sp2}px;
    font-size: {font_sm_px}px;
    font-weight: {bold};
}}

QLabel[role="status"], QLabel[role="status_label"] {{
    background: transparent;
    color: {muted};
    font-size: {font_sm_px}px;
    padding: 1px {sp1}px;
}}

QLabel[role="readout"] {{
    background-color: {input_bg};
    color: {ink};
    border: 1px solid {hairline};
    border-radius: {r_sm}px;
    padding: 2px {tk.px(6)}px;
    font-family: {tk.font_mono};
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QPushButton[role="pill"], QToolButton[role="pill"] {{
    background-color: {surface_elevated};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {r_pill}px;
    padding: 2px {tk.px(10)}px;
    min-height: {tk.px(20)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QPushButton[role="pill"]:hover, QToolButton[role="pill"]:hover {{
    background-color: {surface_hover};
    border-color: {BRAND_ORANGE};
}}

QPushButton[role="pill"]:checked, QToolButton[role="pill"]:checked,
QPushButton[role="pill"][active="true"], QToolButton[role="pill"][active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {selected_strong}, stop:1 {pill_active});
    color: {BRAND_ORANGE_INK};
    border-color: {BRAND_ORANGE};
}}

QPushButton[role="tool"], QToolButton[role="tool"] {{
    background-color: {surface_bg};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: 2px {tk.px(7)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QPushButton[role="tool"]:hover, QToolButton[role="tool"]:hover {{
    background-color: {surface_hover};
    border-color: {BRAND_ORANGE};
}}

QPushButton[role="tool"]:checked, QToolButton[role="tool"]:checked,
QPushButton[role="tool"][active="true"], QToolButton[role="tool"][active="true"] {{
    background-color: {selected_strong};
    color: {selected_ink};
    border-color: {BRAND_ORANGE};
}}

QPushButton[role="tool"]:pressed, QToolButton[role="tool"]:pressed {{
    background-color: {selected_soft};
    color: {selected_ink};
    border-color: {accent};
}}

QPushButton[role="swatch"] {{
    border: 1px solid {border};
    border-radius: {r_sm}px;
    padding: 0px;
}}

QPushButton[role="swatch"]:hover {{
    border: 1px solid {BRAND_ORANGE};
}}

QWidget[role="subpage"] {{
    background-color: {panel_bg};
}}

QTabWidget[role="subtabs"]::pane {{
    background-color: {panel_bg};
    border: 1px solid {glass_card_border};
    border-radius: {r_md}px;
}}

QTabWidget[role="subtabs"] QTabBar::tab {{
    background-color: {input_bg};
    color: {muted};
    border: 1px solid {pill_border};
    border-bottom: none;
    border-top-left-radius: {r_md}px;
    border-top-right-radius: {r_md}px;
    padding: {sp1}px {tk.px(10)}px;
    margin-right: 2px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QTabWidget[role="subtabs"] QTabBar::tab:selected {{
    background-color: {surface_bg};
    color: {ink};
    border-top: 2px solid {BRAND_ORANGE};
}}

QWidget[role="channel-row"], QWidget[role="channel_row"] {{
    background-color: {surface_bg};
    border: 1px solid {hairline};
    border-radius: {r_md}px;
    padding: 2px {sp1}px;
}}

QLabel[role="channel-name"], QLabel[role="channel_name"] {{
    background: transparent;
    color: {ink};
    font-weight: {semibold};
    font-size: {font_sm_px}px;
}}

/* Widget-type & Panel-zone Semantic Roles */
QWidget[role="ai-bar"], QFrame[role="ai-bar"] {{
    background-color: {glass_card};
    border: 1px solid {glass_card_border};
    border-radius: {r_glass}px;
    padding: {sp1}px {sp2}px;
}}

QWidget[role="inspector"], QFrame[role="inspector"],
QWidget[role="node-inspector"], QFrame[role="node-inspector"] {{
    background-color: {glass_card};
    border: 1px solid {glass_card_border};
    border-radius: {r_md}px;
}}

QWidget[role="chain-view"], QWidget[role="chase-panel"], QWidget[role="dispatch-table"],
QWidget[role="macro-editor"], QWidget[role="preset-grid"], QWidget[role="scene-grid"] {{
    background-color: {panel_bg};
    border: 1px solid {hairline};
    border-radius: {r_md}px;
}}

QWidget[role="color-picker"], QWidget[role="curve-editor"],
QWidget[role="envelope-editor"], QWidget[role="fader"], QWidget[role="joystick"] {{
    background-color: transparent;
}}

QWidget[role="search-bar"], QWidget[role="search_bar"] {{
    background: transparent;
}}

QWidget[role="empty-state"], QWidget[role="empty_state"], QFrame[role="empty-state"], QFrame[role="empty_state"] {{
    background-color: {surface_bg};
    border: 1px dashed {glass_card_border};
    border-radius: {r_glass}px;
    padding: {sp3}px;
}}

/* AI Chat Message Bubbles */
QFrame[role="user"], QWidget[role="user"], QLabel[role="user"] {{
    background-color: {hold_bg};
    color: {ink};
    border: 1px solid {hold_border};
    border-radius: {r_glass}px;
    padding: {sp2}px {sp3}px;
}}

QFrame[role="assistant"], QWidget[role="assistant"], QLabel[role="assistant"] {{
    background-color: {surface_bg};
    color: {ink};
    border: 1px solid {border};
    border-radius: {r_glass}px;
    padding: {sp2}px {sp3}px;
}}

QWidget[role="placeholder"] {{
    background-color: {panel_bg};
    border: 1px dashed {border};
    border-radius: {r_md}px;
}}

QLabel[role="badge"] {{
    background-color: {p.get("badge_bg", panel_bg)};
    color: {p.get("badge_fg", muted)};
    border: 1px solid {p.get("badge_border", border)};
    border-radius: {r_pill}px;
    padding: 2px {sp2}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

QLabel[role="badge"][variant="success"], QPushButton[role="interlock"][variant="success"] {{
    background-color: {ok_bg};
    color: {status_ok};
    border-color: {status_ok};
}}

QLabel[role="badge"][variant="warning"], QPushButton[role="interlock"][variant="warning"] {{
    background-color: {warn_bg};
    color: {status_warn};
    border-color: {status_warn};
}}

QLabel[role="badge"][variant="danger"], QPushButton[role="interlock"][variant="danger"] {{
    background-color: {err_bg};
    color: {status_err};
    border-color: {status_err};
    font-weight: {bold};
}}

QLabel[role="badge"][variant="info"], QPushButton[role="interlock"][variant="info"] {{
    background-color: {info_bg};
    color: {status_info};
    border-color: {status_info};
}}

QToolButton#Viewport_Record_Camera_Keyframe {{
    background-color: {ch["record_kf_bg"]};
    color: {ink};
    border: 1px solid {ch["record_kf_border"]};
    border-radius: {r_md}px;
    padding: 2px {sp2}px;
    font-weight: {semibold};
}}

QToolButton#Viewport_Record_Camera_Keyframe:hover {{
    background-color: {ch["record_kf_hover"]};
}}

/* ── Inputs, Sliders, Scrollbars, Tabs, Views ──────────────────────────── */
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {surface_bg};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {r_md}px;
    padding: 3px {sp2}px;
}}

QComboBox::drop-down {{
    border: none;
    width: {tk.px(18)}px;
}}

QSlider::groove:horizontal {{
    height: {tk.px(6)}px;
    background-color: {track_rail};
    border-radius: {tk.px(3)}px;
}}

QSlider::sub-page:horizontal {{
    background-color: {BRAND_ORANGE};
    border-radius: {tk.px(3)}px;
}}

QSlider::handle:horizontal {{
    width: {tk.px(14)}px;
    height: {tk.px(14)}px;
    margin: -{tk.px(4)}px 0;
    background-color: {surface_bg};
    border: 1px solid {BRAND_ORANGE};
    border-radius: {tk.px(7)}px;
}}

QScrollBar:vertical {{
    background: transparent;
    width: {tk.px(10)}px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background-color: {scroll_thumb};
    min-height: {tk.px(24)}px;
    border-radius: {tk.px(4)}px;
    margin: 2px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {scroll_hover};
}}

QScrollBar:horizontal {{
    background: transparent;
    height: {tk.px(10)}px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background-color: {scroll_thumb};
    min-width: {tk.px(24)}px;
    border-radius: {tk.px(4)}px;
    margin: 2px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {scroll_hover};
}}

QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
    border: none;
}}

QSplitter::handle {{
    background-color: {splitter_idle};
}}

QSplitter::handle:hover {{
    background-color: {BRAND_ORANGE};
}}

QTreeView, QTableView, QListView {{
    background-color: {surface_bg};
    alternate-background-color: {panel_bg};
    color: {ink};
    border: 1px solid {glass_card_border};
    border-radius: {r_sm}px;
    gridline-color: {hairline};
}}

QHeaderView::section {{
    background-color: {panel_bg};
    color: {muted};
    border: none;
    border-right: 1px solid {hairline};
    border-bottom: 1px solid {glass_card_border};
    padding: {sp1}px {sp2}px;
    font-weight: {semibold};
}}

/* ── PySide6-QtAds Unified Dock Chrome (Single QSS Source of Truth) ────── */
ads--CDockManager,
ads--CDockContainerWidget {{
    background-color: {root_bg};
    border: none;
}}

ads--CDockContainerWidget > QSplitter {{
    padding: 1px 0px 1px 0px;
}}

ads--CDockSplitter::handle {{
    width: {tk.px(5)}px;
    height: {tk.px(5)}px;
    background-color: {splitter_idle};
}}

ads--CDockSplitter::handle:hover, ads--CDockSplitter::handle:pressed {{
    background-color: {BRAND_ORANGE};
}}

ads--CDockAreaWidget {{
    background-color: {panel_bg};
    border: 1px solid {border};
    border-radius: {r_sm}px;
}}

ads--CDockAreaTitleBar {{
    background-color: {panel_bg};
    border-bottom: 1px solid {glass_hairline};
    min-height: {tk.px(26)}px;
    padding: 0px {sp1}px;
}}

#tabsMenuButton::menu-indicator {{
    image: none;
}}

QScrollArea#dockWidgetScrollArea {{
    padding: 0px;
    border: none;
}}

ads--CDockAreaTabBar {{
    background-color: transparent;
}}

ads--CDockWidgetTab {{
    background-color: {input_bg};
    color: {muted};
    border: 1px solid {pill_border};
    border-bottom: none;
    border-top-left-radius: {tk.px(5)}px;
    border-top-right-radius: {tk.px(5)}px;
    padding: 2px {sp2}px;
    margin-right: 2px;
    font-size: {font_sm_px}px;
}}

ads--CDockWidgetTab QLabel {{
    color: {muted};
    background-color: transparent;
}}

ads--CDockWidgetTab[activeTab="true"] {{
    background-color: {surface_bg};
    color: {ink};
    border-top: 2px solid {BRAND_ORANGE};
    border-bottom: none;
    font-weight: {semibold};
    font-size: {font_sm_px}px;
}}

ads--CDockWidgetTab[activeTab="true"] QLabel {{
    color: {ink};
    font-weight: {semibold};
    background-color: transparent;
}}

ads--CDockAreaTitleBar QAbstractButton,
ads--CDockWidgetTab QAbstractButton {{
    background-color: transparent;
    color: {ink};
    border: 1px solid transparent;
    border-radius: {r_sm}px;
    padding: {tk.px(2)}px;
    min-width: {tk.px(18)}px;
    min-height: {tk.px(18)}px;
    icon-size: {tk.px(14)}px;
}}

ads--CDockAreaTitleBar QAbstractButton:hover,
ads--CDockWidgetTab QAbstractButton:hover {{
    background-color: {surface_hover};
    border-color: {border};
}}

ads--CDockAreaTitleBar QAbstractButton:pressed,
ads--CDockWidgetTab QAbstractButton:pressed {{
    background-color: {selected_soft};
}}

ads--CDockAreaTitleBar QToolButton[role="dock_switcher"] {{
    background-color: {surface_elevated};
    color: {ink};
    border: 1px solid {pill_border};
    border-radius: {tk.px(5)}px;
    padding: 1px {tk.px(6)}px;
    min-height: {tk.px(18)}px;
    max-height: {tk.px(20)}px;
    font-size: {font_sm_px}px;
    font-weight: {semibold};
}}

ads--CDockAreaTitleBar QToolButton[role="dock_switcher"]:hover {{
    background-color: {surface_hover};
    border-color: {BRAND_ORANGE};
}}

ads--CDockAreaTitleBar QToolButton[role="dock_switcher"]:pressed,
ads--CDockAreaTitleBar QToolButton[role="dock_switcher"]:checked {{
    background-color: {hold_bg};
    border-color: {BRAND_ORANGE};
}}

ads--CDockWidget {{
    background-color: {panel_bg};
    border: none;
}}

ads--CFloatingDockContainer {{
    background-color: {root_bg};
    border: 1px solid {border};
}}
"""


def repolish_widget(widget: Any) -> None:
    """Force Qt style re-evaluation after mutating dynamic properties (`role`/`variant`/`active`)."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def set_widget_semantic_props(
    widget: Any,
    *,
    role: str | None = None,
    variant: str | None = None,
    density: str | None = None,
    active: bool | None = None,
    repolish: bool = True,
) -> None:
    """Assign canonical semantic QSS dynamic properties without inline `setStyleSheet()`."""
    if role is not None:
        widget.setProperty("role", role)
    if variant is not None:
        widget.setProperty("variant", variant)
    if density is not None:
        widget.setProperty("density", density)
    if active is not None:
        widget.setProperty("active", "true" if active else "false")
    if repolish:
        repolish_widget(widget)


def clear_qtads_default_stylesheet(dock_manager: Any) -> None:
    """Clear PySide6-QtAds's built-in C++ `default.css` so master QSS styles all dock chrome."""
    dock_manager.setStyleSheet("")


def apply_master_stylesheet(
    app: Any,
    *,
    tokens: ThemeTokens | None = None,
    variant: str = "warm_ivory",
    dpi_percent: float = 100.0,
) -> str:
    """Generate and apply the master stylesheet onto a `QApplication` (or root widget)."""
    face = current_brand_face() if tokens is None else None
    if face:
        tokens = replace(
            resolve_theme_tokens(variant=variant, dpi_percent=dpi_percent),
            font_main=font_stack(preferred_families(UI_FONT_FAMILIES, face.family)),
            font_mono=font_stack(preferred_families(MONO_FONT_FAMILIES, face.family)),
        )
    qss = build_master_stylesheet(
        tokens, variant=variant, dpi_percent=dpi_percent, brand_weight=face.weight if face and face.is_brand else None
    )
    app.setStyleSheet(qss)
    return qss


__all__ = [
    "apply_master_stylesheet",
    "build_master_stylesheet",
    "clear_qtads_default_stylesheet",
    "hex_to_qss_rgba",
    "repolish_widget",
    "set_widget_semantic_props",
]
