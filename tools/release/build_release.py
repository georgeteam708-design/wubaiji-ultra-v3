"""Deterministic Windows release builder, Bundle Hygiene Gate, Authenticode, and Velopack pipeline.

Replaces the legacy custom release scripts with a single clean pipeline driven by
`packaging/wubaiji_ultra.spec`:
1. Verifies clean prerequisites (`_wubaiji_core`, `wubaiji_engine3d.dll`, spec, licenses).
2. Invokes PyInstaller (`--onedir --plain`) to assemble `dist/雾白纪ULTRA/`.
3. Enforces the post-freeze Bundle Hygiene Gate (zero GPL, zero debug.pak, zero dev/MIR bloat,
   zero `.bak*`, zero paths > 240 chars, unpacked size budget reporting).
4. Archives `.pdb` symbols separately into `dist/symbols/` (never distributed to clients).
5. Generates truthful CycloneDX 1.5 SBOM from the actual frozen `_internal/` directory.
6. Optionally signs binaries via Windows SDK `signtool.exe` (`--sign-thumbprint`).
7. Optionally packages Velopack installers/updates (`Setup.exe`, `Portable.zip`, `.nupkg`,
   `<10%` delta gate) via `vpk`.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import logging
import os
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

_LOG = logging.getLogger("wubaiji.release.build")

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SPEC_PATH = REPO_ROOT / "packaging" / "wubaiji_ultra.spec"
DEFAULT_DIST_ROOT = REPO_ROOT / "dist"
DEFAULT_SYMBOLS_DIR = DEFAULT_DIST_ROOT / "symbols"
DEFAULT_WORK_DIR = REPO_ROOT / "build" / "pyinstaller"
DEFAULT_ENGINE3D_DLL = (
    REPO_ROOT / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.dll"
)
DEFAULT_ENGINE3D_PDB = (
    REPO_ROOT / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.pdb"
)
DEFAULT_TIMESTAMP_URL = "http://timestamp.digicert.com"

APP_NAME = "雾白纪ULTRA"
APP_EXE_NAME = "雾白纪ULTRA.exe"
DEFAULT_PACK_ID = "Wubaiji.Ultra"
DEFAULT_PACK_TITLE = "雾白纪 ULTRA"
MAX_PATH_SAFE_CHARS = 240
DEFAULT_SIZE_BUDGET_MB = 650.0
VELOPACK_DELTA_MAX_RATIO = 0.10

BANNED_BUNDLE_PREFIXES: tuple[str, ...] = (
    "pyqt6",
    "qt6webengine",
    "qtwebengine",
    "llvmlite",
    "numba",
    "librosa",
    "pandas",
    "pygame",
    "pyqtgraph",
    "cython",
    "mypy",
    "pytest",
    "ruff",
    "pyright",
    "qascade_ce",
    "render_lab",
    "smoke-evidence",
)

BANNED_EXACT_NAMES: frozenset[str] = frozenset(
    {
        "qtwebengine_devtools_resources.debug.pak",
        "qtwebengine_resources.pak",
        "qtwebengine_resources_100p.pak",
        "qtwebengine_resources_200p.pak",
        "qtwebengineprocess.exe",
        "engine3d.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
        "wubaijifastmcp.exe",
        "webview2host.exe",
        "llvmlite.dll",
    }
)

BANNED_FILE_SUFFIXES: tuple[str, ...] = (
    ".pdb",
    ".debug.pak",
    ".lib",
    ".exp",
    ".obj",
)

REQUIRED_BUNDLE_REL_PATHS: tuple[str, ...] = (
    APP_EXE_NAME,
    "_internal/wubaiji_engine3d.dll",
    "_internal/LICENSES.md",
    "_internal/LGPL-CORRESPONDING-SOURCE-OFFER.md",
    "_internal/resources/icons/manifest.json",
    "_internal/assets/tutorial/用户手册.html",
)


class BundleHygieneError(RuntimeError):
    """Raised when the frozen bundle violates licensing, bloat, or MAX_PATH rules."""


@dataclass(frozen=True, slots=True)
class BundleHygieneReport:
    """Result of scanning a frozen `--onedir` bundle directory."""

    bundle_dir: str
    file_count: int
    total_bytes: int
    total_mb: float
    size_budget_mb: float
    within_size_budget: bool
    max_relative_path_chars: int
    max_relative_path: str
    top_breakdown_mb: dict[str, float]
    violations: tuple[str, ...] = field(default_factory=tuple)

    @property
    def passed(self) -> bool:
        return len(self.violations) == 0


@dataclass(frozen=True, slots=True)
class PrerequisiteReport:
    """Result of pre-freeze toolchain and artifact checks."""

    python_exe: str
    pyinstaller_available: bool
    wubaiji_core_paths: tuple[str, ...]
    engine3d_dll: str
    spec_path: str
    missing: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return len(self.missing) == 0


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _read_project_version(repo_root: Path = REPO_ROOT) -> str:
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(pyproject["project"]["version"])


def _locate_wubaiji_core_binaries(repo_root: Path = REPO_ROOT) -> tuple[Path, ...]:
    found: list[Path] = []
    spec = importlib.util.find_spec("_wubaiji_core")
    if spec is not None and spec.origin:
        pkg_dir = Path(spec.origin).resolve().parent
        found.extend(sorted(pkg_dir.glob("*.pyd")))
    if not found:
        fallback = repo_root / "crates" / "wubaiji_core" / "python" / "_wubaiji_core"
        if fallback.is_dir():
            found.extend(sorted(fallback.glob("*.pyd")))
    return tuple(found)


def check_build_prerequisites(
    *,
    repo_root: Path = REPO_ROOT,
    spec_path: Path = DEFAULT_SPEC_PATH,
    engine3d_dll: Path = DEFAULT_ENGINE3D_DLL,
    python_exe: Path | None = None,
    require_pyinstaller: bool = True,
) -> PrerequisiteReport:
    """Verify venv, compiled Rust `.pyd`, compiled DX12 DLL, spec, and compliance files."""
    py = Path(python_exe) if python_exe is not None else Path(sys.executable)
    missing: list[str] = []

    if not py.is_file():
        missing.append(f"Python executable not found: {py}")

    pyinstaller_available = importlib.util.find_spec("PyInstaller") is not None
    if require_pyinstaller and not pyinstaller_available:
        missing.append("PyInstaller is not installed in the active Python environment")

    core_pyds = _locate_wubaiji_core_binaries(repo_root)
    if not core_pyds:
        missing.append("_wubaiji_core compiled .pyd not found (run maturin develop --release)")

    if not engine3d_dll.is_file():
        missing.append(f"Compiled wubaiji_engine3d.dll not found: {engine3d_dll}")

    if not spec_path.is_file():
        missing.append(f"PyInstaller spec not found: {spec_path}")

    for required_file in ("main.py", "LICENSES.md", "LGPL-CORRESPONDING-SOURCE-OFFER.md"):
        if not (repo_root / required_file).is_file():
            missing.append(f"Missing required root file: {repo_root / required_file}")

    for required_dir in ("src/wubaiji", "resources/icons", "assets/tutorial"):
        if not (repo_root / required_dir).is_dir():
            missing.append(f"Missing required directory: {repo_root / required_dir}")

    return PrerequisiteReport(
        python_exe=str(py),
        pyinstaller_available=pyinstaller_available,
        wubaiji_core_paths=tuple(str(p) for p in core_pyds),
        engine3d_dll=str(engine3d_dll),
        spec_path=str(spec_path),
        missing=tuple(missing),
    )


def _match_banned_bundle_path(rel_posix: str) -> str | None:
    lowered = rel_posix.casefold()
    parts = lowered.split("/")
    filename = parts[-1]

    if filename in BANNED_EXACT_NAMES:
        return f"banned binary/resource: {rel_posix}"
    if filename.endswith(BANNED_FILE_SUFFIXES):
        return f"banned file suffix ({Path(filename).suffix}): {rel_posix}"
    if ".bak" in filename:
        return f"backup artifact leaked into bundle: {rel_posix}"
    if "smoke-evidence" in lowered:
        return f"smoke-evidence artifact leaked into bundle: {rel_posix}"
    for part in parts:
        for prefix in BANNED_BUNDLE_PREFIXES:
            if prefix == "cython":
                if part == "cython" or part.startswith(("cython-", "cython.")):
                    return f"banned component prefix '{prefix}': {rel_posix}"
            elif part.startswith(prefix):
                return f"banned component prefix '{prefix}': {rel_posix}"
    return None


def run_bundle_hygiene_gate(
    bundle_dir: Path,
    *,
    max_path_chars: int = MAX_PATH_SAFE_CHARS,
    size_budget_mb: float = DEFAULT_SIZE_BUDGET_MB,
    require_core_files: bool = True,
    enforce_size_budget: bool = False,
) -> BundleHygieneReport:
    """Audit a frozen `--onedir` bundle for GPL leaks, bloat, `.bak*`, `.pdb`, and `MAX_PATH` safety."""
    bundle_dir = Path(bundle_dir).resolve()
    if not bundle_dir.is_dir():
        raise FileNotFoundError(f"Frozen bundle directory not found: {bundle_dir}")

    violations: list[str] = []
    total_bytes = 0
    file_count = 0
    max_rel_len = 0
    max_rel_path = ""
    bucket_bytes: dict[str, int] = {}

    for item in sorted(bundle_dir.rglob("*")):
        if not item.is_file():
            continue
        file_count += 1
        size = item.stat().st_size
        total_bytes += size
        rel_posix = item.relative_to(bundle_dir).as_posix()

        rel_len = len(rel_posix)
        if rel_len > max_rel_len:
            max_rel_len = rel_len
            max_rel_path = rel_posix
        if rel_len > max_path_chars:
            violations.append(f"path exceeds {max_path_chars} chars ({rel_len}): {rel_posix}")

        banned_reason = _match_banned_bundle_path(rel_posix)
        if banned_reason is not None:
            violations.append(banned_reason)

        parts = rel_posix.split("/")
        bucket = f"_internal/{parts[1]}" if parts[0] == "_internal" and len(parts) >= 2 else parts[0]
        bucket_bytes[bucket] = bucket_bytes.get(bucket, 0) + size

    if require_core_files:
        for required in REQUIRED_BUNDLE_REL_PATHS:
            if not (bundle_dir / required).is_file():
                violations.append(f"missing required frozen artifact: {required}")
        core_pyds = list((bundle_dir / "_internal" / "_wubaiji_core").glob("*.pyd"))
        if not core_pyds:
            violations.append("missing compiled _wubaiji_core/*.pyd inside _internal")

    total_mb = round(total_bytes / (1024 * 1024), 2)
    within_budget = total_mb <= size_budget_mb
    if enforce_size_budget and not within_budget:
        violations.append(f"unpacked size {total_mb:.2f} MB exceeds budget {size_budget_mb:.2f} MB")

    top_breakdown = {
        k: round(v / (1024 * 1024), 2) for k, v in sorted(bucket_bytes.items(), key=lambda kv: kv[1], reverse=True)[:15]
    }

    report = BundleHygieneReport(
        bundle_dir=str(bundle_dir),
        file_count=file_count,
        total_bytes=total_bytes,
        total_mb=total_mb,
        size_budget_mb=size_budget_mb,
        within_size_budget=within_budget,
        max_relative_path_chars=max_rel_len,
        max_relative_path=max_rel_path,
        top_breakdown_mb=top_breakdown,
        violations=tuple(violations),
    )
    if violations:
        formatted = "\n  - ".join(violations[:25])
        raise BundleHygieneError(f"Bundle Hygiene Gate failed ({len(violations)} violations):\n  - {formatted}")
    return report


def archive_pdb_symbols(
    *,
    symbols_root: Path,
    version: str,
    repo_root: Path = REPO_ROOT,
    extra_pdb_paths: Sequence[Path] = (),
) -> dict[str, str]:
    """Copy native `.pdb` symbol files into `dist/symbols/<version>/` (excluded from client bundle)."""
    dest_dir = Path(symbols_root).resolve() / version
    dest_dir.mkdir(parents=True, exist_ok=True)

    candidates: list[Path] = [
        repo_root / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.pdb",
        repo_root / "crates" / "wubaiji_core" / "python" / "_wubaiji_core" / "_wubaiji_core.pdb",
    ]
    spec = importlib.util.find_spec("_wubaiji_core")
    if spec is not None and spec.origin:
        candidates.extend(sorted(Path(spec.origin).resolve().parent.glob("*.pdb")))
    candidates.extend(extra_pdb_paths)

    archived: dict[str, str] = {}
    seen_names: set[str] = set()
    for src in candidates:
        if not src.is_file() or src.name in seen_names:
            continue
        seen_names.add(src.name)
        dst = dest_dir / src.name
        shutil.copy2(src, dst)
        archived[src.name] = _sha256_file(dst)

    manifest_path = dest_dir / "symbols-manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": version,
                "created_at": datetime.now(UTC).isoformat(),
                "symbols": archived,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return archived


def locate_signtool() -> Path | None:
    """Locate Windows SDK `signtool.exe` cleanly from PATH or Windows Kits 10."""
    which = shutil.which("signtool.exe")
    if which:
        return Path(which)
    kits_root = Path(r"C:\Program Files (x86)\Windows Kits\10\bin")
    if kits_root.is_dir():
        candidates = sorted(kits_root.glob("*/x64/signtool.exe"), reverse=True)
        if candidates:
            return candidates[0]
    return None


def sign_pe_artifact(
    target: Path,
    *,
    thumbprint: str | None = None,
    timestamp_url: str = DEFAULT_TIMESTAMP_URL,
) -> dict[str, str]:
    """Authenticode-sign a Windows PE binary and verify via `signtool verify /pa`."""
    target = Path(target).resolve(strict=True)
    if not thumbprint:
        return {
            "path": str(target),
            "signature": "unsigned",
            "authenticode_status": "BLOCKED_EXTERNAL_CERT",
        }
    signtool = locate_signtool()
    if signtool is None:
        raise FileNotFoundError("Authenticode signing requested but signtool.exe was not found")

    env = dict(os.environ, PYTHONUTF8="1")
    thumb = thumbprint.strip()
    subprocess.run(
        [
            str(signtool),
            "sign",
            "/fd",
            "SHA256",
            "/sha1",
            thumb,
            "/tr",
            timestamp_url,
            "/td",
            "SHA256",
            str(target),
        ],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [str(signtool), "verify", "/pa", str(target)],
        check=True,
        env=env,
        capture_output=True,
        text=True,
    )
    return {
        "path": str(target),
        "signature": "authenticode",
        "authenticode_status": "SIGNED",
        "thumbprint": thumb,
        "timestamp_url": timestamp_url,
        "signtool": str(signtool),
    }


def sign_release_binaries(
    bundle_dir: Path,
    *,
    thumbprint: str | None = None,
    timestamp_url: str = DEFAULT_TIMESTAMP_URL,
) -> dict[str, object]:
    """Sign the primary executable and first-party native binaries when `thumbprint` is given."""
    targets: list[Path] = [bundle_dir / APP_EXE_NAME]
    engine_dll = bundle_dir / "_internal" / "wubaiji_engine3d.dll"
    if engine_dll.is_file():
        targets.append(engine_dll)
    core_dir = bundle_dir / "_internal" / "_wubaiji_core"
    if core_dir.is_dir():
        targets.extend(sorted(core_dir.glob("*.pyd")))

    results = [sign_pe_artifact(p, thumbprint=thumbprint, timestamp_url=timestamp_url) for p in targets if p.is_file()]
    signed = bool(thumbprint)
    return {
        "signature": "authenticode" if signed else "unsigned",
        "authenticode_status": "SIGNED" if signed else "BLOCKED_EXTERNAL_CERT",
        "artifacts": results,
    }


def locate_vpk(explicit_path: Path | None = None, *, repo_root: Path = REPO_ROOT) -> list[str] | None:
    """Locate Velopack `vpk` CLI without hardcoding `%TEMP%` paths."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(explicit_path)
    env_vpk = os.environ.get("WUBAIJI_VPK_PATH", "").strip()
    if env_vpk:
        candidates.append(Path(env_vpk))

    for candidate in candidates:
        if candidate.is_file():
            if candidate.suffix.lower() == ".dll":
                return ["dotnet", str(candidate)]
            return [str(candidate)]

    for exe_name in ("vpk", "vpk.exe"):
        found = shutil.which(exe_name)
        if found:
            return [found]

    for probe in (
        Path.home() / ".dotnet" / "tools" / "vpk.exe",
        Path.home() / ".dotnet" / "tools" / "vpk",
        repo_root / ".tools" / "vpk" / "vpk.exe",
        repo_root / ".tools" / "vpk" / "vpk.dll",
    ):
        if probe.is_file():
            if probe.suffix.lower() == ".dll":
                return ["dotnet", str(probe)]
            return [str(probe)]
    return None


def verify_velopack_outputs(
    updates_dir: Path,
    *,
    pack_id: str,
    version: str,
    max_delta_ratio: float = VELOPACK_DELTA_MAX_RATIO,
) -> dict[str, object]:
    """Verify Velopack Setup/Portable/full.nupkg and enforce `<10%` delta size gate."""
    full_pkg = updates_dir / f"{pack_id}-{version}-full.nupkg"
    setup_exe = updates_dir / f"{pack_id}-win-Setup.exe"
    portable_zip = updates_dir / f"{pack_id}-win-Portable.zip"
    delta_pkg = updates_dir / f"{pack_id}-{version}-delta.nupkg"

    for required in (full_pkg, setup_exe, portable_zip):
        if not required.is_file():
            raise FileNotFoundError(f"Expected Velopack output missing: {required}")

    full_bytes = full_pkg.stat().st_size
    delta_ratio: float | None = None
    delta_bytes: int | None = None
    if delta_pkg.is_file():
        delta_bytes = delta_pkg.stat().st_size
        delta_ratio = delta_bytes / full_bytes if full_bytes > 0 else 1.0
        if delta_ratio >= max_delta_ratio:
            raise RuntimeError(
                f"Velopack delta {delta_pkg.name} ({delta_bytes} B) is {delta_ratio:.2%} of full "
                f"({full_bytes} B), exceeding <{max_delta_ratio:.0%} gate"
            )

    return {
        "pack_id": pack_id,
        "version": version,
        "full_nupkg": str(full_pkg),
        "full_bytes": full_bytes,
        "setup_exe": str(setup_exe),
        "portable_zip": str(portable_zip),
        "delta_nupkg": str(delta_pkg) if delta_pkg.is_file() else None,
        "delta_bytes": delta_bytes,
        "delta_ratio": round(delta_ratio, 4) if delta_ratio is not None else None,
    }


def run_velopack_pack(
    bundle_dir: Path,
    updates_dir: Path,
    *,
    version: str,
    pack_id: str = DEFAULT_PACK_ID,
    pack_title: str = DEFAULT_PACK_TITLE,
    vpk_path: Path | None = None,
    icon_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, object]:
    """Invoke `vpk pack` to produce `Setup.exe`, `Portable.zip`, `.nupkg`, and delta."""
    cmd_prefix = locate_vpk(vpk_path, repo_root=repo_root)
    if cmd_prefix is None:
        raise FileNotFoundError("Velopack CLI (`vpk`) not found on PATH, ~/.dotnet/tools, or WUBAIJI_VPK_PATH")
    updates_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        *cmd_prefix,
        "pack",
        "--packId",
        pack_id,
        "--packVersion",
        version,
        "--packDir",
        str(bundle_dir),
        "--mainExe",
        APP_EXE_NAME,
        "--outputDir",
        str(updates_dir),
        "--packTitle",
        pack_title,
    ]
    resolved_icon = icon_path if icon_path is not None else (repo_root / "resources" / "icons" / "app.ico")
    if resolved_icon.is_file():
        cmd.extend(["--icon", str(resolved_icon)])

    subprocess.run(cmd, check=True, env=dict(os.environ, PYTHONUTF8="1"))
    return verify_velopack_outputs(updates_dir, pack_id=pack_id, version=version)


def run_pyinstaller_freeze(
    *,
    python_exe: Path,
    spec_path: Path,
    dist_dir: Path,
    work_dir: Path,
    include_xess3: bool = True,
    include_fsr3: bool = True,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Invoke PyInstaller deterministically on `packaging/wubaiji_ultra.spec`."""
    dist_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        PYTHONUTF8="1",
        PYTHONHASHSEED="0",
        WUBAIJI_BUNDLE_XESS3="1" if include_xess3 else "0",
        WUBAIJI_BUNDLE_FSR3="1" if include_fsr3 else "0",
    )
    cmd = [
        str(python_exe),
        "-m",
        "PyInstaller",
        "--clean",
        "--noconfirm",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        str(spec_path),
    ]
    subprocess.run(cmd, cwd=repo_root, env=env, check=True)
    bundle_dir = dist_dir / APP_NAME
    exe_path = bundle_dir / APP_EXE_NAME
    if not exe_path.is_file():
        raise RuntimeError(f"PyInstaller completed without producing {exe_path}")
    return bundle_dir


def default_release_dir(version: str, *, dist_root: Path = DEFAULT_DIST_ROOT) -> Path:
    """Return canonical plain directory release root `dist/雾白纪ULTRA_vX_Y_Z_plain`."""
    return dist_root / f"{APP_NAME}_v{version.replace('.', '_')}_plain"


def build_release(
    *,
    repo_root: Path = REPO_ROOT,
    spec_path: Path = DEFAULT_SPEC_PATH,
    dist_dir: Path | None = None,
    symbols_dir: Path = DEFAULT_SYMBOLS_DIR,
    work_dir: Path = DEFAULT_WORK_DIR,
    include_xess3: bool = True,
    include_fsr3: bool = True,
    size_budget_mb: float = DEFAULT_SIZE_BUDGET_MB,
    enforce_size_budget: bool = False,
    sign_thumbprint: str | None = None,
    timestamp_url: str = DEFAULT_TIMESTAMP_URL,
    run_velopack: bool = False,
    pack_id: str = DEFAULT_PACK_ID,
    vpk_path: Path | None = None,
) -> dict[str, object]:
    """Execute the complete deterministic Windows release build pipeline."""
    from tools.release.generate_sbom import write_sbom

    version = _read_project_version(repo_root)
    resolved_dist_dir = dist_dir if dist_dir is not None else default_release_dir(version, dist_root=repo_root / "dist")
    prereqs = check_build_prerequisites(repo_root=repo_root, spec_path=spec_path, require_pyinstaller=True)
    if not prereqs.ok:
        raise RuntimeError("Build prerequisites failed:\n  - " + "\n  - ".join(prereqs.missing))

    bundle_dir = run_pyinstaller_freeze(
        python_exe=Path(prereqs.python_exe),
        spec_path=spec_path,
        dist_dir=resolved_dist_dir,
        work_dir=work_dir,
        include_xess3=include_xess3,
        include_fsr3=include_fsr3,
        repo_root=repo_root,
    )

    hygiene = run_bundle_hygiene_gate(
        bundle_dir,
        size_budget_mb=size_budget_mb,
        enforce_size_budget=enforce_size_budget,
    )

    symbols_archived = archive_pdb_symbols(symbols_root=symbols_dir, version=version, repo_root=repo_root)

    signing_report = sign_release_binaries(
        bundle_dir,
        thumbprint=sign_thumbprint,
        timestamp_url=timestamp_url,
    )

    internal_dir = bundle_dir / "_internal"
    sbom_bundle_path = internal_dir / "sbom.cdx.json"
    sbom_dist_path = resolved_dist_dir / "sbom.cdx.json"
    sbom_payload = write_sbom(
        sbom_bundle_path,
        internal_dir=internal_dir,
        repo_root=repo_root,
        signature=str(signing_report["signature"]),
    )
    shutil.copy2(sbom_bundle_path, sbom_dist_path)

    velopack_report: dict[str, object] | None = None
    if run_velopack:
        updates_dir = resolved_dist_dir / "updates"
        velopack_report = run_velopack_pack(
            bundle_dir,
            updates_dir,
            version=version,
            pack_id=pack_id,
            vpk_path=vpk_path,
            repo_root=repo_root,
        )
        setup_exe = Path(str(velopack_report["setup_exe"]))
        if sign_thumbprint and setup_exe.is_file():
            sign_pe_artifact(setup_exe, thumbprint=sign_thumbprint, timestamp_url=timestamp_url)

    sbom_components = sbom_payload.get("components", [])
    component_count = len(sbom_components) if isinstance(sbom_components, list) else 0
    result: dict[str, object] = {
        "schema": "wubaiji-release-build-v3",
        "product": APP_NAME,
        "version": version,
        "built_at": datetime.now(UTC).isoformat(),
        "dist_dir": str(resolved_dist_dir),
        "bundle_dir": str(bundle_dir),
        "hygiene": asdict(hygiene),
        "symbols_archived": symbols_archived,
        "signing": signing_report,
        "sbom": {
            "bundle_path": str(sbom_bundle_path),
            "dist_path": str(sbom_dist_path),
            "component_count": component_count,
        },
        "velopack": velopack_report,
    }
    (resolved_dist_dir / "build-result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return result


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Verify prerequisites only without freezing")
    parser.add_argument("--hygiene-only", type=Path, default=None, help="Run Bundle Hygiene Gate on an existing dir")
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=None,
        help="Output release directory (defaults to dist/雾白纪ULTRA_v<version>_plain)",
    )
    parser.add_argument("--symbols-dir", type=Path, default=DEFAULT_SYMBOLS_DIR, help="Separate PDB archive root")
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR, help="PyInstaller scratch work directory")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH, help="PyInstaller spec path")
    parser.add_argument("--without-xess3", action="store_true", help="Exclude optional Intel XeSS3 DLLs")
    parser.add_argument("--without-fsr3", action="store_true", help="Exclude optional AMD FSR3 DLLs")
    parser.add_argument("--size-budget-mb", type=float, default=DEFAULT_SIZE_BUDGET_MB, help="Unpacked size budget MB")
    parser.add_argument("--enforce-size-budget", action="store_true", help="Fail if unpacked size exceeds budget")
    parser.add_argument("--sign-thumbprint", type=str, default=None, help="SHA1 thumbprint for signtool.exe")
    parser.add_argument("--timestamp-url", type=str, default=DEFAULT_TIMESTAMP_URL, help="RFC3161 timestamp server URL")
    parser.add_argument("--velopack", action="store_true", help="Assemble Velopack Setup/Portable/nupkg outputs")
    parser.add_argument("--pack-id", type=str, default=DEFAULT_PACK_ID, help="Velopack PackageId")
    parser.add_argument("--vpk-path", type=Path, default=None, help="Optional explicit path to vpk.exe or vpk.dll")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)

    if args.hygiene_only is not None:
        report = run_bundle_hygiene_gate(
            args.hygiene_only,
            size_budget_mb=args.size_budget_mb,
            enforce_size_budget=args.enforce_size_budget,
        )
        sys.stdout.write(json.dumps(asdict(report), indent=2, ensure_ascii=False) + "\n")
        return 0

    if args.check_only:
        prereqs = check_build_prerequisites(spec_path=args.spec, require_pyinstaller=False)
        sys.stdout.write(json.dumps(asdict(prereqs), indent=2, ensure_ascii=False) + "\n")
        return 0 if prereqs.ok else 1

    result = build_release(
        spec_path=args.spec,
        dist_dir=args.dist_dir,
        symbols_dir=args.symbols_dir,
        work_dir=args.work_dir,
        include_xess3=not args.without_xess3,
        include_fsr3=not args.without_fsr3,
        size_budget_mb=args.size_budget_mb,
        enforce_size_budget=args.enforce_size_budget,
        sign_thumbprint=args.sign_thumbprint,
        timestamp_url=args.timestamp_url,
        run_velopack=args.velopack,
        pack_id=args.pack_id,
        vpk_path=args.vpk_path,
    )
    sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
