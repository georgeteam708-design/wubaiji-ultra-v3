"""Programme list projections stay lightweight while arranging a show."""

from __future__ import annotations

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.commands import UpsertTrackCommand
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import TimelineProgram, Track
from wubaiji.ui.panels.programme.viewmodel import ProgrammeViewModel

pytestmark = pytest.mark.unit


def test_filters_share_rows_and_do_not_change_total_or_active_programme() -> None:
    doc = ProjectDocument(programs=(TimelineProgram(id="a", name="序曲"), TimelineProgram(id="b", name="终章")))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = ProgrammeViewModel(h.ctx)
        first, second = vm.list_items()
        vm.set_filter(" B ")
        assert vm.list_items()[0] is second
        vm.set_filter("不存在")
        assert vm.list_items() == ()
        assert vm.total_count == 2
        assert vm.active_program_id() == first.program_id
        vm.set_filter("")
        assert vm.list_items()[0] is first
        vm.close()


def test_programme_changes_invalidate_projection_but_unrelated_edits_do_not() -> None:
    doc = ProjectDocument(programs=(TimelineProgram(id="a"), TimelineProgram(id="b")))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = ProgrammeViewModel(h.ctx)
        original = vm.list_items()
        refreshes = []
        vm.subscribe(lambda: refreshes.append(vm.list_items()))
        metadata = msgspec.structs.replace(doc.metadata, name="另一工程名")
        h.ctx.session.replace_document(msgspec.structs.replace(doc, metadata=metadata))
        assert not refreshes
        assert vm.list_items() is original
        h.ctx.commands.execute(UpsertTrackCommand(Track(id="one")))
        assert refreshes[-1][0].track_count == 1
        assert vm.activate_program("b")
        assert refreshes[-1][1].is_active
        assert h.ctx.commands.undo() is not None
        assert refreshes[-1][0].is_active
        vm.close()
