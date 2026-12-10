"""Tier-1 headless unit tests for TopView, Spatial (Boat Oarsmen), Matrix & Route ViewModels."""

from __future__ import annotations

import ast
import pathlib
from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxMixRequest, DmxUniverseFrame
from wubaiji.domain.enums import DmxLayerId
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.fakes import FakeEventBus, FakeRender3DHost
from wubaiji.ports.registries import IPanelDescriptor, PanelDescriptor
from wubaiji.ui.panels.matrix import (
    MatrixSlideshowViewModel,
)
from wubaiji.ui.panels.matrix import (
    register_panels as register_matrix,
)
from wubaiji.ui.panels.route import (
    RouteAnimatorViewModel,
)
from wubaiji.ui.panels.route import (
    register_panels as register_route,
)
from wubaiji.ui.panels.spatial import (
    FORMATION_GENERATORS,
    INVERSION_MODES,
    QUALITY_PRESETS,
    SecondOrderDynamics,
    SpatialChoreographyViewModel,
)
from wubaiji.ui.panels.spatial import (
    register_panels as register_spatial,
)
from wubaiji.ui.panels.topview import (
    FloorplanOverlay,
    PointLayoutSpec,
    TopViewViewModel,
)
from wubaiji.ui.panels.topview import (
    register_panels as register_topview,
)


class _FakeSelectionStore:
    def __init__(self) -> None:
        self.selected_fixture_ids: tuple[str, ...] = ()

    def set_fixture_selection(self, ids: Sequence[str]) -> None:
        self.selected_fixture_ids = tuple(ids)


class _FakeProjectSession:
    def __init__(self, doc: ProjectDocument) -> None:
        self._doc = doc
        self._subs: list[Callable[[ProjectDocument], None]] = []
        self.history: list[str] = []

    @property
    def document(self) -> ProjectDocument:
        return self._doc

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        _ = record_undo
        self._doc = document.with_bumped_revision(bump_patch=bump_patch_rev)
        self.history.append(label)
        for fn in list(self._subs):
            fn(self._doc)
        return self._doc

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> Callable[[], None]:
        self._subs.append(handler)
        return lambda: self._subs.remove(handler) if handler in self._subs else None


class _FakeMixer:
    def __init__(self) -> None:
        self.layers: dict[tuple[DmxLayerId, int], DmxMixRequest] = {}
        self.snapshots: dict[int, DmxUniverseFrame] = {}

    def submit_layer(self, request: DmxMixRequest) -> None:
        self.layers[(request.layer, request.universe)] = request

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        keys = [k for k in self.layers if k[0] == layer and (universe is None or k[1] == universe)]
        for k in keys:
            del self.layers[k]

    def snapshot_universe(self, universe: int) -> DmxUniverseFrame | None:
        return self.snapshots.get(universe)

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        return self.snapshots.get(universe, DmxUniverseFrame(universe=universe))


class _FakeRegistry:
    def __init__(self) -> None:
        self.panels: dict[str, IPanelDescriptor] = {}
        self.factories: dict[str, Any] = {}

    def register_panel(self, panel: IPanelDescriptor) -> None:
        self.panels[panel.descriptor.panel_id] = panel

    def register_widget_factory(self, panel_id: str, factory: Any) -> None:
        self.factories[panel_id] = factory


def _make_ctx() -> Any:
    prof = FixtureProfile(id="rgb_dim", name="RGBW Dim", channel_count=4, channels=("dimmer", "R", "G", "B"))
    fixtures = (
        FixtureInstance(id="fx_1", def_id="rgb_dim", name="F1", universe=1, start_channel=1, pos_x=0.0, pos_y=-100.0),
        FixtureInstance(id="fx_2", def_id="rgb_dim", name="F2", universe=1, start_channel=5, pos_x=100.0, pos_y=0.0),
        FixtureInstance(id="fx_3", def_id="rgb_dim", name="F3", universe=1, start_channel=9, pos_x=0.0, pos_y=100.0),
        FixtureInstance(id="fx_4", def_id="rgb_dim", name="F4", universe=1, start_channel=13, pos_x=-100.0, pos_y=0.0),
    )
    doc = ProjectDocument(fixture_profiles=(prof,), fixtures=fixtures)
    return SimpleNamespace(
        session=_FakeProjectSession(doc),
        selection=_FakeSelectionStore(),
        events=FakeEventBus(),
        mixer=_FakeMixer(),
        render3d=FakeRender3DHost(),
        effects=None,
        commands=None,
        playback=None,
    )


@pytest.mark.unit
def test_viewmodels_have_zero_qt_imports() -> None:
    root = pathlib.Path(__file__).resolve().parents[2] / "src" / "wubaiji" / "ui" / "panels"
    for pkg in ("topview", "spatial", "matrix", "route"):
        vm_path = root / pkg / "viewmodel.py"
        tree = ast.parse(vm_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("PySide6", "PyQt6")), f"Qt import in {vm_path}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("PySide6", "PyQt6")), f"Qt import in {vm_path}"


@pytest.mark.unit
def test_topview_viewmodel_camera_selection_edits_and_telemetry() -> None:
    ctx = _make_ctx()
    vm = TopViewViewModel(ctx)

    # Camera roundtrip & fit
    vm.fit_to_fixtures()
    sx, sy = vm.camera.world_to_screen(100.0, 0.0)
    wx, wy = vm.camera.screen_to_world(sx, sy)
    assert wx == pytest.approx(100.0, abs=1e-5)
    assert wy == pytest.approx(0.0, abs=1e-5)

    # Selection modes synced to ctx.selection
    vm.click_select(100.0, 0.0)
    assert vm.selected_ids == ["fx_2"]
    assert ctx.selection.selected_fixture_ids == ("fx_2",)

    vm.box_select(-120.0, -120.0, 120.0, 120.0)
    assert set(vm.selected_ids) == {"fx_1", "fx_2", "fx_3", "fx_4"}

    vm.lasso_select([(-10.0, -150.0), (150.0, 0.0), (-10.0, 10.0)])
    assert set(vm.selected_ids) == {"fx_1", "fx_2"}

    ring_sel = vm.ring_select(0.0, 0.0, 80.0, 120.0, clockwise=True)
    assert ring_sel == ["fx_1", "fx_2", "fx_3", "fx_4"]

    line_sel = vm.line_select(-150.0, 0.0, 150.0, 0.0, half_width=15.0)
    assert line_sel == ["fx_4", "fx_2"]

    spiral_sel = vm.spiral_select(0.0, 0.0, 150.0, turns=2.0)
    assert len(spiral_sel) == 4

    # Align, distribute, mirror, calibrate 2D->3D
    vm.set_selection(["fx_1", "fx_2", "fx_3"])
    vm.align_fixtures("left")
    fmap = vm.fixture_map()
    assert fmap["fx_1"].pos_x == fmap["fx_2"].pos_x == fmap["fx_3"].pos_x == 0.0

    vm.calibrate_2d_to_3d(scale_cm_per_m=100.0, offset_x_m=1.0, offset_z_m=2.0)
    assert vm.fixture_map()["fx_3"].world_x == pytest.approx(1.0)
    assert vm.fixture_map()["fx_3"].world_z == pytest.approx(3.0)

    # Floorplan & autogroup & point layout
    vm.set_floorplan_transform(FloorplanOverlay(image_path="stage.png", opacity=0.7, scale_x=2.0))
    assert vm.floorplan.opacity == pytest.approx(0.7)

    groups = vm.autogroup_by_distance(max_gap_cm=50.0)
    assert len(groups) >= 1

    pts = vm.update_point_layout_preview(PointLayoutSpec(shape="circle", count=4, radius=100.0))
    assert len(pts) == 4
    vm.commit_point_layout(assign_to_selected=False)
    assert len(vm.fixtures()) == 8

    # DMX telemetry projection
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    buf[0], buf[1], buf[2], buf[3] = 255, 200, 100, 50
    ctx.mixer.snapshots[1] = DmxUniverseFrame(universe=1, channels=bytes(buf))
    telem = vm.refresh_telemetry()
    assert telem["fx_1"].active is True
    assert telem["fx_1"].intensity == pytest.approx(1.0)
    assert telem["fx_1"].rgb == (200, 100, 50)

    # Standalone WGSL shader file exists and parses
    wgsl_path = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src"
        / "wubaiji"
        / "ui"
        / "panels"
        / "topview"
        / "wgpu_shader.wgsl"
    )
    wgsl = wgsl_path.read_text(encoding="utf-8")
    assert "fn marker_vertex" in wgsl
    assert "fn grid_pixel" in wgsl


@pytest.mark.unit
def test_spatial_choreography_viewmodel_all_formations_dynamics_and_bake() -> None:
    ctx = _make_ctx()
    vm = SpatialChoreographyViewModel(ctx)
    assert len(FORMATION_GENERATORS) == 9
    assert len(INVERSION_MODES) == 5
    assert len(QUALITY_PRESETS) == 5
    assert vm.viewport_ratio(1920.0, 1080.0, inspector_w=0.0, toolbar_h=34.0) >= 0.92

    for kind in FORMATION_GENERATORS:
        poses = vm.apply_formation(kind=kind, radius_m=5.0)  # type: ignore[arg-type]
        assert len(poses) == 4

    assert len(ctx.render3d.pushed_poses) == 9

    dyn = SecondOrderDynamics.from_preset([(0.0, 0.0, 0.0)], "snappy")
    dyn.update(0.016, [(2.0, 1.0, 0.0)])
    out = dyn.update(0.016, [(2.0, 1.0, 0.0)])
    assert len(out) == 1
    assert out[0][0] > 0.0

    vm.add_rail([(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 5.0, 0.0)], closed=True)
    vm.step(0.1)
    clip = vm.bake_to_timeline(duration_s=1.0, sample_rate_hz=20.0)
    assert clip is not None
    assert len(clip.frames) == 20
    assert len(ctx.session.document.substores.spatial_layout_state.motion_rails) == 1


@pytest.mark.unit
def test_matrix_viewmodel_427_slides_51_pixel_modes_mixer_and_bake() -> None:
    ctx = _make_ctx()
    vm = MatrixSlideshowViewModel(ctx)

    slides = vm.list_slide_presets()
    pixels = vm.list_pixel_modes()
    assert len(slides) == 427
    assert len(pixels) == 51
    assert len(vm.cells) == 4

    # Generate slide sequence from preset & step transition
    seq = vm.generate_slides_from_preset(slides[0], step_count=4)
    assert len(seq) == 4
    vm.set_live_output(True)
    lvls = vm.step(0.5)
    assert len(lvls) == 4
    assert (DmxLayerId.MATRIX, 1) in ctx.mixer.layers

    # Switch to audio pixel mode -> routes to MATRIX_AUDIO layer
    audio_mode = next(m["id"] for m in pixels if m["is_audio"])
    assert vm.select_pixel_mode(str(audio_mode))
    vm.evaluate_pixel_frame(0.25, audio_bands=(0.9, 0.8, 0.4, 0.2))
    assert (DmxLayerId.MATRIX_AUDIO, 1) in ctx.mixer.layers
    assert (DmxLayerId.MATRIX, 1) not in ctx.mixer.layers

    # Media buffer sampling
    sampled = vm.sample_media_buffer(2, 2, [(255, 255, 255), (0, 0, 0), (128, 128, 128), (255, 255, 255)])
    assert len(sampled) == 4

    vm.set_live_output(False)
    assert not ctx.mixer.layers

    clip = vm.bake_to_timeline(duration_s=1.0)
    assert clip is not None
    assert len(clip.frames) >= 10


@pytest.mark.unit
def test_route_animator_viewmodel_graph_trains_coupling_and_bake() -> None:
    ctx = _make_ctx()
    vm = RouteAnimatorViewModel(ctx)
    assert len(vm.nodes) == 4
    assert len(vm.edges) == 4

    # Add switch branch
    extra = vm.add_node(200.0, 200.0, name="Branch")
    vm.add_edge("n_2", extra.node_id)
    assert vm.nodes["n_2"].is_switch is True
    assert vm.toggle_switch("n_2") == 1

    # Spawn, couple, uncouple trains
    t1 = vm.spawn_train(speed=150.0, car_count=2)
    t2 = vm.spawn_train(speed=150.0, car_count=3)
    assert t1 is not None
    assert t2 is not None
    coupled = vm.couple_trains(t1.train_id, t2.train_id)
    assert coupled is not None
    assert coupled.car_count == 5
    split = vm.uncouple_train(coupled.train_id, 2)
    assert split is not None
    assert split[0].car_count == 2
    assert split[1].car_count == 3

    # Step simulation & live mixer routing
    vm.set_output_layer(DmxLayerId.EFFECT_AUTO)
    vm.set_live_output(True)
    cov = vm.step(0.1)
    assert len(cov) == 4
    assert (DmxLayerId.EFFECT_AUTO, 1) in ctx.mixer.layers

    vm.set_live_output(False)
    assert not ctx.mixer.layers

    clip = vm.bake_to_timeline(duration_s=1.0, sample_rate_hz=20.0)
    assert clip is not None
    assert len(clip.frames) == 20
    assert ctx.session.document.substores.route_animator_state.active_program_id == "route_main"


@pytest.mark.unit
def test_register_panels_exports_all_four_descriptors() -> None:
    ctx = _make_ctx()
    reg = _FakeRegistry()
    d_tv = register_topview(reg, ctx)
    d_sp = register_spatial(reg, ctx)
    d_mx = register_matrix(reg, ctx)
    d_rt = register_route(reg, ctx)

    for desc_tuple in (d_tv, d_sp, d_mx, d_rt):
        assert len(desc_tuple) == 1
        assert isinstance(desc_tuple[0], PanelDescriptor)

    assert set(reg.panels.keys()) == {"topview", "oarsmen_stage", "matrix", "route_animator"}
    assert set(reg.factories.keys()) == {"topview", "oarsmen_stage", "matrix", "route_animator"}


@pytest.mark.unit
def test_canvas_panels_dedup_tokens_loc_and_zero_inline_qss() -> None:
    import re

    from wubaiji.plugins import matrix as matrix_plugin
    from wubaiji.plugins.engines import spatial_motion
    from wubaiji.ui.panels import matrix as matrix_ui
    from wubaiji.ui.panels import spatial as spatial_ui
    from wubaiji.ui.panels.topview import wgpu_surface

    # Single-source identity checks (no duplicated catalogs or math)
    assert spatial_ui.SecondOrderDynamics is spatial_motion.SecondOrderDynamics
    assert spatial_ui.generate_formation is spatial_motion.generate_formation
    assert spatial_ui.FORMATION_GENERATORS is spatial_motion.FORMATION_GENERATORS
    assert matrix_ui.PIXEL_MODES is matrix_plugin.PIXEL_MODES
    assert matrix_ui.SLIDE_ALL_PRESET_NAMES is matrix_plugin.SLIDE_ALL_PRESET_NAMES
    assert matrix_ui.SLIDE_PLAY_MODES is matrix_plugin.SLIDE_PLAY_MODES
    assert not hasattr(wgpu_surface, "build_overlay_batch")

    hex_re = re.compile(r"#[0-9A-Fa-f]{6,8}\b")
    panel_cls_re = re.compile(r"^\s*class\s+_\w*Panel", re.MULTILINE)
    root = pathlib.Path(__file__).resolve().parents[2] / "src" / "wubaiji" / "ui" / "panels"
    for pkg in ("topview", "spatial", "route", "matrix"):
        for py_path in sorted((root / pkg).glob("*.py")):
            text = py_path.read_text(encoding="utf-8")
            lines = text.splitlines()
            assert len(lines) <= 900, f"{py_path} exceeds 900 LOC ({len(lines)})"
            assert ".setStyleSheet(" not in text, f"Inline setStyleSheet in {py_path}"
            assert not hex_re.search(text), f"Hardcoded hex literal in {py_path}"
            assert not panel_cls_re.search(text), f"Copy-pasted panel registration class in {py_path}"
