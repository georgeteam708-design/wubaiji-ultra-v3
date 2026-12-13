"""Permanent Open-Source & Commercial Hygiene Gate Tests."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT_STR = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT_STR not in sys.path:
    sys.path.insert(0, _REPO_ROOT_STR)

from tools.quality.check_commercial_gates import (  # noqa: E402
    _FORBIDDEN_KEY_SHA256_DIGESTS,
    _HEX8_TOKEN_RE,
    _HEX64_TOKEN_RE,
    REPO_ROOT,
    scan_oss_leak_findings,
)

_FORBIDDEN_SUBSTRINGS: tuple[str, ...] = (
    "Users" + "\\lx",
    "换机完整" + "移植包",
    "qascade-release" + "-tools",
    "depence_" + "r4",
    "RECOVERED_" + "DEPENCE_KEYS",
    "RECOVERED_" + "DFIX_KEYS",
)

_FORBIDDEN_CIRCUMVENTION_AND_RIPPING_TOKENS: tuple[str, ...] = (
    "WUBAIJI_DEPENCE_" + "ZIPCRYPTO_KEYS",
    "WUBAIJI_DFIX_" + "ZIPCRYPTO_KEYS",
    "QASCADE_" + "DEPENCE_KEYS",
    ".depence." + "bkkeys",
    "ZipCrypto" + "Stream",
    "ZipCrypto" + "State",
    "zipcrypto_" + "decrypt",
    "zipcrypto_" + "keystream",
    "decrypt_zipcrypto_" + "stored_entry",
    "build_zipcrypto_" + "archive",
    "SN3D" + "GEOMETRY",
    "read_sn3dgeometry_" + "meshes",
    "read_resource_" + "depack_entry",
)


@pytest.mark.unit
def test_zero_oss_leak_tokens_or_third_party_tutorial_dumps() -> None:
    findings = scan_oss_leak_findings(REPO_ROOT)
    assert not findings, f"OSS hygiene violations found: {[f.format_actionable() for f in findings]}"

    # Also verify non-ignored workspace tree has 0 literal occurrences
    skip_dirs = {
        ".git",
        ".venv",
        "target",
        "build",
        "dist",
        "reports",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".grimp_cache",
        ".import_linter_cache",
    }
    # Godot writes machine-specific editor metadata on import. Enforce that
    # this generated cache is untracked before excluding it from the local scan.
    cache = REPO_ROOT / "game" / ".godot"
    assert not subprocess.check_output(["git", "ls-files", "--", "game/.godot"], cwd=REPO_ROOT).strip()
    lowered = tuple(tok.casefold() for tok in _FORBIDDEN_SUBSTRINGS)
    for path in sorted(REPO_ROOT.rglob("*")):
        if path.is_relative_to(cache) or any(part in skip_dirs for part in path.parts):
            continue
        if len(path.parts) >= 3 and path.parts[-3:-1] == ("third_party", "xess3"):
            continue
        if len(path.parts) >= 4 and path.parts[-4:-1] == ("third_party", "xess3", "inc"):
            continue
        if len(path.parts) >= 3 and path.parts[-3:-1] == ("resources", "engine3d") and path.parts[-1] == "xess3":
            continue
        if "xess3" in path.parts and (
            path.is_relative_to(REPO_ROOT / "resources" / "engine3d" / "xess3")
            or path.is_relative_to(REPO_ROOT / "native" / "wubaiji_engine3d" / "third_party" / "xess3")
        ):
            continue
        if not path.is_file() or path.name == "test_oss_hygiene.py":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        folded = text.casefold()
        rel = path.relative_to(REPO_ROOT).as_posix()
        for tok in lowered:
            assert tok not in folded, f"Forbidden leak token {tok!r} in {rel}"
        for match in _HEX8_TOKEN_RE.finditer(text):
            digest = hashlib.sha256(match.group(1).replace("_", "").lower().encode("ascii")).hexdigest()
            assert digest not in _FORBIDDEN_KEY_SHA256_DIGESTS, f"Forbidden key digest {digest[:12]} in {rel}"
        for match in _HEX64_TOKEN_RE.finditer(text):
            digest = hashlib.sha256(match.group(1).lower().encode("ascii")).hexdigest()
            assert digest not in _FORBIDDEN_KEY_SHA256_DIGESTS, f"Forbidden keystream digest {digest[:12]} in {rel}"


@pytest.mark.unit
def test_zero_zipcrypto_circumvention_or_proprietary_asset_ripping() -> None:
    """Permanent anti-circumvention & anti-proprietary-ripping compliance gate."""
    scan_roots = (
        REPO_ROOT / "src",
        REPO_ROOT / "crates",
        REPO_ROOT / "assets" / "tutorial",
        REPO_ROOT / "LICENSES.md",
    )
    skip_dirs = {"target", "__pycache__", ".venv", "build"}
    lowered = tuple(tok.casefold() for tok in _FORBIDDEN_CIRCUMVENTION_AND_RIPPING_TOKENS)
    for root in scan_roots:
        paths = [root] if root.is_file() else sorted(root.rglob("*"))
        for path in paths:
            if any(part in skip_dirs for part in path.parts) or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            folded = text.casefold()
            rel = path.relative_to(REPO_ROOT).as_posix()
            for tok in lowered:
                assert tok not in folded, f"Forbidden circumvention/ripping token {tok!r} in {rel}"

    # Verify LICENSES.md carries clean-room interoperability & trademark disclaimer
    licenses_text = (REPO_ROOT / "LICENSES.md").read_text(encoding="utf-8")
    assert "Syncronorm GmbH" in licenses_text
    assert "MVR 1.6" in licenses_text
    assert "GDTF 1.2" in licenses_text
    assert ("ZIPCRYPTO_" + "KEYS") not in licenses_text

    # Verify icons manifest has clean MIT/permissive provenance and zero stale third-party source tags
    manifest_raw = (REPO_ROOT / "resources" / "icons" / "manifest.json").read_text(encoding="utf-8")
    assert "depence" not in manifest_raw.casefold()
    assert "syncronorm" not in manifest_raw.casefold()
    manifest_obj = json.loads(manifest_raw)
    assert "MIT-licensed Tabler Icons" in str(manifest_obj.get("license_provenance", ""))


@pytest.mark.unit
def test_xess3_git_excluded_and_local_sdk_documented() -> None:
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "resources/engine3d/xess3/" in gitignore
    assert "native/wubaiji_engine3d/third_party/xess3/" in gitignore
    assert (REPO_ROOT / "resources" / "engine3d" / "XESS3_LOCAL_SDK.md").is_file()

    cmake_text = (REPO_ROOT / "native" / "wubaiji_engine3d" / "CMakeLists.txt").read_text(encoding="utf-8")
    assert "WUBAIJI_HAS_XESS3_SDK" in cmake_text

    # Confirm git check-ignore --no-index matches both XeSS3 directories
    git_exe = shutil_which_git()
    if git_exe is not None:
        for rel in (
            "resources/engine3d/xess3/libxess.dll",
            "native/wubaiji_engine3d/third_party/xess3/LICENSE",
        ):
            proc = subprocess.run(
                [git_exe, "check-ignore", "--no-index", "-q", rel],
                cwd=REPO_ROOT,
                check=False,
            )
            assert proc.returncode == 0, f"{rel} must be ignored by .gitignore"


def shutil_which_git() -> str | None:
    from tools.quality.check_commercial_gates import _resolve_git_bin_dir

    git_dir = _resolve_git_bin_dir()
    if git_dir is None:
        return None
    exe = git_dir / "git.exe"
    return str(exe) if exe.is_file() else None
