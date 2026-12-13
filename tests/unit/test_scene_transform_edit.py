"""Exercise shared stage selection, Y-up transforms, persistence and single-step history."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.scene_rig import build_scene_fixtures
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder

pytestmark = pytest.mark.unit
type Stage = tuple[ScenarioHarness, Scene3DViewModel, Scene3DViewModel]


@pytest.fixture
def stage() -> Iterator[Stage]:
    # The document order differs from selection order. Orientations also come from different sources.
    a = FixtureInstance(id="a", def_id="p", pos_x=100, pos_z=50, preview_physical={"rotation_deg": [0, 45, 0]})
    b = FixtureInstance(id="b", def_id="p", pos_x=300, pos_z=150, rot_y=5, start_channel=2)
    c = FixtureInstance(id="c", def_id="p", pos_x=500, start_channel=3)
    env = Environment3DDoc(owned_orientations={"b": (10, 0, 0)})
    doc = ProjectDocument(
        fixtures=(b, a, c),
        fixture_profiles=(FixtureProfile("p", channels=("R",)),),
        substores=ProjectSubstores(engine3d_state=env),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        objects, properties = Scene3DViewModel(h.ctx), Scene3DViewModel(h.ctx)
        try:
            objects.select_fixtures(("a", "b"))
            yield h, objects, properties
            assert not h.sent_dmx_frames()
        finally:
            objects.dispose()
            properties.dispose()


def _reopen(doc: ProjectDocument) -> ProjectDocument:
    codec = DmxtCodec()
    loaded = codec.decode(codec.encode(doc, options={"binary": True}).payload).document
    assert loaded is not None
    return loaded


def _check_history(h: ScenarioHarness, before: ProjectDocument, after: ProjectDocument) -> None:
    assert after.revision == before.revision + 1
    assert h.ctx.commands.undo() is not None
    restored = h.ctx.session.document
    assert restored.fixtures == before.fixtures
    assert restored.substores.engine3d_state == before.substores.engine3d_state
    assert h.ctx.commands.redo() is not None
    replayed = h.ctx.session.document
    assert replayed.fixtures == after.fixtures
    assert replayed.substores.engine3d_state == after.substores.engine3d_state


def test_fixture_group_uses_first_selected_translation_and_euler_delta_in_one_edit(stage: Stage) -> None:
    h, _, properties = stage
    original = h.ctx.session.document
    pose = properties.active_transform()
    assert pose is not None
    assert (pose.fixture_id, pose.kind, pose.count) == ("a", "fixture", 2)
    assert pose.rotation_deg == (0, 45, 0)
    assert properties.update_selected_transform(2, 0.75, -1, rotation_deg=(5, 60, 20))
    edited = h.ctx.session.document
    assert edited.fixtures[2] == original.fixtures[2]
    assert [(fx.universe, fx.start_channel) for fx in edited.fixtures] == [(1, 2), (1, 1), (1, 3)]
    b, a, _ = edited.fixtures
    assert (a.pos_x, a.pos_y, a.pos_z) == (200, -100, 75)
    assert (b.pos_x, b.pos_y, b.pos_z) == (400, -100, 175)
    for doc in (edited, _reopen(edited)):
        rows = {row["id"]: row for row in build_scene_fixtures(doc)}
        assert rows["a"]["anchor"] == (2, 0.75, -1)
        assert rows["b"]["anchor"] == (4, 1.75, -1)
        assert rows["a"]["rotation_deg"] == (5, 60, 20)
        assert rows["b"]["rotation_deg"] == (15, 15, 20)
    assert h.ctx.selection.fixture_ids == ("a", "b")
    _check_history(h, original, edited)


def test_height_only_edit_preserves_angles_and_no_op_does_not_consume_undo(stage: Stage) -> None:
    h, _, properties = stage
    original = h.ctx.session.document
    assert not properties.update_selected_transform(1, 0.5, 0)
    assert h.ctx.session.document is original
    assert properties.update_selected_transform(1, 0, 0)
    edited = h.ctx.session.document
    b, a, _ = build_scene_fixtures(edited)
    assert (a["anchor"], b["anchor"]) == ((1, 0, 0), (3, 1, 0))
    assert (a["rotation_deg"], b["rotation_deg"]) == ((0, 45, 0), (10, 0, 0))
    assert not properties.update_selected_transform(1, 0, 0, rotation_deg=(0, 45, 0))
    assert h.ctx.session.document is edited
    _check_history(h, original, edited)


def test_zero_angle_supersedes_imported_rotation_without_moving_the_fixture(stage: Stage) -> None:
    h, objects, properties = stage
    objects.select_fixtures(("a",))
    initial = h.ctx.session.document
    assert properties.update_selected_transform(1, 0.5, 0, rotation_deg=(0, 0, 0))
    edited = h.ctx.session.document
    assert edited.substores.engine3d_state.owned_positions == initial.substores.engine3d_state.owned_positions
    _, a, _ = build_scene_fixtures(_reopen(edited))
    assert a["rotation_deg"] == (0, 0, 0)
    assert a["anchor"] == (1, 0.5, 0)
    _check_history(h, initial, edited)


@pytest.mark.parametrize(("component", "kind"), [("fixture:p", "fixture"), ("wall", "asset"), ("fill", "fill")])
def test_placement_selects_exact_batch_for_both_panels_and_moves_only_new_objects(
    stage: Stage, component: str, kind: str
) -> None:
    h, objects, properties = stage
    keys = WorldBuilder(h.ctx).place(component, ((2, 0.5, -1), (-1, 1.25, 3)))
    placed = h.ctx.session.document
    assert h.ctx.selection.fixture_ids == (keys if kind == "fixture" else ())
    pose = properties.active_transform()
    assert pose is not None
    assert pose == objects.active_transform()
    assert (pose.fixture_id, pose.kind, pose.count) == (keys[0], kind, 2)
    assert (pose.x_m, pose.y_m, pose.z_m) == (2, 0.5, -1)
    if kind == "fill":
        assert pose.rotation_deg is None
        assert properties.update_selected_transform(0, 0, 0)
    else:
        assert properties.update_selected_transform(0, 0, 0, rotation_deg=(0, 30, 0))
    moved = h.ctx.session.document
    assert moved.fixtures[:3] == placed.fixtures[:3]
    restored = _reopen(moved)
    env = restored.substores.engine3d_state
    if kind == "fixture":
        positions = [env.owned_positions[key] for key in keys]
    else:
        rows = env.scene_assets if kind == "asset" else env.virtual_fill_points
        assert tuple(row["id"] for row in rows) == keys
        positions = [tuple(row["position"]) for row in rows]
        if kind == "asset":
            assert all(tuple(row["rotation_deg"]) == (0, 30, 0) for row in rows)
    assert positions == [(0, 0, 0), (-3, 0.75, 4)]
    _check_history(h, placed, moved)


def test_opening_inspector_after_placement_finds_the_last_batch_in_this_context_only() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        placed = WorldBuilder(h.ctx).place("wall", ((1, 2, 3), (4, 5, 6)))
        properties = Scene3DViewModel(h.ctx)
        try:
            pose = properties.active_transform()
            assert pose is not None
            assert (pose.fixture_id, pose.count) == (placed[0], 2)
            with ScenarioHarness(initial_document=h.ctx.session.document, load_builtins=False) as other:
                independent = Scene3DViewModel(other.ctx)
                try:
                    assert independent.active_transform() is None
                finally:
                    independent.dispose()
            assert properties.active_transform() == pose
        finally:
            properties.dispose()


def test_imported_model_follows_shared_selection_and_preserves_reference(stage: Stage, tmp_path: Path) -> None:
    h, objects, properties = stage
    h.ctx.session.mark_saved(str(tmp_path / "stage.dmxt"))
    source = tmp_path / "舞台.obj"
    source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    key = objects.import_model_file(str(source))
    assert key is not None
    imported = h.ctx.session.document
    assert not h.ctx.selection.fixture_ids
    pose = properties.active_transform()
    assert pose is not None
    assert (pose.fixture_id, pose.kind, pose.count) == (key, "asset", 1)
    objects.select_fixtures(("c",))
    fixture = properties.active_transform()
    assert fixture is not None
    assert fixture.fixture_id == "c"
    objects.set_active_item(key)
    assert not h.ctx.selection.fixture_ids
    assert properties.active_transform() == pose
    assert properties.update_selected_transform(-1.25, 2, 0, rotation_deg=(15, 45, 5))
    moved = h.ctx.session.document
    (model,) = _reopen(moved).substores.engine3d_state.scene_assets
    assert (model["id"], model["asset_path"]) == (key, source.name)
    assert tuple(model["position"]) == (-1.25, 2, 0)
    assert tuple(model["rotation_deg"]) == (15, 45, 5)
    assert moved.fixtures == imported.fixtures
    _check_history(h, imported, moved)


def test_locked_group_and_environment_selection_never_write_old_fixtures(stage: Stage) -> None:
    h, objects, properties = stage
    initial = h.ctx.session.document
    assert objects.toggle_lock("b")
    pose = properties.active_transform()
    assert pose is not None
    assert pose.locked
    assert not properties.update_selected_transform(0, 0, 0)
    assert not objects.toggle_lock("b")
    objects.set_active_item("env:scene_quality")
    assert not h.ctx.selection.fixture_ids
    assert properties.active_transform() is None
    assert not properties.update_selected_transform(1, 2, 3)
    assert h.ctx.session.document is initial
    assert h.ctx.commands.undo() is None


def test_bulk_lock_publishes_one_complete_change(stage: Stage) -> None:
    h, objects, properties = stage
    changes: list[bool] = []

    def changed() -> None:
        pose = properties.active_transform()
        assert pose is not None
        changes.append(pose.locked)

    properties.subscribe(changed)
    objects.toggle_items(objects.selected_fixture_ids(), lock=True)
    objects.toggle_items(objects.selected_fixture_ids(), lock=True)
    assert changes == [True, False]
    assert h.ctx.commands.undo() is None


def test_undo_placement_cannot_leave_an_editable_stale_target(stage: Stage) -> None:
    h, objects, properties = stage
    (key,) = WorldBuilder(h.ctx).place("wall", ((1, 0, 0),))
    assert properties.active_transform() is not None
    assert h.ctx.commands.undo() is not None
    restored = h.ctx.session.document
    objects.set_active_item(key)
    assert properties.active_transform() is None
    assert not properties.update_selected_transform(1, 2, 3)
    assert h.ctx.session.document is restored
    assert h.ctx.commands.can_redo()


def test_switching_projects_clears_asset_selection_and_locks_even_for_reused_ids(stage: Stage) -> None:
    h, objects, properties = stage
    (key,) = WorldBuilder(h.ctx).place("wall", ((2, 0, -1),))
    assert objects.toggle_lock(key)
    pose = properties.active_transform()
    assert pose is not None
    assert pose.locked
    assert not properties.update_selected_transform(1, 0, 0)
    h.ctx.session.new_project(document=_reopen(h.ctx.session.document))
    assert properties.active_transform() is None
    objects.set_active_item(key)
    fresh = properties.active_transform()
    assert fresh is not None
    assert not fresh.locked
    assert properties.update_selected_transform(1, 0, 0)


def test_invalid_numeric_input_and_missing_fixture_leave_no_partial_change(stage: Stage) -> None:
    h, objects, properties = stage
    initial = h.ctx.session.document
    with pytest.raises(ValueError, match=r".+"):
        properties.update_selected_transform(0, float("nan"), 1)
    with pytest.raises(ValueError, match=r".+"):
        properties.update_selected_transform(1, 2, 3, rotation_deg=(0, 0, float("inf")))
    objects.select_fixtures(("a", "absent"))
    assert not properties.update_selected_transform(2, 0.5, 0)
    assert h.ctx.session.document is initial
    assert h.ctx.commands.undo() is None
