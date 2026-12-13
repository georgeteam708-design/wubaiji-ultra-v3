"""Stale drag previews must never remove or overwrite clips after an intervening edit."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def _project(start: float = 1.0) -> ProjectDocument:
    clip = Clip(id="water", track_id="from", timing=ClipTiming(start_time=start, duration=2.0))
    return ProjectDocument(tracks=(Track(id="from", clips=(clip,)), Track(id="to"), Track(id="other")))


@pytest.fixture
def preview() -> Iterator[tuple[TimelineViewModel, ScenarioHarness]]:
    with ScenarioHarness(initial_document=_project(), load_builtins=False) as harness:
        vm = TimelineViewModel(harness.ctx)
        try:
            assert vm.begin_drag("water", origin_time_s=1.0)
            drag = vm.update_drag(4.0, target_track_id="to", alt_bypass=True)
            assert drag is not None
            assert drag.preview_clips["water"] == ("to", 4.0, 2.0)
            yield vm, harness
        finally:
            vm.dispose()


def test_deleting_destination_during_drag_keeps_source_and_one_undo(
    preview: tuple[TimelineViewModel, ScenarioHarness],
) -> None:
    vm, harness = preview
    assert vm.remove_track("to")
    after_delete = vm.document
    assert not vm.commit_drag()
    assert vm.document is after_delete
    assert vm.tracks[0].clips == _project().tracks[0].clips
    assert harness.ctx.commands.undo() is not None
    assert vm.tracks == _project().tracks


@pytest.mark.parametrize("track_id", ["from", "to"])
def test_locking_either_endpoint_cancels_the_move(
    preview: tuple[TimelineViewModel, ScenarioHarness], track_id: str
) -> None:
    vm, _ = preview
    before = vm.document
    assert vm.toggle_lock(track_id)
    assert vm.drag_session is None
    assert vm.update_drag(6.0, target_track_id="to", alt_bypass=True) is None
    assert not vm.commit_drag()
    assert vm.document is before


def test_document_switch_cancels_even_if_track_and_clip_ids_match(
    preview: tuple[TimelineViewModel, ScenarioHarness],
) -> None:
    vm, harness = preview
    current = harness.ctx.session.replace_document(_project(30.0))
    assert vm.drag_session is None
    assert not vm.commit_drag()
    assert vm.document is current
    assert vm.tracks[0].clips[0].start_time == 30.0


def test_unrelated_lock_keeps_move_and_trim_undoable(preview: tuple[TimelineViewModel, ScenarioHarness]) -> None:
    vm, harness = preview
    assert vm.toggle_lock("other")
    assert vm.commit_drag()
    assert not vm.tracks[0].clips
    moved = vm.tracks[1].clips[0]
    assert (moved.track_id, moved.start_time, moved.duration) == ("to", 4.0, 2.0)
    assert vm.begin_drag("water", mode="trim_left", origin_time_s=4.0)
    vm.update_drag(4.5, alt_bypass=True)
    assert vm.commit_drag()
    assert vm.tracks[1].clips[0].duration == 1.5
    assert harness.ctx.commands.undo() is not None
    assert vm.tracks[1].clips == (moved,)
    assert harness.ctx.commands.undo() is not None
    assert vm.tracks == _project().tracks


def test_commit_rechecks_document_when_change_notification_is_unavailable() -> None:
    session = SimpleNamespace(document=_project())
    vm = TimelineViewModel(SimpleNamespace(session=session))
    assert vm.begin_drag("water", origin_time_s=1.0)
    vm.update_drag(4.0, target_track_id="to", alt_bypass=True)
    session.document = ProjectDocument(tracks=(vm.tracks[0],))
    assert not vm.commit_drag()
    assert vm.drag_session is None
