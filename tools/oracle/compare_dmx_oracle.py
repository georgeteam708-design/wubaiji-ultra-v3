"""Tier-2 DMX Byte-Exact Golden Oracle Comparator.

Compares any candidate engine's DMX universe frames (512B uint8 per universe)
against the frozen golden baselines in `golden_baselines/dmx_oracle/` and reports
EXACT byte diff counts (must be 0 for parity certification).

Usage:
    python tools/oracle/compare_dmx_oracle.py --self-test
    python tools/oracle/compare_dmx_oracle.py --golden-dir golden_baselines/dmx_oracle --candidate-dir <dir>
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_GOLDEN_DIR = Path(__file__).resolve().parent.parent.parent / "golden_baselines" / "dmx_oracle"


@dataclass(frozen=True)
class ChannelDiff:
    scenario: str
    frame_key: str
    universe: int
    channel_1based: int
    expected: int
    actual: int


@dataclass
class OracleCompareReport:
    total_universe_frames: int = 0
    matched_universe_frames: int = 0
    mismatched_universe_frames: int = 0
    missing_universe_frames: int = 0
    extra_universe_frames: int = 0
    total_byte_diffs: int = 0
    digest_mismatches: list[dict[str, Any]] = field(default_factory=list)
    channel_diffs: list[ChannelDiff] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (
            self.total_universe_frames > 0
            and self.mismatched_universe_frames == 0
            and self.missing_universe_frames == 0
            and self.extra_universe_frames == 0
            and self.total_byte_diffs == 0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "total_universe_frames": self.total_universe_frames,
            "matched_universe_frames": self.matched_universe_frames,
            "mismatched_universe_frames": self.mismatched_universe_frames,
            "missing_universe_frames": self.missing_universe_frames,
            "extra_universe_frames": self.extra_universe_frames,
            "total_byte_diffs": self.total_byte_diffs,
            "digest_mismatches": self.digest_mismatches[:200],
            "channel_diffs": [asdict(d) for d in self.channel_diffs[:500]],
        }


def compare_raw_512b_frame(
    scenario: str,
    frame_key: str,
    universe: int,
    expected_bytes: bytes,
    actual_bytes: bytes,
) -> list[ChannelDiff]:
    exp = expected_bytes[:512].ljust(512, b"\x00")
    act = actual_bytes[:512].ljust(512, b"\x00")
    if exp == act:
        return []
    return [
        ChannelDiff(
            scenario=scenario,
            frame_key=frame_key,
            universe=universe,
            channel_1based=ch + 1,
            expected=exp[ch],
            actual=act[ch],
        )
        for ch in range(512)
        if exp[ch] != act[ch]
    ]


def compare_universe_frame_maps(
    scenario: str,
    frame_key: str,
    expected_map: dict[int, bytes],
    actual_map: dict[int, bytes],
    report: OracleCompareReport,
) -> None:
    """Compare one timestamp's `{universe: 512B}` mapping and accumulate exact byte diffs."""
    exp_unis = set(expected_map.keys())
    act_unis = set(actual_map.keys())
    for missing_u in sorted(exp_unis - act_unis):
        report.total_universe_frames += 1
        report.missing_universe_frames += 1
        report.mismatched_universe_frames += 1
        report.total_byte_diffs += 512
        report.digest_mismatches.append(
            {
                "scenario": scenario,
                "frame_key": frame_key,
                "universe": missing_u,
                "reason": "missing_universe",
            }
        )
    for extra_u in sorted(act_unis - exp_unis):
        report.extra_universe_frames += 1
        report.digest_mismatches.append(
            {
                "scenario": scenario,
                "frame_key": frame_key,
                "universe": extra_u,
                "reason": "extra_universe",
            }
        )
    for u in sorted(exp_unis & act_unis):
        report.total_universe_frames += 1
        diffs = compare_raw_512b_frame(scenario, frame_key, u, expected_map[u], actual_map[u])
        if not diffs:
            report.matched_universe_frames += 1
        else:
            report.mismatched_universe_frames += 1
            report.total_byte_diffs += len(diffs)
            report.channel_diffs.extend(diffs)
            report.digest_mismatches.append(
                {
                    "scenario": scenario,
                    "frame_key": frame_key,
                    "universe": u,
                    "expected_sha256": hashlib.sha256(expected_map[u][:512].ljust(512, b"\x00")).hexdigest(),
                    "actual_sha256": hashlib.sha256(actual_map[u][:512].ljust(512, b"\x00")).hexdigest(),
                    "byte_diffs": len(diffs),
                }
            )


def _load_raw_gz(path: Path) -> dict[str, dict[str, dict[str, bytes]]]:
    with gzip.open(path, "rb") as gz:
        raw = json.loads(gz.read().decode("utf-8"))
    decoded: dict[str, dict[str, dict[str, bytes]]] = {}
    for section, frames in raw.items():
        decoded[section] = {}
        for fkey, u_map in frames.items():
            decoded[section][fkey] = {int(u): base64.b64decode(b64) for u, b64 in u_map.items()}
    return decoded


def compare_raw_archive(
    scenario: str,
    golden_raw_gz: Path,
    candidate_raw_gz: Path,
    report: OracleCompareReport,
) -> None:
    g_data = _load_raw_gz(golden_raw_gz)
    c_data = _load_raw_gz(candidate_raw_gz)
    for section, g_frames in g_data.items():
        c_frames = c_data.get(section, {})
        for fkey, exp_u_map in g_frames.items():
            act_u_map = c_frames.get(fkey, {})
            compare_universe_frame_maps(f"{scenario}:{section}", fkey, exp_u_map, act_u_map, report)


def compare_digest_file(
    scenario: str,
    golden_oracle_json: Path,
    candidate_oracle_json: Path,
    report: OracleCompareReport,
) -> None:
    g = json.loads(golden_oracle_json.read_text(encoding="utf-8"))
    c = json.loads(candidate_oracle_json.read_text(encoding="utf-8"))

    g_seq = g.get("sequential_playback", {}).get("frames", [])
    c_seq = {f["t"]: f["universes"] for f in c.get("sequential_playback", {}).get("frames", [])}
    for gf in g_seq:
        t = gf["t"]
        cu_map = c_seq.get(t, {})
        for u_str, g_entry in gf["universes"].items():
            report.total_universe_frames += 1
            c_entry = cu_map.get(u_str)
            if c_entry is None:
                report.missing_universe_frames += 1
                report.mismatched_universe_frames += 1
                report.total_byte_diffs += 512
                report.digest_mismatches.append(
                    {
                        "scenario": f"{scenario}:seq",
                        "frame_key": f"t={t}",
                        "universe": int(u_str),
                        "reason": "missing_universe",
                    }
                )
            elif c_entry["sha256"] != g_entry["sha256"]:
                report.mismatched_universe_frames += 1
                report.total_byte_diffs += 1  # minimum 1 byte diff known from digest mismatch
                report.digest_mismatches.append(
                    {
                        "scenario": f"{scenario}:seq",
                        "frame_key": f"t={t}",
                        "universe": int(u_str),
                        "expected_sha256": g_entry["sha256"],
                        "actual_sha256": c_entry["sha256"],
                    }
                )
            else:
                report.matched_universe_frames += 1


def compare_directories(golden_dir: Path, candidate_dir: Path) -> OracleCompareReport:
    manifest = json.loads((golden_dir / "manifest.json").read_text(encoding="utf-8"))
    report = OracleCompareReport()
    for show in manifest.get("real_shows", []):
        slug = show["slug"]
        compare_digest_file(
            slug,
            golden_dir / show["oracle_file"],
            candidate_dir / show["oracle_file"],
            report,
        )
        compare_raw_archive(
            slug,
            golden_dir / show["raw_frames_file"],
            candidate_dir / show["raw_frames_file"],
            report,
        )
    syn = manifest.get("synthetic")
    if syn:
        compare_raw_archive(
            "synthetic",
            golden_dir / syn["raw_frames_file"],
            candidate_dir / syn["raw_frames_file"],
            report,
        )
    return report


def run_self_test(golden_dir: Path) -> int:
    # 1. Identity comparison must yield 0 diffs
    rep = compare_directories(golden_dir, golden_dir)
    if not rep.passed or rep.total_byte_diffs != 0:
        sys.stdout.write(f"[FAIL] Identity check failed: {rep.to_dict()}\n")
        return 1

    # 2. 1-byte mutation probe must pinpoint exact (universe, ch_1based, expected, actual)
    manifest = json.loads((golden_dir / "manifest.json").read_text(encoding="utf-8"))
    first_raw = golden_dir / manifest["real_shows"][0]["raw_frames_file"]
    decoded = _load_raw_gz(first_raw)
    sec = next(iter(decoded))
    fkey = next(iter(decoded[sec]))
    u_map = decoded[sec][fkey]
    u0 = sorted(u_map.keys())[0]
    mutated = bytearray(u_map[u0])
    orig_val = mutated[17]
    mutated[17] = (orig_val + 1) & 0xFF
    probe_report = OracleCompareReport()
    compare_universe_frame_maps("mutation_probe", fkey, {u0: u_map[u0]}, {u0: bytes(mutated)}, probe_report)
    if (
        probe_report.passed
        or probe_report.total_byte_diffs != 1
        or len(probe_report.channel_diffs) != 1
        or probe_report.channel_diffs[0].channel_1based != 18
        or probe_report.channel_diffs[0].expected != orig_val
        or probe_report.channel_diffs[0].actual != ((orig_val + 1) & 0xFF)
    ):
        sys.stdout.write(f"[FAIL] 1-byte mutation probe failed: {probe_report.to_dict()}\n")
        return 1

    sys.stdout.write(
        f"[PASS] DMX Oracle self-test OK: {rep.total_universe_frames} universe-frames verified "
        f"(0 byte diffs); 1-byte mutation probe pinpointed U{u0}.CH18 ({orig_val} -> {(orig_val + 1) & 0xFF}).\n"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare DMX frames against Tier-2 Golden Oracle.")
    parser.add_argument("--golden-dir", type=Path, default=DEFAULT_GOLDEN_DIR)
    parser.add_argument("--candidate-dir", type=Path, default=None)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    if args.self_test:
        return run_self_test(args.golden_dir)
    if args.candidate_dir is None:
        parser.error("Provide --candidate-dir or --self-test")

    rep = compare_directories(args.golden_dir, args.candidate_dir)
    if args.json_out:
        args.json_out.write_text(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    status = "PASS" if rep.passed else "FAIL"
    sys.stdout.write(
        f"[{status}] matched={rep.matched_universe_frames}/{rep.total_universe_frames} "
        f"mismatched={rep.mismatched_universe_frames} byte_diffs={rep.total_byte_diffs}\n"
    )
    return 0 if rep.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
