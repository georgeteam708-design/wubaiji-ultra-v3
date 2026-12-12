"""Ensure a project's first programme never discards a root-only timeline."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.commands import UpsertTrackCommand, get_document_tracks
from wubaiji.application.project_session import merge_project_documents
from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import Clip, TimelineProgram, Track
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.ui.panels.programme.viewmodel import ProgrammeViewModel

pytestmark = pytest.mark.unit


def _draft_track() -> Track:
    frame = DmxFrame(universe=1, timestamp=0.0, data=bytes(range(256)) * 2)
    return Track(id="draft", clips=(Clip(id="live", track_id="draft", frames=(frame,)),))


def _reload(document: ProjectDocument, *, binary: bool) -> ProjectDocument:
    codec = DmxtCodec()
    result = codec.decode(codec.encode(document, options={"binary": binary}).payload)
    assert not result.warnings
    return result.document


def test_create_first_programme_preserves_draft_and_undo_as_one_edit() -> None:
    base = ProjectDocument(metadata=ProjectMetadata(name="序曲", audio_path="intro.wav"))
    with ScenarioHarness(initial_document=base, load_builtins=False) as h:
        session = h.ctx.session
        h.ctx.commands.execute(UpsertTrackCommand(_draft_track()))
        draft = session.document.tracks
        vm = ProgrammeViewModel(h.ctx)
        new = vm.create_program("第二幕")
        assert [(p.name, p.clip_count, p.is_active) for p in vm.list_items()] == [
            ("序曲", 1, False),
            ("第二幕", 0, True),
        ]
        assert session.document.tracks == ()
        assert session.document.programs[0].tracks is draft
        assert session.document.programs[0].audio_path == "intro.wav"
        assert session.document.metadata.audio_path == ""
        assert h.ctx.commands.undo() is not None
        assert session.document.programs == ()
        assert session.document.tracks == draft
        assert h.ctx.selection.active_programme_id == ""
        assert h.ctx.commands.redo() is not None
        assert vm.active_program_id() == new.program_id
        assert h.ctx.selection.active_programme_id == new.program_id
        assert vm.activate_program(vm.list_items()[0].program_id)
        assert session.document.metadata.audio_path == "intro.wav"
        assert session.document.tracks == draft
        assert _reload(session.document, binary=True).tracks == draft
        vm.dispose()


@pytest.mark.parametrize("draft_first", [False, True])
def test_merge_draft_and_programmes_keeps_both_and_the_active_mirror(draft_first: bool) -> None:
    draft = ProjectDocument(
        metadata=ProjectMetadata(name="草稿", current_program_id="main"),
        tracks=(_draft_track(),),
    )
    main = TimelineProgram(id="main", name="主节目", tracks=(Track(id="main-track"),))
    show = ProjectDocument(
        metadata=ProjectMetadata(current_program_id="main"),
        programs=(TimelineProgram(id="first"), main),
        tracks=main.tracks,
    )
    base, incoming = (draft, show) if draft_first else (show, draft)
    with ScenarioHarness(initial_document=base, load_builtins=False) as h:
        merged = h.ctx.session.merge_document(incoming)
        assert merged.programs == merge_project_documents(base, incoming).programs
        assert len({p.id for p in merged.programs}) == 3
        assert merged.get_program("main") == main
        assert merged.tracks == base.tracks == get_document_tracks(merged)
        restored = _reload(merged, binary=False)
        assert restored.tracks == base.tracks
        assert next(p for p in restored.programs if p.name == "草稿").tracks == draft.tracks
        assert h.ctx.commands.undo() is not None
        assert h.ctx.session.document.programs == base.programs
        assert h.ctx.session.document.tracks == base.tracks


def test_merging_programmes_does_not_flush_another_song_into_the_active_one() -> None:
    one = TimelineProgram(id="one", tracks=(Track(id="intro"),))
    two = TimelineProgram(id="two", tracks=(Track(id="outro"),))
    base = ProjectDocument(programs=(one,), tracks=one.tracks)
    incoming = ProjectDocument(programs=(two,), tracks=two.tracks)
    with ScenarioHarness(initial_document=base, load_builtins=False) as h:
        merged = h.ctx.session.merge_document(incoming)
        assert merged.tracks == one.tracks
        vm = ProgrammeViewModel(h.ctx)
        assert vm.activate_program("two")
        assert h.ctx.session.document.programs == (one, two)
        assert h.ctx.commands.undo() is not None
        assert h.ctx.selection.active_programme_id == "one"
        assert h.ctx.commands.redo() is not None
        assert h.ctx.selection.active_programme_id == "two"
        vm.dispose()


def test_delete_implicit_first_programme_updates_root_mirror() -> None:
    first = TimelineProgram(id="one", tracks=(_draft_track(),))
    second = TimelineProgram(id="two", tracks=(Track(id="two"),), audio_path="second.wav")
    original = ProjectDocument(programs=(first, second), tracks=first.tracks)
    with ScenarioHarness(initial_document=original, load_builtins=False) as h:
        vm = ProgrammeViewModel(h.ctx)
        assert vm.delete_program("one")
        assert vm.active_program_id() == "two"
        assert h.ctx.session.document.tracks == second.tracks
        assert h.ctx.session.document.metadata.audio_path == second.audio_path
        vm.dispose()


def test_empty_project_and_root_only_merge_do_not_create_extra_programmes() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        vm = ProgrammeViewModel(h.ctx)
        first = vm.create_program()
        assert vm.list_items() == (first,)
        vm.dispose()
    merged = merge_project_documents(ProjectDocument(tracks=(Track(id="a"),)), ProjectDocument(tracks=(Track(id="b"),)))
    assert not merged.programs
    assert tuple(t.id for t in merged.tracks) == ("a", "b")
