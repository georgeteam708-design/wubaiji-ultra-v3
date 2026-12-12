"""One approved stage gesture becomes one reversible, output-free document mutation."""

from __future__ import annotations

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.domain.timeline import TimelineProgram
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.scene_snapshot import MAX_VIRTUAL_FILL_POINTS
from wubaiji.ui.panels.programme.viewmodel import ProgrammeViewModel
from wubaiji.ui.panels.scene3d.catalog import load_builtin_device_cards
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.scene3d.world_builder import MAX_BATCH, MAX_UNIVERSE, Points, WorldBuilder

pytestmark = pytest.mark.unit
_POINTS: Points = ((0.0, 0.0, 0.0), (-1.5, 2.75, -4.0), (0.125, 0.0, 8.0))


def test_component_batch_is_ordered_and_reversible_without_output() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        before = h.ctx.session.document
        keys = WorldBuilder(h.ctx).place("wall", _POINTS)
        assert len(set(keys)) == len(_POINTS)
        doc = h.ctx.session.document
        assert doc.revision == before.revision + 1
        assert doc.patch_rev == before.patch_rev
        rows = doc.substores.engine3d_state.scene_assets
        assert tuple(r["id"] for r in rows) == keys
        assert tuple(tuple(r["position"]) for r in rows) == _POINTS
        assert h.ctx.commands.undo() is not None
        assert not h.ctx.session.document.substores.engine3d_state.scene_assets
        assert not h.ctx.session.is_dirty
        assert h.ctx.commands.redo() is not None
        assert h.ctx.session.document.substores.engine3d_state.scene_assets == rows
        assert not h.sent_dmx_frames()


def test_enabled_fill_budget_is_checked_before_the_entire_batch() -> None:
    env = Environment3DDoc(virtual_fill_points=({"id": "quiet", "enabled": False},))
    doc = ProjectDocument(substores=ProjectSubstores(engine3d_state=env))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        builder = WorldBuilder(h.ctx)
        builder.place("fill", (_POINTS[0],) * (MAX_VIRTUAL_FILL_POINTS - 1))
        before = h.ctx.session.document
        with pytest.raises(ValueError, match="补光"):
            builder.place("fill", _POINTS[:2])
        assert h.ctx.session.document is before
        (key,) = builder.place("fill", _POINTS[1:2])
        rows = h.ctx.session.document.substores.engine3d_state.virtual_fill_points
        assert len(rows) == MAX_VIRTUAL_FILL_POINTS + 1
        assert rows[-1]["id"] == key
        assert rows[-1]["position"] == list(_POINTS[1])
        assert not h.ctx.session.document.substores.engine3d_state.scene_assets


def test_fixture_batch_fills_gaps_skips_full_universes_and_preserves_world_coordinates() -> None:
    profile = FixtureProfile("rgb", channel_count=1, channels=("R", "G", "B"))
    doc = ProjectDocument(
        fixture_profiles=(
            profile,
            FixtureProfile("tail", channel_count=506),
            FixtureProfile("full", channel_count=512),
        ),
        fixtures=(
            FixtureInstance("prior", def_id="rgb", start_channel=4, pos_x=37.0),
            FixtureInstance("tail", def_id="tail", start_channel=7),
            FixtureInstance("used", def_id="full", universe=2),
            FixtureInstance("other", def_id="rgb", universe=3, start_channel=3),
        ),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = Scene3DViewModel(h.ctx)
        assert vm.suggest_next_dmx_address(3) == (1, 1)
        keys = WorldBuilder(h.ctx).place("fixture:rgb", _POINTS)
        updated = h.ctx.session.document
        assert updated.patch_rev == doc.patch_rev + 1
        assert updated.fixture_profiles == doc.fixture_profiles
        assert updated.fixtures[:4] == doc.fixtures
        added = updated.fixtures[4:]
        assert tuple(f.id for f in added) == keys
        assert [(f.universe, f.start_channel) for f in added] == [(1, 1), (3, 6), (3, 9)]
        assert vm.suggest_next_dmx_address(3) == (3, 12)
        assert (added[1].pos_x, added[1].pos_y, added[1].pos_z) == (-150.0, -400.0, 275.0)
        codec = DmxtCodec()
        reopened = codec.decode(codec.encode(updated, options={"binary": True}).payload).document
        owned = reopened.substores.engine3d_state.owned_positions
        assert tuple(resolve_fixture_position_m(f, owned) for f in reopened.fixtures[4:]) == _POINTS
        assert h.ctx.commands.undo() is not None
        assert h.ctx.session.document.fixtures == doc.fixtures
        assert not h.ctx.session.document.substores.engine3d_state.owned_positions
        assert not h.sent_dmx_frames()
        vm.dispose()


def test_library_fixture_uses_the_same_allocator_and_one_profile_for_all_copies() -> None:
    card = load_builtin_device_cards()[0]
    with ScenarioHarness(load_builtins=False) as h:
        builder = WorldBuilder(h.ctx)
        builder.place(f"fixture:{card.card_id}", _POINTS)
        doc = h.ctx.session.document
        (profile,) = doc.fixture_profiles
        assert profile.id == card.card_id
        assert all(f.def_id == profile.id for f in doc.fixtures)
        vm = Scene3DViewModel(h.ctx)
        with pytest.raises(ValueError, match="占用"):
            vm.spawn_fixture_from_profile(profile.id, universe=1, start_channel=1)
        assert h.ctx.session.document is doc
        expected = vm.suggest_next_dmx_address(profile.effective_channel_count())
        single = vm.spawn_fixture_from_profile(profile.id)
        assert single is not None
        assert (single.universe, single.start_channel) == expected
        assert h.ctx.session.document.fixture_profiles == (profile,)
        vm.dispose()


@pytest.mark.parametrize(
    ("component", "points"),
    [
        ("wall", ()),
        ("wall", _POINTS * (MAX_BATCH // 3 + 1)),
        ("drone", (_POINTS[0], (0.0, float("nan"), 1.0))),
        ("fill", ((float("inf"), 0.0, 0.0),)),
        ("camera", ((True, 0.0, 0.0),)),
        ("fixture:missing", _POINTS),
        ("fixture:wide", _POINTS),
        ("scene_model", _POINTS),
        ("unknown", _POINTS),
    ],
)
def test_invalid_placements_are_atomic(component: str, points: Points) -> None:
    doc = ProjectDocument(fixture_profiles=(FixtureProfile("wide", channel_count=513),))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        with pytest.raises(ValueError, match=r"一次可放置|有效|通道数|模型文件"):
            WorldBuilder(h.ctx).place(component, points)
        assert h.ctx.session.document is doc
        assert h.ctx.commands.undo() is None
        assert not h.sent_dmx_frames()


def test_last_universe_capacity_failure_never_commits_a_partial_batch() -> None:
    doc = ProjectDocument(fixture_profiles=(FixtureProfile("full", channel_count=512),))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        with pytest.raises(ValueError, match="空闲通道"):
            WorldBuilder(h.ctx).place_fixtures("full", _POINTS, universe=MAX_UNIVERSE)
        assert h.ctx.session.document is doc
        assert h.ctx.commands.undo() is None


def test_preview_cannot_be_committed_after_switching_programme() -> None:
    doc = ProjectDocument(
        metadata=ProjectMetadata(current_program_id="a"),
        programs=(TimelineProgram("a"), TimelineProgram("b")),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        builder = WorldBuilder(h.ctx)
        vm = ProgrammeViewModel(h.ctx)
        assert vm.activate_program("b")
        switched = h.ctx.session.document
        with pytest.raises(ValueError, match="节目"):
            builder.place("wall", _POINTS)
        assert h.ctx.session.document is switched
        assert h.ctx.commands.undo() is not None
        assert h.ctx.session.document.metadata.current_program_id == "a"
        vm.dispose()
