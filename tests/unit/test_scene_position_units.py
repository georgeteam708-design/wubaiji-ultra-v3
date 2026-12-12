"""Headless coordinate checks across TopView calibration, the inspector and spatial layout."""

from __future__ import annotations

import io
from zipfile import ZipFile

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.codecs.mvr_gdtf_codec import MvrCodec
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.spatial.viewmodel import SpatialChoreographyViewModel
from wubaiji.ui.panels.topview.viewmodel import TopViewViewModel

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("physical", "expected"),
    [
        ({}, (1.5, 0.75, -2.5)),
        ({"source_world_position_valid": True}, (0.0, 0.75, 0.0)),
        ({"world_position_m": [0.0, 0.0, 0.0]}, (0.0, 0.0, 0.0)),
        ({"world_position_m": [1.0, 0.0, 8.0], "world_valid": False}, (1.5, 0.75, -2.5)),
        ({"world_position_m": [1.0, float("nan"), 8.0]}, (1.5, 0.75, -2.5)),
        ({"world_position_m": [1.0, 3.0]}, (1.5, 0.75, -2.5)),
    ],
)
def test_position_fallback_and_explicit_origins(
    physical: dict[str, object], expected: tuple[float, float, float]
) -> None:
    fx = FixtureInstance(id="jet", def_id="p", pos_x=150, pos_y=-250, pos_z=75, preview_physical=physical)
    assert resolve_fixture_position_m(fx, {}) == expected


def test_inspector_hierarchy_and_spatial_share_legacy_world_coordinates() -> None:
    fx = FixtureInstance(id="jet", def_id="p", pos_x=800.0, pos_y=420.0, pos_z=75.0, world_x=-320.0)
    doc = ProjectDocument(fixtures=(fx,))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        scene = Scene3DViewModel(h.ctx)
        spatial = SpatialChoreographyViewModel(h.ctx)
        scene.select_fixtures((fx.id,))
        pose = scene.active_transform()
        assert pose is not None
        assert (pose.x_m, pose.y_m, pose.z_m) == (-3.2, 0.75, 0.0)
        row = next(row for row in scene.list_hierarchy_rows() if row.item_id == fx.id)
        assert "(-3.20, 0.75, 0.00)m" in row.detail
        assert spatial.fixture_base_positions_m()[fx.id] == (-3.2, 0.0, 0.75)
        assert scene.update_selected_transform(4.0, 0.0, -2.0)
        assert spatial.fixture_base_positions_m()[fx.id] == (4.0, -2.0, 0.0)
        row = next(row for row in scene.list_hierarchy_rows() if row.item_id == fx.id)
        assert "(4.00, 0.00, -2.00)m" in row.detail
        assert h.ctx.commands.undo() is not None
        assert spatial.fixture_base_positions_m()[fx.id] == (-3.2, 0.0, 0.75)
        scene.dispose()
        spatial.dispose()


def test_spatial_reuses_layout_until_owned_positions_or_fixture_order_change() -> None:
    jet = FixtureInstance(id="jet", def_id="p", pos_x=300.0)
    other = FixtureInstance(id="other", def_id="p", pos_x=100.0)
    doc = ProjectDocument(fixtures=(other, jet))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        spatial = SpatialChoreographyViewModel(h.ctx)
        h.ctx.selection.set_fixtures((jet.id,))
        positions = spatial.fixture_base_positions_m()
        pose = spatial.step(0.0)[0]
        assert (pose.fixture_index, pose.x) == (1, 3.0)
        assert spatial.fixture_base_positions_m() is positions
        env = Environment3DDoc(owned_positions={jet.id: (2.0, 3.0, 4.0)})
        moved = msgspec.structs.replace(doc, substores=ProjectSubstores(engine3d_state=env))
        h.ctx.session.replace_document(moved, label="Move jet")
        assert spatial.fixture_base_positions_m()[jet.id] == (2.0, 4.0, 3.0)
        pose = spatial.step(0.0)[0]
        assert (pose.fixture_index, pose.x, pose.y, pose.z) == (1, 2.0, 3.0, 4.0)
        h.ctx.session.replace_document(msgspec.structs.replace(moved, fixtures=(jet, other)), label="Reorder")
        assert spatial.step(0.0)[0].fixture_index == 0
        spatial.dispose()


def test_topview_calibration_owns_metre_positions_and_preserves_height() -> None:
    jet = FixtureInstance(id="jet", def_id="p", pos_x=400.0, pos_y=600.0, pos_z=50.0)
    other = FixtureInstance(id="other", def_id="p", pos_x=999.0)
    env = Environment3DDoc(owned_positions={"jet": (8.0, 0.0, 4.0), "other": (1.0, 2.0, 3.0)})
    doc = ProjectDocument(fixtures=(jet, other), substores=ProjectSubstores(engine3d_state=env))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        top = TopViewViewModel(h.ctx)
        assert top.calibrate_2d_to_3d(only_selected=True) is h.ctx.session.document
        top.set_selection([jet.id])
        calibrated = top.calibrate_2d_to_3d(
            scale_cm_per_m=200.0,
            offset_x_m=-1.0,
            offset_z_m=0.5,
            flip_y=True,
            only_selected=True,
        )
        assert calibrated.substores.engine3d_state.owned_positions == {
            "jet": (1.0, 0.0, -2.5),
            "other": (1.0, 2.0, 3.0),
        }
        assert (calibrated.fixtures[0].world_x, calibrated.fixtures[0].world_z) == (1.0, -2.5)
        assert calibrated.fixtures[1] == other
        assert h.ctx.commands.undo() is not None
        assert h.ctx.session.document.substores.engine3d_state == env
        top.dispose()


def test_topview_calibration_survives_dmxt_and_exports_mvr_in_millimetres() -> None:
    jet = FixtureInstance(id="jet", def_id="p", pos_x=250.0, pos_y=-400.0, pos_z=125.0)
    with ScenarioHarness(initial_document=ProjectDocument(fixtures=(jet,)), load_builtins=False) as h:
        top = TopViewViewModel(h.ctx)
        calibrated = top.calibrate_2d_to_3d(offset_x_m=1.0, offset_z_m=1.0)
        top.dispose()
    dmxt = DmxtCodec()
    restored = dmxt.decode(dmxt.encode(calibrated).payload).document
    assert restored.substores.engine3d_state.owned_positions[jet.id] == (3.5, 1.25, -3.0)
    mvr = MvrCodec()
    payload = mvr.encode(restored).payload
    with ZipFile(io.BytesIO(payload)) as archive:
        assert b"{3500.000000,3000.000000,1250.000000}" in archive.read("GeneralSceneDescription.xml")
    imported = mvr.decode(payload).document.fixtures[0]
    assert (imported.world_x, imported.pos_z, imported.world_z) == (350.0, 125.0, -300.0)
    assert resolve_fixture_position_m(imported, {}) == (3.5, 1.25, -3.0)


def test_mvr_export_preserves_owned_origin_physical_metres_and_legacy_centimetres() -> None:
    physical = {"world_position_m": (7.25, -1.0, 1.5)}
    doc = ProjectDocument(
        fixtures=(
            FixtureInstance(id="owned", def_id="p", world_x=400, preview_physical=physical),
            FixtureInstance(id="physical", def_id="p", world_x=400, preview_physical=physical),
            FixtureInstance(id="legacy", def_id="p", world_z=-150, pos_x=800, pos_z=25),
        ),
        substores=ProjectSubstores(engine3d_state=Environment3DDoc(owned_positions={"owned": (0.0, 0.0, 0.0)})),
    )
    codec = MvrCodec()
    imported = codec.decode(codec.encode(doc).payload).document
    assert [resolve_fixture_position_m(fx, {}) for fx in imported.fixtures] == [
        (0.0, 0.0, 0.0),
        (7.25, -1.0, 1.5),
        (0.0, 0.25, -1.5),
    ]
