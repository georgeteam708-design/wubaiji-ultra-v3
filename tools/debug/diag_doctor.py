"""Unified Commercial Environment & Runtime Diagnostics Doctor (`python -m tools.debug.diag_doctor`).

Replaces hundreds of ad-hoc `_probe_*` / `diagnose_*` scripts with one deterministic,
machine-readable diagnostic command checking Python, Rust `_wubaiji_core` ABI, C++20
`wubaiji_engine3d.dll` ABI v3, locked light brand icons, assets, Qt6/QtAds, WGPU, audio/WASAPI,
Art-Net UDP loopback bind, and git hygiene.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib
import importlib.util
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from tools.quality.ast_redundancy import REPO_ROOT
from tools.quality.visual_metrics import check_brand_icon_assets

DEFAULT_ENGINE3D_DLL: Final[Path] = (
    REPO_ROOT / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.dll"
)
EXPECTED_ENGINE3D_ABI_VERSION: Final[int] = 3


@dataclass(frozen=True, slots=True)
class DiagnosticCheck:
    """Single environment or runtime capability check outcome."""

    check_id: str
    status: str  # "ok" | "warn" | "fail"
    summary: str
    details: dict[str, Any]


def _check_python_env() -> DiagnosticCheck:
    ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    ok = sys.version_info >= (3, 13)
    return DiagnosticCheck(
        check_id="python_runtime",
        status="ok" if ok else "fail",
        summary=f"Python {ver} ({platform.machine()})",
        details={"executable": sys.executable, "version": ver, "platform": sys.platform},
    )


def _check_rust_core() -> DiagnosticCheck:
    try:
        mod = importlib.import_module("_wubaiji_core")
        ver_fn = getattr(mod, "core_version", None)
        version = str(ver_fn()) if callable(ver_fn) else "unknown"
        origin = str(getattr(mod, "__file__", ""))
        return DiagnosticCheck(
            check_id="rust_wubaiji_core",
            status="ok",
            summary=f"_wubaiji_core loaded (version={version})",
            details={"version": version, "origin": origin},
        )
    except Exception as exc:  # noqa: BLE001
        return DiagnosticCheck(
            check_id="rust_wubaiji_core",
            status="warn",
            summary=f"_wubaiji_core unavailable ({type(exc).__name__}: {exc})",
            details={"hint": "Build via `maturin develop --manifest-path crates/wubaiji_core/Cargo.toml --release`"},
        )


def _check_cpp_engine3d_dll(dll_path: Path = DEFAULT_ENGINE3D_DLL) -> DiagnosticCheck:
    if not dll_path.is_file():
        return DiagnosticCheck(
            check_id="cpp_engine3d_abi",
            status="warn",
            summary=f"wubaiji_engine3d.dll not found at {dll_path.relative_to(REPO_ROOT).as_posix()}",
            details={"path": str(dll_path)},
        )
    if sys.platform != "win32":
        return DiagnosticCheck(
            check_id="cpp_engine3d_abi",
            status="warn",
            summary="Skipping Win32 DLL symbol probe on non-Windows host",
            details={"path": str(dll_path)},
        )
    try:
        lib = ctypes.WinDLL(str(dll_path))
        abi_fn = getattr(lib, "wubaiji_dx12_abi_version", None)
        if abi_fn is not None:
            abi_fn.restype = ctypes.c_uint32
            abi_ver = int(abi_fn())
            ok = abi_ver == EXPECTED_ENGINE3D_ABI_VERSION
            return DiagnosticCheck(
                check_id="cpp_engine3d_abi",
                status="ok" if ok else "fail",
                summary=f"wubaiji_engine3d.dll loaded (ABI v{abi_ver}, expected v{EXPECTED_ENGINE3D_ABI_VERSION})",
                details={"path": str(dll_path), "abi_version": abi_ver},
            )
        has_query = getattr(lib, "wubaiji_dx12_query_fb", None) is not None
        return DiagnosticCheck(
            check_id="cpp_engine3d_abi",
            status="ok" if has_query else "warn",
            summary=f"wubaiji_engine3d.dll loaded (query_fb={'present' if has_query else 'missing'})",
            details={"path": str(dll_path), "has_query_fb": has_query},
        )
    except OSError as exc:
        return DiagnosticCheck(
            check_id="cpp_engine3d_abi",
            status="fail",
            summary=f"Failed loading wubaiji_engine3d.dll: {exc}",
            details={"path": str(dll_path)},
        )


def _check_brand_icons(repo_root: Path) -> DiagnosticCheck:
    gate = check_brand_icon_assets(repo_root=repo_root)
    return DiagnosticCheck(
        check_id="brand_icon_sha256",
        status="ok" if gate.passed else "fail",
        summary=gate.summary,
        details=gate.metrics,
    )


def _check_required_assets(repo_root: Path) -> DiagnosticCheck:
    required = (
        "resources/icons/manifest.json",
        "resources/engine3d/verified_visual_registry.json",
        "assets/brand/fonts/ChillRoundGothic_Medium.otf",
        "assets/brand/fonts/ChillRoundGothic_Bold.otf",
        "assets/brand/fonts/ChillRoundGothic-LICENSE.txt",
        "assets/brand/fonts/SourceHanSansSC-Bold.otf",
        "assets/brand/fonts/SourceHanSans-LICENSE.txt",
        "LICENSES.md",
        "LGPL-CORRESPONDING-SOURCE-OFFER.md",
    )
    missing = [rel for rel in required if not (repo_root / rel).is_file()]
    return DiagnosticCheck(
        check_id="runtime_assets",
        status="ok" if not missing else "fail",
        summary=(
            f"All {len(required)} core runtime & licensing assets verified"
            if not missing
            else f"Missing {len(missing)} asset(s): {', '.join(missing)}"
        ),
        details={"checked": list(required), "missing": missing},
    )


def _check_qt_stack() -> DiagnosticCheck:
    qt_ver = ""
    qtads_present = importlib.util.find_spec("PySide6QtAds") is not None
    try:
        pyside = importlib.import_module("PySide6")
        qt_ver = str(getattr(pyside, "__version__", "unknown"))
    except Exception as exc:  # noqa: BLE001
        return DiagnosticCheck(
            check_id="qt6_stack",
            status="fail",
            summary=f"PySide6 import failed: {exc}",
            details={"qtads_present": qtads_present},
        )
    status = "ok" if (qtads_present or sys.platform != "win32") else "warn"
    return DiagnosticCheck(
        check_id="qt6_stack",
        status=status,
        summary=f"PySide6 {qt_ver} | PySide6-QtAds={'present' if qtads_present else 'missing'}",
        details={
            "pyside6_version": qt_ver,
            "qtads_present": qtads_present,
            "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM", "<unset>"),
        },
    )


def _qt_font_details(repo_root: Path, settings: Any, *, start_qt: bool) -> dict[str, Any]:
    """Inspect an existing GUI without mutating it. Only the dedicated Windows CLI can bootstrap Qt."""
    can_start = start_qt and sys.platform == "win32" and threading.current_thread() is threading.main_thread()
    if not can_start and sys.modules.get("PySide6.QtGui") is None:
        return {}

    from PySide6.QtGui import QFontInfo, QGuiApplication

    from wubaiji.ui.theme import fonts

    app = QGuiApplication.instance()
    if app is None and can_start:
        app = QGuiApplication(["diag_doctor", "-platform", "windows"])
        fonts.install_brand_fonts(app, settings=settings, repo_root=repo_root)
    if not isinstance(app, QGuiApplication) or not app.thread().isCurrentThread():
        return {}

    installed = fonts.current_brand_face(app)
    font = app.font()
    info = QFontInfo(font)
    family, style = info.family(), info.styleName()
    matched = fonts.is_brand_face(family, style)
    sample = "雾白纪设备库"
    runs = [
        {"family": name, "style": face, "missing": missing, "is_brand": fonts.is_brand_face(name, face)}
        for name, face, missing in fonts.font_glyph_runs(font, sample)
    ]
    reason = None
    if not runs or any(run["missing"] for run in runs):
        reason = "missing_glyphs"
    elif not matched:
        if installed is None:
            reason = "brand_install_not_observed"
        elif installed.is_brand or (installed.family, installed.style) != (family, style):
            reason = "resolved_face_mismatch"
        else:
            reason = "no_verified_brand_face" if installed.bundled else "no_verified_brand_or_bundled_face"
    elif not all(run["is_brand"] for run in runs):
        reason = "glyph_fallback"
    return {
        "family": family,
        "style": style,
        "weight": int(info.weight()),
        "primary_is_brand": matched,
        "is_brand": reason is None,
        "bundled": installed.bundled if installed else None,
        "sample": sample,
        "glyph_runs": runs,
        "fallback_reason": reason,
    }


def check_brand_fonts(*, repo_root: Path = REPO_ROOT, settings: Any = None, start_qt: bool = False) -> DiagnosticCheck:
    """Report local candidates separately from actual Qt faces. Never expose private font paths."""
    from wubaiji.infrastructure.config.settings import AppSettingsStore
    from wubaiji.ui.theme.fonts import discover_brand_font_paths

    details: dict[str, Any] = {"qt_checked": False}
    try:
        if settings is None:
            settings = AppSettingsStore()
        paths = discover_brand_font_paths(settings=settings, repo_root=repo_root)
        present = sum(p.is_file() for p in paths)
        details.update(candidate_count=len(paths), candidate_files=present)
        qt = _qt_font_details(repo_root, settings, start_qt=start_qt)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError) as exc:
        details["error"] = type(exc).__name__
        return DiagnosticCheck("brand_fonts", "warn", f"Font probe unavailable ({type(exc).__name__})", details)
    summary = f"{present}/{len(paths)} candidate files present"
    if not qt:
        return DiagnosticCheck("brand_fonts", "warn" if start_qt else "ok", f"{summary} | Qt not checked", details)
    details.update(qt, qt_checked=True)
    glyphs = ", ".join(dict.fromkeys(run["family"] for run in qt["glyph_runs"]))
    summary += f" | {qt['family']} {qt['style']} | {qt['sample']}={glyphs} | {qt['fallback_reason'] or 'brand match'}"
    status = "warn" if qt["fallback_reason"] in {"missing_glyphs", "resolved_face_mismatch", "glyph_fallback"} else "ok"
    return DiagnosticCheck("brand_fonts", status, summary, details)


def _check_wgpu_stack() -> DiagnosticCheck:
    if importlib.util.find_spec("wgpu") is None:
        return DiagnosticCheck(
            check_id="wgpu_backend",
            status="warn",
            summary="wgpu package not installed",
            details={},
        )
    try:
        wgpu = importlib.import_module("wgpu")
        ver = str(getattr(wgpu, "__version__", "unknown"))
        return DiagnosticCheck(
            check_id="wgpu_backend",
            status="ok",
            summary=f"wgpu {ver} importable",
            details={"version": ver},
        )
    except Exception as exc:  # noqa: BLE001
        return DiagnosticCheck(
            check_id="wgpu_backend",
            status="warn",
            summary=f"wgpu import warning: {exc}",
            details={},
        )


def _check_audio_media_stack() -> DiagnosticCheck:
    found: dict[str, bool] = {}
    for mod in ("soundfile", "soxr", "av", "scipy", "numpy"):
        found[mod] = importlib.util.find_spec(mod) is not None
    missing = [k for k, ok in found.items() if not ok]
    return DiagnosticCheck(
        check_id="audio_media_stack",
        status="ok" if not missing else "fail",
        summary=(
            "soundfile + soxr + PyAV + scipy + numpy ready"
            if not missing
            else f"Missing audio/media packages: {', '.join(missing)}"
        ),
        details=found,
    )


def _check_artnet_loopback() -> DiagnosticCheck:
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.25)
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
        probe_payload = b"Art-Net\x00\x00\x50\x00\x0e"
        sock.sendto(probe_payload, ("127.0.0.1", port))
        data, _ = sock.recvfrom(64)
        ok = data == probe_payload
        return DiagnosticCheck(
            check_id="artnet_udp_loopback",
            status="ok" if ok else "fail",
            summary=f"UDP loopback roundtrip OK on 127.0.0.1:{port} ({len(data)}B)",
            details={"port": port, "bytes_echoed": len(data)},
        )
    except OSError as exc:
        return DiagnosticCheck(
            check_id="artnet_udp_loopback",
            status="fail",
            summary=f"UDP loopback probe failed: {exc}",
            details={},
        )
    finally:
        if sock is not None:
            sock.close()


def _check_git_hygiene(repo_root: Path) -> DiagnosticCheck:
    stray_local = [
        p.relative_to(repo_root).as_posix()
        for p in repo_root.iterdir()
        if any(tok in p.name for tok in ("_probe_", "diagnose_", ".bak", "smoke-evidence"))
    ]
    git_bin = shutil.which("git")
    git_dir = repo_root / ".git"
    if not git_dir.exists() or git_bin is None:
        reason = "git executable not on PATH" if git_bin is None else "No .git directory found"
        status = "fail" if stray_local else "warn"
        return DiagnosticCheck(
            check_id="git_hygiene",
            status=status,
            summary=(
                f"{len(stray_local)} stray probe/backup file(s) at repo root"
                if stray_local
                else f"{reason}; root hygiene clean (0 stray probes/backups)"
            ),
            details={"repo_root": str(repo_root), "git_available": git_bin is not None, "stray_probes": stray_local},
        )
    proc = subprocess.run(
        [git_bin, "status", "--porcelain"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return DiagnosticCheck(
            check_id="git_hygiene",
            status="warn",
            summary=f"git status failed (rc={proc.returncode})",
            details={"stderr": proc.stderr.strip()},
        )
    changed = [line for line in proc.stdout.splitlines() if line.strip()]
    stray_probes = [
        line for line in changed if any(tok in line for tok in ("_probe_", "diagnose_", ".bak", "smoke-evidence"))
    ]
    status = "fail" if (stray_probes or stray_local) else ("warn" if changed else "ok")
    return DiagnosticCheck(
        check_id="git_hygiene",
        status=status,
        summary=(
            f"Clean working tree ({len(changed)} modified/untracked)"
            if not (stray_probes or stray_local)
            else f"{len(stray_probes) + len(stray_local)} forbidden stray probe/backup file(s) detected"
        ),
        details={"changed_count": len(changed), "stray_probes": stray_probes + stray_local},
    )


def run_diagnostics(*, repo_root: Path = REPO_ROOT) -> list[DiagnosticCheck]:
    """Execute the complete suite of commercial environment & runtime checks."""
    return [
        _check_python_env(),
        _check_rust_core(),
        _check_cpp_engine3d_dll(
            repo_root / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.dll"
        ),
        _check_brand_icons(repo_root),
        _check_required_assets(repo_root),
        _check_qt_stack(),
        check_brand_fonts(repo_root=repo_root),
        _check_wgpu_stack(),
        _check_audio_media_stack(),
        _check_artnet_loopback(),
        _check_git_hygiene(repo_root),
    ]


def render_diagnostics_report(checks: Sequence[DiagnosticCheck]) -> str:
    lines = [
        "========================================================================================",
        " Wubaiji ULTRA v3 — Runtime & Environment Diagnostics Doctor",
        "========================================================================================",
        f"{'STATUS':<8} {'CHECK ID':<24} {'SUMMARY'}",
        "----------------------------------------------------------------------------------------",
    ]
    for chk in checks:
        lines.append(f"{chk.status.upper():<8} {chk.check_id:<24} {chk.summary}")
    fails = sum(1 for c in checks if c.status == "fail")
    warns = sum(1 for c in checks if c.status == "warn")
    oks = sum(1 for c in checks if c.status == "ok")
    lines.append("----------------------------------------------------------------------------------------")
    lines.append(f"SUMMARY: {oks} ok | {warns} warn | {fails} fail")
    lines.append("========================================================================================")
    return "\n".join(lines) + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.debug.diag_doctor",
        description="Run unified commercial environment & runtime diagnostics for Wubaiji ULTRA v3.",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report to stdout")
    parser.add_argument(
        "--brand-fonts", action="store_true", help="Only check brand fonts, using a windowless Qt probe on Windows"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    checks = [check_brand_fonts(start_qt=True)] if args.brand_fonts else run_diagnostics(repo_root=REPO_ROOT)
    failed = any(c.status == "fail" for c in checks)

    if args.json:
        payload = {
            "schema": "wubaiji-diag-doctor-v1",
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "overall_ok": not failed,
            "checks": [asdict(c) for c in checks],
        }
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_diagnostics_report(checks))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
