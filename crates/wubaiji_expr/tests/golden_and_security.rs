use std::collections::{HashMap, HashSet};
use std::path::PathBuf;

use serde_json::Value as JsonValue;
use wubaiji_expr::{
    CompiledClipPost, CompiledEffectV2, CompiledEffectV3, ContextValue, ExprLimits,
    STRICT_FUNCTION_NAMES, compile_strict_expression, eval_strict_expression, sample_glyph,
    strict_noise_scalar,
};

fn golden_ast_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("golden_baselines")
        .join("contracts")
        .join("effect_v3_and_clip_post_ast_vectors.json")
}

fn load_golden() -> JsonValue {
    let raw = std::fs::read_to_string(golden_ast_path())
        .expect("golden effect_v3_and_clip_post_ast_vectors.json must exist");
    serde_json::from_str(&raw).expect("valid golden json")
}

#[test]
fn golden_effect_program_v3_exact_bytes() {
    let doc = load_golden();
    let section = &doc["effect_program_v3"];
    let prog_bytes = serde_json::to_vec(&section["program"]).unwrap();
    let compiled = CompiledEffectV3::compile(&prog_bytes).expect("compile golden v3");
    assert_eq!(compiled.output_channels(), &["dimmer", "motor_x", "pump"]);
    assert!(compiled.referenced_fields().contains(&"t".to_owned()));
    assert!(compiled.referenced_fields().contains(&"macro_1".to_owned()));
    assert!(compiled.referenced_fields().contains(&"wave".to_owned()));

    let u: Vec<f64> = (0..8).map(|i| (i as f64) / 7.0).collect();
    let idx: Vec<f64> = (0..8).map(|i| i as f64).collect();
    for case in section["evaluations"].as_array().unwrap() {
        let t = case["t"].as_f64().unwrap();
        let mut ctx = HashMap::new();
        ctx.insert("t".to_owned(), ContextValue::Scalar(t));
        ctx.insert("i".to_owned(), ContextValue::Vector(idx.clone()));
        ctx.insert("u".to_owned(), ContextValue::Vector(u.clone()));
        ctx.insert("x".to_owned(), ContextValue::Scalar(0.0));
        ctx.insert("macro_1".to_owned(), ContextValue::Scalar(1.5));
        ctx.insert("macro_2".to_owned(), ContextValue::Scalar(0.75));
        ctx.insert("macro_3".to_owned(), ContextValue::Scalar(40.0));
        let got = compiled.evaluate(8, &ctx).expect("eval golden v3");
        for (ch, expected_arr) in case["outputs"].as_object().unwrap() {
            let expected: Vec<u8> = expected_arr
                .as_array()
                .unwrap()
                .iter()
                .map(|v| v.as_u64().unwrap() as u8)
                .collect();
            assert_eq!(got.get(ch).unwrap(), &expected, "mismatch at t={t} ch={ch}");
        }
    }
}

#[test]
fn golden_effect_program_v2_iterated_exact_bytes() {
    let doc = load_golden();
    let section = &doc["effect_program_v2_iterated"];
    let prog_bytes = serde_json::to_vec(&section["program"]).unwrap();
    let compiled = CompiledEffectV2::compile(&prog_bytes).expect("compile golden v2");

    let u: Vec<f64> = (0..8).map(|i| (i as f64) / 7.0).collect();
    for case in section["evaluations"].as_array().unwrap() {
        let t = case["t"].as_f64().unwrap();
        let mut ctx = HashMap::new();
        ctx.insert("t".to_owned(), ContextValue::Scalar(t));
        ctx.insert("u".to_owned(), ContextValue::Vector(u.clone()));
        ctx.insert("decay".to_owned(), ContextValue::Scalar(0.85));
        let got = compiled.evaluate(8, &ctx).expect("eval golden v2");
        let expected: Vec<u8> = case["outputs"]["pump"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_u64().unwrap() as u8)
            .collect();
        assert_eq!(got["pump"], expected, "v2 mismatch at t={t}");
    }

    // overflow = "error" must reject t = 1.5 (30 > 16 steps)
    let mut err_prog = section["program"].clone();
    err_prog["iteration"]["overflow"] = JsonValue::String("error".to_owned());
    let compiled_err = CompiledEffectV2::compile(&serde_json::to_vec(&err_prog).unwrap()).unwrap();
    let mut ctx = HashMap::new();
    ctx.insert("t".to_owned(), ContextValue::Scalar(1.5));
    ctx.insert("u".to_owned(), ContextValue::Vector(u));
    ctx.insert("decay".to_owned(), ContextValue::Scalar(0.85));
    assert!(compiled_err.evaluate(8, &ctx).is_err());
}

#[test]
fn golden_clip_post_plain_and_signal_chain() {
    let doc = load_golden();
    let section = &doc["clip_post_program"];

    let u: Vec<f64> = (0..8).map(|i| (i as f64) / 7.0).collect();
    let idx: Vec<f64> = (0..8).map(|i| i as f64).collect();
    let mut ctx = HashMap::new();
    ctx.insert("t".to_owned(), ContextValue::Scalar(0.25));
    ctx.insert("i".to_owned(), ContextValue::Vector(idx));
    ctx.insert("n".to_owned(), ContextValue::Scalar(8.0));
    ctx.insert("u".to_owned(), ContextValue::Vector(u));
    ctx.insert(
        "pump".to_owned(),
        ContextValue::Vector(vec![0.0, 40.0, 80.0, 120.0, 160.0, 200.0, 240.0, 255.0]),
    );
    ctx.insert(
        "dimmer".to_owned(),
        ContextValue::Vector(vec![10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0]),
    );
    ctx.insert(
        "ref_pump".to_owned(),
        ContextValue::Vector(vec![100.0, 100.0, 100.0, 100.0, 200.0, 200.0, 200.0, 200.0]),
    );

    let plain = CompiledClipPost::compile(&serde_json::to_vec(&section["plain_program"]).unwrap())
        .expect("compile plain clip post");
    assert!(plain.work_units() > 0);
    let plain_out = plain.evaluate_f64(8, &ctx).expect("eval plain clip post");
    for (ch, expected_arr) in section["plain_outputs"].as_object().unwrap() {
        let got = &plain_out[ch];
        for (i, ev) in expected_arr.as_array().unwrap().iter().enumerate() {
            assert!(
                (got[i] - ev.as_f64().unwrap()).abs() < 1e-5,
                "plain {ch}[{i}]: got {} expected {}",
                got[i],
                ev
            );
        }
    }

    let chain =
        CompiledClipPost::compile(&serde_json::to_vec(&section["signal_chain_program"]).unwrap())
            .expect("compile signal chain clip post");
    let chain_out = chain.evaluate_f64(8, &ctx).expect("eval signal chain");
    let expected_pump = section["signal_chain_outputs"]["pump"].as_array().unwrap();
    for (i, ev) in expected_pump.iter().enumerate() {
        assert!(
            (chain_out["pump"][i] - ev.as_f64().unwrap()).abs() < 1e-5,
            "chain pump[{i}]: got {} expected {}",
            chain_out["pump"][i],
            ev
        );
    }

    // Quantized byte evaluation succeeds and enforces work budget.
    let bytes_out = plain.evaluate(8, &ctx).unwrap();
    assert_eq!(
        bytes_out["dimmer"],
        vec![80, 80, 80, 80, 160, 160, 160, 160]
    );
    assert!(plain.evaluate(9000, &ctx).is_err());
}

#[test]
fn golden_and_adversarial_sandbox_rejections() {
    let names: HashSet<String> = ["x", "y", "i", "_secret"]
        .into_iter()
        .map(str::to_owned)
        .collect();
    let long_depth = format!(
        "{}x{} + {}",
        "(".repeat(20),
        ")".repeat(20),
        vec!["1"; 20].join("+")
    );
    let long_nodes = vec!["x"; 150].join(" + ");
    let call_depth = format!("{}x{}", "sin(".repeat(18), ")".repeat(18));
    let too_long = "x+".repeat(2100) + "x";
    let too_many_lits = vec!["1"; 35].join(" + ");
    let bad_exprs = [
        "",
        "   ",
        "lambda x: x",
        "__import__('os').system('echo hi')",
        "x.__class__",
        "x.__class__.__mro__[1].__subclasses__()",
        "_secret + 1",
        "x[0]",
        "x[0:1]",
        "[i for i in x]",
        "{'a': 1}",
        "{1, 2, 3}",
        "(1, 2)",
        "()",
        "(y := x + 1)",
        "clip(x, a_min=0, a_max=1)",
        "eval('1+1')",
        "exec('pass')",
        "open('/etc/passwd')",
        "min(x, 1)",
        "max(x, 1)",
        "clamp(x, 0, 1)",
        "pow(2, 3, 5)",
        "np.__dict__",
        "x ** 9",
        "x ** y",
        "x ** 1.5",
        "x ** 2 ** 3",
        "x + 1000001",
        "x + 1e7",
        "0x10 + x",
        "'hello'",
        "\"world\"",
        "True",
        "False",
        "None",
        "import os",
        "x; y",
        "x = 1",
        "x << 1",
        "x & 1",
        "sin",
        "sin(1, 2)",
        "(sin)(x)",
        long_depth.as_str(),
        long_nodes.as_str(),
        call_depth.as_str(),
        too_long.as_str(),
        too_many_lits.as_str(),
    ];
    for expr in bad_exprs {
        assert!(
            compile_strict_expression(expr, &names).is_err(),
            "expected strict rejection for: {expr}"
        );
    }

    // Runtime NaN / Inf rejection in ClipPostProgram
    for expr in [
        "sqrt(-1.0 + x * 0)",
        "1.0 / (x * 0.0)",
        "1.0 // 0.0",
        "1.0 % 0.0",
        "log(0.0)",
    ] {
        let json = serde_json::json!({
            "name": "bad_runtime",
            "outputs": { "pump": expr }
        });
        let compiled = CompiledClipPost::compile(&serde_json::to_vec(&json).unwrap()).unwrap();
        let mut ctx = HashMap::new();
        ctx.insert("x".to_owned(), ContextValue::Vector(vec![1.0, 2.0]));
        assert!(
            compiled.evaluate(2, &ctx).is_err(),
            "expected runtime rejection for: {expr}"
        );
    }

    // Work units * fixture_count > 262_144 must reject even when fixture_count <= 8192
    let heavy_expr = "((sin(x) + cos(x)) + (sin(x + 1) + cos(x + 1))) + ((sin(x + 2) + cos(x + 2)) + (sin(x + 3) + cos(x + 3))) + ((sin(x + 4) + cos(x + 4)) + (sin(x + 5) + cos(x + 5)))";
    let heavy_json = serde_json::json!({
        "name": "heavy_post",
        "outputs": { "pump": heavy_expr, "dimmer": heavy_expr, "valve": heavy_expr }
    });
    let heavy = CompiledClipPost::compile(&serde_json::to_vec(&heavy_json).unwrap()).unwrap();
    assert!(heavy.work_units() > 64);
    assert!(heavy.evaluate(8000, &HashMap::new()).is_err());

    // Non-canonical macro key rejected in EffectProgramV3
    let doc = load_golden();
    let mut bad_v3 = doc["effect_program_v3"]["program"].clone();
    bad_v3["macros"][0]["key"] = JsonValue::String("speed".to_owned());
    assert!(CompiledEffectV3::compile(&serde_json::to_vec(&bad_v3).unwrap()).is_err());
}

#[test]
fn strict_limits_allowlist_and_helpers() {
    let limits = ExprLimits::strict();
    assert_eq!(limits.max_nodes, 256);
    assert_eq!(limits.max_depth, 16);
    assert_eq!(limits.max_literals, 32);
    assert_eq!(limits.max_calls, 64);
    assert_eq!(limits.max_pow_exp, 8);
    assert_eq!(STRICT_FUNCTION_NAMES.len(), 22);

    // Deterministic splitmix64 noise matches [0, 1) and rejects out-of-domain / non-finite values.
    let n0 = strict_noise_scalar(0.0).unwrap();
    let n1 = strict_noise_scalar(0.0).unwrap();
    assert_eq!(n0, n1);
    assert!((0.0..1.0).contains(&n0));
    assert!(strict_noise_scalar(f64::NAN).is_err());
    assert!(strict_noise_scalar(1e14).is_err());

    // Vector reductions, gather, conditional, Python modulo, and builtin shadowing check.
    let allowed: HashSet<String> = ["v", "idx", "s"].into_iter().map(str::to_owned).collect();
    let expr = compile_strict_expression(
        "(vsum(gather(v, idx)) + vmean(v) + vmin(v) + vmax(v)) if s > 0 else (-1.0 % 4.0)",
        &allowed,
    )
    .unwrap();
    let mut env = HashMap::new();
    env.insert(
        "v".to_owned(),
        wubaiji_expr::Value::Vec(vec![10.0, 20.0, 30.0]),
    );
    env.insert(
        "idx".to_owned(),
        wubaiji_expr::Value::Vec(vec![2.0, 1.0, 0.0]),
    );
    env.insert("s".to_owned(), wubaiji_expr::Value::Scalar(1.0));
    assert_eq!(
        eval_strict_expression(&expr, &env).unwrap(),
        wubaiji_expr::Value::Scalar(120.0)
    );
    env.insert("s".to_owned(), wubaiji_expr::Value::Scalar(0.0));
    assert_eq!(
        eval_strict_expression(&expr, &env).unwrap(),
        wubaiji_expr::Value::Scalar(3.0)
    );
    env.insert("sin".to_owned(), wubaiji_expr::Value::Scalar(1.0));
    assert!(eval_strict_expression(&expr, &env).is_err());

    // Little-endian f64 buffer decode & glyph sampling.
    let bytes: Vec<u8> = [1.5f64, 2.5f64]
        .iter()
        .flat_map(|v| v.to_le_bytes())
        .collect();
    assert_eq!(
        ContextValue::from_f64_le_bytes(&bytes).unwrap(),
        ContextValue::Vector(vec![1.5, 2.5])
    );
    assert!(ContextValue::from_f64_le_bytes(&[1, 2, 3]).is_err());
    let g = sample_glyph("glyph_i", &[0.5], &[0.5]).unwrap();
    assert_eq!(g, vec![1.0]);
}

#[test]
fn r2_expr_parity_v2_v3_post_and_signal_chain_nan_guards() {
    use wubaiji_expr::{SignalChainStep, run_chain};

    // 1. BUG-PLUG-07: POST_CONTEXT_NAMES includes `duration` (default 1.0 when omitted) + NaN guard in run_chain
    let post_json = serde_json::json!({
        "name": "dur_test",
        "outputs": { "dimmer": "clip(255.0 * (t / duration) + low * 10.0 + x, 0, 255)" },
        "signal_chain": [
            { "kind": "wire_gain", "params": { "gain": 0.5 } },
            { "kind": "clip_smooth", "params": { "mix": 1.0 } }
        ]
    });
    let compiled_post =
        CompiledClipPost::compile(&serde_json::to_vec(&post_json).unwrap()).unwrap();
    let mut post_ctx = HashMap::new();
    post_ctx.insert("t".to_owned(), ContextValue::Scalar(0.5));
    let out_default_dur = compiled_post.evaluate_f64(2, &post_ctx).unwrap();
    post_ctx.insert("duration".to_owned(), ContextValue::Scalar(2.0));
    let out_custom_dur = compiled_post.evaluate_f64(2, &post_ctx).unwrap();
    assert!(out_default_dur["dimmer"][0] > out_custom_dur["dimmer"][0]);

    // Direct run_chain NaN parameter/sample guard never leaks NaN.
    let chained = run_chain(
        &[f64::NAN, 0.5],
        &[
            SignalChainStep::ClipSmooth { mix: f64::NAN },
            SignalChainStep::WireGain { gain: f64::NAN },
            SignalChainStep::SignalLimit {
                lower: 0.8,
                upper: 0.2,
            },
        ],
        "dimmer",
        &HashMap::new(),
    );
    assert!(chained.iter().all(|v| v.is_finite()));

    // 2. BUG-PLUG-09: bpm defaults to 120.0 in V3/V2, boolean default: true/false accepted
    let v3_json = serde_json::json!({
        "kind": "qascade.effect_program",
        "version": 3,
        "name": "bool_and_bpm_v3",
        "macros": [
            { "key": "macro_1", "type": "bool", "default": true, "min_val": 0.0, "max_val": 1.0 },
            { "key": "macro_2", "type": "bool", "default": false, "min_val": 0.0, "max_val": 1.0 },
            { "key": "macro_3", "type": "float", "default": 1.0, "min_val": 0.0, "max_val": 1.0 }
        ],
        "outputs": {
            "dimmer": "clip(bpm * macro_1 + macro_2 * 100.0, 0, 255)",
            "pump": "clip(where(u > 0, 100.0 / u, 0.0), 0, 255)"
        }
    });
    let compiled_v3 = CompiledEffectV3::compile(&serde_json::to_vec(&v3_json).unwrap()).unwrap();
    let mut ctx_v3 = HashMap::new();
    ctx_v3.insert("u".to_owned(), ContextValue::Vector(vec![0.0, 0.5, 1.0]));
    let res_v3 = compiled_v3.evaluate(3, &ctx_v3).unwrap();
    assert_eq!(res_v3["dimmer"], vec![120, 120, 120]);
    assert_eq!(res_v3["pump"], vec![0, 200, 100]);

    // 3. BUG-PLUG-09: V2 exposes k/sim_t/frame_t, enforces scalar state, t-taint, dt/max_steps/states bounds
    let v2_ok = serde_json::json!({
        "kind": "qascade.effect_program",
        "version": 2,
        "name": "iter_env_v2",
        "params": [
            { "key": "flag", "type": "bool", "default": true, "min_val": 0.0, "max_val": 1.0 }
        ],
        "variables": [
            { "name": "frozen_v", "expr": "10.0 * flag" }
        ],
        "iteration": {
            "dt": 0.5,
            "steps": "2",
            "max_steps": 4,
            "overflow": "hold",
            "states": [
                { "name": "acc", "shape": "scalar", "init": "frame_t * 2.0" },
                { "name": "pix", "shape": "fixture", "init": "frozen_v" }
            ],
            "variables": [
                { "name": "step_bonus", "expr": "k + sim_t" }
            ],
            "update": {
                "acc": "acc + step_bonus",
                "pix": "pix + acc"
            }
        },
        "outputs": {
            "dimmer": "clip(pix + bpm - 120.0, 0, 255)"
        }
    });
    let compiled_v2 = CompiledEffectV2::compile(&serde_json::to_vec(&v2_ok).unwrap()).unwrap();
    let mut ctx_v2 = HashMap::new();
    ctx_v2.insert("t".to_owned(), ContextValue::Scalar(1.0));
    // k=0: acc=2, sim_t=0 -> acc'=2, pix'=12; k=1: acc=2, sim_t=0.5 -> acc'=3.5, pix'=14
    let res_v2 = compiled_v2.evaluate(2, &ctx_v2).unwrap();
    assert_eq!(res_v2["dimmer"], vec![14, 14]);

    // Scalar state receiving a vector must fail at runtime
    let v2_bad_scalar = serde_json::json!({
        "kind": "qascade.effect_program",
        "version": 2,
        "name": "bad_scalar_state",
        "iteration": {
            "dt": 0.1,
            "steps": "1",
            "max_steps": 2,
            "overflow": "hold",
            "states": [{ "name": "s", "shape": "scalar", "init": "0.0" }],
            "update": { "s": "u" }
        },
        "outputs": { "dimmer": "s" }
    });
    let compiled_bad_scalar =
        CompiledEffectV2::compile(&serde_json::to_vec(&v2_bad_scalar).unwrap()).unwrap();
    let mut ctx_vec = HashMap::new();
    ctx_vec.insert("u".to_owned(), ContextValue::Vector(vec![0.0, 1.0]));
    assert!(compiled_bad_scalar.evaluate(2, &ctx_vec).is_err());

    // Compile-time rejections: t-taint, dt out of range, max_steps == 0, states empty
    let v2_t_tainted = serde_json::json!({
        "kind": "qascade.effect_program",
        "version": 2,
        "name": "t_tainted",
        "variables": [{ "name": "tv", "expr": "t + 1.0" }],
        "iteration": {
            "dt": 0.1,
            "steps": "1",
            "max_steps": 2,
            "overflow": "hold",
            "states": [{ "name": "s", "shape": "scalar", "init": "tv" }],
            "update": { "s": "s" }
        },
        "outputs": { "dimmer": "s" }
    });
    assert!(CompiledEffectV2::compile(&serde_json::to_vec(&v2_t_tainted).unwrap()).is_err());

    for (dt, max_steps, states) in [
        (
            0.0005,
            2usize,
            serde_json::json!([{"name": "s", "shape": "scalar", "init": "0"}]),
        ),
        (
            11.0,
            2usize,
            serde_json::json!([{"name": "s", "shape": "scalar", "init": "0"}]),
        ),
        (
            0.1,
            0usize,
            serde_json::json!([{"name": "s", "shape": "scalar", "init": "0"}]),
        ),
        (0.1, 2usize, serde_json::json!([])),
    ] {
        let bad = serde_json::json!({
            "kind": "qascade.effect_program",
            "version": 2,
            "name": "bad_bounds",
            "iteration": {
                "dt": dt,
                "steps": "0",
                "max_steps": max_steps,
                "overflow": "hold",
                "states": states,
                "update": if states.as_array().unwrap().is_empty() { serde_json::json!({}) } else { serde_json::json!({"s": "s"}) }
            },
            "outputs": { "dimmer": "0" }
        });
        assert!(CompiledEffectV2::compile(&serde_json::to_vec(&bad).unwrap()).is_err());
    }
}
