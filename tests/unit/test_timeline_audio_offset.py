"""Audio placement for imported notes follows the active programme, including zero."""

from __future__ import annotations

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.music_guide import NoteIndex
from wubaiji.domain.audio import AudioFeatures
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import AudioClipStateDoc, ProjectSubstores
from wubaiji.domain.timeline import TimelineProgram
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.ui.panels.programme.viewmodel import ProgrammeViewModel
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def _show() -> ProjectDocument:
    return ProjectDocument(
        metadata=ProjectMetadata(current_program_id="a", audio_path="song.wav"),
        programs=(
            TimelineProgram("a", audio_path="song.wav", audio_clip_state={"start_time": 4.5}),
            TimelineProgram("b", audio_path="song.wav", audio_clip_state={"start_time": 0}),
            TimelineProgram("c", audio_path="song.wav"),
        ),
        substores=ProjectSubstores(audio_clip_state=AudioClipStateDoc(start_time=1.0)),
    )


@pytest.mark.parametrize("container", ["json", "dmxt3"])
def test_note_extent_after_switch_and_reopen(container: str) -> None:
    codec = DmxtCodec()
    index = NoteIndex(NoteTranscript((TranscribedNote(0.25, 12.0, 60, 90, 0, 0),), "MIDI"))
    with ScenarioHarness(initial_document=_show(), load_builtins=False) as h:
        h.ctx.codecs.register(codec)
        vm = TimelineViewModel(h.ctx)
        programmes = ProgrammeViewModel(h.ctx)
        guide = h.ctx.music_guide
        for programme, offset in (("a", 4.5), ("b", 0.0), ("c", 1.0)):
            assert programmes.activate_program(programme)
            assert vm.audio_start_s == offset
            payload = codec.encode(vm.document, options={"container": container}).payload
            h.ctx.session.open_bytes(payload)
            ticket = guide.begin()
            assert ticket is not None
            assert guide.finish(ticket, index)
            assert vm.audio_start_s == offset
            assert vm.content_duration_s() == 12.0 + offset
            assert vm.document.substores.audio_clip_state.start_time == 1.0
            assert not h.ctx.session.is_dirty
        programmes.dispose()
        vm.dispose()


def test_mcp_replacement_uses_new_audio_placement_until_undo() -> None:
    doc = _show()
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        assert vm.audio_start_s == 4.5
        # import_project_audio replaces the root path and placement together.
        new_audio = msgspec.structs.replace(
            doc,
            metadata=msgspec.structs.replace(doc.metadata, audio_path="replacement.wav"),
            substores=ProjectSubstores(audio_clip_state=AudioClipStateDoc(start_time=0.25)),
        )
        h.ctx.session.replace_document(new_audio, label="mcp:import_project_audio", record_undo=True)
        assert vm.audio_start_s == 0.25
        assert h.ctx.commands.undo() is not None
        assert vm.audio_start_s == 4.5
        vm.dispose()


def test_root_audio_features_include_placement_only_when_loaded() -> None:
    doc = ProjectDocument(substores=ProjectSubstores(audio_clip_state=AudioClipStateDoc(start_time=16.0)))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        assert vm.audio_start_s == 16.0
        assert vm.content_duration_s() == 10.0
        vm.set_audio_features(AudioFeatures(duration=24.0))
        assert vm.content_duration_s() == 40.0
        vm.dispose()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1.25", 1.25),
        (None, 0.0),
        (True, 0.0),
        (-3.0, 0.0),
        ("NaN", 0.0),
        (float("inf"), 0.0),
        pytest.param(10**400, 0.0, id="overflow"),
    ],
)
def test_legacy_programme_start_is_finite_and_nonnegative(raw: object, expected: float) -> None:
    doc = ProjectDocument(programs=(TimelineProgram("a", audio_clip_state={"start_time": raw}),))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        assert vm.audio_start_s == expected
        vm.dispose()
