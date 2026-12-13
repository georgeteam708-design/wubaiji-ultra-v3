"""Headless regressions for shared timeline data and viewport changes."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.ui.panels.minimal.viewmodel import MinimalTimelineViewModel
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def _show(start: float) -> ProjectDocument:
    cue = Clip("cue", track_id="water", timing=ClipTiming(start_time=start, duration=2.0))
    return ProjectDocument(tracks=(Track("water", height=53, clips=(cue,)),))


def test_classic_geometry_shared_until_layout_or_document_changes() -> None:
    with ScenarioHarness(initial_document=_show(1.0), load_builtins=False) as harness:
        vm = TimelineViewModel(harness.ctx)
        first = vm.track_rows()
        vm.scrub_to(0.5)
        vm.select_clip("cue")
        vm.pan_by_px(12)
        assert vm.track_rows() is first
        vm.toggle_arm("water")
        assert vm.track_rows()[0].armed
        vm.toggle_lock("water")
        assert vm.track_rows()[0].locked
        vm.toggle_sublane_expand("water")
        assert vm.track_rows()[0].expanded
        vm.set_track_height_resolver(lambda _track, height: height + 21)
        assert vm.track_rows()[0].base_height == 74
        harness.ctx.session.replace_document(_show(5.5))
        assert vm.track_rows()[0].track.clips[0].start_time == 5.5
        vm.dispose()


def test_minimal_zoom_anchor_hour_and_document_duration() -> None:
    with ScenarioHarness(initial_document=_show(100.0), load_builtins=False) as harness:
        vm = MinimalTimelineViewModel(harness.ctx)
        vm.scroll_to(1100, 40)
        anchor = (vm.scroll_x_px + 180) / vm.px_per_sec
        vm.zoom_at(1.15, 180)
        assert (vm.scroll_x_px + 180) / vm.px_per_sec == pytest.approx(anchor)
        assert vm.scroll_y_px == 40
        vm.scrub_to(3605)
        assert vm.formatted_playhead() == "01:00:05.00"
        assert vm.content_duration_s() == 102.0
        harness.ctx.session.replace_document(_show(150.0))
        assert vm.content_duration_s() == 152.0
        assert harness.ctx.commands.undo() is not None
        assert vm.content_duration_s() == 102.0
        vm.dispose()
