"""Replay the same editor commands against both timeline panels using only in-memory services."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt
from PySide6.QtGui import QDragMoveEvent, QDropEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import DmxLayerId, RecordState
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Track
from wubaiji.ui.panels.clip_studio.panel import ClipStudioPanel
from wubaiji.ui.panels.minimal.minimal_timeline import MinimalTimelinePanel
from wubaiji.ui.panels.minimal.viewmodel import SCENE_MIME
from wubaiji.ui.panels.programme.panel import ProgrammePanel
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.panels.timeline.viewmodel import SNAP_LABELS, SNAP_MODES

pytestmark = pytest.mark.gui


@pytest.fixture
def editors(gui: QApplication) -> Iterator[tuple[ScenarioHarness, TimelinePanel, MinimalTimelinePanel]]:
    tracks = (Track("base"), Track("armed", universes=(2, 5)))
    with ScenarioHarness(initial_document=ProjectDocument(tracks=tracks), load_builtins=False) as harness:
        classic = TimelinePanel(harness.ctx)
        minimal = MinimalTimelinePanel(harness.ctx)
        for panel in (classic, minimal):
            panel.resize(1100, 420)
            panel.show()
        gui.processEvents()
        try:
            yield harness, classic, minimal
        finally:
            for panel in (minimal, classic):
                panel.close()
                panel.deleteLater()
            gui.processEvents()
            assert not harness.sent_dmx_frames()


@pytest.mark.parametrize("minimal_mode", [False, True])
@pytest.mark.parametrize("stop_transport", [False, True])
def test_record_buttons_keep_armed_track_frames_and_commit_once(editors, minimal_mode, stop_transport) -> None:
    h, classic, minimal = editors
    ctx = h.ctx
    if minimal_mode:
        minimal.view_model.toggle_track_flag("armed", "arm")
        controls = minimal
        vm = minimal.view_model
    else:
        classic.view_model.toggle_arm("armed")
        controls = classic.toolbar
        vm = classic.view_model
    vm.scrub_to(3605.0)
    h.submit_dmx_layer(DmxLayerId.PROGRAMMER, universe=2, channels={1: 185})
    h.submit_dmx_layer(DmxLayerId.PROGRAMMER, universe=5, channels={3: 90})
    controls._rec_btn.click()
    assert ctx.recorder.state == RecordState.RECORDING
    assert classic.toolbar._rec_btn.isChecked()
    assert minimal._rec_btn.isChecked()
    h.submit_dmx_layer(DmxLayerId.PROGRAMMER, universe=2, channels={1: 240})
    ctx.recorder.capture_sample(timestamp_s=1.25, force=True)
    (controls._stop_btn if stop_transport else controls._rec_btn).click()
    assert ctx.recorder.state == RecordState.IDLE
    assert not classic.toolbar._rec_btn.isChecked()
    assert not minimal._rec_btn.isChecked()
    base, armed = vm.tracks
    assert not base.clips
    (clip,) = armed.clips
    assert clip.track_id == "armed"
    assert clip.clip_universes == (2, 5)
    assert clip.metadata.label == ("录制 00:05.00" if minimal_mode else "录制 01:00:05.00")
    assert clip.start_time == 3605.0
    assert clip.duration == 1.25
    assert [(f.universe, f.timestamp, f.data[0], f.data[2]) for f in clip.frames] == [
        (2, 0.0, 185, 0),
        (5, 0.0, 0, 90),
        (2, 1.25, 240, 0),
        (5, 1.25, 0, 90),
    ]
    assert clip.active_channels_by_universe == {2: (1,), 5: (3,)}
    assert vm.playhead_s == (0.0 if stop_transport else 3605.0)
    assert ctx.commands.undo() is not None
    assert not vm.tracks[1].clips
    assert ctx.commands.redo() is not None
    assert vm.tracks[1].clips == (clip,)


def test_short_brush_stroke_preserves_original_start_and_end(editors) -> None:
    h, _, minimal = editors
    canvas = minimal.canvas
    vm = minimal.view_model
    assert vm.magnetic_enabled
    assert minimal._pen_btn.text() == "画笔绘制 (制作效果)"
    minimal._pen_btn.click()
    left = Qt.MouseButton.LeftButton
    none = Qt.MouseButton.NoButton
    for kind, x, button, buttons in (
        (QEvent.Type.MouseButtonPress, 2, left, left),
        (QEvent.Type.MouseMove, 6, none, left),
        (QEvent.Type.MouseButtonRelease, 6, left, none),
    ):
        point = QPointF(x, 25)
        QApplication.sendEvent(canvas, QMouseEvent(kind, point, point, button, buttons, Qt.KeyboardModifier.NoModifier))
    (clip,) = vm.tracks[0].clips
    assert clip.start_time == pytest.approx(2 / vm.px_per_sec)
    assert clip.end_time == pytest.approx(6 / vm.px_per_sec)
    assert clip.metadata.label == "制作效果"
    assert h.ctx.commands.undo() is not None
    assert not vm.tracks[0].clips


def test_classic_score_controls_and_keyboard_shortcuts(editors) -> None:
    h, classic, _ = editors
    doc = h.ctx.session.document
    toolbar = classic.toolbar
    assert "音乐喷泉编曲" in toolbar.mode_switch.toolTip()
    assert [toolbar._snap_combo.itemText(i) for i in range(len(SNAP_MODES))] == [SNAP_LABELS[m] for m in SNAP_MODES]
    assert classic.findChild(QToolButton, "timelineMusicToggle") is not None
    classic.set_atmosphere_mode(True)
    assert classic.atmosphere_mode
    assert toolbar.unit_switch.isVisible()
    toolbar.unit_switch.advanced_button().click()
    assert classic.atmosphere_controller.display_unit() == "dmx"
    toolbar.unit_switch.basic_button().click()
    assert classic.atmosphere_controller.display_unit() == "percent"
    classic.set_atmosphere_mode(False)
    assert not classic.atmosphere_mode
    assert not toolbar.unit_switch.isVisible()
    for modifier, keys in (
        (
            Qt.KeyboardModifier.NoModifier,
            (
                Qt.Key.Key_Space,
                Qt.Key.Key_Delete,
                Qt.Key.Key_Equal,
                Qt.Key.Key_Minus,
                Qt.Key.Key_F,
                Qt.Key.Key_S,
                Qt.Key.Key_V,
            ),
        ),
        (Qt.KeyboardModifier.ControlModifier, (Qt.Key.Key_D, Qt.Key.Key_A, Qt.Key.Key_C, Qt.Key.Key_X, Qt.Key.Key_V)),
    ):
        for key in keys:
            event = QKeyEvent(QEvent.Type.ShortcutOverride, key, modifier)
            QApplication.sendEvent(classic, event)
            assert event.isAccepted(), key
            assert classic._dispatch_key(int(key), modifier), key
    assert classic.view_model.is_playing
    classic.toolbar._stop_btn.click()
    assert h.ctx.session.document == doc


def test_scene_drop_preserves_pointer_time_near_playhead(editors) -> None:
    h, _, minimal = editors
    vm = minimal.view_model
    h.submit_dmx_layer(DmxLayerId.PROGRAMMER, channels={1: 132})
    scene = vm.scene_vault.capture_scene("水幕")
    mime = QMimeData()
    mime.setData(SCENE_MIME, scene.scene_id.encode())
    pos = QPointF(3, 24)
    args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    move = QDragMoveEvent(pos, *args)
    minimal.canvas.dragMoveEvent(move)
    assert move.isAccepted()
    assert vm.drop_preview[1] == pytest.approx(3 / vm.px_per_sec)
    drop = QDropEvent(pos, *args)
    minimal.canvas.dropEvent(drop)
    assert drop.isAccepted()
    (clip,) = vm.tracks[0].clips
    assert clip.start_time == pytest.approx(3 / vm.px_per_sec)
    assert clip.metadata.scene_id == scene.scene_id


def test_programme_and_clip_edits_survive_switch_and_undo(editors, gui: QApplication) -> None:
    h, _, minimal = editors
    ctx = h.ctx
    programmes = ProgrammePanel(ctx)
    panel = ClipStudioPanel(ctx)
    try:
        programmes.show()
        panel.show()
        gui.processEvents()
        vm = programmes.view_model
        vm.create_program("序幕")
        assert {"新建", "复制", "重命名", "删除"} <= {b.text() for b in programmes.findChildren(QPushButton)}
        track = minimal.view_model.add_track()
        cue = minimal.view_model.create_placeholder(track.id, 2, 6)
        ctx.selection.set_clips((cue.id,))
        gui.processEvents()
        assert panel._tabs.count() == 5
        panel._lt_max_b.setValue(0)
        panel._precharge_lead.setValue(0.0)
        panel._dur_spin.setValue(1.75)
        edited = panel.view_model.active_clip
        assert edited is not None
        assert edited.light_tracking.max_brightness == 0
        assert edited.post.precharge_lead_ms == 0
        assert edited.duration == 1.75
        first = vm.active_program_id()
        before_copy = vm.list_items()
        programmes._on_duplicate()
        assert len(vm.list_items()) == len(before_copy) + 1
        original, copy = vm.list_items()[-2:]
        assert original.program_id == first
        assert original.clip_count == copy.clip_count == 1
        assert vm.activate_program(copy.program_id)
        assert minimal.view_model.tracks[-1].clips == (edited,)
        assert ctx.commands.undo() is not None
        assert vm.active_program_id() == first
        assert vm.delete_program(copy.program_id)
        assert vm.list_items() == before_copy
    finally:
        panel.close()
        programmes.close()
        panel.deleteLater()
        programmes.deleteLater()
