"""Verify that the canvas and atmosphere score share one immutable clip order."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from weakref import ref

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import HoldMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, Track
from wubaiji.ui.panels.timeline import atmosphere_mode
from wubaiji.ui.panels.timeline.atmosphere_mode import TimelineAtmosphereController
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("gui")]


def _clip(name: str, start: float, level: int) -> Clip:
    return Clip(
        id=name,
        track_id="water",
        timing=ClipTiming(start_time=start, duration=1.0),
        metadata=ClipMetadata(trajectories={"programmer|strip|pump": ((0.0, 0), (1.0, level))}),
    )


def _previous(controller: TimelineAtmosphereController, clip: Clip, track: Track | None) -> int | None:
    return controller.score_for_clip(clip, track)["channel_series"][0]["prev_dmx"]


def test_stable_order_and_previous_context_are_shared_across_paints() -> None:
    first, a, b = _clip("first", 0.0, 30), _clip("a", 1.0, 70), _clip("b", 1.0, 90)
    track = Track(id="water", clips=(a, first, b))
    controller = TimelineAtmosphereController(SimpleNamespace(document=ProjectDocument(tracks=(track,))))
    with patch.object(atmosphere_mode, "sorted", wraps=sorted, create=True) as sort:
        ordered = controller.ordered_clips(track)
        assert ordered == (first, a, b)
        for _ in range(5):
            assert controller.ordered_clips(track) is ordered
            assert [_previous(controller, clip, track) for clip in ordered] == [None, 30, 70]
        assert sort.call_count == 1
    assert _previous(controller, a, None) is None
    assert _previous(controller, a, Track(id="empty")) is None
    assert track.clips == (a, first, b)


def test_replacing_same_ids_and_restoring_the_project_rebuilds_context() -> None:
    last = _clip("last", 3.0, 170)
    old = Track(id="water", clips=(last, _clip("first", 0.0, 40)))
    new = Track(id="water", clips=(last, _clip("first", 0.0, 220)))
    original = ProjectDocument(tracks=(old,))
    with ScenarioHarness(initial_document=original, load_builtins=False) as harness:
        vm = TimelineViewModel(harness.ctx)
        controller = TimelineAtmosphereController(vm)
        assert _previous(controller, last, old) == 40
        harness.ctx.session.replace_document(ProjectDocument(tracks=(new,)))
        assert _previous(controller, last, new) == 220
        assert harness.ctx.commands.undo() is not None
        assert _previous(controller, last, vm.tracks[0]) == 40
        assert harness.ctx.commands.redo() is not None
        assert _previous(controller, last, vm.tracks[0]) == 220
        vm.dispose()


def test_preview_replacing_only_predecessor_values_cannot_reuse_old_score() -> None:
    controller = TimelineAtmosphereController(SimpleNamespace(document=ProjectDocument()))
    last = _clip("last", 3.0, 170)
    for level in (40, 220, 40):
        track = Track(id="water", clips=(last, _clip("first", 0.0, level)))
        controller.ordered_clips(track)
        assert _previous(controller, last, track) == level


def test_same_track_id_reuses_only_identical_clips_and_evicts_old_orders() -> None:
    controller = TimelineAtmosphereController(SimpleNamespace())
    track = Track(id="water", clips=(_clip("last", 2.0, 120), _clip("first", 1.0, 70)))
    ordered = controller.ordered_clips(track)
    assert controller.ordered_clips(Track(id="water", name="泵", clips=track.clips)) is ordered
    moved = Track(id="water", clips=(track.clips[0], _clip("first", 3.0, 70)))
    assert controller.ordered_clips(moved) == moved.clips
    ordered = controller.ordered_clips(track)
    for i in range(256):
        controller.ordered_clips(Track(id=str(i), clips=(_clip(str(i), 0.0, 90),)))
    assert controller.ordered_clips(track) is not ordered
    current = controller.ordered_clips(track)
    controller.invalidate_cache()
    assert controller.ordered_clips(track) is not current


def test_hidden_timeline_releases_the_previous_project_without_a_repaint() -> None:
    class Payload:
        pass

    data = Payload()
    probe = ref(data)
    clip = Clip(id="water", recorded_channel_masks={"payload": data})
    session = SimpleNamespace(document=ProjectDocument(tracks=(Track(id="t", clips=(clip,)),)))
    vm = TimelineViewModel(SimpleNamespace(session=session))
    controller = TimelineAtmosphereController(vm)
    controller.ordered_clips(vm.tracks[0])
    del data, clip
    session.document = ProjectDocument()
    vm.notify_layout_changed()
    assert probe() is None
    vm.dispose()


def test_panning_skips_history_but_includes_both_touching_edges() -> None:
    controller = TimelineAtmosphereController(SimpleNamespace())
    clips = tuple(Clip(id=str(i), timing=ClipTiming(start_time=float(i), duration=1.0)) for i in range(2048))
    track = Track(id="water", clips=tuple(reversed(clips)))
    with patch.object(atmosphere_mode, "sorted", wraps=sorted, create=True) as sort:
        assert controller.ordered_clips(track) == clips
        for i in range(2010, 2047):
            assert controller.visible_clips(track, i, i + 1) == clips[i - 1 : i + 2]
        assert controller.visible_clips(track, 2048.0, 2048.0) == (clips[-1],)
        assert controller.visible_clips(track, 2048.1, 2049.0) == ()
        assert controller.visible_clips(track, 2.0, 1.0) == ()
        assert sort.call_count == 1
    assert controller.visible_clips(Track(id="water"), 0.0, 3.0) == ()


@pytest.mark.parametrize("mode", [HoldMode.LAST_FRAME, HoldMode.LAST_CYCLE])
def test_hold_reaches_next_start_or_continues_after_final_clip(mode: HoldMode) -> None:
    controller = TimelineAtmosphereController(SimpleNamespace())
    held = Clip(id="a", timing=ClipTiming(start_time=1.0, duration=1.0, hold_mode=mode))
    next_clip = _clip("b", 6.0, 70)
    last = Clip(id="c", timing=ClipTiming(start_time=10.0, duration=1.0, hold_mode=mode))
    track = Track(id="water", clips=(last, next_clip, held))
    assert controller.visible_clips(track, 3.0, 5.0) == (held,)
    assert controller.visible_clips(track, 6.0, 6.0) == (held, next_clip)
    assert controller.visible_clips(track, 6.001, 7.0) == (next_clip,)
    assert controller.visible_clips(track, 7.001, 9.0) == ()
    assert controller.visible_clips(track, 1000.0, 1001.0) == (last,)


def test_long_overlaps_keep_immediate_successor_and_stable_tied_starts() -> None:
    controller = TimelineAtmosphereController(SimpleNamespace())
    long = Clip(id="long", timing=ClipTiming(start_time=0.0, duration=12.0, hold_mode=HoldMode.LAST_FRAME))
    short = _clip("short", 2.0, 70)
    a, b = _clip("a", 9.0, 50), _clip("b", 9.0, 90)
    track = Track(id="water", clips=(b, short, a, long))
    assert controller.visible_clips(track, 8.0, 9.0) == (long, short, b, a)
    assert controller.visible_clips(track, 12.0, 12.0)[0] is long
    assert controller.visible_clips(track, 12.001, 13.0) == ()
    shortened = Track(id="water", clips=(b, short, a))
    assert controller.visible_clips(shortened, 8.0, 9.0) == (b, a)


def test_drag_collects_distant_tied_sources_once_and_exposes_preceding_hold() -> None:
    controller = TimelineAtmosphereController(SimpleNamespace())
    a, b, idle = (_clip(name, 1.0, 70) for name in ("a", "b", "idle"))
    history = tuple(_clip(f"past-{i}", float(i + 20), 25) for i in range(1024))
    held = Clip(id="held", track_id="water", timing=ClipTiming(1100, 1, hold_mode=HoldMode.LAST_FRAME))
    first, second = _clip("first", 1110, 50), _clip("second", 1112, 60)
    visible = _clip("visible", 1120, 90)
    track = Track(id="water", clips=(visible, b, idle, a, *history, second, held, first))
    moving = {clip.id: clip.start_time for clip in (a, b, first, second, visible)}
    with patch.object(atmosphere_mode, "sorted", wraps=sorted, create=True) as sort:
        assert controller.visible_clips(track, 1120, 1121) == (visible,)
        for start in (1119.5, 1120, 1120.5):
            candidates = controller.drag_candidates(track, start, 1121, moving)
            assert {c.id for c in candidates} == {"held", "first", "second", "visible", "a", "b"}
            assert len(candidates) == 6
            assert candidates.index(b) < candidates.index(a)
        assert sort.call_count == 1


def test_drag_predecessor_score_is_temporary_and_cancel_restores_original() -> None:
    first, last, moved = _clip("first", 0, 40), _clip("last", 3, 170), _clip("moved", 10, 220)
    track = Track(id="water", clips=(last, moved, first))
    with ScenarioHarness(initial_document=ProjectDocument(tracks=(track,)), load_builtins=False) as harness:
        vm = TimelineViewModel(harness.ctx)
        try:
            controller = TimelineAtmosphereController(vm)
            original = vm.document
            assert _previous(controller, last, track) == 40
            assert vm.begin_drag(moved.id, origin_time_s=moved.start_time)
            drag = vm.update_drag(2, alt_bypass=True)
            assert drag is not None
            assert drag.preview_clips[moved.id] == ("water", 2, 1)
            preview = controller.score_with_previous(last, track, moved)
            assert preview["channel_series"][0]["prev_dmx"] == 220
            vm.cancel_drag()
            assert vm.document is original
            assert _previous(controller, last, track) == 40
        finally:
            vm.dispose()
