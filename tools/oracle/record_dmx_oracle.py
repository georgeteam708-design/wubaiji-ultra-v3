"""Tier-2 DMX Byte-Exact Golden Oracle Recorder.

Strictly READ-ONLY against `01-源码-worktree`. Records deterministic 512B/universe
SHA-256 digests, compressed raw 512B frames at dense key timestamps, project
metadata roundtrip snapshots, seek-jump state trajectories, Grand Master sweeps,
and self-contained synthetic edge-case scenarios into:
    `05-重构-v3-clean/golden_baselines/dmx_oracle/`
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(os.environ.get("WUBAIJI_ORACLE_ROOT") or Path(__file__).resolve().parents[3])
REF_ROOT = WORKSPACE_ROOT / "01-源码-worktree"
CLEAN_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = CLEAN_ROOT / "golden_baselines" / "dmx_oracle"

REAL_PROJECTS = [
    ("narcissus_cross", REF_ROOT / "水仙十字.dmxt"),
    ("snezhnaya_7_0", REF_ROOT / "喷泉编曲至冬7.0.dmxt"),
    ("to_the_moon", REF_ROOT / "To The Moon项目.dmxt"),
]


def _bootstrap_ref_env() -> None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["PYTHONHASHSEED"] = "0"
    for p in (str(REF_ROOT), str(REF_ROOT / "render_lab")):
        if p not in sys.path:
            sys.path.insert(0, p)
    random.seed(42)


def _sha256_bytes(buf: bytes) -> str:
    return hashlib.sha256(buf).hexdigest()


def _frame_digest_entry(arr_u8, mask_bool=None) -> dict[str, Any]:
    raw = bytes(arr_u8[:512])
    if len(raw) < 512:
        raw = raw.ljust(512, b"\x00")
    entry: dict[str, Any] = {
        "sha256": _sha256_bytes(raw),
        "nz": int(sum(1 for b in raw if b != 0)),
        "sum": int(sum(raw)),
    }
    if mask_bool is not None:
        mbytes = bytes(1 if b else 0 for b in mask_bool[:512]).ljust(512, b"\x00")
        entry["active_sha256"] = _sha256_bytes(mbytes)
        entry["active_count"] = int(sum(mbytes))
    return entry


def _encode_raw_universes(u_map: dict[int, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for u in sorted(u_map.keys()):
        raw = bytes(u_map[u][:512]).ljust(512, b"\x00")
        out[str(int(u))] = base64.b64encode(raw).decode("ascii")
    return out


def _select_dense_timestamps(
    clips: list[Any], max_end: float, target_total: int = 200
) -> tuple[list[float], set[float]]:
    """Build deterministic dense timestamps hitting starts, fades, holds, LT, wings, and full span."""
    pts: set[float] = {0.0}
    raw_key_pts: set[float] = {0.0}
    dt = 0.025  # 40Hz tick

    # 1. Even stride across entire show
    span = max(max_end + 1.0, 5.0)
    n_stride = 60
    for i in range(n_stride + 1):
        t = round((span * i) / n_stride, 4)
        pts.add(t)
        if i % 6 == 0:
            raw_key_pts.add(t)

    # 2. Targeted dense samples around interesting clips (holds, LT, wings, fades, boundaries)
    scored_clips = sorted(
        clips,
        key=lambda c: (
            -(2 if getattr(c, "light_tracking_enabled", False) else 0)
            - (2 if getattr(c, "hold_mode", "none") != "none" else 0)
            - (1 if getattr(c, "fade_groups", 1) > 1 or getattr(c, "fade_group_mirror", False) else 0),
            float(c.start_time),
        ),
    )
    for idx, c in enumerate(scored_clips[:24]):
        s = float(c.start_time)
        d = float(c.duration)
        e = s + d
        fi = float(getattr(c, "fade_in", 0.0) or 0.0)
        fo = float(getattr(c, "fade_out", 0.0) or 0.0)
        candidates = [
            max(0.0, s - dt),
            s,
            s + dt,
            s + min(0.5 * fi, d * 0.25) if fi > 0 else s + d * 0.15,
            s + d * 0.5,
            max(s, e - max(0.5 * fo, dt * 2)),
            e,
            e + dt,
            e + 0.5,  # hold persistence check
        ]
        for t in candidates:
            rt = round(max(0.0, t), 4)
            pts.add(rt)
        if idx < 10:
            raw_key_pts.add(round(s + d * 0.5, 4))
            raw_key_pts.add(round(e + 0.25, 4))

    ordered = sorted(pts)
    # Cap deterministically while keeping all raw_key_pts
    if len(ordered) > target_total:
        keep = set(raw_key_pts)
        step = max(1, len(ordered) // (target_total - len(keep)))
        for i in range(0, len(ordered), step):
            keep.add(ordered[i])
        ordered = sorted(keep)
    return ordered, raw_key_pts


def _project_metadata_and_roundtrip(project: Any) -> dict[str, Any]:
    from src.core.project_manager import ProjectManager

    tracks = list(project.tracks or [])
    clips = [c for tr in tracks for c in (tr.clips or [])]
    programs = list(getattr(project, "programs", []) or [])
    universes = sorted(
        {int(f.universe) for f in (project.fixtures or [])} | {int(u) for tr in tracks for u in (tr.universes or [])}
    )

    clip_summaries = [
        {
            "id": str(c.id),
            "track_id": str(c.track_id),
            "start_time": round(float(c.start_time), 6),
            "duration": round(float(c.duration), 6),
            "hold_mode": str(getattr(c, "hold_mode", "none")),
            "fade_in": round(float(getattr(c, "fade_in", 0.0) or 0.0), 6),
            "fade_out": round(float(getattr(c, "fade_out", 0.0) or 0.0), 6),
            "fade_groups": int(getattr(c, "fade_groups", 1) or 1),
            "fade_group_mirror": bool(getattr(c, "fade_group_mirror", False)),
            "fade_in_direction": str(getattr(c, "fade_in_direction", "none")),
            "fade_out_direction": str(getattr(c, "fade_out_direction", "none")),
            "light_tracking_enabled": bool(getattr(c, "light_tracking_enabled", False)),
            "playback_rate": round(float(getattr(c, "playback_rate", 1.0) or 1.0), 6),
            "post_process_count": len(getattr(c, "post_process_programs", None) or []),
            "has_effect_program_v3": bool(getattr(c, "effect_program_v3", None)),
            "frame_count": len(getattr(c, "frames", None) or []),
        }
        for c in clips
    ]

    # In-memory save/reload roundtrip parity (NEVER mutates source .dmxt file!)
    serialized = project.to_dict()
    reloaded = ProjectManager()._load_from_dict(serialized)
    reloaded_tracks = list(reloaded.tracks or [])
    reloaded_clips = [c for tr in reloaded_tracks for c in (tr.clips or [])]
    roundtrip_ok = (
        len(reloaded.fixtures) == len(project.fixtures)
        and len(reloaded.fixture_defs) == len(project.fixture_defs)
        and len(reloaded_tracks) == len(tracks)
        and len(reloaded_clips) == len(clips)
        and len(reloaded.programs or []) == len(programs)
        and reloaded.name == project.name
        and float(reloaded.bpm) == float(project.bpm)
    )

    meta_canonical = json.dumps(
        {
            "name": project.name,
            "bpm": float(project.bpm),
            "timecode_fps": float(getattr(project, "timecode_fps", 30.0)),
            "fixture_count": len(project.fixtures),
            "fixture_def_count": len(project.fixture_defs),
            "fixture_group_count": len(getattr(project, "fixture_groups", []) or []),
            "program_count": len(programs),
            "track_count": len(tracks),
            "clip_count": len(clips),
            "universes": universes,
            "clips": clip_summaries,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return {
        "name": project.name,
        "bpm": float(project.bpm),
        "fixture_count": len(project.fixtures),
        "fixture_def_count": len(project.fixture_defs),
        "fixture_group_count": len(getattr(project, "fixture_groups", []) or []),
        "program_count": len(programs),
        "programs": [
            {
                "id": str(getattr(pr, "id", "")),
                "name": str(getattr(pr, "name", "")),
                "track_count": len(getattr(pr, "tracks", []) or []),
                "clip_count": sum(len(tr.clips or []) for tr in (getattr(pr, "tracks", []) or [])),
            }
            for pr in programs
        ],
        "active_track_count": len(tracks),
        "active_clip_count": len(clips),
        "universes": universes,
        "hold_clip_count": sum(1 for c in clip_summaries if c["hold_mode"] != "none"),
        "light_tracking_clip_count": sum(1 for c in clip_summaries if c["light_tracking_enabled"]),
        "wing_group_clip_count": sum(1 for c in clip_summaries if c["fade_groups"] > 1 or c["fade_group_mirror"]),
        "roundtrip_in_memory_ok": roundtrip_ok,
        "metadata_sha256": _sha256_bytes(meta_canonical.encode("utf-8")),
        "clip_summaries": clip_summaries,
    }


def _record_single_real_show(slug: str, path: Path) -> dict[str, Any]:
    from src.core.project_manager import ProjectManager
    from src.engine.playback_engine import PlaybackEngine
    from src.network.grand_master import apply_grand_master
    from src.network.network_manager import NetworkManager

    t0 = time.perf_counter()
    pm = ProjectManager()
    ok = pm.load(str(path))
    if not ok:
        raise RuntimeError(f"Failed to load {path}")
    project = pm.project
    meta = _project_metadata_and_roundtrip(project)

    nm = NetworkManager()
    nm.set_fixture_defaults_from_project(project)
    pe = PlaybackEngine(nm, pm)

    tracks = list(project.tracks or [])
    clips = [c for tr in tracks for c in (tr.clips or [])]
    max_end = max((c.end_time() for c in clips), default=5.0)

    timestamps, raw_key_pts = _select_dense_timestamps(clips, max_end, target_total=180)

    # 1. Sequential playback sweep (render_playback_at at t=0, then _render_position for sequential ticks)
    seq_frames: list[dict[str, Any]] = []
    raw_frames: dict[str, Any] = {"sequential": {}, "seek_jumps": {}, "grand_master": {}}
    best_gm_t = timestamps[len(timestamps) // 3]
    best_gm_nz = -1
    best_gm_snaps: dict[int, Any] = {}

    for idx, t in enumerate(timestamps):
        if idx == 0:
            pe.render_playback_at(float(t))
        else:
            pe._render_position(float(t), layer_name="clip_playback")
        mixed_by_u, active_by_u = nm.compute_universe_snapshots_now()
        u_entries = {
            str(int(u)): _frame_digest_entry(mixed_by_u[u], active_by_u.get(u)) for u in sorted(mixed_by_u.keys())
        }
        seq_frames.append({"t": float(t), "universes": u_entries})
        total_nz = sum(e["nz"] for e in u_entries.values())
        if total_nz > best_gm_nz:
            best_gm_nz = total_nz
            best_gm_t = float(t)
            best_gm_snaps = {int(u): mixed_by_u[u].copy() for u in mixed_by_u}
        if t in raw_key_pts:
            raw_frames["sequential"][f"{t:.4f}"] = _encode_raw_universes(mixed_by_u)

    # 2. Non-sequential Seek Jump sequence (fresh PlaybackEngine + NM to test rewind/consumption reset!)
    nm_seek = NetworkManager()
    nm_seek.set_fixture_defaults_from_project(project)
    pe_seek = PlaybackEngine(nm_seek, pm)

    hold_clips = [c for c in clips if getattr(c, "hold_mode", "none") != "none"]
    hold_probe = round(float(hold_clips[0].end_time()) + 0.5, 4) if hold_clips else round(max_end * 0.4, 4)
    seek_plan = [
        ("start_0", 0.0),
        ("forward_quarter", round(max_end * 0.25, 4)),
        ("forward_three_quarter", round(max_end * 0.75, 4)),
        ("rewind_early", round(min(5.0, max_end * 0.1), 4)),
        ("jump_into_hold_tail", hold_probe),
        ("forward_near_end", round(max(0.0, max_end - 0.5), 4)),
        ("past_end", round(max_end + 2.0, 4)),
        ("rewind_zero", 0.0),
    ]
    seek_records: list[dict[str, Any]] = []
    for step_idx, (label, t) in enumerate(seek_plan):
        pe_seek.seek(float(t))
        pe_seek.render_playback_at(float(t))
        mixed_by_u, active_by_u = nm_seek.compute_universe_snapshots_now()
        u_entries = {
            str(int(u)): _frame_digest_entry(mixed_by_u[u], active_by_u.get(u)) for u in sorted(mixed_by_u.keys())
        }
        seek_records.append({"step": step_idx, "label": label, "t": float(t), "universes": u_entries})
        raw_frames["seek_jumps"][f"{step_idx}_{label}"] = _encode_raw_universes(mixed_by_u)

    # 3. Grand Master sweep on the densest active frame
    gm_records: list[dict[str, Any]] = []
    for gain in (1.0, 0.75, 0.5, 0.25, 0.0):
        gm_map = {u: apply_grand_master(arr, gain) for u, arr in best_gm_snaps.items()}
        gm_records.append(
            {
                "t": best_gm_t,
                "gain": gain,
                "universes": {str(int(u)): _frame_digest_entry(gm_map[u]) for u in sorted(gm_map.keys())},
            }
        )
        raw_frames["grand_master"][f"gm_{gain:.2f}"] = _encode_raw_universes(gm_map)

    # 4. Determinism self-check (fresh engine at 3 sampled timestamps must produce 0 diff)
    nm_chk = NetworkManager()
    nm_chk.set_fixture_defaults_from_project(project)
    pe_chk = PlaybackEngine(nm_chk, pm)
    det_ok = True
    for t_chk in (timestamps[0], timestamps[len(timestamps) // 2], timestamps[-1]):
        pe_chk.seek(float(t_chk))
        pe_chk.render_playback_at(float(t_chk))
        m1, _ = nm_chk.compute_universe_snapshots_now()
        pe_chk.seek(float(t_chk))
        pe_chk.render_playback_at(float(t_chk))
        m2, _ = nm_chk.compute_universe_snapshots_now()
        if set(m1.keys()) != set(m2.keys()):
            det_ok = False
        else:
            for u in m1:
                if bytes(m1[u]) != bytes(m2[u]):
                    det_ok = False
                    break

    elapsed = time.perf_counter() - t0
    oracle_doc = {
        "schema_version": "wubaiji.dmx_oracle_show/v1",
        "slug": slug,
        "source_file": path.name,
        "source_file_bytes": path.stat().st_size,
        "recorded_at_utc": datetime.now(UTC).isoformat(),
        "record_elapsed_sec": round(elapsed, 3),
        "determinism_verified": det_ok,
        "metadata": meta,
        "sequential_playback": {
            "layer": "clip_playback",
            "timestamp_count": len(seq_frames),
            "frames": seq_frames,
        },
        "seek_jumps": seek_records,
        "grand_master_sweep": gm_records,
    }

    oracle_path = OUT_DIR / f"real_{slug}_oracle.json"
    raw_path = OUT_DIR / f"real_{slug}_raw_frames.json.gz"
    oracle_bytes = json.dumps(oracle_doc, ensure_ascii=False, indent=2).encode("utf-8")
    oracle_path.write_bytes(oracle_bytes)
    with gzip.open(raw_path, "wb", compresslevel=6) as gz:
        gz.write(json.dumps(raw_frames, ensure_ascii=False).encode("utf-8"))

    total_uframes = (
        sum(len(f["universes"]) for f in seq_frames)
        + sum(len(f["universes"]) for f in seek_records)
        + sum(len(f["universes"]) for f in gm_records)
    )
    sys.stdout.write(
        f"[OK] Real show {slug}: {len(seq_frames)} seq timestamps, {len(seek_records)} seeks, "
        f"{total_uframes} universe-frames, roundtrip={meta['roundtrip_in_memory_ok']}, det={det_ok} ({elapsed:.2f}s)\n"
    )
    return {
        "slug": slug,
        "source_file": path.name,
        "oracle_file": oracle_path.name,
        "raw_frames_file": raw_path.name,
        "oracle_sha256": _sha256_bytes(oracle_bytes),
        "sequential_timestamps": len(seq_frames),
        "seek_steps": len(seek_records),
        "grand_master_gains": len(gm_records),
        "total_universe_frames": total_uframes,
        "raw_frame_snapshots": sum(len(v) for v in raw_frames.values()),
        "roundtrip_ok": meta["roundtrip_in_memory_ok"],
        "determinism_verified": det_ok,
    }


def _run_proj_timeline(
    proj: Any, times: list[float], seek_seq: list[float] | None = None
) -> tuple[list[dict], dict[str, dict[str, str]]]:
    from src.core.project_manager import ProjectManager
    from src.engine.playback_engine import PlaybackEngine
    from src.network.network_manager import NetworkManager

    pm = ProjectManager()
    pm._project = proj
    nm = NetworkManager()
    nm.set_fixture_defaults_from_project(proj)
    pe = PlaybackEngine(nm, pm)
    recs = []
    raws: dict[str, dict[str, str]] = {}
    for i, t in enumerate(times):
        if i == 0:
            pe.render_playback_at(float(t))
        else:
            pe._render_position(float(t), layer_name="clip_playback")
        m, a = nm.compute_universe_snapshots_now()
        recs.append(
            {
                "mode": "seq",
                "t": float(t),
                "universes": {str(int(u)): _frame_digest_entry(m[u], a.get(u)) for u in sorted(m)},
            }
        )
        raws[f"seq_{t:.4f}"] = _encode_raw_universes(m)
    if seek_seq:
        for si, t in enumerate(seek_seq):
            pe.seek(float(t))
            pe.render_playback_at(float(t))
            m, a = nm.compute_universe_snapshots_now()
            recs.append(
                {
                    "mode": "seek",
                    "step": si,
                    "t": float(t),
                    "universes": {str(int(u)): _frame_digest_entry(m[u], a.get(u)) for u in sorted(m)},
                }
            )
            raws[f"seek_{si}_{t:.4f}"] = _encode_raw_universes(m)
    return recs, raws


def _syn_scenario_1_motors(scenarios: dict[str, Any], raw_frames: dict[str, Any]) -> None:
    import numpy as np
    from src.core.models import ChannelType, Clip, DMXFrame, FixtureDefinition, FixtureInstance, Project, Track

    fd_motor = FixtureDefinition(
        id="def_motor16",
        name="SwingNozzle16Bit",
        channel_count=6,
        channels=[
            ChannelType.PUMP,
            ChannelType.MOTOR_X,
            ChannelType.MOTOR_X_FINE,
            ChannelType.MOTOR_Y,
            ChannelType.MOTOR_Y_FINE,
            ChannelType.MOTOR_Z,
        ],
        function_channel_defaults={"motor_z": 0},
    )
    fix_motors = [
        FixtureInstance(
            id=f"m_{i}",
            def_id="def_motor16",
            name=f"Motor{i + 1}",
            universe=1,
            start_channel=1 + i * 6,
            pos_x=float(i) * 2.0,
            pos_y=0.0,
        )
        for i in range(4)
    ]
    m_frames = []
    for k in range(81):  # 2.0s @ 40Hz
        t = round(k * 0.025, 4)
        buf = np.zeros(512, dtype=np.uint8)
        u16 = round((k / 80.0) * 65535)
        coarse = (u16 >> 8) & 0xFF
        fine = u16 & 0xFF
        for i in range(4):
            base = i * 6
            buf[base + 0] = min(255, 80 + i * 30 + k)  # pump
            buf[base + 1] = coarse
            buf[base + 2] = fine
            buf[base + 3] = 255 - coarse
            buf[base + 4] = 255 - fine
            buf[base + 5] = min(255, k * 3)  # lift Z
        m_frames.append(DMXFrame(universe=1, timestamp=t, data=buf))
    clip_m = Clip(
        id="clip_motor16",
        track_id="tr_m",
        start_time=0.5,
        duration=2.0,
        frames=m_frames,
        clip_universes=[1],
        active_channels_by_universe={1: list(range(24))},
        motor_limit_scale=0.6,
        base_order_fixture_ids=[f.id for f in fix_motors],
    )
    proj_m = Project(
        name="synthetic_16bit_motors",
        fixture_defs=[fd_motor],
        fixtures=fix_motors,
        tracks=[Track(id="tr_m", name="Motors", universes=[1], clips=[clip_m])],
    )
    recs, raws = _run_proj_timeline(proj_m, [0.0, 0.5, 1.0, 1.5, 2.0, 2.475, 2.6])
    scenarios["16bit_coarse_fine_motors"] = {
        "description": "16-bit coarse/fine motors + absolute home=0 motor_z + motor_limit_scale=0.6",
        "project_dict": proj_m.to_dict(),
        "frames": recs,
    }
    raw_frames["16bit_coarse_fine_motors"] = raws


def _syn_scenario_2_hold(scenarios: dict[str, Any], raw_frames: dict[str, Any]) -> Any:
    import numpy as np
    from src.core.models import ChannelType, Clip, DMXFrame, FixtureDefinition, FixtureInstance, Project, Track

    # ── Scenario 2: Hold Mode Consumption (last_frame, last_cycle, takeover, rewind) ──
    fd_pump = FixtureDefinition(
        id="def_pump", name="Pump", channel_count=2, channels=[ChannelType.PUMP, ChannelType.VALVE]
    )
    fix_p = [
        FixtureInstance(
            id=f"p_{i}", def_id="def_pump", name=f"Pump{i + 1}", universe=1, start_channel=1 + i * 2, pos_x=float(i)
        )
        for i in range(4)
    ]
    c1_frames = []
    for k in range(41):
        buf = np.zeros(512, dtype=np.uint8)
        buf[0] = 200
        buf[1] = 255
        buf[2] = min(255, 50 + k * 4)
        buf[3] = 255
        c1_frames.append(DMXFrame(universe=1, timestamp=round(k * 0.025, 4), data=buf))
    c2_frames = []
    for k in range(41):
        buf = np.zeros(512, dtype=np.uint8)
        buf[0] = 100
        buf[1] = 0  # only takes over fixture 0 (ch 0..1), fixture 1 (ch 2..3) stays held!
        c2_frames.append(DMXFrame(universe=1, timestamp=round(k * 0.025, 4), data=buf))
    clip_h1 = Clip(
        id="clip_hold1",
        track_id="tr_h",
        start_time=0.0,
        duration=1.0,
        frames=c1_frames,
        clip_universes=[1],
        active_channels_by_universe={1: [0, 1, 2, 3]},
        hold_mode="last_frame",
        base_order_fixture_ids=["p_0", "p_1"],
    )
    clip_h2 = Clip(
        id="clip_hold2",
        track_id="tr_h",
        start_time=2.0,
        duration=1.0,
        frames=c2_frames,
        clip_universes=[1],
        active_channels_by_universe={1: [0, 1]},
        hold_mode="last_cycle",
        base_order_fixture_ids=["p_0"],
    )
    proj_h = Project(
        name="synthetic_hold_consumption",
        fixture_defs=[fd_pump],
        fixtures=fix_p,
        tracks=[Track(id="tr_h", name="HoldTrack", universes=[1], clips=[clip_h1, clip_h2])],
    )
    recs, raws = _run_proj_timeline(
        proj_h,
        [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5],
        seek_seq=[3.5, 1.5, 0.5, 2.5],
    )
    scenarios["hold_mode_consumption"] = {
        "description": "last_frame + partial takeover consumption + last_cycle + rewind reset",
        "project_dict": proj_h.to_dict(),
        "frames": recs,
    }
    raw_frames["hold_mode_consumption"] = raws
    return fd_pump, fix_p


def _syn_scenario_3_light_tracking(scenarios: dict[str, Any], raw_frames: dict[str, Any]) -> None:
    import numpy as np
    from src.core.models import ChannelType, Clip, DMXFrame, FixtureDefinition, FixtureInstance, Project, Track

    # ── Scenario 3: Light Tracking (Water -> RGBW lights) ──
    fd_combo = FixtureDefinition(
        id="def_combo",
        name="JetWithRGBW",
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
    fix_lt = [
        FixtureInstance(
            id=f"lt_{i}",
            def_id="def_combo",
            name=f"Jet{i + 1}",
            universe=1,
            start_channel=1 + i * 6,
            pos_x=float(i) * 1.5,
        )
        for i in range(4)
    ]
    lt_frames = []
    for k in range(81):
        buf = np.zeros(512, dtype=np.uint8)
        for i in range(4):
            val = int(max(0, min(255, round(255 * max(0.0, np.sin((k / 40.0) * np.pi - i * 0.3))))))
            buf[i * 6] = val
        lt_frames.append(DMXFrame(universe=1, timestamp=round(k * 0.025, 4), data=buf))
    clip_lt = Clip(
        id="clip_lt",
        track_id="tr_lt",
        start_time=0.0,
        duration=2.0,
        frames=lt_frames,
        clip_universes=[1],
        active_channels_by_universe={1: [0, 6, 12, 18]},
        light_tracking_enabled=True,
        light_tracking_source="pump",
        light_tracking_threshold=20,
        light_tracking_attack=0.15,
        light_tracking_release=0.35,
        light_tracking_color=(255, 160, 40),
        light_tracking_max_brightness=220,
        base_order_fixture_ids=[f.id for f in fix_lt],
    )
    proj_lt = Project(
        name="synthetic_light_tracking",
        fixture_defs=[fd_combo],
        fixtures=fix_lt,
        tracks=[Track(id="tr_lt", name="LTTrack", universes=[1], clips=[clip_lt])],
    )
    recs, raws = _run_proj_timeline(proj_lt, [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0])
    scenarios["light_tracking_water_to_rgbw"] = {
        "description": "Pump-driven RGBW light tracking with threshold/attack/release/color/max_brightness",
        "project_dict": proj_lt.to_dict(),
        "frames": recs,
    }
    raw_frames["light_tracking_water_to_rgbw"] = raws


def _syn_scenario_4_wing(scenarios: dict[str, Any], raw_frames: dict[str, Any], fd_pump: Any) -> None:
    import numpy as np
    from src.core.models import Clip, DMXFrame, FixtureInstance, Project, Track

    # ── Scenario 4: Wing / Group Sequential Fades ──
    fix_w = [
        FixtureInstance(
            id=f"w_{i}",
            def_id="def_pump",
            name=f"Wing{i + 1}",
            universe=1,
            start_channel=1 + i * 2,
            pos_x=float(i) * 2.0,
            pos_y=0.0,
        )
        for i in range(8)
    ]
    w_frames = []
    for k in range(121):  # 3.0s
        buf = np.zeros(512, dtype=np.uint8)
        for i in range(8):
            buf[i * 2] = 240
            buf[i * 2 + 1] = 255
        w_frames.append(DMXFrame(universe=1, timestamp=round(k * 0.025, 4), data=buf))
    clip_w = Clip(
        id="clip_wing",
        track_id="tr_w",
        start_time=0.0,
        duration=3.0,
        frames=w_frames,
        clip_universes=[1],
        active_channels_by_universe={1: list(range(16))},
        fade_in=1.0,
        fade_out=1.0,
        fade_in_direction="ltr",
        fade_out_direction="rtc",
        fade_groups=4,
        fade_group_mirror=True,
        fade_group_interleave=True,
        seq_delay_in=0.15,
        seq_delay_out=0.15,
        base_order_fixture_ids=[f.id for f in fix_w],
    )
    proj_w = Project(
        name="synthetic_wing_group_fades",
        fixture_defs=[fd_pump],
        fixtures=fix_w,
        tracks=[Track(id="tr_w", name="WingTrack", universes=[1], clips=[clip_w])],
    )
    recs, raws = _run_proj_timeline(proj_w, [0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.5, 2.0, 2.2, 2.5, 2.8, 3.0])
    scenarios["wing_group_sequential_fades"] = {
        "description": "8 fixtures, 4 fade groups, mirror wings, interleave, ltr in / rtc out",
        "project_dict": proj_w.to_dict(),
        "frames": recs,
    }
    raw_frames["wing_group_sequential_fades"] = raws


def _syn_scenario_5_mixer(scenarios: dict[str, Any], raw_frames: dict[str, Any]) -> None:
    import numpy as np
    from src.network.grand_master import apply_grand_master
    from src.network.network_manager import NetworkManager

    # ── Scenario 5: Multi-Layer Mixer (BASE LTP + SHAPE direct/soft + AUDIO HTP + CLIP + GM) ──
    nm_mix = NetworkManager()
    base_data = np.zeros(512, dtype=np.uint8)
    base_mask = np.zeros(512, dtype=bool)
    base_data[:8] = [100, 150, 200, 240, 128, 64, 10, 255]
    base_mask[:8] = True
    shape_data = np.zeros(512, dtype=np.uint8)
    shape_mask = np.zeros(512, dtype=bool)
    shape_data[:8] = [160, 180, 160, 200, 160, 96, 128, 180]
    shape_mask[:8] = True
    audio_data = np.zeros(512, dtype=np.uint8)
    audio_mask = np.zeros(512, dtype=bool)
    audio_data[2:6] = [230, 100, 210, 180]
    audio_mask[2:6] = True
    clip_data = np.zeros(512, dtype=np.uint8)
    clip_mask = np.zeros(512, dtype=bool)
    clip_data[6:8] = [77, 88]
    clip_mask[6:8] = True

    mix_results = []
    mix_raws = {}
    for blend_mode in ("direct", "soft"):
        if hasattr(nm_mix, "set_shape_blend_mode"):
            nm_mix.set_shape_blend_mode(blend_mode)
        nm_mix.clear_layer("programmer")
        nm_mix.clear_layer("effect")
        nm_mix.clear_layer("audio_bridge")
        nm_mix.clear_layer("clip_playback")
        nm_mix.update_layer_sparse("programmer", 1, {i: int(base_data[i]) for i in range(8)})
        nm_mix.update_layer_sparse("effect", 1, {i: int(shape_data[i]) for i in range(8)})
        nm_mix.update_layer_sparse("audio_bridge", 1, {i: int(audio_data[i]) for i in range(2, 6)})
        nm_mix.update_layer_sparse("clip_playback", 1, {i: int(clip_data[i]) for i in range(6, 8)})
        m_u, _ = nm_mix.compute_universe_snapshots_now(universes={1})
        out = m_u[1]
        for gm in (1.0, 0.5, 0.0):
            gm_out = apply_grand_master(out, gm)
            key = f"{blend_mode}_gm_{gm:.2f}"
            mix_results.append(
                {
                    "blend_mode": blend_mode,
                    "grand_master": gm,
                    "first_16_bytes": [int(x) for x in gm_out[:16]],
                    "digest": _frame_digest_entry(gm_out),
                }
            )
            mix_raws[key] = _encode_raw_universes({1: gm_out})
    scenarios["multilayer_mixer_ltp_shape_clip"] = {
        "description": "NetworkManager BASE+SHAPE(direct/soft)+AUDIO_HTP+CLIP_OVERRIDE+GrandMaster",
        "inputs": {
            "programmer_0_7": [int(x) for x in base_data[:8]],
            "effect_0_7": [int(x) for x in shape_data[:8]],
            "audio_bridge_2_5": [int(x) for x in audio_data[2:6]],
            "clip_playback_6_7": [int(x) for x in clip_data[6:8]],
        },
        "results": mix_results,
    }
    raw_frames["multilayer_mixer_ltp_shape_clip"] = mix_raws


def _syn_scenario_6_interlock(scenarios: dict[str, Any], raw_frames: dict[str, Any]) -> None:
    import numpy as np
    from src.engine.safety_interlock import SafetyInterlock, make_device_constraint

    # ── Scenario 6: SafetyInterlock 6-state machine ──
    # Note: In 01-源码-worktree, SOFT_LIMIT escalates to HARD_STOP at count >= _hardstop_threshold + 3 (= 9),
    # and BLACKOUT triggers when hs_count / total >= _blackout_device_ratio (0.5).
    interlock = SafetyInterlock()
    interlock.add_constraint(
        make_device_constraint(
            "servo-1",
            universe=1,
            start_channel=0,
            num_channels=4,
            min_val=10,
            max_val=200,
            max_change=40,
            safe_default_val=128,
        )
    )
    interlock.add_constraint(
        make_device_constraint(
            "pump-1",
            universe=1,
            start_channel=4,
            num_channels=2,
            min_val=0,
            max_val=180,
            max_change=60,
            safe_default_val=0,
        )
    )
    interlock.add_constraint(
        make_device_constraint(
            "pump-2",
            universe=1,
            start_channel=6,
            num_channels=2,
            min_val=0,
            max_val=180,
            max_change=60,
            safe_default_val=0,
        )
    )
    si_steps = []
    si_raws = {}
    in_frames = [
        ("disarmed_passthrough", False, [255, 255, 0, 0, 250, 250, 50, 50]),
        ("arm_clean_frame", True, [100, 100, 100, 100, 50, 50, 50, 50]),
        ("servo_viol_1_warning", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_2", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_3_soft_limit", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_4", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_5", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_6", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_7", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_8", None, [240, 240, 240, 240, 50, 50, 50, 50]),
        ("servo_viol_9_hard_stop", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_2", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_3_soft_limit", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_4", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_5", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_6", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_7", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_8", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("pump1_viol_9_triggers_blackout", None, [240, 240, 240, 240, 220, 220, 50, 50]),
        ("post_blackout_stays_zero", None, [100, 100, 100, 100, 50, 50, 50, 50]),
    ]
    for step_idx, (label, arm_cmd, head8) in enumerate(in_frames):
        if arm_cmd is True:
            interlock.arm()
        elif arm_cmd is False:
            interlock.disarm()
        buf = np.zeros(512, dtype=np.uint8)
        buf[:8] = head8
        out = interlock.process(1, buf)
        si_steps.append(
            {
                "step": step_idx,
                "label": label,
                "input_0_7": head8,
                "global_state": interlock.state.name,
                "global_state_int": int(interlock.state.value),
                "device_states": {
                    "servo-1": interlock.get_device_state(0).name,
                    "pump-1": interlock.get_device_state(1).name,
                    "pump-2": interlock.get_device_state(2).name,
                },
                "output_0_7": [int(x) for x in out[:8]],
                "digest": _frame_digest_entry(out),
            }
        )
        si_raws[f"{step_idx:02d}_{label}"] = _encode_raw_universes({1: out})
    scenarios["safety_interlock_6state"] = {
        "description": "SafetyInterlock DISARMED->ARMED->WARNING->SOFT_LIMIT->HARD_STOP->BLACKOUT",
        "steps": si_steps,
    }
    raw_frames["safety_interlock_6state"] = si_raws


def _syn_scenario_7_clip_post(scenarios: dict[str, Any], raw_frames: dict[str, Any], fd_pump: Any, fix_p: Any) -> None:
    import numpy as np
    from src.core.models import Clip, DMXFrame, Project, Track

    # ── Scenario 7: ClipPostProgram evaluated inside PlaybackEngine ──
    cp_frames = []
    for k in range(41):
        buf = np.zeros(512, dtype=np.uint8)
        for i in range(4):
            buf[i * 2] = 180
            buf[i * 2 + 1] = 255
        cp_frames.append(DMXFrame(universe=1, timestamp=round(k * 0.025, 4), data=buf))
    clip_post = Clip(
        id="clip_post_ast",
        track_id="tr_cp",
        start_time=0.0,
        duration=1.0,
        frames=cp_frames,
        clip_universes=[1],
        active_channels_by_universe={1: list(range(8))},
        base_order_fixture_ids=[f.id for f in fix_p],
        post_process_programs=[
            {
                "name": "oracle_wave_scale",
                "enabled": True,
                "parameters": {"param_1": 0.5},
                "outputs": {"pump": "clip(pump * (param_1 + 0.5 * sin(2 * pi * t + u * pi)), 0, 255)"},
            }
        ],
    )
    proj_cp = Project(
        name="synthetic_clip_post_program",
        fixture_defs=[fd_pump],
        fixtures=fix_p,
        tracks=[Track(id="tr_cp", name="PostTrack", universes=[1], clips=[clip_post])],
    )
    recs, raws = _run_proj_timeline(proj_cp, [0.0, 0.125, 0.25, 0.5, 0.75, 1.0])
    scenarios["clip_post_program_playback"] = {
        "description": "ClipPostProgram AST evaluated inside PlaybackEngine",
        "project_dict": proj_cp.to_dict(),
        "frames": recs,
    }
    raw_frames["clip_post_program_playback"] = raws


def _syn_scenario_8_effect_presets(scenarios: dict[str, Any], raw_frames: dict[str, Any]) -> int:
    import numpy as np
    from src.core.models import ChannelType, FixtureDefinition, FixtureInstance
    from src.ui import effect_engine

    # ── Scenario 8: 23 Representative Effect Presets (1 per live category) ──
    eng = effect_engine.get_engine()
    fd_all = FixtureDefinition(
        id="def_full",
        name="FullFountainJet",
        channel_count=10,
        channels=[
            ChannelType.PUMP,
            ChannelType.VALVE,
            ChannelType.DIMMER,
            ChannelType.RED,
            ChannelType.GREEN,
            ChannelType.BLUE,
            ChannelType.WHITE,
            ChannelType.MOTOR_X,
            ChannelType.MOTOR_Y,
            ChannelType.MOTOR_Z,
        ],
    )
    fx_rig = [
        FixtureInstance(
            id=f"ef_{i}",
            def_id="def_full",
            name=f"Jet{i + 1}",
            universe=1,
            start_channel=1 + i * 10,
            pos_x=float(i % 4) * 2.0,
            pos_y=float(i // 4) * 2.0,
        )
        for i in range(8)
    ]
    fdefs_map = {"def_full": fd_all}
    pos_map = {f.id: {"x": f.pos_x, "y": f.pos_y, "row": i // 4, "col": i % 4} for i, f in enumerate(fx_rig)}

    seen_cats: set[str] = set()
    preset_records: list[dict[str, Any]] = []
    preset_raws: dict[str, Any] = {}
    for preset in sorted(eng.all_presets(), key=lambda p: (p.category, p.id)):
        if preset.category in seen_cats:
            continue
        seen_cats.add(preset.category)
        random.seed(42)
        np.random.seed(42)
        params = preset.default_params() if callable(getattr(preset, "default_params", None)) else {}
        try:
            frames = eng.compute(
                preset.id,
                params,
                fx_rig,
                fdefs_map,
                pos_map,
                duration=2.0,
                fps=20.0,
                sort_mode="index",
                base_order_ids=[f.id for f in fx_rig],
            )
            sample_indices = (
                sorted(
                    {0, min(5, len(frames) - 1), min(10, len(frames) - 1), min(20, len(frames) - 1), len(frames) - 1}
                )
                if frames
                else []
            )
            sampled = []
            for si in sample_indices:
                ef = frames[si]
                # Pack deterministic 512B DMX universe 1 from EffectFrame.values (list[dict[ch_type, val]])
                buf = np.zeros(512, dtype=np.uint8)
                vals = ef.values if hasattr(ef, "values") else []
                for f_idx, _fx in enumerate(fx_rig):
                    row = vals[f_idx] if isinstance(vals, list) and f_idx < len(vals) else {}
                    for ch_idx, ch_t in enumerate(fd_all.channels):
                        v = row.get(ch_t.value) if isinstance(row, dict) else None
                        if v is None and isinstance(row, dict):
                            v = row.get(ch_t)
                        if v is not None:
                            buf[f_idx * 10 + ch_idx] = int(max(0, min(255, round(float(v)))))
                sampled.append(
                    {
                        "frame_idx": si,
                        "t": round(float(getattr(ef, "t", si / 20.0)), 4),
                        "digest": _frame_digest_entry(buf),
                    }
                )
                preset_raws[f"{preset.id}_f{si}"] = _encode_raw_universes({1: buf})
            preset_records.append(
                {
                    "preset_id": preset.id,
                    "category": preset.category,
                    "name": preset.name,
                    "frame_count": len(frames),
                    "params": params,
                    "sampled": sampled,
                }
            )
        except Exception as exc:  # noqa: BLE001
            preset_records.append(
                {
                    "preset_id": preset.id,
                    "category": preset.category,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    scenarios["effect_presets_23_families"] = {
        "description": "One deterministic preset per live EffectEngine category (23 categories) on 8-fixture rig",
        "preset_count": len(preset_records),
        "presets": preset_records,
    }
    raw_frames["effect_presets_23_families"] = preset_raws
    return len(preset_records)


def _record_synthetic_scenarios() -> dict[str, Any]:
    scenarios: dict[str, Any] = {}
    raw_frames: dict[str, Any] = {}
    _syn_scenario_1_motors(scenarios, raw_frames)
    fd_pump, fix_p = _syn_scenario_2_hold(scenarios, raw_frames)
    _syn_scenario_3_light_tracking(scenarios, raw_frames)
    _syn_scenario_4_wing(scenarios, raw_frames, fd_pump)
    _syn_scenario_5_mixer(scenarios, raw_frames)
    _syn_scenario_6_interlock(scenarios, raw_frames)
    _syn_scenario_7_clip_post(scenarios, raw_frames, fd_pump, fix_p)
    preset_count = _syn_scenario_8_effect_presets(scenarios, raw_frames)

    syn_doc = {
        "schema_version": "wubaiji.dmx_oracle_synthetic/v1",
        "recorded_at_utc": datetime.now(UTC).isoformat(),
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
    }
    syn_path = OUT_DIR / "synthetic_scenarios_oracle.json"
    syn_raw_path = OUT_DIR / "synthetic_scenarios_raw_frames.json.gz"

    def _json_default(o: Any) -> Any:
        if hasattr(o, "value"):
            return o.value
        if hasattr(o, "tolist"):
            return o.tolist()
        if hasattr(o, "item"):
            return o.item()
        return str(o)

    syn_bytes = json.dumps(syn_doc, ensure_ascii=False, indent=2, default=_json_default).encode("utf-8")
    syn_path.write_bytes(syn_bytes)
    with gzip.open(syn_raw_path, "wb", compresslevel=6) as gz:
        gz.write(json.dumps(raw_frames, ensure_ascii=False).encode("utf-8"))

    sys.stdout.write(
        f"[OK] Synthetic scenarios: {len(scenarios)} scenarios, "
        f"{preset_count} effect categories, {sum(len(v) for v in raw_frames.values())} raw frame snapshots\n"
    )
    return {
        "oracle_file": syn_path.name,
        "raw_frames_file": syn_raw_path.name,
        "oracle_sha256": _sha256_bytes(syn_bytes),
        "scenario_names": list(scenarios.keys()),
        "effect_categories_recorded": preset_count,
        "raw_frame_snapshots": sum(len(v) for v in raw_frames.values()),
    }


def main() -> int:
    _bootstrap_ref_env()
    from PyQt6.QtCore import QCoreApplication

    _app = QCoreApplication.instance() or QCoreApplication([])
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    real_summaries = [_record_single_real_show(slug, path) for slug, path in REAL_PROJECTS]
    synthetic_summary = _record_synthetic_scenarios()

    manifest = {
        "schema_version": "wubaiji.dmx_oracle_manifest/v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "reference_root": "<external-v2-oracle>",
        "real_shows": real_summaries,
        "synthetic": synthetic_summary,
        "total_real_universe_frames": sum(r["total_universe_frames"] for r in real_summaries),
        "total_raw_frame_snapshots": sum(r["raw_frame_snapshots"] for r in real_summaries)
        + synthetic_summary["raw_frame_snapshots"],
    }
    manifest_path = OUT_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.stdout.write(
        f"[DONE] DMX Golden Oracle written to {OUT_DIR} | "
        f"real_uframes={manifest['total_real_universe_frames']} | "
        f"raw_snapshots={manifest['total_raw_frame_snapshots']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
