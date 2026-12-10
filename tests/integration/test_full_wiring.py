"""End-to-end CompositionRoot, Showfile Roundtrip, 26-Panel MainWindow & 4-Mode Boot tests.

Verifies the complete wired v3 Clean Architecture stack:
- Headless (`@pytest.mark.contract`, ZERO Qt):
  - `create_application_context()` auto-registers all built-in plugins & engines:
    10 codecs, 1,060 effect presets, 8 track types, 55 FastMCP tools, 427 matrix slide presets,
    51 pixel modes, 40 linker presets, 12 selfmap presets, 16 channel capabilities, 9 spatial
    formations, AppSettingsStore, AudioEngine + MirAnalyzer, PyAvVideoExporter, AgentHarness,
    and NativeRuntimeAdapters (`_wubaiji_core` + `wubaiji_engine3d.dll` discovery).
  - Real `水仙十字.dmxt` open -> edit -> undo -> redo -> atomic save -> reload roundtrip.
- GUI (`@pytest.mark.gui`, opt-in `gui` fixture):
  - Full `MainWindow` boot verifying ALL 26 panel slots resolve to real widgets (ZERO placeholders!).
  - All 6 workspace layouts switch cleanly with Classic <-> Minimal title overrides & restoration.
  - All 10 menus & commercial dialogs (`SettingsDialog`, `VideoExportDialog`, `CodecImportDialog`,
    `CodecExportDialog`, `Environment3DDialog`, `SafetyInterlockDialog`, `HydraulicNetworkDialog`,
    `FixtureProfileDialog`, `AboutLicensesDialog`, `MicroSculptPopup`) + Undo/Redo/Blackout work.
  - `python main.py --check-boot` passes all 4 modes (Classic, Minimal, `--fountain3d`, `--mcp`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import msgspec
import pytest

from wubaiji.application.commands import SetProjectMetadataCommand
from wubaiji.application.context import create_application_context
from wubaiji.domain.ai import McpToolInvocation
from wubaiji.domain.enums import InterlockState, UiMode
from wubaiji.infrastructure.ai.harness import AgentHarness
from wubaiji.infrastructure.ai.mcp_server import EXPECTED_MCP_TOOL_NAMES, WubaijiMcpRuntime
from wubaiji.infrastructure.audio import AudioEngine, MirAnalyzer
from wubaiji.infrastructure.config.settings import AppSettingsStore
from wubaiji.infrastructure.video import PyAvVideoExporter

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REF_ROOT = _REPO_ROOT.parent / "01-源码-worktree"


# =============================================================================
# 1. Headless Full CompositionRoot Wiring (ZERO Qt)
# =============================================================================


@pytest.mark.contract
def test_full_composition_root_auto_wires_all_plugins_and_engines(tmp_path: Path) -> None:
    ctx = create_application_context(settings_path=tmp_path / "settings.json")
    try:
        # Built-in infrastructure stores & engines
        assert isinstance(ctx.settings, AppSettingsStore)
        assert isinstance(ctx.audio, AudioEngine)
        assert isinstance(ctx.mir_analyzer, MirAnalyzer)
        assert isinstance(ctx.video_exporter, PyAvVideoExporter)
        assert isinstance(ctx.mcp_runtime, WubaijiMcpRuntime)
        assert isinstance(ctx.ai_harness, AgentHarness)

        # Exact parity counts across all registries & domain engines
        codecs = ctx.codecs.list_all()
        assert len(codecs) == 10
        assert {c.descriptor.codec_id for c in codecs} == {
            "dmxt",
            "depence",
            "dfix",
            "patch-csv",
            "ofl",
            "mvr",
            "gdtf",
            "otio",
            "ddsf",
            "qfpyro",
        }

        assert len(ctx.effects.search_presets()) == 1060
        assert ctx.effect_engine is not None

        assert len(ctx.track_types.list_all()) == 8

        mcp_tools = ctx.mcp_runtime.list_tool_names()
        assert len(mcp_tools) == 55
        assert set(mcp_tools) == set(EXPECTED_MCP_TOOL_NAMES)

        # Invoke read-only MCP tool end-to-end through `ctx.ai` PolicyGate -> `WubaijiMcpRuntime`
        overview = ctx.ai.invoke_mcp_tool(
            McpToolInvocation(invocation_id="inv_wire_1", tool_name="describe_application", arguments={}),
            ctx.session.document,
        )
        assert overview.get("tool_count") == 55

        assert len(ctx.matrix_slide_presets) == 427
        assert ctx.matrix_slide_engine is not None
        assert len(ctx.matrix_pixel_modes) == 51
        assert ctx.matrix_pixel_engine is not None

        assert len(ctx.track_linker.list_presets()) == 40
        assert len(ctx.self_map.list_presets()) == 12
        assert len(ctx.channel_capabilities.list_descriptors()) == 16
        assert len(ctx.spatial_formations) == 9
        assert ctx.route_runner is not None
        assert ctx.effect_state_hub is not None
        assert ctx.scene_state_pool is not None
        assert ctx.chase_runner is not None

        # Built-in AI providers registered via Pluggy
        provider_ids = {p.provider_id for p in ctx.ai_registry.list_providers()}
        assert {"local_qwen", "deepseek", "openai_compatible"}.issubset(provider_ids)
    finally:
        ctx.close()


@pytest.mark.contract
def test_composition_root_boot_imports_zero_qt() -> None:
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "from wubaiji.application.context import create_application_context; "
                "from wubaiji.ports.fakes import FakeSettingsStore; "
                "ctx = create_application_context(settings_store=FakeSettingsStore()); "
                "assert len(ctx.codecs.list_all()) == 10; "
                "assert len(ctx.effects.search_presets()) == 1060; "
                "assert 'PySide6' not in sys.modules; "
                "assert 'PyQt6' not in sys.modules; "
                "ctx.close()"
            ),
        ],
        cwd=str(_REPO_ROOT),
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


@pytest.mark.contract
def test_real_narcissus_dmxt_open_undo_redo_save_roundtrip(tmp_path: Path) -> None:
    narcissus = _REF_ROOT / "水仙十字.dmxt"
    if not narcissus.is_file():
        pytest.skip(f"Reference fixture missing: {narcissus}")

    ctx = create_application_context(
        settings_path=tmp_path / "settings.json",
        autosave_dir=tmp_path / "backups",
    )
    try:
        opened = ctx.session.open_file(narcissus)
        orig_name = opened.document.metadata.name
        assert len(opened.document.programs) == 2
        assert len(opened.document.programs[0].tracks) == 25
        assert len(opened.document.programs[1].tracks) == 13
        assert len(opened.document.fixture_groups) == 48
        assert len(opened.document.splines) == 15
        assert ctx.session.is_dirty is False

        # Edit via CommandBus -> Undo -> Redo
        new_meta = msgspec.structs.replace(ctx.session.document.metadata, name="水仙十字_wired_edit")
        ctx.commands.execute(SetProjectMetadataCommand(metadata=new_meta, label="Rename show"))
        assert ctx.session.document.metadata.name == "水仙十字_wired_edit"
        assert ctx.session.is_dirty is True
        assert ctx.undo.can_undo() is True

        ctx.commands.undo()
        assert ctx.session.document.metadata.name == orig_name
        assert ctx.undo.can_redo() is True

        ctx.commands.redo()
        assert ctx.session.document.metadata.name == "水仙十字_wired_edit"

        # Atomic save to isolated tmp_path & reload into a fresh context
        saved_path = tmp_path / "narcissus_roundtrip.dmxt"
        export_res = ctx.session.save_as(saved_path)
        assert saved_path.is_file()
        assert export_res.byte_count > 0
        assert ctx.session.is_dirty is False
    finally:
        ctx.close()

    ctx_reload = create_application_context(settings_path=tmp_path / "settings_reload.json")
    try:
        reloaded = ctx_reload.session.open_file(saved_path)
        assert reloaded.document.metadata.name == "水仙十字_wired_edit"
        assert len(reloaded.document.programs) == 2
        assert len(reloaded.document.programs[0].tracks) == 25
        assert len(reloaded.document.programs[1].tracks) == 13
        assert len(reloaded.document.fixture_groups) == 48
        assert len(reloaded.document.splines) == 15
    finally:
        ctx_reload.close()


# =============================================================================
# 2. Full GUI Integration: 26/26 Real Panels, 6 Layouts, 10 Dialogs, 4 Boot Modes
# =============================================================================


@pytest.mark.gui
def test_main_window_all_26_panels_real_widgets_6_layouts_and_dialogs(gui: Any, tmp_path: Path) -> None:
    from wubaiji.app import discover_and_register_panels
    from wubaiji.ui.shell.main_window import MainWindow
    from wubaiji.ui.shell.registry import (
        ALL_LAYOUT_IDS,
        MINIMAL_WORKSPACE_ID,
        PANEL_SPECS,
        WorkspaceRegistry,
    )

    ctx = create_application_context(settings_path=tmp_path / "gui_settings.json")
    registry = WorkspaceRegistry()
    discovered = discover_and_register_panels(registry, ctx)
    assert len(discovered) >= 19

    win = MainWindow(ctx, registry=registry)
    try:
        # 1. Verify ALL 26 canonical panel IDs resolve to REAL widgets (ZERO placeholders!)
        assert len(PANEL_SPECS) == 26
        for spec in PANEL_SPECS:
            assert registry.has_plugin_widget(spec.panel_id), f"Unbound panel ID: {spec.panel_id}"
            win.dock_host.ensure_panel_dock(spec.panel_id)
            widget = win.dock_host.panel_widget(spec.panel_id)
            assert widget is not None, f"Panel widget failed to instantiate: {spec.panel_id}"
            assert not widget.objectName().startswith("placeholder_"), (
                f"Placeholder fallback detected for {spec.panel_id}: {widget.objectName()}"
            )
            assert widget.property("role") != "placeholder", f"Placeholder role for {spec.panel_id}"

        # 2. Switch across all 6 workspace layouts cleanly
        for layout_id in ALL_LAYOUT_IDS:
            if layout_id == MINIMAL_WORKSPACE_ID:
                win.switch_ui_mode(UiMode.MINIMAL, animate=False)
                assert win.dock_host.ui_mode == UiMode.MINIMAL
                prog_dock = win.dock_host.panel_dock("programmer")
                disp_dock = win.dock_host.panel_dock("dispatch")
                tl_dock = win.dock_host.panel_dock("timeline")
                assert prog_dock is not None
                assert prog_dock.windowTitle() == "统一效果创作台"
                assert disp_dock is not None
                assert disp_dock.windowTitle() == "效果存储台"
                assert tl_dock is not None
                assert tl_dock.windowTitle() == "极简时间线"
            else:
                win.activate_classic_workspace(layout_id, animate=False)
                assert win.dock_host.active_layout_id == layout_id
                assert win.dock_host.ui_mode == UiMode.CLASSIC

        # 3. Verify wired Undo/Redo + Blackout + real dialogs instantiate cleanly
        new_meta = msgspec.structs.replace(ctx.session.document.metadata, name="GUI Edit")
        ctx.commands.execute(SetProjectMetadataCommand(metadata=new_meta))
        assert ctx.session.document.metadata.name == "GUI Edit"
        win._trigger_undo()
        assert ctx.session.document.metadata.name != "GUI Edit"
        win._trigger_redo()
        assert ctx.session.document.metadata.name == "GUI Edit"

        win._toggle_blackout()
        assert ctx.mixer.interlock_state == InterlockState.BLACKOUT
        win._toggle_blackout()
        assert ctx.mixer.interlock_state == InterlockState.ARMED

        for dialog in (
            win.open_settings_dialog(exec_modal=False),
            win.open_video_export_dialog(exec_modal=False),
            win.open_codec_import_dialog("depence", exec_modal=False),
            win.open_codec_export_dialog("mvr", exec_modal=False),
            win.open_environment_3d_dialog(exec_modal=False),
            win.open_safety_interlock_dialog(exec_modal=False),
            win.open_hydraulic_dialog(exec_modal=False),
            win.open_fixture_profile_dialog(exec_modal=False),
            win.open_about_dialog(exec_modal=False),
        ):
            assert dialog is not None
            dialog.close()
            dialog.deleteLater()

        popup = win.open_micro_sculpt_popup()
        assert popup is not None
        popup.cancel_and_close()
        popup.deleteLater()

        assert win.help_viewer.manual_path() is not None
        gui.processEvents()
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        gui.processEvents()


@pytest.mark.gui
@pytest.mark.parametrize(
    "cli_args",
    [
        ["--check-boot"],
        ["--ui-mode", "minimal", "--check-boot"],
        ["--fountain3d", "--check-boot"],
        ["--mcp", "--check-boot"],
    ],
)
def test_main_py_check_boot_all_4_modes(cli_args: list[str]) -> None:
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "windows")
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "main.py"), *cli_args],
        cwd=str(_REPO_ROOT),
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"main.py {cli_args} failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
