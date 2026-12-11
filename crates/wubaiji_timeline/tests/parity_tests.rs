use std::collections::HashMap;
use std::time::Instant;

use serde_json::Value as JsonValue;
use wubaiji_timeline::{
    ClipDoc, ClipFadeConfigDoc, ClipLightTrackingConfigDoc, ClipMetadataDoc, ClipPostConfigDoc,
    ClipSequentialConfigDoc, ClipTimingDoc, CurvePoint, DmxFrameDoc, FixtureInstanceDoc,
    FixtureProfileDoc, GroupOverride, GroupSpec, HoldMode, HydraulicEdge, HydraulicNode,
    HydraulicNodeKind, HydraulicPipeSolver, HydraulicTopology, JetTelemetry, LightTargetSpec,
    LinkPresetKind, LinkRuleSpec, LiveAlcEvaluator, MatrixBlendMode, MatrixSampleChannel,
    PrechargeScheduler, ProjectDocumentDoc, ProjectMetadataDoc, TimelineEvaluator,
    TimelineProgramDoc, TrackDoc, blend_matrix_rgba, catmull_rom_2d, catmull_rom_vec3,
    eval_linker_rule_batch, evaluate_curve_batch, evaluate_curve_batch_bytes,
    evaluate_curve_scalar, group_indices_for_spec, group_members, mirror_positions,
    mix_clips_kernel, motor_force_profile, motor_slew_clamp, normalize_move_in_dry_lead_sec,
    overrides_map_for_clip, parallel_wing_fit, rdp_reduce_vertical, rdp_simplify,
    resample_matrix_rgb_to_luma, trapezoid_position,
};

#[test]
fn bezier_32_subdiv_curve_parity() {
    // Linear identity
    let linear = [
        CurvePoint::linear(0.0, 0.0),
        CurvePoint::linear(255.0, 255.0),
    ];
    assert_eq!(evaluate_curve_scalar(&linear, -10.0), 0.0);
    assert_eq!(evaluate_curve_scalar(&linear, 127.5), 127.5);
    assert_eq!(evaluate_curve_scalar(&linear, 300.0), 255.0);

    // Monotonic cubic Bezier with out-of-order control x handles gets clamped monotonically
    let s_curve = [
        CurvePoint {
            x: 0.0,
            y: 0.0,
            c1x: None,
            c1y: None,
            c2x: Some(128.0),
            c2y: Some(0.0),
        },
        CurvePoint {
            x: 255.0,
            y: 255.0,
            c1x: Some(127.0), // < c2x -> clamped up to c2x by _mono_ctrl_x!
            c1y: Some(255.0),
            c2x: None,
            c2y: None,
        },
    ];
    let ys = evaluate_curve_batch(&s_curve, &[0.0, 64.0, 127.5, 191.0, 255.0]);
    assert_eq!(ys[0], 0.0);
    assert!((ys[2] - 127.5).abs() < 1.0);
    assert!(ys[1] < ys[2] && ys[2] < ys[3]);
    assert_eq!(ys[4], 255.0);

    let xs_bytes: Vec<u8> = [0.0f64, 127.5, 255.0]
        .iter()
        .flat_map(|v| v.to_le_bytes())
        .collect();
    let out_bytes = evaluate_curve_batch_bytes(&linear, &xs_bytes).unwrap();
    assert_eq!(out_bytes, xs_bytes);
    assert!(evaluate_curve_batch_bytes(&linear, &[1, 2, 3]).is_err());
}

#[test]
fn numba_replacement_kernels_rdp_catmull_slew() {
    // Exact fixed expectations from `tests/test_r183_compute_golden.py`
    let pts = [[0.0, 0.0], [1.0, 0.1], [2.0, 0.0], [3.0, 0.0]];
    assert_eq!(rdp_simplify(&pts, 0.5), vec![[0.0, 0.0], [3.0, 0.0]]);
    assert_eq!(rdp_simplify(&pts, 0.0), pts.to_vec());
    assert_eq!(rdp_simplify(&pts[..2], 1.0), pts[..2].to_vec());

    // Vertical RDP from `trajectory_reduce.py`
    let traj = [[0.0, 0.0], [0.5, 0.502], [1.0, 1.0]];
    assert_eq!(
        rdp_reduce_vertical(&traj, 0.005),
        vec![[0.0, 0.0], [1.0, 1.0]]
    );

    // Catmull-Rom 2D open/closed + 3D Barry-Goldman
    let ctrl = [[0.0, 0.0], [1.0, 0.0], [2.0, 0.0]];
    let out = catmull_rom_2d(&ctrl, 2, false);
    assert_eq!(out.len(), 4);
    assert_eq!(out[0], [0.0, 0.0]);
    let out_c = catmull_rom_2d(&ctrl, 3, true);
    assert_eq!(out_c.len(), 9);
    let mid3 = catmull_rom_vec3(
        [0.0, 0.0, 0.0],
        [1.0, 0.0, 0.0],
        [2.0, 0.0, 0.0],
        [3.0, 0.0, 0.0],
        0.5,
        0.5,
    );
    assert!((mid3[0] - 1.5).abs() < 1e-9);

    // Motor slew clamp matching `test_slew_fixed_expectation`
    let (ox, oy) = motor_slew_clamp(&[0.0, 10.0, 20.0], &[0.0, 0.0, 0.0], 5.0).unwrap();
    assert_eq!(ox, vec![0.0, 5.0, 10.0]);
    assert_eq!(oy, vec![0.0, 0.0, 0.0]);
    let (ex, ey) = motor_slew_clamp(&[], &[], 5.0).unwrap();
    assert!(ex.is_empty() && ey.is_empty());
}

#[test]
fn hydraulic_pipe_solver_under_50_microseconds() {
    // 1 pump -> 2 manifolds -> 16 nozzles (19 nodes, 18 edges)
    let mut nodes = vec![HydraulicNode::new("pump_main", HydraulicNodeKind::Pump)];
    let mut edges = Vec::new();
    for m in 0..2 {
        let mid = format!("manifold_{m}");
        nodes.push(HydraulicNode::new(mid.clone(), HydraulicNodeKind::Manifold));
        edges.push(HydraulicEdge {
            source_id: "pump_main".to_owned(),
            target_id: mid.clone(),
            resistance: 0.04,
            elevation_m: 0.5,
            length_m: 2.0,
        });
        for k in 0..8 {
            let nid = format!("nozzle_{m}_{k}");
            nodes.push(HydraulicNode::new(nid.clone(), HydraulicNodeKind::Nozzle));
            edges.push(HydraulicEdge {
                source_id: mid.clone(),
                target_id: nid,
                resistance: 0.05,
                elevation_m: 0.2,
                length_m: 1.5,
            });
        }
    }
    let topo = HydraulicTopology::new(nodes, &edges);
    let n = topo.node_count();
    let mut solver = HydraulicPipeSolver::new(topo);
    let mut pump_cmds = vec![0.0; n];
    pump_cmds[0] = 1.0;
    let valve_openings = vec![1.0; n];
    let mut dense_out = vec![(0.0, 0.0, 0.0, 0.0); n];

    // Warm up and verify physics
    for _ in 0..40 {
        solver.solve_dense(&pump_cmds, &valve_openings, 0.025, &mut dense_out);
    }
    assert!(dense_out[0].0 > 1.0);
    assert!(
        dense_out[n - 1].2 > 1.0,
        "nozzle must have positive jet height"
    );

    // Benchmark 2000 ticks -> assert < 0.05ms (50us) per tick
    let t0 = Instant::now();
    for _ in 0..2000 {
        solver.solve_dense(&pump_cmds, &valve_openings, 0.025, &mut dense_out);
    }
    let avg_us = t0.elapsed().as_secs_f64() * 1.0e6 / 2000.0;
    assert!(
        avg_us < 50.0,
        "hydraulic solver average tick took {avg_us:.2}us (must be < 50us)"
    );
}

#[test]
fn precharge_0ms_and_light_tracking_max_brightness_zero() {
    // R131: precharge_lead_ms == 0.0 must NEVER coerce to 1000.0ms or fire before clip_start!
    let mut clip = ClipDoc {
        id: "precharge_zero".to_owned(),
        timing: ClipTimingDoc {
            start_time: 2.0,
            duration: 2.0,
            ..ClipTimingDoc::default()
        },
        post: ClipPostConfigDoc {
            precharge_enabled: true,
            precharge_lead_ms: 0.0,
            precharge_level: 13,
            ..ClipPostConfigDoc::default()
        },
        ..ClipDoc::default()
    };
    let mut sched = PrechargeScheduler::new();
    sched.register(&clip, &[(1, 1)]);
    assert!(sched.tick(1.5).is_empty(), "0ms lead must not fire at 1.5s");
    assert!(
        sched.tick(1.999).is_empty(),
        "0ms lead must not fire at 1.999s"
    );
    assert!(
        sched.tick(2.0).is_empty(),
        "0ms lead must not fire at clip_start"
    );

    // Non-zero lead (500ms) DOES fire inside [1.5, 2.0)
    clip.id = "precharge_500ms".to_owned();
    clip.post.precharge_lead_ms = 500.0;
    sched.register(&clip, &[(1, 1)]);
    assert!(sched.tick(1.4).is_empty());
    assert_eq!(sched.tick(1.6), vec![(1, 0, 13)]);

    // EDGE-03: light_tracking.max_brightness == 0 keeps RGBW strictly at 0 even when pump = 255!
    let mut frame_data = vec![0u8; 512];
    frame_data[0] = 255; // pump = 255 >= threshold 128
    frame_data[1] = 200; // R
    frame_data[2] = 200; // G
    frame_data[3] = 200; // B
    frame_data[4] = 200; // W
    let doc = ProjectDocumentDoc {
        fixture_profiles: vec![FixtureProfileDoc {
            id: "fp1".to_owned(),
            name: "JetRGBW".to_owned(),
            channel_count: 5,
            channels: vec![
                "pump".to_owned(),
                "R".to_owned(),
                "G".to_owned(),
                "B".to_owned(),
                "W".to_owned(),
            ],
            ..FixtureProfileDoc::default()
        }],
        fixtures: vec![FixtureInstanceDoc {
            id: "fx1".to_owned(),
            def_id: "fp1".to_owned(),
            universe: 1,
            start_channel: 1,
            ..FixtureInstanceDoc::default()
        }],
        tracks: vec![TrackDoc {
            id: "tr1".to_owned(),
            clips: vec![ClipDoc {
                id: "lt_zero".to_owned(),
                frames: vec![DmxFrameDoc {
                    universe: 1,
                    timestamp: 0.0,
                    data: frame_data,
                }],
                active_channels_by_universe: HashMap::from([(1, vec![1, 2, 3, 4, 5])]),
                timing: ClipTimingDoc {
                    start_time: 0.0,
                    duration: 2.0,
                    ..ClipTimingDoc::default()
                },
                light_tracking: ClipLightTrackingConfigDoc {
                    enabled: true,
                    source: "pump".to_owned(),
                    threshold: 128,
                    attack: 0.05,
                    release: 0.1,
                    color: "#FF0000".to_owned(),
                    max_brightness: 0,
                },
                ..ClipDoc::default()
            }],
            ..TrackDoc::default()
        }],
        ..ProjectDocumentDoc::default()
    };

    // Roundtrip via msgpack to also verify deserialize_lt_max_brightness preserves 0!
    let mp = rmp_serde::to_vec_named(&doc).unwrap();
    let mut ev = TimelineEvaluator::new();
    ev.load_document_msgpack(&mp).unwrap();
    let out = ev.evaluate_at(0.5).unwrap();
    let u1 = out[&1];
    assert_eq!(u1[0], 255, "pump remains 255");
    assert_eq!(
        &u1[1..5],
        &[0, 0, 0, 0],
        "max_brightness=0 must keep RGBW off"
    );

    // LiveAlcEvaluator also honors max_dimmer == 0.0
    let mut alc = LiveAlcEvaluator::new(vec![LightTargetSpec {
        light_id: "l1".to_owned(),
        nozzle_id: "n1".to_owned(),
        light_pos: [0.0, 0.0, 0.0],
        track_height_ratio: 0.72,
        min_dimmer: 0.0,
        max_dimmer: 0.0,
        attack_s: 0.05,
        release_s: 0.1,
        pan_range_deg: 540.0,
        tilt_range_deg: 270.0,
        min_active_height_m: 0.15,
    }]);
    let mut jets = HashMap::new();
    jets.insert(
        "n1".to_owned(),
        JetTelemetry {
            nozzle_id: "n1".to_owned(),
            base_pos: [1.0, 0.0, 0.0],
            height_m: 5.0,
            tilt_deg: 0.0,
            azimuth_deg: 0.0,
            active_ratio: 1.0,
        },
    );
    let alc_res = alc.evaluate(&jets, 0.025);
    assert_eq!(alc_res["l1"].dimmer_dmx, 0);
}

#[test]
fn hold_mode_consumption_rewind_move_in_dry_and_parallel_bake_determinism() {
    // Track 1: move_in_dry=true, lead=0.6s, Clip A [0..1] hold_mode=last_frame on ch1 (motor_x=200),
    //          Clip B [2..3] on ch1 (motor_x=50) overtakes Clip A at t=2..3 and releases after t=3.
    let mut f_a = vec![0u8; 512];
    f_a[0] = 200; // motor_x
    f_a[1] = 180; // pump
    let mut f_b = vec![0u8; 512];
    f_b[0] = 50; // motor_x
    f_b[1] = 255; // pump

    let doc = ProjectDocumentDoc {
        fixture_profiles: vec![FixtureProfileDoc {
            id: "fp".to_owned(),
            name: "JetMotor".to_owned(),
            channel_count: 2,
            channels: vec!["motor_x".to_owned(), "pump".to_owned()],
            ..FixtureProfileDoc::default()
        }],
        fixtures: vec![FixtureInstanceDoc {
            id: "fx".to_owned(),
            def_id: "fp".to_owned(),
            universe: 1,
            start_channel: 1,
            ..FixtureInstanceDoc::default()
        }],
        tracks: vec![TrackDoc {
            id: "tr1".to_owned(),
            move_in_dry: true,
            move_in_dry_lead_sec: 10.0, // clamped to 5.0
            clips: vec![
                ClipDoc {
                    id: "clip_a".to_owned(),
                    frames: vec![DmxFrameDoc {
                        universe: 1,
                        timestamp: 0.0,
                        data: f_a,
                    }],
                    active_channels_by_universe: HashMap::from([(1, vec![1, 2])]),
                    timing: ClipTimingDoc {
                        start_time: 1.0,
                        duration: 1.0,
                        hold_mode: HoldMode::LastFrame,
                        ..ClipTimingDoc::default()
                    },
                    ..ClipDoc::default()
                },
                ClipDoc {
                    id: "clip_b".to_owned(),
                    frames: vec![DmxFrameDoc {
                        universe: 1,
                        timestamp: 0.0,
                        data: f_b,
                    }],
                    active_channels_by_universe: HashMap::from([(1, vec![1, 2])]),
                    timing: ClipTimingDoc {
                        start_time: 3.0,
                        duration: 1.0,
                        ..ClipTimingDoc::default()
                    },
                    metadata: ClipMetadataDoc {
                        trajectories: HashMap::from([(
                            "1:3".to_owned(),
                            vec![(0.0, JsonValue::from(10.0)), (1.0, JsonValue::from(110.0))],
                        )]),
                        ..ClipMetadataDoc::default()
                    },
                    ..ClipDoc::default()
                },
            ],
            ..TrackDoc::default()
        }],
        ..ProjectDocumentDoc::default()
    };

    assert_eq!(normalize_move_in_dry_lead_sec(10.0), 5.0);
    assert_eq!(normalize_move_in_dry_lead_sec(0.001), 0.05);
    assert_eq!(normalize_move_in_dry_lead_sec(f64::NAN), 0.6);

    let mut ev = TimelineEvaluator::new();
    ev.load_document(doc).unwrap();

    // Before clip_a starts (t=0.5), move_in_dry ramps motor_x toward 200 without opening pump!
    let pre = ev.evaluate_at(0.5).unwrap();
    assert!(pre[&1][0] > 128 && pre[&1][0] < 200);
    assert_eq!(pre[&1][1], 0, "move_in_dry must keep pump dry (0)");

    // During clip_a hold (t=2.5), motor_x holds 200
    assert_eq!(ev.evaluate_at(2.5).unwrap()[&1][0], 200);
    // During clip_b (t=3.5), clip_b wins motor_x=50 AND trajectory overlay writes ch3=60
    let during_b = ev.evaluate_at(3.5).unwrap();
    assert_eq!(during_b[&1][0], 50);
    assert_eq!(during_b[&1][2], 60);

    // Preview render_at does not break playback rewind/consumption invariants
    let preview = ev.render_at(1.5).unwrap();
    assert_eq!(preview[&1][0], 200);

    // Parallel bake determinism across chunks with 256-frame LEAD_IN causality!
    let (baked1, sha1) = ev.bake_range(0.0, 10.0, 40.0, Some(&[1])).unwrap();
    let (baked2, sha2) = ev.bake_range(0.0, 10.0, 40.0, Some(&[1])).unwrap();
    assert_eq!(sha1, sha2);
    assert_eq!(baked1[&1], baked2[&1]);
    assert_eq!(baked1[&1].len(), 401 * 512);

    // Compare parallel bake byte-for-byte against fresh serial playback!
    ev.reset_consumption();
    let mut serial = Vec::with_capacity(401 * 512);
    for idx in 0..=400 {
        let t = (idx as f64) / 40.0;
        let frame = ev.evaluate_at(t).unwrap();
        serial.extend_from_slice(&frame[&1]);
    }
    for frame_i in 0..=400 {
        let lo = frame_i * 512;
        let hi = lo + 512;
        assert_eq!(
            &baked1[&1][lo..hi],
            &serial[lo..hi],
            "parallel bake_range with 256-frame LEAD_IN must match serial byte-for-byte at frame {frame_i} (t={:.4})",
            (frame_i as f64) / 40.0
        );
    }
}

#[test]
fn fade_groups_overrides_wings_compression_and_dsp_kernels() {
    // Group spec modes + later-wins overrides
    let odd = group_indices_for_spec(
        &GroupSpec {
            mode: "odd".to_owned(),
            ..GroupSpec::default()
        },
        6,
    );
    assert_eq!(odd.into_iter().collect::<Vec<_>>(), vec![1, 3, 5]);
    let stride = group_indices_for_spec(
        &GroupSpec {
            mode: "stride".to_owned(),
            start: 2,
            end: 6,
            take: 2,
            gap: 1,
        },
        7,
    );
    assert_eq!(stride.into_iter().collect::<Vec<_>>(), vec![2, 3, 5, 6]);
    let ov = overrides_map_for_clip(
        &[
            GroupOverride {
                spec: GroupSpec {
                    mode: "range".to_owned(),
                    start: 1,
                    end: 4,
                    ..GroupSpec::default()
                },
                direction: "ltr".to_owned(),
            },
            GroupOverride {
                spec: GroupSpec {
                    mode: "range".to_owned(),
                    start: 3,
                    end: 4,
                    ..GroupSpec::default()
                },
                direction: "rtl".to_owned(),
            },
        ],
        4,
    );
    assert_eq!(ov[&0], "ltr");
    assert_eq!(ov[&2], "rtl");

    // Wings interleave & mirror
    assert_eq!(
        group_members(&[0, 1, 2, 3, 4, 5], 2, 1, true),
        vec![1, 3, 5]
    );
    assert_eq!(
        mirror_positions(&[0.0, 0.5, 1.0], 1, true),
        vec![1.0, 0.5, 0.0]
    );
    assert_eq!(
        mirror_positions(&[0.0, 0.5, 1.0], 0, true),
        vec![0.0, 0.5, 1.0]
    );

    // R166 parallel wing compression (delay=3 + fade=2 > dur=1 -> delay=0.6, fade=0.4)
    let (d, f) = parallel_wing_fit(1.0, 3.0, 2.0);
    assert!((d - 0.6).abs() < 1e-9 && (f - 0.4).abs() < 1e-9);

    // Trapezoidal motor force profile
    let (a, c, dec) = motor_force_profile("natural", 0.2, 0.6, 0.2).unwrap();
    assert!((trapezoid_position(0.0, a, c, dec) - 0.0).abs() < 1e-9);
    assert!((trapezoid_position(0.5, a, c, dec) - 0.5).abs() < 1e-9);
    assert!((trapezoid_position(1.0, a, c, dec) - 1.0).abs() < 1e-9);

    // Directional grouped clip fades end-to-end
    let mut f_all = vec![0u8; 512];
    for slot in &mut f_all[0..4] {
        *slot = 200;
    }
    let dir_doc = ProjectDocumentDoc {
        fixture_profiles: vec![FixtureProfileDoc {
            id: "p1".to_owned(),
            channel_count: 1,
            channels: vec!["pump".to_owned()],
            ..FixtureProfileDoc::default()
        }],
        fixtures: (0..4)
            .map(|i| FixtureInstanceDoc {
                id: format!("f{i}"),
                def_id: "p1".to_owned(),
                universe: 1,
                start_channel: (i + 1) as u16,
                pos_x: (i as f64) * 10.0,
                ..FixtureInstanceDoc::default()
            })
            .collect(),
        tracks: vec![TrackDoc {
            id: "t1".to_owned(),
            clips: vec![ClipDoc {
                id: "c_dir".to_owned(),
                frames: vec![DmxFrameDoc {
                    universe: 1,
                    timestamp: 0.0,
                    data: f_all,
                }],
                active_channels_by_universe: HashMap::from([(1, vec![1, 2, 3, 4])]),
                timing: ClipTimingDoc {
                    start_time: 0.0,
                    duration: 2.0,
                    ..ClipTimingDoc::default()
                },
                fade: ClipFadeConfigDoc {
                    fade_in: 0.5,
                    fade_in_direction: "ltr".to_owned(),
                    fade_direction_edge: "in".to_owned(),
                    ..ClipFadeConfigDoc::default()
                },
                sequential: ClipSequentialConfigDoc {
                    fade_groups: 2,
                    fade_group_sequence_mode: "sequential".to_owned(),
                    seq_delay_in: 0.5,
                    fade_group_mirror: true,
                    ..ClipSequentialConfigDoc::default()
                },
                ..ClipDoc::default()
            }],
            ..TrackDoc::default()
        }],
        ..ProjectDocumentDoc::default()
    };
    let mut ev = TimelineEvaluator::new();
    ev.load_document(dir_doc).unwrap();
    let early = ev.evaluate_at(0.2).unwrap()[&1];
    assert!(
        early[0] > early[2],
        "first sequential batch leads second batch"
    );

    // Mix clips kernel + 2D matrix blend/resample + TrackLinker DSP batch kernel
    let (mixed, active) = mix_clips_kernel(
        &[200.0, 100.0, 150.0, 120.0],
        &[1, 1, 1, 1],
        &[100.0, 100.0, 100.0, 100.0],
        2,
        2,
        0.5,
    )
    .unwrap();
    assert_eq!(active, vec![1, 1]);
    assert_eq!(mixed[0], 225); // primary 200 (delta 100) + 0.5 * 50 = 225
    assert_eq!(mixed[1], 120); // primary 120 (delta 20) + 0.5 * 0 = 120

    let mut dst = vec![0, 0, 0, 255, 100, 100, 100, 255];
    let src = vec![200, 100, 50, 255, 50, 50, 50, 255];
    blend_matrix_rgba(&mut dst, &src, 2, 1, MatrixBlendMode::Add, 1.0).unwrap();
    assert_eq!(&dst[0..3], &[200, 100, 50]);
    assert_eq!(&dst[4..7], &[150, 150, 150]);

    let rgb = vec![255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255];
    let luma = resample_matrix_rgb_to_luma(
        &rgb,
        2,
        2,
        2,
        2,
        MatrixSampleChannel::Red,
        1.0,
        1.0,
        1.0,
        false,
    )
    .unwrap();
    assert_eq!(luma, vec![1.0, 0.0, 0.0, 1.0]);

    let rules = vec![
        LinkRuleSpec {
            preset: LinkPresetKind::MotorPumpCosine,
            params: HashMap::from([("cutoff".to_owned(), 64.0), ("max_pump".to_owned(), 255.0)]),
            normalize_parked_motor: true,
        },
        LinkRuleSpec {
            preset: LinkPresetKind::VarioPumpLinear,
            params: HashMap::new(),
            normalize_parked_motor: false,
        },
    ];
    let dsp = eval_linker_rule_batch(&rules, &[0.5, 0.0], &[]).unwrap();
    assert!(
        (dsp[0] - 255.0).abs() < 1e-6,
        "parked 0.5 normalized to 128 -> max pump"
    );
    assert!(
        (dsp[1] - 255.0).abs() < 1e-6,
        "vario linear default inverted: 0 -> 255"
    );
}

#[test]
fn msgpack_ingestion_effect_v3_and_post_filters_end_to_end() {
    let v3_program = serde_json::json!({
        "kind": "qascade.effect_program",
        "version": 3,
        "name": "test_v3_timeline",
        "macros": [
            {"key": "macro_1", "label": "PumpGain", "default": 1.0, "min": 0.0, "max": 2.0},
            {"key": "macro_2", "label": "Speed", "default": 1.0, "min": 0.1, "max": 4.0},
            {"key": "macro_3", "label": "Center", "default": 200.0, "min": 0.0, "max": 255.0}
        ],
        "outputs": {
            "pump": "clip(200.0 * macro_1, 0, 255)",
            "motor_x": "clip(macro_3, 0, 255)"
        }
    });
    let post_prog = serde_json::json!({
        "name": "boost_pump",
        "enabled": true,
        "outputs": {
            "pump": "clip(pump + 20.0, 0, 255)"
        }
    });

    let doc = ProjectDocumentDoc {
        fixture_profiles: vec![FixtureProfileDoc {
            id: "fp_v3".to_owned(),
            name: "JetMotor".to_owned(),
            channel_count: 2,
            channels: vec!["motor_x".to_owned(), "pump".to_owned()],
            motor_ranges: HashMap::from([("motor_x".to_owned(), [0.0, 180.0])]),
            ..FixtureProfileDoc::default()
        }],
        fixtures: vec![FixtureInstanceDoc {
            id: "fx_1".to_owned(),
            def_id: "fp_v3".to_owned(),
            universe: 1,
            start_channel: 1,
            ..FixtureInstanceDoc::default()
        }],
        tracks: vec![TrackDoc {
            id: "tr_v3".to_owned(),
            clips: vec![ClipDoc {
                id: "clip_v3".to_owned(),
                clip_universes: vec![1],
                active_channels_by_universe: HashMap::from([(1, vec![1, 2])]),
                timing: ClipTimingDoc {
                    start_time: 0.0,
                    duration: 2.0,
                    ..ClipTimingDoc::default()
                },
                post: ClipPostConfigDoc {
                    pump_master_scale: 0.5,
                    motor_limit_scale: 0.5,
                    motor_speed_limit_dps: 60.0,
                    motor_force_preset: "smooth".to_owned(),
                    post_process_programs: vec![post_prog],
                    ..ClipPostConfigDoc::default()
                },
                effect: wubaiji_timeline::ClipEffectRefDoc {
                    effect_program_v3: Some(v3_program),
                    ..wubaiji_timeline::ClipEffectRefDoc::default()
                },
                ..ClipDoc::default()
            }],
            ..TrackDoc::default()
        }],
        ..ProjectDocumentDoc::default()
    };

    // Round-trip through MessagePack bytes (`load_document_msgpack`)
    let msgpack_bytes = rmp_serde::to_vec_named(&doc).unwrap();
    let mut ev = TimelineEvaluator::new();
    ev.load_document_msgpack(&msgpack_bytes).unwrap();

    // First frame: pump = clip(200 + 20) * 0.5 = 110; motor_x limited around 128 -> 128 + (200-128)*0.5 = 164
    let f0 = ev.evaluate_at(0.1).unwrap()[&1];
    assert_eq!(f0[1], 110);
    assert_eq!(f0[0], 164);

    // Rewind resets internal state deterministically
    let f0_again = ev.evaluate_at(0.1).unwrap()[&1];
    assert_eq!(f0_again[0], f0[0]);
    assert_eq!(f0_again[1], f0[1]);
}

#[test]
fn evaluate_at_with_mask_returns_sparse_masks_and_omits_inactive_universes() {
    let mut f1 = vec![0u8; 512];
    f1[0] = 180;
    let mut f2 = vec![0u8; 512];
    f2[5] = 210;

    let doc = ProjectDocumentDoc {
        tracks: vec![TrackDoc {
            id: "tr_multi".to_owned(),
            clips: vec![
                ClipDoc {
                    id: "c_u1".to_owned(),
                    frames: vec![DmxFrameDoc {
                        universe: 1,
                        timestamp: 0.0,
                        data: f1,
                    }],
                    clip_universes: vec![1],
                    active_channels_by_universe: HashMap::from([(1, vec![1])]),
                    timing: ClipTimingDoc {
                        start_time: 0.0,
                        duration: 4.0,
                        ..ClipTimingDoc::default()
                    },
                    ..ClipDoc::default()
                },
                ClipDoc {
                    id: "c_u2".to_owned(),
                    frames: vec![DmxFrameDoc {
                        universe: 2,
                        timestamp: 0.0,
                        data: f2,
                    }],
                    clip_universes: vec![2],
                    active_channels_by_universe: HashMap::from([(2, vec![6])]),
                    timing: ClipTimingDoc {
                        start_time: 0.0,
                        duration: 2.0,
                        ..ClipTimingDoc::default()
                    },
                    ..ClipDoc::default()
                },
            ],
            ..TrackDoc::default()
        }],
        ..ProjectDocumentDoc::default()
    };

    let mut ev = TimelineEvaluator::new();
    ev.load_document(doc).unwrap();

    // At t=1.0: both U1 (ch1 only) and U2 (ch6 only) are active with sparse masks.
    let at1 = ev.evaluate_at_with_mask(1.0).unwrap();
    assert_eq!(at1.len(), 2);
    let (u1_vals, u1_mask) = at1[&1];
    assert_eq!(u1_vals[0], 180);
    assert_eq!(u1_mask[0], 1);
    assert_eq!(u1_mask[1], 0);
    assert_eq!(u1_mask.iter().filter(|&&b| b != 0).count(), 1);
    let (u2_vals, u2_mask) = at1[&2];
    assert_eq!(u2_vals[5], 210);
    assert_eq!(u2_mask[5], 1);
    assert_eq!(u2_mask[0], 0);
    assert_eq!(u2_mask.iter().filter(|&&b| b != 0).count(), 1);

    // At t=3.0: U2 clip has ended -> U2 MUST be omitted so PlaybackService clears U2!
    let at3 = ev.evaluate_at_with_mask(3.0).unwrap();
    assert_eq!(at3.len(), 1);
    assert!(at3.contains_key(&1));
    assert!(!at3.contains_key(&2));

    // At t=5.0: all clips ended -> empty map!
    let at5 = ev.evaluate_at_with_mask(5.0).unwrap();
    assert!(at5.is_empty());
}

#[test]
fn bug_core_11_empty_active_program_does_not_fall_back_to_root_tracks() {
    let mut frame_data = vec![0u8; 512];
    frame_data[0] = 222;
    let root_track = TrackDoc {
        id: "tr_root".to_owned(),
        clips: vec![ClipDoc {
            id: "c_root".to_owned(),
            frames: vec![DmxFrameDoc {
                universe: 1,
                timestamp: 0.0,
                data: frame_data,
            }],
            clip_universes: vec![1],
            active_channels_by_universe: HashMap::from([(1, vec![1])]),
            timing: ClipTimingDoc {
                start_time: 0.0,
                duration: 4.0,
                ..ClipTimingDoc::default()
            },
            ..ClipDoc::default()
        }],
        ..TrackDoc::default()
    };

    // When active program exists with empty tracks, must NOT fall back to root doc.tracks!
    let empty_prog_doc = ProjectDocumentDoc {
        metadata: ProjectMetadataDoc {
            current_program_id: "prog_empty".to_owned(),
            ..ProjectMetadataDoc::default()
        },
        tracks: vec![root_track.clone()],
        programs: vec![TimelineProgramDoc {
            id: "prog_empty".to_owned(),
            name: "Empty Program".to_owned(),
            light_enabled: Some(true),
            tracks: vec![],
        }],
        ..ProjectDocumentDoc::default()
    };
    let mut ev = TimelineEvaluator::new();
    ev.load_document(empty_prog_doc).unwrap();
    let active = ev.evaluate_at_with_mask(1.0).unwrap();
    assert!(
        active.is_empty(),
        "empty active program must not inherit root doc.tracks"
    );

    // Legacy document with NO programs still uses root doc.tracks.
    let legacy_doc = ProjectDocumentDoc {
        tracks: vec![root_track],
        programs: vec![],
        ..ProjectDocumentDoc::default()
    };
    ev.load_document(legacy_doc).unwrap();
    let legacy_out = ev.evaluate_at(1.0).unwrap();
    assert_eq!(legacy_out[&1][0], 222);
}
