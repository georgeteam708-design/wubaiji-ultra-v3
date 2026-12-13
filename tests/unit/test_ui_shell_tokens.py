"""Tier-1 unit & opt-in GUI verification suite for Wubaiji ULTRA UI shell & theme.

Verifies 100% parity against `golden_baselines/feature_ui_parity_manifest.json` and
`resources/icons/manifest.json`:
- All Rhine Lab / Warm Ivory / Liquid Glass / Blender Dark theme tokens & DPI scaling
- Deterministic master QSS stylesheet generator (zero 8-digit hexes, semantic properties)
- All 737 pruned Tabler SVGs, 122 art assets, `app.ico`, 52 toolbar icons & 26 panel icons
- All 26 panel specs (4 catalog groups + standalone `viewer`), zero retired `_route_order_dock`
- All 6 workspace layouts (5 Classic + `minimal_studio` with exact title overrides)
- All 41 keyboard shortcuts
- `SecondOrderDynamics(3.2, 0.88, 0.15)` & playback-safe 120Hz motion invariant
- Muted-by-default CC0 UI sound & offline manual HTML help resolution
- Multi-mode CLI parser & static hygiene (zero PyQt6, QtWebEngine, QGraphicsView, sip, tools/)
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from wubaiji.app import ShellFallbackContext, parse_args
from wubaiji.domain.enums import InterlockState, UiMode, Visual3DMode
from wubaiji.ports.registries import IWorkspaceRegistry, PanelDescriptor
from wubaiji.ui.panels.tutorial.viewmodel import TutorialViewModel
from wubaiji.ui.shell.help_viewer import HelpViewer, resolve_user_manual_path
from wubaiji.ui.shell.registry import (
    ALL_LAYOUT_IDS,
    CLASSIC_LAYOUT_IDS,
    DEFAULT_CLASSIC_WORKSPACE,
    MINIMAL_TITLE_OVERRIDES,
    MINIMAL_WORKSPACE_ID,
    PANEL_CATALOG_GROUPS,
    PANEL_SPECS,
    PANEL_SPECS_BY_ID,
    WORKSPACE_LAYOUT_SPECS,
    SimplePanelRegistration,
    WorkspaceRegistry,
    register_simple_panel,
)
from wubaiji.ui.shell.shortcuts import (
    SHORTCUT_SPECS,
    resolve_shortcut_sequence,
    shortcuts_by_category,
)
from wubaiji.ui.shell.sound_fx import UiSoundPlayer, resolve_ui_sound_path
from wubaiji.ui.shell.win32_chrome import WINDOWS_APP_ID, hex_to_colorref
from wubaiji.ui.theme.fonts import discover_brand_font_paths, is_brand_family
from wubaiji.ui.theme.icons import (
    BRAND_ICON_SIZES,
    TOOLBAR_ICON_MAP,
    load_icon_manifest,
    resolve_repo_root,
)
from wubaiji.ui.theme.motion import (
    ScalarSpringDynamics,
    SecondOrderDynamics,
    compute_control_reveal_progress,
    is_playback_busy,
    set_playback_busy,
    set_reduced_motion,
    should_freeze_ui_motion,
)
from wubaiji.ui.theme.stylesheet import build_master_stylesheet, hex_to_qss_rgba
from wubaiji.ui.theme.tokens import (
    ACCENT_RAIL_WIDTH_PX,
    BLENDER_DARK_CANVAS_TOKENS,
    CANVAS_PAPER_TOKENS,
    CANVAS_STAGE_TOKENS,
    CAPABILITY_ACCENT_TOKENS,
    CHROME_COLOR_TOKENS,
    DMX_HEATMAP_STOPS,
    DMX_HEATMAP_ZERO_RGB,
    DPI_TARGETS_PERCENT,
    EDITOR_IVORY,
    ELEVATION_LEVELS,
    FLIP_TRANSITION_SPEC,
    FONT_MAIN,
    GLASS_TOKENS,
    GROUP_SWATCH_PALETTE,
    MODIFIER_CANVAS_TOKENS,
    MOTION_FPS_TARGET_HZ,
    RECORD_RED,
    RHINE_ARCHIVE,
    RHINE_CHAMFER,
    RHINE_CHAMFER_PX,
    RHINE_ENTRY_MS,
    RHINE_PALETTE,
    RHINE_RUNNING,
    RHINE_SITE,
    UI_SOUND_MUTED_BY_DEFAULT,
    clamp01,
    dpi_scale_factor,
    evaluate_dmx_heatmap_rgb,
    get_canvas_token,
    get_theme_color,
    resolve_theme_tokens,
    scale_pt,
    scale_px,
)

REPO_ROOT = resolve_repo_root()
PARITY_MANIFEST_PATH = REPO_ROOT / "golden_baselines" / "feature_ui_parity_manifest.json"


def _load_parity_manifest() -> dict[str, Any]:
    return json.loads(PARITY_MANIFEST_PATH.read_text(encoding="utf-8"))


# =============================================================================
# 1. Theme Tokens, DPI Scaling & Master Stylesheet (Pure Unit — Zero Qt)
# =============================================================================


@pytest.mark.unit
def test_theme_tokens_match_golden_parity_manifest() -> None:
    manifest = _load_parity_manifest()
    tm = manifest["theme_and_motion_tokens"]

    assert tm["rhine_accents"]["RHINE_RUNNING"] == RHINE_RUNNING
    assert tm["rhine_accents"]["RHINE_ARCHIVE"] == RHINE_ARCHIVE
    assert tm["rhine_accents"]["RHINE_SITE"] == RHINE_SITE
    assert tm["rhine_accents"]["RHINE_CHAMFER_PX"] == RHINE_CHAMFER_PX == 8
    assert RHINE_CHAMFER == RHINE_CHAMFER_PX
    assert tm["rhine_accents"]["RHINE_ENTRY_MS"] == RHINE_ENTRY_MS == 160
    assert tm["rhine_accents"]["ACCENT_RAIL_WIDTH_PX"] == ACCENT_RAIL_WIDTH_PX == 3

    assert tm["rhine_accents"]["RHINE_PALETTE"] == RHINE_PALETTE
    assert tm["warm_ivory_and_glass"]["EDITOR_IVORY"] == EDITOR_IVORY
    assert tm["warm_ivory_and_glass"]["GLASS_TOKENS"] == GLASS_TOKENS
    assert tm["blender_dark_canvas_tokens"] == BLENDER_DARK_CANVAS_TOKENS
    # Keep the frozen v2 local-brand priority and system fallbacks intact.
    # The bundled family provides English, Simplified and Traditional Chinese names.
    expected_main = tm["fonts"]["FONT_MAIN"].replace(
        "'Source Han Sans SC'", "'Chill Round Gothic','寒蝉圆黑体','寒蟬圓黑體','Source Han Sans SC'", 1
    )
    assert expected_main == FONT_MAIN

    assert tuple(tm["dpi_targets_percent"]) == DPI_TARGETS_PERCENT == (100, 150, 200)
    assert tm["motion_fps_target_hz"] == MOTION_FPS_TARGET_HZ == 120
    assert tm["ui_sound_muted_by_default"] is UI_SOUND_MUTED_BY_DEFAULT is True

    for lvl_str, expected in tm["spacing_and_radii"]["ELEVATION_LEVELS"].items():
        lvl = ELEVATION_LEVELS[int(lvl_str)]
        assert lvl.bg == expected["bg"]
        assert lvl.border == expected["border"]
        assert lvl.top_highlight == expected["top_highlight"]
        assert lvl.bottom_shadow == expected["bottom_shadow"]
        assert lvl.radius == expected["radius"]


@pytest.mark.unit
def test_flip_liquid_glass_spec_matches_manifest() -> None:
    manifest = _load_parity_manifest()
    flip = manifest["theme_and_motion_tokens"]["flip_liquid_glass_transition"]

    assert FLIP_TRANSITION_SPEC.full_transition_ms == flip["full_transition_ms"] == 380
    assert FLIP_TRANSITION_SPEC.reduced_motion_ms == flip["reduced_motion_ms"] == 160
    assert FLIP_TRANSITION_SPEC.busy_frame_budget_ms == flip["busy_frame_budget_ms"] == 25.0
    assert list(FLIP_TRANSITION_SPEC.heroes) == flip["heroes"]
    assert (
        FLIP_TRANSITION_SPEC.spring_f,
        FLIP_TRANSITION_SPEC.spring_z,
        FLIP_TRANSITION_SPEC.spring_r,
    ) == (
        flip["hero_spring_second_order"]["f"],
        flip["hero_spring_second_order"]["z"],
        flip["hero_spring_second_order"]["r"],
    )
    assert FLIP_TRANSITION_SPEC.caustic_wash_ms == flip["caustic_wash_ms"] == 110.0
    assert list(FLIP_TRANSITION_SPEC.target_reticle_window_ms) == flip["target_reticle_window_ms"]
    assert FLIP_TRANSITION_SPEC.leave_fade_ms == flip["leave_fade_ms"] == 110
    assert FLIP_TRANSITION_SPEC.arrive_fade_start_ms == flip["arrive_fade_start_ms"] == 160
    assert FLIP_TRANSITION_SPEC.arrive_fade_duration_ms == flip["arrive_fade_duration_ms"] == 90
    assert FLIP_TRANSITION_SPEC.control_reveal_stagger_ms == flip["control_reveal_stagger_ms"] == 25


@pytest.mark.unit
def test_dpi_scaling_helpers_cover_100_150_200() -> None:
    assert dpi_scale_factor(0) == 1.0
    assert dpi_scale_factor(100) == 1.0
    assert dpi_scale_factor(150) == 1.5
    assert dpi_scale_factor(200) == 2.0

    assert scale_px(12, 100) == 12
    assert scale_px(12, 150) == 18
    assert scale_px(12, 200) == 24
    assert scale_pt(10.0, 150) == 15.0

    tk_150 = resolve_theme_tokens(variant="warm_ivory", dpi_percent=150)
    assert tk_150.px(8) == 12
    tk_dark = resolve_theme_tokens(variant="rhine_dark", dpi_percent=100)
    assert tk_dark.variant == "rhine_dark"
    assert tk_dark.palette["root"] == "#1D1D1D"


@pytest.mark.unit
def test_master_stylesheet_is_deterministic_and_qss_valid() -> None:
    qss_a = build_master_stylesheet(variant="warm_ivory", dpi_percent=100)
    qss_b = build_master_stylesheet(variant="warm_ivory", dpi_percent=100)
    assert qss_a == qss_b
    assert set(re.findall(r"font-weight: (\d+);", qss_a)) == {"500", "700"}
    assert set(re.findall(r"font-weight: (\d+);", build_master_stylesheet(brand_weight=800))) == {"800"}

    # Forbid 8-digit #AARRGGBB hex codes in Qt QSS
    assert re.search(r"#[0-9A-Fa-f]{8}\b", qss_a) is None
    assert hex_to_qss_rgba("#F27624", 128) == "rgba(242, 118, 36, 128)"

    for semantic_selector in (
        '[role="toolbar"]',
        '[role="card"]',
        '[role="badge"]',
        '[role="mode_toggle"]',
        '[role="workspace_tab"]',
        '[variant="primary"]',
        '[variant="danger"]',
        '[density="compact"]',
        '[active="true"]',
        "ads--CDockManager",
        "ads--CDockWidgetTab",
    ):
        assert semantic_selector in qss_a

    qss_200 = build_master_stylesheet(variant="warm_ivory", dpi_percent=200)
    assert "font-size: 24px;" in qss_200
    qss_dark = build_master_stylesheet(variant="rhine_dark", dpi_percent=100)
    assert "#1D1D1D" in qss_dark


@pytest.mark.unit
def test_light_canvas_tokens_roles_and_brand_icon_sha256_locked() -> None:
    # 1. Light brand icon SHA-256 locked (forbids retired dark Q icon)
    icon_index = load_icon_manifest()
    app_ico = icon_index.resolve_brand("app.ico")
    assert app_ico is not None
    assert app_ico.is_file()
    ico_sha = hashlib.sha256(app_ico.read_bytes()).hexdigest().lower()
    assert ico_sha == "ef496a967d8b3f9e6555e1994ae369d7bfb1c83bdbaeadd7246345941f86b938"
    assert ico_sha != "f99daf1e849c6bfac6edec1b1b04fc029f85c30f6f7afca68381f495b629ac7b"
    assert BRAND_ICON_SIZES == (16, 24, 32, 48, 64, 128, 256)
    for side in BRAND_ICON_SIZES:
        png = icon_index.resolve_brand(f"ultra-{side}.png")
        assert png is not None, f"Missing brand PNG ultra-{side}.png"
        assert png.is_file(), f"Missing brand PNG file ultra-{side}.png"

    # 2. Canonical Warm-Ivory canvas paper & modifier tokens + accessors
    assert CANVAS_PAPER_TOKENS is CANVAS_STAGE_TOKENS
    assert CANVAS_PAPER_TOKENS["bg_top"] == "#E5DFD4"
    assert CANVAS_PAPER_TOKENS["bg_bottom"] == "#D8D0C2"
    assert CANVAS_PAPER_TOKENS["bed_topview"] == "#DFD8CC"
    assert CANVAS_PAPER_TOKENS["grid_minor"] == "#C8C0B2"
    assert CANVAS_PAPER_TOKENS["grid_major"] == "#B5AB9A"
    assert CANVAS_PAPER_TOKENS["axis"] == "#998C78"
    assert CANVAS_PAPER_TOKENS["card"] == "#F7F2E9"
    assert CANVAS_PAPER_TOKENS["selection"] == "#C95212"
    assert CANVAS_PAPER_TOKENS["selection_fill"] == "#F5B873"
    assert MODIFIER_CANVAS_TOKENS["graph_bg"] == "#EFEAE1"
    assert len(DMX_HEATMAP_STOPS) == 6
    assert evaluate_dmx_heatmap_rgb(0) == DMX_HEATMAP_ZERO_RGB
    assert evaluate_dmx_heatmap_rgb(255) == DMX_HEATMAP_STOPS[-1][1]
    assert len(GROUP_SWATCH_PALETTE) == 8
    assert len(CAPABILITY_ACCENT_TOKENS) == 16
    assert RECORD_RED == "#E36855"
    assert get_canvas_token("bg_top") == "#E5DFD4"
    assert get_canvas_token("graph_bg") == "#EFEAE1"
    assert get_theme_color("accent_bright") == "#F27624"
    assert get_theme_color("win_caption_ivory") == CHROME_COLOR_TOKENS["win_caption_ivory"] == "#F6F2EA"
    assert clamp01(-0.5) == 0.0
    assert clamp01(1.5) == 1.0

    # 3. Win32 chrome & brand font discovery (pure Python)
    assert WINDOWS_APP_ID == "WuBaiJi.FogWhite.Ultra"
    assert hex_to_colorref("#F6F2EA") == 0x00EAF2F6
    assert is_brand_family("HYWenHei-85W")
    assert is_brand_family("汉仪文黑 85W")
    assert isinstance(discover_brand_font_paths(), tuple)

    # 4. Every semantic `role="..."` across `src/wubaiji/ui/` is styled in master QSS
    qss = build_master_stylesheet(variant="warm_ivory", dpi_percent=100)
    used_roles: set[str] = set()
    for py_file in sorted((REPO_ROOT / "src" / "wubaiji" / "ui").rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            fn_name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
            if (
                fn_name == "setProperty"
                and len(node.args) >= 2
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "role"
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
            ):
                used_roles.add(node.args[1].value)
            if fn_name in ("set_widget_semantic_props", "set_semantic_props"):
                for kw in node.keywords:
                    if kw.arg == "role" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        used_roles.add(kw.value.value)
    missing_roles = sorted(r for r in used_roles if f'[role="{r}"]' not in qss)
    assert not missing_roles, f"Unstyled dynamic roles missing from master QSS: {missing_roles}"

    # 5. Single `setStyleSheet(` call in owned UI foundation + `_palette.py` deleted
    assert not (REPO_ROOT / "src" / "wubaiji" / "ui" / "widgets" / "_palette.py").exists()
    stylesheet_calls: list[str] = []
    for folder in ("theme", "widgets", "shell"):
        for py_file in sorted((REPO_ROOT / "src" / "wubaiji" / "ui" / folder).glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "setStyleSheet"
                ):
                    stylesheet_calls.append(py_file.name)
    assert set(stylesheet_calls) == {"stylesheet.py"}, f"Unexpected inline setStyleSheet calls: {stylesheet_calls}"

    # 6. SimplePanelRegistration & SecondOrderDynamics deduplication
    assert SecondOrderDynamics is ScalarSpringDynamics
    reg = WorkspaceRegistry(preload_specs=False)
    desc = PanelDescriptor(panel_id="demo_panel", title="Demo", icon_name="sparkles", default_dock_zone="right")
    pid = register_simple_panel(
        reg,
        desc,
        {"x": 1},
        vm_factory=lambda s: ("vm", s),
        widget_factory=lambda c, p: ("w", c, p),
    )
    assert pid == "demo_panel"
    entry = reg.get_panel("demo_panel")
    assert isinstance(entry, SimplePanelRegistration)
    assert entry.create_view_model() == ("vm", {"x": 1})
    assert reg.create_panel_widget("demo_panel", {"x": 1}, None) == ("w", {"x": 1}, None)


# =============================================================================
# 2. Icon Manifest & 52 Toolbar Icons + 26 Panel Icons (Pure Unit)
# =============================================================================


@pytest.mark.unit
def test_icon_manifest_and_all_52_toolbar_and_26_panel_icons_resolve() -> None:
    manifest = _load_parity_manifest()
    icon_index = load_icon_manifest()

    assert icon_index.schema == "wubaiji-icons-manifest-v1"
    assert icon_index.stats.tabler_svg_count == 737
    assert icon_index.stats.tabler_name_count == 537
    assert icon_index.stats.art_assets_count == 122
    assert icon_index.stats.splitter_count == 4
    assert icon_index.stats.brand_count == 8
    assert icon_index.stats.missing_references_count == 0
    assert icon_index.tabler_svg_count() == 737
    assert len(icon_index.art_asset_keys()) == 122

    app_ico = icon_index.resolve_brand("app.ico")
    assert app_ico is not None
    assert app_ico.is_file()

    # Exact 52 toolbar icon keys match parity manifest & resolve to real SVG files
    expected_toolbar_keys = manifest["menus_toolbars_shortcuts_dialogs"]["toolbar_icon_map"]
    assert len(expected_toolbar_keys) == 52
    assert set(TOOLBAR_ICON_MAP.keys()) == set(expected_toolbar_keys)
    for key in expected_toolbar_keys:
        svg_path, _override = icon_index.resolve_toolbar_key(key)
        assert svg_path is not None, f"Missing toolbar icon for {key}"
        assert svg_path.is_file(), f"Missing toolbar icon file for {key}"

    # All 26 panel icons resolve to real SVG files
    for spec in PANEL_SPECS:
        svg_path = icon_index.resolve_tabler(spec.icon_name)
        assert svg_path is not None, f"Missing panel icon {spec.icon_name} ({spec.panel_id})"
        assert svg_path.is_file(), f"Missing panel icon file {spec.icon_name} ({spec.panel_id})"


# =============================================================================
# 3. 26 Panel Specs, 4 Catalog Groups, and 6 Workspace Layouts (Pure Unit)
# =============================================================================


@pytest.mark.unit
def test_workspace_registry_has_exact_26_panels_and_6_layouts() -> None:
    manifest = _load_parity_manifest()
    registry = WorkspaceRegistry()
    assert isinstance(registry, IWorkspaceRegistry)

    # Exact 26 panel specs matching parity manifest
    manifest_panels = manifest["panels"]["items"]
    assert len(PANEL_SPECS) == manifest["panels"]["total_panel_specs"] == 26
    assert {s.panel_id for s in PANEL_SPECS} == {p["panel_id"] for p in manifest_panels}

    # Retired stub must never be present
    assert "_route_order_dock" not in PANEL_SPECS_BY_ID
    assert "route_order" not in PANEL_SPECS_BY_ID
    assert "route_animator" in PANEL_SPECS_BY_ID

    # 4 catalog groups (25 panels) + standalone `viewer`
    expected_groups = [(g["group"], tuple(g["panel_ids"])) for g in manifest["panels"]["catalog_groups"]]
    assert tuple(expected_groups) == PANEL_CATALOG_GROUPS
    assert len(registry.list_specs(catalog_only=True)) == 25
    assert PANEL_SPECS_BY_ID["viewer"].in_panel_catalog is False

    for mp in manifest_panels:
        spec = registry.get_spec(mp["panel_id"])
        assert spec is not None
        assert spec.object_name == mp["object_name"]
        assert spec.title == mp["title"]
        assert spec.minimal_mode_title == mp["minimal_mode_title"]
        assert spec.icon_name == mp["icon_name"]
        assert spec.default_dock_zone == mp["default_dock_zone"]
        assert spec.closable == mp["closable"]
        assert spec.shortcut == mp["shortcut"]

    # All 6 workspace layouts (5 Classic + 1 Minimal Studio)
    assert len(WORKSPACE_LAYOUT_SPECS) == 6
    assert len(CLASSIC_LAYOUT_IDS) == 5
    assert ALL_LAYOUT_IDS == ("construction", "arrangement", "control", "oarsmen", "quad", "minimal_studio")
    default_landing = manifest["workspace_modes"]["classic_modes"]["default_landing"]
    assert default_landing == DEFAULT_CLASSIC_WORKSPACE == "construction"

    classic_manifest = manifest["workspace_modes"]["classic_modes"]["layouts"]
    for cid in CLASSIC_LAYOUT_IDS:
        layout = registry.get_layout(cid)
        assert layout is not None
        assert layout.ui_mode == UiMode.CLASSIC
        assert layout.title == classic_manifest[cid]["title"]
        assert layout.shortcut == classic_manifest[cid]["shortcut"]
        assert list(layout.recommended_panels) == classic_manifest[cid]["recommended_panels"]
        assert len(layout.splits) == len(classic_manifest[cid]["splits"])
        assert len(layout.quad_tabs) == len(classic_manifest[cid]["quad_tabs"])

    # Oarsmen >= 92% stage ratio, Quad tabs, and v2 companion `ai_chat` tabs
    assert WORKSPACE_LAYOUT_SPECS["oarsmen"].primary_stage_ratio >= 0.92
    assert len(WORKSPACE_LAYOUT_SPECS["quad"].quad_tabs) == 3
    assert any(
        t.panel == "ai_chat" and t.tab_with == "scene3d_properties"
        for t in WORKSPACE_LAYOUT_SPECS["construction"].companion_tabs
    )
    assert any(
        t.panel == "ai_chat" and t.tab_with == "scene3d_properties"
        for t in WORKSPACE_LAYOUT_SPECS["quad"].companion_tabs
    )

    # Minimal Studio exact overrides
    minimal_manifest = manifest["workspace_modes"]["minimal_mode"]
    minimal_layout = registry.get_layout(MINIMAL_WORKSPACE_ID)
    assert minimal_layout is not None
    assert minimal_layout.ui_mode == UiMode.MINIMAL
    assert dict(minimal_layout.pane_title_overrides) == MINIMAL_TITLE_OVERRIDES
    assert minimal_manifest["pane_title_overrides"] == MINIMAL_TITLE_OVERRIDES
    assert MINIMAL_TITLE_OVERRIDES == {
        "programmer": "统一效果创作台",
        "dispatch": "效果存储台",
        "timeline": "极简时间线",
    }
    assert PANEL_SPECS_BY_ID["programmer"].display_title(UiMode.MINIMAL) == "统一效果创作台"
    assert PANEL_SPECS_BY_ID["dispatch"].display_title(UiMode.MINIMAL) == "效果存储台"
    assert PANEL_SPECS_BY_ID["timeline"].display_title(UiMode.MINIMAL) == "极简时间线"
    assert PANEL_SPECS_BY_ID["programmer"].display_title(UiMode.CLASSIC) == "编程器"


# =============================================================================
# 4. All 41 Keyboard Shortcuts (Pure Unit)
# =============================================================================


@pytest.mark.unit
def test_all_41_shortcuts_match_golden_manifest() -> None:
    manifest = _load_parity_manifest()
    expected = manifest["menus_toolbars_shortcuts_dialogs"]["shortcuts"]
    assert manifest["menus_toolbars_shortcuts_dialogs"]["shortcuts_count"] == 41
    assert len(SHORTCUT_SPECS) == 41

    actual_triples = [(s.category, s.action, s.shortcut) for s in SHORTCUT_SPECS]
    expected_triples = [(item["category"], item["action"], item["shortcut"]) for item in expected]
    assert actual_triples == expected_triples

    grouped = shortcuts_by_category()
    assert sum(len(v) for v in grouped.values()) == 41

    toggle_spec = next(s for s in SHORTCUT_SPECS if s.action_id == "workspace.toggle_ui_mode")
    assert resolve_shortcut_sequence(toggle_spec, None) == "Ctrl+Shift+M"
    assert resolve_shortcut_sequence(toggle_spec, {"toggle_ui_mode": "Ctrl+Alt+M"}) == "Ctrl+Alt+M"


# =============================================================================
# 5. Motion Physics, Sound Default Muted, Offline Help & CLI Hygiene (Pure Unit)
# =============================================================================


@pytest.mark.unit
def test_second_order_dynamics_and_playback_safe_motion() -> None:
    spring = SecondOrderDynamics(3.2, 0.88, 0.15, initial=0.0)
    assert spring.params == (3.2, 0.88, 0.15)
    settled = False
    for _ in range(240):
        _y, _yd, settled = spring.step(100.0, 1.0 / 120.0)
        if settled:
            break
    assert settled
    assert spring.y == pytest.approx(100.0, abs=0.01)

    # Control reveal exact stagger: 160 + order*25 start, 90ms cubic ease-out
    assert compute_control_reveal_progress(160.0, 0) == 0.0
    assert compute_control_reveal_progress(250.0, 0) == 1.0
    assert compute_control_reveal_progress(185.0, 1) == 0.0
    assert 0.0 < compute_control_reveal_progress(230.0, 1) < 1.0
    assert compute_control_reveal_progress(275.0, 1) == 1.0

    # UI motion is NEVER killed by playback busy flag!
    set_reduced_motion(False)
    set_playback_busy("timeline", True)
    try:
        assert is_playback_busy() is True
        assert should_freeze_ui_motion() is False
        set_reduced_motion(True)
        assert should_freeze_ui_motion() is True
    finally:
        set_playback_busy("timeline", False)
        set_reduced_motion(None)


@pytest.mark.unit
def test_sound_muted_by_default_and_offline_help_assets_exist() -> None:
    player = UiSoundPlayer()
    assert player.is_muted is True
    assert player.enabled is False
    assert player.play_mode_switch() is False
    sound_path = resolve_ui_sound_path()
    assert sound_path is not None
    assert sound_path.is_file()

    manual = resolve_user_manual_path()
    assert manual is not None
    assert manual.is_file()
    assert HelpViewer().manual_path() == manual

    tutorial_vm = TutorialViewModel()
    entries = tutorial_vm.list_entries()
    assert len(entries) >= 7
    assert entries[0].doc_id == "user_manual"
    assert entries[0].path == manual
    builtin_guides = [e for e in entries if e.doc_id.startswith("guide:")]
    assert len(builtin_guides) >= 6
    assert all(bool(e.html_content) and "syncronorm" not in e.html_content.lower() for e in builtin_guides)
    filtered = tutorial_vm.list_entries("安全联锁")
    assert any(e.doc_id == "guide:network_safety" for e in filtered)


@pytest.mark.unit
def test_cli_arg_parsing_and_static_hygiene() -> None:
    opts = parse_args(["--ui-mode", "minimal", "--project", "demo.dmxt", "--check-boot"])
    assert opts.ui_mode == UiMode.MINIMAL
    assert opts.project == "demo.dmxt"
    assert opts.check_boot is True
    assert opts.fountain3d is False
    assert opts.mcp is False

    opts_3d = parse_args(["--fountain3d", "--dpi-percent", "150"])
    assert opts_3d.fountain3d is True
    assert opts_3d.dpi_percent == 150.0

    opts_mcp = parse_args(["--mcp"])
    assert opts_mcp.mcp is True

    opts_layout = parse_args(["--check-boot", "--layout", "arrangement"])
    assert opts_layout.workspace == "arrangement"
    assert opts_layout.ui_mode == UiMode.CLASSIC

    opts_minimal = parse_args(["--check-boot", "--layout", "minimal_studio"])
    assert opts_minimal.workspace == "minimal_studio"
    assert opts_minimal.ui_mode == UiMode.MINIMAL

    # Static AST hygiene across all owned production files
    owned_paths: list[Path] = [
        REPO_ROOT / "main.py",
        REPO_ROOT / "src" / "wubaiji" / "app.py",
        REPO_ROOT / "src" / "wubaiji" / "ui" / "qt_bridge.py",
        *sorted((REPO_ROOT / "src" / "wubaiji" / "ui" / "theme").glob("*.py")),
        *sorted((REPO_ROOT / "src" / "wubaiji" / "ui" / "shell").glob("*.py")),
    ]
    forbidden_roots = {"PyQt6", "PyQt6Ads", "sip", "tools"}
    forbidden_symbols = {
        "QtWebEngineWidgets",
        "QtWebEngineCore",
        "QGraphicsView",
        "_route_order_dock",
        "command_arrange",
    }
    for file_path in owned_paths:
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    assert top not in forbidden_roots, f"Forbidden import {alias.name!r} in {file_path}"
                    assert alias.name not in forbidden_symbols, f"Forbidden import {alias.name!r} in {file_path}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                top = mod.split(".", 1)[0]
                assert top not in forbidden_roots, f"Forbidden import-from {mod!r} in {file_path}"
                for alias in node.names:
                    assert alias.name not in forbidden_symbols, f"Forbidden symbol {alias.name!r} in {file_path}"
            elif isinstance(node, ast.Name):
                assert node.id not in forbidden_symbols, f"Forbidden name {node.id!r} in {file_path}"
            elif isinstance(node, ast.Attribute):
                assert node.attr not in forbidden_symbols, f"Forbidden attr {node.attr!r} in {file_path}"


# =============================================================================
# 6. Opt-In GUI Smoke Verification (`pytest -m gui`)
# =============================================================================


@pytest.mark.gui
def test_main_window_boots_switches_all_6_layouts_and_tears_down_cleanly(gui: Any, tmp_path: Path) -> None:
    from wubaiji.infrastructure.config.settings import AppSettingsStore
    from wubaiji.ui.shell.main_window import MainWindow

    ctx = ShellFallbackContext(settings=AppSettingsStore(path=tmp_path / "settings.json"))
    win = MainWindow(ctx)
    try:
        # Default landing is `construction` in Classic mode
        assert win.dock_host.active_layout_id == "construction"
        assert win.dock_host.ui_mode == UiMode.CLASSIC
        assert win.sound_player.is_muted is True
        assert len(win.shortcut_manager.bound_action_ids()) == 41

        # Cycle across all 5 Classic layouts
        for layout_id in CLASSIC_LAYOUT_IDS:
            win.activate_classic_workspace(layout_id, animate=False)
            assert win.dock_host.active_layout_id == layout_id
            assert win.dock_host.ui_mode == UiMode.CLASSIC

        # Switch to Minimal Studio and verify exact title overrides
        win.switch_ui_mode(UiMode.MINIMAL, animate=False)
        assert win.dock_host.active_layout_id == MINIMAL_WORKSPACE_ID
        assert win.dock_host.ui_mode == UiMode.MINIMAL
        prog_dock = win.dock_host.panel_dock("programmer")
        disp_dock = win.dock_host.panel_dock("dispatch")
        tl_dock = win.dock_host.panel_dock("timeline")
        assert prog_dock is not None
        assert disp_dock is not None
        assert tl_dock is not None
        assert prog_dock.windowTitle() == "统一效果创作台"
        assert disp_dock.windowTitle() == "效果存储台"
        assert tl_dock.windowTitle() == "极简时间线"

        # Switch back to Classic and verify title restoration
        win.switch_ui_mode(UiMode.CLASSIC, animate=False)
        assert win.dock_host.ui_mode == UiMode.CLASSIC
        assert prog_dock.windowTitle() == "编程器"

        # Verify single visible top bar (`Main_Work_Areas`), hidden opt-in panel bar, and 9 v2 menus
        assert win.workspace_bar.objectName() == "Main_Work_Areas"
        assert win.panel_bar.isVisible() is False
        menu_titles = [act.text() for act in win.menuBar().actions()]
        assert menu_titles[0] == "设置(&S)"
        assert "面板(&P)" in menu_titles
        assert len(menu_titles) == 9

        # Verify DX12 viewport uses commercial v2 3-pill switcher (zero debug labels)
        assert win.dx12_viewport is not None
        from PySide6.QtWidgets import QLabel, QPushButton

        debug_labels = [
            lbl.text()
            for lbl in win.dx12_viewport.findChildren(QLabel)
            if "DX12 Offline" in lbl.text() or "DX12 Live" in lbl.text()
        ]
        assert not debug_labels
        mode_btn_texts = {btn.text() for btn in win.dx12_viewport.findChildren(QPushButton)}
        assert {"3A 幻想", "2D 平面", "原神卡通"}.issubset(mode_btn_texts)
        win.dx12_viewport.set_visual_mode(Visual3DMode.ANIME_GENSHIN, soft_kuwahara=True)
        assert ctx.render3d.visual_mode == Visual3DMode.ANIME_GENSHIN
        assert ctx.render3d.soft_kuwahara is True

        # Verify shared PanZoomCanvasWidget & common_chrome primitives
        from wubaiji.ui.widgets.canvas_base import PanZoomCanvasWidget
        from wubaiji.ui.widgets.common_chrome import BadgeLabel, EmptyStateBanner, SearchFilterBar

        canvas = PanZoomCanvasWidget(bed_style="topview")
        canvas.resize(320, 240)
        assert canvas.cursor_screen_pos.x() == 0.0
        wx, wy = canvas.screen_to_world(160.0, 120.0)
        assert (wx, wy) == pytest.approx((0.0, 0.0), abs=1e-5)
        search = SearchFilterBar("搜索测试…", show_count_badge=True)
        search.set_count(7)
        assert search.count_badge.text() == "7"
        banner = EmptyStateBanner("空状态", "提示", action_text="新建")
        badge = BadgeLabel("OK", variant="success")
        assert badge.variant == "success"
        for w in (canvas, search, banner, badge):
            w.deleteLater()

        # Verify Blackout toggle updates mixer interlock state
        win.status_bar_widget.blackout_toggle_requested.emit()
        assert ctx.mixer.interlock_state == InterlockState.BLACKOUT
        gui.processEvents()
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        gui.processEvents()
