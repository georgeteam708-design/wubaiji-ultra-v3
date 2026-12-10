"""Unit tests for fixtures, tracks, effects, AST sandbox golden vectors, and legacy preset parity."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import msgspec
import pluggy
import pytest

from wubaiji.domain.effects import ClipPostProgram, CurveMapping, CurvePoint
from wubaiji.domain.enums import ChannelCapability, ChannelType, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, LogicalDevice
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.plugins.effects import (
    LIVE_CATEGORY_COUNTS,
    LIVE_PRESET_COUNT,
    RETIRED_PRESET_IDS,
    BuiltinLegacyPresetsPlugin,
    EffectEngine,
    EffectRegistry,
    ProgramEvalError,
    ProgramInvalidError,
    StrictExpressionError,
    TrajectoryCurveEvaluator,
    TrajectoryCurveSpec,
    TrajectorySegment,
    build_default_effect_plugins,
    compile_effect_program,
    compile_strict_expression,
    eval_strict_expression,
    evaluate_clip_post_program,
    evaluate_effect_program,
)
from wubaiji.plugins.fixtures import (
    ChannelCapabilityRegistry,
    broadcast_logical_channel_values,
    create_default_capability_registry,
    expand_logical_devices,
    expand_selection_ids,
)
from wubaiji.plugins.tracks import (
    BUILTIN_TRACK_KINDS,
    BuiltinTrackTypesPlugin,
    create_default_track_registry,
    from_legacy_clip_id,
    from_legacy_track_id,
    to_legacy_clip_id,
    to_legacy_track_id,
)
from wubaiji.ports.registries import EffectEvalContext, WubaijiHookSpec

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGINS_ROOT = REPO_ROOT / "src" / "wubaiji" / "plugins"
GOLDEN_AST_PATH = REPO_ROOT / "golden_baselines" / "contracts" / "effect_v3_and_clip_post_ast_vectors.json"


def _sample_fixtures(count: int = 8) -> list[FixtureInstance]:
    return [
        FixtureInstance(
            id=f"fx_{i}",
            name=f"Fixture {i}",
            def_id="generic_8ch",
            universe=1,
            start_channel=1 + i * 16,
            pos_x=float(i * 1.5),
            pos_y=float((i // 4) * 2.0),
            pos_z=0.0,
        )
        for i in range(count)
    ]


def test_plugins_zero_qt_and_zero_singleton_hygiene() -> None:
    """AST-audit every file under `src/wubaiji/plugins/**` for Qt, UI, and global singleton bans."""
    forbidden_prefixes = ("PySide6", "PyQt6", "superqt", "wubaiji.ui", "wubaiji.application", "wubaiji.infrastructure")
    py_files = sorted(PLUGINS_ROOT.rglob("*.py"))
    assert len(py_files) >= 35
    for path in py_files:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_prefixes), f"Forbidden import {alias.name} in {path}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_prefixes), f"Forbidden import {node.module} in {path}"
        assert "_SINGLETON = None" not in src, f"Global singleton in {path}"
        assert "_SINGLETON: " not in src, f"Global singleton in {path}"
        assert "_instance = None" not in src, f"Global singleton in {path}"
        assert "_instance: " not in src, f"Global singleton in {path}"


def test_channel_capabilities_16bit_bipolar_and_logical_devices() -> None:
    reg: ChannelCapabilityRegistry = create_default_capability_registry()
    descs = reg.list_descriptors()
    assert len(descs) == len(tuple(ChannelType)) == 16
    assert reg.resolve("fog").capability == ChannelCapability.FOG
    assert reg.resolve("laser").capability == ChannelCapability.LASER
    assert reg.resolve("pan").code == "motor_x"
    assert reg.neutral_value("motor_x") == 128
    assert reg.neutral_value("dimmer") == 0
    assert reg.apply_amplitude("motor_x", 255, 0.5) == 192
    assert reg.apply_amplitude("dimmer", 200, 0.5) == 100

    coarse, fine = ChannelCapabilityRegistry.encode_16bit(128.5)
    decoded = ChannelCapabilityRegistry.decode_16bit(coarse, fine)
    assert abs(decoded - 128.5) < 0.02

    profile = FixtureProfile(
        id="moving_head_16",
        name="Moving Head",
        channels=("dimmer", "motor_x", "motor_x_fine", "motor_y", "motor_y_fine", "motor_z"),
        motor_ranges={"motor_x": (-270.0, 270.0), "motor_y": (-135.0, 135.0)},
    )
    m_meta = reg.motor_metadata(profile)
    assert set(m_meta) == {"motor_x", "motor_y", "motor_z"}
    assert m_meta["motor_x"].fine_code == "motor_x_fine"
    assert m_meta["motor_x"].fine_offset == 2
    assert m_meta["motor_z"].is_absolute_home is True

    fixtures = _sample_fixtures(4)
    logicals = [
        LogicalDevice(id="pkg_0", name="Pair 0", kind="package", member_fixture_ids=("fx_0", "fx_1")),
        LogicalDevice(
            id="mrg_0", name="Merged 0", kind="composite", control_mode="merged", member_fixture_ids=("fx_2", "fx_3")
        ),
    ]
    units = expand_logical_devices(fixtures, logicals)
    assert [[fx.id for fx in u] for u in units] == [["fx_0", "fx_1"], ["fx_2", "fx_3"]]
    assert expand_selection_ids(["pkg_0", "fx_3"], fixtures, logicals) == ("fx_0", "fx_1", "fx_3")
    broadcast = broadcast_logical_channel_values({"mrg_0": {"dimmer": 220}}, logicals)
    assert broadcast == {"fx_2": {"dimmer": 220}, "fx_3": {"dimmer": 220}}


def test_polymorphic_track_types_and_lossless_legacy_roundtrips() -> None:
    assert len(BUILTIN_TRACK_KINDS) == 8
    reg = create_default_track_registry()
    assert len(reg.list_all()) == 8

    pm = pluggy.PluginManager("wubaiji")
    pm.add_hookspecs(WubaijiHookSpec)
    pm.register(BuiltinTrackTypesPlugin())
    contributed = pm.hook.wubaiji_register_track_types()
    assert sum(len(batch) for batch in contributed) == 8

    for kind in BUILTIN_TRACK_KINDS:
        plugin = reg.get(kind)
        assert plugin is not None
        track = plugin.create_default_track(f"t_{kind.value}", "")
        assert track.kind == kind
        legacy_tid = to_legacy_track_id(track)
        roundtrip = from_legacy_track_id(legacy_tid)
        assert roundtrip.kind == kind
        assert roundtrip.id == track.id

    vid_plugin = reg.get(TrackKind.VIDEO)
    assert vid_plugin is not None
    clip_a = from_legacy_clip_id("vclip:video:t_vid:c1", start_time=1.0, duration=3.0)
    clip_b = from_legacy_clip_id("vclip:video:t_vid:c2", start_time=2.5, duration=2.0)
    assert to_legacy_clip_id(clip_a) == "vclip:video:t_vid:c1"
    vid_track = Track(
        id="t_vid",
        name="Video",
        kind=TrackKind.VIDEO,
        clips=(Clip(id="c1", track_id="t_vid", timing=ClipTiming(start_time=1.0, duration=3.0)),),
    )
    errs = vid_plugin.validate_clip(
        vid_track,
        Clip(
            id="c2",
            track_id="t_vid",
            timing=ClipTiming(start_time=2.5, duration=2.0),
            visual_media=clip_b.visual_media,
        ),
    )
    assert errs
    assert "overlaps" in errs[0]


def test_ast_evaluator_matches_golden_vectors_and_sandbox_rejections() -> None:
    data: dict[str, Any] = json.loads(GOLDEN_AST_PATH.read_text(encoding="utf-8"))

    # 1. effect_program_v3 exact outputs
    v3_block = data["effect_program_v3"]
    cp_v3 = compile_effect_program(v3_block["program"])
    for ev in v3_block["evaluations"]:
        res = evaluate_effect_program(
            cp_v3,
            t=float(ev["t"]),
            fixture_ids=v3_block["fixture_ids"],
            positions=v3_block["positions"],
        )
        assert res == ev["outputs"]

    # 2. effect_program_v2_iterated exact outputs
    v2_block = data["effect_program_v2_iterated"]
    cp_v2 = compile_effect_program(v2_block["program"])
    for ev in v2_block["evaluations"]:
        res = evaluate_effect_program(
            cp_v2,
            t=float(ev["t"]),
            fixture_ids=v3_block["fixture_ids"],
            positions=v3_block["positions"],
        )
        assert res == ev["outputs"]

    # 3. clip_post_program + signal_chain
    cp_block = data["clip_post_program"]
    post_chans = {
        "pump": [0.0, 40.0, 80.0, 120.0, 160.0, 200.0, 240.0, 255.0],
        "dimmer": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0],
    }
    post_ref = {"pump": [100.0, 100.0, 100.0, 100.0, 200.0, 200.0, 200.0, 200.0]}
    plain_prog = ClipPostProgram.from_legacy_dict(cp_block["plain_program"])
    plain_out = evaluate_clip_post_program(
        plain_prog,
        channel_arrays=post_chans,
        ref_channel_arrays=post_ref,
        t=0.25,
        duration=1.0,
    )
    for ch, expected in cp_block["plain_outputs"].items():
        assert plain_out[ch] == pytest.approx(expected, abs=1e-4)

    chain_prog = ClipPostProgram.from_legacy_dict(cp_block["signal_chain_program"])
    chain_out = evaluate_clip_post_program(
        chain_prog,
        channel_arrays=post_chans,
        ref_channel_arrays=post_ref,
        t=0.25,
        duration=1.0,
    )
    for ch, expected in cp_block["signal_chain_outputs"].items():
        assert chain_out[ch] == pytest.approx(expected, abs=1e-4)

    # 4. Negative security/schema vectors
    allowed = frozenset({"x", "y", "t", "i", "u", "n"})
    for neg in data["sandbox_rejections"]:
        tgt = neg["target"]
        label = neg["label"]
        if tgt == "strict_expr":
            if label == "depth_gt_16":
                expr = "(" * 20 + "x" + ")" * 20 + " + " + "+".join(["1"] * 20)
            elif label == "nodes_gt_256":
                expr = " + ".join(["x"] * 150)
            else:
                expr = neg["expr"]
            with pytest.raises(StrictExpressionError):
                compile_strict_expression(expr, allowed)
        elif tgt == "clip_post_runtime":
            bad_post = ClipPostProgram(name="bad", outputs={"dimmer": neg["expr"].replace("x", "dimmer")})
            with pytest.raises(ValueError, match="无效"):
                evaluate_clip_post_program(bad_post, channel_arrays={"dimmer": [0.0, 1.0]})
        elif tgt == "clip_post_budget":
            ok_post = ClipPostProgram(name="big", outputs={"dimmer": "dimmer"})
            with pytest.raises(ValueError, match="上限"):
                evaluate_clip_post_program(ok_post, channel_arrays={"dimmer": [0.0] * 9000})
        elif tgt == "effect_v2_iter":
            err_doc = dict(v2_block["program"])
            err_doc["iteration"] = {**err_doc["iteration"], "overflow": "error"}
            cp_err = compile_effect_program(err_doc)
            with pytest.raises(ProgramEvalError):
                evaluate_effect_program(cp_err, t=1.5, fixture_ids=v3_block["fixture_ids"])
        elif tgt == "effect_v3_schema":
            bad_v3 = dict(v3_block["program"])
            bad_v3["macros"] = [{"key": "macro_2", "type": "float", "default": 1.0, "min_val": 0.0, "max_val": 2.0}]
            with pytest.raises(ProgramInvalidError):
                compile_effect_program(bad_v3)

    # Strict valid scalar/vector helper sanity
    se = compile_strict_expression("clip(x * 2 + 1, 0, 255)", allowed)
    assert eval_strict_expression(se, {"x": 10.0}) == 21.0


def test_legacy_catalog_1060_presets_and_effect_engine_evaluation() -> None:
    pm = pluggy.PluginManager("wubaiji")
    pm.add_hookspecs(WubaijiHookSpec)
    pm.register(BuiltinLegacyPresetsPlugin())
    batches = pm.hook.wubaiji_register_effects()

    reg = EffectRegistry()
    for batch in batches:
        for plugin in batch:
            reg.register_effect_plugin(plugin)

    all_metas = reg.search_presets()
    assert len(all_metas) == LIVE_PRESET_COUNT == 1060
    assert not (RETIRED_PRESET_IDS & {m.preset_id for m in all_metas})
    assert reg.categories() == LIVE_CATEGORY_COUNTS
    assert len(LIVE_CATEGORY_COUNTS) == 23

    default_plugins = build_default_effect_plugins()
    assert len(default_plugins) == 13
    engine = EffectEngine(plugins=default_plugins)
    assert len(engine.presets) == 1060

    fixtures = _sample_fixtures(8)
    positions = {fx.id: {"pos_x": fx.pos_x, "pos_y": fx.pos_y, "pos_z": fx.pos_z} for fx in fixtures}

    family_samples = [pl.preset_ids()[0] for pl in default_plugins if pl.preset_ids()]
    sample_ids = tuple(
        dict.fromkeys(
            [
                *family_samples,
                "motor_grp_phase_morph",
                "cur_randrun_sparkwalk",
                "cur_vs_wave_sine",
                "cur_fcdc_fold",
            ]
        )
    )
    for pid in sample_ids:
        preset = engine.get_preset(pid)
        assert preset is not None, f"Missing preset {pid!r}"
        param_keys = {p.key for p in preset.params}
        assert {"wings", "block_size", "wing_mirror", "wing_reverse", "effect_width", "phase_spread"}.issubset(
            param_keys
        )
        frames = engine.compute(pid, {"_audio_data": [0.8] * 8}, fixtures, {}, positions, duration=0.5, fps=20.0)
        assert len(frames) == 10
        assert len(frames[0].values) == len(fixtures)

    # Wings mirror & joystick scaling preserve bipolar (128) vs unipolar (0) centers
    frame_mir = engine.compute_at(
        family_samples[0],
        0.25,
        {"wings": 2, "wing_mirror": True},
        fixtures,
        {},
        positions,
    )
    assert frame_mir is not None
    assert len(frame_mir.values) == len(fixtures)

    frame_joy = engine.compute_at(
        "motor_grp_phase_morph",
        0.25,
        {"joy_amplitude_x": 0.0, "joy_amplitude_y": 0.0, "joy_amplitude_z": 0.0},
        fixtures,
        {},
        positions,
    )
    assert frame_joy is not None
    for row in frame_joy.values:
        for ch in ("motor_x", "motor_y", "motor_z"):
            if ch in row:
                assert row[ch] == 128

    # Direct pluggy IEffectPlugin evaluation
    meta_out = reg.evaluate_preset(
        family_samples[0],
        EffectEvalContext(phase=0.5, time_seconds=0.5, bpm=120.0, params={"speed": 1.0}),
        fixtures,
    )
    assert set(meta_out) == {fx.id for fx in fixtures}


def test_trajectory_curve_evaluator() -> None:
    spec = TrajectoryCurveSpec(
        id="traj_1",
        name="Sweep",
        curve_type="path",
        duration=4.0,
        curve=CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(255.0, 255.0))),
        segments=(TrajectorySegment(direction="ltr", wings=1, block=1),),
        targets=({"group_id": "g1", "channel_types": ["dimmer"]},),
    )
    segs = lambda gid, scope: [["fx_0", "fx_1", "fx_2", "fx_3"]]  # noqa: E731
    out_mid = TrajectoryCurveEvaluator.evaluate(spec, 2.0, segs)
    assert out_mid
    assert all(0 <= vals["dimmer"] <= 255 for vals in out_mid.values())


def test_ast_evaluator_native_expr_vm_parity_v2_v3_spatial_macro() -> None:
    data: dict[str, Any] = json.loads(GOLDEN_AST_PATH.read_text(encoding="utf-8"))
    assert len(data["sandbox_rejections"]) == 23

    # 1. Golden v3 & v2_iterated activate Rust _wubaiji_core.expr natively and match Python 0-diff
    v3_block = data["effect_program_v3"]
    cp_v3 = compile_effect_program(v3_block["program"])
    assert cp_v3.native_program is not None
    assert cp_v3.native_version == 3
    cp_v3_py = msgspec.structs.replace(cp_v3, native_program=None, native_version=0)
    for ev in v3_block["evaluations"]:
        nat = evaluate_effect_program(
            cp_v3, t=float(ev["t"]), fixture_ids=v3_block["fixture_ids"], positions=v3_block["positions"]
        )
        py_only = evaluate_effect_program(
            cp_v3_py, t=float(ev["t"]), fixture_ids=v3_block["fixture_ids"], positions=v3_block["positions"]
        )
        assert nat == py_only == ev["outputs"]

    v2_block = data["effect_program_v2_iterated"]
    cp_v2 = compile_effect_program(v2_block["program"])
    assert cp_v2.native_program is not None
    assert cp_v2.native_version == 2
    cp_v2_py = msgspec.structs.replace(cp_v2, native_program=None, native_version=0)
    for ev in v2_block["evaluations"]:
        nat = evaluate_effect_program(
            cp_v2, t=float(ev["t"]), fixture_ids=v3_block["fixture_ids"], positions=v3_block["positions"]
        )
        py_only = evaluate_effect_program(
            cp_v2_py, t=float(ev["t"]), fixture_ids=v3_block["fixture_ids"], positions=v3_block["positions"]
        )
        assert nat == py_only == ev["outputs"]

    # 2. Spatial + macro + glyph + noise + roll + gather + vsum v3 program: 0 u8 diff vs Python
    spatial_prog = {
        "kind": "qascade.effect_program",
        "version": 3,
        "name": "spatial_macro_parity",
        "macros": [
            {"key": "macro_1", "label": "Speed", "min": 0.1, "max": 4.0, "default": 1.25},
            {"key": "macro_2", "label": "Gain", "min": 0.0, "max": 1.0, "default": 0.8},
            {"key": "macro_3", "label": "Shift", "min": 0.0, "max": 1.0, "default": 0.5},
        ],
        "variables": [
            {"name": "wave", "expr": "0.5 + 0.5 * sin((nx + ny + path_u) * tau + t * macro_1)"},
            {"name": "rnd", "expr": "noise(u * 13.0 + row + col)"},
        ],
        "outputs": {
            "dimmer": "clip((wave * 0.6 + rnd * 0.2 + glyph_a * 0.2) * macro_2 * 255.0, 0, 255)",
            "pump": "clip(gather(roll(wave, 2), i) * (200.0 + 55.0 * vmean(wave)), 0, 255)",
        },
    }
    cp_sp = compile_effect_program(spatial_prog)
    assert cp_sp.native_program is not None
    assert cp_sp.native_version == 3
    cp_sp_py = msgspec.structs.replace(cp_sp, native_program=None, native_version=0)
    fixtures = _sample_fixtures(16)
    fids = [fx.id for fx in fixtures]
    pos = {fx.id: {"pos_x": fx.pos_x, "pos_y": fx.pos_y, "pos_z": fx.pos_z} for fx in fixtures}
    for t_val in (0.0, 0.375, 1.5):
        overrides = {"macro_1": 2.0, "macro_2": 0.9, "macro_3": 0.25}
        assert evaluate_effect_program(
            cp_sp, t=t_val, params=overrides, fixture_ids=fids, positions=pos
        ) == evaluate_effect_program(cp_sp_py, t=t_val, params=overrides, fixture_ids=fids, positions=pos)
