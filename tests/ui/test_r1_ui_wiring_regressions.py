"""Round 1 UI Wiring Regression Suite (BUG-UI-01 through BUG-UI-06).

Runs against real `create_application_context()` and both bundled `.dmxt` showfiles
(`examples/to_the_moon_fountain.dmxt` and `examples/waterscreen_arc_cinema.dmxt`).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import msgspec
import pytest

from wubaiji.application.commands import (
    Command,
    find_clip_in_tracks,
    get_document_tracks,
)
from wubaiji.application.context import create_application_context
from wubaiji.domain.enums import PlaybackState, TrackKind
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming
from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind, Wb3dWireCodec
from wubaiji.ports.fakes import FakeDmxTransport, FakeRender3DHost
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.panels.audio.viewmodel import (
    AudioBridgeViewModel,
    AudioModDrawViewModel,
    AudioSourceViewModel,
)
from wubaiji.ui.panels.clip_studio.viewmodel import (
    ClipStudioViewModel,
    UpdateClipSubstructCommand,
)
from wubaiji.ui.panels.dispatch.viewmodel import DispatchViewModel
from wubaiji.ui.panels.effects.viewmodel import EffectBrowserViewModel
from wubaiji.ui.panels.linker.viewmodel import LinkerViewModel
from wubaiji.ui.panels.matrix.viewmodel import MatrixSlideshowViewModel
from wubaiji.ui.panels.minimal._vm_curves import ParameterLanesViewModel
from wubaiji.ui.panels.minimal._vm_scene_vault import SceneVaultViewModel
from wubaiji.ui.panels.minimal._vm_studio import UnifiedStudioViewModel
from wubaiji.ui.panels.minimal._vm_types import MinimalDocumentMutationCommand
from wubaiji.ui.panels.minimal.viewmodel import MinimalTimelineViewModel
from wubaiji.ui.panels.modifier.viewmodel import ModifierStudioViewModel
from wubaiji.ui.panels.network.viewmodel import MonitorViewModel, NetworkViewModel
from wubaiji.ui.panels.patch.viewmodel import FixtureGroupViewModel, PatchViewModel
from wubaiji.ui.panels.programme.viewmodel import ProgrammeViewModel
from wubaiji.ui.panels.programmer.viewmodel import ProgrammerViewModel
from wubaiji.ui.panels.route.viewmodel import RouteAnimatorViewModel
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.spatial.viewmodel import SpatialChoreographyViewModel
from wubaiji.ui.panels.timeline._vm_types import DocumentMutationCommand
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel
from wubaiji.ui.panels.topview.viewmodel import TopViewViewModel

REPO_ROOT = Path(__file__).resolve().parents[2]
SHOW_MOON = REPO_ROOT / "examples" / "to_the_moon_fountain.dmxt"
SHOW_WATERSCREEN = REPO_ROOT / "examples" / "waterscreen_arc_cinema.dmxt"


def _make_ctx(tmp_path: Path) -> Any:
    return create_application_context(
        load_builtins=True,
        use_native_adapters=False,
        render_host=FakeRender3DHost(),
        dmx_transport=FakeDmxTransport(),
        settings_path=tmp_path / "settings.json",
    )


def _first_clip_id(doc: Any) -> str:
    for track in get_document_tracks(doc):
        if track.clips:
            return track.clips[0].id
    return ""


# =============================================================================
# BUG-UI-01: Command.apply on Timeline, ClipStudio & Minimal Mode commands
# =============================================================================


@pytest.mark.unit
def test_bug_ui_01_timeline_clipstudio_and_minimal_commands_apply_and_undo(tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    try:
        ctx.session.open_file(SHOW_WATERSCREEN)
        doc0 = ctx.session.document

        assert isinstance(DocumentMutationCommand(label="t", document=doc0), Command)
        assert isinstance(
            UpdateClipSubstructCommand(clip_id="c", section="timing", label="u", document=doc0),
            Command,
        )
        assert isinstance(MinimalDocumentMutationCommand(label="m", document=doc0), Command)

        # Timeline edits dispatch cleanly through real CommandBus + Undo/Redo
        tl_vm = TimelineViewModel(ctx)
        before_track_count = len(tl_vm.tracks)
        added_track = tl_vm.add_track(TrackKind.DMX, "R1 Regression Track")
        assert len(tl_vm.tracks) == before_track_count + 1
        assert any(t.id == added_track.id for t in tl_vm.tracks)
        assert tl_vm.toggle_mute(added_track.id) is True
        assert next(t for t in tl_vm.tracks if t.id == added_track.id).muted is True
        assert ctx.commands.undo() is not None
        assert next(t for t in tl_vm.tracks if t.id == added_track.id).muted is False
        assert ctx.commands.redo() is not None
        assert next(t for t in tl_vm.tracks if t.id == added_track.id).muted is True

        # ClipStudio edits dispatch cleanly through real CommandBus (honoring EDGE-03 & R131!)
        clip_id = _first_clip_id(ctx.session.document)
        assert clip_id
        ctx.selection.set_clips((clip_id,))
        cs_vm = ClipStudioViewModel(ctx)
        assert cs_vm.active_clip_id == clip_id

        orig_clip = cs_vm.active_clip
        assert orig_clip is not None
        updated_timing = cs_vm.update_timing(duration=orig_clip.duration + 1.5, playback_rate=1.25)
        assert updated_timing is not None
        assert updated_timing.timing.playback_rate == pytest.approx(1.25)

        updated_lt = cs_vm.update_light_tracking(enabled=True, max_brightness=0)
        assert updated_lt is not None
        assert updated_lt.light_tracking.enabled is True
        assert updated_lt.light_tracking.max_brightness == 0

        updated_post = cs_vm.update_motor_and_precharge(precharge_enabled=True, precharge_lead_ms=0.0)
        assert updated_post is not None
        assert updated_post.post.precharge_enabled is True
        assert updated_post.post.precharge_lead_ms == pytest.approx(0.0)

        assert ctx.commands.undo() is not None
        assert cs_vm.active_clip is not None
        assert cs_vm.active_clip.post.precharge_enabled == orig_clip.post.precharge_enabled

        # MinimalTimeline edits also dispatch valid Command through real CommandBus
        min_vm = MinimalTimelineViewModel(ctx)
        ph = min_vm.create_placeholder(added_track.id, 1.0, 3.0)
        assert ph is not None
        _, found_ph = find_clip_in_tracks(get_document_tracks(ctx.session.document), ph.id)
        assert found_ph is not None

        min_vm.dispose()
        cs_vm.dispose()
        tl_vm.dispose()
    finally:
        ctx.close()


# =============================================================================
# BUG-UI-02: End-to-End Show Open / Play -> DX12 3D & Hardware DMX Runtime Driver
# =============================================================================


@pytest.mark.gui
def test_bug_ui_02_show_open_play_drives_dx12_scene_and_live_dmx(gui: Any, tmp_path: Path) -> None:
    from PySide6.QtTest import QTest

    from wubaiji.ui.shell.main_window import MainWindow

    ctx = _make_ctx(tmp_path)
    win = MainWindow(ctx)
    try:
        assert win.runtime_driver.is_running is True
        assert win.runtime_driver.interval_ms == 25

        def wait_for_scene() -> None:
            deadline = time.monotonic() + 10
            while win.runtime_driver.scene_pending and time.monotonic() < deadline:
                QTest.qWait(10)
            assert not win.runtime_driver.scene_pending

        # 1. Open to_the_moon_fountain.dmxt -> CmdConfigureScene pushed to render3d
        initial_cmds = len(ctx.render3d.submitted_commands_fb)
        ctx.session.open_file(SHOW_MOON)
        wait_for_scene()
        assert len(ctx.render3d.submitted_commands_fb) > initial_cmds
        decoded_moon = Wb3dWireCodec.decode_envelope(ctx.render3d.submitted_commands_fb[-1])
        assert decoded_moon.inner_kind == CommandPayloadKind.CMD_CONFIGURE_SCENE
        assert decoded_moon.data.get("scene_token") == "main"
        assert len(decoded_moon.data["fixtures"]) == 1356
        assert len(ctx.render3d.published_clocks) >= 1

        # 2. Open waterscreen_arc_cinema.dmxt -> fresh CmdConfigureScene pushed
        after_moon_cmds = len(ctx.render3d.submitted_commands_fb)
        ctx.session.open_file(SHOW_WATERSCREEN)
        wait_for_scene()
        assert len(ctx.render3d.submitted_commands_fb) > after_moon_cmds
        decoded_ws = Wb3dWireCodec.decode_envelope(ctx.render3d.submitted_commands_fb[-1])
        assert decoded_ws.inner_kind == CommandPayloadKind.CMD_CONFIGURE_SCENE
        assert len(decoded_ws.data["fixtures"]) == 64

        # 3. DX12 bridge activation / render host attach re-pushes CmdConfigureScene
        assert win.dx12_viewport is not None
        before_attach = len(ctx.render3d.submitted_commands_fb)
        win.dx12_viewport.attach_render_host(ctx.render3d)
        wait_for_scene()
        assert len(ctx.render3d.submitted_commands_fb) > before_attach

        # 4. Play advances playhead via 40Hz runtime driver, flushes hardware DMX, pushes 3D frames & clock
        ctx.dmx_transport.sent_frames.clear()
        ctx.render3d.pushed_dmx.clear()
        ctx.render3d.published_clocks.clear()

        win._toggle_play_pause()
        assert ctx.playback.telemetry().state == PlaybackState.PLAYING

        # Deterministic step ticks + real Qt event loop wait to prove 25ms QTimer fires live
        for _ in range(4):
            win.runtime_driver.tick(dt_s=0.025)
        QTest.qWait(70)
        gui.processEvents()

        telem = ctx.playback.telemetry()
        assert telem.position_s >= 0.1
        assert len(ctx.dmx_transport.sent_frames) >= 1
        assert len(ctx.render3d.pushed_dmx) >= 1
        assert any(meta["playing"] for _, _, meta in ctx.render3d.pushed_dmx)
        assert any(playing and pos_us > 0 for _, _, _, pos_us, playing in ctx.render3d.published_clocks)

        # Stop cleanly resets playback state
        win._stop_playback()
        assert ctx.playback.telemetry().state == PlaybackState.IDLE
    finally:
        win.close()
        assert win.runtime_driver.is_running is False
        ctx.close()


# =============================================================================
# BUG-UI-03: Canonical SelectionStore API across Shell + Panels
# =============================================================================


@pytest.mark.gui
def test_bug_ui_03_selection_store_canonical_api_cross_panel_sync(gui: Any, tmp_path: Path) -> None:
    from wubaiji.ui.shell.main_window import MainWindow

    ctx = _make_ctx(tmp_path)
    ctx.session.open_file(SHOW_WATERSCREEN)
    win = MainWindow(ctx)
    scene3d_vm = Scene3DViewModel(ctx)
    prog_vm = ProgrammerViewModel(ctx)
    eff_vm = EffectBrowserViewModel(ctx)
    top_vm = TopViewViewModel(ctx)
    spatial_vm = SpatialChoreographyViewModel(ctx)
    tl_vm = TimelineViewModel(ctx)
    cs_vm = ClipStudioViewModel(ctx)
    mod_vm = ModifierStudioViewModel(ctx)
    studio_vm = UnifiedStudioViewModel(ctx)
    min_vm = MinimalTimelineViewModel(ctx)
    try:
        # 1. MainWindow Select All -> canonical SelectionStore.set_fixtures
        win._action_select_all_fixtures()
        all_fids = tuple(fx.id for fx in ctx.session.document.fixtures)
        assert len(all_fids) == 64
        assert ctx.selection.fixture_ids == all_fids
        assert studio_vm.selected_fixture_ids == all_fids
        assert prog_vm.selected_fixture_ids() == all_fids
        assert tuple(top_vm.selected_ids) == all_fids
        assert tuple(spatial_vm.selected_ids) == all_fids

        # 2. Scene3D select_fixtures -> propagates everywhere via canonical set_fixtures / fixture_ids
        subset = all_fids[:3]
        scene3d_vm.select_fixtures(subset)
        assert ctx.selection.fixture_ids == subset
        assert prog_vm.selected_fixture_ids() == subset
        assert studio_vm.selected_fixture_ids == subset
        assert tuple(top_vm.selected_ids) == subset
        assert tuple(spatial_vm.selected_ids) == subset

        # 3. TopView selection -> canonical set_fixtures
        top_subset = [all_fids[4], all_fids[5]]
        top_vm.selected_ids = list(top_subset)
        top_vm._push_selection_store()
        assert ctx.selection.fixture_ids == tuple(top_subset)

        # 4. Clip selection via canonical SelectionStore.set_clips -> Timeline, ClipStudio, Modifier, Minimal
        cid = _first_clip_id(ctx.session.document)
        assert cid
        ctx.selection.set_clips((cid,))
        assert tl_vm.selected_clip_ids == (cid,)
        assert cs_vm.active_clip_id == cid
        assert studio_vm.selected_clip_ids == (cid,)

        mod_vm.add_node("clip_smooth")
        assert mod_vm.apply_to_selected_clip() is True
        _, mod_clip = find_clip_in_tracks(get_document_tracks(ctx.session.document), cid)
        assert mod_clip is not None
        assert len(mod_clip.post.post_process_programs) == 1

        # Minimal placeholder inherits canonical fixture_ids selection
        dmx_track = next(t for t in get_document_tracks(ctx.session.document) if t.kind == TrackKind.DMX)
        ph = min_vm.create_placeholder(dmx_track.id, 10.0, 12.0)
        assert ph is not None
        assert ph.sequential.base_order_fixture_ids == tuple(top_subset)

        # EffectBrowser picks up canonical fixture_ids
        assert tuple(fx.id for fx in eff_vm._target_fixtures()) == tuple(top_subset)
    finally:
        for vm in (scene3d_vm, prog_vm, eff_vm, top_vm, spatial_vm, tl_vm, cs_vm, mod_vm, studio_vm, min_vm):
            vm.dispose()
        win.shutdown()
        win.close()
        ctx.close()


# =============================================================================
# BUG-UI-04: Session Subscription Sync on Open / Undo / Redo & Clean Dispose
# =============================================================================


@pytest.mark.unit
def test_bug_ui_04_all_panel_vms_sync_on_open_undo_redo_and_dispose(tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    ctx.session.open_file(SHOW_MOON)

    dispatch_vm = DispatchViewModel(ctx)
    prog_vm = ProgrammerViewModel(ctx)
    patch_vm = PatchViewModel(session=ctx.session, commands=ctx.commands, events=ctx.events)
    group_vm = FixtureGroupViewModel(session=ctx.session, selection=ctx.selection)
    net_vm = NetworkViewModel(session=ctx.session, mixer=ctx.mixer, transport=ctx.dmx_transport, settings=ctx.settings)
    mon_vm = MonitorViewModel(mixer=ctx.mixer, session=ctx.session)
    aud_src_vm = AudioSourceViewModel(audio_engine=ctx.audio, session=ctx.session, events=ctx.events)
    aud_bridge_vm = AudioBridgeViewModel(session=ctx.session)
    aud_draw_vm = AudioModDrawViewModel(session=ctx.session)
    linker_vm = LinkerViewModel(session=ctx.session)
    mod_vm = ModifierStudioViewModel(ctx)
    eff_vm = EffectBrowserViewModel(ctx)
    route_vm = RouteAnimatorViewModel(ctx)
    spatial_vm = SpatialChoreographyViewModel(ctx)
    vault_vm = SceneVaultViewModel(ctx)
    studio_vm = UnifiedStudioViewModel(ctx)
    matrix_vm = MatrixSlideshowViewModel(ctx)
    top_vm = TopViewViewModel(ctx)
    ai_vm = AIViewModel(
        ai_registry=ctx.ai_registry,
        ai_service=ctx.ai,
        session=ctx.session,
        undo=ctx.undo,
        settings=ctx.settings,
    )
    lanes_vm = ParameterLanesViewModel(ctx)

    all_vms: tuple[Any, ...] = (
        dispatch_vm,
        prog_vm,
        patch_vm,
        group_vm,
        net_vm,
        mon_vm,
        aud_src_vm,
        aud_bridge_vm,
        aud_draw_vm,
        linker_vm,
        mod_vm,
        eff_vm,
        route_vm,
        spatial_vm,
        vault_vm,
        studio_vm,
        matrix_vm,
        top_vm,
        ai_vm,
        lanes_vm,
    )
    notifications: dict[str, int] = {type(vm).__name__: 0 for vm in all_vms}

    def _bump(name: str) -> None:
        notifications[name] += 1

    for vm in all_vms:
        name = type(vm).__name__
        if hasattr(vm, "subscribe"):
            vm.subscribe(lambda n=name: _bump(n))
        elif hasattr(vm, "add_listener"):
            vm.add_listener(lambda n=name: _bump(n))

    try:
        # 1. Populate project-specific state across substores while Project A (Moon) is open
        assert len(patch_vm.document.fixtures) == 1356
        dispatch_vm.add_scene("Moon Scene")
        prog_vm.save_cue("Moon Cue")
        aud_bridge_vm.add_band_route(band_index=1, target_domain="lighting")
        aud_draw_vm.begin_stroke(0.0, 0.2)
        aud_draw_vm.extend_stroke(1.0, 0.9)
        aud_draw_vm.end_stroke()
        aud_draw_vm.commit_to_document()
        linker_vm.set_linker_enabled(False)
        linker_vm.add_link_rule(linker_vm.list_link_presets()[0].id, name="Moon Link")
        mod_vm.add_node("clip_smooth")
        eff_vm.toggle_favorite("preset_moon_fav")
        spatial_vm.add_rail(((0.0, 0.0, 0.0), (2.0, 0.0, 0.0)), name="Moon Rail")
        spatial_vm.bake_to_timeline(duration_s=0.25)

        assert len(dispatch_vm.scenes()) == 1
        assert len(prog_vm.cues()) == 1
        assert len(aud_bridge_vm.list_band_routes()) == 1
        assert len(aud_draw_vm.strokes) == 1
        assert linker_vm.linker_enabled is False
        assert len(linker_vm.list_link_rules()) == 1
        assert len(mod_vm.nodes()) == 1
        assert "preset_moon_fav" in eff_vm.favorites()
        assert len(spatial_vm.rails) == 1

        # 2. Switch to Project B (Waterscreen) via File -> Open: zero stale cross-project state!
        for k in notifications:
            notifications[k] = 0

        ctx.session.open_file(SHOW_WATERSCREEN)

        assert len(patch_vm.document.fixtures) == 64
        assert len(group_vm.list_fixtures()) == 64
        assert len(dispatch_vm.scenes()) == 0
        assert len(prog_vm.cues()) == 0
        assert len(aud_bridge_vm.list_band_routes()) == 0
        assert len(aud_draw_vm.strokes) == 0
        assert linker_vm.linker_enabled is True
        assert len(linker_vm.list_link_rules()) == 0
        assert len(mod_vm.nodes()) == 0
        assert "preset_moon_fav" not in eff_vm.favorites()
        assert len(spatial_vm.rails) == 0
        assert len(route_vm.nodes) == 64
        assert len(matrix_vm.cells) == 64
        assert {r.universe for r in net_vm.routes} == {fx.universe for fx in ctx.session.document.fixtures}

        for name, count in notifications.items():
            assert count >= 1, f"{name} did not notify on File -> Open!"

        # 3. Verify Undo/Redo external sync on substore-backed VMs
        dispatch_vm.add_scene("Waterscreen Cue")
        assert len(dispatch_vm.scenes()) == 1
        assert ctx.commands.undo() is not None
        assert len(dispatch_vm.scenes()) == 0
        assert ctx.commands.redo() is not None
        assert len(dispatch_vm.scenes()) == 1

        mod_vm.add_node("signal_gain")
        assert len(mod_vm.nodes()) == 1
        assert ctx.commands.undo() is not None
        assert len(mod_vm.nodes()) == 0
        assert ctx.commands.redo() is not None
        assert len(mod_vm.nodes()) == 1

        # 4. Dispose all VMs and verify zero dangling callbacks fire on subsequent session changes
        for vm in all_vms:
            vm.dispose()
        for k in notifications:
            notifications[k] = 0
        ctx.session.new_project("Clean After Dispose")
        assert all(count == 0 for count in notifications.values())
    finally:
        ctx.close()


# =============================================================================
# BUG-UI-05: Bake-to-Timeline visibility & Programme switch flush
# =============================================================================


@pytest.mark.unit
def test_bug_ui_05_bake_to_timeline_visible_and_preserved_across_programme_switch(tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    ctx.session.open_file(SHOW_WATERSCREEN)
    tl_vm = TimelineViewModel(ctx)
    prog_vm = ProgrammeViewModel(ctx)
    matrix_vm = MatrixSlideshowViewModel(ctx)
    route_vm = RouteAnimatorViewModel(ctx)
    spatial_vm = SpatialChoreographyViewModel(ctx)
    mod_vm = ModifierStudioViewModel(ctx)
    eff_vm = EffectBrowserViewModel(ctx)
    disp_vm = DispatchViewModel(ctx)
    try:
        orig_prog_id = prog_vm.active_program_id()
        assert orig_prog_id == "prog-waterscreen"

        # Bake clips from Matrix, Route, Spatial, Effects, Dispatch
        presets = eff_vm.filtered_presets()
        assert presets
        eff_vm.select_preset(presets[0].preset_id)
        c_matrix = matrix_vm.bake_to_timeline(start_time_s=1.0, duration_s=0.5)
        c_route = route_vm.bake_to_timeline(start_time_s=2.0, duration_s=0.5, sample_rate_hz=10.0)
        c_spatial = spatial_vm.bake_to_timeline(start_time_s=3.0, duration_s=0.5, sample_rate_hz=10.0)
        c_effect = eff_vm.bake_to_timeline(start_time=4.0, duration=0.5, sample_rate_hz=10.0)
        scene = disp_vm.add_scene("Stage Drop", duration_s=1.0)
        c_disp = disp_vm.drop_scene_to_timeline(scene.scene_id, start_time=5.0)

        baked_ids = [c.id for c in (c_matrix, c_route, c_spatial, c_effect, c_disp) if c is not None]
        assert len(baked_ids) == 5

        # Apply ModifierStudio chain onto the baked Matrix clip
        assert c_matrix is not None
        ctx.selection.set_clips((c_matrix.id,))
        mod_vm.add_node("clip_smooth")
        assert mod_vm.apply_to_selected_clip() is True

        # Every baked clip is IMMEDIATELY visible on TimelineViewModel.tracks & active_program().tracks
        tl_clip_ids = {c.id for tr in tl_vm.tracks for c in tr.clips}
        active_prog = ctx.session.document.active_program()
        assert active_prog is not None
        prog_clip_ids = {c.id for tr in active_prog.tracks for c in tr.clips}
        for bid in baked_ids:
            assert bid in tl_clip_ids, f"Baked clip {bid} invisible in TimelineViewModel!"
            assert bid in prog_clip_ids, f"Baked clip {bid} missing from active_program().tracks!"

        # Also simulate a direct root `doc.tracks` edit to verify Programme switch flushes it back!
        direct_clip = Clip(
            id="clip_direct_root_flush",
            track_id=ctx.session.document.tracks[0].id,
            timing=ClipTiming(start_time=6.0, duration=1.0, source_duration=1.0),
            metadata=ClipMetadata(label="Direct Root Edit"),
        )
        root_tracks = list(ctx.session.document.tracks)
        root_tracks[0] = msgspec.structs.replace(root_tracks[0], clips=(*root_tracks[0].clips, direct_clip))
        ctx.session.replace_document(
            msgspec.structs.replace(ctx.session.document, tracks=tuple(root_tracks)),
            label="Direct root track edit",
        )

        # Create a second programme (switches away) and switch back to original programme
        prog2 = prog_vm.create_program("Act 2")
        assert prog_vm.active_program_id() == prog2.program_id
        act2_tracks = tl_vm.tracks
        assert len(act2_tracks) == 0

        assert prog_vm.activate_program(orig_prog_id) is True
        assert prog_vm.active_program_id() == orig_prog_id

        restored_tracks = tl_vm.tracks
        restored_ids = {c.id for tr in restored_tracks for c in tr.clips}
        for bid in (*baked_ids, direct_clip.id):
            assert bid in restored_ids, f"Clip {bid} lost after Programme switch!"

        _, restored_matrix = find_clip_in_tracks(tl_vm.tracks, c_matrix.id)
        assert restored_matrix is not None
        assert len(restored_matrix.post.post_process_programs) == 1
    finally:
        for vm in (tl_vm, prog_vm, matrix_vm, route_vm, spatial_vm, mod_vm, eff_vm, disp_vm):
            vm.dispose()
        ctx.close()


# =============================================================================
# BUG-UI-06: Boat Oarsmen "应用队形" button click must never pass bool as kind
# =============================================================================


@pytest.mark.gui
def test_bug_ui_06_spatial_inspector_apply_formation_click_no_crash(gui: Any, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QPushButton

    from wubaiji.ui.panels.spatial.inspector import SpatialInspector

    ctx = _make_ctx(tmp_path)
    ctx.session.open_file(SHOW_WATERSCREEN)
    vm = SpatialChoreographyViewModel(ctx)
    inspector = SpatialInspector(vm)
    try:
        assert vm.formation_kind == "circle_formation"

        apply_btn = next(b for b in inspector.findChildren(QPushButton) if b.text() == "应用队形")
        bake_btn = next(b for b in inspector.findChildren(QPushButton) if b.text() == "烘焙到时间线")

        # Clicking "应用队形" emits clicked(False); must NOT crash or corrupt formation_kind!
        apply_btn.click()
        gui.processEvents()
        assert vm.formation_kind == "circle_formation"
        assert len(vm.live_poses) == 64

        # Even direct bool invocation must never corrupt formation_kind
        apply_fn: Any = vm.apply_formation
        poses = apply_fn(False)
        assert vm.formation_kind == "circle_formation"
        assert len(poses) == 64

        # Explicit valid string kind still switches formation cleanly
        poses_star = vm.apply_formation(kind="star")
        assert vm.formation_kind == "star"
        assert len(poses_star) == 64

        # Clicking "烘焙到时间线" works cleanly and writes visible clip
        before_clips = sum(len(t.clips) for t in get_document_tracks(ctx.session.document))
        bake_btn.click()
        gui.processEvents()
        after_clips = sum(len(t.clips) for t in get_document_tracks(ctx.session.document))
        assert after_clips == before_clips + 1
    finally:
        inspector.close()
        vm.dispose()
        ctx.close()
