"""Audio analysis, ruler projections and timeline snapping without Qt."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.audio import AudioFeatures, BeatGrid, MusicStructureEvent
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineMarker, Track
from wubaiji.ui.panels.audio.viewmodel import AudioSourceViewModel
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def test_analysis_reaches_open_timeline_and_replaces_previous_landmarks() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        source = AudioSourceViewModel(h.audio, h.ctx.session, h.events)
        vm = TimelineViewModel(h.ctx)
        features = AudioFeatures(beat_times=(0.125, 0.625), section_boundaries=(4.125,), duration=48.0)
        source.apply_analyzed_features(features)
        assert vm.beat_grid == features.beat_grid()
        assert vm.content_duration_s() == 48.0
        assert vm.snap_time(0.63).snapped_s == 0.625
        assert vm.snap_time(4.13).source == "section"
        assert vm.visible_grid().sections == (247.5,)
        source.apply_analyzed_features(AudioFeatures(beat_times=(1.25,), duration=25.0))
        assert not vm.snap_time(0.63).did_snap
        assert not vm.snap_time(4.13).did_snap
        assert vm.visible_grid().sections == ()
        assert vm.content_duration_s() == 25.0
        vm.set_audio_features(None)
        assert vm.beat_grid is None
        assert vm.content_duration_s() == 10.0
        vm.dispose()
        source.apply_analyzed_features(features)
        assert vm.beat_grid is None


def test_nearest_cue_keeps_original_index_across_unsorted_import_edit_and_undo() -> None:
    markers = (TimelineMarker(11.1, "B"), TimelineMarker(11.0, "A"), TimelineMarker(14.0, "C"))
    with ScenarioHarness(initial_document=ProjectDocument(markers=markers), load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        vm.set_viewport_size(120, 80)
        vm.set_scroll(scroll_x_px=600.0)
        assert vm.visible_marker_indices() == (1, 0)
        assert vm.marker_at(65.0, 8.0) == 0
        assert vm.marker_at(60.0, 8.0) == 1
        assert vm.marker_at(75.0, 8.0) is None
        assert vm.snap_time(11.1).source == "marker"
        assert vm.move_marker(0, 16.0)
        assert vm.visible_marker_indices() == (0,)
        assert h.ctx.commands.undo() is not None
        assert vm.visible_marker_indices() == (1, 0)
        assert vm.markers == markers
        vm.dispose()


def test_grid_invalidates_on_audio_and_project_change_and_reuses_playhead_projection() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        source = AudioSourceViewModel(h.audio, h.ctx.session, h.events)
        vm = TimelineViewModel(h.ctx)
        vm.set_viewport_size(120.0, 100.0)
        source.load_audio_file("first.wav")
        source.apply_analyzed_features(AudioFeatures(beat_times=(0.0, 1.5), section_boundaries=(0.0,), duration=42))
        h.events.publish("audio.beat_grid", BeatGrid(beat_times=(2.0, 1.5, 0.0), downbeat_times=(0.0, 2.0)))
        h.events.publish("audio.structure_events", (MusicStructureEvent(t=1.0, prev_section="verse"),))
        lines = vm.visible_grid()
        assert lines.bars == (0.0, 120.0)
        assert lines.beats == (90.0,)
        assert lines.sections == (0.0, 60.0)
        vm.scrub_to(0.75)
        vm.pan_by_px(0.0, 5.0)
        assert vm.visible_grid() is lines
        source.load_audio_file("second.wav")
        assert vm.beat_grid is None
        assert vm.visible_grid().sections == ()
        assert vm.content_duration_s() == 10.0
        source.apply_analyzed_features(AudioFeatures(beat_times=(0.3,), duration=64))
        h.ctx.session.new_project()
        assert vm.beat_grid is None
        assert vm.content_duration_s() == 10.0
        vm.dispose()


@pytest.mark.parametrize("scale", [2.0, 9.0, 60.0])
def test_overview_grid_stays_anchored_when_panned_and_keeps_exact_snap_targets(scale: float) -> None:
    with ScenarioHarness(load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        vm.set_viewport_size(100.0, 80.0)
        vm.zoom_at(scale / 60.0, anchor_x_px=0.0)
        vm.set_audio_features(AudioFeatures(beat_times=tuple(i * 0.5 for i in range(21600))))
        previous = vm.visible_grid()
        assert previous.bars[0] == 0.0
        if scale == 9:
            assert not previous.beats
            assert previous.bars == (0.0, 18.0, 36.0, 54.0, 72.0, 90.0)
        assert len(previous.bars) + len(previous.beats) <= 14
        vm.pan_by_px(1.0)
        current = vm.visible_grid()
        assert tuple(x for x in previous.bars if x >= 1.0) == tuple(x + 1 for x in current.bars if x <= 99.0)
        assert tuple(x for x in previous.beats if x >= 1.0) == tuple(x + 1 for x in current.beats if x <= 99.0)
        assert vm.snap_time(10000.51).snapped_s == 10000.5
        assert not vm.snap_time(10000.51, bypass=True).did_snap
        vm.dispose()


def test_clip_edges_respect_ties_drag_exclusions_and_track_replacement() -> None:
    clips = tuple(
        Clip(id=str(i), track_id="t", timing=ClipTiming(start_time=t, duration=1.0))
        for i, t in enumerate((14.125, 13.875))
    )
    doc = ProjectDocument(tracks=(Track(id="t", clips=clips),))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        vm.set_magnetic_target("beat", False)
        assert vm.content_duration_s() == 15.125
        assert vm.snap_time(14.0).snapped_s == 14.125
        assert vm.snap_time(14.0, exclude_clip_ids=frozenset({"0"})).snapped_s == 13.875
        h.ctx.session.new_project()
        assert vm.content_duration_s() == 10.0
        assert not vm.snap_time(14.0).did_snap
        vm.dispose()
