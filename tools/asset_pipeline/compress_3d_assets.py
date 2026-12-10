"""Reproducible lossless 3D mesh compression, deduplication, and resource migration.

Compresses stride-48 (12 float32) ``<lod>.bin`` meshes from
``integrated_devices_candidate/``, ``whole-rig-models/``, ``authored_devices/``,
and ``patent_devices/`` into content-addressed RFC-1950 ``_blobs/<sha256>.bin.zlib``
files, rewrites each ``<lod>.parts.json`` with ``"bin_ref": "../../_blobs/<sha256>.bin.zlib"``
(matching ``wubaiji_engine3d``'s ``model_loader.cpp`` contract), verifies 100%
bit-exact roundtrip & bounding-box parity, and migrates Takram atmosphere LUTs,
ocean foam, LOD sidecars, registries, and modular ``xess3/`` & ``fsr3/`` upscalers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import shutil
import struct
import sys
import zlib
from pathlib import Path

LOGGER = logging.getLogger("asset_pipeline.compress_3d_assets")

VERTEX_FLOATS = 12
VERTEX_BYTES = VERTEX_FLOATS * 4
VERTEX_UNPACK = struct.Struct("<12f")

MODEL_GROUPS = (
    ("integrated_devices_candidate", "native/engine3d/resources/integrated_devices_candidate"),
    ("whole-rig-models", "resources/engine3d/whole-rig-models"),
    ("authored_devices", "native/engine3d/resources/authored_devices"),
    ("patent_devices", "native/engine3d/resources/patent_devices"),
)

SKIP_SUBDIRS = frozenset({"generation", "original-bind-evidence", "__pycache__"})
COPY_METADATA_FILES = (
    "model.json",
    "admission_policy.json",
    "asset_inventory.json",
    "asset_validation.json",
    "README.md",
    "sources_and_rights.md",
    "fan_part_coverage.md",
)

TAKRAM_ATMOSPHERE_FILES = (
    "stars.bin",
    "transmittance.bin",
    "scattering.bin",
    "stbn.bin",
    "irradiance.bin",
    "higher_order_scattering.bin",
    "PROVENANCE.json",
    "NIGHT-PROVENANCE.json",
    "Takram-LICENSE.txt",
    "Takram-MIT-LICENSE.txt",
    "THIRD-PARTY-NOTICES.txt",
    "Water-LICENSE.txt",
)

TAKRAM_CLOUD_FILES = (
    "local_weather.png",
    "shape.bin",
    "shape_detail.bin",
    "PROVENANCE.json",
    "LICENSE.txt",
)

ROOT_JSON_REGISTRIES = (
    ("resources/engine3d/integrated-reference-displays.json", "integrated-reference-displays.json"),
    ("resources/engine3d/real-device-display-bindings.json", "real-device-display-bindings.json"),
    ("resources/engine3d/whole-rig-defaults.json", "whole-rig-defaults.json"),
    ("resources/engine3d/whole-rig-installation.json", "whole-rig-installation.json"),
    ("native/engine3d/resources/verified_visual_registry.json", "verified_visual_registry.json"),
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_mesh_aabb(raw_bytes: bytes) -> tuple[int, list[float], list[float]]:
    """Compute exact vertex count and 3D AABB ``(min_xyz, max_xyz)`` for stride-48 vertices."""
    if len(raw_bytes) == 0 or len(raw_bytes) % VERTEX_BYTES != 0:
        raise ValueError(f"Invalid stride-48 mesh byte length: {len(raw_bytes)}")
    min_x = min_y = min_z = math.inf
    max_x = max_y = max_z = -math.inf
    count = 0
    for floats in VERTEX_UNPACK.iter_unpack(raw_bytes):
        x, y, z = floats[0], floats[1], floats[2]
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise ValueError(f"Non-finite vertex position at index {count}")
        min_x = min(min_x, x)
        min_y = min(min_y, y)
        min_z = min(min_z, z)
        max_x = max(max_x, x)
        max_y = max(max_y, y)
        max_z = max(max_z, z)
        count += 1
    return count, [min_x, min_y, min_z], [max_x, max_y, max_z]


def _copy_dir_filtered(src: Path, dst: Path) -> tuple[int, int]:
    """Copy a directory cleanly; return ``(file_count, total_bytes)``."""
    if not src.is_dir():
        return 0, 0
    count = 0
    total_bytes = 0
    for item in sorted(src.rglob("*")):
        if not item.is_file():
            continue
        if any(part in SKIP_SUBDIRS for part in item.relative_to(src).parts):
            continue
        rel = item.relative_to(src)
        out_path = dst / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        data = item.read_bytes()
        out_path.write_bytes(data)
        count += 1
        total_bytes += len(data)
    return count, total_bytes


def _process_model_dir(
    group_name: str,
    src_model_dir: Path,
    dst_model_dir: Path,
    blobs_dir: Path,
    blob_cache: dict[str, dict[str, object]],
) -> tuple[int, int, dict[str, object]]:
    """Compress all ``<lod>.bin`` files in one authored model directory."""
    dst_model_dir.mkdir(parents=True, exist_ok=True)
    raw_dir_bytes = sum(p.stat().st_size for p in src_model_dir.rglob("*") if p.is_file())
    out_dir_bytes = 0

    for name in COPY_METADATA_FILES:
        meta_src = src_model_dir / name
        if meta_src.is_file():
            data = meta_src.read_bytes()
            (dst_model_dir / name).write_bytes(data)
            out_dir_bytes += len(data)

    lods_info: dict[str, object] = {}
    for parts_src in sorted(src_model_dir.glob("*.parts.json")):
        lod_name = parts_src.name[: -len(".parts.json")]
        bin_src = src_model_dir / f"{lod_name}.bin"
        if not bin_src.is_file():
            raise FileNotFoundError(f"Missing binary mesh for {parts_src}: {bin_src}")

        raw_bytes = bin_src.read_bytes()
        raw_sha256 = _sha256(raw_bytes)
        vertex_count, bbox_min, bbox_max = compute_mesh_aabb(raw_bytes)

        if raw_sha256 not in blob_cache:
            compressed = zlib.compress(raw_bytes, level=9)
            if zlib.decompress(compressed) != raw_bytes:
                raise RuntimeError(f"Zlib roundtrip mismatch for {bin_src}")
            blob_name = f"{raw_sha256}.bin.zlib"
            blob_path = blobs_dir / blob_name
            blob_path.write_bytes(compressed)
            blob_cache[raw_sha256] = {
                "blob_file": blob_name,
                "raw_bytes": len(raw_bytes),
                "compressed_bytes": len(compressed),
                "compressed_sha256": _sha256(compressed),
                "vertex_count": vertex_count,
                "bbox_min": bbox_min,
                "bbox_max": bbox_max,
                "ref_count": 0,
            }

        blob_meta = blob_cache[raw_sha256]
        blob_meta["ref_count"] = int(blob_meta["ref_count"]) + 1  # type: ignore[arg-type]

        parts_doc = json.loads(parts_src.read_text(encoding="utf-8"))
        bin_ref = f"../../_blobs/{raw_sha256}.bin.zlib"
        parts_doc["bin_ref"] = bin_ref
        parts_out_bytes = (json.dumps(parts_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (dst_model_dir / parts_src.name).write_bytes(parts_out_bytes)
        out_dir_bytes += len(parts_out_bytes)

        lods_info[lod_name] = {
            "bin_ref": bin_ref,
            "raw_bytes": len(raw_bytes),
            "raw_sha256": raw_sha256,
            "compressed_bytes": blob_meta["compressed_bytes"],
            "vertex_count": vertex_count,
            "bbox_min": bbox_min,
            "bbox_max": bbox_max,
        }

    model_record = {
        "group": group_name,
        "model_id": src_model_dir.name,
        "raw_dir_bytes": raw_dir_bytes,
        "compressed_metadata_bytes": out_dir_bytes,
        "lods": lods_info,
    }
    return raw_dir_bytes, out_dir_bytes, model_record


def run_pipeline(source_root: Path, target_root: Path) -> dict[str, object]:
    """Run full 3D compression, deduplication, and supporting resource migration."""
    engine_out = target_root / "resources" / "engine3d"
    if engine_out.exists():
        shutil.rmtree(engine_out)
    engine_out.mkdir(parents=True, exist_ok=True)

    blobs_dir = engine_out / "_blobs"
    blobs_dir.mkdir(parents=True, exist_ok=True)
    blob_cache: dict[str, dict[str, object]] = {}

    group_stats: dict[str, dict[str, int]] = {}
    model_records: list[dict[str, object]] = []

    for group_name, rel_src in MODEL_GROUPS:
        src_group = source_root / rel_src
        dst_group = engine_out / group_name
        dst_group.mkdir(parents=True, exist_ok=True)

        raw_group_total = sum(
            p.stat().st_size
            for p in src_group.rglob("*")
            if p.is_file() and not any(part in SKIP_SUBDIRS for part in p.relative_to(src_group).parts)
        )
        raw_all_total = sum(p.stat().st_size for p in src_group.rglob("*") if p.is_file())
        out_meta_total = 0

        # Preserve top-level catalogue files (e.g. whole-rig-resources.json)
        for top_file in sorted(src_group.iterdir()):
            if top_file.is_file() and (
                top_file.name == "whole-rig-resources.json"
                or (top_file.suffix in (".json", ".md") and group_name in ("authored_devices", "patent_devices"))
            ):
                data = top_file.read_bytes()
                (dst_group / top_file.name).write_bytes(data)
                out_meta_total += len(data)

        model_count = 0
        for sub in sorted(src_group.iterdir()):
            if not sub.is_dir() or sub.name in SKIP_SUBDIRS:
                continue
            if not (sub / "model.json").is_file():
                continue
            _, model_out_bytes, rec = _process_model_dir(
                group_name,
                sub,
                dst_group / sub.name,
                blobs_dir,
                blob_cache,
            )
            out_meta_total += model_out_bytes
            model_records.append(rec)
            model_count += 1

        group_stats[group_name] = {
            "model_count": model_count,
            "source_total_bytes": raw_all_total,
            "source_runtime_bytes": raw_group_total,
            "target_metadata_bytes": out_meta_total,
        }

    # Migrate root registries + verified_visual_registry.json
    for rel_src, dst_name in ROOT_JSON_REGISTRIES:
        src_p = source_root / rel_src
        if not src_p.is_file():
            raise FileNotFoundError(f"Missing required registry: {src_p}")
        (engine_out / dst_name).write_bytes(src_p.read_bytes())

    # Migrate LOD sidecar cache, ocean foam, library thumbnails
    _copy_dir_filtered(source_root / "resources/engine3d/lod-cache", engine_out / "lod-cache")
    _copy_dir_filtered(source_root / "resources/engine3d/ocean", engine_out / "ocean")
    _copy_dir_filtered(source_root / "resources/engine3d/library-thumbnails", engine_out / "library-thumbnails")

    # Relocate Takram atmosphere & cloud LUTs from assets/fountain_lite/vendor/
    atmo_src = source_root / "assets/fountain_lite/vendor/takram-atmosphere-0.19.1"
    atmo_dst = engine_out / "atmosphere/takram-atmosphere-0.19.1"
    atmo_dst.mkdir(parents=True, exist_ok=True)
    for fname in TAKRAM_ATMOSPHERE_FILES:
        src_f = atmo_src / fname
        if not src_f.is_file():
            raise FileNotFoundError(f"Missing Takram atmosphere asset: {src_f}")
        (atmo_dst / fname).write_bytes(src_f.read_bytes())

    cloud_src = source_root / "assets/fountain_lite/vendor/takram-cloud-shape"
    cloud_dst = engine_out / "atmosphere/takram-cloud-shape"
    cloud_dst.mkdir(parents=True, exist_ok=True)
    for fname in TAKRAM_CLOUD_FILES:
        src_f = cloud_src / fname
        if not src_f.is_file():
            raise FileNotFoundError(f"Missing Takram cloud asset: {src_f}")
        (cloud_dst / fname).write_bytes(src_f.read_bytes())

    # Migrate optional/modular upscaler DLLs (xess3/ and fsr3/) — NEVER GPLv3 codecs/
    xess_count, xess_bytes = _copy_dir_filtered(source_root / "resources/engine3d/xess3", engine_out / "xess3")
    fsr_count, fsr_bytes = _copy_dir_filtered(source_root / "resources/engine3d/fsr3", engine_out / "fsr3")
    runtime_modules = {
        "schema": "wubaiji-runtime-upscalers-v1",
        "optional_modules": {
            "xess3": {
                "path": "xess3",
                "file_count": xess_count,
                "bytes": xess_bytes,
                "fallback": "Built-in DX12 HLSL FSR 1.0",
            },
            "fsr3": {
                "path": "fsr3",
                "file_count": fsr_count,
                "bytes": fsr_bytes,
                "fallback": "Built-in DX12 HLSL FSR 1.0",
            },
        },
        "excluded_gpl_codecs": True,
    }
    (engine_out / "runtime_modules.json").write_text(
        json.dumps(runtime_modules, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    total_blob_bytes = sum(int(v["compressed_bytes"]) for v in blob_cache.values())  # type: ignore[arg-type]
    total_raw_mesh_bytes = sum(
        int(lod["raw_bytes"])  # type: ignore[index]
        for rec in model_records
        for lod in rec["lods"].values()  # type: ignore[union-attr]
    )
    total_target_mesh_meta = sum(int(v["target_metadata_bytes"]) for v in group_stats.values())

    summary = {
        "integrated_and_whole_rig_source_bytes": (
            group_stats["integrated_devices_candidate"]["source_total_bytes"]
            + group_stats["whole-rig-models"]["source_total_bytes"]
        ),
        "all_3d_groups_source_bytes": sum(v["source_total_bytes"] for v in group_stats.values()),
        "raw_mesh_bin_bytes": total_raw_mesh_bytes,
        "deduped_unique_blobs": len(blob_cache),
        "deduped_blobs_compressed_bytes": total_blob_bytes,
        "target_3d_models_total_bytes": total_blob_bytes + total_target_mesh_meta,
        "mesh_compression_ratio": round(total_blob_bytes / max(1, total_raw_mesh_bytes), 4),
        "model_count": len(model_records),
        "xess3_bytes": xess_bytes,
        "fsr3_bytes": fsr_bytes,
    }

    manifest = {
        "schema": "wubaiji-mesh-manifest-v1",
        "summary": summary,
        "groups": group_stats,
        "blobs": {k: blob_cache[k] for k in sorted(blob_cache)},
        "models": model_records,
    }
    (engine_out / "mesh_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def verify_manifest(target_root: Path) -> dict[str, object]:
    """Verify every model in ``mesh_manifest.json`` decompresses bit-exact with identical AABB."""
    engine_out = target_root / "resources" / "engine3d"
    manifest = json.loads((engine_out / "mesh_manifest.json").read_text(encoding="utf-8"))
    verified_lods = 0
    for rec in manifest["models"]:
        model_dir = engine_out / rec["group"] / rec["model_id"]
        if not (model_dir / "model.json").is_file():
            raise FileNotFoundError(f"Missing model.json: {model_dir}")
        for lod_name, lod_meta in rec["lods"].items():
            parts_path = model_dir / f"{lod_name}.parts.json"
            parts_doc = json.loads(parts_path.read_text(encoding="utf-8"))
            bin_ref = parts_doc.get("bin_ref")
            if bin_ref != lod_meta["bin_ref"]:
                raise ValueError(f"bin_ref mismatch in {parts_path}: {bin_ref} != {lod_meta['bin_ref']}")
            blob_path = (model_dir / bin_ref).resolve()
            if not blob_path.is_file():
                raise FileNotFoundError(f"Missing blob for {parts_path}: {blob_path}")
            raw_bytes = zlib.decompress(blob_path.read_bytes())
            if len(raw_bytes) != lod_meta["raw_bytes"]:
                raise ValueError(f"Byte length mismatch for {parts_path}")
            if _sha256(raw_bytes) != lod_meta["raw_sha256"]:
                raise ValueError(f"SHA-256 mismatch for {parts_path}")
            vcount, bmin, bmax = compute_mesh_aabb(raw_bytes)
            if vcount != lod_meta["vertex_count"] or bmin != lod_meta["bbox_min"] or bmax != lod_meta["bbox_max"]:
                raise ValueError(f"Bounding-box parity mismatch for {parts_path}")
            verified_lods += 1
    return {
        "verified_models": len(manifest["models"]),
        "verified_lods": verified_lods,
        "status": "ok",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compress and deduplicate 3D mesh assets for Wubaiji ULTRA")
    default_ws = Path(__file__).resolve().parents[3]
    parser.add_argument(
        "--source-root",
        type=Path,
        default=default_ws / "01-源码-worktree",
        help="Read-only reference codebase root",
    )
    parser.add_argument(
        "--target-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Target clean repository root",
    )
    parser.add_argument("--verify-only", action="store_true", help="Only verify existing mesh_manifest.json")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    target_root = args.target_root.resolve()
    if args.verify_only:
        result = verify_manifest(target_root)
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 0

    manifest = run_pipeline(args.source_root.resolve(), target_root)
    verify_result = verify_manifest(target_root)
    sys.stdout.write(
        json.dumps(
            {"summary": manifest["summary"], "verify": verify_result},
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
