"""Headless checks of the engineering strip's read-only project and selection snapshots."""

from __future__ import annotations

from collections.abc import Iterator

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.dmx import NetworkConfig
from wubaiji.domain.enums import DmxProtocol
from wubaiji.domain.fixtures import FixtureGroup, FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.ui.shell._world_engineering_data import EngineeringData

pytestmark = pytest.mark.unit


def test_counts_distinguish_configured_outputs_from_patched_universes() -> None:
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="湖心夜景"),
        fixtures=(
            FixtureInstance(id="a", name="东灯", universe=2),
            FixtureInstance(id="b", name="西灯", universe=2, start_channel=5),
            FixtureInstance(id="c", name="中灯", universe=7),
        ),
        fixture_groups=(FixtureGroup(id="pair", fixture_ids=("a", "b")),),
        network_config=NetworkConfig(protocol=DmxProtocol.SACN, output_universes=(2, 7, 8, 8)),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        data = EngineeringData(h.ctx)
        snapshot = data.snapshot()
        assert snapshot.project_name == "湖心夜景"
        assert (snapshot.fixture_count, snapshot.group_count, snapshot.universe_count) == (3, 1, 2)
        assert (snapshot.protocol, snapshot.output_count) == ("sACN", 3)
        assert not snapshot.dirty
        assert not snapshot.has_path
        assert h.ctx.session.document is doc

        disabled = msgspec.structs.replace(doc.network_config, output_universes=())
        h.ctx.session.replace_document(msgspec.structs.replace(doc, network_config=disabled))
        assert data.snapshot().output_count == 0
        assert data.snapshot().universe_count == 2
        assert not h.sent_dmx_frames()


def test_ordered_selection_skips_stale_ids_and_clears_details() -> None:
    doc = ProjectDocument(
        fixtures=(
            FixtureInstance(id="a", def_id="missing", name="东灯"),
            FixtureInstance(id="b", def_id="p", name="西灯", universe=7, start_channel=9, pos_x=-125, pos_z=30),
        ),
        fixture_profiles=(FixtureProfile(id="p", name="洗墙灯"),),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        data = EngineeringData(h.ctx)
        selection = h.ctx.selection.set_fixtures(("stale", "b", "a", "b"))
        selected = data.snapshot()
        assert (selected.selected_count, selected.fixture_name, selected.model) == (2, "西灯", "洗墙灯")
        assert selected.address == "U7 · 009"
        assert selected.position_m == (-1.25, 0.3, 0.0)
        assert h.ctx.selection.snapshot is selection
        h.ctx.selection.set_fixtures(("a",))
        assert data.snapshot().model == "missing"
        h.ctx.selection.clear_fixtures()
        empty = data.snapshot()
        assert empty.selected_count == 0
        assert empty.fixture_name == empty.model == empty.address == ""
        assert empty.position_m is None


def test_new_project_with_same_revision_and_id_replaces_cached_device() -> None:
    old = FixtureInstance(id="a", name="旧灯", universe=1)
    new = FixtureInstance(id="a", name="替换灯", universe=8, start_channel=512)
    doc = ProjectDocument(fixtures=(old,))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        data = EngineeringData(h.ctx)
        h.ctx.selection.set_fixtures(("a",))
        assert data.snapshot().fixture_name == old.name
        h.ctx.session.new_project(document=ProjectDocument(metadata=ProjectMetadata(name="新场景"), fixtures=(new,)))
        snapshot = data.snapshot()
        assert (snapshot.project_name, snapshot.fixture_name, snapshot.address) == ("新场景", "替换灯", "U8 · 512")
        h.ctx.session.new_project()
        blank = data.snapshot()
        assert blank.fixture_count == blank.universe_count == blank.selected_count == 0
        assert not blank.address
        assert blank.position_m is None


def test_profile_and_scene_edits_then_save_without_document_replacement() -> None:
    lamp = FixtureInstance(id="a", def_id="p", pos_x=375.0)
    doc = ProjectDocument(fixtures=(lamp,), fixture_profiles=(FixtureProfile(id="p", name="旧型号"),))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        data = EngineeringData(h.ctx)
        h.ctx.selection.set_fixtures(("a",))
        assert data.snapshot().position_m == (3.75, 0.0, 0.0)
        renamed = msgspec.structs.replace(doc, fixture_profiles=(FixtureProfile(id="p", name="新型号"),))
        h.ctx.session.replace_document(renamed)
        assert data.snapshot().model == "新型号"
        scene = Environment3DDoc(owned_positions={"a": (0.0, 0.0, 0.0)})
        edited = msgspec.structs.replace(renamed, substores=ProjectSubstores(engine3d_state=scene))
        current = h.ctx.session.replace_document(edited)
        updated = data.snapshot()
        assert updated.model == "新型号"
        assert updated.position_m == (0.0, 0.0, 0.0)
        assert updated.dirty
        assert not updated.has_path
        h.ctx.session.mark_saved("scene.dmxt")
        saved = data.snapshot()
        assert h.ctx.session.document is current
        assert not saved.dirty
        assert saved.has_path
        assert data.snapshot() is saved


class _CountedFixtures(tuple[FixtureInstance, ...]):
    scans = 0

    def __iter__(self) -> Iterator[FixtureInstance]:
        self.scans += 1
        return super().__iter__()


def test_idle_refresh_selection_and_title_edits_reuse_the_fixture_index() -> None:
    fixtures = _CountedFixtures(
        FixtureInstance(id=str(i), name=f"灯 {i}", universe=i // 512 + 1, start_channel=i % 512 + 1)
        for i in range(2048)
    )
    doc = ProjectDocument(fixtures=fixtures)
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        before = fixtures.scans
        data = EngineeringData(h.ctx)
        initial = data.snapshot()
        assert initial.fixture_count == 2048
        assert fixtures.scans == before + 1
        for index in (2047, 37, 1023, 0):
            h.ctx.selection.set_fixtures((str(index),))
            selected = data.snapshot()
            assert selected.fixture_name == f"灯 {index}"
            for _ in range(100):
                assert data.snapshot() is selected
        assert fixtures.scans == before + 1

        h.ctx.session.replace_document(msgspec.structs.replace(doc, metadata=ProjectMetadata(name="重命名")))
        # The session prunes selection on commit. Only measure the strip after that work.
        after_commit = fixtures.scans
        assert data.snapshot().project_name == "重命名"
        assert fixtures.scans == after_commit
