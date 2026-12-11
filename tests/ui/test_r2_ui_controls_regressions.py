"""Round 2 UI Controls & Dialogs Regression Suite (BUG-UI-07, 08, 09, 10, 12, 18).

Runs on real `create_application_context()` with desktop Windows platform (`QT_QPA_PLATFORM=windows`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDialog, QLineEdit, QPushButton, QToolButton

from wubaiji.app import discover_and_register_panels
from wubaiji.application.commands import get_document_tracks
from wubaiji.application.context import create_application_context
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    DmxMixRequest,
    SafetyInterlockRule,
)
from wubaiji.domain.enums import (
    DmxLayerId,
    InterlockState,
    MixMode,
    RecordState,
    TrackKind,
    Visual3DMode,
)
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import CameraRigDoc, Environment3DDoc
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, Track
from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.codecs.fixture_codec import PatchCsvCodec
from wubaiji.ports.fakes import FakeDmxTransport, FakeRender3DHost
from wubaiji.ports.registries import CodecImportResult
from wubaiji.ui.dialogs import (
    CodecImportDialog,
    SafetyInterlockDialog,
)
from wubaiji.ui.panels.dispatch.panel import DispatchPanel
from wubaiji.ui.panels.dispatch.scene_grid import SceneGridWidget
from wubaiji.ui.panels.effects.panel import EffectBrowserPanel
from wubaiji.ui.panels.minimal.minimal_timeline import MinimalTimelinePanel
from wubaiji.ui.panels.modifier.panel import ModifierStudioPanel
from wubaiji.ui.panels.network.viewmodel import MonitorSnapshotMode, MonitorViewModel
from wubaiji.ui.panels.programme.panel import ProgrammePanel
from wubaiji.ui.panels.programmer.panel import JoystickPanel, ProgrammerPanel
from wubaiji.ui.panels.scene3d.library_panel import Scene3DLibraryPanel
from wubaiji.ui.panels.scene3d.objects_panel import Scene3DObjectsPanel
from wubaiji.ui.panels.scene3d.properties_panel import Scene3DPropertiesPanel
from wubaiji.ui.panels.spatial.panel import SpatialChoreographyPanel
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.panels.topview.panel import TopViewPanel
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.registry import WorkspaceRegistry
from wubaiji.ui.shell.shortcuts import SHORTCUT_SPECS

REPO_ROOT = Path(__file__).resolve().parents[2]
SHOW_WATERSCREEN = REPO_ROOT / "examples" / "waterscreen_arc_cinema.dmxt"


def _make_ctx(tmp_path: Path, *, real_render: bool = False) -> Any:
    return create_application_context(
        load_builtins=True,
        use_native_adapters=False,
        render_host=None if real_render else FakeRender3DHost(),
        dmx_transport=FakeDmxTransport(),
        settings_path=tmp_path / "settings.json",
    )


def _sample_channel_payload(ch1: int, val1: int, ch2: int = 2, val2: int = 100) -> tuple[bytes, bytes]:
    chans = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    chans[ch1 - 1] = val1
    mask[ch1 - 1] = 1
    chans[ch2 - 1] = val2
    mask[ch2 - 1] = 1
    return bytes(chans), bytes(mask)


# =============================================================================
# BUG-UI-07: MonitorViewModel Post-GM, Blackout & Real Channel Owners
# =============================================================================


@pytest.mark.unit
def test_bug_ui_07_monitor_post_gm_blackout_and_channel_owners(tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    try:
        chans, mask = _sample_channel_payload(1, 200, 2, 100)
        ctx.mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=1,
                channels=chans,
                active_mask=mask,
                mix_mode=MixMode.DIRECT,
                source_id="prog_test",
            )
        )
        mon = MonitorViewModel(mixer=ctx.mixer, session=ctx.session)

        # 50% Grand Master: Virtual=200, Physical=100
        ctx.mixer.set_grand_master(0.5)
        mon.refresh_from_mixer()
        assert mon.snapshot_mode == MonitorSnapshotMode.VIRTUAL_PRE_GM
        assert mon.active_values()[0] == 200
        mon.set_snapshot_mode(MonitorSnapshotMode.PHYSICAL_POST_GM)
        assert mon.active_values()[0] == 100
        assert mon.active_values()[1] == 50

        # Grand Master = 0% drops physical snapshot to 0 while virtual keeps 200
        ctx.mixer.set_grand_master(0.0)
        mon.refresh_from_mixer()
        assert mon.active_values()[0] == 0
        assert mon.channel_owner_info(1).virtual_value == 200
        assert mon.channel_owner_info(1).physical_value == 0

        # Restore GM=1.0, trigger Blackout: physical drops to 0 cleanly
        ctx.mixer.set_grand_master(1.0)
        ctx.mixer.trigger_blackout("test_ui_07")
        mon.refresh_from_mixer()
        assert mon.active_values() == ZERO_UNIVERSE_BYTES
        assert mon.channel_owner_info(1).virtual_value == 200
        assert mon.channel_owner_info(1).physical_value == 0

        # Real channel owner attribution synced from LiveMixerService
        owner = mon.channel_owner_info(1)
        assert owner.owner_layer == "programmer"
        assert "programmer" in owner.owner_source
        assert mon.channel_owner_info(50).owner_layer == ""
    finally:
        ctx.close()


# =============================================================================
# BUG-UI-08: Shortcut Dispatch, Split Copy/Cut/Paste, LineEdit & WorkspaceBar
# =============================================================================


@pytest.mark.gui
def test_bug_ui_08_shortcuts_clipboard_split_lineedit_and_workspace_bar(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    reg = WorkspaceRegistry()
    discover_and_register_panels(reg, ctx)
    ctx.session.open_file(SHOW_WATERSCREEN)
    win = MainWindow(ctx, registry=reg)
    try:
        win.show()
        gui.processEvents()

        # 41 canonical action IDs preserved + Ctrl+C / Ctrl+X / Ctrl+V split individually
        assert set(win.shortcut_manager.bound_action_ids()) == {s.action_id for s in SHORTCUT_SPECS}
        assert win.shortcut_manager.shortcut_sequences("timeline.copy") == ("Ctrl+C",)
        assert win.shortcut_manager.shortcut_sequences("timeline.cut") == ("Ctrl+X",)
        assert win.shortcut_manager.shortcut_sequences("timeline.paste") == ("Ctrl+V",)

        # Focused QLineEdit accepts V / Delete / text keys without timeline stealing them
        edit = QLineEdit(win)
        edit.show()
        edit.setFocus()
        gui.processEvents()
        QTest.keyClicks(edit, "vsf=")
        gui.processEvents()
        assert edit.text() == "vsf="
        QTest.keyClick(edit, Qt.Key.Key_Backspace)
        gui.processEvents()
        assert edit.text() == "vsf"
        edit.hide()
        edit.deleteLater()

        # TimelinePanel keyboard operations: split, copy, paste, cut, snap, zoom
        win.dock_host.focus_panel("timeline")
        gui.processEvents()
        tl_widget = win.dock_host.panel_widget("timeline")
        assert isinstance(tl_widget, TimelinePanel)
        vm = tl_widget.view_model
        tr = vm.tracks[0]
        clip = tr.clips[0]
        vm.select_clip(clip.id)
        vm.scrub_to(clip.start_time + clip.duration * 0.5)
        tl_widget.setFocus()
        gui.processEvents()

        before_clips = sum(len(t.clips) for t in vm.tracks)
        QTest.keyClick(tl_widget, Qt.Key.Key_S)
        gui.processEvents()
        assert sum(len(t.clips) for t in vm.tracks) == before_clips + 1

        # Distinct copy / paste / cut actions via window action map
        after_split = sum(len(t.clips) for t in vm.tracks)
        QTest.keyClick(tl_widget, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        vm.scrub_to(clip.end_time + 2.0)
        QTest.keyClick(tl_widget, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        gui.processEvents()
        assert sum(len(t.clips) for t in vm.tracks) == after_split + 1

        after_paste = sum(len(t.clips) for t in vm.tracks)
        QTest.keyClick(tl_widget, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        gui.processEvents()
        assert sum(len(t.clips) for t in vm.tracks) == after_paste - 1

        snap_before = vm.snap_mode
        QTest.keyClick(tl_widget, Qt.Key.Key_V)
        gui.processEvents()
        assert vm.snap_mode != snap_before

        # Quick toolbar action wiring: track_add, record, network_start, network_stop
        tracks_before = len(get_document_tracks(ctx.session.document))
        win.panel_bar.action_requested.emit("track_add")
        gui.processEvents()
        assert len(get_document_tracks(ctx.session.document)) == tracks_before + 1

        win.panel_bar.action_requested.emit("record")
        assert ctx.recorder.state == RecordState.RECORDING
        win.panel_bar.action_requested.emit("record")
        assert ctx.recorder.state == RecordState.IDLE

        win.panel_bar.action_requested.emit("network_start")
        assert ctx.mixer.interlock_state == InterlockState.ARMED
        win.panel_bar.action_requested.emit("network_stop")
        assert ctx.mixer.interlock_state == InterlockState.DISARMED

        # WorkspaceBar controls: point layout, audio source, light output filter, linker toggle, command palette
        win.workspace_bar.point_layout_requested.emit()
        gui.processEvents()
        topview = win.dock_host.panel_widget("topview")
        assert isinstance(topview, TopViewPanel)
        assert topview.vm.tool == "point_layout"

        win.workspace_bar.audio_source_changed.emit("file")
        assert ctx.settings.get("audio_source_mode") == "file"

        win.workspace_bar.linker_toggled.emit(False)
        assert ctx.track_linker.enabled is False
        assert ctx.session.document.substores.processor_state.enabled is False
        win.workspace_bar.linker_toggled.emit(True)
        assert ctx.track_linker.enabled is True
        assert ctx.session.document.substores.processor_state.enabled is True

        # Light output off suppresses dimmer/RGB channels while keeping pump/valve alive
        light_prof = FixtureProfile(id="p_mix", name="Mix", channels=("dimmer", "R", "pump"))
        mix_fx = FixtureInstance(id="fx_mix", def_id="p_mix", name="Mix1", universe=1, start_channel=1)
        ctx.session.replace_document(
            msgspec.structs.replace(ctx.session.document, fixture_profiles=(light_prof,), fixtures=(mix_fx,)),
            label="patch mix",
        )
        ch_vals, ch_mask = _sample_channel_payload(1, 200, 3, 180)
        ctx.mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=1,
                channels=ch_vals,
                active_mask=ch_mask,
                mix_mode=MixMode.DIRECT,
                source_id="test_light_toggle",
            )
        )
        win.workspace_bar.light_output_toggled.emit(False)
        phys_off = ctx.mixer.physical_snapshot(1)
        assert phys_off is not None
        assert phys_off.channels[0] == 0  # dimmer blocked
        assert phys_off.channels[2] == 180  # hydraulic pump preserved
        win.workspace_bar.light_output_toggled.emit(True)
        phys_on = ctx.mixer.physical_snapshot(1)
        assert phys_on is not None
        assert phys_on.channels[0] == 200

        # Command palette opens cleanly without error
        win.workspace_bar.command_palette_requested.emit()
        gui.processEvents()
        palette = win.findChild(QDialog, "wubaiji_command_palette")
        assert palette is not None
        palette.close()
        palette.deleteLater()
        gui.processEvents()
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        gui.processEvents()


# =============================================================================
# BUG-UI-09: DX12 Viewport Toolbar, Gizmos, Overlays, Categories & Bookmarks
# =============================================================================


@pytest.mark.gui
def test_bug_ui_09_dx12_viewport_controls_and_bookmarks(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    reg = WorkspaceRegistry()
    discover_and_register_panels(reg, ctx)
    win = MainWindow(ctx, registry=reg)
    try:
        win.show()
        gui.processEvents()
        vp = win.dx12_viewport
        assert vp is not None
        host = ctx.render3d
        assert isinstance(host, FakeRender3DHost)
        host.submitted_commands_fb.clear()

        # 1-2: Gizmo tool & Axis locks
        move_btn = vp.findChild(QToolButton, "Viewport_Gizmo_move")
        assert move_btn is not None
        move_btn.click()
        x_chip = vp.findChild(QToolButton, "Viewport_Axis_X")
        assert x_chip is not None
        x_chip.click()
        assert vp.gizmo_mode == "move"
        assert vp.axis_lock == "x"

        # 3: Snap combo
        snap_combo = vp.findChild(QComboBox, "Viewport_Grid_Snap")
        assert snap_combo is not None
        snap_combo.setCurrentIndex(1)

        # 4: Space toggle
        space_btn = vp.findChild(QPushButton, "Viewport_Space_Toggle")
        assert space_btn is not None
        space_btn.click()
        assert vp.transform_space == "local"

        # 5: Overlays
        grid_btn = vp.findChild(QToolButton, "Viewport_Overlay_grid")
        assert grid_btn is not None
        grid_btn.click()
        assert vp.overlay_state["grid"] is False

        # 6: Category visibility dropdown action
        vis_btn = vp.findChild(QToolButton, "Viewport_Category_Visibility")
        assert vis_btn is not None
        vis_menu = vis_btn.menu()
        assert vis_menu is not None
        vis_menu.actions()[0].trigger()
        assert vp.category_visibility_state["lights"] is False

        # 7-8: Save bookmark -> persists to doc & populates Viewport_Active_Camera; recall via combo
        bm_btn = vp.findChild(QToolButton, "Viewport_Save_Bookmark")
        assert bm_btn is not None
        bm_btn.click()
        assert "1" in ctx.session.document.substores.engine3d_state.camera_rig.bookmarks

        cam_combo = vp.findChild(QComboBox, "Viewport_Active_Camera")
        preset_combo = vp.findChild(QComboBox, "Viewport_Camera_Bookmarks")
        assert cam_combo is not None
        assert cam_combo.count() >= 2
        cam_combo.activated.emit(1)
        assert preset_combo is not None
        preset_combo.activated.emit(1)
        gui.processEvents()

        decoded_kinds = [
            Wb3dWireCodec.decode_envelope(pkt).inner_kind
            for pkt in host.submitted_commands_fb
            if Wb3dWireCodec.has_wb3d_identifier(pkt)
        ]
        assert CommandPayloadKind.CMD_SET_VIEWPORT_TOOLS in decoded_kinds
        assert CommandPayloadKind.CMD_SET_CAMERA in decoded_kinds

        # Session change refreshes bookmarks in Viewport_Active_Camera
        new_rig = CameraRigDoc(bookmarks={"7": {"label": "主喷泉高空"}})
        new_env = msgspec.structs.replace(ctx.session.document.substores.engine3d_state, camera_rig=new_rig)
        new_sub = msgspec.structs.replace(ctx.session.document.substores, engine3d_state=new_env)
        ctx.session.replace_document(msgspec.structs.replace(ctx.session.document, substores=new_sub), label="load bm")
        gui.processEvents()
        assert cam_combo.findData("bookmark:7") >= 0
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        gui.processEvents()


# =============================================================================
# BUG-UI-10: Dispatch Blend Collapse, Ghost Pruning, Chase Stop & Live Capture
# =============================================================================


@pytest.mark.gui
def test_bug_ui_10_dispatch_blend_collapse_ghosts_chase_and_live_capture(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    prof = FixtureProfile(id="p_disp", name="Disp", channels=("dimmer", "pump"))
    fx = FixtureInstance(id="fx_d1", def_id="p_disp", name="D1", universe=1, start_channel=1)
    ctx.session.replace_document(
        msgspec.structs.replace(ctx.session.document, fixture_profiles=(prof,), fixtures=(fx,)),
        label="setup dispatch",
    )
    ch_vals, ch_mask = _sample_channel_payload(1, 210, 2, 165)
    ctx.mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=ch_vals,
            active_mask=ch_mask,
            mix_mode=MixMode.DIRECT,
            source_id="prog_capture",
        )
    )

    panel = DispatchPanel(ctx)
    try:
        panel.resize(760, 520)
        panel.show()
        gui.processEvents()

        # 1: add_scene_requested signal from SceneGridWidget captures live mixed channels
        panel.view_model.add_scene("Manual", channel_values={"dimmer": 120})
        grid = panel.findChild(SceneGridWidget)
        assert grid is not None
        name_edit = grid.findChild(QLineEdit)
        assert name_edit is not None
        name_edit.setText("LiveCap")
        add_btn = next((b for b in grid.findChildren(QPushButton) if b.text() == "新建场景"), None)
        assert add_btn is not None
        add_btn.click()
        gui.processEvents()
        captured = next((s for s in panel.view_model.scenes() if s.name == "LiveCap"), None)
        assert captured is not None
        assert captured.channel_values.get("dimmer") == 210
        assert captured.channel_values.get("pump") == 165

        # 2: Expand blend pad -> scrub -> collapse clears latched DMX preview
        panel.set_blend_pad_expanded(True)
        gui.processEvents()
        assert set(panel.blend_pad.corners().keys()) == {"tl", "tr"}
        panel.blend_pad.scrub_puck(0.5, 0.5)
        ctx.mixer.mix_universe(1)
        assert ctx.mixer.channel_owners(1)[0]  # active owners present

        panel.set_blend_pad_expanded(False)
        gui.processEvents()
        # Effect layer cleared after collapse; only programmer remains
        owners_after = ctx.mixer.channel_owners(1)[0]
        assert DmxLayerId.EFFECT not in owners_after

        # 3: Deleting scene prunes ghost corner from Blend Pad and stops Chase when empty
        scenes = list(panel.view_model.scenes())
        panel.view_model.start_chase()
        chase_timers = list(panel.findChildren(QTimer))
        for sc in scenes:
            panel.view_model.delete_scene(sc.scene_id)
        gui.processEvents()
        assert panel.blend_pad.corners() == {}
        assert panel.view_model.chase().running is False
        assert not any(t.isActive() for t in chase_timers)
    finally:
        panel.close()
        panel.deleteLater()
        ctx.close()
        gui.processEvents()


# =============================================================================
# BUG-UI-12: Five Broken / Unsafe Dialogs Fixed
# =============================================================================


@pytest.mark.gui
def test_bug_ui_12_all_five_dialogs_preload_save_merge_and_thread_safety(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    reg = WorkspaceRegistry()
    discover_and_register_panels(reg, ctx)
    prof = FixtureProfile(id="p1", name="P1", channels=("dimmer",))
    fx = FixtureInstance(id="fx_1", def_id="p1", name="Pump1", universe=1, start_channel=1)
    trk = Track(
        id="trk_keep",
        name="Keep Track",
        kind=TrackKind.DMX,
        clips=(
            Clip(
                id="c1",
                track_id="trk_keep",
                timing=ClipTiming(start_time=0.0, duration=2.0),
                metadata=ClipMetadata(label="Stay"),
            ),
        ),
    )
    fills = ({"id": "custom_vf", "position": [1.0, 2.0, 3.0], "intensity": 4.2, "enabled": True},)
    env_doc = Environment3DDoc(
        visual_mode=Visual3DMode.FANTASY_AAA,
        environment_art={"fog_source": "stage_haze", "cloud_altitude_km": 2.2},
        virtual_fill_points=fills,
    )
    ctx.session.replace_document(
        msgspec.structs.replace(
            ctx.session.document,
            fixture_profiles=(prof,),
            fixtures=(fx,),
            tracks=(trk,),
            substores=msgspec.structs.replace(ctx.session.document.substores, engine3d_state=env_doc),
        ),
        label="seed dialogs",
    )
    ctx.selection.set_fixtures(("fx_1",))
    win = MainWindow(ctx, registry=reg)
    try:
        win.show()
        gui.processEvents()

        # (1) HydraulicNetworkDialog preloads & persists spec on accept
        hdlg = win.open_hydraulic_dialog(exec_modal=False)
        hdlg._inputs_edit.setText("pump_a, pump_b")
        hdlg._pipe_loss.setValue(0.35)
        hdlg._alc_chk.setChecked(True)
        hdlg.accept()
        hdlg.close()
        hdlg.deleteLater()
        hdlg2 = win.open_hydraulic_dialog(exec_modal=False)
        loaded_spec = hdlg2.build_spec()
        assert loaded_spec.water_input_ids == ("pump_a", "pump_b")
        assert loaded_spec.pipe_loss == pytest.approx(0.35)
        assert loaded_spec.alc_enabled is True
        hdlg2.close()
        hdlg2.deleteLater()

        # (2) SettingsDialog loads & saves shortcuts + live applies on MainWindow
        sdlg = win.open_settings_dialog(exec_modal=False)
        item0 = sdlg._shortcut_table.item(0, 1)
        assert item0 is not None
        item0.setText("Ctrl+Alt+M")
        sdlg.accept()
        sdlg.close()
        sdlg.deleteLater()
        assert ctx.settings.get("shortcuts")["toggle_ui_mode"] == "Ctrl+Alt+M"
        assert win.shortcut_manager.shortcut_sequences("workspace.toggle_ui_mode") == ("Ctrl+Alt+M",)
        sdlg2 = win.open_settings_dialog(exec_modal=False)
        item2 = sdlg2._shortcut_table.item(0, 1)
        assert item2 is not None
        assert item2.text() == "Ctrl+Alt+M"
        sdlg2.close()
        sdlg2.deleteLater()

        # (3) Environment3DDialog routes through dx12_viewport & preserves virtual_fill_points/fog_source
        edlg = win.open_environment_3d_dialog(exec_modal=False)
        edlg._mode_combo.setCurrentIndex(2)
        edlg._kuwahara_chk.setChecked(True)
        edlg.apply_changes()
        edlg.close()
        edlg.deleteLater()
        assert win.dx12_viewport is not None
        assert win.dx12_viewport.visual_mode == Visual3DMode.ANIME_GENSHIN
        assert win.dx12_viewport.soft_kuwahara is True
        saved_env = ctx.session.document.substores.engine3d_state
        assert saved_env.environment_art["fog_source"] == "stage_haze"
        assert saved_env.virtual_fill_points[0]["id"] == "custom_vf"
        assert saved_env.virtual_fill_points[0]["position"] == [1.0, 2.0, 3.0]

        # (4) SafetyInterlockDialog preloads rules & preserves on reopen+Accept
        r1 = SafetyInterlockRule(
            rule_id="r1",
            name="SafePump",
            universe=1,
            start_channel=0,
            num_channels=2,
            min_values=(0.0, 0.0),
            max_values=(255.0, 255.0),
            max_change_rate=(255.0, 255.0),
            safe_default=(0.0, 0.0),
        )
        idlg1 = SafetyInterlockDialog(ctx, rules=(r1,), parent=win)
        idlg1._save_and_accept()
        idlg1.close()
        idlg1.deleteLater()

        idlg2 = win.open_safety_interlock_dialog(exec_modal=False)
        assert len(idlg2.rules) == 1
        assert idlg2.rules[0].name == "SafePump"
        idlg2._save_and_accept()
        idlg2.close()
        idlg2.deleteLater()

        idlg3 = win.open_safety_interlock_dialog(exec_modal=False)
        assert len(idlg3.rules) == 1
        idlg3.close()
        idlg3.deleteLater()

        # (5) CodecImportDialog snapshots codec_id safely on GUI thread & merges fixture-library imports
        csv_doc = ProjectDocument(
            fixture_profiles=(
                FixtureProfile(id="csv_p", name="CsvBeam", channel_count=4, channels=("dimmer", "R", "G", "B")),
            ),
            fixtures=(
                FixtureInstance(id="fx_csv_qthread", def_id="csv_p", name="CsvQThread", universe=1, start_channel=20),
            ),
        )
        csv_path = tmp_path / "extra_patch.csv"
        csv_path.write_bytes(PatchCsvCodec().encode(csv_doc).payload)

        cdlg = CodecImportDialog(ctx, parent=win, initial_codec_id="patch-csv")
        cdlg._path_edit.setText(str(csv_path))

        def _dismiss_summary() -> None:
            for w in gui.topLevelWidgets():
                if w.objectName() == "codec_summary_dialog":
                    w.accept()

        dismiss_timer = QTimer()
        dismiss_timer.setInterval(20)
        dismiss_timer.timeout.connect(_dismiss_summary)
        dismiss_timer.start()
        try:
            cdlg.start_import()
            for _ in range(150):
                gui.processEvents()
                if cdlg.last_result is not None and cdlg.result() == int(QDialog.DialogCode.Accepted):
                    break
                QTest.qWait(20)
        finally:
            dismiss_timer.stop()

        assert cdlg.last_result is not None
        assert cdlg.result() == int(QDialog.DialogCode.Accepted)
        # Existing show track preserved AND new CSV fixture merged
        assert len(get_document_tracks(ctx.session.document)) == 1
        assert any(f.id == "fx_1" for f in ctx.session.document.fixtures)
        assert any(f.name.startswith("CsvBeam") for f in ctx.session.document.fixtures)
        cdlg.close()
        cdlg.deleteLater()

        # Also verify direct _on_imported merge guard
        cdlg2 = CodecImportDialog(ctx, parent=win, initial_codec_id="patch-csv")
        incoming_fx = FixtureInstance(id="fx_csv_2", def_id="p1", name="CsvSpot", universe=1, start_channel=10)
        incoming_doc = msgspec.structs.replace(ctx.session.document, fixtures=(incoming_fx,), tracks=())
        res = CodecImportResult(document=incoming_doc, imported_fixtures=1, imported_tracks=0)
        QTimer.singleShot(25, _dismiss_summary)
        cdlg2._on_imported(res, codec_id="patch-csv")
        gui.processEvents()
        assert len(get_document_tracks(ctx.session.document)) == 1
        assert any(f.id == "fx_csv_2" for f in ctx.session.document.fixtures)
        cdlg2.close()
        cdlg2.deleteLater()
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        gui.processEvents()


# =============================================================================
# BUG-UI-18: Panel closeEvent Propagation, Minimal Hide & Timer Lifecycle
# =============================================================================


@pytest.mark.gui
def test_bug_ui_18_panel_close_events_and_timer_lifecycle(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    try:
        # 1: All 9 fixed panel classes accept/propagate closeEvent cleanly
        for panel_cls in (
            DispatchPanel,
            ProgrammerPanel,
            JoystickPanel,
            ModifierStudioPanel,
            EffectBrowserPanel,
            Scene3DObjectsPanel,
            Scene3DPropertiesPanel,
            Scene3DLibraryPanel,
            ProgrammePanel,
        ):
            w = panel_cls(ctx)
            w.show()
            gui.processEvents()
            assert w.close() is True
            w.deleteLater()
        gui.processEvents()

        # 2: MinimalTimelinePanel stops hold timer & closes radial wheel on hideEvent
        mtl = MinimalTimelinePanel(ctx)
        mtl.resize(900, 360)
        mtl.show()
        gui.processEvents()
        mtl.view_model.radial.open_primary("c_dummy", 100.0, 100.0)
        assert mtl.view_model.radial.is_open is True
        mtl.hide()
        gui.processEvents()
        assert mtl.view_model.radial.is_open is False
        assert not any(t.isActive() for t in mtl.findChildren(QTimer))
        mtl.close()
        mtl.deleteLater()

        # 3: TopViewPanel pauses telemetry timer when hidden and starts when shown
        tv = TopViewPanel(ctx, enable_wgpu=False)
        tv_timers = tv.findChildren(QTimer)
        assert tv_timers
        assert not any(t.isActive() for t in tv_timers)
        tv.show()
        gui.processEvents()
        assert any(t.isActive() for t in tv_timers)
        tv.hide()
        gui.processEvents()
        assert not any(t.isActive() for t in tv_timers)
        tv.close()
        tv.deleteLater()

        # 4: SpatialChoreographyPanel routes canvas Space key through panel play toggle
        sp = SpatialChoreographyPanel(ctx)
        sp.resize(700, 500)
        sp.show()
        gui.processEvents()
        sp.canvas.setFocus()
        sp_timers = sp.findChildren(QTimer)
        assert sp.vm.playing is False
        assert not any(t.isActive() for t in sp_timers)

        QTest.keyClick(sp.canvas, Qt.Key.Key_Space)
        gui.processEvents()
        assert sp.vm.playing is True
        assert any(t.isActive() for t in sp_timers)

        QTest.keyClick(sp.canvas, Qt.Key.Key_Space)
        gui.processEvents()
        assert sp.vm.playing is False
        assert not any(t.isActive() for t in sp_timers)
        sp.close()
        sp.deleteLater()
        gui.processEvents()
    finally:
        ctx.close()
