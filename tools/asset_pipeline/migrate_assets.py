"""Migrate canonical offline manual, fonts, and CC0 UI audio.

Excludes dead Three.js/WebView2 3D assets (``assets/fountain_lite/``,
``assets/output_preview/``), legacy ``docs/用户手册-旧版.html``, third-party
Depence R4 documentation dumps, ``.bak*`` files, ``smoke-evidence``, and ``debug.pak``.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from pathlib import Path

LOGGER = logging.getLogger("asset_pipeline.migrate_assets")

DISALLOWED_PATTERNS = (".bak", "smoke-evidence", "smoke_evidence", "debug.pak")


def _is_disallowed(path: Path) -> bool:
    lower = path.as_posix().lower()
    return any(tok in lower for tok in DISALLOWED_PATTERNS)


def _copy_tree(src: Path, dst: Path) -> tuple[int, int]:
    count = 0
    total_bytes = 0
    for item in sorted(src.rglob("*")):
        if not item.is_file() or _is_disallowed(item):
            continue
        rel = item.relative_to(src)
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        data = item.read_bytes()
        out.write_bytes(data)
        count += 1
        total_bytes += len(data)
    return count, total_bytes


def migrate_assets(source_root: Path, target_root: Path, max_rel_len: int = 120) -> dict[str, object]:
    """Migrate clean ``assets/`` tree and return migration & verification summary."""
    assets_out = target_root / "assets"
    if assets_out.exists():
        shutil.rmtree(assets_out)
    assets_out.mkdir(parents=True, exist_ok=True)

    # 1. Brand icons & fonts (CC0/SIL OFL SourceHanSansSC-Bold.otf + web-ui.css)
    brand_count, brand_bytes = _copy_tree(source_root / "assets" / "brand", assets_out / "brand")

    # 2. CC0 UI sound assets
    audio_count, audio_bytes = _copy_tree(source_root / "assets" / "ui_mode_audio", assets_out / "ui_mode_audio")

    # 3. Canonical offline manual (用户手册.html, NOT docs/用户手册-旧版.html)
    manual_src = source_root / "用户手册.html"
    if not manual_src.is_file():
        raise FileNotFoundError(f"Canonical manual missing: {manual_src}")
    manual_text = manual_src.read_text(encoding="utf-8")
    # Update relative font CSS path for placement under assets/tutorial/用户手册.html
    manual_text = manual_text.replace("./assets/brand/fonts/web-ui.css", "../brand/fonts/web-ui.css")
    manual_dst = assets_out / "tutorial" / "用户手册.html"
    manual_dst.parent.mkdir(parents=True, exist_ok=True)
    manual_bytes = manual_text.encode("utf-8")
    manual_dst.write_bytes(manual_bytes)

    # Verify manual's local font CSS link resolves
    css_rel = "../brand/fonts/web-ui.css"
    if not (manual_dst.parent / css_rel).resolve().is_file():
        raise FileNotFoundError(f"Manual font stylesheet missing at {(manual_dst.parent / css_rel).resolve()}")

    # 4. Audit target assets/ for MAX_PATH safety and zero disallowed files
    src_assets_bytes = sum(p.stat().st_size for p in (source_root / "assets").rglob("*") if p.is_file())
    src_assets_bytes += manual_src.stat().st_size

    dst_files = [p for p in assets_out.rglob("*") if p.is_file()]
    dst_assets_bytes = sum(p.stat().st_size for p in dst_files)
    max_rel = max(len(p.relative_to(target_root).as_posix()) for p in dst_files)
    max_abs = max(len(str(p)) for p in dst_files)
    over_limit = [
        p.relative_to(target_root).as_posix()
        for p in dst_files
        if len(p.relative_to(target_root).as_posix()) > max_rel_len
    ]
    disallowed_hits = [p.relative_to(target_root).as_posix() for p in dst_files if _is_disallowed(p)]
    if over_limit:
        raise RuntimeError(f"Relative paths exceeded {max_rel_len} chars: {over_limit[:5]}")
    if disallowed_hits:
        raise RuntimeError(f"Disallowed files found: {disallowed_hits}")

    summary: dict[str, object] = {
        "schema": "wubaiji-assets-manifest-v1",
        "source_assets_plus_manual_bytes": src_assets_bytes,
        "target_assets_bytes": dst_assets_bytes,
        "brand_files": brand_count,
        "brand_bytes": brand_bytes,
        "ui_audio_files": audio_count,
        "ui_audio_bytes": audio_bytes,
        "manual_bytes": len(manual_bytes),
        "max_relative_path_chars": max_rel,
        "max_absolute_path_chars": max_abs,
        "disallowed_files_count": len(disallowed_hits),
        "excluded_dead_threejs": True,
        "excluded_legacy_manual": True,
        "excluded_third_party_docs": True,
    }
    (assets_out / "manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate manual, fonts, and CC0 UI audio assets")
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
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    summary = migrate_assets(args.source_root.resolve(), args.target_root.resolve())
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
