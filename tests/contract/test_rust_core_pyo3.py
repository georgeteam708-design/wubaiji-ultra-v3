"""Contract & Tier-2 Golden Parity test suite for the unified `_wubaiji_core` PyO3 extension.

Covers all five Rust submodules (`dmx`, `timeline`, `expr`, `io`, `dx12`), root ABI/version
exports, `wubaiji.infrastructure.native_adapters.probe_native_core()`, Golden Contract
Vectors (`golden_baselines/contracts/`), Tier-2 DMX Oracles (`golden_baselines/dmx_oracle/`),
and live DX12 ABI v3 execution against the compiled `wubaiji_engine3d.dll`.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import importlib
import json
import math
import socket
import struct
import time
from pathlib import Path
from typing import Any

import msgspec
import pytest

import _wubaiji_core as wc
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.codecs.legacy_dmxt_adapter import legacy_dict_to_document
from wubaiji.infrastructure.native_adapters import (
    QueryPayloadKind,
    Wb3dWireCodec,
    probe_native_core,
)

wc_dmx = wc.dmx
wc_dx12 = wc.dx12
wc_expr = wc.expr
wc_io = wc.io
wc_timeline = wc.timeline

pytestmark = pytest.mark.contract

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE_ROOT = REPO_ROOT.parent
CONTRACTS_DIR = REPO_ROOT / "golden_baselines" / "contracts"
ORACLE_DIR = REPO_ROOT / "golden_baselines" / "dmx_oracle"
DX12_DLL_PATH = REPO_ROOT / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.dll"
NARCISSUS_DMXT_PATH = WORKSPACE_ROOT / "01-源码-worktree" / "水仙十字.dmxt"
REAL_SHOW_ORACLES: tuple[tuple[str, Path, int, int, int], ...] = (
    ("narcissus_cross", WORKSPACE_ROOT / "01-源码-worktree" / "水仙十字.dmxt", 1674, 48, 30),
    ("snezhnaya_7_0", WORKSPACE_ROOT / "01-源码-worktree" / "喷泉编曲至冬7.0.dmxt", 4956, 119, 105),
    ("to_the_moon", WORKSPACE_ROOT / "01-源码-worktree" / "To The Moon项目.dmxt", 6967, 189, 125),
)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# 1. Root module exports, submodule registration & native_adapters probe
# ---------------------------------------------------------------------------


def test_root_exports_and_native_adapters_probe() -> None:
    assert wc.core_version() == "0.1.0"
    assert wc.dx12_abi_version() == 3

    # Verify both attribute access and `importlib.import_module("_wubaiji_core.<submod>")` identity
    assert importlib.import_module("_wubaiji_core.dmx") is wc_dmx
    assert importlib.import_module("_wubaiji_core.timeline") is wc_timeline
    assert importlib.import_module("_wubaiji_core.expr") is wc_expr
    assert importlib.import_module("_wubaiji_core.io") is wc_io
    assert importlib.import_module("_wubaiji_core.dx12") is wc_dx12

    caps = probe_native_core()
    assert caps.module_loaded is True
    assert caps.core_version == "0.1.0"
    assert caps.has_dmx is True
    assert caps.has_timeline is True
    assert caps.has_expr is True
    assert caps.has_io is True
    assert caps.has_dx12 is True


# ---------------------------------------------------------------------------
# 2. `_wubaiji_core.dmx`: mixer, Grand Master, safety interlock, wire, pacer
# ---------------------------------------------------------------------------


def test_dmx_grand_master_and_16bit_motor_parity() -> None:
    assert wc_dmx.DMX_CHANNELS == 512

    # QLC+ half-up rounding invariant (`77 * 0.5 == 39`, not Python banker's 38)
    frame = bytearray(512)
    frame[0] = 77
    frame[1] = 255
    frame[2] = 1
    scaled = wc_dmx.apply_grand_master(bytes(frame), 0.5)
    assert scaled[0] == 39
    assert scaled[1] == 128
    assert scaled[2] == 1
    assert wc_dmx.apply_grand_master(bytes(frame), 1.0) == bytes(frame)
    assert wc_dmx.apply_grand_master(bytes(frame), float("nan")) == bytes(frame)
    assert wc_dmx.apply_grand_master(bytes(frame), 0.0) == bytes(512)

    # 30/30 exact parity against real_narcissus_cross Grand Master sweep
    with gzip.open(ORACLE_DIR / "real_narcissus_cross_raw_frames.json.gz", "rt", encoding="utf-8") as fh:
        raw_narcissus = json.load(fh)
    gm_raw: dict[str, dict[str, str]] = raw_narcissus["grand_master"]
    base_frames = {u: base64.b64decode(b64) for u, b64 in gm_raw["gm_1.00"].items()}
    checked = 0
    for key, uni_map in gm_raw.items():
        gain = float(key.split("_", 1)[1])
        for uni_str, expected_b64 in uni_map.items():
            expected = base64.b64decode(expected_b64)
            got = wc_dmx.apply_grand_master(base_frames[uni_str], gain)
            assert got == expected, f"Grand Master mismatch at {key} U{uni_str}"
            checked += 1
    assert checked == 30

    # 8-bit logical to 16-bit coarse/fine motor split
    assert wc_dmx.motor_8bit_to_16bit_pair(0.0) == (0, 0)
    assert wc_dmx.motor_8bit_to_16bit_pair(128.0) == (128, 0)
    assert wc_dmx.motor_8bit_to_16bit_pair(128.5) == (128, 128)
    assert wc_dmx.motor_8bit_to_16bit_pair(255.0) == (255, 255)
    assert wc_dmx.motor_8bit_to_16bit_pair(float("nan")) == (0, 0)


def test_dmx_mixer_golden_multilayer_and_lifecycle() -> None:
    syn = _load_json(ORACLE_DIR / "synthetic_scenarios_oracle.json")
    sc = syn["scenarios"]["multilayer_mixer_ltp_shape_clip"]
    inputs = sc["inputs"]

    mixer = wc_dmx.DmxMixerEngine()
    prog_vals = bytearray(512)
    prog_mask = bytearray(512)
    for idx, val in enumerate(inputs["programmer_0_7"]):
        prog_vals[idx] = val
        prog_mask[idx] = 1
    mixer.submit_layer("programmer", 1, prog_vals, prog_mask)

    eff_vals = bytearray(512)
    eff_mask = bytearray(512)
    for idx, val in enumerate(inputs["effect_0_7"]):
        eff_vals[idx] = val
        eff_mask[idx] = 1
    mixer.submit_layer("effect", 1, eff_vals, eff_mask)

    clip_vals = bytearray(512)
    clip_mask = bytearray(512)
    clip_vals[6], clip_vals[7] = inputs["clip_playback_6_7"]
    clip_mask[6] = clip_mask[7] = 1
    mixer.submit_layer("clip_playback", 1, clip_vals, clip_mask)

    # Check exact SHA-256 parity across direct-mode Grand Master results (1.0, 0.5, 0.0)
    direct_results = [r for r in sc["results"] if r["blend_mode"] == "direct"]
    assert len(direct_results) == 3
    for row in direct_results:
        mixer.set_grand_master(float(row["grand_master"]))
        _virt, phys = mixer.mix_universe(1)
        assert list(phys[:16]) == row["first_16_bytes"]
        assert _sha256_hex(phys) == row["digest"]["sha256"]

    # Audio HTP arbitration (`audio` vs `matrix_audio`), LTP against `effect`, CLIP override, dirty batch & owners
    mixer.set_grand_master(1.0)
    audio_vals = bytearray(512)
    audio_mask = bytearray(512)
    for off, val in enumerate(inputs["audio_bridge_2_5"]):
        audio_vals[2 + off] = val
        audio_mask[2 + off] = 1
    mixer.submit_layer("audio", 1, audio_vals, audio_mask)
    matrix_audio_vals = bytearray(512)
    matrix_audio_mask = bytearray(512)
    matrix_audio_vals[2] = 120  # lower than audio's 230 -> HTP keeps 230
    matrix_audio_vals[3] = 215  # higher than audio's 100 -> HTP picks 215
    matrix_audio_mask[2] = matrix_audio_mask[3] = 1
    mixer.submit_layer("matrix_audio", 1, matrix_audio_vals, matrix_audio_mask)
    _v2, p2 = mixer.mix_universe(1)
    assert p2[2] == 230  # audio HTP max(230, 120)
    assert p2[3] == 215  # audio HTP max(100, 215)
    assert p2[6] == 77  # clip_playback overrides shape

    owners = mixer.channel_owners(1)
    assert len(owners) == 512
    assert "clip_playback" in owners[6]

    mixer.notify_clip_takeover(1, clip_mask)
    batch = mixer.mix_dirty_batch()
    assert any(u == 1 and len(buf) == 512 for u, buf, _changed in batch)
    assert mixer.known_universes() == [1]

    # Invalid layer name or buffer length raises ValueError cleanly (zero panics)
    with pytest.raises(ValueError, match=r"invalid|layer|unknown"):
        mixer.submit_layer("nonexistent_layer", 1, bytes(512), bytes(512))
    with pytest.raises(ValueError, match=r"length|512"):
        mixer.submit_layer("fader", 1, bytes(10), bytes(512))

    mixer.release_all()


def test_dmx_safety_interlock_golden_20_steps() -> None:
    syn = _load_json(ORACLE_DIR / "synthetic_scenarios_oracle.json")
    sc = syn["scenarios"]["safety_interlock_6state"]
    steps: list[dict[str, Any]] = sc["steps"]
    assert len(steps) == 20

    rules = [
        {
            "rule_id": "servo-1",
            "name": "servo-1",
            "universe": 1,
            "start_channel": 0,
            "num_channels": 4,
            "min_values": [0.0] * 4,
            "max_values": [200.0] * 4,
            "max_change_rate": [255.0] * 4,
            "safe_default": [128.0] * 4,
            "warning_threshold": 1,
            "soft_limit_threshold": 3,
            "hard_stop_threshold": 6,
            "blackout_device_ratio": 0.5,
        },
        {
            "rule_id": "pump-1",
            "name": "pump-1",
            "universe": 1,
            "start_channel": 4,
            "num_channels": 2,
            "min_values": [0.0] * 2,
            "max_values": [180.0] * 2,
            "max_change_rate": [255.0] * 2,
            "safe_default": [0.0] * 2,
            "warning_threshold": 1,
            "soft_limit_threshold": 3,
            "hard_stop_threshold": 6,
            "blackout_device_ratio": 0.5,
        },
        {
            "rule_id": "pump-2",
            "name": "pump-2",
            "universe": 1,
            "start_channel": 6,
            "num_channels": 2,
            "min_values": [0.0] * 2,
            "max_values": [180.0] * 2,
            "max_change_rate": [255.0] * 2,
            "safe_default": [0.0] * 2,
            "warning_threshold": 1,
            "soft_limit_threshold": 3,
            "hard_stop_threshold": 6,
            "blackout_device_ratio": 0.5,
        },
    ]
    state_map = {
        "DISARMED": 0,
        "ARMED": 1,
        "WARNING": 2,
        "SOFT_LIMIT": 3,
        "HARD_STOP": 4,
        "BLACKOUT": 5,
    }

    eng = wc_dmx.SafetyInterlockEngine()
    eng.set_rules(json.dumps(rules))
    assert eng.rule_count() == 3
    assert eng.is_armed() is False

    for step in steps:
        if step["step"] == 1:
            eng.arm()
            assert eng.is_armed() is True
        buf = bytearray(512)
        for i, val in enumerate(step["input_0_7"]):
            buf[i] = val
        out = eng.process(1, bytes(buf))
        assert list(out[:8]) == step["output_0_7"], f"Step {step['step']} ({step['label']}) output mismatch"
        assert _sha256_hex(out) == step["digest"]["sha256"]
        assert eng.state() == step["global_state_int"]
        for idx, dev_name in enumerate(("servo-1", "pump-1", "pump-2")):
            assert eng.device_state(idx) == state_map[step["device_states"][dev_name]]

    # Manual reset clears blackout latch; trigger_blackout latches 5 immediately.
    # Disarm MUST NOT clear a latched blackout; explicit reset() followed by disarm() returns to 0.
    eng.reset()
    assert eng.state() == 1
    eng.trigger_blackout()
    assert eng.state() == 5
    assert eng.process(1, bytes([200] * 512)) == bytes(512)
    eng.disarm()
    assert eng.state() == 5
    eng.reset()
    eng.disarm()
    assert eng.state() == 0


def test_dmx_wire_codecs_against_golden_contract_vectors() -> None:
    # 1. Art-Net 4 vectors
    art = _load_json(CONTRACTS_DIR / "artnet4_vectors.json")
    for case in art["artdmx_cases"]:
        if "..." in case["packet_hex"]:
            # Large 512B/600B cases abbreviate packet_hex; verify header prefix + length
            head_hex = case["packet_hex"].split("...", 1)[0]
            assert head_hex.startswith(art["header_hex"])
            continue
        pkt_bytes = bytes.fromhex(case["packet_hex"])
        assert _sha256_hex(pkt_bytes) == case["packet_sha256"]
        parsed = wc_dmx.parse_artnet_dmx(pkt_bytes)
        assert parsed is not None
        parsed_u1, _seq, parsed_512 = parsed
        # `parse_artnet_dmx` returns 1-based universe symmetric with `encode_artnet_dmx`.
        assert parsed_u1 == case["parsed_universe"] + 1
        assert _sha256_hex(parsed_512) == case["parsed_512b_sha256"]
        # Re-encode via encode_artnet_dmx_padded using 1-based universe (`wire_u + 1`)
        in_payload = pkt_bytes[18 : 18 + case["input_len"]]
        re_encoded = wc_dmx.encode_artnet_dmx_padded(
            int(case["wire_universe_field"]) + 1,
            in_payload,
            sequence=pkt_bytes[12],
        )
        assert re_encoded == pkt_bytes, f"ArtDmx mismatch on {case['label']}"

    for case in art["artpoll_cases"]:
        poll = wc_dmx.encode_artnet_poll(
            talk_to_me=int(case["talk_to_me_in"]),
            priority=int(case["priority_in"]),
        )
        assert poll.hex() == case["packet_hex"]

    for bad in art["invalid_packets"]:
        assert wc_dmx.parse_artnet_dmx(bytes.fromhex(bad["hex"])) is None

    # Full 512-byte encode_artnet_dmx check
    full_art = wc_dmx.encode_artnet_dmx(1, bytes(range(256)) * 2, sequence=7)
    assert len(full_art) == 530
    parsed_full = wc_dmx.parse_artnet_dmx(full_art)
    assert parsed_full == (1, 7, bytes(range(256)) * 2)

    # 2. sACN E1.31 vectors
    sacn = _load_json(CONTRACTS_DIR / "sacn_e131_vectors.json")
    cid = bytes.fromhex(sacn["fixed_test_cid_hex"])
    source_name = bytes.fromhex(sacn["source_name_hex"]).rstrip(b"\x00").decode("utf-8")
    for case in sacn["packet_cases"]:
        if "..." in case["packet_hex"]:
            head_hex = case["packet_hex"].split("...", 1)[0]
            assert sacn["fixed_test_cid_hex"] in head_hex
            continue
        pkt_bytes = bytes.fromhex(case["packet_hex"])
        assert _sha256_hex(pkt_bytes) == case["packet_sha256"]
        parsed_s = wc_dmx.parse_sacn_dmx(pkt_bytes)
        assert parsed_s is not None
        assert parsed_s["universe"] == case["parsed_universe"]
        assert parsed_s["sequence"] == case["wire_seq_byte"]
        assert parsed_s["priority"] == case["priority"]
        assert parsed_s["terminated"] is False
        assert parsed_s["cid"] == cid
        assert _sha256_hex(parsed_s["channels"]) == case["parsed_512b_sha256"]
        # Re-encode exact slice matching golden wire packet
        dmx_slice = pkt_bytes[126:]
        re_sacn = wc_dmx.encode_sacn_dmx_slice(
            int(case["universe"]),
            dmx_slice,
            int(case["seq_in"]) & 0xFF,
            cid,
            source_name=source_name,
            priority=int(case["priority"]),
        )
        assert re_sacn == pkt_bytes, f"sACN mismatch on {case['label']}"

    full_sacn = wc_dmx.encode_sacn_dmx(1, bytes([42] * 512), 11, cid)
    assert len(full_sacn) == 638
    parsed_full_sacn = wc_dmx.parse_sacn_dmx(full_sacn)
    assert parsed_full_sacn is not None
    assert parsed_full_sacn["channels"] == bytes([42] * 512)

    # 3. BEYOND SNTC UDP 8405 vectors
    sntc = _load_json(CONTRACTS_DIR / "sntc_udp8405_vectors.json")
    for case in sntc["valid_cases"]:
        sid = bytes.fromhex(case["sender_id_hex"])
        pkt = wc_dmx.encode_sntc_clock_frame(
            int(case["frame_number"]),
            fps=int(case["fps"]),
            state=int(case["state_int"]),
            sender_id=sid,
        )
        assert len(pkt) == 16
        assert pkt.hex() == case["packet_hex"], f"SNTC mismatch on {case['label']}"
        parsed_t = wc_dmx.parse_beyond_sntc(pkt)
        assert parsed_t is not None
        assert parsed_t["fps"] == case["fields"]["fps"]
        assert parsed_t["hour"] == case["fields"]["hours"]
        assert parsed_t["minute"] == case["fields"]["minutes"]
        assert parsed_t["second"] == case["fields"]["seconds"]
        assert parsed_t["frame"] == case["fields"]["frame"]
        assert parsed_t["state"] == case["fields"]["state"]
        assert parsed_t["sender_id"] == sid

    # Verify seconds-based encoder + rejection cases
    pkt_sec = wc_dmx.encode_beyond_sntc(10.0, fps=25.0, state=1)
    parsed_sec = wc_dmx.parse_beyond_sntc(pkt_sec)
    assert parsed_sec is not None
    assert parsed_sec["second"] == 10
    with pytest.raises(ValueError, match=r"fps|rate|1"):
        wc_dmx.encode_sntc_clock_frame(0, fps=0, state=0)
    with pytest.raises(ValueError, match=r"state|invalid"):
        wc_dmx.encode_sntc_clock_frame(0, fps=30, state=99)
    assert wc_dmx.parse_beyond_sntc(b"BAD!" + bytes(12)) is None


def test_dmx_output_pacer_live_loopback_udp() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(1.5)
    port = sock.getsockname()[1]

    mixer = wc_dmx.DmxMixerEngine()
    safety = wc_dmx.SafetyInterlockEngine()
    ch = bytearray(512)
    mask = bytearray(512)
    ch[0] = 222
    ch[1] = 111
    mask[0] = mask[1] = 1
    mixer.submit_layer("programmer", 1, ch, mask)

    routes = [
        {
            "protocol": "Art-Net",
            "universe": 1,
            "target_ip": "127.0.0.1",
            "port": port,
            "output_mode": "unicast",
            "enabled": True,
        }
    ]
    pacer = wc_dmx.OutputPacer(hz=40.0)
    assert pacer.is_running() is False
    assert pacer.hz() == pytest.approx(40.0)
    try:
        pacer.start(mixer, safety, json.dumps(routes))
        assert pacer.is_running() is True
        raw_pkt, _addr = sock.recvfrom(2048)
        parsed = wc_dmx.parse_artnet_dmx(raw_pkt)
        assert parsed is not None
        uni1, _seq, slots = parsed
        assert uni1 == 1
        assert slots[0] == 222
        assert slots[1] == 111
        time.sleep(0.06)
        stats = pacer.stats()
        assert stats["running"] is True
        assert stats["packets_sent"] >= 1
        assert stats["ticks"] >= 1
    finally:
        pacer.stop()
        sock.close()
    assert pacer.is_running() is False


# ---------------------------------------------------------------------------
# 3. `_wubaiji_core.timeline`: math, ZipCrypto & Tier-2 Golden Oracle parity
# ---------------------------------------------------------------------------


def test_timeline_math_and_zipcrypto_golden_vectors() -> None:
    # Curve scalar & batch evaluation
    pts = [(0.0, 0.0), (1.0, 255.0)]
    assert wc_timeline.evaluate_curve_scalar(pts, 0.5) == pytest.approx(127.5, abs=1e-6)
    xs = struct.pack("<4d", 0.0, 0.25, 0.5, 1.0)
    ys = struct.unpack("<4d", wc_timeline.evaluate_curve_batch(pts, xs))
    assert ys == pytest.approx((0.0, 63.75, 127.5, 255.0), abs=1e-6)

    # RDP simplification, Catmull-Rom 2D & Euclidean motor slew clamp
    simplified = wc_timeline.rdp_simplify([(0.0, 0.0), (0.5, 0.01), (1.0, 0.0), (2.0, 5.0)], 0.1)
    assert simplified == [(0.0, 0.0), (1.0, 0.0), (2.0, 5.0)]
    curve = wc_timeline.catmull_rom_2d([(0.0, 0.0), (1.0, 1.0), (2.0, 0.0), (3.0, 1.0)], 4, closed=False)
    assert len(curve) > 4
    cx, cy = wc_timeline.motor_slew_clamp([0.0, 100.0, 100.0], [0.0, 0.0, 100.0], max_step=10.0)
    for i in range(1, len(cx)):
        assert math.hypot(cx[i] - cx[i - 1], cy[i] - cy[i - 1]) <= 10.0 + 1e-9

    # ZipCrypto golden 32B synthetic keystream (`wubaiji-zipcrypto-vector`)
    fmt = _load_json(CONTRACTS_DIR / "dmxt_v1_v2_v3_and_formats_vectors.json")
    zc = fmt["dfix_zipcrypto"]
    synth_keys = [int(h, 16) for h in zc["synthetic_keys_hex"]]
    assert list(wc_timeline.zipcrypto_keys_from_password(zc["synthetic_password_utf8"].encode("utf-8"))) == synth_keys
    assert (
        wc_timeline.zipcrypto_keystream(32, synth_keys[0], synth_keys[1], synth_keys[2]).hex()
        == zc["zipcrypto_keystream_32b_hex"]
    )
    k0, k1, k2 = wc_timeline.zipcrypto_keys_from_password(b"wubaiji-secret")
    plain = b"DMX512-Showfile-Payload-0123456789"
    cipher = wc_timeline.zipcrypto_encrypt(plain, k0, k1, k2)
    assert cipher != plain
    assert wc_timeline.zipcrypto_decrypt(cipher, k0, k1, k2) == plain


@pytest.mark.parametrize(
    "scenario_name",
    [
        "hold_mode_consumption",
        "light_tracking_water_to_rgbw",
        "wing_group_sequential_fades",
    ],
)
def test_timeline_evaluator_synthetic_golden_oracle_exact(scenario_name: str) -> None:
    syn = _load_json(ORACLE_DIR / "synthetic_scenarios_oracle.json")
    sc = syn["scenarios"][scenario_name]
    doc = legacy_dict_to_document(sc["project_dict"])
    payload = msgspec.msgpack.encode(doc)

    ev = wc_timeline.TimelineEvaluator()
    ev.load_document_msgpack(payload)
    assert len(ev.universes()) >= 1

    # Verify render_at (preview) does not corrupt playback consumption state
    _ = ev.render_at(0.5)
    ev.reset_consumption()

    frames: list[dict[str, Any]] = sc["frames"]
    assert len(frames) >= 8
    for row in frames:
        t = float(row["t"])
        out = ev.render_playback_at(t)
        for u_str, expected_info in row["universes"].items():
            u = int(u_str)
            got = out.get(u, bytes(512))
            assert _sha256_hex(got) == expected_info["sha256"], (
                f"{scenario_name} mismatch at t={t} U{u} (sum got={sum(got)} vs exp={expected_info['sum']})"
            )

    # Parallel rayon bake_range determinism check
    b1, sha1 = ev.bake_range(0.0, 2.0, 40.0)
    b2, sha2 = ev.bake_range(0.0, 2.0, 40.0)
    assert sha1 == sha2
    assert len(sha1) == 64
    assert b1.keys() == b2.keys()
    for u, data in b1.items():
        assert data == b2[u]
        assert len(data) == 81 * 512


def _mix_physical_frames(
    mixer: Any,
    frames_by_u: dict[int, bytes],
    expected_unis: list[int],
    all_ones: bytes,
) -> dict[int, bytes]:
    out: dict[int, bytes] = {}
    for u in expected_unis:
        raw = frames_by_u.get(u, bytes(512))
        mixer.submit_layer("clip_playback", u, raw, all_ones, 1.0, None)
        _virt, phys = mixer.mix_universe(u)
        out[u] = phys
    return out


@pytest.mark.parametrize(
    ("slug", "dmxt_path", "expected_seq", "expected_seek", "expected_gm"),
    REAL_SHOW_ORACLES,
    ids=[row[0] for row in REAL_SHOW_ORACLES],
)
def test_timeline_evaluator_and_mixer_real_show_zero_byte_diffs(
    slug: str,
    dmxt_path: Path,
    expected_seq: int,
    expected_seek: int,
    expected_gm: int,
) -> None:
    if not dmxt_path.exists():
        pytest.skip(f"Real show file not available at {dmxt_path}")

    oracle = _load_json(ORACLE_DIR / f"real_{slug}_oracle.json")
    with gzip.open(ORACLE_DIR / f"real_{slug}_raw_frames.json.gz", "rt", encoding="utf-8") as fh:
        raw_oracle: dict[str, Any] = json.load(fh)

    doc = DmxtCodec().decode(dmxt_path.read_bytes()).document
    doc_msgpack = msgspec.msgpack.encode(doc)
    doc_json = msgspec.json.encode(doc)

    ev = wc_timeline.TimelineEvaluator()
    ev.load_document_msgpack(doc_msgpack)

    mixer = wc_dmx.DmxMixerEngine()
    xy_count = mixer.set_xy_reference_from_project_json(doc_json)
    assert xy_count > 0
    mixer.set_xy_reference_clip_freeze(False)
    all_ones = bytes([1] * 512)

    # 1. Sequential playback sweep (0 byte diffs on every SHA-256 + raw snapshot)
    raw_seq: dict[str, dict[str, str]] = raw_oracle.get("sequential", {})
    gm_sweep: list[dict[str, Any]] = oracle["grand_master_sweep"]
    best_gm_t = float(gm_sweep[0]["t"])
    best_gm_snaps: dict[int, bytes] = {}

    seq_checked = 0
    for row in oracle["sequential_playback"]["frames"]:
        t = float(row["t"])
        exp_u_map: dict[str, dict[str, Any]] = row["universes"]
        exp_unis = sorted(int(u) for u in exp_u_map)
        phys_map = _mix_physical_frames(mixer, ev.render_playback_at(t), exp_unis, all_ones)
        if abs(t - best_gm_t) < 1e-6:
            best_gm_snaps = dict(phys_map)
        raw_at_t = raw_seq.get(f"{t:.4f}", {})
        for u in exp_unis:
            got = phys_map[u]
            assert _sha256_hex(got) == exp_u_map[str(u)]["sha256"], f"{slug} seq mismatch at t={t:.4f} U{u}"
            if str(u) in raw_at_t:
                assert got == base64.b64decode(raw_at_t[str(u)]), f"{slug} seq raw byte mismatch at t={t:.4f} U{u}"
            seq_checked += 1
    assert seq_checked == expected_seq

    # 2. Non-sequential seek jumps with consumption reset (`seek(t)` parity)
    ev_seek = wc_timeline.TimelineEvaluator()
    ev_seek.load_document_msgpack(doc_msgpack)
    raw_seek: dict[str, dict[str, str]] = raw_oracle.get("seek_jumps", {})
    seek_checked = 0
    for row in oracle["seek_jumps"]:
        t = float(row["t"])
        step = int(row["step"])
        label = str(row["label"])
        exp_u_map = row["universes"]
        exp_unis = sorted(int(u) for u in exp_u_map)
        ev_seek.reset_consumption()
        phys_map = _mix_physical_frames(mixer, ev_seek.render_playback_at(t), exp_unis, all_ones)
        raw_at_step = raw_seek.get(f"{step}_{label}", {})
        for u in exp_unis:
            got = phys_map[u]
            assert _sha256_hex(got) == exp_u_map[str(u)]["sha256"], (
                f"{slug} seek[{step}:{label}] mismatch at t={t:.4f} U{u}"
            )
            if str(u) in raw_at_step:
                assert got == base64.b64decode(raw_at_step[str(u)]), (
                    f"{slug} seek[{step}:{label}] raw byte mismatch at t={t:.4f} U{u}"
                )
            seek_checked += 1
    assert seek_checked == expected_seek

    # 3. Grand Master sweep on the densest active frame
    assert best_gm_snaps, f"{slug}: best Grand Master frame at t={best_gm_t:.4f} was not captured"
    raw_gm: dict[str, dict[str, str]] = raw_oracle.get("grand_master", {})
    gm_checked = 0
    for row in gm_sweep:
        gain = float(row["gain"])
        exp_u_map = row["universes"]
        raw_at_gain = raw_gm.get(f"gm_{gain:.2f}", {})
        for u_str, info in exp_u_map.items():
            u = int(u_str)
            got = wc_dmx.apply_grand_master(best_gm_snaps[u], gain)
            assert _sha256_hex(got) == info["sha256"], f"{slug} GM gain={gain:.2f} mismatch on U{u}"
            if u_str in raw_at_gain:
                assert got == base64.b64decode(raw_at_gain[u_str]), (
                    f"{slug} GM gain={gain:.2f} raw byte mismatch on U{u}"
                )
            gm_checked += 1
    assert gm_checked == expected_gm


def test_timeline_evaluator_real_narcissus_cross_oracle_and_bake() -> None:
    if not NARCISSUS_DMXT_PATH.exists():
        pytest.skip(f"Real show file not available at {NARCISSUS_DMXT_PATH}")

    doc = DmxtCodec().decode(NARCISSUS_DMXT_PATH.read_bytes()).document
    payload = msgspec.msgpack.encode(doc)

    ev = wc_timeline.TimelineEvaluator()
    ev.load_document_msgpack(payload)
    assert ev.universes() == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

    # Parallel rayon bake determinism over a real show span
    _b1, h1 = ev.bake_range(45.0, 50.0, 40.0, universes=[1, 2])
    _b2, h2 = ev.bake_range(45.0, 50.0, 40.0, universes=[1, 2])
    assert h1 == h2
    assert len(h1) == 64

    # JSON loader + light_suppressed smoke
    ev_json = wc_timeline.TimelineEvaluator()
    ev_json.load_document_json(json.dumps({"tracks": [], "fixtures": [], "fixture_profiles": []}))
    ev_json.set_light_suppressed(True)
    assert ev_json.evaluate_at(0.0) == {}


# ---------------------------------------------------------------------------
# 4. `_wubaiji_core.expr`: V3 / V2 / ClipPost golden parity + 23/23 sandbox
# ---------------------------------------------------------------------------


def test_expr_v3_v2_and_clip_post_golden_vectors() -> None:
    vec = _load_json(CONTRACTS_DIR / "effect_v3_and_clip_post_ast_vectors.json")

    # 1. EffectProgramV3 bit-exact across all timestamps & channels
    v3_sec = vec["effect_program_v3"]
    prog_v3 = wc_expr.CompiledEffectV3.compile(json.dumps(v3_sec["program"]))
    assert set(prog_v3.output_channels) == {"pump", "dimmer", "motor_x"}
    assert prog_v3.work_units > 0
    fids: list[str] = v3_sec["fixture_ids"]
    n_fx = len(fids)
    # Golden vector evaluates with default zeroed spatial axes (matching legacy eval context)
    xs = [0.0] * n_fx
    ys = [0.0] * n_fx
    zs = [0.0] * n_fx
    idx_vec = [float(i) for i in range(n_fx)]
    u_vec = [float(i) / max(1, n_fx - 1) for i in range(n_fx)]
    macro_defaults = {str(m["key"]): float(m["default"]) for m in v3_sec["program"]["macros"]}
    for ev_row in v3_sec["evaluations"]:
        ctx: dict[str, Any] = {
            "t": float(ev_row["t"]),
            "n": float(n_fx),
            "fps": 40.0,
            "i": idx_vec,
            "u": u_vec,
            "x": xs,
            "y": ys,
            "z": zs,
            **macro_defaults,
        }
        got_map = prog_v3.evaluate(n_fx, ctx)
        for ch_name, expected_vals in ev_row["outputs"].items():
            assert list(got_map[ch_name]) == expected_vals, f"EffectV3 mismatch at t={ev_row['t']} ch={ch_name}"

    # 2. EffectProgramV2 iterated bit-exact
    v2_sec = vec["effect_program_v2_iterated"]
    prog_v2 = wc_expr.CompiledEffectV2.compile(json.dumps(v2_sec["program"]))
    assert "pump" in prog_v2.output_channels
    v2_params = {str(p["key"]): float(p["default"]) for p in v2_sec["program"]["params"]}
    for ev_row in v2_sec["evaluations"]:
        n2 = len(ev_row["outputs"]["pump"])
        ctx2: dict[str, Any] = {
            "t": float(ev_row["t"]),
            "n": float(n2),
            "i": [float(i) for i in range(n2)],
            "u": [float(i) / max(1, n2 - 1) for i in range(n2)],
            **v2_params,
        }
        got2 = prog_v2.evaluate(n2, ctx2)
        for ch_name, expected_vals in ev_row["outputs"].items():
            assert list(got2[ch_name]) == expected_vals, f"EffectV2 mismatch at t={ev_row['t']} ch={ch_name}"

    # 3. ClipPostProgram plain + signal_chain exact parity
    post_sec = vec["clip_post_program"]
    plain_post = wc_expr.CompiledClipPost.compile(json.dumps(post_sec["plain_program"]))
    assert plain_post.name == "oracle_clip_post"
    assert plain_post.enabled is True
    n_p = 8
    post_ctx: dict[str, Any] = {
        "t": 0.25,
        "n": float(n_p),
        "i": [float(i) for i in range(n_p)],
        "u": [float(i) / (n_p - 1) for i in range(n_p)],
        "pump": [0.0, 40.0, 80.0, 120.0, 160.0, 200.0, 240.0, 255.0],
        "dimmer": [80.0] * n_p,
        "ref_pump": [0.0, 0.0, 0.0, 0.0, 200.0, 200.0, 200.0, 200.0],
    }
    plain_f64 = plain_post.evaluate_f64(n_p, post_ctx)
    for ch_name, expected_vals in post_sec["plain_outputs"].items():
        assert plain_f64[ch_name] == pytest.approx(expected_vals, abs=1e-5)

    sc_post = wc_expr.CompiledClipPost.compile(json.dumps(post_sec["signal_chain_program"]))
    sc_f64 = sc_post.evaluate_f64(n_p, post_ctx)
    for ch_name, expected_vals in post_sec["signal_chain_outputs"].items():
        assert sc_f64[ch_name] == pytest.approx(expected_vals, abs=1e-5)


def test_expr_sandbox_rejects_all_23_golden_vectors() -> None:
    vec = _load_json(CONTRACTS_DIR / "effect_v3_and_clip_post_ast_vectors.json")
    rejections: list[dict[str, Any]] = vec["sandbox_rejections"]
    assert len(rejections) == 23

    for item in rejections:
        target = item["target"]
        label = item["label"]
        if target in ("strict_expr", "legacy_safe_eval"):
            program = {
                "name": label,
                "enabled": True,
                "parameters": {},
                "outputs": {"pump": item["expr"]},
            }
            with pytest.raises(ValueError, match=r".+"):
                wc_expr.CompiledClipPost.compile(json.dumps(program))
        elif target == "clip_post_runtime":
            program = {
                "name": label,
                "enabled": True,
                "parameters": {},
                "outputs": {"pump": item["expr"]},
            }
            compiled = wc_expr.CompiledClipPost.compile(json.dumps(program))
            with pytest.raises(ValueError, match=r".+"):
                compiled.evaluate(4, {"t": 0.0, "n": 4.0, "pump": [0.0, 1.0, 2.0, 3.0]})
        elif target == "clip_post_budget":
            compiled = wc_expr.CompiledClipPost.compile(
                json.dumps(
                    {
                        "name": "budget_test",
                        "enabled": True,
                        "parameters": {},
                        "outputs": {"pump": "pump"},
                    }
                )
            )
            with pytest.raises(ValueError, match=r".+"):
                compiled.evaluate(9000, {"t": 0.0, "n": 9000.0, "pump": [1.0] * 9000})
        elif target == "effect_v2_iter":
            bad_v2 = {
                "kind": "qascade.effect_program",
                "version": 2,
                "name": label,
                "params": [],
                "iteration": {
                    "dt": 0.05,
                    "steps": "30",
                    "max_steps": 16,
                    "overflow": "error",
                    "states": [{"name": "vel", "shape": "fixture", "init": "1.0"}],
                    "update": {"vel": "vel + 1.0"},
                },
                "outputs": {"pump": "clip(vel, 0, 255)"},
            }
            compiled_v2 = wc_expr.CompiledEffectV2.compile(json.dumps(bad_v2))
            with pytest.raises(ValueError, match=r".+"):
                compiled_v2.evaluate(4, {"t": 0.0, "n": 4.0})
        elif target == "effect_v3_schema":
            bad_v3 = {
                "kind": "qascade.effect_program",
                "version": 3,
                "name": label,
                "macros": [{"key": "speed", "label": "Speed", "min": 0.0, "max": 1.0, "default": 0.5}],
                "outputs": {"pump": "speed * 255"},
            }
            with pytest.raises(ValueError, match=r".+"):
                wc_expr.CompiledEffectV3.compile(json.dumps(bad_v3))
        else:
            pytest.fail(f"Unhandled sandbox rejection target: {target} ({label})")


# ---------------------------------------------------------------------------
# 5. `_wubaiji_core.io`: frames_blob, PersistentUndoStore, journal, WASAPI
# ---------------------------------------------------------------------------


def test_io_frames_blob_undo_journal_and_wasapi() -> None:
    # 1. FramesBlob zstd & zlib roundtrip + corruption rejection
    # One universe ID + one f64 timestamp + one 512-byte DMX frame per entry.
    unis = [1, 2, 1, 2, 1, 2, 1, 2]
    n_frames = len(unis)
    ts_bytes = struct.pack(f"<{n_frames}d", *(i * 0.025 for i in range(n_frames)))
    raw_frames = bytes(((i * 37) % 256) for i in range(n_frames * 512))
    for codec in ("zstd", "zlib"):
        blob = wc_io.pack_frames_blob(unis, ts_bytes, raw_frames, codec=codec, level=3)
        out_unis, out_ts, out_frames = wc_io.unpack_frames_blob(blob)
        assert out_unis == unis
        assert out_ts == ts_bytes
        assert out_frames == raw_frames
    with pytest.raises(ValueError, match=r"corrupt|invalid|magic|blob|header|decompress"):
        wc_io.unpack_frames_blob(b"corrupt-blob-header")

    # 2. PersistentUndoStore structural deduplication + undo/redo/branch/diff
    doc0 = {"name": "Show", "bpm": 120.0, "tracks": [{"id": "t1", "val": 1}], "flags": {"a": True}}
    doc1 = {"name": "Show", "bpm": 128.0, "tracks": [{"id": "t1", "val": 2}], "flags": {"a": True}}
    doc2 = {"name": "Show", "bpm": 140.0, "tracks": [{"id": "t1", "val": 2}], "flags": {"a": False}}
    b0 = msgspec.msgpack.encode(doc0)
    b1 = msgspec.msgpack.encode(doc1)
    b2 = msgspec.msgpack.encode(doc2)

    store = wc_io.PersistentUndoStore(max_depth=16)
    s0 = store.capture_msgpack(b0, "init")
    s1 = store.capture_msgpack(b1, "bump bpm")
    assert len(store) == 2
    assert store.current_snapshot_id() == s1
    assert store.snapshot_label(s1) == "bump bpm"
    assert store.live_chunk_count() > 0
    assert msgspec.msgpack.decode(store.restore_msgpack(s0)) == doc0

    diff = store.diff_snapshots(s0, s1)
    assert len(diff["modified"]) >= 1
    assert diff["unchanged_leaves"] >= 1

    assert store.can_undo() is True
    assert store.can_redo() is False
    undone = store.undo()
    assert undone is not None
    assert undone[0] == s0
    assert msgspec.msgpack.decode(undone[1]) == doc0
    assert store.can_redo() is True

    # Branching capture truncates redo tail cleanly
    s2 = store.capture_msgpack(b2, "branch")
    assert store.can_redo() is False
    assert store.current_snapshot_id() == s2
    assert store.redo() is None
    store.clear()
    assert len(store) == 0

    # 3. Structural journal equality & delta roundtrip (`-0.0` vs `+0.0`, `bool` vs `int`)
    assert wc_io.tree_same_msgpack(msgspec.msgpack.encode(0.0), msgspec.msgpack.encode(-0.0)) is False
    assert wc_io.tree_same_msgpack(msgspec.msgpack.encode(True), msgspec.msgpack.encode(1)) is False
    assert wc_io.tree_same_msgpack(b0, b0) is True
    ops = wc_io.tree_delta_msgpack(b0, b2)
    patched = wc_io.apply_operations_msgpack(b0, ops)
    assert wc_io.tree_same_msgpack(patched, b2) is True
    assert msgspec.msgpack.decode(patched) == doc2

    # 4. WASAPI device enumeration & invalid-device error handling
    devices = wc_io.enumerate_wasapi_devices()
    assert isinstance(devices, list)
    for dev in devices:
        assert isinstance(dev["id"], str)
        assert isinstance(dev["name"], str)
        assert dev["default_sample_rate"] >= 0
    with pytest.raises((OSError, RuntimeError, ValueError)):
        wc_io.WasapiCaptureSession(device_id="nonexistent-wasapi-endpoint-id-9999")


# ---------------------------------------------------------------------------
# 6. `_wubaiji_core.dx12`: Live ABI v3 session & offline frame against engine DLL
# ---------------------------------------------------------------------------


def test_dx12_live_abi_v3_against_engine3d_dll() -> None:
    if not DX12_DLL_PATH.exists():
        pytest.skip(f"Compiled DX12 engine DLL not found at {DX12_DLL_PATH}")

    dll_str = str(DX12_DLL_PATH)
    assert wc_dx12.probe_dx12_abi_version(dll_str) == 3

    codec = Wb3dWireCodec()
    # Stateless CPU query (zero GPU allocation)
    q_defaults = codec.encode_query(QueryPayloadKind.QUERY_WORKSPACE_DEFAULTS, query_id=1)
    rep_defaults = wc_dx12.query_dx12_stateless_fb(dll_str, q_defaults)
    assert codec.has_wb3d_identifier(rep_defaults) is True
    dec_defaults = codec.decode_envelope(rep_defaults)
    assert dec_defaults.ok is True
    defaults_json = json.loads(dec_defaults.data["json_utf8"])
    assert defaults_json["version"] == 1
    assert {"environment", "look", "environment_art", "water_source_policy", "simulation_settings"}.issubset(
        defaults_json.keys()
    )

    # Corrupt FlatBuffer rejected cleanly (no crash)
    with pytest.raises((ValueError, RuntimeError)):
        wc_dx12.query_dx12_stateless_fb(dll_str, b"NOT_A_WB3D_FLATBUFFER")

    # Live headless WARP DX12 session lifecycle
    sess = wc_dx12.Dx12SessionBridge(
        dll_str,
        width=320,
        height=180,
        headless=True,
        prefer_warp=True,
    )
    try:
        assert sess.abi_version() == 3
        assert sess.is_open() is True
        sess.configure_viewport(320, 180, 1.0, False)
        sess.push_dmx_universes("", 1, 1, 1, 1, 1, 0.025, 0.025, 0, [(1, 1, bytes([128] * 512))])
        sess.push_spatial_poses([(0, 0.0, 0.0, 0.0, 0.0)])
        sess.push_input(0, 0, 0, 0, 10.0, 20.0, 0.0, 0.0, "")

        cmd = codec.encode_cmd_set_camera(preset=1, frame_all=True)
        sess.submit_command_fb(cmd)

        ev_fb = sess.poll_events_fb()
        if ev_fb is not None:
            assert codec.has_wb3d_identifier(ev_fb) is True

        rep_caps = sess.query_fb(codec.encode_query(QueryPayloadKind.QUERY_CAPABILITIES, query_id=2))
        assert codec.decode_envelope(rep_caps).ok is True

        rep_timing = sess.query_fb(codec.encode_query(QueryPayloadKind.QUERY_FRAME_TIMING, query_id=3))
        assert codec.decode_envelope(rep_timing).ok is True

        # Offline deterministic WARP DX12 RGBA16F render (pixel_format=1 -> 8 bytes/pixel)
        pixels, row_stride, meta_fb = sess.render_offline_frame(
            320,
            180,
            1,
            0,
            0,
            0.0,
            0.0,
            203.0,
            1000.0,
            [(1, 1, bytes([128] * 512))],
        )
        assert row_stride == 320 * 8
        assert len(pixels) == 320 * 180 * 8
        assert any(b != 0 for b in pixels)
        assert len(meta_fb) > 0

        # Invalid DMX universe payload length raises ValueError cleanly
        with pytest.raises(ValueError, match=r"512|length|slots"):
            sess.push_dmx_universes("", 2, 2, 1, 1, 1, 0.05, 0.05, 0, [(1, 1, bytes(16))])
    finally:
        sess.close()
        sess.close()  # idempotent double close

    assert sess.is_open() is False
    with pytest.raises(RuntimeError):
        sess.configure_viewport(320, 180, 1.0, False)
