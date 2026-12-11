//! Comprehensive parity, golden-vector, interlock latency, and loopback UDP pacer tests.

use std::net::UdpSocket;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use wubaiji_dmx::{
    ARTNET_DMX_PACKET_LEN, ARTNET_POLL_PACKET_LEN, DMX_CHANNELS, DmxError, DmxLayerId,
    DmxMixerEngine, InterlockState, OutputPacer, OutputUniverseRoute, RouteProtocol,
    SACN_DMX_PACKET_LEN, SNTC_PACKET_LEN, SafetyInterlockEngine, SafetyInterlockRule,
    SntcClockState, apply_grand_master, apply_grand_master_512, build_idle_defaults,
    encode_artnet_dmx, encode_artnet_dmx_padded, encode_artnet_poll, encode_artnet_poll_with,
    encode_beyond_sntc, encode_beyond_sntc_with, encode_sacn_dmx, encode_sacn_dmx_slice,
    encode_sntc_clock_frame, idle_default_for_channel, is_stale_sacn_sequence,
    motor_8bit_to_16bit_pair, next_artnet_sequence, next_sacn_sequence, parse_artnet_dmx,
    parse_beyond_sntc, parse_sacn_dmx, sacn_multicast_ipv4,
};

fn sparse_frame(entries: &[(usize, u8)]) -> ([u8; DMX_CHANNELS], [u8; DMX_CHANNELS]) {
    let mut data = [0u8; DMX_CHANNELS];
    let mut mask = [0u8; DMX_CHANNELS];
    for &(ch, val) in entries {
        data[ch] = val;
        mask[ch] = 1;
    }
    (data, mask)
}

fn decode_hex(hex: &str) -> Vec<u8> {
    assert_eq!(hex.len() % 2, 0);
    (0..hex.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).expect("valid hex byte"))
        .collect()
}

fn contracts_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("golden_baselines")
        .join("contracts")
}

// =========================================================================
// Pure helper parity tests
// =========================================================================

#[test]
fn grand_master_qlc_half_up_rounding_and_passthrough() {
    let input: Vec<u8> = (0u8..=255).collect();
    assert_eq!(apply_grand_master(&input, 1.0), input);
    assert_eq!(apply_grand_master(&input, 1.5), input);
    assert_eq!(apply_grand_master(&input, -0.1), input);
    assert_eq!(apply_grand_master(&input, f64::NAN), input);
    assert_eq!(apply_grand_master(&input, f64::INFINITY), input);
    assert_eq!(apply_grand_master(&input, 0.0), vec![0u8; 256]);

    // Half-up floor(v * 0.5 + 0.5), explicitly NOT banker's rounding (e.g. 77 * 0.5 -> 39, 1 -> 1, 2 -> 1).
    let sample = [0u8, 1, 2, 3, 77, 88, 127, 128, 255];
    assert_eq!(
        apply_grand_master(&sample, 0.5),
        vec![0, 1, 1, 2, 39, 44, 64, 64, 128]
    );

    let mut frame = [0u8; DMX_CHANNELS];
    frame[0] = 77;
    frame[1] = 255;
    let scaled = apply_grand_master_512(&frame, 0.5);
    assert_eq!(scaled[0], 39);
    assert_eq!(scaled[1], 128);
}

#[test]
fn motor_8bit_to_16bit_pair_exact_parity() {
    assert_eq!(motor_8bit_to_16bit_pair(0.0), (0, 0));
    assert_eq!(motor_8bit_to_16bit_pair(-5.0), (0, 0));
    assert_eq!(motor_8bit_to_16bit_pair(f64::NAN), (0, 0));
    assert_eq!(motor_8bit_to_16bit_pair(128.0), (128, 0));
    assert_eq!(motor_8bit_to_16bit_pair(128.5), (128, 128));
    assert_eq!(motor_8bit_to_16bit_pair(254.0), (254, 0));
    assert_eq!(motor_8bit_to_16bit_pair(255.0), (255, 255));
    assert_eq!(motor_8bit_to_16bit_pair(300.0), (255, 255));
    // Verify banker's rounding match with Python `round(logical * 256.0)`.
    assert_eq!(motor_8bit_to_16bit_pair(1.5 / 256.0), (0, 2));
    assert_eq!(motor_8bit_to_16bit_pair(2.5 / 256.0), (0, 2));
}

#[test]
fn idle_defaults_match_motor_and_function_zero_rules() {
    assert_eq!(idle_default_for_channel("motor_x", None), Some(128));
    assert_eq!(idle_default_for_channel("motor_y", Some(0)), Some(128));
    assert_eq!(idle_default_for_channel("motor_z", None), Some(128));
    assert_eq!(idle_default_for_channel("motor_z", Some(0)), Some(0));
    assert_eq!(idle_default_for_channel("motor_z", Some(64)), Some(64));
    assert_eq!(idle_default_for_channel("motor_x_fine", Some(99)), Some(0));
    assert_eq!(idle_default_for_channel("motor_y_fine", None), Some(0));
    assert_eq!(idle_default_for_channel("motor_z_fine", None), Some(0));
    // function_* == 0 is a metadata sentinel and MUST NOT be registered.
    assert_eq!(idle_default_for_channel("function_2", None), None);
    assert_eq!(idle_default_for_channel("function_2", Some(0)), None);
    assert_eq!(idle_default_for_channel("function_2", Some(42)), Some(42));
    assert_eq!(idle_default_for_channel("dimmer", Some(255)), None);

    let (vals, mask) = build_idle_defaults(&[
        (0, "motor_z", Some(0)),
        (1, "motor_z_fine", None),
        (2, "motor_x", None),
        (3, "function_2", Some(0)),
        (4, "function_3", Some(75)),
    ]);
    assert_eq!((vals[0], mask[0]), (0, 1));
    assert_eq!((vals[1], mask[1]), (0, 1));
    assert_eq!((vals[2], mask[2]), (128, 1));
    assert_eq!((vals[3], mask[3]), (0, 0));
    assert_eq!((vals[4], mask[4]), (75, 1));
}

// =========================================================================
// 15-layer DmxMixerEngine parity tests
// =========================================================================

#[test]
fn mixer_layer_registry_has_all_15_names() {
    assert_eq!(DmxLayerId::ALL.len(), 15);
    for (idx, layer) in DmxLayerId::ALL.iter().enumerate() {
        assert_eq!(layer.index(), idx);
        assert_eq!(layer.as_str().parse::<DmxLayerId>().unwrap(), *layer);
    }
    assert!(matches!(
        "nonexistent".parse::<DmxLayerId>(),
        Err(DmxError::InvalidLayer(_))
    ));
}

#[test]
fn mixer_base_ltp_precedence_and_explicit_zero() {
    let mut mixer = DmxMixerEngine::new();
    let (def_v, def_m) = build_idle_defaults(&[(0, "motor_x", None), (1, "motor_y", None)]);
    mixer.set_idle_defaults(1, &def_v, &def_m);

    // Submitted in reverse priority order; BASE hierarchy fader < programmer < tester < linker still holds.
    let (d_link, m_link) = sparse_frame(&[(3, 240)]);
    let (d_test, m_test) = sparse_frame(&[(2, 190), (3, 190)]);
    let (d_prog, m_prog) = sparse_frame(&[(1, 0), (2, 120), (3, 120)]); // explicit zero on ch 1!
    let (d_fade, m_fade) = sparse_frame(&[(0, 50), (1, 150), (2, 50), (3, 50)]);
    mixer
        .submit_layer(DmxLayerId::Linker, 1, &d_link, &m_link, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::Tester, 1, &d_test, &m_test, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &d_prog, &m_prog, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::Fader, 1, &d_fade, &m_fade, 1.0, None)
        .unwrap();

    let (virt, phys) = mixer.mix_universe(1);
    assert_eq!(&virt[0..4], &[50, 0, 190, 240]);
    assert_eq!(virt, phys);

    let owners = mixer.channel_owners(1);
    assert_eq!(owners[0], vec![DmxLayerId::Fader]);
    assert_eq!(owners[1], vec![DmxLayerId::Fader, DmxLayerId::Programmer]);
    assert_eq!(
        owners[3],
        vec![
            DmxLayerId::Fader,
            DmxLayerId::Programmer,
            DmxLayerId::Tester,
            DmxLayerId::Linker
        ]
    );
    assert!(owners[10].is_empty());
}

#[test]
fn mixer_shape_direct_audio_htp_and_relative_mean() {
    let mut mixer = DmxMixerEngine::new();
    // Relative shape average: base=100, joystick=168 (anchor 128 => +40), clip_traj=148 (anchor 128 => +20)
    // mean = +30 => 130.
    let (b_d, b_m) = sparse_frame(&[(0, 100), (1, 200), (2, 100)]);
    let (j_d, j_m) = sparse_frame(&[(0, 168), (1, 178)]);
    let (c_d, c_m) = sparse_frame(&[(0, 148)]);
    let (ma_d, ma_m) = sparse_frame(&[(2, 220)]);
    let (a_d, a_m) = sparse_frame(&[(2, 150)]);
    let mut custom_anchor = [128u8; DMX_CHANNELS];
    custom_anchor[1] = 158; // delta = +20, scaled by gain 0.5 => +10 => 210

    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &b_d, &b_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(
            DmxLayerId::Joystick,
            1,
            &j_d,
            &j_m,
            1.0,
            Some(&custom_anchor),
        )
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::ClipTraj, 1, &c_d, &c_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::MatrixAudio, 1, &ma_d, &ma_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::Audio, 1, &a_d, &a_m, 1.0, None)
        .unwrap();

    let (virt, _) = mixer.mix_universe(1);
    assert_eq!(virt[0], 130);
    assert_eq!(virt[1], 220);
    // Audio HTP picks max(220, 150) = 220 even though Audio (150) arrived later.
    assert_eq!(virt[2], 220);

    // Re-submit joystick with gain=0.5 on ch 1 to verify per-submission relative gain.
    let (j2_d, j2_m) = sparse_frame(&[(1, 178)]);
    mixer
        .submit_layer(
            DmxLayerId::Joystick,
            1,
            &j2_d,
            &j2_m,
            0.5,
            Some(&custom_anchor),
        )
        .unwrap();
    let (virt2, _) = mixer.mix_universe(1);
    assert_eq!(virt2[1], 210);
}

#[test]
fn mixer_matches_golden_direct_scenario_and_clip_order() {
    let mut mixer = DmxMixerEngine::new();
    let (p_d, p_m) = sparse_frame(&[
        (0, 100),
        (1, 150),
        (2, 200),
        (3, 240),
        (4, 128),
        (5, 64),
        (6, 10),
        (7, 255),
    ]);
    let (e_d, e_m) = sparse_frame(&[
        (0, 160),
        (1, 180),
        (2, 160),
        (3, 200),
        (4, 160),
        (5, 96),
        (6, 128),
        (7, 180),
    ]);
    let (tl_d, tl_m) = sparse_frame(&[(6, 11), (7, 22)]);
    let (cp_d, cp_m) = sparse_frame(&[(6, 77), (7, 88)]);
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &p_d, &p_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::Effect, 1, &e_d, &e_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::Timeline, 1, &tl_d, &tl_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::ClipPlayback, 1, &cp_d, &cp_m, 1.0, None)
        .unwrap();

    let (v1, p1) = mixer.mix_universe(1);
    assert_eq!(&v1[0..8], &[160, 180, 160, 200, 160, 96, 77, 88]);
    assert_eq!(v1, p1);

    // Golden GM=0.5 leaves virtual snapshot unmodified while physical uses half-up rounding (77 -> 39).
    mixer.set_grand_master(0.5);
    let (v_half, p_half) = mixer.mix_universe(1);
    assert_eq!(&v_half[0..8], &[160, 180, 160, 200, 160, 96, 77, 88]);
    assert_eq!(&p_half[0..8], &[80, 90, 80, 100, 80, 48, 39, 44]);

    mixer.set_grand_master(0.0);
    let (v_zero, p_zero) = mixer.mix_universe(1);
    assert_eq!(&v_zero[0..8], &[160, 180, 160, 200, 160, 96, 77, 88]);
    assert_eq!(p_zero, [0u8; DMX_CHANNELS]);

    // ClipPreview sits above ClipPlayback.
    mixer.set_grand_master(1.0);
    let (prev_d, prev_m) = sparse_frame(&[(7, 99)]);
    mixer
        .submit_layer(DmxLayerId::ClipPreview, 1, &prev_d, &prev_m, 1.0, None)
        .unwrap();
    let (v_prev, _) = mixer.mix_universe(1);
    assert_eq!(&v_prev[6..8], &[77, 99]);

    // Linker blocks both shape and clip layers.
    let (lnk_d, lnk_m) = sparse_frame(&[(6, 211)]);
    mixer
        .submit_layer(DmxLayerId::Linker, 1, &lnk_d, &lnk_m, 1.0, None)
        .unwrap();
    let (v_lnk, _) = mixer.mix_universe(1);
    assert_eq!(v_lnk[6], 211);
}

#[test]
fn mixer_pipeline_order_gm_interlock_filter_and_dirty_batch() {
    let mut mixer = DmxMixerEngine::new();
    let mut safety = SafetyInterlockEngine::new();
    // Rule clamps ch 0..2 to max 120 when post-GM input violates max.
    safety
        .add_rule(
            SafetyInterlockRule::uniform("r1", "dev1", 1, 0, 2, 0.0, 120.0, 255.0, 0.0).unwrap(),
        )
        .unwrap();
    safety.arm();

    let (d, m) = sparse_frame(&[(0, 200), (1, 200), (2, 200)]);
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &d, &m, 1.0, None)
        .unwrap();
    // Block ch 1 on hardware output filter.
    let mut allow = [1u8; DMX_CHANNELS];
    allow[1] = 0;
    mixer.set_output_filter(1, Some(&allow));
    // With GM = 0.5, 200 -> 100 BEFORE SafetyInterlock, so NO interlock violation occurs.
    mixer.set_grand_master(0.5);

    let batch1 = mixer.mix_dirty_batch_with_interlock(&mut safety);
    assert_eq!(batch1.len(), 1);
    assert_eq!(batch1[0].0, 1);
    assert!(batch1[0].2); // changed since first send
    assert_eq!(&batch1[0].1[0..3], &[100, 0, 100]);
    assert_eq!(safety.device_state(0), Some(InterlockState::Armed));
    // Virtual snapshot preserves pre-GM, pre-filter value 200.
    assert_eq!(&mixer.virtual_snapshot(1).unwrap()[0..3], &[200, 200, 200]);

    // Resubmitting identical values marks dirty but reports changed_since_last_send = false.
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &d, &m, 1.0, None)
        .unwrap();
    let batch2 = mixer.mix_dirty_batch_with_interlock(&mut safety);
    assert_eq!(batch2.len(), 1);
    assert!(!batch2[0].2);

    // Clear and release restore idle defaults cleanly.
    let (def_v, def_m) = build_idle_defaults(&[(0, "motor_x", None)]);
    mixer.set_idle_defaults(1, &def_v, &def_m);
    mixer.release_all();
    mixer.set_grand_master(1.0);
    let (v_idle, _) = mixer.mix_universe(1);
    assert_eq!(v_idle[0], 128);
    assert_eq!(v_idle[2], 0);
}

#[test]
fn mixer_rejects_bad_str_and_buffer_lengths() {
    let mut mixer = DmxMixerEngine::new();
    let short = [0u8; 10];
    let full = [0u8; DMX_CHANNELS];
    assert!(matches!(
        mixer.submit_layer_str("bad", 1, &full, &full, 1.0, None),
        Err(DmxError::InvalidLayer(_))
    ));
    assert!(matches!(
        mixer.submit_layer_str("fader", 1, &short, &full, 1.0, None),
        Err(DmxError::InvalidLength {
            field: "channels",
            ..
        })
    ));
    assert!(matches!(
        mixer.submit_layer_str("fader", 1, &full, &short, 1.0, None),
        Err(DmxError::InvalidLength {
            field: "active_mask",
            ..
        })
    ));
    assert!(matches!(
        mixer.submit_layer_str("fader", 1, &full, &full, f32::NAN, None),
        Err(DmxError::InvalidArgument(_))
    ));
}

// =========================================================================
// 6-state SafetyInterlockEngine golden parity & latency tests
// =========================================================================

#[test]
fn safety_interlock_matches_golden_6state_sequence_and_latch() {
    let rules_json = serde_json::json!([
        {
            "rule_id": "servo-1",
            "name": "servo-1",
            "universe": 1,
            "start_channel": 0,
            "num_channels": 4,
            "min_values": [0.0, 0.0, 0.0, 0.0],
            "max_values": [200.0, 200.0, 200.0, 200.0],
            "max_change_rate": [255.0, 255.0, 255.0, 255.0],
            "safe_default": [128.0, 128.0, 128.0, 128.0]
        },
        {
            "rule_id": "pump-1",
            "name": "pump-1",
            "universe": 1,
            "start_channel": 4,
            "num_channels": 2,
            "min_values": [0.0, 0.0],
            "max_values": [180.0, 180.0],
            "max_change_rate": [255.0, 255.0],
            "safe_default": [0.0, 0.0]
        },
        {
            "rule_id": "pump-2",
            "name": "pump-2",
            "universe": 1,
            "start_channel": 6,
            "num_channels": 2,
            "min_values": [0.0, 0.0],
            "max_values": [180.0, 180.0],
            "max_change_rate": [255.0, 255.0],
            "safe_default": [0.0, 0.0]
        }
    ]);
    let mut engine = SafetyInterlockEngine::new();
    engine
        .set_rules_json(rules_json.to_string().as_bytes())
        .unwrap();
    assert_eq!(engine.state(), InterlockState::Disarmed);

    let make = |head: [u8; 8]| {
        let mut f = [0u8; DMX_CHANNELS];
        f[0..8].copy_from_slice(&head);
        f
    };

    // Step 0: Disarmed passthrough.
    let out0 = engine.process(1, &make([255, 255, 0, 0, 250, 250, 50, 50]));
    assert_eq!(&out0[0..8], &[255, 255, 0, 0, 250, 250, 50, 50]);

    // Step 1: Armed clean frame.
    engine.arm();
    let clean = make([100, 100, 100, 100, 50, 50, 50, 50]);
    assert_eq!(&engine.process(1, &clean)[0..8], &clean[0..8]);
    assert_eq!(engine.state(), InterlockState::Armed);

    // Steps 2..=9: servo-1 violations 1..=8 (WARNING on 1..=2, SOFT_LIMIT on 3..=8).
    let servo_viol = make([240, 240, 240, 240, 50, 50, 50, 50]);
    for count in 1..=8 {
        let out = engine.process(1, &servo_viol);
        assert_eq!(&out[0..8], &[200, 200, 200, 200, 50, 50, 50, 50]);
        assert_eq!(engine.state(), InterlockState::Armed);
        let expected_dev = if count < 3 {
            InterlockState::Warning
        } else {
            InterlockState::SoftLimit
        };
        assert_eq!(engine.device_state(0), Some(expected_dev));
    }

    // Step 10: servo-1 violation 9 -> HARD_STOP (safe_default=128); pump-1 violation 1 -> WARNING (clamped 180).
    let both_viol = make([240, 240, 240, 240, 220, 220, 50, 50]);
    let out10 = engine.process(1, &both_viol);
    assert_eq!(&out10[0..8], &[128, 128, 128, 128, 180, 180, 50, 50]);
    assert_eq!(engine.device_state(0), Some(InterlockState::HardStop));
    assert_eq!(engine.device_state(1), Some(InterlockState::Warning));
    assert_eq!(engine.state(), InterlockState::Armed);
    assert_eq!(engine.max_device_state(), InterlockState::HardStop);

    // Drive pump-1 through violations 2..=8 (still 1/3 in HARD_STOP < 0.5).
    for _ in 2..=8 {
        let out = engine.process(1, &both_viol);
        assert_eq!(&out[0..8], &[128, 128, 128, 128, 180, 180, 50, 50]);
        assert_eq!(engine.state(), InterlockState::Armed);
    }

    // Pump-1 violation 9 -> 2/3 >= 0.5 => latched global BLACKOUT (all zeros).
    let out_bo = engine.process(1, &both_viol);
    assert_eq!(out_bo, [0u8; DMX_CHANNELS]);
    assert_eq!(engine.state(), InterlockState::Blackout);

    // Clean frame, arm(), and disarm() MUST NOT clear latched BLACKOUT.
    assert_eq!(engine.process(1, &clean), [0u8; DMX_CHANNELS]);
    engine.arm();
    engine.disarm();
    assert_eq!(engine.state(), InterlockState::Blackout);

    // Only explicit reset() restores ARMED.
    engine.reset();
    assert_eq!(engine.state(), InterlockState::Armed);
    assert_eq!(engine.device_state(0), Some(InterlockState::Armed));
    assert_eq!(&engine.process(1, &clean)[0..8], &clean[0..8]);
}

#[test]
fn safety_interlock_hot_path_under_10us_per_512b() {
    let mut engine = SafetyInterlockEngine::new();
    for i in 0..16 {
        engine
            .add_rule(
                SafetyInterlockRule::uniform(
                    format!("fx-{i}"),
                    format!("fx-{i}"),
                    1,
                    i * 32,
                    32,
                    0.0,
                    240.0,
                    255.0,
                    0.0,
                )
                .unwrap(),
            )
            .unwrap();
    }
    engine.arm();
    let frame = [120u8; DMX_CHANNELS];
    let iterations = 10_000u32;
    let start = Instant::now();
    for _ in 0..iterations {
        let out = std::hint::black_box(engine.process(1, std::hint::black_box(&frame)));
        assert_eq!(out[0], 120);
    }
    let avg_us = start.elapsed().as_secs_f64() * 1_000_000.0 / f64::from(iterations);
    #[cfg(not(debug_assertions))]
    let budget_us = 10.0;
    #[cfg(debug_assertions)]
    let budget_us = 50.0;
    println!(
        "[bench] SafetyInterlock::process avg={avg_us:.3} us/512B (budget < {budget_us:.1} us)"
    );
    assert!(
        avg_us < budget_us,
        "SafetyInterlock::process exceeded budget: {avg_us:.3} us/frame >= {budget_us:.1} us"
    );
}

// =========================================================================
// Wire packet codecs + Golden Twin Oracle contract vector cross-checks
// =========================================================================

#[test]
fn wire_artnet_dmx_and_poll_golden_vectors() {
    let mut slots = [0u8; DMX_CHANNELS];
    for (i, b) in slots.iter_mut().enumerate() {
        *b = ((i * 7 + 3) & 0xFF) as u8;
    }
    let pkt = encode_artnet_dmx(32_768, &slots, 0).unwrap();
    assert_eq!(pkt.len(), ARTNET_DMX_PACKET_LEN);
    assert_eq!(&pkt[0..8], b"Art-Net\0");
    assert_eq!(&pkt[8..10], &[0x00, 0x50]);
    assert_eq!(&pkt[10..12], &[0x00, 0x0E]);
    assert_eq!(pkt[12], 0);
    assert_eq!(pkt[13], 0);
    assert_eq!(&pkt[14..16], &[0xFF, 0x7F]); // 32768 - 1 = 32767 LE
    assert_eq!(&pkt[16..18], &[0x02, 0x00]); // 512 BE
    assert_eq!(&pkt[18..], &slots);
    assert_eq!(parse_artnet_dmx(&pkt), Some((32_768, 0, slots)));

    assert!(encode_artnet_dmx(0, &slots, 1).is_err());
    assert!(encode_artnet_dmx(32_769, &slots, 1).is_err());

    // Sequence wraps strictly 1..=255 (skipping reserved 0).
    assert_eq!(next_artnet_sequence(0), 1);
    assert_eq!(next_artnet_sequence(254), 255);
    assert_eq!(next_artnet_sequence(255), 1);

    assert_eq!(encode_artnet_poll(), *b"Art-Net\0\x00\x20\x00\x0e\x00\x00");
    assert_eq!(encode_artnet_poll().len(), ARTNET_POLL_PACKET_LEN);

    let path = contracts_dir().join("artnet4_vectors.json");
    if path.exists() {
        let doc: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        for case in doc["artdmx_cases"].as_array().unwrap() {
            let input_u = case["input_universe"].as_u64().unwrap();
            let hex = case["packet_hex"].as_str().unwrap();
            if input_u >= 32_768 || hex.contains("...") {
                continue;
            }
            let expected = decode_hex(hex);
            let input_len = case["input_len"].as_u64().unwrap() as usize;
            let payload = &expected[18..18 + input_len];
            let actual = encode_artnet_dmx_padded((input_u + 1) as u16, payload, 0).unwrap();
            assert_eq!(actual, expected, "artdmx mismatch for {}", case["label"]);
        }
        for case in doc["artpoll_cases"].as_array().unwrap() {
            let ttm = case["talk_to_me_in"].as_u64().unwrap() as u8;
            let prio = case["priority_in"].as_u64().unwrap() as u8;
            let expected = decode_hex(case["packet_hex"].as_str().unwrap());
            assert_eq!(
                encode_artnet_poll_with(ttm, prio).as_slice(),
                expected.as_slice()
            );
        }
        for bad in doc["invalid_packets"].as_array().unwrap() {
            let raw = decode_hex(bad["hex"].as_str().unwrap());
            assert!(
                parse_artnet_dmx(&raw).is_none(),
                "expected rejection for {}",
                bad["label"]
            );
        }
    }
}

#[test]
fn wire_sacn_golden_vectors_and_sequence_wrap() {
    assert_eq!(next_sacn_sequence(255), 0);
    assert_eq!(next_sacn_sequence(0), 1);
    assert!(is_stale_sacn_sequence(1, 255));
    assert!(!is_stale_sacn_sequence(255, 0));
    assert!(!is_stale_sacn_sequence(250, 5));
    assert!(is_stale_sacn_sequence(10, 10));
    assert!(!is_stale_sacn_sequence(30, 10));
    assert!(is_stale_sacn_sequence(5, 242));

    let cid = *b"WUBAIJI_ORACLE_1";
    let mut slots = [0u8; DMX_CHANNELS];
    for (i, b) in slots.iter_mut().enumerate() {
        *b = ((i * 13 + 5) & 0xFF) as u8;
    }
    let full = encode_sacn_dmx(256, &slots, 42, &cid, "Qascade V1.0", 200).unwrap();
    assert_eq!(full.len(), SACN_DMX_PACKET_LEN);
    let parsed = parse_sacn_dmx(&full).unwrap();
    assert_eq!(parsed.universe, 256);
    assert_eq!(parsed.sequence, 42);
    assert_eq!(parsed.priority, 200);
    assert!(!parsed.terminated);
    assert_eq!(parsed.cid, cid);
    assert_eq!(parsed.channels, slots);
    assert!(encode_sacn_dmx(0, &slots, 0, &cid, "X", 100).is_err());
    assert!(encode_sacn_dmx(64_000, &slots, 0, &cid, "X", 100).is_err());

    let path = contracts_dir().join("sacn_e131_vectors.json");
    if path.exists() {
        let doc: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        let test_cid: [u8; 16] = decode_hex(doc["fixed_test_cid_hex"].as_str().unwrap())
            .try_into()
            .unwrap();
        for case in doc["packet_cases"].as_array().unwrap() {
            let uni = case["universe"].as_u64().unwrap() as u16;
            let prio = case["priority"].as_u64().unwrap() as u8;
            let seq = (case["seq_in"].as_u64().unwrap() & 0xFF) as u8;
            assert_eq!(
                sacn_multicast_ipv4(uni).unwrap().to_string(),
                case["multicast_addr"].as_str().unwrap()
            );
            let hex = case["packet_hex"].as_str().unwrap();
            if hex.contains("...") {
                let prefix = hex.split("...").next().unwrap();
                assert_eq!(&hex_encode(&full[..prefix.len() / 2]), prefix);
                continue;
            }
            let expected = decode_hex(hex);
            let payload = &expected[126..];
            let actual =
                encode_sacn_dmx_slice(uni, payload, seq, &test_cid, "Qascade V1.0", prio).unwrap();
            assert_eq!(actual, expected, "sACN mismatch for {}", case["label"]);
            let round = parse_sacn_dmx(&actual).unwrap();
            assert_eq!(round.universe, uni);
            assert_eq!(round.sequence, seq);
            assert_eq!(round.priority, prio);
        }
    }
}

#[test]
fn wire_beyond_sntc_golden_vectors() {
    // Legacy loopback vectors from tests/test_sntc_preview_clock_output.py.
    assert_eq!(
        encode_sntc_clock_frame(53, 25, SntcClockState::Play, *b"LK4A")
            .unwrap()
            .as_slice(),
        decode_hex("534e54431900000203014c4b34410263").as_slice()
    );
    assert_eq!(
        encode_beyond_sntc_with(2.12, 25.0, SntcClockState::Play, *b"LK4A")
            .unwrap()
            .as_slice(),
        decode_hex("534e54431900000203014c4b34410263").as_slice()
    );
    assert_eq!(
        encode_sntc_clock_frame(75, 25, SntcClockState::Stop, *b"LK4A")
            .unwrap()
            .as_slice(),
        decode_hex("534e54431900000300004c4b34410260").as_slice()
    );

    let default_pkt = encode_beyond_sntc(62.48, 25.0).unwrap();
    assert_eq!(default_pkt.len(), SNTC_PACKET_LEN);
    let parsed = parse_beyond_sntc(&default_pkt).unwrap();
    assert_eq!(
        (
            parsed.fps,
            parsed.hour,
            parsed.minute,
            parsed.second,
            parsed.frame
        ),
        (25, 0, 1, 2, 12)
    );
    assert_eq!(parsed.state, SntcClockState::Play);

    // Reject unrepresentable inputs.
    assert!(encode_sntc_clock_frame(0, 0, SntcClockState::Play, *b"WBJ3").is_err());
    assert!(encode_sntc_clock_frame(24 * 3600 * 25, 25, SntcClockState::Play, *b"WBJ3").is_err());
    assert!(encode_beyond_sntc(-0.1, 25.0).is_err());
    assert!(encode_beyond_sntc(0.0, 29.97).is_err());
    assert!(encode_beyond_sntc(0.0, 256.0).is_err());
    assert!(SntcClockState::try_from(3).is_err());

    let path = contracts_dir().join("sntc_udp8405_vectors.json");
    if path.exists() {
        let doc: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        for case in doc["valid_cases"].as_array().unwrap() {
            let frame = case["frame_number"].as_u64().unwrap() as u32;
            let fps = case["fps"].as_u64().unwrap() as u8;
            let state =
                SntcClockState::try_from(case["state_int"].as_u64().unwrap() as u8).unwrap();
            let sender: [u8; 4] = decode_hex(case["sender_id_hex"].as_str().unwrap())
                .try_into()
                .unwrap();
            let expected = decode_hex(case["packet_hex"].as_str().unwrap());
            let actual = encode_sntc_clock_frame(frame, fps, state, sender).unwrap();
            assert_eq!(
                actual.as_slice(),
                expected.as_slice(),
                "SNTC mismatch for {}",
                case["label"]
            );
            let decoded = parse_beyond_sntc(&actual).unwrap();
            assert_eq!(decoded.fps, fps);
            assert_eq!(decoded.state, state);
            assert_eq!(decoded.sender_id, sender);
        }
    }
}

fn hex_encode(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

// =========================================================================
// OutputPacer 64-universe 40 Hz loopback jitter & clean shutdown test
// =========================================================================

#[test]
fn output_pacer_64_universe_40hz_loopback_and_jitter() {
    let rx = UdpSocket::bind("127.0.0.1:0").unwrap();
    let rx_port = rx.local_addr().unwrap().port();
    rx.set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();

    let mixer = Arc::new(Mutex::new(DmxMixerEngine::new()));
    let safety = Arc::new(Mutex::new(SafetyInterlockEngine::new()));

    let mut routes = Vec::with_capacity(64);
    {
        let mut m = mixer.lock().unwrap();
        for u in 1u32..=64 {
            let (d, mask) = sparse_frame(&[(0, u as u8), (511, 255 - u as u8)]);
            m.submit_layer(DmxLayerId::Timeline, u, &d, &mask, 1.0, None)
                .unwrap();
            routes.push(OutputUniverseRoute {
                protocol: RouteProtocol::ArtNet,
                universe: u,
                target_ip: "127.0.0.1".to_owned(),
                port: rx_port,
                output_mode: "unicast".to_owned(),
                sacn_priority: 100,
                enabled: true,
                keepalive_interval_s: 1.0,
            });
        }
    }

    let mut pacer = OutputPacer::new(40.0).unwrap();
    let routes_json = serde_json::to_vec(&routes).unwrap();
    pacer
        .start_with_routes_json(Arc::clone(&mixer), Arc::clone(&safety), &routes_json)
        .unwrap();
    assert!(pacer.is_running());
    assert!(matches!(
        pacer.start(Arc::clone(&mixer), Arc::clone(&safety), routes),
        Err(DmxError::PacerAlreadyRunning)
    ));

    // Receive the initial 64-universe burst over loopback.
    let mut seen = [false; 64];
    let mut recv_buf = [0u8; 1024];
    let deadline = Instant::now() + Duration::from_secs(2);
    while seen.iter().any(|&v| !v) && Instant::now() < deadline {
        if let Ok((n, _)) = rx.recv_from(&mut recv_buf)
            && let Some((uni, seq, data)) = parse_artnet_dmx(&recv_buf[..n])
            && (1..=64).contains(&uni)
        {
            assert!(seq >= 1);
            assert_eq!(data[0], uni as u8);
            assert_eq!(data[511], 255 - uni as u8);
            seen[(uni - 1) as usize] = true;
        }
    }
    assert!(
        seen.iter().all(|&v| v),
        "did not receive all 64 loopback Art-Net universes"
    );

    // Let several 40 Hz ticks elapse to verify sub-millisecond mean pacing jitter.
    std::thread::sleep(Duration::from_millis(260));
    pacer.stop();
    assert!(!pacer.is_running());
    // Stop is idempotent.
    pacer.stop();

    let stats = pacer.stats();
    println!(
        "[bench] OutputPacer 64u@40Hz ticks={} pkts={} mean_jitter={:.2}us max_jitter={:.2}us overruns={}",
        stats.ticks, stats.packets_sent, stats.mean_jitter_us, stats.max_jitter_us, stats.overruns
    );
    assert!(!stats.running);
    assert!(
        stats.ticks >= 8,
        "expected >= 8 ticks at 40 Hz, got {}",
        stats.ticks
    );
    assert!(stats.packets_sent >= 64);
    assert_eq!(stats.send_errors, 0);
    assert!(
        stats.mean_jitter_us < 500.0,
        "expected mean 40 Hz jitter < 500 us, got {:.1} us (max={:.1} us, overruns={})",
        stats.mean_jitter_us,
        stats.max_jitter_us,
        stats.overruns
    );
}

#[test]
fn output_pacer_rejects_invalid_hz_and_routes() {
    assert!(OutputPacer::new(0.0).is_err());
    assert!(OutputPacer::new(f64::NAN).is_err());
    assert!(OutputPacer::new(2000.0).is_err());

    let mut pacer = OutputPacer::new(40.0).unwrap();
    let mixer = Arc::new(Mutex::new(DmxMixerEngine::new()));
    let safety = Arc::new(Mutex::new(SafetyInterlockEngine::new()));
    let bad_route = OutputUniverseRoute {
        protocol: RouteProtocol::ArtNet,
        universe: 0,
        target_ip: "127.0.0.1".to_owned(),
        port: 6454,
        output_mode: "unicast".to_owned(),
        sacn_priority: 100,
        enabled: true,
        keepalive_interval_s: 1.0,
    };
    assert!(pacer.start(mixer, safety, vec![bad_route]).is_err());
    assert!(!pacer.is_running());
}

#[test]
fn mixer_clip_takeover_ltp_reclaim_and_xy_reference_protection() {
    let mut mixer = DmxMixerEngine::new();
    let (p_d, p_m) = sparse_frame(&[(0, 100), (1, 100)]);
    let (c_d, c_m) = sparse_frame(&[(0, 200), (1, 200)]);
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &p_d, &p_m, 1.0, None)
        .unwrap();
    mixer
        .submit_layer(DmxLayerId::ClipPlayback, 1, &c_d, &c_m, 1.0, None)
        .unwrap();
    // Play-start one-shot clip takeover claims both channels.
    mixer.notify_clip_takeover(1, &c_m);
    let (v1, _) = mixer.mix_universe(1);
    assert_eq!(&v1[0..2], &[200, 200]);

    // Subsequent editor touch on ch 0 reclaims ch 0 while ch 1 stays under clip playback.
    let (edit_d, edit_m) = sparse_frame(&[(0, 150)]);
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &edit_d, &edit_m, 1.0, None)
        .unwrap();
    // Signed XY offset +10 applies only to virtual editor-owned ch 0, skipping clip-won ch 1.
    let (xy_off, xy_mask) = sparse_frame(&[(0, 10), (1, 10)]);
    mixer.set_xy_reference(1, &xy_off, &xy_mask);
    let (v2, phys2) = mixer.mix_universe(1);
    assert_eq!(&v2[0..2], &[150, 200]);
    assert_eq!(&phys2[0..2], &[160, 200]);

    // Clearing ClipPlayback leaves only the replaced sparse Programmer frame (ch 0 active = 150, ch 1 inactive = 0).
    mixer.clear_layer(DmxLayerId::ClipPlayback, Some(1));
    let (v3, phys3) = mixer.mix_universe(1);
    assert_eq!(&v3[0..2], &[150, 0]);
    assert_eq!(&phys3[0..2], &[160, 10]);
}

#[test]
fn safety_interlock_rate_violation_decay_and_validation() {
    let mut engine = SafetyInterlockEngine::new();
    engine
        .add_rule(
            SafetyInterlockRule::uniform("r1", "pan", 1, 0, 1, 0.0, 255.0, 20.0, 128.0).unwrap(),
        )
        .unwrap();
    engine.arm();

    let mut frame = [0u8; DMX_CHANNELS];
    frame[0] = 100;
    engine.process(1, &frame);
    assert_eq!(engine.device_state(0), Some(InterlockState::Armed));

    // Jump of +60 exceeds max_change_rate 20 -> Warning.
    frame[0] = 160;
    engine.process(1, &frame);
    assert_eq!(engine.device_state(0), Some(InterlockState::Warning));

    // Two clean ticks decay violation counter 1 -> 0 and recover back to Armed.
    engine.process(1, &frame);
    engine.process(1, &frame);
    assert_eq!(engine.device_state(0), Some(InterlockState::Armed));

    // Invalid rule slices / mismatched lengths / invalid ratios return Err without panicking.
    assert!(SafetyInterlockRule::uniform("bad", "bad", 1, 510, 4, 0.0, 255.0, 10.0, 0.0).is_err());
    assert!(SafetyInterlockRule::uniform("bad", "bad", 1, 0, 0, 0.0, 255.0, 10.0, 0.0).is_err());
    assert!(SafetyInterlockRule::uniform("bad", "bad", 1, 0, 2, 200.0, 100.0, 10.0, 0.0).is_err());
    assert!(engine.set_rules_json(b"not json").is_err());
    assert!(engine.process_slice(1, &[0u8; 12]).is_err());
    assert!(engine.set_thresholds(None, None, None, Some(0.0)).is_err());
}

#[test]
fn output_pacer_sacn_and_sntc_loopback_with_keepalive() {
    let rx_sacn = UdpSocket::bind("127.0.0.1:0").unwrap();
    let rx_sacn_port = rx_sacn.local_addr().unwrap().port();
    rx_sacn
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();

    let rx_sntc = UdpSocket::bind("127.0.0.1:0").unwrap();
    let rx_sntc_port = rx_sntc.local_addr().unwrap().port();
    rx_sntc
        .set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();

    let mixer = Arc::new(Mutex::new(DmxMixerEngine::new()));
    let safety = Arc::new(Mutex::new(SafetyInterlockEngine::new()));
    {
        let mut m = mixer.lock().unwrap();
        let (d, mask) = sparse_frame(&[(0, 77), (5, 199)]);
        m.submit_layer(DmxLayerId::Programmer, 3, &d, &mask, 1.0, None)
            .unwrap();
    }

    let routes = vec![
        OutputUniverseRoute {
            protocol: RouteProtocol::Sacn,
            universe: 3,
            target_ip: "127.0.0.1".to_owned(),
            port: rx_sacn_port,
            output_mode: "unicast".to_owned(),
            sacn_priority: 120,
            enabled: true,
            keepalive_interval_s: 0.06,
        },
        OutputUniverseRoute {
            protocol: RouteProtocol::BeyondSntc,
            universe: 1,
            target_ip: "127.0.0.1".to_owned(),
            port: rx_sntc_port,
            output_mode: "unicast".to_owned(),
            sacn_priority: 100,
            enabled: true,
            keepalive_interval_s: 1.0,
        },
    ];

    let cid = *b"0123456789ABCDEF";
    let mut pacer = OutputPacer::new(40.0)
        .unwrap()
        .with_cid(cid)
        .with_source_name("Wubaiji ULTRA");
    pacer.set_sntc_clock(wubaiji_dmx::SntcClockSource {
        seconds: 2.12,
        fps: 25.0,
        state: SntcClockState::Play,
        sender_id: *b"LK4A",
    });
    pacer
        .start(Arc::clone(&mixer), Arc::clone(&safety), routes)
        .unwrap();

    let mut buf = [0u8; 1024];
    let mut sacn_seqs = Vec::new();
    let deadline = Instant::now() + Duration::from_secs(1);
    while sacn_seqs.len() < 2 && Instant::now() < deadline {
        if let Ok((n, _)) = rx_sacn.recv_from(&mut buf)
            && let Some(pkt) = parse_sacn_dmx(&buf[..n])
        {
            assert_eq!(pkt.universe, 3);
            assert_eq!(pkt.priority, 120);
            assert_eq!(pkt.cid, cid);
            assert_eq!(pkt.channels[0], 77);
            assert_eq!(pkt.channels[5], 199);
            sacn_seqs.push(pkt.sequence);
        }
    }
    assert!(
        sacn_seqs.len() >= 2,
        "expected initial sACN frame + keepalive resend"
    );
    assert_eq!(sacn_seqs[0], 0);
    assert_eq!(sacn_seqs[1], 1);

    let (sn, _) = rx_sntc
        .recv_from(&mut buf)
        .expect("receive SNTC loopback packet");
    assert_eq!(
        &buf[..sn],
        decode_hex("534e54431900000203014c4b34410263").as_slice()
    );

    pacer.stop();
    let stats = pacer.stats();
    assert!(stats.keepalives_sent >= 1);
    assert_eq!(stats.send_errors, 0);
}

#[test]
fn output_pacer_emergency_blackout_zeros_live_route_and_never_resends_stale_keepalive() {
    let rx = UdpSocket::bind("127.0.0.1:0").unwrap();
    let rx_port = rx.local_addr().unwrap().port();
    rx.set_read_timeout(Some(Duration::from_millis(200)))
        .unwrap();

    let mixer = Arc::new(Mutex::new(DmxMixerEngine::new()));
    let safety = Arc::new(Mutex::new(SafetyInterlockEngine::new()));
    {
        let mut m = mixer.lock().unwrap();
        let (d, mask) = sparse_frame(&[(0, 222), (1, 188)]);
        m.submit_layer(DmxLayerId::Programmer, 1, &d, &mask, 1.0, None)
            .unwrap();
    }

    let routes = vec![OutputUniverseRoute {
        protocol: RouteProtocol::ArtNet,
        universe: 1,
        target_ip: "127.0.0.1".to_owned(),
        port: rx_port,
        output_mode: "unicast".to_owned(),
        sacn_priority: 100,
        enabled: true,
        keepalive_interval_s: 0.04,
    }];

    let mut pacer = OutputPacer::new(40.0).unwrap();
    pacer
        .start(Arc::clone(&mixer), Arc::clone(&safety), routes)
        .unwrap();

    // Wait for initial live non-zero packet.
    let mut buf = [0u8; 1024];
    let mut got_live = false;
    let deadline = Instant::now() + Duration::from_secs(1);
    while !got_live && Instant::now() < deadline {
        if let Ok((n, _)) = rx.recv_from(&mut buf)
            && let Some((1, _seq, slots)) = parse_artnet_dmx(&buf[..n])
            && slots[0] == 222
            && slots[1] == 188
        {
            got_live = true;
        }
    }
    assert!(got_live, "expected live Art-Net frame before blackout");

    // Trigger blackout ONLY on SafetyInterlockEngine (without touching mixer!).
    safety.lock().unwrap().trigger_blackout();

    // Must receive an all-zero blackout packet promptly, and subsequent keepalives must stay zero!
    let mut zero_count = 0usize;
    let blackout_deadline = Instant::now() + Duration::from_secs(1);
    while zero_count < 2 && Instant::now() < blackout_deadline {
        if let Ok((n, _)) = rx.recv_from(&mut buf)
            && let Some((1, _seq, slots)) = parse_artnet_dmx(&buf[..n])
        {
            if slots == [0u8; DMX_CHANNELS] {
                zero_count += 1;
            } else if zero_count > 0 {
                panic!(
                    "received stale non-zero frame after blackout zero: ch0={}",
                    slots[0]
                );
            }
        }
    }
    assert!(
        zero_count >= 2,
        "expected blackout zero frame + zero keepalive, got {zero_count}"
    );

    // Explicit reset must restore live output cleanly without resubmitting mixer layers.
    safety.lock().unwrap().reset();
    let mut recovered = false;
    let recover_deadline = Instant::now() + Duration::from_secs(1);
    while !recovered && Instant::now() < recover_deadline {
        if let Ok((n, _)) = rx.recv_from(&mut buf)
            && let Some((1, _seq, slots)) = parse_artnet_dmx(&buf[..n])
            && slots[0] == 222
            && slots[1] == 188
        {
            recovered = true;
        }
    }
    pacer.stop();
    assert!(
        recovered,
        "expected live frame recovery after interlock reset"
    );
}

#[test]
fn mixer_mix_universe_preserves_dirty_batch_and_preview_does_not_trip_interlock() {
    let mut mixer = DmxMixerEngine::new();
    let mut safety = SafetyInterlockEngine::new();
    safety
        .add_rule(
            SafetyInterlockRule::uniform("r1", "dev1", 1, 0, 1, 0.0, 100.0, 255.0, 10.0).unwrap(),
        )
        .unwrap();
    safety.arm();

    let (d, m) = sparse_frame(&[(0, 200)]);
    mixer
        .submit_layer(DmxLayerId::Programmer, 1, &d, &m, 1.0, None)
        .unwrap();

    // Calling mix_universe or preview_universe_with_interlock must NOT clear dirty_universes
    // and preview must NOT advance stateful interlock violation counters.
    for _ in 0..12 {
        let (virt, phys) = mixer.preview_universe_with_interlock(1, &safety);
        assert_eq!(virt[0], 200);
        assert_eq!(phys[0], 100);
        let (virt2, _) = mixer.mix_universe(1);
        assert_eq!(virt2[0], 200);
    }
    assert_eq!(safety.state(), InterlockState::Armed);
    assert_eq!(safety.device_state(0), Some(InterlockState::Armed));

    // Pending hardware batch must still be present and emit universe 1!
    let batch = mixer.mix_dirty_batch_with_interlock(&mut safety);
    assert_eq!(batch.len(), 1);
    assert_eq!(batch[0].0, 1);
    assert!(batch[0].2);
    assert_eq!(batch[0].1[0], 100);
    assert_eq!(safety.device_state(0), Some(InterlockState::Warning));
}

#[test]
fn safety_interlock_set_rules_resets_blackout_device_ratio_to_default() {
    let mut engine = SafetyInterlockEngine::new();
    // First configure 3 rules with custom ratio = 1.0 (requires 3/3 hard stops to blackout).
    let mut custom_rules = Vec::new();
    for i in 0..3 {
        let mut r = SafetyInterlockRule::uniform(
            format!("c{i}"),
            format!("c{i}"),
            1,
            i,
            1,
            0.0,
            100.0,
            255.0,
            0.0,
        )
        .unwrap();
        r.blackout_device_ratio = 1.0;
        custom_rules.push(r);
    }
    engine.set_rules(custom_rules).unwrap();

    // Now replace with 3 rules using the default ratio 0.5 -> must reset internal ratio back to 0.5!
    let mut default_rules = Vec::new();
    for i in 0..3 {
        let r = SafetyInterlockRule::uniform(
            format!("d{i}"),
            format!("d{i}"),
            1,
            i,
            1,
            0.0,
            100.0,
            255.0,
            0.0,
        )
        .unwrap();
        default_rules.push(r);
    }
    engine.set_rules(default_rules).unwrap();
    engine.arm();

    // Violate 2 of 3 devices (2/3 = 0.67 >= 0.5, < 1.0) for 9 steps -> MUST latch BLACKOUT!
    let mut viol = [0u8; DMX_CHANNELS];
    viol[0] = 200;
    viol[1] = 200;
    for _ in 0..9 {
        let _ = engine.process(1, &viol);
    }
    assert_eq!(
        engine.state(),
        InterlockState::Blackout,
        "set_rules with default ratio 0.5 must reset stale custom ratio 1.0"
    );
}
