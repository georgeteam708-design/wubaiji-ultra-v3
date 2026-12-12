from __future__ import annotations

import math

import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.commands import UpsertTrackCommand, get_document_tracks
from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.onset_lights import (
    LightSettings,
    append_lights,
    build_light_track,
    preview_lights,
    resolve_rig,
)
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import PROJECT_END_US, TimelineMarker, TimelineProgram, Track
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote

pytestmark = pytest.mark.unit


def _doc() -> ProjectDocument:
    keep = Track("keep")
    return ProjectDocument(
        metadata=ProjectMetadata(current_program_id="current"),
        programs=(TimelineProgram("untouched"), TimelineProgram("current", tracks=(keep,))),
        tracks=(keep,),
        markers=(TimelineMarker(7.0, "高潮"),),
        fixtures=(
            FixtureInstance("lamp", "mixed", universe=3, start_channel=12),
            FixtureInstance("pixel", "dual", universe=9, start_channel=1),
            FixtureInstance("shared", "mixed", universe=7, start_channel=10),
            FixtureInstance("other", "hydraulic", universe=7, start_channel=11),
            FixtureInstance("bad", "dual", universe=7, start_channel=510),
            FixtureInstance("half", "missing", universe=5),
        ),
        fixture_profiles=(
            FixtureProfile("mixed", channels=("pump", "green", "red", "motor_x", "blue")),
            FixtureProfile("dual", channels=("R", "G", "B", "W", "R", "G", "B", "W")),
            FixtureProfile("hydraulic", channels=("pump",)),
            FixtureProfile("missing", channels=("R", "B")),
        ),
    )


def test_only_selected_complete_non_overlapping_rgb_banks_gain_ownership() -> None:
    doc = _doc()
    assert resolve_rig(doc, ()).count == 0
    assert resolve_rig(doc, ("shared", "half", "other", "bad", "gone")).count == 0
    rig = resolve_rig(doc, ("lamp", "pixel", "lamp"))
    assert rig.count == 2
    assert rig.channels() == {3: (13, 14, 16), 9: (1, 2, 3, 5, 6, 7)}
    first, second = rig.frames(LightSettings().rgb)
    red, green, blue = LightSettings().rgb
    assert first.data[11:16] == bytes((0, green, red, 0, blue))
    assert second.data[:8] == bytes((red, green, blue, 0)) * 2


def _notes() -> NoteIndex:
    return NoteIndex(
        NoteTranscript(
            (
                TranscribedNote(0.1, 1.3, 36, 90, 0, 0),
                TranscribedNote(1.0, 1.4, 60, 95, 0, 0),
                TranscribedNote(1.0, 1.5, 72, 127, 0, 0),
                TranscribedNote(1.05, 1.2, 70, 100, 0, 0),
                TranscribedNote(1.2, 1.5, 68, 127, 0, 0, confidence=0.1),
                TranscribedNote(1.3, 1.31, 55, 0, 0, 0),
                TranscribedNote(1.7, 2.4, 47, 64, 0, 0),
                TranscribedNote(2.0, 3.0, 55, 120, 0, 0),
            ),
            "MIDI",
        )
    )


def test_half_open_onsets_offset_chords_confidence_duration_and_velocity() -> None:
    rows = preview_lights(_notes(), (1, 2), 0.5, LightSettings((127, 0, 64), 100))
    assert tuple(p.start for p in rows) == (1.5, 1.8, 2.2)
    assert tuple(p.duration for p in rows) == pytest.approx((0.3, 0.05, 0.3))
    assert rows[0].note.pitch == 72
    assert rows[0].rgb == rows[1].rgb == (127, 0, 64)
    assert rows[2].rgb == (64, 0, 32)
    assert preview_lights(_notes(), (0, 1.04), -1.0, LightSettings()) == ()
    assert preview_lights(_notes(), (0, 1.1), -1.0, LightSettings(level_pct=0))[0].rgb == (0, 0, 0)
    assert preview_lights(_notes(), (0, 2), -1.5, LightSettings())[0].note.pitch == 47


def test_no_hidden_truncation_and_no_uncertain_time() -> None:
    index = NoteIndex(NoteTranscript(tuple(TranscribedNote(i, i + 0.1, 60, 90, 0, 0) for i in range(65)), "MIDI"))
    with pytest.raises(ValueError, match="64"):
        preview_lights(index, (0, 65), 0, LightSettings())
    with pytest.raises(ValueError, match="选区"):
        preview_lights(index, (0, 65), math.nan, LightSettings())
    assert len(preview_lights(index, (0, 65), 0, LightSettings(gap_ms=2000))) == 33
    with pytest.raises(ValueError, match="RGB"):
        build_light_track(resolve_rig(_doc(), ()), (), name="空", source="MIDI")


def test_last_note_stops_at_project_limit() -> None:
    limit = PROJECT_END_US / 1e6
    settings = LightSettings()
    pulses = preview_lights(_notes(), (1.0, 2.0), limit - 1.125, settings)
    assert len(pulses) == 1
    assert pulses[0].start + pulses[0].duration == limit
    assert not preview_lights(_notes(), (1.0, 2.0), limit, settings)


def test_one_command_current_program_undo_redo_and_stale_preview() -> None:
    doc = _doc()
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        rig = resolve_rig(doc, ("lamp",))
        rows = preview_lights(_notes(), (1, 2), 0.5, LightSettings(follow_velocity=False))
        track = build_light_track(rig, (rows[0], rows[2]), name="灯", source="MIDI")
        a, b = track.clips
        assert a.end_time <= b.start_time
        assert b.end_time <= 2.5
        assert a.track_id == b.track_id == track.id
        assert a.id != b.id
        assert a.frames is b.frames
        assert a.fade.fade_out > 0
        assert track.muted
        assert a.metadata.score_meta["onset_light"]["pitch"] == 72
        bus = h.ctx.commands
        command = append_lights(doc, track)
        after = bus.execute(command)
        assert after.revision == doc.revision + 1
        assert after.patch_rev == doc.patch_rev
        assert after.programs[0] is doc.programs[0]
        assert after.markers == doc.markers
        assert after.tracks == get_document_tracks(after)
        assert after.tracks == (*doc.tracks, track)
        assert bus.execute(command) is after
        assert bus.undo() is not None
        assert h.ctx.session.document.tracks == doc.tracks
        assert bus.redo() is not None
        assert get_document_tracks(h.ctx.session.document)[-1] == track
        more = bus.execute(UpsertTrackCommand(Track("another")))
        assert bus.execute(command) is more
        assert h.sent_dmx_frames() == ()
