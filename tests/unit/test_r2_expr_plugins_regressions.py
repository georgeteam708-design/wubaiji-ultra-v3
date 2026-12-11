"""Round-2C regression tests for BUG-PLUG-07, BUG-PLUG-09, BUG-PLUG-15, BUG-PLUG-16."""

from __future__ import annotations

import json
import math
from typing import Any

import msgspec
import numpy as np
import pytest

import _wubaiji_core
from wubaiji.domain.effects import (
    ClipPostProgram,
    EffectMacroSpec,
    EffectProgramV3,
    SignalChainStep,
)
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.plugins.effects import (
    EffectEngine,
    ProgramEvalError,
    ProgramInvalidError,
    StrictEvalError,
    ast_evaluator,
    build_default_effect_plugins,
    compile_effect_program,
    compile_strict_expression,
    eval_strict_expression,
    evaluate_clip_post_program,
    evaluate_effect_program,
)
from wubaiji.plugins.engines import sample_svg_path
from wubaiji.plugins.matrix import (
    PIXEL_EFFECT_REGISTRY,
    MatrixPixelEngine,
    PixelModeInput,
)
from wubaiji.plugins.matrix.pixel_modes import MODE_AUDIO_SPECTRUM_RING

pytestmark = pytest.mark.unit


def _disable_native_clip_post(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ast_evaluator, "_try_eval_native_clip_post", lambda *_args, **_kwargs: None)


def _v3_macros(first_default: float | bool = 1.0, second_default: float | bool = 0.0) -> tuple[EffectMacroSpec, ...]:
    return (
        EffectMacroSpec(key="macro_1", label="M1", min_value=0.0, max_value=1.0, default_value=float(first_default)),
        EffectMacroSpec(key="macro_2", label="M2", min_value=0.0, max_value=1.0, default_value=float(second_default)),
        EffectMacroSpec(key="macro_3", label="M3", min_value=0.0, max_value=1.0, default_value=0.5),
    )


def _eval_v3_rust_and_python(
    raw: EffectProgramV3 | dict[str, Any],
    *,
    t: float = 0.25,
    params: dict[str, Any] | None = None,
    fixture_ids: tuple[str, ...] = ("fx0", "fx1", "fx2"),
    positions: dict[str, tuple[float, float, float]] | None = None,
) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    cp_rust = compile_effect_program(raw)
    cp_py = msgspec.structs.replace(cp_rust, native_program=None)
    pos = positions or {fid: (idx / max(1, len(fixture_ids) - 1), 0.25, 0.5) for idx, fid in enumerate(fixture_ids)}
    out_rust = evaluate_effect_program(cp_rust, t=t, params=params or {}, fixture_ids=fixture_ids, positions=pos)
    out_py = evaluate_effect_program(cp_py, t=t, params=params or {}, fixture_ids=fixture_ids, positions=pos)
    return out_rust, out_py


def _full_post_context() -> dict[str, Any]:
    return {
        "x": [0.0, 0.5, 1.0],
        "y": [0.25, 0.5, 0.75],
        "z": [0.1, 0.3, 0.9],
        "low": 0.4,
        "mid": 0.6,
        "high": 0.8,
        "onset": 0.5,
        "bpm": 128.0,
        "beat_phase": 0.25,
    }


def _build_engine_and_fixtures(
    count: int = 4,
) -> tuple[EffectEngine, list[FixtureInstance], dict[str, FixtureProfile], dict[str, tuple[float, float, float]]]:
    eng = EffectEngine()
    for plugin in build_default_effect_plugins():
        eng.register_plugin(plugin)
    channels = (
        "dimmer",
        "R",
        "G",
        "B",
        "W",
        "motor_x",
        "motor_y",
        "motor_z",
        "pump",
        "valve",
    )
    prof = FixtureProfile(id="prof_full", name="Full", channel_count=len(channels), channels=channels)
    fixtures = [
        FixtureInstance(
            id=f"fx_{i}",
            def_id="prof_full",
            name=f"Fx {i}",
            pos_x=float(i * 100),
            pos_y=float((i % 2) * 50),
            pos_z=float(i * 10),
        )
        for i in range(count)
    ]
    positions = {fx.id: (fx.pos_x, fx.pos_y, fx.pos_z) for fx in fixtures}
    return eng, fixtures, {"prof_full": prof}, positions


# ---------------------------------------------------------------------------
# BUG-PLUG-07: ClipPostProgram Rust vs Python parity, wire_gain, context, NaN
# ---------------------------------------------------------------------------

_CANONICAL_SIGNAL_STEPS: list[tuple[str, dict[str, Any]]] = [
    ("clip_smooth", {"mix": 0.6}),
    ("clip_pump_precharge", {"lead_ms": 250}),
    ("clip_motor_force", {"gain": 1.2, "offset": 0.05}),
    ("audio_envelope", {"low_gain": 0.4, "mid_gain": 0.3, "high_gain": 0.2, "onset_gain": 0.1, "mix": 0.75}),
    ("audio_band_split", {"low_gain": 0.5, "high_gain": 0.5, "mix": 0.65}),
    ("linker_map", {"curve": "smoothstep", "mix": 0.8}),
    ("modular_curve", {"gain": 1.5}),
    ("signal_invert", {"mix": 0.9}),
    ("signal_gain", {"gain": 1.4, "offset": 0.05}),
    ("signal_limit", {"lower": 0.1, "upper": 0.85}),
    ("signal_quantize", {"levels": 5, "mix": 0.7}),
    ("wire_gain", {"gain": 1.35}),
]


@pytest.mark.parametrize(("kind", "step_params"), _CANONICAL_SIGNAL_STEPS)
def test_bug_plug_07_all_12_signal_chain_steps_rust_python_parity(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    step_params: dict[str, Any],
) -> None:
    prog = ClipPostProgram(
        name="chain_parity",
        outputs={"dimmer": "dimmer"},
        signal_chain=(SignalChainStep(kind=kind, params=step_params),),
    )
    channels = {"dimmer": [10.0, 128.0, 240.0]}
    ctx = _full_post_context()
    assert ast_evaluator._clip_post_chain_compatible(prog) is True

    rust_out = evaluate_clip_post_program(prog, channel_arrays=channels, t=0.4, duration=2.0, context=ctx)
    _disable_native_clip_post(monkeypatch)
    py_out = evaluate_clip_post_program(prog, channel_arrays=channels, t=0.4, duration=2.0, context=ctx)

    assert rust_out["dimmer"] == pytest.approx(py_out["dimmer"], rel=1e-5, abs=1e-5)
    assert all(math.isfinite(v) for v in rust_out["dimmer"])


def test_bug_plug_07_wire_gain_semantics_and_post_context_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    expr = (
        "dimmer * (t / duration) + "
        "(low + mid + high + onset + bpm * 0.001 + beat_phase * 0.1 + x * 0.05 + y * 0.05 + z * 0.05) * 0.01"
    )
    channels = {"dimmer": [40.0, 120.0, 220.0]}
    ctx = _full_post_context()

    # Canonical wire_gain runs through Rust and Python identically.
    prog_canonical = ClipPostProgram(
        name="wire_canonical",
        outputs={"dimmer": expr},
        signal_chain=(SignalChainStep(kind="wire_gain", params={"gain": 1.25}),),
    )
    assert ast_evaluator._clip_post_chain_compatible(prog_canonical) is True
    rust_out = evaluate_clip_post_program(prog_canonical, channel_arrays=channels, t=0.6, duration=3.0, context=ctx)

    # Extra legacy keys (offset/mix) must never silently diverge in Rust: fallback keeps exact parity.
    prog_extra = ClipPostProgram(
        name="wire_extra",
        outputs={"dimmer": expr},
        signal_chain=(SignalChainStep(kind="wire_gain", params={"gain": 1.25, "offset": 0.4, "mix": 0.3}),),
    )
    assert ast_evaluator._clip_post_chain_compatible(prog_extra) is False
    extra_py_out = evaluate_clip_post_program(prog_extra, channel_arrays=channels, t=0.6, duration=3.0, context=ctx)

    _disable_native_clip_post(monkeypatch)
    py_out = evaluate_clip_post_program(prog_canonical, channel_arrays=channels, t=0.6, duration=3.0, context=ctx)
    assert rust_out["dimmer"] == pytest.approx(py_out["dimmer"], rel=1e-5, abs=1e-5)
    assert extra_py_out["dimmer"] == pytest.approx(rust_out["dimmer"], rel=1e-5, abs=1e-5)


def test_bug_plug_07_wire_gain_bounds_and_non_finite_params_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    # Missing or out-of-range wire_gain must reject cleanly in both Rust & Python.
    bad_rust_spec = json.dumps(
        {
            "name": "bad_wire",
            "outputs": {"dimmer": "dimmer"},
            "signal_chain": [{"kind": "wire_gain", "params": {"gain": 2.5}}],
        }
    ).encode()
    with pytest.raises(ValueError, match=r"gain|range"):
        _wubaiji_core.expr.CompiledClipPost.compile(bad_rust_spec).evaluate_f64(2, {"dimmer": [0.2, 0.8]})

    bad_py = ClipPostProgram(
        name="bad_wire",
        outputs={"dimmer": "dimmer"},
        signal_chain=(SignalChainStep(kind="wire_gain", params={"gain": 2.5}),),
    )
    with pytest.raises((ProgramInvalidError, ProgramEvalError, ValueError)):
        evaluate_clip_post_program(bad_py, channel_arrays={"dimmer": [10.0, 200.0]})

    # Non-finite step params (NaN/Inf/bool) must never leak NaN into output arrays.
    for bad_params in (
        {"mix": float("nan")},
        {"gain": float("nan"), "mix": 1.0},
        {"gain": float("inf"), "mix": 1.0},
        {"mix": True},
    ):
        nan_prog = ClipPostProgram(
            name="nan_guard",
            outputs={"dimmer": "dimmer"},
            signal_chain=(SignalChainStep(kind="signal_gain", params=bad_params),),
        )
        with pytest.raises((ProgramInvalidError, ProgramEvalError, ValueError, TypeError)):
            evaluate_clip_post_program(nan_prog, channel_arrays={"dimmer": [50.0, 150.0]})

        _disable_native_clip_post(monkeypatch)
        with pytest.raises((ProgramInvalidError, ProgramEvalError, ValueError, TypeError)):
            ast_evaluator._apply_signal_step(
                np.array([0.2, 0.6], dtype=np.float64),
                "signal_gain",
                bad_params,
            )


def test_bug_plug_07_rust_signal_chain_rejects_nan_json_input() -> None:
    arr = np.array([0.25, 0.75], dtype=np.float64)
    rust_cp = _wubaiji_core.expr.CompiledClipPost.compile(
        json.dumps(
            {
                "name": "chain_nan",
                "outputs": {"dimmer": "dimmer"},
                "signal_chain": [{"kind": "clip_smooth", "params": {"mix": 0.5}}],
            }
        ).encode()
    )
    with pytest.raises(ValueError, match=r"finite|NaN"):
        rust_cp.evaluate_f64(2, {"dimmer": [float("nan"), 0.5]})

    with pytest.raises((ProgramEvalError, ValueError)):
        ast_evaluator._apply_signal_step(
            np.array([float("nan"), 0.5], dtype=np.float64),
            "clip_smooth",
            {"mix": 0.5},
        )
    out = ast_evaluator._apply_signal_step(arr, "clip_smooth", {"mix": 0.5})
    assert np.all(np.isfinite(out))


# ---------------------------------------------------------------------------
# BUG-PLUG-09: V2/V3 semantic parity, boolean strictness, masked div, bool defaults
# ---------------------------------------------------------------------------


def _v2_sample_program() -> dict[str, Any]:
    return {
        "kind": "qascade.effect_program",
        "version": 2,
        "name": "r2_v2_iter_parity",
        "params": [{"key": "gain", "label": "Gain", "type": "float", "min_val": 0.0, "max_val": 2.0, "default": 1.0}],
        "variables": [{"name": "base", "expr": "gain * 0.25"}],
        "iteration": {
            "dt": 0.2,
            "max_steps": 6,
            "steps": "4",
            "overflow": "hold",
            "states": [
                {"name": "acc", "init": "base", "shape": "scalar"},
                {"name": "vec", "init": "u * 0.5", "shape": "fixture"},
            ],
            "variables": [{"name": "step_norm", "expr": "k * dt"}],
            "update": {
                "acc": "acc + (k + 1) * 0.02",
                "vec": "vec + sim_t * 0.05 + frame_t * 0.01 + step_norm * 0.02",
            },
        },
        "outputs": {"dimmer": "clip(acc + vec, 0, 255)"},
    }


def test_bug_plug_09_v2_iteration_env_and_bool_defaults_parity() -> None:
    raw = _v2_sample_program()
    for t_val in (0.1, 0.35, 0.8):
        out_rust, out_py = _eval_v3_rust_and_python(raw, t=t_val, params={"gain": 1.2})
        assert out_rust == out_py

    # JSON boolean default: true/false -> 1.0/0.0 in both V3 and V2 Rust + Python
    v3_bool = {
        "kind": "qascade.effect_program",
        "version": 3,
        "name": "bool_defaults",
        "macros": [
            {"key": "macro_1", "label": "M1", "type": "bool", "min_val": 0.0, "max_val": 1.0, "default": True},
            {"key": "macro_2", "label": "M2", "type": "bool", "min_val": 0.0, "max_val": 1.0, "default": False},
            {"key": "macro_3", "label": "M3", "type": "float", "min_val": 0.0, "max_val": 1.0, "default": 0.5},
        ],
        "outputs": {"dimmer": "macro_1 * 255.0", "R": "macro_2 * 255.0", "G": "bpm / 240.0 * 255.0"},
    }
    out_r, out_p = _eval_v3_rust_and_python(v3_bool)
    assert out_r == out_p
    assert out_r["dimmer"] == [255, 255, 255]
    assert out_r["R"] == [0, 0, 0]
    assert out_r["G"] == [128, 128, 128]  # omitted bpm defaults to 120.0 -> 120/240 = 0.5 -> 128

    rust_v2 = _wubaiji_core.expr.CompiledEffectV2.compile(
        json.dumps(
            {
                "kind": "qascade.effect_program",
                "version": 2,
                "name": "v2_bool_bpm",
                "params": [{"key": "flag", "type": "bool", "min_val": 0.0, "max_val": 1.0, "default": True}],
                "iteration": {
                    "dt": 0.1,
                    "max_steps": 2,
                    "steps": "1",
                    "states": [{"name": "s", "init": "0", "shape": "scalar"}],
                    "update": {"s": "s + 0.1"},
                },
                "outputs": {"dimmer": "flag * 255.0", "R": "bpm / 240.0 * 255.0"},
            }
        ).encode()
    )
    res_bytes = rust_v2.evaluate(2, {"t": 0.0, "u": [0.0, 1.0], "x": [0.0, 1.0], "y": [0.0, 0.0], "z": [0.0, 0.0]})
    assert list(res_bytes["dimmer"]) == [255, 255]
    assert list(res_bytes["R"]) == [128, 128]


def _mutate_v2_program(mutator: str) -> dict[str, Any]:
    prog = _v2_sample_program()
    it = prog["iteration"]
    simple_mutations: dict[str, tuple[dict[str, Any], str, Any]] = {
        "scalar_vec_update": (it["update"], "acc", "u * 0.1"),
        "audio_taint_steps": (it, "steps", "int(low * 4) + 1"),
        "taint_init": (it["states"][1], "init", "t * 0.1"),
        "taint_vars": (it["variables"][0], "expr", "t * dt"),
        "taint_update": (it["update"], "vec", "vec + t * 0.01"),
        "bad_max_steps": (it, "max_steps", 0),
        "dt_too_small": (it, "dt", 0.0005),
        "dt_too_large": (it, "dt", 10.5),
    }
    if mutator in simple_mutations:
        target, key, val = simple_mutations[mutator]
        target[key] = val
    elif mutator == "frozen_let_in_update":
        prog["variables"].append({"name": "time_var", "expr": "sin(t)"})
        it["update"]["vec"] = "vec + time_var * 0.01"
    elif mutator == "empty_states":
        it["states"] = []
        it["update"] = {}
    elif mutator == "too_many_states":
        it["states"] = [{"name": f"s{i}", "init": "0", "shape": "scalar"} for i in range(9)]
        it["update"] = {f"s{i}": f"s{i} + 0.01" for i in range(9)}
    return prog


@pytest.mark.parametrize(
    ("mutator", "kind"),
    [
        ("scalar_vec_update", "eval"),
        ("audio_taint_steps", "compile"),
        ("taint_init", "compile"),
        ("taint_vars", "compile"),
        ("taint_update", "compile"),
        ("frozen_let_in_update", "compile"),
        ("bad_max_steps", "compile"),
        ("empty_states", "compile"),
        ("too_many_states", "compile"),
        ("dt_too_small", "compile"),
        ("dt_too_large", "compile"),
    ],
)
def test_bug_plug_09_v2_validation_guards_parity(mutator: str, kind: str) -> None:
    prog = _mutate_v2_program(mutator)
    raw_bytes = json.dumps(prog).encode()
    if kind == "compile":
        with pytest.raises((ProgramInvalidError, ProgramEvalError, ValueError)):
            compile_effect_program(prog)
        with pytest.raises(ValueError, match=r"taint|frozen|max_steps|states|dt|audio|t\b|time"):
            _wubaiji_core.expr.CompiledEffectV2.compile(raw_bytes)
    else:
        with pytest.raises((ProgramInvalidError, ProgramEvalError, ValueError)):
            evaluate_effect_program(compile_effect_program(prog), t=0.2, fixture_ids=("a", "b"))
        with pytest.raises(ValueError, match=r"scalar|vector"):
            _wubaiji_core.expr.CompiledEffectV2.compile(raw_bytes).evaluate(
                2, {"t": 0.2, "u": [0.0, 1.0], "x": [0.0, 1.0], "y": [0.0, 0.0], "z": [0.0, 0.0]}
            )


def test_bug_plug_09_shift_zero_d_bool_rejection_and_masked_div_parity() -> None:
    macros = _v3_macros()
    shift_prog = EffectProgramV3(
        name="shift_0d",
        macros=macros,
        outputs={"dimmer": "255.0 * roll(u, where(t >= 0, 1, 0))"},
    )
    out_r, out_p = _eval_v3_rust_and_python(shift_prog, t=0.2, fixture_ids=("a", "b", "c"))
    assert out_r == out_p == {"dimmer": [255, 0, 128]}

    # Vector truthiness must be rejected EVEN WHEN fixture count n == 1
    for expr_str in ("not u", "0 <= u <= 1", "1 if u else 0", "1 and u"):
        sexpr = compile_strict_expression(expr_str, ("u", "t"))
        for vec in (np.array([0.5]), np.array([0.2, 0.8])):
            with pytest.raises(StrictEvalError):
                eval_strict_expression(sexpr, {"u": vec, "t": 0.0})
        prog_bad = EffectProgramV3(name="bad_truth", macros=macros, outputs={"dimmer": expr_str})
        with pytest.raises(ProgramEvalError):
            evaluate_effect_program(compile_effect_program(prog_bad), t=0.0, fixture_ids=("a",))

    # Safe masked division vs unmasked zero-division parity
    for op in ("100 / u", "100 // u", "100 % u"):
        masked = EffectProgramV3(
            name="masked", macros=macros, outputs={"dimmer": f"clip(where(u > 0, {op}, 0), 0, 255)"}
        )
        mr, mp = _eval_v3_rust_and_python(masked, t=0.0, fixture_ids=("a", "b", "c"))
        assert mr == mp

        unmasked = EffectProgramV3(name="unmasked", macros=macros, outputs={"dimmer": op})
        with pytest.raises((ProgramEvalError, ValueError)):
            evaluate_effect_program(compile_effect_program(unmasked), t=0.0, fixture_ids=("a", "b"))
        with pytest.raises(ValueError, match=r"finite|zero|division|modulo|NaN|Inf"):
            _wubaiji_core.expr.CompiledEffectV3.compile(
                json.dumps(
                    {
                        "kind": "qascade.effect_program",
                        "version": 3,
                        "name": "u",
                        "macros": [
                            {"key": f"macro_{i}", "min_val": 0.0, "max_val": 1.0, "default": 0.5} for i in (1, 2, 3)
                        ],
                        "outputs": {"dimmer": op},
                    }
                ).encode()
            ).evaluate(2, {"t": 0.0, "u": [0.0, 1.0]})

    # Also verify NaN propagation through clip() parity for 100 % u
    clip_rem = EffectProgramV3(name="clip_rem", macros=macros, outputs={"dimmer": "clip(100 % u, 0, 255)"})
    cp_clip = compile_effect_program(clip_rem)
    with pytest.raises((ProgramEvalError, ValueError)):
        evaluate_effect_program(cp_clip, t=0.0, fixture_ids=("a", "b"))
    with pytest.raises((ProgramEvalError, ValueError)):
        evaluate_effect_program(msgspec.structs.replace(cp_clip, native_program=None), t=0.0, fixture_ids=("a", "b"))


# ---------------------------------------------------------------------------
# BUG-PLUG-15: fps <= 0, negative _route_mask, and 22 zero-denom legacy kernels
# ---------------------------------------------------------------------------


def test_bug_plug_15_fps_non_positive_and_negative_route_mask() -> None:
    eng, fixtures, fdefs, positions = _build_engine_and_fixtures(4)
    for bad_fps in (0.0, -5.0):
        frame = eng.compute_at("dimmer_keyframe", 0.5, {"duration": 0.0}, fixtures, fdefs, positions, fps=bad_fps)
        assert frame is not None
        assert len(frame.values) == 4
        steps = list(
            eng.compute_steps(
                "dynamic_crescendo", {"period": 0.0}, fixtures, fdefs, positions, duration=0.1, fps=bad_fps
            )
        )
        assert len(steps) >= 1

    masked = eng.compute_at(
        "dimmer_keyframe",
        0.5,
        {
            "route_mask_enabled": True,
            "_route_mask": [-100, 0, 300, -5],
            "_route_mask_map": {"fx_0": -50, "fx_1": 128, "fx_2": 400, "fx_3": -1},
        },
        fixtures,
        fdefs,
        positions,
        fps=40.0,
    )
    assert masked is not None
    for ch_vals in masked.values:
        assert all(0 <= v <= 255 for v in ch_vals.values())


_ZERO_DENOM_PRESETS: list[tuple[str, dict[str, Any]]] = [
    ("dimmer_keyframe", {"duration": 0.0}),
    ("dynamic_crescendo", {"period": 0.0}),
    ("dynamic_velocity", {"bpm": 0.0, "attack": 0.0, "decay": 0.0}),
    ("dynamic_bpm_divider", {"bpm": 0.0, "divider": 0.0}),
    ("heartbeat", {"bpm": 0.0}),
    ("color_sunrise", {"period": 0.0}),
    ("strobe_ramp", {"period": 0.0}),
    ("staircase", {"steps": 0}),
    ("cur_adv_particles1", {"scale": 0.0}),
    ("cur_r8w_crown", {"count": 0, "width": 0.0}),
    ("cur_r8s_comet", {"decay": 0.0}),
    ("cur_r8s_snake", {"decay": 0.0}),
    ("cur_r8s_relay", {"count": 0}),
    ("light_bounce_chase_v30", {"width": 0.0}),
    ("light_accel_chase_v30", {"accel": 0.0, "width": 0.0}),
    ("light_dual_chase_v30", {"width": 0.0}),
    ("light_triple_chase_v30", {"width": 0.0}),
    ("light_strobe_sequence_v30", {"cycle": 0.0}),
    ("pump_matrix_diamond_v27", {"scale": 0.0}),
    ("pump_matrix_scan_line_v31", {"width": 0.0}),
    ("pump_matrix_rotate_scan_v31", {"width": 0.0}),
    ("r189_accent_step_cycle", {"steps": 0, "accent_every": 0}),
]


@pytest.mark.parametrize(("preset_id", "zero_params"), _ZERO_DENOM_PRESETS)
def test_bug_plug_15_zero_denominator_legacy_kernels_safe(
    preset_id: str,
    zero_params: dict[str, Any],
) -> None:
    eng, fixtures, fdefs, positions = _build_engine_and_fixtures(4)
    frame = eng.compute_at(preset_id, 0.25, zero_params, fixtures, fdefs, positions, fps=40.0)
    assert frame is not None
    assert len(frame.values) == 4
    for ch_vals in frame.values:
        for val in ch_vals.values():
            assert isinstance(val, int)
            assert 0 <= val <= 255


# ---------------------------------------------------------------------------
# BUG-PLUG-16: Malformed SVG paths and empty audio_bands in spectrum ring
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_svg",
    [
        "M 0 0 L 10 Z",
        "M 0 0 C 1 2 3 4 5 Z",
        "M 0 0 Q 1 2 3 Z",
        "H",
        "M foo bar L 1 2",
        "M nan 0 L 10 inf",
        "",
    ],
)
def test_bug_plug_16_malformed_svg_path_does_not_crash(bad_svg: str) -> None:
    pts = sample_svg_path(bad_svg, 8, center=(1.0, 2.0), scale=2.0, z=0.5)
    assert len(pts) == 8
    for x, y, z in pts:
        assert math.isfinite(x)
        assert math.isfinite(y)
        assert math.isfinite(z)


def test_bug_plug_16_empty_audio_bands_spectrum_ring() -> None:
    spec = PIXEL_EFFECT_REGISTRY[MODE_AUDIO_SPECTRUM_RING]
    inp = PixelModeInput(
        t=0.5,
        dt=0.025,
        n=4,
        cols=2,
        rows=2,
        norm_x=np.array([0.0, 1.0, 0.0, 1.0], dtype=np.float32),
        norm_y=np.array([0.0, 0.0, 1.0, 1.0], dtype=np.float32),
        col_np=np.array([0, 1, 0, 1], dtype=np.int32),
        row_np=np.array([0, 0, 1, 1], dtype=np.int32),
        audio_bands=np.zeros(0, dtype=np.float32),
    )
    out = spec.handler(inp, MODE_AUDIO_SPECTRUM_RING)
    assert out.shape == (4,)
    assert np.all(np.isfinite(out))
    assert np.all((out >= 0.0) & (out <= 1.0))

    _, fixtures, _, _ = _build_engine_and_fixtures(4)
    matrix = MatrixPixelEngine(mode=MODE_AUDIO_SPECTRUM_RING)
    matrix.set_fixtures(fixtures)
    matrix.set_audio_frame(bands=[], rms=0.5, is_beat=False)
    frame = matrix.tick_weights(0.025)
    assert frame.shape == (4,)
    assert np.all(np.isfinite(frame))
