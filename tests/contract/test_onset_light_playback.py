"""Persist the accepted RGB masks and evaluate both muted and explicitly enabled tracks."""

from __future__ import annotations

import msgspec
import pytest

from wubaiji.application.commands import UpsertTrackCommand, get_document_tracks
from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.onset_lights import (
    LightSettings,
    append_lights,
    build_light_track,
    preview_lights,
    resolve_rig,
)
from wubaiji.application.playback_service import PurePythonTimelineBackend
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.native_adapters import NativeTimelineBackend

pytestmark = pytest.mark.contract


@pytest.mark.parametrize("backend_type", [PurePythonTimelineBackend, NativeTimelineBackend])
def test_rgb_peaks_survive_dmxt_with_no_ownership_of_other_functions(
    backend_type: type[PurePythonTimelineBackend] | type[NativeTimelineBackend],
) -> None:
    base = ProjectDocument(
        fixture_profiles=(FixtureProfile("rgb", channels=("pump", "R", "G", "B", "motor_x")),),
        fixtures=(
            FixtureInstance("a", "rgb", universe=3, start_channel=6),
            FixtureInstance("b", "rgb", universe=8, start_channel=508),
        ),
    )
    index = NoteIndex(NoteTranscript((TranscribedNote(0.5, 0.9, 60, 127, 0, 0),), "MIDI"))
    rows = preview_lights(index, (0, 1.0), 0.5, LightSettings((212, 0, 72), 100))
    track = build_light_track(resolve_rig(base, ("a", "b")), rows, name="灯", source=index.source)
    result = append_lights(base, track).apply(base)
    codec = DmxtCodec()
    reopened = codec.decode(codec.encode(result, options={"binary": True}).payload).document
    stored = get_document_tracks(reopened)[-1]
    assert stored.muted
    assert stored.clips[0].metadata.score_meta == track.clips[0].metadata.score_meta
    assert stored.clips[0].active_channels_by_universe == {3: (7, 8, 9), 8: (509, 510, 511)}
    backend = backend_type()
    backend.load_document(reopened)
    assert not any(any(mask) for _, mask in backend.evaluate_at(1.1).values())
    enabled = msgspec.structs.replace(stored, muted=False)
    backend.load_document(UpsertTrackCommand(enabled).apply(reopened))
    peak = backend.evaluate_at(1.1)
    for u, start in ((3, 6), (8, 508)):
        values, mask = peak[u]
        assert values[start : start + 3] == bytes((212, 0, 72))
        assert tuple(i + 1 for i, v in enumerate(mask) if v) == (start + 1, start + 2, start + 3)
        assert not any(values[:start])
        assert not any(values[start + 3 :])
    assert not any(any(mask) for _, mask in backend.evaluate_at(1.6).values())
