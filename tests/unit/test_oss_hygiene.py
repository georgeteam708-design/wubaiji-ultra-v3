"""Permanent Open-Source & Commercial Hygiene Gate Tests."""

from __future__ import annotations

import hashlib
import subprocess

import pytest
from tools.quality.check_commercial_gates import (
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
    lowered = tuple(tok.casefold() for tok in _FORBIDDEN_SUBSTRINGS)
    for path in sorted(REPO_ROOT.rglob("*")):
        if any(part in skip_dirs for part in path.parts):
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
