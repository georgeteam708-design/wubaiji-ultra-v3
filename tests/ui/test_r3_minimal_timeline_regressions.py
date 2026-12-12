"""Round 3A Minimal Studio & Classic Timeline Regression Suite (BUG-UI-11, BUG-UI-16).

Runs against real `create_application_context()` with visible Windows Qt desktop (`QT_QPA_PLATFORM=windows`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import msgspec
import pytest
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PySide6.QtWidgets import QPushButton, QSlider

from wubaiji.application.commands import find_clip_in_tracks, get_document_tracks
from wubaiji.application.context import create_application_context
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxMixRequest
from wubaiji.domain.effects import ClipPostProgram, CurveMapping, CurvePoint
from wubaiji.domain.enums import DmxLayerId, MixMode, RecordState, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import DispatchDoc, EffectCacheDoc
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipPostConfig, ClipTiming, Track
from wubaiji.ports.fakes import FakeDmxTransport, FakeRender3DHost
from wubaiji.ui.panels.dispatch.scene_grid import SCENE_MIME_TYPE
from wubaiji.ui.panels.dispatch.viewmodel import DispatchViewModel
from wubaiji.ui.panels.minimal import get_panel_descriptors, register_panels
from wubaiji.ui.panels.minimal.minimal_timeline import MinimalTimelinePanel
from wubaiji.ui.panels.minimal.scene_vault import SceneVaultWidget
from wubaiji.ui.panels.minimal.unified_studio import UnifiedStudioPanel
from wubaiji.ui.panels.minimal.viewmodel import (
    SCENE_MIME,
    Rect2D,
    SceneVaultViewModel,
)
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel
from wubaiji.ui.shell.registry import WorkspaceRegistry


def _make_ctx(tmp_path: Path, *, initial_doc: ProjectDocument | None = None) -> Any:
    return create_application_context(
        load_builtins=True,
        use_native_adapters=False,
        initial_document=initial_doc,
        render_host=FakeRender3DHost(),
        dmx_transport=FakeDmxTransport(),
        settings_path=tmp_path / "settings.json",
    )


def _sample_project(*, with_dispatch_entries: tuple[dict[str, Any], ...] = ()) -> ProjectDocument:
    profile = FixtureProfile(
        id="prof_fountain",
        name="RGBW Jet",
        channel_count=5,
        channels=("dimmer", "R", "G", "B", "pump"),
    )
    fx1 = FixtureInstance(id="fx_1", def_id="prof_fountain", name="Jet 1", universe=1, start_channel=1)
    fx2 = FixtureInstance(id="fx_2", def_id="prof_fountain", name="Jet 2", universe=1, start_channel=11)
    clip1 = Clip(
        id="c1",
        track_id="t_dmx",
        timing=ClipTiming(start_time=1.0, duration=4.0, source_duration=4.0),
        metadata=ClipMetadata(label="Main Wave"),
    )
    tracks = (
        Track(id="t_dmx", name="DMX Main", kind=TrackKind.DMX, universes=(1,), clips=(clip1,)),
        Track(id="t_vid", name="Stage Video", kind=TrackKind.VIDEO, universes=()),
    )
    doc = ProjectDocument(
        fixture_profiles=(profile,),
        fixtures=(fx1, fx2),
        tracks=tracks,
    )
    if with_dispatch_entries:
        cache = EffectCacheDoc(entries=with_dispatch_entries)
        disp = DispatchDoc(effect_cache=cache)
        doc = msgspec.structs.replace(doc, substores=msgspec.structs.replace(doc.substores, dispatch_state=disp))
    return doc


def _submit_live_dmx(ctx: Any, ch_values: dict[int, int], *, universe: int = 1) -> None:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for ch, val in ch_values.items():
        buf[ch - 1] = val
        mask[ch - 1] = 1
    ctx.mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=universe,
            channels=bytes(buf),
            active_mask=bytes(mask),
            mix_mode=MixMode.DIRECT,
            source_id="r3_test",
        )
    )


def _mouse_event(
    etype: QEvent.Type,
    pos: QPointF,
    *,
    button: Qt.MouseButton = Qt.MouseButton.LeftButton,
    buttons: Qt.MouseButton = Qt.MouseButton.LeftButton,
    modifiers: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> QMouseEvent:
    return QMouseEvent(etype, pos, pos, button, buttons, modifiers)


# =============================================================================
# BUG-UI-11(1): SceneVault trigger_mode + legacy mode + channel_values/fixture_ids DMX
# =============================================================================


@pytest.mark.unit
def test_bug_ui_11_scene_vault_reads_trigger_mode_and_emits_real_dmx(tmp_path: Path) -> None:
    entries = (
        {
            "id": "sc_flash_doc",
            "name": "Strobe Burst",
            "trigger_mode": "flash",
            "fixture_ids": ["fx_1"],
            "channel_values": {"dimmer": 215, "R": 180, "pump": 160},
        },
        {
            "id": "sc_legacy_doc",
            "name": "Legacy Blue",
            "mode": "latch",
            "channel_values": {"dimmer": 140, "B": 200},
        },
    )
    ctx = _make_ctx(tmp_path, initial_doc=_sample_project(with_dispatch_entries=entries))
    try:
        vault = SceneVaultViewModel(ctx)
        flash_item = vault.get_scene("sc_flash_doc")
        legacy_item = vault.get_scene("sc_legacy_doc")
        assert flash_item is not None
        assert legacy_item is not None

        # Reads canonical "trigger_mode" AND falls back cleanly to legacy "mode"
        assert flash_item.trigger_mode == "flash"
        assert legacy_item.trigger_mode == "latch"
        assert flash_item.fixture_ids == ("fx_1",)

        # Parses channel_values against fixture_ids / doc fixtures into concrete DMX triples
        assert (1, 1, 215) in flash_item.channels
        assert (1, 2, 180) in flash_item.channels
        assert (1, 5, 160) in flash_item.channels
        # Legacy scene with empty fixture_ids applies across both fx_1 (ch 1,4) and fx_2 (ch 11,14)
        assert (1, 1, 140) in legacy_item.channels
        assert (1, 4, 200) in legacy_item.channels
        assert (1, 11, 140) in legacy_item.channels
        assert (1, 14, 200) in legacy_item.channels

        # Triggering flash scene emits real DMX on DmxLayerId.CLIP_PREVIEW; timeout clears it
        tile = Rect2D(0.0, 0.0, 100.0, 40.0)
        vault.pointer_press("sc_flash_doc", 20.0, 20.0, tile)
        outcome = vault.pointer_release(21.0, 20.0)
        assert outcome.action == "flash_press"
        mixed = ctx.mixer.mix_universe(1).channels
        assert mixed[0] == 215
        assert mixed[1] == 180
        assert mixed[4] == 160
        assert vault.on_flash_timeout("sc_flash_doc").action == "flash_release"
        assert ctx.mixer.mix_universe(1).channels[0] == 0

        # Triggering latch scene emits real DMX until toggled off
        vault.pointer_press("sc_legacy_doc", 20.0, 20.0, tile)
        assert vault.pointer_release(21.0, 20.0).action == "activate_click"
        mixed_latch = ctx.mixer.mix_universe(1).channels
        assert mixed_latch[0] == 140
        assert mixed_latch[3] == 200
        assert mixed_latch[10] == 140
        vault.release_all()
        assert ctx.mixer.mix_universe(1).channels[0] == 0
        vault.dispose()
    finally:
        ctx.close()


# =============================================================================
# BUG-UI-11(2) & (3): Shared SceneVault VM, Capture Persistence, Drag-Drop & Master GM
# =============================================================================


@pytest.mark.gui
def test_bug_ui_11_shared_scene_vault_capture_drop_and_master_level(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path, initial_doc=_sample_project())
    reg = WorkspaceRegistry()
    register_panels(reg, ctx)

    # Also verify get_panel_descriptors shares one SceneVaultViewModel per ctx
    descs = {d.descriptor.panel_id: d for d in get_panel_descriptors(ctx)}
    assert descs["scene_vault"].create_view_model() is descs["minimal_timeline"].create_view_model().scene_vault

    vault_widget = reg.create_panel_widget("scene_vault", ctx)
    tl_panel = reg.create_panel_widget("minimal_timeline", ctx)
    assert isinstance(vault_widget, SceneVaultWidget)
    assert isinstance(tl_panel, MinimalTimelinePanel)
    try:
        vault_widget.show()
        tl_panel.resize(720, 320)
        tl_panel.show()
        gui.processEvents()

        # Both Minimal panels share ONE exact doc-backed SceneVaultViewModel
        assert vault_widget.view_model is tl_panel.view_model.scene_vault

        # Set live programmer DMX, then click "捕获当前为新场景"
        _submit_live_dmx(ctx, {1: 220, 2: 150, 5: 190})
        capture_btn = next(b for b in vault_widget.findChildren(QPushButton) if "捕获当前为新场景" in b.text())
        capture_btn.click()
        gui.processEvents()

        scenes = vault_widget.view_model.all_scenes()
        assert len(scenes) == 1
        captured = scenes[0]
        assert captured.channels

        # Persisted straight into document substores so BOTH panels AND a fresh VM see it!
        doc_entries = ctx.session.document.substores.dispatch_state.effect_cache.entries
        assert any(e.get("id") == captured.scene_id for e in doc_entries)
        assert tl_panel.view_model.scene_vault.get_scene(captured.scene_id) is not None
        independent_vm = SceneVaultViewModel(ctx)
        assert independent_vm.get_scene(captured.scene_id) is not None
        independent_vm.dispose()

        # Drag-and-drop captured scene card onto MinimalTimelinePanel canvas inserts a playable clip
        mime = QMimeData()
        mime.setData(SCENE_MIME, captured.scene_id.encode("utf-8"))
        drop_pos = QPointF(tl_panel.view_model.px_per_sec * 6.0, 24.0)
        enter_ev = QDragEnterEvent(
            drop_pos,
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        tl_panel.canvas.dragEnterEvent(enter_ev)
        assert enter_ev.isAccepted()

        drop_ev = QDropEvent(
            drop_pos,
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        tl_panel.canvas.dropEvent(drop_ev)
        assert drop_ev.isAccepted()
        dmx_clips = get_document_tracks(ctx.session.document)[0].clips
        dropped = next((c for c in dmx_clips if c.metadata.scene_id == captured.scene_id), None)
        assert dropped is not None
        assert dropped.frames  # playable DMX frames captured!
        assert dropped.frames[0].data[0] == 220

        # BUG-UI-11(3): SceneVault master slider calls ctx.mixer.set_grand_master cleanly
        master_slider = next(iter(vault_widget.findChildren(QSlider)))
        master_slider.setValue(50)
        gui.processEvents()
        assert ctx.mixer.grand_master() == pytest.approx(0.5)
        ctx.mixer.flush_to_hardware((1,))
        phys = ctx.mixer.physical_snapshot(1)
        assert phys is not None
        assert phys.channels[0] == 110  # 220 * 0.5

        master_slider.setValue(0)
        gui.processEvents()
        assert ctx.mixer.grand_master() == pytest.approx(0.0)
        ctx.mixer.flush_to_hardware((1,))
        phys_zero = ctx.mixer.physical_snapshot(1)
        assert phys_zero is not None
        assert phys_zero.channels[0] == 0

        # External Grand Master updates sync back into SceneVaultViewModel
        ctx.mixer.set_grand_master(0.8)
        assert vault_widget.view_model.master_level == 80
    finally:
        vault_widget.close()
        tl_panel.close()
        ctx.close()


# =============================================================================
# BUG-UI-11(4): UnifiedStudio Curve Editor, Radial/Post Actions & Recorder Wiring
# =============================================================================


@pytest.mark.gui
def test_bug_ui_11_unified_studio_curve_radial_post_and_recorder(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path, initial_doc=_sample_project())
    studio = UnifiedStudioPanel(ctx)
    minimal_tl = MinimalTimelinePanel(ctx)
    classic_tl = TimelinePanel(ctx)
    try:
        studio.show()
        minimal_tl.show()
        classic_tl.show()
        gui.processEvents()

        # 1. UnifiedStudioPanel._curve_editor signal persists edited curve onto selected clip
        ctx.selection.set_clips(("c1",))
        gui.processEvents()
        custom_curve = CurveMapping(
            points=(CurvePoint(0.0, 0.1), CurvePoint(0.5, 0.9), CurvePoint(1.0, 0.2)),
            source="manual",
        )
        studio.curve_editor.set_curve(custom_curve, emit_signal=True)
        gui.processEvents()
        assert studio.view_model.envelope_curve == custom_curve
        _, c1_after_curve = find_clip_in_tracks(get_document_tracks(ctx.session.document), "c1")
        assert c1_after_curve is not None
        assert c1_after_curve.effect.macro_envelopes["macro_1"] == custom_curve

        # Undo reverts curve edit cleanly
        assert ctx.commands.undo() is not None
        _, c1_reverted = find_clip_in_tracks(get_document_tracks(ctx.session.document), "c1")
        assert c1_reverted is not None
        assert "macro_1" not in c1_reverted.effect.macro_envelopes

        # 2. Radial sector actions: "studio", "post", "edit" all execute real handlers
        mt_vm = minimal_tl.view_model
        assert mt_vm.execute_radial_action("c1", "studio") is True
        assert studio.view_model.focused_clip_id == "c1"
        assert "Main Wave" in studio.view_model.status_text

        assert mt_vm.execute_radial_action("c1", "post") is True
        _, c1_post = find_clip_in_tracks(get_document_tracks(ctx.session.document), "c1")
        assert c1_post is not None
        assert len(c1_post.post.post_process_programs) == 1
        assert mt_vm.parameter_lanes.is_open is True
        assert mt_vm.parameter_lanes.active_clip_id == "c1"

        # 3. Post-capsule actions: "compile" validates expression & "menu" opens lanes
        assert mt_vm.handle_post_capsule_action("c1", "compile", program_index=0) is True
        assert mt_vm.last_post_compile_result == ("c1", 0, True, "OK")
        mt_vm.parameter_lanes.close()
        assert mt_vm.parameter_lanes.is_open is False
        assert mt_vm.handle_post_capsule_action("c1", "menu", program_index=0) is True
        assert mt_vm.parameter_lanes.is_open is True

        # Invalid post expression fails compile cleanly without crashing
        bad_prog = ClipPostProgram(name="BadExpr", outputs={"dimmer": "unknown_var_xyz + 1"})
        bad_tracks = tuple(
            msgspec.structs.replace(
                tr,
                clips=tuple(
                    msgspec.structs.replace(
                        cl,
                        post=ClipPostConfig(post_process_programs=(bad_prog,)),
                    )
                    if cl.id == "c1"
                    else cl
                    for cl in tr.clips
                ),
            )
            for tr in get_document_tracks(ctx.session.document)
        )
        ctx.session.replace_document(
            msgspec.structs.replace(ctx.session.document, tracks=bad_tracks),
            label="Inject bad post expr",
        )
        assert mt_vm.handle_post_capsule_action("c1", "compile", program_index=0) is False
        assert mt_vm.last_post_compile_result is not None
        assert mt_vm.last_post_compile_result[2] is False

        # Radial "edit" splits the clip into 2 clips cleanly
        before_split_count = len(get_document_tracks(ctx.session.document)[0].clips)
        assert mt_vm.execute_radial_action("c1", "edit") is True
        assert len(get_document_tracks(ctx.session.document)[0].clips) == before_split_count + 1

        # 4. Classic Timeline toggle_record wired directly to ctx.recorder (start/capture/stop/commit)
        tl_vm: TimelineViewModel = classic_tl.view_model
        _submit_live_dmx(ctx, {1: 185, 2: 90})
        tl_vm.scrub_to(10.0)
        clips_before_classic_rec = len(get_document_tracks(ctx.session.document)[0].clips)
        assert tl_vm.toggle_record() is True
        assert ctx.recorder.state == RecordState.RECORDING
        assert tl_vm.is_recording is True
        assert mt_vm.is_recording is True  # synced via recorder.state_changed!
        ctx.recorder.capture_sample(timestamp_s=1.25, force=True)
        assert tl_vm.toggle_record() is False
        assert ctx.recorder.state == RecordState.IDLE
        assert tl_vm.is_recording is False
        dmx_after_classic = get_document_tracks(ctx.session.document)[0].clips
        assert len(dmx_after_classic) == clips_before_classic_rec + 1
        rec_classic = max(dmx_after_classic, key=lambda c: c.start_time)
        assert rec_classic.start_time == pytest.approx(10.0)
        assert rec_classic.duration == pytest.approx(1.25)
        assert rec_classic.frames
        assert rec_classic.frames[-1].data[0] == 185

        # 5. Minimal Timeline toggle_record & stop wired directly to ctx.recorder
        _submit_live_dmx(ctx, {1: 240, 3: 111})
        mt_vm.scrub_to(20.0)
        clips_before_min_rec = len(get_document_tracks(ctx.session.document)[0].clips)
        assert mt_vm.toggle_record() is True
        assert ctx.recorder.state == RecordState.RECORDING
        ctx.recorder.capture_sample(timestamp_s=0.8, force=True)
        assert mt_vm.toggle_record() is False
        assert ctx.recorder.state == RecordState.IDLE
        dmx_after_min = get_document_tracks(ctx.session.document)[0].clips
        assert len(dmx_after_min) == clips_before_min_rec + 1
        rec_min = max(dmx_after_min, key=lambda c: c.start_time)
        assert rec_min.start_time == pytest.approx(20.0)
        assert rec_min.duration == pytest.approx(0.8)
        assert rec_min.frames[-1].data[0] == 240

        # Transport stop() while recording cleanly exits RecordState.RECORDING
        assert mt_vm.toggle_record() is True
        assert ctx.recorder.state == RecordState.RECORDING
        mt_vm.stop()
        assert ctx.recorder.state == RecordState.IDLE
    finally:
        studio.close()
        minimal_tl.close()
        classic_tl.close()
        ctx.close()


# =============================================================================
# BUG-UI-11(5): Classic TimelineCanvasWidget Drag-Drop (Dispatch & SceneVault MIME)
# =============================================================================


@pytest.mark.gui
def test_bug_ui_11_classic_timeline_accepts_dispatch_and_vault_drops(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path, initial_doc=_sample_project())
    tl_panel = TimelinePanel(ctx)
    dispatch_vm = DispatchViewModel(ctx)
    try:
        tl_panel.resize(840, 360)
        tl_panel.show()
        gui.processEvents()

        canvas = tl_panel.canvas
        vm = tl_panel.view_model
        vm.set_magnetic_enabled(False)
        assert canvas.acceptDrops() is True

        # Create a real Dispatch scene and extract its drag payload
        scene = dispatch_vm.add_scene(
            "Amber Surge",
            trigger_mode="latch",
            fixture_ids=("fx_1",),
            channel_values={"dimmer": 230, "R": 255, "G": 140},
            duration_s=3.5,
        )
        payload = dispatch_vm.build_drag_payload(scene.scene_id)
        assert payload is not None

        # 1. Drop Dispatch JSON MIME ("application/x-wubaiji-scene") onto DMX row
        dmx_row = vm.track_rows()[0]
        drop_pt = QPointF(vm.time_to_px(7.0), float(dmx_row.y_top) + 16.0)
        mime_dispatch = QMimeData()
        mime_dispatch.setData(SCENE_MIME_TYPE, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        ev_enter = QDragEnterEvent(
            drop_pt,
            Qt.DropAction.CopyAction,
            mime_dispatch,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.dragEnterEvent(ev_enter)
        assert ev_enter.isAccepted()

        ev_move = QDragMoveEvent(
            drop_pt,
            Qt.DropAction.CopyAction,
            mime_dispatch,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.dragMoveEvent(ev_move)
        assert ev_move.isAccepted()

        ev_drop = QDropEvent(
            drop_pt,
            Qt.DropAction.CopyAction,
            mime_dispatch,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.dropEvent(ev_drop)
        assert ev_drop.isAccepted()

        dmx_clips = get_document_tracks(ctx.session.document)[0].clips
        dropped_dispatch = next((c for c in dmx_clips if c.metadata.scene_id == scene.scene_id), None)
        assert dropped_dispatch is not None
        assert dropped_dispatch.metadata.label == "Amber Surge"
        assert dropped_dispatch.start_time == pytest.approx(7.0, abs=0.1)
        assert dropped_dispatch.duration == pytest.approx(3.5)
        assert dropped_dispatch.frames
        assert dropped_dispatch.frames[0].data[0] == 230
        assert dropped_dispatch.frames[0].data[1] == 255
        assert dropped_dispatch.frames[0].data[2] == 140

        # 2. Drop SceneVault raw scene_id MIME ("application/x-wubaiji-dispatch-scene") onto DMX row
        vault_pt = QPointF(vm.time_to_px(12.0), float(dmx_row.y_top) + 16.0)
        mime_vault = QMimeData()
        mime_vault.setData(SCENE_MIME, scene.scene_id.encode("utf-8"))
        ev_drop_vault = QDropEvent(
            vault_pt,
            Qt.DropAction.CopyAction,
            mime_vault,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.dropEvent(ev_drop_vault)
        assert ev_drop_vault.isAccepted()
        dmx_clips_after = get_document_tracks(ctx.session.document)[0].clips
        assert sum(1 for c in dmx_clips_after if c.metadata.scene_id == scene.scene_id) == 2

        # 3. Dropping onto a non-DMX VIDEO row is cleanly rejected
        vid_row = vm.track_rows()[1]
        vid_pt = QPointF(vm.time_to_px(3.0), float(vid_row.y_top) + 16.0)
        ev_drop_vid = QDropEvent(
            vid_pt,
            Qt.DropAction.CopyAction,
            mime_dispatch,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        canvas.dropEvent(ev_drop_vid)
        assert not ev_drop_vid.isAccepted()
        assert len(get_document_tracks(ctx.session.document)[1].clips) == 0
    finally:
        dispatch_vm.dispose()
        tl_panel.close()
        ctx.close()


# =============================================================================
# BUG-UI-16: TimelineRulerWidget Marker & Loop Drag Identity + Single Atomic Undo
# =============================================================================


@pytest.mark.gui
def test_bug_ui_16_ruler_marker_and_loop_drag_atomic_undo_no_swap(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path, initial_doc=_sample_project())
    tl_panel = TimelinePanel(ctx)
    try:
        tl_panel.resize(900, 320)
        tl_panel.show()
        gui.processEvents()

        vm = tl_panel.view_model
        ruler = tl_panel.ruler
        vm.set_magnetic_enabled(False)
        vm.add_marker(2.0, "Alpha")
        vm.add_marker(5.0, "Beta")
        vm.set_loop_region(1.0, 6.0, enabled=True)
        gui.processEvents()

        # 1. Drag Marker "Alpha" (t=2.0) PAST Marker "Beta" (t=5.0) to t=8.0 across 12 mouseMove steps
        rev_before = ctx.session.document.revision
        press_x = vm.time_to_px(2.0)
        ruler.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, QPointF(press_x, 6.0)))

        for step_t in (2.5, 3.0, 4.0, 4.8, 5.0, 5.2, 5.8, 6.5, 7.0, 7.5, 8.0):
            move_x = vm.time_to_px(step_t)
            ruler.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, QPointF(move_x, 6.0)))
            # ZERO Undo/document commits mid-drag AND markers never swap mid-drag!
            assert ctx.session.document.revision == rev_before
            assert [(m.text, m.t) for m in vm.markers] == [("Alpha", 2.0), ("Beta", 5.0)]
            assert ruler.preview_marker_time == pytest.approx(step_t, abs=0.05)

        release_x = vm.time_to_px(8.0)
        ruler.mouseReleaseEvent(
            _mouse_event(QEvent.Type.MouseButtonRelease, QPointF(release_x, 6.0), buttons=Qt.MouseButton.NoButton)
        )
        gui.processEvents()

        # Exactly ONE atomic commit on release; "Alpha" moved to 8.0 while "Beta" stayed untouched at 5.0!
        assert ctx.session.document.revision == rev_before + 1
        assert ruler.preview_marker_time is None
        assert [m.text for m in vm.markers] == ["Beta", "Alpha"]
        assert vm.markers[0].t == pytest.approx(5.0, abs=0.02)
        assert vm.markers[1].t == pytest.approx(8.0, abs=0.05)

        # ONE single Undo restores "Alpha" back to 2.0 (proving zero Undo flooding!)
        assert ctx.commands.undo() is not None
        assert [m.text for m in vm.markers] == ["Alpha", "Beta"]
        assert vm.markers[0].t == pytest.approx(2.0, abs=0.02)
        assert vm.markers[1].t == pytest.approx(5.0, abs=0.02)

        # 2. Loop-out handle multi-step drag also produces ZERO mid-drag commits & ONE atomic commit
        rev_loop_before = ctx.session.document.revision
        lx1 = vm.time_to_px(6.0)
        ruler.mousePressEvent(_mouse_event(QEvent.Type.MouseButtonPress, QPointF(lx1, 20.0)))
        for step_t in (6.5, 7.2, 8.0, 9.0):
            ruler.mouseMoveEvent(_mouse_event(QEvent.Type.MouseMove, QPointF(vm.time_to_px(step_t), 20.0)))
            assert ctx.session.document.revision == rev_loop_before
            assert ruler.preview_loop_region is not None
            assert ruler.preview_loop_region[1] == pytest.approx(step_t, abs=0.05)

        ruler.mouseReleaseEvent(
            _mouse_event(
                QEvent.Type.MouseButtonRelease,
                QPointF(vm.time_to_px(9.0), 20.0),
                buttons=Qt.MouseButton.NoButton,
            )
        )
        assert ctx.session.document.revision == rev_loop_before + 1
        assert vm.loop_region is not None
        assert vm.loop_region.start == pytest.approx(1.0, abs=0.02)
        assert vm.loop_region.end == pytest.approx(9.0, abs=0.05)

        # ONE single Undo restores loop end back to 6.0
        assert ctx.commands.undo() is not None
        assert vm.loop_region is not None
        assert vm.loop_region.end == pytest.approx(6.0, abs=0.02)
    finally:
        tl_panel.close()
        ctx.close()
