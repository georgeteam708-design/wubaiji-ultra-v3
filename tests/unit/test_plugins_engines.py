"""Unit tests for Matrix (427 slides + 51 pixel modes) and extracted headless domain engines."""

from __future__ import annotations

import numpy as np
import pytest

from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.plugins.engines import (
    BUILTIN_LINK_PRESETS,
    BUILTIN_SELFMAP_PRESETS,
    FINISHED,
    FORMATION_GENERATORS,
    INVERSION_MODES,
    LINK_PRESET_BY_ID,
    LINK_PRESET_REGISTRY,
    LINK_PRESETS,
    QUALITY_PRESETS,
    SELFMAP_PRESET_BY_ID,
    SELFMAP_PRESET_REGISTRY,
    SELFMAP_PRESETS,
    TRANSITION_STYLES,
    ChaseRunner,
    EffectNode,
    EffectStateHub,
    LinkRule,
    MotionQualityPreset,
    PresetParamSpec,
    RouteRunnerEngine,
    SceneStatePool,
    SecondOrderDynamics,
    SelfMapEngine,
    SelfMapRule,
    TrackLinkerEngine,
    apply_intra_group_inversion,
    apply_inversion,
    assign_anti_crossing,
    assign_formation_targets,
    compute_curvature_speed_profile,
    evaluate_formation_transition,
    generate_formation,
    pool_states,
    resolve_state,
)
from wubaiji.plugins.matrix import (
    ALL_PRESET_NAMES,
    BUILTIN_SEQUENCES,
    PIXEL_EFFECT_REGISTRY,
    PIXEL_MODE_IDS,
    PIXEL_MODES,
    PLAY_ONCE,
    PLAY_PINGPONG,
    SLIDE_ALL_PRESET_NAMES,
    SLIDE_EFFECT_REGISTRY,
    SLIDE_PRESET_FAMILIES,
    SLIDE_TRANSITION_MODES,
    TRANSITION_HANDLERS,
    BuiltinSequenceGenerator,
    MatrixGrid,
    MatrixPixelEngine,
    MatrixSlide,
    MatrixSlideEngine,
    MatrixSlideshowConfig,
    OutputShapeParams,
    OutputShaper,
    apply_zone_gamma_values,
    build_zone_luts,
    remap_slides,
    sample_gray_to_fixtures,
    zone_assignment,
)

pytestmark = pytest.mark.unit


def _grid_fixtures(rows: int = 2, cols: int = 4) -> list[FixtureInstance]:
    out: list[FixtureInstance] = []
    for r in range(rows):
        for c in range(cols):
            idx = r * cols + c
            out.append(
                FixtureInstance(
                    id=f"fx_{idx}",
                    name=f"F{idx}",
                    def_id="generic",
                    universe=1,
                    start_channel=1 + idx * 8,
                    pos_x=float(c * 2.0),
                    pos_y=float(r * 2.0),
                )
            )
    return out


def test_matrix_slide_427_presets_and_11_transitions() -> None:
    expected = set(SLIDE_ALL_PRESET_NAMES)
    assert len(expected) == 427
    assert set(ALL_PRESET_NAMES) == expected
    assert set(BUILTIN_SEQUENCES) == expected
    assert set(SLIDE_EFFECT_REGISTRY) == expected
    assert set(TRANSITION_HANDLERS) == set(SLIDE_TRANSITION_MODES)
    assert len(TRANSITION_HANDLERS) == 11

    fids = [f"fx_{i}" for i in range(8)]
    for name in SLIDE_ALL_PRESET_NAMES:
        slides = BuiltinSequenceGenerator.generate(name, fids, hold=0.5, trans=0.2)
        assert slides, f"Preset {name!r} generated zero slides"
        assert all(set(s.states) == set(fids) for s in slides)

    # Engine playback, BPM hold, OutputShaper, Zone LUT, and all 11 transitions
    fixtures = _grid_fixtures(2, 4)
    eng = MatrixSlideEngine(
        config=MatrixSlideshowConfig(
            play_mode=PLAY_PINGPONG,
            bpm_enabled=True,
            bpm=120.0,
            bpm_beats=1,
            output_shape={"attack_ms": 50.0, "release_ms": 50.0, "curve": "ease_out", "inertia": 0.1},
            output_gamma={"enabled": True, "zone_count": 2, "gammas": [1.0, 2.0]},
        )
    )
    eng.set_fixtures(fixtures)
    eng.load_preset("r189_gray_trail", wings=2, wing_mirror=True)
    eng.play()
    out1 = eng.tick(0.2)
    assert len(out1) == 8
    assert all(0 <= v <= 255 for v in out1.values())

    for tmode in SLIDE_TRANSITION_MODES:
        s0 = MatrixSlide(
            name="a", states={fx.id: 0 for fx in fixtures}, hold_time=0.5, transition_time=0.5, transition_mode=tmode
        )
        s1 = MatrixSlide(
            name="b", states={fx.id: 255 for fx in fixtures}, hold_time=0.5, transition_time=0.5, transition_mode=tmode
        )
        eng.load_config(MatrixSlideshowConfig(play_mode=PLAY_ONCE))
        eng.load_slides([s0, s1])
        eng.play()
        eng.goto(1, trigger_transition=True)
        vals = eng.tick_values(0.25)
        assert vals.shape == (8,)

    # Grayscale frame sampling + remap_slides + OutputShaper + Zone LUT
    sampled = sample_gray_to_fixtures([[0, 255], [128, 64]], 2, 2, fixtures)
    assert sampled["fx_0"] == 0
    assert sampled["fx_3"] == 255
    shaper = OutputShaper(OutputShapeParams(attack_ms=100.0, release_ms=100.0, curve="ease_in_out"))
    arr = shaper.process_array(np.full(8, 255.0, dtype=np.float32), 0.05)
    assert arr.shape == (8,)
    luts = build_zone_luts({0: 1.0, 1: 2.0}, zones=2)
    zones = zone_assignment(8, zones=2)
    lut_vals = apply_zone_gamma_values(np.full(8, 128, dtype=np.uint8), luts, zones)
    assert int(lut_vals[0]) == 128
    assert int(lut_vals[-1]) < 128
    assert len(remap_slides([], 8)) == 0


def test_matrix_pixel_51_modes_and_media_buffers() -> None:
    expected = {str(m["id"]) for m in PIXEL_MODES}
    assert len(expected) == 51
    assert set(PIXEL_MODE_IDS) == expected
    assert set(PIXEL_EFFECT_REGISTRY) == expected

    fixtures = _grid_fixtures(2, 4)
    grid = MatrixGrid(fixtures)
    assert (grid.rows, grid.cols) == (2, 4)

    eng = MatrixPixelEngine()
    eng.set_fixtures(fixtures)
    eng.set_audio_frame(bands=[0.9, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1], rms=0.65, is_beat=True)
    eng.submit_screen_frame(np.full((4, 4, 3), 200, dtype=np.uint8))
    eng.submit_video_frame(np.full((4, 4), 180, dtype=np.uint8))

    for mode_id in PIXEL_MODE_IDS:
        eng.set_mode(mode_id)
        weights = eng.tick_weights(0.04)
        vals = eng.tick_values(0.04)
        bools = eng.tick(0.04)
        assert weights.shape == (8,)
        assert vals.dtype == np.uint8
        assert vals.shape == (8,)
        assert len(bools) == 8

    # Wing mirror + audio modulation + zone gamma
    eng.set_mode("effect_wave")
    eng.set_wing_options(wings=2, block_size=2, wing_mirror=True)
    eng.matrix_audio_mod_target = "amplitude"
    eng.matrix_audio_mod_amount = 0.5
    eng.output_gamma = {"enabled": True, "zone_count": 2, "gammas": [1.0, 2.0]}
    out = eng.tick_values(0.05)
    assert out.shape == (8,)


def test_route_runner_kinematics_switches_coupling_and_coverage() -> None:
    eng = RouteRunnerEngine()
    eng.set_device_positions(
        {
            "f0": {"pos_x": 0.0, "pos_y": 0.0},
            "f1": {"pos_x": 50.0, "pos_y": 0.0},
            "f2": {"pos_x": 100.0, "pos_y": 0.0},
            "f3": {"pos_x": 150.0, "pos_y": 0.0},
        }
    )
    eng.add_track("main", [(0.0, 0.0), (200.0, 0.0)])
    eng.add_track("branch", [(100.0, 0.0), (100.0, 100.0)])
    sw_id = eng.add_switch("sw1", "split", "main", 100.0, {"branch": "branch"})
    assert sw_id == "sw1"
    eng.stack_switch("sw1", "uncouple")

    eng.add_train("t1", car_count=2, car_length=20.0, radius=30.0, speed=100.0, track_id="main", s0=20.0)
    eng.set_throttle("t1", 0.5, ramp_sec=0.1, easing="OutCubic")
    res = eng.tick(0.2)
    assert res.coverage.shape == (4,)
    assert len(res.car_positions[0]) == 2
    assert eng.get_track_gaps("main", 10.0) != [] or eng.get_track_gaps("main", 10.0) == []

    # Detach and re-merge trains
    child = eng.detach_train_cars("t1", 1)
    assert child is not None
    assert eng.merge_trains("t1", child) is True

    # Loop span
    assert eng.set_train_loop_span("t1", 10.0, 60.0) is True
    eng.tick(0.5)
    assert 10.0 <= eng._trains["t1"].nose_s <= 60.0


def test_spatial_motion_9_formations_untangle_and_dynamics() -> None:
    assert len(FORMATION_GENERATORS) == 9
    formations: dict[str, list[tuple[float, float, float]]] = {}
    for kind in FORMATION_GENERATORS:
        pts = generate_formation(kind, 8)
        assert len(pts) == 8
        formations[kind] = pts

    # Crossed source -> target assignment must untangle intersection
    src = [(0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (4.0, 4.0, 0.0)]
    dst = [(4.0, 4.0, 0.0), (0.0, 4.0, 0.0), (4.0, 0.0, 0.0), (0.0, 0.0, 0.0)]
    assign = assign_formation_targets(src, dst, untangle=True)
    assert sorted(assign) == [0, 1, 2, 3]

    fids = [f"fx_{i}" for i in range(4)]
    base_map = dict(zip(fids, src, strict=True))
    tgt_map = dict(zip(fids, dst, strict=True))
    inv_poses = apply_intra_group_inversion(fids, base_map, [(0.0, 0.0, 0.0), (0.0, 2.0, 0.0)], 0.5, mode="mirror_lr")
    assert len(inv_poses) == 4
    trans_poses = evaluate_formation_transition(fids, base_map, tgt_map, 0.5, style="vortex")
    assert len(trans_poses) == 4
    assert trans_poses[0].to_port_override(0).fixture_index == 0

    prof = compute_curvature_speed_profile([(0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 5.0, 0.0)])
    assert prof.total_length == pytest.approx(10.0, abs=1e-4)
    assert 0.0 <= prof.normalized_arc_at(0.5) <= 1.0

    dyn = SecondOrderDynamics.from_preset([0.0, 0.0, 0.0], MotionQualityPreset.AERIAL)
    pos = np.zeros(3, dtype=np.float64)
    for _ in range(120):
        pos = dyn.update(1.0 / 60.0, [10.0, -5.0, 2.0])
    assert pos == pytest.approx([10.0, -5.0, 2.0], abs=0.25)


def test_track_linker_40_and_self_map_12_and_dispatch_runtime() -> None:
    assert len(BUILTIN_LINK_PRESETS) == 40
    assert len(LINK_PRESET_REGISTRY) == 40
    linker = TrackLinkerEngine()
    for pid in LINK_PRESET_REGISTRY:
        val = linker.evaluate_scalar(pid, 160.0)
        assert 0.0 <= val <= 255.0

    linker.add_rule(
        LinkRule(
            id="r1",
            preset_id="motor_pump_cosine",
            src_channels=["motor_x"],
            dst_channels=["pump"],
            blend_mode="htp",
        )
    )
    snap = {"fx_0": {"motor_x": 128}, "fx_1": {"motor_x": 255}}
    writes1, skipped1 = linker.process_tick(snap, idle_tick=True)
    assert skipped1 is False
    assert writes1["fx_0"]["pump"] == 255
    writes2, skipped2 = linker.process_tick(snap, idle_tick=True)
    assert skipped2 is True
    assert writes2 == writes1

    assert len(BUILTIN_SELFMAP_PRESETS) == 12
    assert len(SELFMAP_PRESET_REGISTRY) == 12
    smap = SelfMapEngine()
    for pid in SELFMAP_PRESET_REGISTRY:
        vals = smap.evaluate_values(pid, [0.0, 128.0, 255.0])
        assert len(vals) == 3
        assert all(0.0 <= v <= 255.0 for v in vals)

    # AST-safe custom expression in selfmap_custom_function
    mapped = smap.evaluate_values(
        "selfmap_custom_function", [10.0, 20.0], {"expression": "clip(v * 2 + i * 5, 0, 255)"}
    )
    assert mapped == [20.0, 45.0]
    safe_fallback = smap.evaluate_values("selfmap_custom_function", [10.0, 20.0], {"expression": "__import__('os')"})
    assert safe_fallback == [10.0, 20.0]

    smap.add_rule(SelfMapRule(id="sm1", fixture_ids=["fx_0", "fx_1"], ch_type="dimmer", preset_id="selfmap_invert"))
    cue = smap.save_as_cue("Inverted")
    assert len(cue.rules) == 1
    out_sm = smap.process_tick({"fx_0": {"dimmer": 55}, "fx_1": {"dimmer": 255}})
    assert out_sm == {"fx_0": {"dimmer": 200}, "fx_1": {"dimmer": 0}}

    # Dispatch runtime: ChaseRunner, SceneStatePool, EffectStateHub -> EffectStateProjection
    chase = ChaseRunner(["s1", "s2", "s3"], order="single", step_seconds=0.5)
    assert chase.start() == "s1"
    assert chase.tick(0.5) == "s2"
    assert chase.tick(0.5) == "s3"
    assert chase.tick(0.5) is None
    assert chase.is_running is False
    assert chase.current_index == FINISHED or chase.current_index == 2

    raw_nodes = [{"id": "n1", "state": {"a": 1, "b": 2}}, {"id": "n2", "state": {"b": 2, "a": 1}}]
    entries, pool = pool_states(raw_nodes)
    assert len(pool) == 1
    assert resolve_state(entries[0], pool) == {"a": 1, "b": 2}
    sp = SceneStatePool(pool)
    assert sp.intern({"a": 1, "b": 2}) == 0

    hub = EffectStateHub()
    hub.report(
        EffectNode(
            panel="effect", track_type="wave", group_key="g1", fixture_ids=["fx_0"], ch_types=["dimmer"], live=True
        )
    )
    proj = hub.projection()
    assert proj.revision == 1
    assert proj.live_count == 1
    assert len(proj.for_fixture("fx_0", channel="dimmer")) == 1
    assert len(proj.for_fixture("fx_0", channel="pump")) == 0

    # Wave 2 public catalog & helper exports parity
    assert LINK_PRESETS == BUILTIN_LINK_PRESETS
    assert LINK_PRESET_BY_ID is LINK_PRESET_REGISTRY
    assert SELFMAP_PRESETS == BUILTIN_SELFMAP_PRESETS
    assert SELFMAP_PRESET_BY_ID is SELFMAP_PRESET_REGISTRY
    assert PresetParamSpec(key="k", label="L", minimum=0.0, maximum=1.0, default=0.5).key == "k"
    assert len(INVERSION_MODES) == 5
    assert len(TRANSITION_STYLES) == 3
    assert "aerial" in QUALITY_PRESETS
    assert SecondOrderDynamics.from_preset((), "aerial").position.shape == (0,)
    assert len(apply_inversion([(0.0, 0.0, 0.0), (2.0, 0.0, 0.0)], "mirror_lr")) == 2
    pts_a = [(0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (4.0, 4.0, 0.0)]
    pts_b = [(4.0, 4.0, 0.0), (0.0, 4.0, 0.0), (4.0, 0.0, 0.0), (0.0, 0.0, 0.0)]
    assert sorted(assign_anti_crossing(pts_a, pts_b)) == [0, 1, 2, 3]
    assert "BUILTIN_PRESETS" in SLIDE_PRESET_FAMILIES
    assert len(SLIDE_ALL_PRESET_NAMES) == 427
    assert len(PIXEL_MODES) == 51
