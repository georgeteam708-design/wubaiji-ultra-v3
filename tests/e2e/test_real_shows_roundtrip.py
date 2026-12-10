"""Task 3: Real Show Stress & Codec Roundtrip Audit.

Read-only verification against real production showfiles in `01-源码-worktree/`:
- `水仙十字.dmxt` (11.26 MB)
- `喷泉编曲至冬7.0.dmxt` (48.05 MB, 4,889 fixtures)
- `To The Moon项目.dmxt` (91.01 MB, 102,135 frames)
- `至冬7.0.depence` (282 MB, 11,382 fixtures, 14 profiles, 57 Slot-1 non-zero channels, 73 universes)

Verifies open -> CommandBus edit -> undo -> redo -> atomic save to temp dir -> reload
100% lossless structural & bit-exact DMX frame-byte parity, and records open/edit/undo/save latencies.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import msgspec
import pytest

from wubaiji.application.commands import SetProjectMetadataCommand
from wubaiji.application.context import create_application_context
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.codecs.depence_codec import DepenceCodec

_REPO_ROOT = Path(__file__).resolve().parents[2]
_REF_ROOT = _REPO_ROOT.parent / "01-源码-worktree"
_DEPENCE_SUMMARY_PATH = _REPO_ROOT / "golden_baselines" / "contracts" / "depence_snezhnaya_7_0_summary.json"
_METRICS_OUT = _REPO_ROOT / "reports" / "real_shows_roundtrip_metrics.json"


def _compute_frames_digest(doc: ProjectDocument) -> tuple[int, int, str]:
    """Compute bit-exact SHA-256 over every clip ID, universe, timestamp, and 512B DMX frame."""
    h = hashlib.sha256()
    clip_count = 0
    frame_count = 0
    for prog in doc.programs:
        for trk in prog.tracks:
            for clip in trk.clips:
                clip_count += 1
                h.update(clip.id.encode("utf-8"))
                h.update(b":")
                h.update(str(len(clip.frames)).encode("ascii"))
                h.update(b";")
                for frame in clip.frames:
                    frame_count += 1
                    h.update(f"{frame.universe}:{frame.timestamp:.6f}:".encode("ascii"))
                    h.update(bytes(frame.data))
    return clip_count, frame_count, h.hexdigest()


def _record_metric(key: str, data: dict[str, Any]) -> None:
    _METRICS_OUT.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if _METRICS_OUT.is_file():
        existing = dict(json.loads(_METRICS_OUT.read_text(encoding="utf-8")))
    existing[key] = data
    _METRICS_OUT.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.e2e
@pytest.mark.parametrize(
    ("filename", "min_fixtures", "expected_programs", "expected_tracks", "expected_clips"),
    [
        ("水仙十字.dmxt", 700, 2, 38, 73),
        ("喷泉编曲至冬7.0.dmxt", 4889, 1, 30, 63),
        ("To The Moon项目.dmxt", 1300, 1, 25, 81),
    ],
)
def test_real_dmxt_show_open_undo_redo_atomic_save_and_lossless_reload(
    tmp_path: Path,
    filename: str,
    min_fixtures: int,
    expected_programs: int,
    expected_tracks: int,
    expected_clips: int,
) -> None:
    source_path = _REF_ROOT / filename
    if not source_path.is_file():
        pytest.skip(f"Read-only reference showfile missing: {source_path}")

    source_bytes = source_path.stat().st_size
    ctx = create_application_context(
        settings_path=tmp_path / f"{filename}.settings.json",
        autosave_dir=tmp_path / f"autosave_{filename}",
    )
    try:
        t0 = time.perf_counter()
        opened = ctx.session.open_file(source_path)
        open_s = time.perf_counter() - t0
        doc = opened.document

        orig_name = doc.metadata.name
        n_fixtures = len(doc.fixtures)
        n_profiles = len(doc.fixture_profiles)
        n_groups = len(doc.fixture_groups)
        n_splines = len(doc.splines)
        n_programs = len(doc.programs)
        n_tracks = sum(len(pr.tracks) for pr in doc.programs)
        n_clips, n_frames, orig_frames_sha = _compute_frames_digest(doc)

        assert n_fixtures >= min_fixtures
        assert n_programs == expected_programs
        assert n_tracks == expected_tracks
        assert n_clips == expected_clips
        assert n_frames > 0
        assert ctx.session.is_dirty is False

        # Edit via CommandBus -> Undo -> Redo
        edited_name = f"{orig_name}__parity_e2e"
        t_edit = time.perf_counter()
        new_meta = msgspec.structs.replace(doc.metadata, name=edited_name)
        ctx.commands.execute(SetProjectMetadataCommand(metadata=new_meta, label="Parity E2E Rename"))
        edit_ms = (time.perf_counter() - t_edit) * 1000.0
        assert ctx.session.document.metadata.name == edited_name
        assert ctx.session.is_dirty is True
        assert ctx.undo.can_undo() is True

        t_undo = time.perf_counter()
        ctx.commands.undo()
        undo_ms = (time.perf_counter() - t_undo) * 1000.0
        assert ctx.session.document.metadata.name == orig_name
        assert ctx.undo.can_redo() is True

        t_redo = time.perf_counter()
        ctx.commands.redo()
        redo_ms = (time.perf_counter() - t_redo) * 1000.0
        assert ctx.session.document.metadata.name == edited_name

        # Atomic save to isolated temporary path (never touches 01-源码-worktree!)
        saved_path = tmp_path / f"roundtrip_{filename}"
        t_save = time.perf_counter()
        export_res = ctx.session.save_as(saved_path)
        save_s = time.perf_counter() - t_save
        assert saved_path.is_file()
        assert export_res.byte_count > 0
        assert ctx.session.is_dirty is False
    finally:
        ctx.close()

    # Reload into a completely fresh ApplicationContext and verify 100% lossless parity
    ctx_reload = create_application_context(settings_path=tmp_path / f"{filename}.reload.settings.json")
    try:
        t_reload = time.perf_counter()
        reloaded = ctx_reload.session.open_file(saved_path).document
        reload_s = time.perf_counter() - t_reload

        assert reloaded.metadata.name == edited_name
        assert len(reloaded.fixtures) == n_fixtures
        assert len(reloaded.fixture_profiles) == n_profiles
        assert len(reloaded.fixture_groups) == n_groups
        assert len(reloaded.splines) == n_splines
        assert len(reloaded.programs) == n_programs
        assert sum(len(pr.tracks) for pr in reloaded.programs) == n_tracks

        r_clips, r_frames, reloaded_frames_sha = _compute_frames_digest(reloaded)
        assert r_clips == n_clips
        assert r_frames == n_frames
        assert reloaded_frames_sha == orig_frames_sha, f"DMX frame-byte mismatch after save/reload on {filename}!"
    finally:
        ctx_reload.close()

    _record_metric(
        filename,
        {
            "source_bytes": source_bytes,
            "saved_bytes": saved_path.stat().st_size,
            "fixtures": n_fixtures,
            "profiles": n_profiles,
            "groups": n_groups,
            "splines": n_splines,
            "programs": n_programs,
            "tracks": n_tracks,
            "clips": n_clips,
            "frames": n_frames,
            "frames_sha256": orig_frames_sha,
            "open_s": round(open_s, 3),
            "edit_ms": round(edit_ms, 2),
            "undo_ms": round(undo_ms, 2),
            "redo_ms": round(redo_ms, 2),
            "save_s": round(save_s, 3),
            "reload_s": round(reload_s, 3),
        },
    )


@pytest.mark.e2e
def test_real_depence_snezhnaya_7_0_golden_summary_parity() -> None:
    dep_path = _REF_ROOT / "至冬7.0.depence"
    if not dep_path.is_file():
        pytest.skip(f"Read-only reference .depence missing: {dep_path}")
    assert _DEPENCE_SUMMARY_PATH.is_file(), f"Missing golden summary: {_DEPENCE_SUMMARY_PATH}"

    summary: dict[str, Any] = json.loads(_DEPENCE_SUMMARY_PATH.read_text(encoding="utf-8"))
    codec = DepenceCodec()
    t0 = time.perf_counter()
    result = codec.decode(dep_path.read_bytes())
    decode_s = time.perf_counter() - t0
    doc = result.document
    # Clean-room compliance: proprietary Geometry.dat / resource.depack blobs must never be extracted
    assert "glb_models" not in result.metadata

    # 1. Exact fixture, profile, universe, spline & merged selection group parity
    assert len(doc.fixtures) == summary["fixture_row_count"] == 11382
    assert len(doc.fixture_profiles) == summary["fixture_type_count"] == 14

    live_universes = sorted({fx.universe for fx in doc.fixtures})
    assert len(live_universes) == summary["universe_count"] == 73
    assert live_universes == summary["universes"]

    assert len(doc.splines) == summary["groups_summary"]["spline_count"] == 14
    # 41 raw XML TSelectionGroups minus 7 duplicate-named same-folder groups merged per golden warning
    assert len(doc.fixture_groups) == 34

    # 2. Exact Slot-1 non-zero channel count (57) & per-profile non-virtual channel parity
    live_profiles = {p.name: p for p in doc.fixture_profiles}
    golden_types = {ft["type_name"]: ft for ft in summary["fixture_types"]}
    assert set(live_profiles.keys()) == set(golden_types.keys())

    slot1_nonzero_total = 0
    for type_name, gt in golden_types.items():
        lp = live_profiles[type_name]
        golden_nonvirt = [ch for ch in gt["channels"] if not ch["is_virtual"]]
        assert lp.channel_count == len(golden_nonvirt), (
            f"Channel count mismatch for {type_name}: {lp.channel_count} vs {len(golden_nonvirt)}"
        )
        assert list(lp.channels) == [ch["channel_type"] for ch in golden_nonvirt], (
            f"Channel sequence mismatch for {type_name}"
        )
        slot1_nonzero_total += lp.channel_count
    assert slot1_nonzero_total == summary["slot1_nonzero_channels"] == 57

    # 3. Exact first-10 patch row parity (universe, start_channel, channel_count, type_name, x_cm, z_cm)
    prof_by_id = {p.id: p for p in doc.fixture_profiles}
    live_rows = sorted(
        (
            fx.universe,
            fx.start_channel,
            prof_by_id[fx.def_id].channel_count,
            prof_by_id[fx.def_id].name,
            round(fx.pos_x, 2),
            round(fx.pos_y, 2),
        )
        for fx in doc.fixtures
    )
    golden_first10 = [(r[0], r[1], r[2], r[3], r[4], r[6]) for r in summary["first_10_patch_rows"]]
    assert live_rows[:10] == golden_first10

    _record_metric(
        "至冬7.0.depence",
        {
            "source_bytes": dep_path.stat().st_size,
            "decode_s": round(decode_s, 3),
            "fixtures": len(doc.fixtures),
            "profiles": len(doc.fixture_profiles),
            "slot1_nonzero_channels": slot1_nonzero_total,
            "universes": len(live_universes),
            "merged_groups": len(doc.fixture_groups),
            "splines": len(doc.splines),
        },
    )
