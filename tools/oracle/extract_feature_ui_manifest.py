"""Extract the complete Golden Twin Feature & Frontend Detail Parity Manifest.

Runs strictly READ-ONLY against `01-源码-worktree` using the frozen reference
Python 3.13 environment and emits `golden_baselines/feature_ui_parity_manifest.json`.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import inspect
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(os.environ.get("WUBAIJI_ORACLE_ROOT") or Path(__file__).resolve().parents[3])
REF_ROOT = WORKSPACE_ROOT / "01-源码-worktree"
FROZEN_EXE = REF_ROOT / "dist" / "雾白纪ULTRA_v2_0_0_plain" / "雾白纪ULTRA" / "雾白纪ULTRA.exe"
CLEAN_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_PATH = CLEAN_ROOT / "golden_baselines" / "feature_ui_parity_manifest.json"


def _json_safe(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (set, frozenset)):
        return sorted((_json_safe(v) for v in obj), key=str)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return _json_safe(dataclasses.asdict(obj))
    return repr(obj)


def _git_head(repo: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return out.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"


def _scan_live_dialogs(src_ui: Path) -> list[dict[str, Any]]:
    """AST-scan all QDialog subclasses in live src/ui (excluding retired lab/ and legacy panels)."""
    retired_dirs = {"lab", "__pycache__"}
    retired_files = {"matrix_pattern_panel.py"}
    dialogs: list[dict[str, Any]] = []
    for py_file in sorted(src_ui.rglob("*.py")):
        rel = py_file.relative_to(src_ui)
        if any(part in retired_dirs for part in rel.parts) or py_file.name in retired_files:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            base_names = []
            for b in node.bases:
                if isinstance(b, ast.Name):
                    base_names.append(b.id)
                elif isinstance(b, ast.Attribute):
                    base_names.append(b.attr)
            if any("Dialog" in bn for bn in base_names):
                doc = ast.get_docstring(node) or ""
                dialogs.append(
                    {
                        "class_name": node.name,
                        "bases": base_names,
                        "module": "src/ui/" + rel.as_posix(),
                        "line": node.lineno,
                        "summary": doc.splitlines()[0].strip() if doc else "",
                    }
                )
    return dialogs


def _extract_menus_from_ast(src_ui: Path) -> list[dict[str, Any]]:
    """Extract top-level menus & actions from main_window_chrome.py."""
    chrome = src_ui / "main_window_chrome.py"
    tree = ast.parse(chrome.read_text(encoding="utf-8"))
    menus: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "addMenu" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    menus.append({"title": arg0.value, "line": node.lineno})
            elif isinstance(node.func, ast.Name) and node.func.id == "_add_menu_action" and len(node.args) >= 3:
                label = node.args[2].value if isinstance(node.args[2], ast.Constant) else ""
                kw = {k.arg: ast.unparse(k.value) for k in node.keywords if k.arg}
                actions.append(
                    {
                        "label": label,
                        "icon_key": kw.get("icon_key", "").strip("'\""),
                        "shortcut_expr": kw.get("shortcut", ""),
                        "slot_expr": kw.get("slot", ""),
                        "line": node.lineno,
                    }
                )
    return {"menus": sorted(menus, key=lambda m: m["line"]), "actions": sorted(actions, key=lambda a: a["line"])}


def _extract_panel_toolbar_buttons(src_ui: Path) -> list[dict[str, Any]]:
    """Extract toolbar buttons from main_panel_toolbar.py."""
    path = src_ui / "main_panel_toolbar.py"
    if not path.exists():
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    buttons: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("_mk_toggle", "_mk_action", "_make_btn", "_add_dock_btn", "_add_btn", "addAction")
        ):
            args = [ast.unparse(a) for a in node.args[:4]]
            kw = {k.arg: ast.unparse(k.value) for k in node.keywords if k.arg}
            buttons.append({"call": node.func.attr, "args": args, "kwargs": kw, "line": node.lineno})
    return sorted(buttons, key=lambda b: b["line"])


def build_manifest() -> dict[str, Any]:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if str(REF_ROOT) not in sys.path:
        sys.path.insert(0, str(REF_ROOT))

    # ── 1. Workspace Modes & Panels ──────────────────────────────────────
    from src.ui import (
        engine3d_workspace_modes as wm,
    )
    from src.ui import (
        main_window_shortcuts as mws,
    )
    from src.ui import (
        qascade_theme as qt_theme,
    )
    from src.ui import (
        rhine_motion_tokens as rmt,
    )
    from src.ui import (
        rhine_theme_tokens as rtt,
    )
    from src.ui import (
        shortcuts_dialog as sd,
    )
    from src.ui import (
        workbench_dock_panels as wdp,
    )
    from src.ui import (
        workbench_docking as wd,
    )
    from src.ui import (
        workbench_mode_layout as wml,
    )
    from src.ui.minimal_mode import (
        main_mode as mm,
    )
    from src.ui.minimal_mode import (
        mode_transition as mt,
    )
    from src.ui.minimal_mode import (
        mode_transition_paint as mtp,
    )
    from src.ui.minimal_mode import (
        scene_vault as sv,
    )
    from src.ui.minimal_mode import (
        timeline_gestures as tg,
    )
    from src.ui.minimal_mode import (
        timeline_wheel as tw,
    )

    jump_dock_shortcut_by_key: dict[str, str] = {}
    for idx, dock_attr in enumerate(mws._JUMP_DOCKS):
        key = wdp.KEY_BY_DOCK_ATTR.get(dock_attr)
        if key:
            jump_dock_shortcut_by_key[key] = f"Ctrl+{idx + 1}"

    group_by_key: dict[str, str] = {}
    for grp_title, keys in wdp.PANEL_CATALOG:
        for k in keys:
            group_by_key[k] = grp_title

    aux_area_names = {
        "programme": "Left",
        "patch": "Left",
        "fixture_groups": "Left",
        "programmer": "Right",
        "network": "Right",
        "monitor": "Right",
        "dispatch": "Right",
        "effects": "Bottom",
        "matrix": "Bottom",
        "clip_studio": "Bottom",
        "scene3d_view": "Center",
        "timeline": "Bottom",
        "topview": "Bottom",
        "processor": "Bottom",
        "scene3d_objects": "Right",
        "scene3d_library": "Bottom",
        "scene3d_properties": "Right",
        "viewer": "Center",
        "oarsmen_stage": "Center",
        "modifier_studio": "Right",
        "route_animator": "Right",
        "audio_mod_draw": "Right",
        "audio_mod_editor": "Right",
        "joystick": "Right",
        "ai_chat": "Right",
        "tutorial": "Right",
    }

    panels_inventory: list[dict[str, Any]] = []
    for key, (title, icon_name) in wd._PANE_SPECS.items():
        panels_inventory.append(
            {
                "panel_id": key,
                "object_name": f"workspace_{key}",
                "title": title,
                "minimal_mode_title": mm._MINIMAL_TITLES.get(key),
                "icon_name": icon_name,
                "catalog_group": group_by_key.get(key, "独立视口" if key == "viewer" else "未分组"),
                "in_panel_catalog": key in wdp.ALL_PANEL_KEYS,
                "default_dock_zone": aux_area_names.get(key, "Bottom"),
                "closable": key not in ("timeline", "viewer"),
                "scrollable_min_width": wd._SCROLLABLE_EDITORS.get(key),
                "is_extra_dock": key in wdp.EXTRA_DOCK_SPECS,
                "legacy_dock_attr": wdp.DOCK_ATTR_BY_KEY.get(key),
                "shortcut": jump_dock_shortcut_by_key.get(key),
                "preferred_neighbors": list(wdp._PREFERRED_NEIGHBORS.get(key, ())),
            }
        )

    workspace_modes = {
        "ui_mode_persistence": {
            "settings_org": "Qascade",
            "settings_app": "MainWindow",
            "mode_key": mm._MODE_KEY,
            "classic_area_key": "classic_work_area",
            "active_work_area_key": wm._ACTIVE,
            "toggle_shortcut": "Ctrl+Shift+M",
            "toggle_button_object_name": "main_ui_mode",
            "toggle_button_text": "传统模式 ⇄ 极简模式",
            "transition_sound_default": False,
        },
        "classic_modes": {
            "default_landing": "construction",
            "layouts": {
                area_key: {
                    "id": area_key,
                    "title": wm._AREA_TITLES.get(area_key, area_key),
                    "shortcut": {
                        "construction": "Ctrl+Shift+1",
                        "arrangement": "Ctrl+Shift+2",
                        "control": "Ctrl+Shift+3",
                        "quad": "Ctrl+Shift+4",
                    }.get(area_key),
                    "in_top_bar": area_key in dict(wm._AREAS),
                    "recommended_panels": list(wm._RECOMMENDED.get(area_key, ())),
                    "splits": [{"panel": p, "anchor": a, "side": s} for p, a, s in wm._SPLITS.get(area_key, ())],
                    "quad_tabs": [{"panel": p, "tab_with": t} for p, t in wm._QUAD_TABS] if area_key == "quad" else [],
                }
                for area_key in ("construction", "arrangement", "control", "oarsmen", "quad")
            },
            "pane_switcher_maximize_shortcut": "Alt+`",
        },
        "minimal_mode": {
            "id": "minimal_studio",
            "title": "极简模式 (Minimal Studio)",
            "open_panels": sorted(wml._OPEN_PANELS["minimal_studio"]),
            "recommended_panels": list(wm._RECOMMENDED["minimal_studio"]),
            "splits": [{"panel": p, "anchor": a, "side": s} for p, a, s in wm._SPLITS["minimal_studio"]],
            "shared_default_splits": [{"panel": p, "anchor": a, "side": s} for p, a, s in wml._SPLITS],
            "alternate_stage_tabs": list(wml._ALTERNATE_STAGE_TABS),
            "pane_title_overrides": dict(mm._MINIMAL_TITLES),
            "surfaces": {
                "unified_studio": {
                    "splitter_object_name": "studioProgrammerSplit",
                    "initial_split_sizes": [220, 300],
                    "stretch_factors": [2, 3],
                    "shares_programmer_widget": True,
                },
                "scene_vault": {
                    "mime_type": sv.SCENE_MIME,
                    "settings_prefix": sv._SETTINGS,
                    "defaults": dataclasses.asdict(sv.ScenePlacement()),
                    "hold_modes": [{"label": lbl, "id": val} for lbl, val in sv._HOLD_MODES],
                    "click_vs_drag_threshold_px": 6.0,
                    "flash_release_ms": 70,
                    "drag_ghost_size_px": [156, 33],
                },
                "minimal_timeline": {
                    "placeholder_label": "制作效果",
                    "min_placeholder_duration_s": 0.024,
                    "pen_draw_requires": "ToolMode.PEN or Alt+LMB",
                    "parameter_lanes": "BEYOND-style expandable Bezier/ARM parameter lanes",
                    "post_capsule_actions": ["menu", "toggle", "compile", "remove"],
                },
            },
        },
    }

    # ── 2. Theme, Fonts, FLIP Liquid Glass & 8-Sector Radial Menu ────────
    from src.ui import brand_font

    theme_tokens = {
        "rhine_accents": {
            "RHINE_RUNNING": qt_theme.RHINE_RUNNING,
            "RHINE_ARCHIVE": qt_theme.RHINE_ARCHIVE,
            "RHINE_SITE": qt_theme.RHINE_SITE,
            "RHINE_PALETTE": dict(rtt.RHINE_PALETTE),
            "RHINE_CHAMFER_PX": rmt.RHINE_CHAMFER,
            "RHINE_ENTRY_MS": rmt.RHINE_ENTRY_MS,
            "ACCENT_RAIL_WIDTH_PX": rtt.ACCENT_RAIL_WIDTH_PX,
        },
        "spacing_and_radii": {
            "SPACE_1": rtt.SPACE_1,
            "SPACE_2": rtt.SPACE_2,
            "SPACE_3": rtt.SPACE_3,
            "SPACE_4": rtt.SPACE_4,
            "SPACE_6": rtt.SPACE_6,
            "RADIUS_SM": rtt.RADIUS_SM,
            "RADIUS_MD": rtt.RADIUS_MD,
            "RADIUS_LG": rtt.RADIUS_LG,
            "GLASS_RADIUS": qt_theme.GLASS_RADIUS,
            "PILL_RADIUS": qt_theme.PILL_RADIUS,
            "ELEVATION_LEVELS": _json_safe(rtt.ELEVATION_LEVELS),
        },
        "warm_ivory_and_glass": {
            "BRAND_ORANGE": qt_theme.BRAND_ORANGE,
            "BRAND_ORANGE_INK": qt_theme.BRAND_ORANGE_INK,
            "BRAND_ORANGE_TEXT": qt_theme.BRAND_ORANGE_TEXT,
            "BRAND_ORANGE_SELECTED": qt_theme.BRAND_ORANGE_SELECTED,
            "STATUS_SUCCESS_INK": qt_theme.STATUS_SUCCESS_INK,
            "STATUS_WARNING_INK": qt_theme.STATUS_WARNING_INK,
            "EDITOR_IVORY": dict(qt_theme.EDITOR_IVORY),
            "GLASS_TOKENS": dict(qt_theme.GLASS_TOKENS),
        },
        "blender_dark_canvas_tokens": {
            name: getattr(qt_theme, name)
            for name in (
                "BG_ROOT",
                "BG_DEEP",
                "BG_EFFECT_DIM",
                "BG_EDITOR",
                "BG_VIEWPORT",
                "BG_PANEL",
                "BG_PANEL_SUB",
                "BG_INPUT",
                "BG_INPUT_EDIT",
                "BG_BOX",
                "BG_BUTTON",
                "BG_BUTTON_HOVER",
                "SELECT_BLUE",
                "SELECT_BLUE_HOVER",
                "SELECT_BLUE_PRESSED",
                "SLIDER_BLUE_HOVER",
                "FOCUS_BLUE",
                "ACTIVE_ORANGE",
                "SELECT_ORANGE",
                "WARN_ORANGE",
                "ERROR_RED",
                "SUCCESS_GREEN",
                "INFO_BLUE",
                "TEXT_PRIMARY",
                "TEXT_SECONDARY",
                "TEXT_TERTIARY",
                "TEXT_DISABLED",
                "TEXT_SELECTED_FG",
                "BORDER_NORMAL",
                "POPUP_BORDER",
                "SEP_LINE",
                "SEP_LINE_DARK",
                "SEP_LINE_FAINT",
                "BRIGHT_SUCCESS",
                "BRIGHT_WARN",
                "BRIGHT_ERROR",
                "BRIGHT_INFO",
                "KEYFRAME_GOLD",
                "ANIM_GREEN",
                "SCROLLBAR_HANDLE",
            )
            if hasattr(qt_theme, name)
        },
        "fonts": {
            "BRAND_FAMILIES": list(brand_font.BRAND_FAMILIES),
            "UI_FONT_FAMILIES": list(brand_font.UI_FONT_FAMILIES),
            "MONO_FONT_FAMILIES": list(brand_font.MONO_FONT_FAMILIES),
            "DISPLAY_FONT_FAMILIES": list(qt_theme.DISPLAY_FONT_FAMILIES),
            "FONT_MAIN": qt_theme.FONT_MAIN,
        },
        "flip_liquid_glass_transition": {
            "full_transition_ms": mtp.FULL_TRANSITION_MS,
            "reduced_motion_ms": mt._REDUCED_MS,
            "busy_frame_budget_ms": mt._BUSY_FRAME_MS,
            "heroes": list(mt._HEROES),
            "hero_spring_second_order": {"f": 3.2, "z": 0.88, "r": 0.15},
            "caustic_wash_ms": 110.0,
            "target_reticle_window_ms": [40, 220],
            "leave_fade_ms": 110,
            "arrive_fade_start_ms": 160,
            "arrive_fade_duration_ms": 90,
            "control_reveal_stagger_ms": 25,
            "control_reveal_y_offset_px": 10.0,
            "dx12_zero_black_frame_overlay": (
                "Separate transparent frameless Tool QOpenGLWidget overlay keeps live DX12 HWND untouched"
            ),
        },
        "radial_menu_8_sector": {
            "object_name_primary": "minimalTimelineWheel",
            "object_name_direction": "minimalTimelineDirectionWheel",
            "diameter_px": tw._DIAMETER,
            "cushion_px": tw._CUSHION,
            "tile_orbit_px": tw._TILE_ORBIT,
            "tile_size_px": [tw._TILE_WIDTH, tw._TILE_HEIGHT],
            "dead_zone_px": tg._DEAD_ZONE,
            "press_hold_open_ms": 120,
            "edge_center_adopt_ms": 110,
            "direction_subring_trigger_radius_px": 70,
            "spring_second_order": {"rate": 26.0, "zeta": 0.92, "initial": 0.91, "target": 1.0},
            "angles_deg": list(tg._ANGLE),
            "primary_sectors": [
                {"angle_deg": ang, "action_id": aid, "label": lbl, "icon": tw._ACTIONS[aid]}
                for ang, (aid, lbl) in zip(
                    tg._ANGLE,
                    (
                        ("post", "AI 后处理"),
                        ("direction", "过渡方向"),
                        ("groups", "分组与翼块"),
                        ("rate", "调速"),
                        ("tracking", "灯跟踪"),
                        ("lanes", "参数动画"),
                        ("studio", "制作效果"),
                        ("edit", "剪辑常用"),
                    ),
                    strict=True,
                )
            ],
            "direction_subring_sectors": [
                {"angle_deg": ang, "direction_id": did, "label": lbl, "icon": tw._DIRECTIONS[did]}
                for ang, (lbl, did) in zip(tg._ANGLE, tg._DIRECTIONS, strict=True)
            ],
            "group_count_choices": list(tg._GROUP_COUNTS),
            "rate_choices": [0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0],
        },
        "dpi_targets_percent": [100, 150, 200],
        "motion_fps_target_hz": 120,
        "ui_sound_muted_by_default": True,
    }

    # ── 3. Effect Presets (all 34 modules + 1,060 live presets) ──────────
    from src.ui import effect_engine

    eng = effect_engine.get_engine()
    preset_modules = sorted(
        (
            {
                "module": p.stem,
                "path": p.relative_to(REF_ROOT).as_posix(),
                "bytes": p.stat().st_size,
            }
            for p in (REF_ROOT / "src" / "ui").glob("effect_presets_*.py")
        ),
        key=lambda item: item["module"],
    )

    live_presets = []
    category_counts: dict[str, int] = {}
    for p in sorted(eng.all_presets(), key=lambda x: x.id):
        category_counts[p.category] = category_counts.get(p.category, 0) + 1
        live_presets.append(
            {
                "id": p.id,
                "name": p.name,
                "category": p.category,
                "target_channels": list(getattr(p, "target_channels", []) or []),
                "param_keys": [ps.key for ps in (getattr(p, "params", []) or []) if hasattr(ps, "key")],
                "icon": getattr(p, "icon", ""),
                "tags": list(getattr(p, "tags", []) or []),
            }
        )
    retired_preset_ids = sorted(str(k) for k in (getattr(eng, "_retired_presets", {}) or {}))

    effect_presets_section = {
        "preset_modules_count": len(preset_modules),
        "preset_modules": preset_modules,
        "live_preset_count": len(live_presets),
        "retired_preset_count": len(retired_preset_ids),
        "category_order": list(getattr(effect_engine, "CATEGORY_ORDER", [])),
        "category_counts": category_counts,
        "directions": list(getattr(effect_engine, "EFFECT_DIRECTIONS", [])),
        "spatial_scopes": _json_safe(getattr(effect_engine, "EFFECT_SPATIAL_SCOPES", [])),
        "application_scopes": _json_safe(getattr(effect_engine, "EFFECT_APPLICATION_SCOPES", [])),
        "sort_modes": _json_safe(getattr(effect_engine, "SORT_MODES", [])),
        "wave_funcs": sorted(getattr(effect_engine, "WAVE_FUNCS", {}).keys()),
        "builtin_patterns": sorted(getattr(effect_engine, "BUILTIN_PATTERNS", {}).keys()),
        "live_presets": live_presets,
        "retired_preset_ids": retired_preset_ids,
    }

    # ── 4. Matrix Slide & Pixel Effects ──────────────────────────────────
    from src.ui.matrix_slideshow import matrix_pixel_engine as mpe
    from src.ui.matrix_slideshow import matrix_slide_engine as mse

    pixel_modes = sorted(
        (
            {"const": attr, "id": getattr(mpe, attr), "is_audio": attr.startswith("MODE_AUDIO_")}
            for attr in dir(mpe)
            if attr.startswith("MODE_") and isinstance(getattr(mpe, attr), str)
        ),
        key=lambda x: x["id"],
    )
    slide_families = {}
    for fam in (
        "BUILTIN_PRESETS",
        "EXTENDED_PPT_PRESETS",
        "SPACE_PPT_PRESETS",
        "SYMMETRIC_SPACE_PRESETS",
        "PARTICLE_PPT_PRESETS",
        "ASYMMETRIC_PPT_PRESETS",
        "LATTICE_MORPH_PRESETS",
        "RHYTHM_SEQUENCE_PRESETS",
        "SHAPE_SEQUENCE_PRESETS",
    ):
        val = getattr(mse, fam, {})
        slide_families[fam] = sorted(val.keys()) if isinstance(val, dict) else _json_safe(val)

    matrix_section = {
        "slide_all_preset_names": sorted(getattr(mse, "ALL_PRESET_NAMES", [])),
        "slide_preset_families": slide_families,
        "slide_play_modes": _json_safe(getattr(mse, "PLAY_MODES", [])),
        "slide_transition_modes": _json_safe(getattr(mse, "TRANS_MODES", [])),
        "slide_supported_channel_types": _json_safe(getattr(mse, "SUPPORTED_CH_TYPES", [])),
        "pixel_mode_count": len(pixel_modes),
        "pixel_modes": pixel_modes,
    }

    # ── 5. Track Linker, SelfMap & Modifier Studio ───────────────────────
    from src.processing import self_map_engine as sme
    from src.processing import track_linker_engine as tle
    from src.ui.modifier_studio import models as mod_models

    linker_fields = [f.name for f in dataclasses.fields(tle.LinkRule)] if dataclasses.is_dataclass(tle.LinkRule) else []
    selfmap_fields = (
        [f.name for f in dataclasses.fields(sme.SelfMapRule)] if dataclasses.is_dataclass(sme.SelfMapRule) else []
    )
    track_linker_section = {
        "link_rule_fields": linker_fields,
        "builtin_link_presets": _json_safe(getattr(tle, "BUILTIN_LINK_PRESETS", [])),
        "dst_group_channels": _json_safe(getattr(tle, "DST_GROUP_CHANNELS", {})),
        "motor_src_types": _json_safe(getattr(tle, "MOTOR_SRC_TYPES", [])),
        "self_map_rule_fields": selfmap_fields,
        "builtin_selfmap_presets": _json_safe(getattr(sme, "BUILTIN_SELFMAP_PRESETS", [])),
        "modifier_studio_domains": [{"id": d_id, "label": lbl} for d_id, lbl in mod_models.DOMAINS],
        "modifier_studio_catalog": [{"kind": k, "title": t, "domain": d} for k, t, d in mod_models.MODIFIER_CATALOG],
    }

    # ── 6. Spatial Motion (Boat Oarsmen) & Route Animator ────────────────
    from src.engine import spatial_motion as sm
    from src.engine.route_animator import easing as ra_easing

    spatial_section = {
        "panel_id": sm.PANEL_ID,
        "formation_generators": [
            name.removeprefix("generate_") for name in sorted(dir(sm)) if name.startswith("generate_")
        ]
        + ["svg_path", "text_outline"],
        "inversion_modes": [m.value for m in sm.InversionMode],
        "quality_presets": {
            k.value if isinstance(k, Enum) else str(k): _json_safe(v) for k, v in sm.QUALITY_DYNAMICS_PARAMS.items()
        },
        "transition_styles": [m.value for m in sm.TransitionStyle],
        "route_animator_easings": sorted(
            a for a in dir(ra_easing) if not a.startswith("_") and (a.isupper() or callable(getattr(ra_easing, a)))
        ),
    }

    # ── 7. Import / Export Formats ───────────────────────────────────────
    import_export_formats = {
        "import": [
            {
                "id": "dmxt",
                "extensions": [".dmxt"],
                "versions": ["v1", "v2", "v3"],
                "module": "src/core/project_manager.py",
                "notes": "Legacy NaN JSON, frames_blob, 33 sub-stores, 88 Clip fields",
            },
            {
                "id": "depence_project",
                "extensions": [".depence"],
                "module": "src/ui/import_depence.py",
                "notes": (
                    "ZipCrypto XML, SN3DGEOMETRY/resource.depack -> GLB v2, TSpline3D, "
                    "selection groups, Slot-1 offsets, per-object Mode resolution"
                ),
            },
            {
                "id": "depence_scene",
                "extensions": [".depence"],
                "module": "src/ui/depence_scene_extract.py",
                "notes": "3D meshes, water planes, lights, cameras",
            },
            {
                "id": "depence_sequences",
                "extensions": [".depence"],
                "module": "src/ui/import_depence_sequences.py",
                "notes": "Programme timeline sequences",
            },
            {
                "id": "depence_cfo",
                "extensions": [".cfo", ".depence"],
                "module": "src/ui/depence_fx_eval.py",
                "notes": "DEPENCE effect library",
            },
            {
                "id": "depence_oss",
                "extensions": [".oss", ".depence"],
                "module": "src/ui/import_depence_sequences.py",
                "notes": "DEPENCE recorded stream",
            },
            {
                "id": "depence_dfix",
                "extensions": [".dfix", ".depack"],
                "module": "src/ui/depence_key_resolver.py",
                "notes": "ZipCrypto + raw deflate (-15) single-TFixture device package",
            },
            {
                "id": "patch_csv",
                "extensions": [".csv"],
                "module": "src/ui/import_patch_csv.py",
                "notes": "DEPENCE R4 CSV patch table",
            },
            {
                "id": "mvr_gdtf",
                "extensions": [".mvr", ".gdtf"],
                "module": "src/core/mvr_gdtf.py",
                "notes": "MVR 1.6 & GDTF 1.2 hierarchical transforms & multi-break DMX",
            },
            {
                "id": "otio",
                "extensions": [".otio"],
                "module": "src/core/timeline_otio.py",
                "notes": "OpenTimelineIO native JSON codec (wubaiji.timeline namespace)",
            },
            {
                "id": "ddsf_skybrush",
                "extensions": [".ddsf", ".skyc"],
                "module": "src/core/skybrush_import.py",
                "notes": "Visual drone trajectories",
            },
            {
                "id": "qfpyro",
                "extensions": [".qfpyro.json"],
                "module": "src/core/qfpyro_format.py",
                "notes": "Read-only visual firework choreography (schemas/qfpyro.v1.schema.json)",
            },
            {
                "id": "ilda",
                "extensions": [".ilda", ".ild"],
                "module": "src/core/ilda_import.py",
                "notes": "ILDA laser frame import",
            },
            {
                "id": "audio",
                "extensions": [".wav", ".mp3", ".flac", ".ogg", ".m4a"],
                "module": "src/audio/",
                "notes": "Audio track import + beat_this / librosa MIR",
            },
            {
                "id": "point_layout_csv",
                "extensions": [".csv"],
                "module": "src/core/point_layout_csv.py",
                "notes": "2D/3D point layout CSV",
            },
        ],
        "export": [
            {
                "id": "dmxt",
                "extensions": [".dmxt"],
                "module": "src/core/project_manager.py",
                "notes": "Atomic save + backups + frames_blob",
            },
            {
                "id": "dmx_frames",
                "extensions": [".csv", ".json", ".bin"],
                "module": "src/engine/timeline_frame_export.py",
                "notes": "Export baked timeline DMX frame data",
            },
            {
                "id": "mvr_gdtf",
                "extensions": [".mvr", ".gdtf"],
                "module": "src/ui/export_mvr.py",
                "notes": "MVR 1.6 + proxy or manufacturer GDTF 1.2",
            },
            {
                "id": "otio",
                "extensions": [".otio"],
                "module": "src/core/timeline_otio.py",
                "notes": "OpenTimelineIO timeline export",
            },
            {
                "id": "offline_3d_video",
                "extensions": [".mp4", ".mov"],
                "module": "native/engine3d_dx12",
                "notes": (
                    "720p-4K, 24-120fps, H.264/H.265/ProRes 422 HQ, QSV/SW, "
                    "SDR Rec.709 & HDR10 PQ, deterministic stepping with XeSS-FG frozen"
                ),
            },
        ],
    }

    # ── 8. AI Modes & FastMCP Tools ──────────────────────────────────────
    from src.automation import harness_tool_profiles, local_ai_tool_catalog, mcp_tools

    class _McpCollector:
        def __init__(self) -> None:
            self.tools: list[dict[str, Any]] = []
            self.resources: list[dict[str, Any]] = []

        def tool(self, **kw: Any):
            def _deco(fn: Any) -> Any:
                sig = inspect.signature(fn)
                params = [
                    {
                        "name": name,
                        "required": p.default is inspect.Parameter.empty,
                        "default": None if p.default is inspect.Parameter.empty else _json_safe(p.default),
                    }
                    for name, p in sig.parameters.items()
                ]
                ann = kw.get("annotations")
                ann_dict = _json_safe(ann.model_dump()) if hasattr(ann, "model_dump") else _json_safe(ann)
                self.tools.append(
                    {
                        "name": kw.get("name") or fn.__name__,
                        "description": (kw.get("description") or (fn.__doc__ or "")).strip().splitlines()[0]
                        if (kw.get("description") or fn.__doc__)
                        else "",
                        "parameters": params,
                        "annotations": ann_dict,
                    }
                )
                return fn

            return _deco

        def resource(self, uri: str, **kw: Any):
            def _deco(fn: Any) -> Any:
                self.resources.append({"uri": uri, "handler": fn.__name__})
                return fn

            return _deco

    collector = _McpCollector()
    mcp_tools.register(collector, object())

    ai_section = {
        "local_llm_contract": {
            "externalized_weights": True,
            "home_resolution_order": [
                "WUBAIJI_AI_EFFECT_HOME",
                "%LOCALAPPDATA%/WubaijiUltra/ai-effect-lab.json",
                "legacy ai_effect_lab/",
            ],
            "locked_model": "Qwen3.6/Qwen4 35B-A3B UD-IQ4_XS (>=10B)",
            "runtime": "llama-server.exe (Vulkan + q8_0 KV + FlashAttn)",
            "verification": "SHA-256 manifest.json + provenance.json",
            "ai_modes": [
                {
                    "id": "selection_micro_sculpt",
                    "description": (
                        "<1.5s %llguidance grammar-constrained 100%-valid-schema in-place "
                        "selection micro-sculpt (Enter commits Undo / Esc reverts)"
                    ),
                },
                {
                    "id": "effect_program_v3",
                    "description": (
                        "Unified qascade.effect_program/v3 (3-5 macros, sandboxed AST covering Effect + Matrix + Route)"
                    ),
                },
                {
                    "id": "clip_post_program",
                    "description": (
                        "ClipPostProgram per-clip bounded sandboxed DMX post-processing AST "
                        "+ optional Modifier Studio signal_chain"
                    ),
                },
                {
                    "id": "beat_this_markers",
                    "description": "beat_this <5s magnetic beat & musical section markers",
                },
                {
                    "id": "fastmcp_v4_copilot",
                    "description": "FastMCP v4 typed tool surface gated by harness_policy + Undo checkpoints",
                },
            ],
        },
        "mcp_resources": collector.resources,
        "mcp_tool_count": len(collector.tools),
        "mcp_tools": collector.tools,
        "tool_profiles": {
            k: _json_safe(getattr(harness_tool_profiles, k)) for k in dir(harness_tool_profiles) if k.isupper()
        },
        "local_ai_catalog_constants": {
            k: _json_safe(getattr(local_ai_tool_catalog, k))
            for k in ("_CORE", "READ_ACTIONS", "PLAN_NAME", "DISCOVER")
            if hasattr(local_ai_tool_catalog, k)
        },
    }

    # ── 9. Core Domain & DMX Mixing Invariants ───────────────────────────
    from src.core import constants as core_const
    from src.core import immer_undo_store
    from src.core import models as core_models
    from src.engine.safety_interlock import InterlockState

    clip_fields = [f.name for f in dataclasses.fields(core_models.Clip)]
    substore_keys = list(getattr(immer_undo_store, "_EXTRA_ATTRS", getattr(immer_undo_store, "EXTRA_ATTRS", ())))
    if not substore_keys:
        for attr in dir(immer_undo_store):
            val = getattr(immer_undo_store, attr)
            if isinstance(val, (tuple, list)) and len(val) >= 20 and all(isinstance(x, str) for x in val):
                substore_keys = list(val)
                break

    domain_invariants = {
        "dmx_layers": {
            "ALL_LAYERS": list(core_const.ALL_LAYERS),
            "BASE_LAYERS": list(core_const.BASE_LAYERS),
            "SHAPE_LAYERS": list(core_const.SHAPE_LAYERS),
            "CLIP_LAYERS": list(core_const.CLIP_LAYERS),
            "ABSOLUTE_DIRECT_SHAPE_LAYERS": sorted(core_const.ABSOLUTE_DIRECT_SHAPE_LAYERS),
            "AUDIO_HTP_SHAPE_LAYERS": sorted(core_const.AUDIO_HTP_SHAPE_LAYERS),
            "MOTOR_CENTER_HOME": core_const.MOTOR_CENTER_HOME,
            "MOTOR_FINE_HOME": core_const.MOTOR_FINE_HOME,
        },
        "channel_types": [ct.value for ct in core_models.ChannelType],
        "clip_field_count": len(clip_fields),
        "clip_fields": clip_fields,
        "project_substore_count": len(substore_keys),
        "project_substore_keys": substore_keys,
        "safety_interlock_states": {s.name: int(s.value) for s in InterlockState},
        "grand_master_formula": (
            "floor(value * gain + 0.5) clamped [0, 255] uint8 (AllChannels Reduce, applied after mixing & snapshot)"
        ),
        "visual_3d_modes": [
            {"mode": 0, "name": "Fantasy AAA", "notes": "Default PBR/volumetric clouds/ocean FFT"},
            {"mode": 1, "name": "Stylized 2D Graphic", "notes": "Cel/graphic stylized render mode"},
            {
                "mode": 2,
                "name": "Anime / Genshin",
                "notes": "petalwake + painted-valley + optional Soft Kuwahara toggle",
            },
        ],
        "visual_3d_display_types": [
            "FBX/GLB models",
            "DDSF drones",
            "Read-only visual fireworks (QFPYRO)",
            "BEYOND visual laser",
            "GPU video/waterscreen (water reflection OFF by default)",
            "Virtual fill lights",
        ],
    }

    # ── 10. Menus, Toolbars, Shortcuts, Dialogs ──────────────────────────
    from src.ui import main_toolbar_style as mts

    src_ui = REF_ROOT / "src" / "ui"
    shortcuts_all = [{"category": cat, "action": act, "shortcut": sc} for cat, act, sc in sd.SHORTCUTS_DATA] + [
        {"category": "工作区", "action": "切换传统模式 ⇄ 极简模式", "shortcut": "Ctrl+Shift+M"},
        {"category": "工作区", "action": "四分屏全能工作区", "shortcut": "Ctrl+Shift+4"},
        {"category": "工作区", "action": "最大化/还原当前面板", "shortcut": "Alt+`"},
    ]
    chrome_summary = _extract_menus_from_ast(src_ui)
    dialogs = _scan_live_dialogs(src_ui)
    toolbar_icon_map = _json_safe(getattr(mts, "_PANEL_ICON_NAMES", ()))

    # ── 11. Retired & Vetoed Features (MUST NOT reintroduce) ─────────────
    retired_and_vetoed = {
        "explicitly_vetoed_features": [
            {
                "id": "veto_nozzle_parabola_splash_gizmo",
                "description": "3D nozzle dashed parabola / splash-ring gizmo",
                "reason": "Explicitly vetoed by product owner",
            },
            {
                "id": "veto_joystick_preroll_321_rec",
                "description": "Joystick 2-beat Pre-Roll / 3-2-1-REC countdown",
                "reason": "Explicitly vetoed by product owner",
            },
            {
                "id": "veto_ai_one_click_full_song",
                "description": "AI one-click full-song auto-choreography",
                "reason": "Explicitly vetoed; vertical-precision AI only",
            },
            {
                "id": "veto_rhythm_game_dj_scratch",
                "description": "Arcade rhythm-game / DJ-scratch gimmicks",
                "reason": "Explicitly vetoed by product owner",
            },
            {
                "id": "veto_realtime_cfd_fluid",
                "description": "Frame-killing real-time CFD fluid simulation",
                "reason": "Explicitly vetoed due to 4,889-11,382 fixture real-time budget",
            },
        ],
        "retired_modules_and_stacks": [
            "command_arrange (permanently deleted)",
            "src/ui/lab/ (deprecated; standard edition only)",
            "src/ui/matrix_pattern_panel.py (superseded by matrix_slideshow_panel.py)",
            "src/ui/audio/nebula_architect.html (unreferenced dead HTML)",
            "_route_order_dock ('Route Order 跑动顺序' retired hidden compatibility stub)",
            "native/engine3d/ (legacy 54k-LOC OpenGL 3.3 engine3d.dll)",
            "tools/webview2/ & assets/fountain_lite/ Three.js WebView2 3D fallback (replaced by DX12 + WARP)",
            "src/engine/deep_aqua_core/, src/engine/auto_arrange/, src/engine/hydraulics/ (dead experimental islands)",
            "src/audio/rehearsal_stretch.py & tap_bpm (retired)",
            "render_lab/ runtime monkey-patching (28 _mount_ce hooks) & ce_gpu_opencl/cuda/stub DLLs",
            "PyQt6 / PyQt6-WebEngine (GPL-3.0 licensing conflict -> PySide6 LGPL-3.0 + PySide6-QtAds)",
            "numba / llvmlite / pandas / pygame / scikit-learn runtime bloat",
            "QGraphicsView (explicitly banned in UI architecture)",
            "DirectWgpuOverlay / ambient_dot_wgsl.py / rhine_shutter_wgsl.py (dead WGSL overlays)",
        ],
        "retired_effect_preset_count": len(retired_preset_ids),
    }

    return {
        "schema_version": "wubaiji.golden_feature_ui_manifest/v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "reference_snapshot": {
            "source_root": "<external-v2-oracle>",
            "git_head": _git_head(REF_ROOT),
            "frozen_exe": "<external-v2-oracle>/dist/雾白纪ULTRA_v2_0_0_plain/雾白纪ULTRA/雾白纪ULTRA.exe",
            "frozen_exe_exists": FROZEN_EXE.exists(),
            "frozen_exe_bytes": FROZEN_EXE.stat().st_size if FROZEN_EXE.exists() else 0,
            "python_version": sys.version.split()[0],
        },
        "workspace_modes": workspace_modes,
        "panels": {
            "catalog_groups": [{"group": grp, "panel_ids": list(keys)} for grp, keys in wdp.PANEL_CATALOG],
            "total_panel_specs": len(panels_inventory),
            "items": panels_inventory,
        },
        "menus_toolbars_shortcuts_dialogs": {
            "menu_bar": chrome_summary,
            "top_workspace_bar_audio_buttons": [{"attr": a, "icon": ic} for a, ic, _, _ in wm._AUDIO_BUTTONS],
            "top_workspace_bar_utilities": [
                "point_layout_action (二维点集布置…)",
                "workspace_audio_source_group (Sim/File/Mic)",
                "_program_light_control",
                "_program_linker_control",
                "_clear_all_btn (circle-x 全清空输出)",
            ],
            "panel_toolbar_calls": _extract_panel_toolbar_buttons(src_ui),
            "toolbar_icon_map": toolbar_icon_map,
            "shortcuts_count": len(shortcuts_all),
            "shortcuts": shortcuts_all,
            "live_dialogs_count": len(dialogs),
            "live_dialogs": dialogs,
        },
        "theme_and_motion_tokens": theme_tokens,
        "effect_presets": effect_presets_section,
        "matrix_effects": matrix_section,
        "track_linker_and_modifier_studio": track_linker_section,
        "spatial_motion_and_route_animator": spatial_section,
        "import_export_formats": import_export_formats,
        "ai_modes_and_mcp_tools": ai_section,
        "domain_and_runtime_invariants": domain_invariants,
        "retired_and_vetoed": retired_and_vetoed,
    }


def main() -> int:
    manifest = build_manifest()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False)
    OUTPUT_PATH.write_text(raw, encoding="utf-8")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    sys.stdout.write(f"[OK] Wrote {OUTPUT_PATH} ({len(raw):,} bytes, sha256={digest[:16]})\n")
    sys.stdout.write(
        f"  panels={manifest['panels']['total_panel_specs']} | "
        f"shortcuts={manifest['menus_toolbars_shortcuts_dialogs']['shortcuts_count']} | "
        f"dialogs={manifest['menus_toolbars_shortcuts_dialogs']['live_dialogs_count']} | "
        f"effect_presets={manifest['effect_presets']['live_preset_count']} "
        f"(retired={manifest['effect_presets']['retired_preset_count']}) | "
        f"matrix_slide={len(manifest['matrix_effects']['slide_all_preset_names'])} | "
        f"matrix_pixel={manifest['matrix_effects']['pixel_mode_count']} | "
        f"mcp_tools={manifest['ai_modes_and_mcp_tools']['mcp_tool_count']} | "
        f"clip_fields={manifest['domain_and_runtime_invariants']['clip_field_count']} | "
        f"substores={manifest['domain_and_runtime_invariants']['project_substore_count']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
