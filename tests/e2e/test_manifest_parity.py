"""Task 2: 100% Feature & Frontend Manifest Parity Audit.

Cross-checks the live `05-重构-v3-clean` application strictly against
`golden_baselines/feature_ui_parity_manifest.json` across every surface:
- All 6 workspace layouts (5 Classic + `minimal_studio` with exact title overrides)
- All 26 panel specs resolving to real non-placeholder widgets
- All 52 toolbar icon keys resolving to real SVG files on disk
- All 41 keyboard shortcuts registered (exact category/action/sequence parity)
- All 51 legacy dialog dispositions accounted for in `DIALOG_REGISTRY` / `LEGACY_DIALOG_DISPOSITION`
- All 1,060 live EffectPresets across 23 categories (0 retired IDs!)
- All 427 Matrix Slide presets & 51 Matrix Pixel modes
- All 40 Track Linker presets & 12 SelfMap presets
- All 11 Modifier Studio node kinds (5 domains) & 9 Spatial Motion formations
- All 55 FastMCP tools + `qascade://application` resource
- All 88 Clip fields, 33 Project substores, 15 DMX layers, 8 TrackKinds
- All 5 user-vetoed features verified ABSENT / explicitly denied
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from wubaiji.application.context import create_application_context
from wubaiji.domain.enums import (
    ALL_LAYER_ORDER,
    BASE_LAYER_ORDER,
    CLIP_LAYER_ORDER,
    DMX_LAYER_SPECS,
    SHAPE_LAYER_ORDER,
    PolicyOutcome,
    TrackKind,
)
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import LEGACY_SUBSTORE_KEYS, ProjectSubstores
from wubaiji.domain.timeline import LEGACY_CLIP_FIELDS, Clip
from wubaiji.infrastructure.ai.grammars import GrammarValidationError, ensure_vertical_mode_allowed
from wubaiji.ports.fakes import FakeSettingsStore
from wubaiji.ui.dialogs import (
    DIALOG_REGISTRY,
    LEGACY_DIALOG_DISPOSITION,
    resolve_dialog_class,
)
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.panels.modifier.viewmodel import MODIFIER_DOMAINS, MODIFIER_NODE_CATALOG
from wubaiji.ui.shell.registry import (
    ALL_LAYOUT_IDS,
    CLASSIC_LAYOUT_IDS,
    MINIMAL_TITLE_OVERRIDES,
    MINIMAL_WORKSPACE_ID,
    PANEL_SPECS,
    WorkspaceRegistry,
)
from wubaiji.ui.shell.shortcuts import SHORTCUT_SPECS
from wubaiji.ui.theme.icons import TOOLBAR_ICON_MAP, load_icon_manifest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_ROOT = _REPO_ROOT / "src" / "wubaiji"
_MANIFEST_PATH = _REPO_ROOT / "golden_baselines" / "feature_ui_parity_manifest.json"


@pytest.fixture(scope="module")
def golden_manifest() -> dict[str, Any]:
    assert _MANIFEST_PATH.is_file(), f"Missing golden manifest: {_MANIFEST_PATH}"
    return dict(json.loads(_MANIFEST_PATH.read_text(encoding="utf-8")))


@pytest.mark.e2e
def test_workspace_layouts_and_minimal_title_overrides_parity(golden_manifest: dict[str, Any]) -> None:
    ws = golden_manifest["workspace_modes"]
    manifest_classic = set(ws["classic_modes"]["layouts"].keys())
    manifest_minimal_id = ws["minimal_mode"]["id"]
    manifest_overrides = dict(ws["minimal_mode"]["pane_title_overrides"])

    assert len(CLASSIC_LAYOUT_IDS) == 5
    assert set(CLASSIC_LAYOUT_IDS) == manifest_classic
    assert MINIMAL_WORKSPACE_ID == manifest_minimal_id == "minimal_studio"
    assert len(ALL_LAYOUT_IDS) == 6
    assert set(ALL_LAYOUT_IDS) == manifest_classic | {manifest_minimal_id}
    assert dict(MINIMAL_TITLE_OVERRIDES) == manifest_overrides
    assert dict(MINIMAL_TITLE_OVERRIDES) == {
        "programmer": "统一效果创作台",
        "dispatch": "效果存储台",
        "timeline": "极简时间线",
    }


@pytest.mark.e2e
def test_panel_specs_26_manifest_parity(golden_manifest: dict[str, Any]) -> None:
    manifest_items: list[dict[str, Any]] = golden_manifest["panels"]["items"]
    assert len(manifest_items) == 26
    assert len(PANEL_SPECS) == 26

    manifest_by_id = {item["panel_id"]: item for item in manifest_items}
    live_by_id = {spec.panel_id: spec for spec in PANEL_SPECS}
    assert set(live_by_id.keys()) == set(manifest_by_id.keys())

    for pid, m_item in manifest_by_id.items():
        spec = live_by_id[pid]
        assert spec.title == m_item["title"], f"Panel {pid} title drift: {spec.title} vs {m_item['title']}"
        if m_item.get("minimal_mode_title"):
            assert spec.minimal_mode_title == m_item["minimal_mode_title"]


@pytest.mark.e2e
def test_toolbar_icons_52_resolve_to_real_files_on_disk(golden_manifest: dict[str, Any]) -> None:
    manifest_keys = set(golden_manifest["menus_toolbars_shortcuts_dialogs"]["toolbar_icon_map"])
    assert len(manifest_keys) == 52
    assert len(TOOLBAR_ICON_MAP) == 52
    assert set(TOOLBAR_ICON_MAP.keys()) == manifest_keys

    icon_index = load_icon_manifest()
    missing: list[str] = []
    for key in sorted(manifest_keys):
        resolved = icon_index.resolve_toolbar_key(key)
        svg_path = resolved[0] if isinstance(resolved, tuple) else resolved
        if svg_path is None or not Path(svg_path).is_file() or Path(svg_path).stat().st_size == 0:
            missing.append(key)
    assert not missing, f"Toolbar icon keys missing real SVG files on disk: {missing}"


@pytest.mark.e2e
def test_keyboard_shortcuts_41_manifest_parity(golden_manifest: dict[str, Any]) -> None:
    manifest_sc = golden_manifest["menus_toolbars_shortcuts_dialogs"]["shortcuts"]
    assert len(manifest_sc) == 41
    assert len(SHORTCUT_SPECS) == 41

    manifest_triples = {(item["category"], item["action"], item["shortcut"]) for item in manifest_sc}
    live_triples = {(spec.category, spec.action, spec.shortcut) for spec in SHORTCUT_SPECS}
    assert live_triples == manifest_triples


@pytest.mark.e2e
def test_legacy_dialogs_51_dispositions_and_registry_parity(golden_manifest: dict[str, Any]) -> None:
    manifest_dialogs = golden_manifest["menus_toolbars_shortcuts_dialogs"]["live_dialogs"]
    manifest_names = {entry["class_name"] for entry in manifest_dialogs}
    assert len(manifest_names) == 51
    assert set(LEGACY_DIALOG_DISPOSITION.keys()) == manifest_names

    panel_ids = {spec.panel_id for spec in PANEL_SPECS}
    for legacy_name, target in LEGACY_DIALOG_DISPOSITION.items():
        kind, ident = target.split(":", 1)
        if kind == "dialog":
            assert ident in DIALOG_REGISTRY, f"{legacy_name} points to unregistered dialog {ident}"
        elif kind == "panel":
            assert ident in panel_ids, f"{legacy_name} points to unknown panel {ident}"
        elif kind == "shell":
            assert ident == "command_palette", f"Unexpected shell target for {legacy_name}: {target}"
        else:
            pytest.fail(f"Invalid disposition target for {legacy_name}: {target}")

    # Every registered v3 dialog resolves to a real class
    assert len(DIALOG_REGISTRY) >= 11
    for dialog_id in DIALOG_REGISTRY:
        cls = resolve_dialog_class(dialog_id)
        assert isinstance(cls, type), f"Dialog {dialog_id} did not resolve to a class"


@pytest.mark.e2e
def test_effects_matrix_linker_modifier_spatial_mcp_manifest_parity(golden_manifest: dict[str, Any]) -> None:
    ctx = create_application_context(settings_store=FakeSettingsStore())
    try:
        # 1,060 live EffectPresets across 23 categories, 0 retired IDs
        live_presets = ctx.effects.search_presets()
        live_ids = {p.preset_id for p in live_presets}
        manifest_live_ids = {p["id"] for p in golden_manifest["effect_presets"]["live_presets"]}
        manifest_retired_ids = set(golden_manifest["effect_presets"]["retired_preset_ids"])
        assert len(live_presets) == 1060
        assert live_ids == manifest_live_ids
        assert not (live_ids & manifest_retired_ids), f"Retired preset IDs leaked: {live_ids & manifest_retired_ids}"

        live_cat_counts = dict(Counter(p.category for p in live_presets))
        manifest_cat_counts = dict(golden_manifest["effect_presets"]["category_counts"])
        assert len(live_cat_counts) == 23
        assert live_cat_counts == manifest_cat_counts

        # 427 Matrix Slide presets & 51 Matrix Pixel modes
        manifest_slides = set(golden_manifest["matrix_effects"]["slide_all_preset_names"])
        assert len(ctx.matrix_slide_presets) == 427
        assert set(ctx.matrix_slide_presets) == manifest_slides

        manifest_pixels = {item["id"] for item in golden_manifest["matrix_effects"]["pixel_modes"]}
        assert len(ctx.matrix_pixel_modes) == 51
        assert set(ctx.matrix_pixel_modes) == manifest_pixels

        # 40 Track Linker presets & 12 SelfMap presets
        linker_presets = ctx.track_linker.list_presets()
        assert len(linker_presets) == 40
        assert len({p.id for p in linker_presets}) == 40
        selfmap_presets = ctx.self_map.list_presets()
        assert len(selfmap_presets) == 12
        assert len({p.id for p in selfmap_presets}) == 12

        # 11 Modifier Studio node kinds & 9 Spatial Motion formations
        mod_catalog = golden_manifest["track_linker_and_modifier_studio"]["modifier_studio_catalog"]
        manifest_mod_kinds = {item["kind"] for item in mod_catalog}
        live_mod_kinds = {spec.kind for spec in MODIFIER_NODE_CATALOG}
        assert len(MODIFIER_DOMAINS) == 5
        assert len(live_mod_kinds) == 11
        assert live_mod_kinds == manifest_mod_kinds

        manifest_formations = set(golden_manifest["spatial_motion_and_route_animator"]["formation_generators"])
        assert len(ctx.spatial_formations) == 9
        assert set(ctx.spatial_formations) == manifest_formations

        # 55 FastMCP tools + qascade://application resource
        manifest_tools = {t["name"] for t in golden_manifest["ai_modes_and_mcp_tools"]["mcp_tools"]}
        live_tools = set(ctx.mcp_runtime.list_tool_names())
        assert len(live_tools) == 55
        assert live_tools == manifest_tools

        app_resource = ctx.mcp_runtime.read_resource("qascade://application")
        assert isinstance(app_resource, dict)
        assert app_resource.get("tool_count") == 55
    finally:
        ctx.close()


@pytest.mark.e2e
def test_domain_invariants_88_clip_33_substores_15_layers_8_track_kinds(golden_manifest: dict[str, Any]) -> None:
    inv = golden_manifest["domain_and_runtime_invariants"]

    # 88 Clip fields (declaration + lossless roundtrip)
    manifest_clip_fields = set(inv["clip_fields"])
    assert len(manifest_clip_fields) == 88
    assert len(LEGACY_CLIP_FIELDS) == 88
    assert set(LEGACY_CLIP_FIELDS) == manifest_clip_fields
    clip = Clip(id="clip_parity_1", track_id="trk_1")
    legacy_dict = clip.to_legacy_dict()
    assert set(legacy_dict.keys()) == manifest_clip_fields
    rebuilt = Clip.from_legacy_dict(legacy_dict)
    assert rebuilt.to_legacy_dict() == legacy_dict

    # 33 Project substores
    manifest_substores = set(inv["project_substore_keys"])
    assert len(manifest_substores) == 33
    assert set(LEGACY_SUBSTORE_KEYS) == manifest_substores
    all_doc_fields = (
        set(ProjectSubstores.__struct_fields__)
        | set(ProjectDocument.__struct_fields__)
        | {"fixture_defs", "audio_path"}
    )
    assert manifest_substores.issubset(all_doc_fields)

    # 15 DMX layers in exact ascending priority order
    manifest_layers = inv["dmx_layers"]
    assert [layer.value for layer in ALL_LAYER_ORDER] == manifest_layers["ALL_LAYERS"]
    assert len(DMX_LAYER_SPECS) == 15
    assert [layer.value for layer in BASE_LAYER_ORDER] == manifest_layers["BASE_LAYERS"]
    assert [layer.value for layer in SHAPE_LAYER_ORDER] == manifest_layers["SHAPE_LAYERS"]
    assert [layer.value for layer in CLIP_LAYER_ORDER] == manifest_layers["CLIP_LAYERS"]

    # 8 registered builtin TrackKinds
    ctx = create_application_context(settings_store=FakeSettingsStore())
    try:
        reg_kinds = {t.track_kind for t in ctx.track_types.list_all()}
        expected_8 = {
            TrackKind.DMX,
            TrackKind.AUDIO,
            TrackKind.DRONE,
            TrackKind.FIREWORK,
            TrackKind.VIDEO,
            TrackKind.LASER_PREVIEW,
            TrackKind.CAMERA,
            TrackKind.CAMERA_SWITCHER,
        }
        assert len(reg_kinds) == 8
        assert reg_kinds == expected_8
    finally:
        ctx.close()


@pytest.mark.e2e
def test_five_user_vetoed_features_verified_absent(golden_manifest: dict[str, Any]) -> None:
    vetoed_entries = golden_manifest["retired_and_vetoed"]["explicitly_vetoed_features"]
    assert len(vetoed_entries) == 5

    # 1) Static absence of vetoed feature implementations in src/wubaiji/
    code_patterns = {
        "veto_nozzle_parabola_splash_gizmo": re.compile(r"nozzle_parabola|splash_ring_gizmo", re.IGNORECASE),
        "veto_rhythm_game_dj_scratch": re.compile(r"rhythm_game|dj_scratch|turntable_scratch", re.IGNORECASE),
        "veto_realtime_cfd_fluid": re.compile(r"navier_stokes|realtime_cfd|cfd_solver|sph_fluid_sim", re.IGNORECASE),
    }
    for vid, pattern in code_patterns.items():
        for path in _SRC_ROOT.rglob("*.py"):
            content = path.read_text(encoding="utf-8")
            assert not pattern.search(content), f"Vetoed feature {vid} detected in {path}"

    # 2) Joystick instant record has NO pre-roll / 3-2-1-REC countdown
    from wubaiji.ui.panels.programmer.viewmodel import ProgrammerViewModel

    prog_vm = ProgrammerViewModel()
    assert not hasattr(prog_vm, "start_preroll_countdown")
    assert not hasattr(prog_vm, "preroll_beats")

    # 3) AI one-click full-song choreography is actively rejected at grammar & UI policy gates
    for blocked_mode in ("one_click_full_song", "auto_full_song", "full_song_choreography"):
        with pytest.raises(GrammarValidationError):
            ensure_vertical_mode_allowed(blocked_mode)

    ai_vm = AIViewModel()
    ai_vm.submit_prompt("编一整首歌", mode_id="full_song_auto_choreography")
    assert ai_vm.audits, "Expected PolicyGate audit record for blocked vetoed AI mode"
    assert ai_vm.audits[-1].decision.outcome == PolicyOutcome.DENY


@pytest.mark.e2e
@pytest.mark.gui
def test_all_26_panels_and_41_shortcuts_wired_in_live_main_window(gui: Any, tmp_path: Path) -> None:
    from wubaiji.app import discover_and_register_panels
    from wubaiji.ui.shell.main_window import MainWindow

    ctx = create_application_context(settings_path=tmp_path / "manifest_gui.json")
    registry = WorkspaceRegistry()
    discover_and_register_panels(registry, ctx)
    win = MainWindow(ctx, registry=registry)
    try:
        # 26/26 real non-placeholder widgets
        assert len(PANEL_SPECS) == 26
        for spec in PANEL_SPECS:
            assert registry.has_plugin_widget(spec.panel_id), f"Missing factory for {spec.panel_id}"
            win.dock_host.ensure_panel_dock(spec.panel_id)
            widget = win.dock_host.panel_widget(spec.panel_id)
            assert widget is not None
            assert not widget.objectName().startswith("placeholder_")
            assert widget.property("role") != "placeholder"

        # 41/41 shortcuts bound on ShortcutManager
        bound_ids = set(win.shortcut_manager.bound_action_ids())
        expected_ids = {spec.action_id for spec in SHORTCUT_SPECS}
        assert len(bound_ids) == 41
        assert bound_ids == expected_ids
        gui.processEvents()
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        gui.processEvents()
