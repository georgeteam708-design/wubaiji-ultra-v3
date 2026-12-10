"""Prune unused Tabler SVGs and assemble canonical icons/art manifest.

Scans a source tree (default: ``01-源码-worktree``) for every referenced Tabler
icon name (literal helper calls, icon maps, theme/UI dictionaries, preset
catalogues, and direct ``.svg`` paths), copies ONLY the referenced Tabler SVGs
plus all first-party ``art_assets`` (122 files), splitter grips, and canonical
``app.ico`` / brand icon PNGs into ``resources/icons/``, and writes a
deterministic ``resources/icons/manifest.json``.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import logging
import re
import shutil
import sys
from pathlib import Path

LOGGER = logging.getLogger("asset_pipeline.prune_icons")

ICON_HELPER_NAMES = frozenset(
    {
        "load_tabler_icon",
        "load_tabler_pixmap",
        "make_main_icon",
        "_panel_icon",
        "_menu_icon",
        "make_tabler_effect_icon",
        "_svg_bytes",
        "_icon_exists",
        "_tabler_svg_text",
        "set_toolbar_icon",
    }
)

SVG_PATH_RE = re.compile(r"([a-z0-9-]+)\.svg")

# Fallback/safety icons guaranteed to remain present even if resolved dynamically.
REQUIRED_FALLBACK_ICONS = (
    "sparkles",
    "layout-sidebar",
    "alert-triangle",
    "info-circle",
    "circle-dot",
    "check",
    "chevron-down",
    "chevron-right",
    "chevron-left",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _copy_with_meta(src: Path, dst: Path) -> dict[str, object]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = src.read_bytes()
    dst.write_bytes(data)
    return {
        "bytes": len(data),
        "sha256": _sha256_bytes(data),
    }


def _collect_available_tabler(source_root: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    base = source_root / "src" / "ui" / "icon_assets" / "tabler" / "package" / "icons"
    outline = {p.stem: p for p in sorted((base / "outline").glob("*.svg"))}
    filled = {p.stem: p for p in sorted((base / "filled").glob("*.svg"))}
    return outline, filled


def scan_referenced_tabler_icons(
    source_root: Path,
    available_outline: dict[str, Path],
    available_filled: dict[str, Path],
) -> tuple[dict[str, list[str]], list[dict[str, str]]]:
    """Scan ``source_root/src`` for all referenced Tabler icons and missing calls."""
    all_available = set(available_outline) | set(available_filled)
    referenced: dict[str, set[str]] = {}
    missing_explicit: list[dict[str, str]] = []

    for icon in REQUIRED_FALLBACK_ICONS:
        if icon in all_available:
            referenced.setdefault(icon, set()).add("<required-fallback>")
        else:
            missing_explicit.append({"file": "<required-fallback>", "helper": "fallback", "icon": icon})

    src_dir = source_root / "src"
    for py_path in sorted(src_dir.rglob("*.py")):
        rel = py_path.relative_to(source_root).as_posix()
        text = py_path.read_text(encoding="utf-8", errors="ignore")
        is_ui_or_preset = rel.startswith("src/ui/") or "preset" in rel or "icon" in rel

        for match in SVG_PATH_RE.finditer(text):
            stem = match.group(1)
            if stem in all_available:
                referenced.setdefault(stem, set()).add(rel)

        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn_name = ""
                if isinstance(node.func, ast.Name):
                    fn_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    fn_name = node.func.attr
                if (
                    fn_name in ("load_tabler_icon", "load_tabler_pixmap", "_svg_bytes", "_tabler_svg_text")
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    icon_name = node.args[0].value.strip()
                    if icon_name in all_available:
                        referenced.setdefault(icon_name, set()).add(rel)
                    else:
                        missing_explicit.append({"file": rel, "helper": fn_name, "icon": icon_name})

            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                val = node.value.strip()
                if not val:
                    continue
                if "-" in val and val in all_available:
                    referenced.setdefault(val, set()).add(rel)
                elif is_ui_or_preset:
                    if val in all_available:
                        referenced.setdefault(val, set()).add(rel)
                    kebab = val.replace("_", "-")
                    if kebab in all_available:
                        referenced.setdefault(kebab, set()).add(rel)

    sorted_refs = {k: sorted(v) for k, v in sorted(referenced.items())}
    return sorted_refs, missing_explicit


def prune_icons(source_root: Path, target_root: Path) -> dict[str, object]:
    """Execute icon pruning and write ``resources/icons/manifest.json``."""
    outline_map, filled_map = _collect_available_tabler(source_root)
    referenced, missing = scan_referenced_tabler_icons(source_root, outline_map, filled_map)
    if missing:
        raise RuntimeError(f"Missing explicit Tabler icon references: {missing}")

    icons_out = target_root / "resources" / "icons"
    if icons_out.exists():
        shutil.rmtree(icons_out)
    icons_out.mkdir(parents=True, exist_ok=True)

    # 1. Copy pruned Tabler SVGs (outline + filled if present for that name) + LICENSE
    tabler_entries: dict[str, object] = {}
    tabler_out_dir = icons_out / "tabler"
    for name, sources in referenced.items():
        variants: dict[str, object] = {}
        if name in outline_map:
            dst = tabler_out_dir / "outline" / f"{name}.svg"
            meta = _copy_with_meta(outline_map[name], dst)
            variants["outline"] = {
                "path": f"tabler/outline/{name}.svg",
                **meta,
            }
        if name in filled_map:
            dst = tabler_out_dir / "filled" / f"{name}.svg"
            meta = _copy_with_meta(filled_map[name], dst)
            variants["filled"] = {
                "path": f"tabler/filled/{name}.svg",
                **meta,
            }
        tabler_entries[name] = {
            "variants": variants,
            "sources": sources,
        }

    tabler_license = source_root / "src" / "ui" / "icon_assets" / "tabler" / "package" / "LICENSE"
    if tabler_license.is_file():
        _copy_with_meta(tabler_license, tabler_out_dir / "LICENSE")

    # 2. Copy splitter grips
    splitter_entries: dict[str, object] = {}
    splitter_src = source_root / "src" / "ui" / "icon_assets" / "splitter"
    for src_file in sorted(splitter_src.rglob("*")):
        if src_file.is_file():
            rel = src_file.relative_to(splitter_src).as_posix()
            dst = icons_out / "splitter" / rel
            splitter_entries[rel] = {
                "path": f"splitter/{rel}",
                **_copy_with_meta(src_file, dst),
            }

    # 3. Copy all first-party art_assets (122 files)
    art_entries: dict[str, object] = {}
    art_src = source_root / "src" / "ui" / "art_assets"
    for src_file in sorted(art_src.rglob("*")):
        if src_file.is_file():
            rel = src_file.relative_to(art_src).as_posix()
            dst = icons_out / "art_assets" / rel
            art_entries[rel] = {
                "path": f"art_assets/{rel}",
                **_copy_with_meta(src_file, dst),
            }

    # 4. Copy canonical light brand app.ico (`雾白纪ULTRA图标.ico`) and brand PNGs
    brand_entries: dict[str, object] = {}
    canonical_ico = source_root / "雾白纪ULTRA图标.ico"
    if not canonical_ico.is_file():
        raise FileNotFoundError(f"Canonical light brand ICO not found: {canonical_ico}")
    brand_entries["app.ico"] = {
        "path": "app.ico",
        **_copy_with_meta(canonical_ico, icons_out / "app.ico"),
    }
    legacy_png = source_root / "雾白纪ULTRA图标.png"
    if legacy_png.is_file():
        brand_entries["ultra-256.png"] = {
            "path": "brand/ultra-256.png",
            **_copy_with_meta(legacy_png, icons_out / "brand" / "ultra-256.png"),
        }
    brand_dir = source_root / "assets" / "brand"
    for png in sorted(brand_dir.glob("ultra-*.png")):
        brand_entries[png.name] = {
            "path": f"brand/{png.name}",
            **_copy_with_meta(png, icons_out / "brand" / png.name),
        }

    source_tabler_files = len(outline_map) + len(filled_map)
    pruned_tabler_files = sum(len(v["variants"]) for v in tabler_entries.values())  # type: ignore[index]
    source_tabler_bytes = sum(p.stat().st_size for p in outline_map.values()) + sum(
        p.stat().st_size for p in filled_map.values()
    )
    pruned_tabler_bytes = sum(
        v["bytes"]  # type: ignore[index]
        for entry in tabler_entries.values()
        for v in entry["variants"].values()  # type: ignore[index]
    )

    manifest: dict[str, object] = {
        "schema": "wubaiji-icons-manifest-v1",
        "stats": {
            "tabler_source_svg_count": source_tabler_files,
            "tabler_pruned_name_count": len(tabler_entries),
            "tabler_pruned_svg_count": pruned_tabler_files,
            "tabler_source_bytes": source_tabler_bytes,
            "tabler_pruned_bytes": pruned_tabler_bytes,
            "art_assets_count": len(art_entries),
            "splitter_count": len(splitter_entries),
            "brand_count": len(brand_entries),
            "missing_references_count": len(missing),
        },
        "missing_references": missing,
        "tabler": tabler_entries,
        "art_assets": art_entries,
        "splitter": splitter_entries,
        "brand": brand_entries,
    }
    manifest_path = icons_out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prune Tabler icons and build resources/icons/manifest.json")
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
    manifest = prune_icons(args.source_root.resolve(), args.target_root.resolve())
    stats = manifest["stats"]
    sys.stdout.write(json.dumps(stats, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
