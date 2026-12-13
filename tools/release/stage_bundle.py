"""Assemble the Windows game from frozen workbench and exported Godot binaries."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.release.build_release import APP_NAME, REPO_ROOT, BundleHygieneError, run_bundle_hygiene_gate
from tools.stage_content import build as build_content

PLAYER_FILES = ("StagePlayer.exe", "StagePlayer.pck", "GODOT-LICENSE.txt", "GODOT-COPYRIGHT.txt")
DOCUMENTS = ("LICENSE", "LICENSES.md", "LGPL-CORRESPONDING-SOURCE-OFFER.md", "docs/engineering/GODOT_STAGE.md")


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _copy(source: Path, target: Path) -> None:
    if not source.is_file() or not source.stat().st_size:
        raise FileNotFoundError(source)
    shutil.copy2(source, target / source.name)


def _stage(root: Path, frozen: Path, player: Path) -> None:
    workbench = frozen / APP_NAME
    audit = run_bundle_hygiene_gate(workbench, enforce_size_budget=True)
    if not audit.passed:
        raise BundleHygieneError("\n".join(audit.violations))

    # Never merge a development content directory, cached snapshots, editor
    # settings, or the previous PCK's loose assets into the shipping bundle.
    stage = root / "StagePlayer"
    stage.mkdir()
    for name in PLAYER_FILES:
        _copy(player / name, stage)
    for doc in DOCUMENTS:
        _copy(REPO_ROOT / doc, root)
    _copy(frozen / "sbom.cdx.json", root)
    shutil.copytree(workbench, root / APP_NAME)
    build_content(stage / "content")
    files = sorted(p for p in root.rglob("*") if p.is_file())
    manifest = root / "SHA256SUMS.txt"
    with manifest.open("x", encoding="utf-8", newline="\n") as stream:
        for path in files:
            stream.write(f"{_digest(path)}  {path.relative_to(root).as_posix()}\n")


def _archive(root: Path, archive: Path) -> None:
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                z.write(path, (Path(root.name) / path.relative_to(root)).as_posix())
    with zipfile.ZipFile(archive, "r") as check:
        bad = check.testzip()
        if bad is not None:
            raise zipfile.BadZipFile(bad)


def assemble(frozen: Path, player: Path, output: Path, *, portable: bool = False) -> None:
    """Publish only a completed build and refuse to overwrite a previous one."""
    output = output.resolve()
    archive = output.with_name(output.name + ".zip")
    if output.exists() or (portable and archive.exists()):
        raise FileExistsError(output if output.exists() else archive)
    if output.is_relative_to((frozen / APP_NAME).resolve()):
        raise ValueError("Output must be outside the workbench bundle")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".stage-") as temp:
        partial = Path(temp) / output.name
        partial.mkdir()
        _stage(partial, frozen, player)
        if portable:
            packed = Path(temp) / archive.name
            _archive(partial, packed)
            packed.rename(archive)
        partial.rename(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path, help="build_release distribution directory")
    parser.add_argument("--player", required=True, type=Path, help="Godot export with both license files")
    parser.add_argument("--out", required=True, type=Path, help="new folder for the complete game")
    parser.add_argument("--portable", action="store_true", help="also write and read back a ZIP file")
    args = parser.parse_args()
    assemble(args.frozen, args.player, args.out, portable=args.portable)


if __name__ == "__main__":
    main()
