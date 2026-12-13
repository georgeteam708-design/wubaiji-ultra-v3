"""Only complete, matched, redistributable Windows bundles should be released."""

from __future__ import annotations

import hashlib
from pathlib import Path
from zipfile import ZipFile

import pytest
from tools.release import stage_bundle
from tools.release.build_release import APP_NAME, REQUIRED_BUNDLE_REL_PATHS, BundleHygieneError

pytestmark = pytest.mark.unit


@pytest.fixture
def sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    frozen, player = tmp_path / "dist", tmp_path / "export"
    player.mkdir()
    for name in (*REQUIRED_BUNDLE_REL_PATHS, "_internal/_wubaiji_core/core.pyd"):
        file = frozen / APP_NAME / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(b"test")
    (frozen / "sbom.cdx.json").write_text("{}", encoding="utf-8")
    for name in stage_bundle.PLAYER_FILES:
        (player / name).write_bytes(b"player")
    content = player / "content"
    content.mkdir()
    (content / "private.dmxt").write_bytes(b"not for distribution")

    def fresh(folder: Path) -> None:
        folder.mkdir()
        (folder / "demo.json").write_bytes(b"{}")

    monkeypatch.setattr(stage_bundle, "build_content", fresh)
    return frozen, player, tmp_path / "舞台 压测"


def test_bundle_is_portable_and_verifiable(sources: tuple[Path, Path, Path]) -> None:
    frozen, player, target = sources
    stage_bundle.assemble(frozen, player, target, portable=True)
    manifest = target / "SHA256SUMS.txt"
    records = manifest.read_text(encoding="utf-8").splitlines()
    assert not (target / "StagePlayer/content/private.dmxt").exists()
    assert (target / "StagePlayer/content/demo.json").is_file()
    with ZipFile(target.with_suffix(".zip")) as archive:
        assert len(archive.namelist()) == len(records) + 1
        assert archive.read(f"{target.name}/SHA256SUMS.txt") == manifest.read_bytes()
        for record in records:
            digest, name = record.split("  ", 1)
            assert hashlib.sha256(archive.read(f"{target.name}/{name}")).hexdigest() == digest
    with pytest.raises(FileExistsError):
        stage_bundle.assemble(frozen, player, target)


def test_missing_pck_or_banned_payload_prevents_publish(sources: tuple[Path, Path, Path]) -> None:
    frozen, player, target = sources
    (player / "StagePlayer.pck").write_bytes(b"")
    with pytest.raises(FileNotFoundError):
        stage_bundle.assemble(frozen, player, target, portable=True)
    (frozen / APP_NAME / "symbols.pdb").write_bytes(b"debug")
    with pytest.raises(BundleHygieneError):
        stage_bundle.assemble(frozen, player, target, portable=True)
    assert not target.exists()
    assert not target.with_suffix(".zip").exists()
    assert not list(target.parent.glob(".stage-*"))
