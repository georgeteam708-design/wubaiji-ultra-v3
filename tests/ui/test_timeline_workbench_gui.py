"""Interaction and viewport regressions in the two real timeline panels."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipPostConfig, ClipPostProgram, ClipTiming, Track
from wubaiji.ui.panels.minimal._minimal_chrome import ROW_HEIGHT_PX
from wubaiji.ui.panels.minimal.minimal_timeline import MinimalTimelinePanel
from wubaiji.ui.panels.minimal.viewmodel import WHEEL_DIAMETER_PX, RadialMenuGeometry
from wubaiji.ui.panels.timeline._workbench import visible_track_rows
from wubaiji.ui.panels.timeline.atmosphere_mode import ClipOrder
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.panels.timeline.viewmodel import ALL_CANONICAL_TRACK_KINDS
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


@contextmanager
def _shown[T: QWidget](app: QApplication, panel: T) -> Iterator[T]:
    apply_master_stylesheet(panel)
    panel.resize(676, 251)
    panel.show()
    app.processEvents()
    try:
        yield panel
    finally:
        panel.close()
        panel.deleteLater()
        app.processEvents()


def _press(widget: QWidget, point: QPointF, *, ctrl: bool = False, right: bool = False) -> None:
    button = Qt.MouseButton.RightButton if right else Qt.MouseButton.LeftButton
    mod = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
    event = QMouseEvent(QEvent.Type.MouseButtonPress, point, widget.mapToGlobal(point), button, button, mod)
    QApplication.sendEvent(widget, event)


@pytest.mark.parametrize("panel_type", [MinimalTimelinePanel, TimelinePanel])
def test_both_timelines_offer_direct_empty_actions_and_all_track_types(gui: QApplication, panel_type) -> None:
    with ScenarioHarness(load_builtins=False) as harness, _shown(gui, panel_type(harness.ctx)) as panel:
        assert panel.width() == 676
        add = panel.findChild(QToolButton, "timelineAddTrackBtn")
        assert add is not None
        menu = add.menu()
        assert menu is not None
        assert len(menu.actions()) == len(ALL_CANONICAL_TRACK_KINDS)
        for kind in (TrackKind.DMX, TrackKind.AUDIO, TrackKind.VIDEO):
            quick = panel.canvas.findChild(QPushButton, f"firstTrack_{kind.value}")
            assert quick is not None
            assert quick.isVisible()
            assert panel.canvas.childAt(quick.mapTo(panel.canvas, quick.rect().center())) is quick
            quick.click()
            assert not quick.isVisible()
            assert [track.kind for track in panel.view_model.tracks] == [kind]
            assert harness.ctx.commands.undo() is not None
            assert not panel.view_model.tracks
        menu.actions()[-1].trigger()
        if isinstance(panel, MinimalTimelinePanel):
            assert add.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
            assert all(
                f"({k.value})" in a.text() for k, a in zip(ALL_CANONICAL_TRACK_KINDS, menu.actions(), strict=True)
            )
            quick_add = panel.findChild(QToolButton, "minimalQuickAddDmx")
            assert quick_add is not None
            assert quick_add.isVisible()
            quick_add.click()
        else:
            assert add.popupMode() == QToolButton.ToolButtonPopupMode.MenuButtonPopup
            add.click()
        assert [track.kind for track in panel.view_model.tracks] == [ALL_CANONICAL_TRACK_KINDS[-1], TrackKind.DMX]
        assert not harness.sent_dmx_frames()


def _cue(name: str, tid: str, start: float, length: float = 2.0) -> Clip:
    return Clip(
        name,
        track_id=tid,
        timing=ClipTiming(start_time=start, duration=length),
        post=ClipPostConfig(post_process_programs=(ClipPostProgram("亮度", {"pump": "pump"}),)),
    )


def test_minimal_scroll_hits_live_track_without_toggling_hidden_post_button(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracks = tuple(Track(f"row{i}") for i in range(19))
    tracks += (Track("last", clips=(_cue("narrow", "last", 65.0, 0.1),)),)
    with (
        ScenarioHarness(initial_document=ProjectDocument(tracks=tracks), load_builtins=False) as h,
        _shown(gui, MinimalTimelinePanel(h.ctx)) as panel,
    ):
        vm = panel.view_model
        canvas = panel.canvas
        assert panel._vscroll.pageStep() == canvas.height()
        assert panel._hscroll.pageStep() == canvas.width()
        panel._vscroll.setValue(panel._vscroll.maximum())
        panel._hscroll.setValue(panel._hscroll.maximum())
        gui.processEvents()
        y = canvas.height() - ROW_HEIGHT_PX
        assert canvas._track_at_y(y + 8) is tracks[-1]
        _press(canvas, QPointF(65 * vm.px_per_sec - vm.scroll_x_px + 4, y + 11))
        assert h.ctx.selection.clip_ids == ("narrow",)
        assert vm.tracks[-1].clips[0].post.post_process_programs[0].enabled
        assert not h.ctx.commands.can_undo()
        opened = []
        monkeypatch.setattr(canvas, "_open_post_capsule_context_menu", lambda clip, point: opened.append(clip.id))
        pos = QPointF(65 * vm.px_per_sec - vm.scroll_x_px + 4, y + 11)
        left = Qt.MouseButton.LeftButton
        QApplication.sendEvent(
            canvas, QMouseEvent(QEvent.Type.MouseButtonPress, pos, pos, left, left, Qt.KeyboardModifier.ShiftModifier)
        )
        assert opened == ["narrow"]
        _press(panel._headers, QPointF(panel._headers.width() - 13, y + 36))
        assert vm.is_track_armed("last")
        vm.set_edit_tool("pen")
        _press(canvas, QPointF(32, y + 20))
        assert canvas._brush_track_id == "last"
        assert canvas._brush_start_s == pytest.approx((panel._hscroll.value() + 32) / vm.px_per_sec)
        h.ctx.session.replace_document(ProjectDocument())
        assert canvas._brush_track_id is None
        assert vm.scroll_y_px == 0
        assert vm.scroll_x_px == 0
        assert not h.sent_dmx_frames()


def test_classic_compact_controls_and_ctrl_deselection(gui: QApplication) -> None:
    cues = (_cue("a", "first", 0), _cue("b", "first", 3))
    doc = ProjectDocument(tracks=(Track("first", clips=cues), Track("short", height=28)))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h, _shown(gui, TimelinePanel(h.ctx)) as panel:
        vm = panel.view_model
        vm.select_clip("a")
        vm.select_clip("b", additive=True)
        _press(panel.canvas, QPointF(vm.time_to_px(1), 22), ctrl=True)
        assert vm.selected_clip_ids == ("b",)
        assert vm.drag_session is None
        first, short = vm.track_rows()
        assert visible_track_rows(vm.track_rows(), first.y_bottom, short.total_height) == (short,)
        rects = panel._headers._button_rects(short, short.y_top)
        assert rects["M"].left() > 40
        assert all(r.top() >= short.y_top and r.bottom() <= short.y_bottom for r in rects.values())
        _press(panel._headers, rects["L"].center())
        assert vm.is_track_locked("short")
        assert not h.ctx.commands.can_undo()


def test_minimal_status_playback_and_wheel_cancel(gui: QApplication) -> None:
    doc = ProjectDocument(tracks=(Track("first", clips=(_cue("a", "first", 0),)),))
    with (
        ScenarioHarness(initial_document=doc, load_builtins=False) as h,
        _shown(gui, MinimalTimelinePanel(h.ctx)) as panel,
    ):
        vm = panel.view_model
        vm.add_track(name="超长轨道名" * 60)
        gui.processEvents()
        assert panel.width() == 676
        assert panel._status.text().endswith("…")
        assert panel._status.toolTip() == vm.status_message
        assert panel._play_btn.text() == "播放"
        panel._play_btn.click()
        assert panel._play_btn.text() == "暂停"
        assert panel._play_btn.isChecked()
        active = panel._play_btn.icon().cacheKey()
        vm.scrub_to(0.5)
        assert panel._play_btn.icon().cacheKey() == active
        panel._stop_btn.click()
        assert panel._play_btn.text() == "播放"
        assert not panel._play_btn.isChecked()
        canvas = panel.canvas
        _press(canvas, QPointF(14, 24), right=True)
        canvas._on_press_hold_open()
        assert vm.radial.is_open
        assert not canvas._hold_timer.isActive()
        assert canvas._wheel.isVisible()
        QApplication.sendEvent(
            canvas, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        )
        assert not vm.radial.is_open
        assert canvas._right_clip is None
        assert not canvas._wheel.isVisible()
        assert not h.sent_dmx_frames()


def test_imported_minimal_overlap_respects_stack_order(gui: QApplication) -> None:
    stack = (_cue("later", "t", 2), _cue("top", "t", 1), _cue("last", "t", 12))
    order = ClipOrder(stack, score=False)
    assert order.visible(2.5, 2.6) == stack[:2]
    assert order.visible(8, 10) == ()
    assert order.visible(12, 14) == stack[-1:]


@pytest.mark.parametrize("panel_type", [MinimalTimelinePanel, TimelinePanel])
def test_large_text_keeps_play_and_cycle_labels(gui: QApplication, panel_type) -> None:
    with ScenarioHarness(load_builtins=False) as harness, _shown(gui, panel_type(harness.ctx)) as panel:
        apply_master_stylesheet(panel, dpi_percent=150.0)
        panel.resize(676, 270)
        gui.processEvents()  # Propagate the style, then lay out the compact options button.
        gui.processEvents()
        assert panel.width() == 676
        for button in panel.findChildren(QToolButton):
            if button.isVisible() and button.text():
                assert button.width() >= button.sizeHint().width(), button.text()
        assert not harness.sent_dmx_frames()


def test_wheel_tab_navigation_and_enter_keep_measured_groups(gui: QApplication) -> None:
    doc = ProjectDocument(tracks=(Track("first", clips=(_cue("a", "first", 0),)),))
    with (
        ScenarioHarness(initial_document=doc, load_builtins=False) as h,
        _shown(gui, MinimalTimelinePanel(h.ctx)) as panel,
    ):
        canvas = panel.canvas
        _press(canvas, QPointF(14, 24), right=True)
        canvas._on_press_hold_open()
        radial = panel.view_model.radial

        def key(code: Qt.Key) -> None:
            QApplication.sendEvent(canvas, QKeyEvent(QEvent.Type.KeyPress, code, Qt.KeyboardModifier.NoModifier))

        key(Qt.Key.Key_Tab)
        assert radial.active_hit is not None
        assert radial.active_hit.sector is not None
        assert radial.active_hit.sector.action_id == "post"
        key(Qt.Key.Key_Backtab)
        assert radial.active_hit is not None
        assert radial.active_hit.sector == radial.active_sectors[-1]
        wheel = canvas._wheel
        center = wheel.mapTo(panel, QPointF(wheel.width() / 2, wheel.height() / 2))
        point = canvas.mapFrom(
            panel, center + QPointF(RadialMenuGeometry.tile_orbit_px * wheel.width() / WHEEL_DIAMETER_PX, 0)
        )
        wheel.move_pointer(point)
        assert radial.active_hit is not None
        assert radial.active_hit.measured_group_count == 4
        key(Qt.Key.Key_Return)
        assert not radial.is_open
        assert panel.view_model.tracks[0].clips[0].sequential.fade_groups == 4
        assert h.ctx.commands.undo() is not None
        assert panel.view_model.tracks[0].clips == doc.tracks[0].clips
