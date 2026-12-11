"""Regression tests for all 12 Round 1 plugin, AST sandbox, and engine fixes."""

from __future__ import annotations

import math
from typing import Any, cast

import numpy as np
import pytest

from wubaiji.domain.effects import (
    STRICT_FUNCTION_ARITY,
    STRICT_FUNCTION_NAMES,
    ClipPostProgram,
    StrictExpressionError,
    validate_strict_ast,
)
from wubaiji.domain.enums import TrackKind
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.plugins.effects import (
    EffectEngine,
    ProgramInvalidError,
    build_default_effect_plugins,
    compile_effect_program,
    compile_strict_expression,
    eval_strict_expression,
    evaluate_clip_post_program,
    evaluate_effect_program,
)
from wubaiji.plugins.engines import (
    LinkRule,
    OneEuroFilter,
    RouteRunnerEngine,
    SecondOrderDynamics,
    SelfMapEngine,
    SelfMapRule,
    TrackLinkerEngine,
)
from wubaiji.plugins.matrix import OutputShapeParams, OutputShaper
from wubaiji.plugins.tracks import (
    BUILTIN_TRACK_KINDS,
    create_default_track_registry,
    from_legacy_track_id,
    parse_legacy_track_id,
    to_legacy_track_id,
)

pytestmark = pytest.mark.unit


def _fixtures(count: int = 6) -> list[FixtureInstance]:
    return [
        FixtureInstance(
            id=f"fx_{i}",
            name=f"Fixture {i}",
            def_id="generic_8ch",
            universe=1,
            start_channel=1 + i * 16,
            pos_x=float(i * 1.5),
            pos_y=float((i % 2) * 2.0),
            pos_z=0.0,
        )
        for i in range(count)
    ]


def test_r1_plug_01_bounce_ball_zero_and_tiny_speed() -> None:
    engine = EffectEngine(plugins=build_default_effect_plugins())
    fixtures = _fixtures(8)
    positions = {fx.id: {"pos_x": fx.pos_x, "pos_y": fx.pos_y, "pos_z": fx.pos_z} for fx in fixtures}

    for speed in (0.0, -0.5, 1e-9):
        frame = engine.compute_at("bounce_ball", 0.5, {"speed": speed}, fixtures, {}, positions)
        assert frame is not None
        assert len(frame.values) == len(fixtures)
        for row in frame.values:
            assert 0 <= row["dimmer"] <= 255


def test_r1_plug_02_cur_nadv_solitons1_narrow_effect_width_no_overflow() -> None:
    engine = EffectEngine(plugins=build_default_effect_plugins())
    fixtures = _fixtures(8)
    positions = {fx.id: {"pos_x": fx.pos_x, "pos_y": fx.pos_y, "pos_z": fx.pos_z} for fx in fixtures}

    frame = engine.compute_at(
        "cur_nadv_solitons1",
        0.75,
        {"effect_width": 0.0005, "frequency": 250.0, "speed": 1.0},
        fixtures,
        {},
        positions,
    )
    assert frame is not None
    assert len(frame.values) == len(fixtures)
    for row in frame.values:
        assert 0 <= row["dimmer"] <= 255


def test_r1_plug_03_motor_scan_wall_clamped_0_255() -> None:
    engine = EffectEngine(plugins=build_default_effect_plugins())
    fixtures = _fixtures(6)
    positions = {fx.id: {"pos_x": fx.pos_x, "pos_y": fx.pos_y, "pos_z": fx.pos_z} for fx in fixtures}

    frame = engine.compute_at(
        "motor_scan_wall",
        0.25,
        {"rows": 3, "y_spread": 1.5},
        fixtures,
        {},
        positions,
    )
    assert frame is not None
    for row in frame.values:
        assert 0 <= row["motor_x"] <= 255
        assert 0 <= row["motor_y"] <= 255


def test_r1_plug_04_dimmer_random_jump_inverted_lo_hi() -> None:
    engine = EffectEngine(plugins=build_default_effect_plugins())
    fixtures = _fixtures(4)
    positions = {fx.id: {"pos_x": fx.pos_x, "pos_y": fx.pos_y, "pos_z": fx.pos_z} for fx in fixtures}

    frame = engine.compute_at(
        "dimmer_random_jump",
        1.0,
        {"lo": 240, "hi": 30},
        fixtures,
        {},
        positions,
    )
    assert frame is not None
    for row in frame.values:
        assert 30 <= row["dimmer"] <= 240

    frame_oob = engine.compute_at(
        "dimmer_random_jump",
        1.0,
        {"lo": 400, "hi": -20},
        fixtures,
        {},
        positions,
    )
    assert frame_oob is not None
    for row in frame_oob.values:
        assert 0 <= row["dimmer"] <= 255


def test_r1_plug_05_ast_sandbox_arity_bare_name_and_caller_buffer_isolation() -> None:
    assert frozenset(STRICT_FUNCTION_ARITY) == STRICT_FUNCTION_NAMES

    allowed = frozenset({"x", "dimmer"})
    # Positional ufunc `out=` bypass attempts must be rejected at AST compile time
    for bad_expr in (
        "sin(x, dimmer)",
        "atan2(x, 1.0, dimmer)",
        "clip(x, 0.0, 255.0, dimmer)",
        "minimum(x, 1.0, dimmer)",
        "maximum(x, 1.0, dimmer)",
        "where(1, x, 0.0, dimmer)",
        "sin()",
        "sin",
        "sin + 1",
        "where(1, sin, cos)",
        "sin(x, out=dimmer)",
    ):
        with pytest.raises(StrictExpressionError):
            validate_strict_ast(bad_expr, allowed)
        with pytest.raises(StrictExpressionError):
            compile_strict_expression(bad_expr, allowed)

    # Direct evaluator defense-in-depth if an unvalidated AST node is constructed
    se_bad = compile_strict_expression("sin(x)", allowed)
    se_bad.tree.body.args.append(se_bad.tree.body.args[0])  # type: ignore[attr-defined]
    caller_buf = np.array([10.0, 20.0, 30.0], dtype=np.float64)
    with pytest.raises(StrictExpressionError):
        eval_strict_expression(se_bad, {"x": caller_buf})
    assert np.array_equal(caller_buf, np.array([10.0, 20.0, 30.0], dtype=np.float64))

    # Caller NumPy arrays passed into evaluate_clip_post_program must never be mutated
    prog = ClipPostProgram(
        name="safe",
        outputs={"dimmer": "clip(sin(dimmer) * 100.0 + 128.0, 0.0, 255.0)"},
        signal_chain=(),
    )
    raw_dimmer = np.array([0.5, 1.0, 1.5, 2.0], dtype=np.float64)
    raw_ref = np.array([10.0, 20.0, 30.0, 40.0], dtype=np.float64)
    snapshot_dimmer = raw_dimmer.copy()
    snapshot_ref = raw_ref.copy()
    out = evaluate_clip_post_program(
        prog,
        channel_arrays=cast("dict[str, Any]", {"dimmer": raw_dimmer}),
        ref_channel_arrays=cast("dict[str, Any]", {"dimmer": raw_ref}),
    )
    assert len(out["dimmer"]) == 4
    assert np.array_equal(raw_dimmer, snapshot_dimmer)
    assert np.array_equal(raw_ref, snapshot_ref)


def test_r1_plug_06_self_map_scalar_0d_and_nan_fallback() -> None:
    eng = SelfMapEngine()
    eng.add_rule(
        SelfMapRule(
            id="r_scalar",
            preset_id="selfmap_custom_function",
            ch_type="dimmer",
            fixture_ids=["fx_0", "fx_1", "fx_2"],
            params={"expression": "sin(0.5) * 200.0"},
        )
    )
    snap = {"fx_0": {"dimmer": 10}, "fx_1": {"dimmer": 50}, "fx_2": {"dimmer": 90}}
    writes = eng.process_tick(snap, t=0.0)
    expected = round(math.sin(0.5) * 200.0)
    assert writes["fx_0"]["dimmer"] == expected
    assert writes["fx_1"]["dimmer"] == expected
    assert writes["fx_2"]["dimmer"] == expected

    # NaN expression must fall back cleanly to input values instead of crashing round(NaN)
    eng.clear_rules()
    eng.add_rule(
        SelfMapRule(
            id="r_nan",
            preset_id="selfmap_custom_function",
            ch_type="dimmer",
            fixture_ids=["fx_0", "fx_1"],
            params={"expression": "sqrt(-1.0)"},
        )
    )
    writes_nan = eng.process_tick({"fx_0": {"dimmer": 42}, "fx_1": {"dimmer": 123}}, t=0.0)
    assert writes_nan == {"fx_0": {"dimmer": 42}, "fx_1": {"dimmer": 123}}


def test_r1_plug_08_v2_iteration_schema_and_missing_update_rejected() -> None:
    base_v2: dict[str, Any] = {
        "kind": "qascade.effect_program",
        "version": 2,
        "name": "test_iter",
        "params": [],
        "variables": [],
        "iteration": {
            "dt": 0.05,
            "steps": "floor(t / dt)",
            "max_steps": 8,
            "overflow": "hold",
            "states": [
                {"name": "vel", "shape": "fixture", "init": "0.0"},
                {"name": "acc", "shape": "scalar", "init": "1.0"},
            ],
            "update": {"vel": "vel + acc"},
        },
        "outputs": {"dimmer": "vel"},
    }
    # Missing "acc" in update must fail at compile time with ProgramInvalidError
    with pytest.raises(ProgramInvalidError):
        compile_effect_program(base_v2)

    # Extra unknown key in update must fail at compile time
    extra_upd = {**base_v2, "iteration": {**base_v2["iteration"], "update": {"vel": "vel", "acc": "acc", "bogus": "0"}}}
    with pytest.raises(ProgramInvalidError):
        compile_effect_program(extra_upd)

    # Invalid state shape must fail at compile time
    bad_shape = {
        **base_v2,
        "iteration": {
            **base_v2["iteration"],
            "states": [{"name": "vel", "shape": "tensor3d", "init": "0.0"}],
            "update": {"vel": "vel + 1.0"},
        },
    }
    with pytest.raises(ProgramInvalidError):
        compile_effect_program(bad_shape)

    # Valid complete update compiles and evaluates cleanly
    valid_v2 = {
        **base_v2,
        "iteration": {**base_v2["iteration"], "update": {"vel": "vel + acc", "acc": "acc"}},
    }
    cp = compile_effect_program(valid_v2)
    out = evaluate_effect_program(cp, t=0.20, fixture_ids=["fx_0", "fx_1"])
    assert out["dimmer"] == [4, 4]


def test_r1_plug_10_spatial_motion_dt_zero_and_nan_guards() -> None:
    dyn = SecondOrderDynamics([1.0, 2.0, 3.0], f=2.0, zeta=0.8, r=0.5)
    pos_step = dyn.update(0.02, [2.0, 4.0, 6.0])
    vel_before = dyn.velocity.copy()
    assert np.all(np.isfinite(pos_step))

    # dt <= 0 or non-finite must return previous position without velocity explosion
    for bad_dt in (0.0, -0.05, float("nan"), float("inf")):
        out = dyn.update(bad_dt, [100.0, 200.0, 300.0])
        assert np.allclose(out, pos_step)
        assert np.allclose(dyn.velocity, vel_before)

    # Non-finite target must not poison internal state
    out_nan = dyn.update(0.02, [float("nan"), 1.0, 2.0])
    assert np.allclose(out_nan, pos_step)
    assert np.all(np.isfinite(dyn.update(0.02, [3.0, 5.0, 7.0])))

    flt = OneEuroFilter(min_cutoff=1.2, beta=0.04, d_cutoff=1.0)
    first = flt.filter([1.0, 2.0, 3.0], 0.02)
    assert np.allclose(first, [1.0, 2.0, 3.0])
    for bad_dt in (0.0, -0.1, float("nan")):
        out_f = flt.filter([500.0, 500.0, 500.0], bad_dt)
        assert np.allclose(out_f, first)
    assert np.allclose(flt.filter([float("nan"), 2.0, 3.0], 0.02), first)
    assert np.all(np.isfinite(flt.filter([2.0, 3.0, 4.0], 0.02)))


def test_r1_plug_11_output_shaper_instant_attack_then_inertia_release() -> None:
    shaper = OutputShaper(OutputShapeParams(attack_ms=0.0, release_ms=100.0, curve="linear", inertia=0.5))
    shaper.process_array(np.array([0.0, 0.0], dtype=np.float32), 0.02)
    attacked = shaper.process_array(np.array([255.0, 255.0], dtype=np.float32), 0.02)
    assert np.allclose(attacked, [255.0, 255.0])

    # Release must decay downward instead of pinning at 255 due to huge instant attack velocity
    released = shaper.process_array(np.array([0.0, 0.0], dtype=np.float32), 0.02)
    assert np.all(released < 255.0)
    for _ in range(15):
        released = shaper.process_array(np.array([0.0, 0.0], dtype=np.float32), 0.02)
    assert np.all(released < 64.0)


def test_r1_plug_12_track_linker_idle_digest_detects_in_place_rule_mutations() -> None:
    engine = TrackLinkerEngine()
    rule = LinkRule(
        id="r1",
        preset_id="passthrough",
        src_channels=["dimmer"],
        dst_channels=["R"],
        src_fixture_ids=["fx_0"],
        dst_fixture_ids=["fx_0"],
        params={"scale": 100.0, "offset": 0.0},
    )
    engine.add_rule(rule)
    snap = {"fx_0": {"dimmer": 100, "pump": 50}, "fx_1": {"dimmer": 200, "pump": 80}}

    w1, skipped1 = engine.process_tick(snap, idle_tick=True)
    assert not skipped1
    assert w1 == {"fx_0": {"R": 100}}

    w2, skipped2 = engine.process_tick(snap, idle_tick=True)
    assert skipped2
    assert w2 == w1

    # Mutate params in place
    rule.params["scale"] = 50.0
    w3, skipped3 = engine.process_tick(snap, idle_tick=True)
    assert not skipped3
    assert w3 == {"fx_0": {"R": 50}}

    # Mutate dst_channels in place
    rule.dst_channels[0] = "G"
    w4, skipped4 = engine.process_tick(snap, idle_tick=True)
    assert not skipped4
    assert w4 == {"fx_0": {"G": 50}}

    # Mutate src_fixture_ids & dst_fixture_ids in place
    rule.src_fixture_ids[0] = "fx_1"
    rule.dst_fixture_ids[0] = "fx_1"
    w5, skipped5 = engine.process_tick(snap, idle_tick=True)
    assert not skipped5
    assert w5 == {"fx_1": {"G": 100}}


def test_r1_plug_13_route_runner_detach_chain_lengths_and_split_edge_in_edges() -> None:
    eng = RouteRunnerEngine()
    eng.add_track("trk_main", [(0.0, 0.0), (100.0, 0.0), (200.0, 0.0)])
    eng.add_track("trk_end", [(200.0, 0.0), (300.0, 0.0)])
    eng.add_switch("sw_end", "merge", "trk_main", 190.0)
    # Attach another switch earlier on trk_main; its orig_end is sw_end!
    eng.add_switch("sw_mid", "split", "trk_main", 80.0)

    end_node = eng._nodes["sw_end"]
    assert "trk_main" not in end_node.in_edges
    assert "trk_main#out#sw_mid" in end_node.in_edges

    # Chain lengths slicing on detach
    eng2 = RouteRunnerEngine()
    eng2.add_track("t1", [(0.0, 0.0), (500.0, 0.0)])
    eng2.add_train("tr1", car_count=4, car_length=10.0, track_id="t1", s0=200.0)
    eng2.set_chain_length("tr1", 0, 12.0)
    eng2.set_chain_length("tr1", 1, 25.0)
    eng2.set_chain_length("tr1", 2, 33.0)

    rear_id = eng2.detach_train_cars("tr1", 2)
    assert rear_id is not None
    front = eng2._trains["tr1"]
    rear = eng2._trains[rear_id]
    assert front.chain_lengths == [12.0]
    assert rear.chain_lengths == [33.0]


def test_r1_plug_14_legacy_audio_mod_and_folder_track_roundtrip() -> None:
    assert len(BUILTIN_TRACK_KINDS) == 8
    assert len(create_default_track_registry().list_all()) == 8

    for legacy_id, expected_kind, expected_raw in (
        ("vis:audio_mod:mod_1", TrackKind.AUDIO_MOD, "mod_1"),
        ("vis:folder:fld_1", TrackKind.FOLDER, "fld_1"),
    ):
        ref = parse_legacy_track_id(legacy_id)
        assert ref.kind == expected_kind
        assert ref.raw_id == expected_raw

        track = from_legacy_track_id(legacy_id)
        assert track.kind == expected_kind
        assert track.id == expected_raw
        assert track.universes == ()
        assert to_legacy_track_id(track) == legacy_id
