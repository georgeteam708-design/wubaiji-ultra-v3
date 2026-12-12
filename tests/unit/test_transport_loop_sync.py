"""Project loop playback, audio synchronization and invalid range handling."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import LoopRegion, TimelineMarker

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("step", "expected"), [(2.0, 5.0), (8.25, 5.25)])
def test_project_loop_syncs_audio_once_on_wrap(step: float, expected: float) -> None:
    doc = ProjectDocument(loop=LoopRegion(5.0, 8.0))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        playback = h.ctx.playback
        assert playback.telemetry().loop_enabled
        playback.play(start_time_s=5.0)
        with patch.object(h.audio, "seek", wraps=h.audio.seek) as seek:
            playback.step_tick(1.0)
            assert playback.telemetry().position_s == 6.0
            seek.assert_not_called()
            playback.step_tick(step)
            assert playback.telemetry().position_s == h.audio.position_s() == expected
            seek.assert_called_once_with(expected)
        assert h.ctx.session.document is doc
        assert not h.ctx.session.is_dirty


def test_pause_and_stop_preserve_project_loop_until_document_changes() -> None:
    doc = ProjectDocument(loop=LoopRegion(0.0, 3.0))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        playback = h.ctx.playback
        playback.play(start_time_s=2.0)
        playback.pause()
        playback.step_tick(2.0)
        assert playback.telemetry().position_s == 2.0
        playback.play()
        playback.step_tick(1.0)
        assert playback.telemetry().position_s == h.audio.position_s() == 0.0
        playback.stop()
        assert playback.telemetry().loop_enabled
        h.ctx.session.new_project()
        assert not playback.telemetry().loop_enabled
        playback.play()
        playback.step_tick(4.0)
        assert playback.telemetry().position_s == 4.0


@pytest.mark.parametrize(
    ("loop", "duration"),
    [
        (LoopRegion(0.0, 2.0, enabled=False), 2.0),
        (LoopRegion(float("nan"), 2.0), 1.0),
        (LoopRegion(0.0, float("nan")), 1.0),
        (LoopRegion(0.0, float("inf")), 1.0),
    ],
)
def test_disabled_or_nonfinite_project_range_does_not_wrap(loop: LoopRegion, duration: float) -> None:
    doc = ProjectDocument(loop=loop, markers=(TimelineMarker(1.0),))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        playback = h.ctx.playback
        assert not playback.telemetry().loop_enabled
        assert playback.telemetry().duration_s == duration
        playback.play()
        with patch.object(h.audio, "seek") as seek:
            playback.step_tick(2.5)
            assert playback.telemetry().position_s == 2.5
            seek.assert_not_called()
