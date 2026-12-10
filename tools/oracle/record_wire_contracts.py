"""Tier-3 Wire & Format Contract Golden Vector Recorder.

Strictly READ-ONLY against `01-源码-worktree`. Captures exact reference wire bytes,
AST evaluation outputs, sandbox rejections, and file-format roundtrip contracts into:
    `05-重构-v3-clean/golden_baselines/contracts/`
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import struct
import sys
import tempfile
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(os.environ.get("WUBAIJI_ORACLE_ROOT") or Path(__file__).resolve().parents[3])
REF_ROOT = WORKSPACE_ROOT / "01-源码-worktree"
CLEAN_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = CLEAN_ROOT / "golden_baselines" / "contracts"


def _bootstrap_ref_env() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["PYTHONHASHSEED"] = "0"
    for p in (str(REF_ROOT), str(REF_ROOT / "render_lab")):
        if p not in sys.path:
            sys.path.insert(0, p)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_default(o: Any) -> Any:
    if hasattr(o, "value"):
        return o.value
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return dataclasses.asdict(o)
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, Path):
        return str(o)
    if isinstance(o, (bytes, bytearray)):
        return o.hex()
    return str(o)


def _write_json(filename: str, doc: dict[str, Any]) -> dict[str, Any]:
    path = OUT_DIR / filename
    raw = json.dumps(doc, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")
    path.write_bytes(raw)
    return {"file": filename, "bytes": len(raw), "sha256": _sha256_bytes(raw)}


# ── 1. Art-Net 4 Contracts ───────────────────────────────────────────────────


def record_artnet4() -> dict[str, Any]:
    from src.core.timecode_decode import artnet_timecode_seconds, is_valid_artnet_timecode
    from src.network import artnet_node as an

    artdmx_cases = []
    test_payloads = [
        ("empty_0b_padded_to_2", 0, b""),
        ("single_1b_padded_to_2", 1, b"\xab"),
        ("even_2b", 15, b"\x01\x02"),
        ("odd_3b_padded_to_4", 16, b"\x10\x20\x30"),
        ("odd_17b_padded_to_18", 256, bytes(range(1, 18))),
        ("full_512b", 32767, bytes((i * 7 + 3) & 0xFF for i in range(512))),
        ("universe_wrap_32768", 32768, b"\xff\x80\x40\x20"),
        ("oversize_600b_truncated_to_512", 42, bytes(i & 0xFF for i in range(600))),
    ]
    for label, uni, payload in test_payloads:
        pkt = an._build_artdmx(uni, payload)
        parsed = an._parse_artdmx(pkt)
        p_uni, p_data = parsed if parsed is not None else (None, None)
        artdmx_cases.append(
            {
                "label": label,
                "input_universe": uni,
                "input_len": len(payload),
                "input_hex_head": payload[:16].hex(),
                "packet_len": len(pkt),
                "wire_length_field": struct.unpack(">H", pkt[16:18])[0],
                "wire_universe_field": struct.unpack("<H", pkt[14:16])[0],
                "packet_sha256": _sha256_bytes(pkt),
                "packet_hex": pkt.hex() if len(pkt) <= 64 else pkt[:32].hex() + "..." + pkt[-16:].hex(),
                "parsed_universe": p_uni,
                "parsed_512b_sha256": _sha256_bytes(bytes(p_data)) if p_data is not None else None,
            }
        )

    artpoll_cases = []
    for ttm, prio in ((0, 0), (1, 0x10), (3, 0x80), (0xFF, 0xFF)):
        pkt = an._build_artpoll(ttm, prio)
        artpoll_cases.append(
            {
                "talk_to_me_in": ttm,
                "priority_in": prio,
                "packet_len": len(pkt),
                "packet_hex": pkt.hex(),
                "parsed": an._parse_artpoll(pkt),
            }
        )

    reply_cases = []
    for ip, port, short, long_n in (
        ("192.168.1.50", 6454, "Wubaiji DMX", "Wubaiji ULTRA Art-Net 4 Node"),
        ("invalid-ip", 6454, "Fallback", "Invalid IP falls back to 127.0.0.1"),
    ):
        pkt = an._build_artpollreply(ip, port, short, long_n)
        reply_cases.append(
            {
                "ip_in": ip,
                "port_in": port,
                "short_in": short,
                "long_in": long_n,
                "packet_len": len(pkt),
                "packet_sha256": _sha256_bytes(pkt),
                "packet_hex_head64": pkt[:64].hex(),
                "parsed": an._parse_artpollreply(pkt),
            }
        )

    tc_cases = []
    for h, m, s, f, tc_type in (
        (0, 0, 0, 0, 0),  # 24fps
        (0, 1, 2, 12, 1),  # 25fps
        (0, 1, 0, 2, 2),  # 29.97 DF valid after skip
        (0, 1, 0, 0, 2),  # 29.97 DF invalid skipped frame ;00
        (0, 10, 0, 0, 2),  # 29.97 DF valid multiple of 10 min
        (1, 23, 45, 29, 3),  # 30fps
        (24, 0, 0, 0, 3),  # invalid hour=24
        (0, 0, 0, 24, 0),  # invalid frame=24 for 24fps
    ):
        pkt = (
            an.ARTNET_HEADER
            + struct.pack("<H", an.OPCODE_TIMECODE)
            + struct.pack(">H", 14)
            + b"\x00\x00"
            + bytes((f & 0xFF, s & 0xFF, m & 0xFF, h & 0xFF, tc_type & 0xFF))
        )
        tc_cases.append(
            {
                "input": {"h": h, "m": m, "s": s, "f": f, "tc_type": tc_type},
                "packet_hex": pkt.hex(),
                "valid": is_valid_artnet_timecode(h, m, s, f, tc_type),
                "seconds": artnet_timecode_seconds(h, m, s, f, tc_type),
                "parsed": list(an._parse_arttimecode(pkt)) if an._parse_arttimecode(pkt) is not None else None,
            }
        )

    invalid_packets = [
        {
            "label": "bad_header",
            "hex": b"NotArtN\x00\x00\x50\x00\x0e\x00\x00\x00\x00\x00\x02\xaa\xbb".hex(),
            "parsed": an._parse_artdmx(b"NotArtN\x00\x00\x50\x00\x0e\x00\x00\x00\x00\x00\x02\xaa\xbb"),
        },
        {
            "label": "length_1_rejected",
            "hex": (
                an.ARTNET_HEADER
                + struct.pack("<H", an.OPCODE_DMX)
                + struct.pack(">H", 14)
                + b"\x00\x00\x00\x00"
                + struct.pack(">H", 1)
                + b"\xff"
            ).hex(),
            "parsed": an._parse_artdmx(
                an.ARTNET_HEADER
                + struct.pack("<H", an.OPCODE_DMX)
                + struct.pack(">H", 14)
                + b"\x00\x00\x00\x00"
                + struct.pack(">H", 1)
                + b"\xff"
            ),
        },
        {
            "label": "truncated_payload",
            "hex": (
                an.ARTNET_HEADER
                + struct.pack("<H", an.OPCODE_DMX)
                + struct.pack(">H", 14)
                + b"\x00\x00\x00\x00"
                + struct.pack(">H", 10)
                + b"\x01\x02"
            ).hex(),
            "parsed": an._parse_artdmx(
                an.ARTNET_HEADER
                + struct.pack("<H", an.OPCODE_DMX)
                + struct.pack(">H", 14)
                + b"\x00\x00\x00\x00"
                + struct.pack(">H", 10)
                + b"\x01\x02"
            ),
        },
    ]

    doc = {
        "schema_version": "wubaiji.contract_artnet4/v1",
        "port": an.ARTNET_PORT,
        "header_hex": an.ARTNET_HEADER.hex(),
        "opcodes": {
            "DMX": an.OPCODE_DMX,
            "POLL": an.OPCODE_POLL,
            "REPLY": an.OPCODE_REPLY,
            "TIMECODE": an.OPCODE_TIMECODE,
        },
        "artdmx_cases": artdmx_cases,
        "artpoll_cases": artpoll_cases,
        "artpollreply_cases": reply_cases,
        "arttimecode_cases": tc_cases,
        "invalid_packets": invalid_packets,
    }
    return _write_json("artnet4_vectors.json", doc)


# ── 2. sACN E1.31 Contracts ──────────────────────────────────────────────────


def record_sacn_e131() -> dict[str, Any]:
    from src.network import sacn_node as sn

    # Use deterministic 16-byte CID temporarily in memory (never touches disk!)
    fixed_cid = bytes.fromhex("57554241494a495f4f5241434c455f31")  # "WUBAIJI_ORACLE_1"
    orig_cid = sn._SOURCE_CID
    sn._SOURCE_CID = fixed_cid
    try:
        packet_cases = []
        for label, uni, payload, prio, seq in (
            ("u1_seq0_4b", 1, b"\x11\x22\x33\x44", 100, 0),
            ("u1_seq255_wrap", 1, b"\xaa\xbb", 100, 255),
            ("u1_seq256_mod256_to_0", 1, b"\xaa\xbb", 100, 256),
            ("u1_seq257_mod256_to_1", 1, b"\xaa\xbb", 100, 257),
            ("u256_prio200_512b", 256, bytes((i * 13 + 5) & 0xFF for i in range(512)), 200, 42),
            ("u63999_max_universe", 63999, b"\x01\x02\x03\x04\x05\x06", 150, 128),
        ):
            pkt = sn._build_sacn(uni, payload, priority=prio, seq=seq)
            hdr = sn._sacn_header_fields(pkt)
            parsed = sn._parse_sacn(pkt)
            packet_cases.append(
                {
                    "label": label,
                    "universe": uni,
                    "priority": prio,
                    "seq_in": seq,
                    "wire_seq_byte": pkt[111],
                    "multicast_addr": sn._universe_to_multicast(uni),
                    "packet_len": len(pkt),
                    "packet_sha256": _sha256_bytes(pkt),
                    "packet_hex": pkt.hex() if len(pkt) <= 140 else pkt[:130].hex() + "..." + pkt[-16:].hex(),
                    "header_fields": list(hdr) if hdr else None,
                    "parsed_universe": parsed[0] if parsed else None,
                    "parsed_512b_sha256": _sha256_bytes(bytes(parsed[1])) if parsed else None,
                }
            )

        # Edge/rejection cases: universe 0, universe 64000, non-zero DMX start code, StreamTerminated bit
        base_pkt = bytearray(sn._build_sacn(1, b"\x10\x20\x30\x40", priority=100, seq=7))
        terminated_pkt = bytearray(base_pkt)
        terminated_pkt[112] |= 0x40
        bad_startcode_pkt = bytearray(base_pkt)
        bad_startcode_pkt[125] = 0x17
        uni0_pkt = bytearray(sn._build_sacn(0, b"\x10\x20", priority=100, seq=1))
        uni64000_pkt = bytearray(sn._build_sacn(64000, b"\x10\x20", priority=100, seq=1))

        edge_cases = [
            {
                "label": "stream_terminated_flag_0x40",
                "header_fields": list(sn._sacn_header_fields(bytes(terminated_pkt))),
                "parsed_valid": sn._parse_sacn(bytes(terminated_pkt)) is not None,
            },
            {
                "label": "nonzero_start_code_0x17_rejected",
                "header_fields": list(sn._sacn_header_fields(bytes(bad_startcode_pkt))),
                "parsed_valid": sn._parse_sacn(bytes(bad_startcode_pkt)) is not None,
            },
            {
                "label": "universe_0_rejected",
                "header_fields": sn._sacn_header_fields(bytes(uni0_pkt)),
                "parsed_valid": sn._parse_sacn(bytes(uni0_pkt)) is not None,
            },
            {
                "label": "universe_64000_rejected",
                "header_fields": sn._sacn_header_fields(bytes(uni64000_pkt)),
                "parsed_valid": sn._parse_sacn(bytes(uni64000_pkt)) is not None,
            },
        ]
    finally:
        sn._SOURCE_CID = orig_cid

    doc = {
        "schema_version": "wubaiji.contract_sacn_e131/v1",
        "port": sn.SACN_PORT,
        "cid_byte_slice": [22, 38],
        "fixed_test_cid_hex": fixed_cid.hex(),
        "source_name_hex": sn._SOURCE_NAME.hex(),
        "source_timeout_sec": sn.SACN_SOURCE_TIMEOUT_SEC,
        "seq_stale_window": sn.SACN_SEQ_STALE_WINDOW,
        "packet_cases": packet_cases,
        "edge_cases": edge_cases,
    }
    return _write_json("sacn_e131_vectors.json", doc)


# ── 3. Pangolin BEYOND SNTC UDP 8405 Contracts ──────────────────────────────


def record_sntc_udp8405() -> dict[str, Any]:
    from src.network.sntc_preview_clock_output import (
        SNTC_PORT,
        SntcClockState,
        encode_sntc_clock_frame,
    )

    valid_cases = []
    for label, frame_no, fps, state, sender_id in (
        ("zero_stop_30fps", 0, 30, SntcClockState.STOP, b"WBJU"),
        ("frame1_play_30fps", 1, 30, SntcClockState.PLAY, b"WBJU"),
        ("1min_jump_25fps", 25 * 60 + 12, 25, SntcClockState.JUMP, b"QASC"),
        ("1h23m45s19f_play_40fps", ((1 * 60 + 23) * 60 + 45) * 40 + 19, 40, SntcClockState.PLAY, b"WBJU"),
        ("max_24h_minus_1_30fps", 24 * 3600 * 30 - 1, 30, SntcClockState.PLAY, b"\x01\x02\x03\x04"),
        ("high_fps_255", 255 * 10 + 254, 255, SntcClockState.JUMP, b"\xff\xfe\xfd\xfc"),
    ):
        pkt = encode_sntc_clock_frame(frame_no, fps, state=state, sender_id=sender_id)
        valid_cases.append(
            {
                "label": label,
                "frame_number": frame_no,
                "fps": fps,
                "state": state.name,
                "state_int": int(state),
                "sender_id_hex": sender_id.hex(),
                "packet_len": len(pkt),
                "packet_hex": pkt.hex(),
                "fields": {
                    "magic": pkt[:4].decode("ascii"),
                    "fps": pkt[4],
                    "hours": pkt[5],
                    "minutes": pkt[6],
                    "seconds": pkt[7],
                    "frame": pkt[8],
                    "state": pkt[9],
                    "sender_id_hex": pkt[10:14].hex(),
                    "checksum_be16": int.from_bytes(pkt[14:16], "big"),
                },
            }
        )

    rejection_cases = []
    for label, fn, fps, state, sid in (
        ("fps_0_rejected", 0, 0, SntcClockState.STOP, b"WBJU"),
        ("fps_256_rejected", 0, 256, SntcClockState.STOP, b"WBJU"),
        ("frame_negative_rejected", -1, 30, SntcClockState.PLAY, b"WBJU"),
        ("frame_24h_overflow_rejected", 24 * 3600 * 30, 30, SntcClockState.PLAY, b"WBJU"),
        ("sender_id_3b_rejected", 0, 30, SntcClockState.PLAY, b"WBJ"),
        ("sender_id_5b_rejected", 0, 30, SntcClockState.PLAY, b"WBJU1"),
        ("invalid_state_int_rejected", 0, 30, 3, b"WBJU"),
    ):
        err = None
        try:
            encode_sntc_clock_frame(fn, fps, state=state, sender_id=sid)  # type: ignore[arg-type]
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        rejection_cases.append({"label": label, "rejected": err is not None, "error": err})

    doc = {
        "schema_version": "wubaiji.contract_sntc_udp8405/v1",
        "port": SNTC_PORT,
        "packet_length_bytes": 16,
        "wire_layout": (
            "b'SNTC'(4B) + fps(1B) + hours(1B) + minutes(1B) + seconds(1B) + "
            "frame(1B) + state(1B) + sender_id(4B) + sum16_be(2B)"
        ),
        "states": {s.name: int(s) for s in SntcClockState},
        "valid_cases": valid_cases,
        "rejection_cases": rejection_cases,
    }
    return _write_json("sntc_udp8405_vectors.json", doc)


# ── 4. effect_program/v3 & ClipPostProgram AST + Sandbox Rejections ──────────


def record_ast_and_sandbox() -> dict[str, Any]:
    import numpy as np
    from src.engine.clip_post_program import ClipPostProgramEvaluator
    from src.ui.effect_ai_program_runtime import compile_program, evaluate_program
    from src.utils.safe_expression import compile_strict_expression, eval_strict_expression, safe_eval_expression

    # Valid qascade.effect_program/v3 (macros MUST be ordered macro_1..macro_3..5!)
    v3_program = {
        "kind": "qascade.effect_program",
        "version": 3,
        "name": "oracle_spatial_fountain_v3",
        "description": "Deterministic golden test program for effect_program/v3",
        "macros": [
            {
                "key": "macro_1",
                "label": "速度",
                "type": "float",
                "default": 1.5,
                "min_val": 0.1,
                "max_val": 8.0,
                "step": 0.1,
                "unit": "Hz",
            },
            {
                "key": "macro_2",
                "label": "相位",
                "type": "float",
                "default": 0.75,
                "min_val": 0.0,
                "max_val": 4.0,
                "step": 0.05,
                "unit": "",
            },
            {
                "key": "macro_3",
                "label": "基线",
                "type": "float",
                "default": 40.0,
                "min_val": 0.0,
                "max_val": 200.0,
                "step": 1.0,
                "unit": "",
            },
        ],
        "variables": [
            {"name": "phase", "expr": "t * macro_1 * tau + u * macro_2 * pi + x * 0.5"},
            {"name": "wave", "expr": "0.5 + 0.5 * sin(phase)"},
            {"name": "neighbor_avg", "expr": "0.5 * (roll(wave, 1) + roll(wave, -1))"},
        ],
        "outputs": {
            "pump": "clip(macro_3 + (255 - macro_3) * (0.7 * wave + 0.3 * neighbor_avg), 0, 255)",
            "dimmer": "clip(255 * where(wave > 0.25, wave, 0.0), 0, 255)",
            "motor_x": "clip(128 + 90 * cos(phase * 0.5), 0, 255)",
        },
    }
    fids = [f"fx_{i}" for i in range(8)]
    positions = {fid: {"x": float(i % 4) * 2.0, "y": float(i // 4) * 2.0, "z": 0.0} for i, fid in enumerate(fids)}
    cp_v3 = compile_program(v3_program)
    v3_evals = []
    for t in (0.0, 0.25, 0.5, 1.0, 2.0):
        res = evaluate_program(
            cp_v3,
            t=t,
            params={"macro_1": 1.5, "macro_2": 0.75, "macro_3": 40.0},
            fps=40.0,
            n=8,
            fixture_ids=fids,
            positions=positions,
        )
        v3_evals.append({"t": t, "outputs": {k: [int(v) for v in vals] for k, vals in res.items()}})

    # Valid qascade.effect_program v2 with bounded iteration
    v2_iter_program = {
        "kind": "qascade.effect_program",
        "version": 2,
        "name": "oracle_iterated_wave_v2",
        "description": "Bounded iteration golden vector",
        "params": [
            {
                "key": "decay",
                "label": "衰减",
                "type": "float",
                "default": 0.85,
                "min_val": 0.1,
                "max_val": 0.99,
                "step": 0.01,
                "unit": "",
            },
        ],
        "variables": [
            {"name": "seed_amp", "expr": "200.0 * (1.0 - u * 0.5)"},
        ],
        "iteration": {
            "dt": 0.05,
            "steps": "floor(t / dt)",
            "max_steps": 16,
            "overflow": "hold",
            "states": [
                {"name": "vel", "shape": "fixture", "init": "seed_amp"},
            ],
            "variables": [
                {"name": "diffused", "expr": "0.5 * vel + 0.25 * (roll(vel, 1) + roll(vel, -1))"},
            ],
            "update": {
                "vel": "diffused * decay",
            },
        },
        "outputs": {
            "pump": "clip(vel, 0, 255)",
        },
    }
    cp_v2 = compile_program(v2_iter_program)
    v2_evals = []
    for t in (0.0, 0.1, 0.25, 0.5, 1.5):  # 1.5s -> 30 steps clamped by overflow=hold to 16!
        res = evaluate_program(cp_v2, t=t, params={"decay": 0.85}, fps=40.0, n=8, fixture_ids=fids, positions=positions)
        v2_evals.append({"t": t, "outputs": {k: [int(v) for v in vals] for k, vals in res.items()}})

    # Valid ClipPostProgram (AST + Modifier Studio signal_chain)
    post_raw = {
        "name": "oracle_clip_post",
        "enabled": True,
        "parameters": {"param_1": 0.6, "param_2": 20.0},
        "outputs": {
            "pump": "clip(pump * param_1 + param_2 * sin(t * 2 * pi + u * pi), 0, 255)",
            "dimmer": "clip(maximum(dimmer, ref_pump * 0.8), 0, 255)",
        },
    }
    ev_post = ClipPostProgramEvaluator.compile(post_raw)
    post_ctx = {
        "t": 0.25,
        "i": np.arange(8, dtype=np.float64),
        "n": 8.0,
        "u": np.linspace(0.0, 1.0, 8, dtype=np.float64),
        "pump": np.array([0, 40, 80, 120, 160, 200, 240, 255], dtype=np.float64),
        "dimmer": np.array([10, 20, 30, 40, 50, 60, 70, 80], dtype=np.float64),
        "ref_pump": np.array([100, 100, 100, 100, 200, 200, 200, 200], dtype=np.float64),
    }
    post_out = ev_post.evaluate(post_ctx, fixtures=8)

    post_chain_raw = {
        "name": "oracle_post_signal_chain",
        "enabled": True,
        "parameters": {},
        "outputs": {"pump": "pump"},
        "signal_chain": [
            {"kind": "signal_gain", "params": {"gain": 1.25, "offset": 0.05}},
            {"kind": "signal_limit", "params": {"min": 0.1, "max": 0.9}},
            {"kind": "signal_quantize", "params": {"steps": 8}},
        ],
    }
    ev_chain = ClipPostProgramEvaluator.compile(post_chain_raw)
    post_chain_out = ev_chain.evaluate(post_ctx, fixtures=8)

    # Sandbox Rejection Vectors (MUST all reject!)
    sandbox_rejections = []
    strict_bad_cases = [
        ("lambda_forbidden", "lambda x: x", {"x"}),
        ("dunder_import", "__import__('os').system('echo hi')", {"x"}),
        ("private_attr_access", "x.__class__", {"x"}),
        ("private_var_name", "_secret + 1", {"x", "_secret"}),
        ("subscript_forbidden_in_strict", "x[0]", {"x"}),
        ("list_comp_forbidden", "[i for i in x]", {"x", "i"}),
        ("dict_literal_forbidden", "{'a': 1}", {"x"}),
        ("walrus_namedexpr_forbidden", "(y := x + 1)", {"x"}),
        ("keyword_arg_forbidden", "clip(x, a_min=0, a_max=1)", {"x"}),
        ("unknown_func_eval", "eval('1+1')", {"x"}),
        ("pow_exp_gt_8", "x ** 9", {"x"}),
        ("pow_non_const_exp", "x ** y", {"x", "y"}),
        ("literal_gt_1e6", "x + 1000001", {"x"}),
        ("depth_gt_16", "(" * 20 + "x" + ")" * 20 + " + " + "+".join(["1"] * 20), {"x"}),
        ("nodes_gt_256", " + ".join(["x"] * 150), {"x"}),
    ]
    for label, expr, names in strict_bad_cases:
        err = None
        try:
            se = compile_strict_expression(expr, frozenset(names))
            # If compile didn't raise (e.g. deep parens don't add AST depth in Python), test eval too
            _ = eval_strict_expression(se, {"x": np.array([1.0, 2.0])})
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        sandbox_rejections.append(
            {"target": "strict_expr", "label": label, "expr": expr[:80], "rejected": err is not None, "error": err}
        )

    # Explicit deep AST nesting (>16 unary/binary levels)
    deep_expr = "sin(" * 18 + "x" + ")" * 18
    err_deep = None
    try:
        compile_strict_expression(deep_expr, frozenset({"x"}))
    except Exception as exc:  # noqa: BLE001
        err_deep = f"{type(exc).__name__}: {exc}"
    sandbox_rejections.append(
        {
            "target": "strict_expr",
            "label": "call_depth_18_gt_16",
            "expr": deep_expr,
            "rejected": err_deep is not None,
            "error": err_deep,
        }
    )

    # Runtime NaN/Inf rejection in ClipPostProgram
    for label, expr in (("nan_sqrt_neg", "sqrt(-1.0 + x * 0)"), ("div_by_zero", "1.0 / (x * 0.0)")):
        err = None
        try:
            ev_bad = ClipPostProgramEvaluator.compile({"name": label, "outputs": {"pump": expr}})
            ev_bad.evaluate({"x": np.array([1.0, 2.0])}, fixtures=2)
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        sandbox_rejections.append(
            {"target": "clip_post_runtime", "label": label, "expr": expr, "rejected": err is not None, "error": err}
        )

    # Work budget overflow in ClipPostProgram (> 8192 fixtures)
    err_work = None
    try:
        ev_post.evaluate(post_ctx, fixtures=9000)
    except Exception as exc:  # noqa: BLE001
        err_work = f"{type(exc).__name__}: {exc}"
    sandbox_rejections.append(
        {
            "target": "clip_post_budget",
            "label": "fixtures_9000_gt_8192",
            "rejected": err_work is not None,
            "error": err_work,
        }
    )

    # Legacy safe_eval_expression rejection of 3-arg pow and forbidden attr
    for label, expr in (("legacy_3arg_pow", "pow(2, 3, 5)"), ("legacy_os_attr", "np.__dict__")):
        err = None
        try:
            safe_eval_expression(expr, {"x": 1.0})
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}: {exc}"
        sandbox_rejections.append(
            {"target": "legacy_safe_eval", "label": label, "expr": expr, "rejected": err is not None, "error": err}
        )

    # Iteration overflow="error" rejection in effect_program v2
    v2_err_prog = json.loads(json.dumps(v2_iter_program))
    v2_err_prog["iteration"]["overflow"] = "error"
    err_ovf = None
    try:
        cp_ovf = compile_program(v2_err_prog)
        evaluate_program(cp_ovf, t=1.5, params={"decay": 0.85}, fps=40.0, n=8, fixture_ids=fids, positions=positions)
    except Exception as exc:  # noqa: BLE001
        err_ovf = f"{type(exc).__name__}: {exc}"
    sandbox_rejections.append(
        {
            "target": "effect_v2_iter",
            "label": "iter_overflow_error_rejected",
            "rejected": err_ovf is not None,
            "error": err_ovf,
        }
    )

    # v3 non-canonical macro key rejection (must be macro_1..macro_3..5)
    v3_bad_macro = json.loads(json.dumps(v3_program))
    v3_bad_macro["macros"][0]["key"] = "speed"
    err_m = None
    try:
        compile_program(v3_bad_macro)
    except Exception as exc:  # noqa: BLE001
        err_m = f"{type(exc).__name__}: {exc}"
    sandbox_rejections.append(
        {
            "target": "effect_v3_schema",
            "label": "v3_non_canonical_macro_key_rejected",
            "rejected": err_m is not None,
            "error": err_m,
        }
    )

    doc = {
        "schema_version": "wubaiji.contract_ast_sandbox/v1",
        "effect_program_v3": {
            "program": v3_program,
            "fixture_ids": fids,
            "positions": positions,
            "evaluations": v3_evals,
        },
        "effect_program_v2_iterated": {
            "program": v2_iter_program,
            "evaluations": v2_evals,
        },
        "clip_post_program": {
            "plain_program": post_raw,
            "plain_outputs": {k: [round(float(x), 6) for x in v] for k, v in post_out.items()},
            "signal_chain_program": post_chain_raw,
            "signal_chain_outputs": {k: [round(float(x), 6) for x in v] for k, v in post_chain_out.items()},
        },
        "sandbox_rejections": sandbox_rejections,
    }
    return _write_json("effect_v3_and_clip_post_ast_vectors.json", doc)


# ── 5. .dmxt v1/v2/v3, .dfix/ZipCrypto, MVR/GDTF, OTIO, QFPYRO Contracts ─────


def record_format_contracts() -> dict[str, Any]:
    import numpy as np
    from src.core.models import (
        ChannelType,
        Clip,
        DMXFrame,
        FixtureDefinition,
        FixtureInstance,
        Project,
        TimelineProgram,
        Track,
    )
    from src.core.mvr_gdtf import (
        DmxAddressSegment,
        MvrFixtureNode,
        MvrSceneDocument,
        build_xchange_message,
        identity_matrix_4x4,
        inspect_gdtf_12,
        matrix_4x4_to_mvr_text,
        mvr_matrix_to_4x4,
        package_gdtf,
        parse_dmx_address_text,
        parse_xchange_message,
        read_mvr_16,
        write_mvr_16,
    )
    from src.core.project_manager import ProjectManager
    from src.core.qfpyro_format import compile_qfpyro_to_e3d_visual, validate_qfpyro_doc
    from src.core.timeline_otio import (
        InterchangeError,
        read_programme,
        write_programme,
    )
    from src.ui.export_mvr import export_mvr

    from wubaiji.infrastructure.codecs.depence_codec import ZipCryptoStream

    # 5A. .dmxt v1 / v2 / v3 structural parity
    v1_dict = {
        "name": "legacy_v1_show",
        "bpm": 120.0,
        "fixture_defs": [{"id": "fd1", "name": "Jet", "channel_count": 2, "channels": ["pump", "valve"]}],
        "fixtures": [{"id": "f1", "def_id": "fd1", "name": "Jet1", "universe": 1, "start_channel": 1}],
        "tracks": [
            {
                "id": "t1",
                "name": "LegacyTrack",
                "universes": [1],
                "clips": [
                    {
                        "id": "c1",
                        "track_id": "t1",
                        "start_time": 0.0,
                        "duration": 2.0,
                        "frames": [{"universe": 1, "timestamp": 0.0, "data": [128, 255] + [0] * 510}],
                    }
                ],
            }
        ],
    }
    pm = ProjectManager()
    p_v1 = pm._load_from_dict(v1_dict)
    c_v1 = p_v1.tracks[0].clips[0]
    dmxt_v1_summary = {
        "loaded_name": p_v1.name,
        "program_count": len(p_v1.programs or []),
        "track_count": len(p_v1.tracks),
        "clip_default_hold_mode": c_v1.hold_mode,
        "clip_default_playback_rate": c_v1.playback_rate,
        "clip_default_fade_groups": c_v1.fade_groups,
        "clip_frame0_head4": [int(x) for x in c_v1.frames[0].data[:4]],
    }

    # v2/v3 full save/load file roundtrip in temp dir (NEVER touches 01-源码-worktree!)
    fd = FixtureDefinition(
        id="fd_v3",
        name="RGBWPump",
        channel_count=6,
        channels=[
            ChannelType.PUMP,
            ChannelType.DIMMER,
            ChannelType.RED,
            ChannelType.GREEN,
            ChannelType.BLUE,
            ChannelType.WHITE,
        ],
    )
    fx = [
        FixtureInstance(id="fx_1", def_id="fd_v3", name="Jet1", universe=1, start_channel=1, pos_x=1.0, pos_y=2.0),
        FixtureInstance(id="fx_2", def_id="fd_v3", name="Jet2", universe=1, start_channel=7, pos_x=3.0, pos_y=2.0),
    ]
    buf = np.zeros(512, dtype=np.uint8)
    buf[:12] = [200, 255, 255, 128, 64, 0, 180, 255, 64, 128, 255, 0]
    clip_v3 = Clip(
        id="clip_v3",
        track_id="tr_v3",
        start_time=1.0,
        duration=4.0,
        frames=[DMXFrame(universe=1, timestamp=0.0, data=buf)],
        clip_universes=[1],
        active_channels_by_universe={1: list(range(12))},
        hold_mode="last_frame",
        fade_in=0.5,
        fade_out=0.5,
        fade_groups=2,
        fade_group_mirror=True,
        effect_program_v3={
            "kind": "qascade.effect_program",
            "version": 3,
            "name": "test_v3",
            "macros": [],
            "variables": [],
            "outputs": {"pump": "128"},
        },
        macro_values={"speed": 1.2},
        post_process_programs=[{"name": "p1", "enabled": True, "outputs": {"pump": "pump * 0.9"}}],
    )
    tr_v3 = Track(id="tr_v3", name="MainWater", universes=[1], clips=[clip_v3])
    proj_v3 = Project(
        name="contract_v3_roundtrip",
        bpm=128.0,
        fixture_defs=[fd],
        fixtures=fx,
        tracks=[tr_v3],
        programs=[TimelineProgram(id="prog_1", name="Act I", tracks=[tr_v3])],
        current_program_id="prog_1",
        delay_function_presets={"ease_test": [0.0, 0.5, 1.0]},
    )
    with tempfile.TemporaryDirectory(prefix="wubaiji_oracle_fmt_") as tmp:
        tmp_path = Path(tmp)
        dmxt_path = tmp_path / "roundtrip_v3.dmxt"
        pm_save = ProjectManager()
        pm_save._project = proj_v3
        saved_ok = pm_save.save(str(dmxt_path))
        pm_reload = ProjectManager()
        loaded_ok = pm_reload.load(str(dmxt_path))
        rp = pm_reload.project
        rc = rp.tracks[0].clips[0]
        dmxt_v3_summary = {
            "saved_ok": bool(saved_ok),
            "loaded_ok": bool(loaded_ok),
            "file_bytes": dmxt_path.stat().st_size,
            "name_equal": rp.name == proj_v3.name,
            "bpm_equal": float(rp.bpm) == float(proj_v3.bpm),
            "hold_mode_equal": rc.hold_mode == "last_frame",
            "fade_group_mirror_equal": rc.fade_group_mirror is True,
            "effect_v3_preserved": bool(rc.effect_program_v3 and rc.effect_program_v3.get("name") == "test_v3"),
            "macro_values_preserved": rc.macro_values == {"speed": 1.2},
            "post_programs_preserved": len(rc.post_process_programs or []) == 1,
            "frame0_head12_equal": [int(x) for x in rc.frames[0].data[:12]] == [int(x) for x in buf[:12]],
            "substore_delay_presets_preserved": getattr(rp, "delay_function_presets", {})
            == {"ease_test": [0.0, 0.5, 1.0]},
        }

        # 5B. MVR 1.6 & GDTF 1.2 roundtrip + MVR-xchange framing
        gdtf_pkg = package_gdtf(fd, tmp_path)
        gdtf_summary = inspect_gdtf_12(gdtf_pkg.path)
        mvr_export_path = tmp_path / "export_contract.mvr"
        mvr_ok, mvr_msg = export_mvr(proj_v3, str(mvr_export_path))
        mvr_read = read_mvr_16(mvr_export_path)
        # Explicit MVR 1.6 write/read with multi-break address + transform matrix
        mvr_explicit = tmp_path / "explicit_mvr16.mvr"
        doc_mvr = MvrSceneDocument(
            provider="WubaijiOracle",
            fixtures=(
                MvrFixtureNode(
                    uuid="11111111-1111-4111-8111-111111111111",
                    name="FountainJet-01",
                    gdtf_spec=gdtf_pkg.path.name,
                    gdtf_mode=gdtf_pkg.mode,
                    local_matrix=identity_matrix_4x4(),
                    world_matrix=identity_matrix_4x4(),
                    addresses=(DmxAddressSegment(universe=2, address=17, dmx_break=1),),
                    fixture_id="101",
                ),
            ),
        )
        write_mvr_16(doc_mvr, mvr_explicit, gdtf_files={gdtf_pkg.path.name: gdtf_pkg.path.read_bytes()})
        mvr_explicit_read = read_mvr_16(mvr_explicit)
        xchg_frame = build_xchange_message("MVR_JOIN", {"StationUUID": "aaa", "StationName": "Wubaiji"})
        xchg_type, xchg_payload = parse_xchange_message(xchg_frame)
        mat_text = matrix_4x4_to_mvr_text(identity_matrix_4x4())
        mvr_gdtf_contract = {
            "proxy_gdtf": {
                "filename": gdtf_pkg.path.name,
                "mode": gdtf_pkg.mode,
                "footprint": gdtf_pkg.footprint,
                "is_layout_proxy": gdtf_pkg.is_layout_proxy,
                "inspected_manufacturer": gdtf_summary.manufacturer,
                "inspected_modes": [dataclasses.asdict(m) for m in gdtf_summary.modes],
            },
            "export_mvr": {
                "ok": bool(mvr_ok),
                "message_prefix": str(mvr_msg).split("到")[0].strip(),
                "fixture_count_readback": len(mvr_read.fixtures),
                "first_fixture_addresses": [dataclasses.asdict(a) for a in mvr_read.fixtures[0].addresses]
                if mvr_read.fixtures
                else [],
            },
            "explicit_mvr16_roundtrip": {
                "fixture_count": len(mvr_explicit_read.fixtures),
                "first_name": mvr_explicit_read.fixtures[0].name,
                "first_absolute_dmx": mvr_explicit_read.fixtures[0].addresses[0].to_absolute(),
                "parse_dmx_address_529": dataclasses.asdict(parse_dmx_address_text("529", dmx_break=1)),
                "identity_matrix_mvr_text": mat_text,
                "identity_matrix_roundtrip_ok": mvr_matrix_to_4x4(mat_text) == identity_matrix_4x4(),
            },
            "mvr_xchange_framing": {
                "wire_hex": xchg_frame.hex(),
                "parsed_type": xchg_type,
                "parsed_payload": xchg_payload,
            },
        }

        # 5C. OpenTimelineIO (.otio) roundtrip + security rejections
        otio_path = tmp_path / "show_contract.otio"
        prog = proj_v3.programs[0]
        write_programme(otio_path, prog, [{"t": 2.0, "text": "Drop", "color": "#EF994B"}], 40.0)
        otio_plan = read_programme(otio_path, fallback_rate=40.0)
        otio_rejections = []
        bad_otio_samples = [
            ("duplicate_json_key", '{"OTIO_SCHEMA":"Timeline.1","name":"a","name":"b"}'),
            ("nan_number", '{"OTIO_SCHEMA":"Timeline.1","name":"a","x":NaN}'),
            ("otio_ref_forbidden", '{"OTIO_SCHEMA":"Timeline.1","OTIO_REF":"x"}'),
            ("unsupported_schema", '{"OTIO_SCHEMA":"Timeline.1","tracks":{"OTIO_SCHEMA":"Evil.99"}}'),
            (
                "javascript_url_forbidden",
                '{"OTIO_SCHEMA":"Timeline.1","tracks":{"OTIO_SCHEMA":"Stack.1","children":[{"OTIO_SCHEMA":"Track.1","children":[{"OTIO_SCHEMA":"Clip.2","media_reference":{"OTIO_SCHEMA":"ExternalReference.1","target_url":"javascript:alert(1)"}}]}]}}',
            ),
            ("non_otio_extension", None),
        ]
        for label, payload_txt in bad_otio_samples:
            err = None
            try:
                if payload_txt is None:
                    read_programme(tmp_path / "bad.json")
                else:
                    p_bad = tmp_path / f"{label}.otio"
                    p_bad.write_text(payload_txt, encoding="utf-8")
                    read_programme(p_bad)
            except InterchangeError as exc:
                err = str(exc)
            otio_rejections.append({"label": label, "rejected": err is not None, "error": err})
        otio_contract = {
            "roundtrip": {
                "file_bytes": otio_path.stat().st_size,
                "programme_name": otio_plan.programme.name,
                "track_count": len(otio_plan.programme.tracks),
                "clip_count": sum(len(t.clips) for t in otio_plan.programme.tracks),
                "marker_count": len(otio_plan.markers),
                "first_marker": otio_plan.markers[0] if otio_plan.markers else None,
            },
            "security_rejections": otio_rejections,
        }

    # 5D. .dfix / ZipCrypto Info-ZIP keystream + raw deflate (-15) synthetic golden vectors
    synthetic_password = "wubaiji-zipcrypto-vector"
    synth_stream = ZipCryptoStream.from_password(synthetic_password.encode("utf-8"))
    synth_keys = (synth_stream.k0, synth_stream.k1, synth_stream.k2)
    sample_xml = (
        b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>\r\n'
        b'<Syncronorm_PackageFile PackageType="1"><TFixture IsAggregat="False"/></Syncronorm_PackageFile>'
    )
    comp = zlib.compressobj(level=6, method=zlib.DEFLATED, wbits=-15)
    raw_deflated = comp.compress(sample_xml) + comp.flush()
    assert zlib.decompress(raw_deflated, -15) == sample_xml
    # Encrypt/decrypt keystream vector using ZipCryptoStream.from_keys (Info-ZIP internal CRC state)
    # Note: ZipCrypto decrypt is stream-XOR; compute exact keystream by decrypting 0x00 bytes with fixed state!
    zero_block = b"\x00" * 32
    ks_synth = ZipCryptoStream.from_keys(*synth_keys).decrypt(zero_block)
    dfix_contract = {
        "synthetic_password_utf8": synthetic_password,
        "synthetic_keys_hex": [f"0x{k:08X}" for k in synth_keys],
        "zipcrypto_keystream_32b_hex": ks_synth.hex(),
        "raw_deflate_wbits": -15,
        "sample_xml_sha256": _sha256_bytes(sample_xml),
        "sample_raw_deflate_hex": raw_deflated.hex(),
        "structural_invariants": [
            "Exactly 1 root TFixture (IsAggregat=False, PatchedMode=Mode GUID); nested TFixture breaks DEPENCE control",
            "Feature.LinkedObjects.LinkedGUID MUST reference target's SpecifiedObjectGUID (not own GUID)",
            "Package.xml MUST start with UTF-8 BOM + <?xml version='1.0' encoding='utf-8'?> + CRLF",
            (
                "ZIP member uses standard ZipCrypto (flag=0x0001, method=8 raw deflate -15) "
                "with Info-ZIP internal CRC table"
            ),
        ],
    }

    # 5E. QFPYRO visual firework schema & compiler golden vector
    qfpyro_sample_path = REF_ROOT / "examples" / "grand_finale_showcase.qfpyro.json"
    qf_doc = json.loads(qfpyro_sample_path.read_text(encoding="utf-8"))
    qf_valid = validate_qfpyro_doc(qf_doc)
    qf_blob, qf_count = compile_qfpyro_to_e3d_visual(qf_valid, extended_events=False)
    qf_blob_ext, qf_count_ext = compile_qfpyro_to_e3d_visual(qf_valid, extended_events=True)
    qfpyro_contract = {
        "source_file": qfpyro_sample_path.name,
        "event_count_standard": qf_count,
        "blob_bytes_standard": len(qf_blob),
        "blob_sha256_standard": _sha256_bytes(qf_blob),
        "event_count_extended": qf_count_ext,
        "blob_bytes_extended": len(qf_blob_ext),
        "blob_sha256_extended": _sha256_bytes(qf_blob_ext),
    }

    doc = {
        "schema_version": "wubaiji.contract_formats/v1",
        "dmxt_v1_upgrade": dmxt_v1_summary,
        "dmxt_v3_roundtrip": dmxt_v3_summary,
        "dfix_zipcrypto": dfix_contract,
        "mvr_gdtf": mvr_gdtf_contract,
        "otio": otio_contract,
        "qfpyro": qfpyro_contract,
    }
    return _write_json("dmxt_v1_v2_v3_and_formats_vectors.json", doc)


# ── 6. .depence (至冬7.0.depence READ-ONLY Parse Summary) ────────────────────


def record_depence_summary() -> dict[str, Any]:
    from src.ui import depence_groups as dg
    from src.ui import depence_key_resolver as dkr
    from src.ui import import_depence as idep

    dep_path = REF_ROOT / "至冬7.0.depence"
    t0 = time.perf_counter()
    encrypted = dkr.is_project_encrypted(str(dep_path))
    ext = idep.read_depence_project_ext(str(dep_path))
    # read_depence_project_ext may return a tuple or dataclass/dict — inspect cleanly
    if isinstance(ext, tuple):
        rows, ftypes, warnings = ext[0], ext[1], ext[2] if len(ext) > 2 else []
        extra = ext[3:]
    else:
        rows = getattr(ext, "rows", [])
        ftypes = getattr(ext, "fixture_types", [])
        warnings = getattr(ext, "warnings", [])
        extra = ()

    universes = sorted({int(r.universe) for r in rows})
    ft_summaries = []
    slot1_nonzero = 0
    for ft in sorted(ftypes, key=lambda x: x.type_name):
        ch_list = [
            {
                "channel_type": ch.channel_type,
                "source_name": ch.source_name,
                "feature": ch.feature,
                "default_value": int(ch.default_value),
                "is_virtual": bool(ch.is_virtual),
                "slot1": int(ch.slot1),
                "is_fine": bool(ch.is_fine),
                "mode_count": len(ch.modes or []),
            }
            for ch in ft.channels
        ]
        slot1_nonzero += sum(1 for c in ch_list if c["slot1"] > 0)
        ft_summaries.append(
            {
                "type_name": ft.type_name,
                "channel_count": len(ch_list),
                "motor_ranges": {str(k): [float(v[0]), float(v[1])] for k, v in (ft.motor_ranges or {}).items()},
                "channels": ch_list,
            }
        )

    # Canonical patch table digest (sorted by universe, start_channel, seq_id)
    patch_tuples = sorted(
        (
            int(r.universe),
            int(r.start_channel),
            int(r.channel_count),
            str(r.type_name),
            round(float(r.x_cm), 2),
            round(float(r.y_cm), 2),
            round(float(r.z_cm), 2),
        )
        for r in rows
    )
    patch_sha256 = _sha256_bytes(json.dumps(patch_tuples, ensure_ascii=False).encode("utf-8"))

    # Selection groups, splines, and tree scan summary (read-only from same .depence archive)
    group_summary: dict[str, Any] = {}
    try:
        from src.ui.import_depence import _load_project_root

        loaded_root = _load_project_root(str(dep_path), None)
        root = loaded_root[0] if isinstance(loaded_root, tuple) else loaded_root
        sel_info = dg.parse_selection_groups(root)
        splines = dg.parse_splines(root)
        scan = dg.scan_project_tree(root)
        sel_groups = getattr(sel_info, "groups", []) or []
        sel_folders = getattr(sel_info, "folders", []) or []
        group_summary = {
            "xml_root_tag": root.tag,
            "selection_group_count": len(sel_groups),
            "selection_folder_count": len(sel_folders),
            "selection_group_names_sample": [str(getattr(g, "name", "")) for g in sel_groups[:15]],
            "spline_count": len(splines),
            "tree_scan_fields": {
                f.name: len(getattr(scan, f.name))
                if hasattr(getattr(scan, f.name), "__len__")
                else getattr(scan, f.name)
                for f in dataclasses.fields(scan)
            },
        }
    except Exception as exc:  # noqa: BLE001
        group_summary = {"error": f"{type(exc).__name__}: {exc}"}

    elapsed = time.perf_counter() - t0
    doc = {
        "schema_version": "wubaiji.contract_depence/v1",
        "source_file": dep_path.name,
        "source_bytes": dep_path.stat().st_size,
        "is_encrypted_zipcrypto": encrypted,
        "parse_elapsed_sec": round(elapsed, 3),
        "fixture_row_count": len(rows),
        "fixture_type_count": len(ftypes),
        "slot1_nonzero_channels": slot1_nonzero,
        "universe_count": len(universes),
        "universes": universes,
        "warning_count": len(warnings),
        "warnings_sample": [str(w) for w in warnings[:10]],
        "extra_tuple_len": len(extra),
        "patch_table_sha256": patch_sha256,
        "first_10_patch_rows": patch_tuples[:10],
        "fixture_types": ft_summaries,
        "groups_summary": group_summary,
    }
    sys.stdout.write(
        f"[OK] .depence {dep_path.name}: {len(rows)} fixtures, {len(ftypes)} types, "
        f"{len(universes)} universes, slot1_ch={slot1_nonzero}, sha={patch_sha256[:16]} ({elapsed:.2f}s)\n"
    )
    return _write_json("depence_snezhnaya_7_0_summary.json", doc)


def main() -> int:
    _bootstrap_ref_env()
    from PyQt6.QtCore import QCoreApplication

    _app = QCoreApplication.instance() or QCoreApplication([])
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    outputs = {
        "artnet4": record_artnet4(),
        "sacn_e131": record_sacn_e131(),
        "sntc_udp8405": record_sntc_udp8405(),
        "ast_and_sandbox": record_ast_and_sandbox(),
        "formats": record_format_contracts(),
        "depence_snezhnaya_7_0": record_depence_summary(),
    }
    manifest = {
        "schema_version": "wubaiji.contracts_manifest/v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "reference_root": "<external-v2-oracle>",
        "contracts": outputs,
    }
    _write_json("manifest.json", manifest)
    sys.stdout.write(f"[DONE] Tier-3 Wire & Format Contracts written to {OUT_DIR}: {list(outputs.keys())}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
