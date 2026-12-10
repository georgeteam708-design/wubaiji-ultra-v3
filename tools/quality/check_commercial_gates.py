"""Unified Commercial-Grade Software Engineering Governance CLI.

Usage:
    python -m tools.quality.check_commercial_gates --static
    python -m tools.quality.check_commercial_gates --static --fast
    python -m tools.quality.check_commercial_gates --rust
    python -m tools.quality.check_commercial_gates --gui
    python -m tools.quality.check_commercial_gates --release
    python -m tools.quality.check_commercial_gates --all

Outputs a commercial pass/fail table, prints actionable `[RULE] file:line -> fix` lines
for every violation, emits `reports/commercial_governance_scorecard.json`, and exits non-zero
on ANY failed gate.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tools.quality.ast_redundancy import (
    REPO_ROOT,
    SRC_ROOT,
    GateFinding,
    GateResult,
    format_actionable_findings,
    run_all_ast_gates,
)
from tools.quality.visual_metrics import (
    PairwiseVisualDelta,
    check_brand_icon_assets,
    compare_screenshots_against_v2_oracle,
    write_governance_scorecard,
)


def _venv_tool(repo_root: Path, name: str) -> str | None:
    win_cand = repo_root / ".venv" / "Scripts" / f"{name}.exe"
    if win_cand.is_file():
        return str(win_cand)
    posix_cand = repo_root / ".venv" / "bin" / name
    if posix_cand.is_file():
        return str(posix_cand)
    return shutil.which(name)


def _resolve_cargo_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    cargo_bin_dir = Path.home() / ".cargo" / "bin"
    for candidate in (cargo_bin_dir / f"{name}.exe", cargo_bin_dir / name):
        if candidate.is_file():
            return str(candidate)
    return None


def _resolve_git_bin_dir() -> Path | None:
    env_git_dir = os.environ.get("WUBAIJI_GIT_DIR", "").strip()
    if env_git_dir:
        cand = Path(env_git_dir)
        if (cand / "git.exe").is_file() or (cand / "git").is_file():
            return cand
        if cand.is_file():
            return cand.parent
    found = shutil.which("git")
    if found:
        return Path(found).parent
    for cand in (
        Path(r"C:\Program Files\Git\cmd\git.exe"),
        Path(r"C:\Program Files (x86)\Git\cmd\git.exe"),
    ):
        if cand.is_file():
            return cand.parent
    return None


def _build_rust_env_override(cargo_bin: str, git_dir: Path | None) -> dict[str, str]:
    existing_path = os.environ.get("PATH", "")
    parts = [p for p in existing_path.split(os.pathsep) if p]
    seen = {p.lower() if sys.platform == "win32" else p for p in parts}
    extra: list[str] = []
    for directory in (Path(cargo_bin).parent, git_dir):
        if directory is None:
            continue
        raw = str(directory)
        key = raw.lower() if sys.platform == "win32" else raw
        if key not in seen:
            extra.append(raw)
            seen.add(key)
    return {"PATH": os.pathsep.join([*extra, *parts])} if extra else {}


def _run_subprocess_gate(
    *,
    gate_id: str,
    title: str,
    category: str,
    cmd: list[str],
    cwd: Path,
    rule_id: str,
    fix_hint: str,
    env_override: dict[str, str] | None = None,
) -> GateResult:
    env = dict(os.environ, PYTHONUTF8="1")
    if env_override:
        env.update(env_override)
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    passed = proc.returncode == 0
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    findings: list[GateFinding] = []
    if not passed:
        tail = [line.strip() for line in combined.splitlines() if line.strip()][-6:]
        snippet = " | ".join(tail)[:360] if tail else f"exit code {proc.returncode}"
        findings.append(
            GateFinding(
                rule_id=rule_id,
                file_path=cwd.relative_to(REPO_ROOT).as_posix() if cwd != REPO_ROOT else ".",
                line=1,
                message=snippet,
                fix_hint=fix_hint,
            )
        )
    return GateResult(
        gate_id=gate_id,
        title=title,
        category=category,
        passed=passed,
        summary="PASS" if passed else f"FAILED (rc={proc.returncode})",
        findings=tuple(findings),
        metrics={"command": " ".join(cmd), "returncode": proc.returncode},
    )


def run_static_gates(
    *,
    repo_root: Path = REPO_ROOT,
    src_root: Path = SRC_ROOT,
    fast: bool = False,
) -> list[GateResult]:
    """Execute all static AST, SSOT, QSS/Hex, clone, isolation, LOC/C901, icon & DAG gates."""
    results: list[GateResult] = list(run_all_ast_gates(src_root=src_root, repo_root=repo_root))
    results.append(check_brand_icon_assets(repo_root=repo_root))

    if not fast:
        lint_imports = _venv_tool(repo_root, "lint-imports")
        if lint_imports:
            results.append(
                _run_subprocess_gate(
                    gate_id="import_linter_dag",
                    title="Import-Linter 5-Layer Clean Architecture & Panel Isolation DAG",
                    category="static",
                    cmd=[lint_imports],
                    cwd=repo_root,
                    rule_id="ARCH-DAG",
                    fix_hint="Fix illegal layer or cross-panel import reported by `lint-imports`.",
                )
            )
        deptry_bin = _venv_tool(repo_root, "deptry")
        if deptry_bin:
            results.append(
                _run_subprocess_gate(
                    gate_id="deptry_hygiene",
                    title="Deptry Runtime Dependency Hygiene Gate",
                    category="static",
                    cmd=[deptry_bin, "src"],
                    cwd=repo_root,
                    rule_id="DEPS-HYGIENE",
                    fix_hint="Remove unused/undeclared runtime imports or declare them cleanly in pyproject.toml.",
                )
            )
    return results


def run_rust_gates(*, repo_root: Path = REPO_ROOT) -> list[GateResult]:
    """Execute Cargo fmt, clippy (-D warnings), test, and cargo-deny license/advisory gates."""
    crates_dir = repo_root / "crates"
    cargo_bin = _resolve_cargo_tool("cargo")
    if not cargo_bin or not (crates_dir / "Cargo.toml").is_file():
        return [
            GateResult(
                gate_id="rust_toolchain",
                title="Rust Toolchain & Workspace Gate",
                category="rust",
                passed=False,
                summary="cargo executable or crates/Cargo.toml missing",
                findings=(
                    GateFinding(
                        rule_id="RUST-MISSING",
                        file_path="crates/Cargo.toml",
                        line=1,
                        message="Cargo toolchain or workspace manifest not found",
                        fix_hint="Install rustup/cargo and verify crates/Cargo.toml exists.",
                    ),
                ),
            )
        ]

    git_dir = _resolve_git_bin_dir()
    rust_env = _build_rust_env_override(cargo_bin, git_dir)

    results = [
        _run_subprocess_gate(
            gate_id="rust_fmt",
            title="Rust Formatting (`cargo fmt --check`)",
            category="rust",
            cmd=[cargo_bin, "fmt", "--all", "--", "--check"],
            cwd=crates_dir,
            rule_id="RUST-FMT",
            fix_hint="Run `cargo fmt --all` inside crates/.",
            env_override=rust_env,
        ),
        _run_subprocess_gate(
            gate_id="rust_clippy",
            title="Rust Clippy (`-D warnings`)",
            category="rust",
            cmd=[cargo_bin, "clippy", "--all-targets", "--all-features", "--", "-D", "warnings"],
            cwd=crates_dir,
            rule_id="RUST-CLIPPY",
            fix_hint="Resolve all Clippy warnings in crates/.",
            env_override=rust_env,
        ),
        _run_subprocess_gate(
            gate_id="rust_test",
            title="Rust Unit & Integration Tests (`cargo test`)",
            category="rust",
            cmd=[cargo_bin, "test", "--all-targets"],
            cwd=crates_dir,
            rule_id="RUST-TEST",
            fix_hint="Fix failing Rust test(s) in crates/.",
            env_override=rust_env,
        ),
    ]
    if _resolve_cargo_tool("cargo-deny"):
        advisory_cache = Path.home() / ".cargo" / "advisory-dbs"
        if git_dir is not None:
            deny_cmd = [cargo_bin, "deny", "check"]
        elif advisory_cache.is_dir():
            deny_cmd = [cargo_bin, "deny", "--offline", "check"]
        else:
            deny_cmd = [cargo_bin, "deny", "check", "bans", "licenses", "sources"]
        deny_res = _run_subprocess_gate(
            gate_id="rust_deny",
            title="Rust License & Advisory Gate (`cargo deny check`)",
            category="rust",
            cmd=deny_cmd,
            cwd=crates_dir,
            rule_id="RUST-DENY",
            fix_hint="Resolve license/advisory violation in crates/Cargo.toml or crates/deny.toml.",
            env_override=rust_env,
        )
        if not deny_res.passed and git_dir is not None and advisory_cache.is_dir():
            offline_res = _run_subprocess_gate(
                gate_id="rust_deny",
                title="Rust License & Advisory Gate (`cargo deny --offline check`)",
                category="rust",
                cmd=[cargo_bin, "deny", "--offline", "check"],
                cwd=crates_dir,
                rule_id="RUST-DENY",
                fix_hint="Resolve license/advisory violation in crates/Cargo.toml or crates/deny.toml.",
                env_override=rust_env,
            )
            if offline_res.passed:
                deny_res = offline_res
        results.append(deny_res)
    return results


def run_gui_gates(*, repo_root: Path = REPO_ROOT) -> list[GateResult]:
    """Execute real visible-window Windows visual governance pytest gates (`QT_QPA_PLATFORM=windows`)."""
    pytest_bin = _venv_tool(repo_root, "pytest")
    cmd = (
        [pytest_bin, "tests/e2e/test_commercial_governance_gates.py", "-m", "gui", "-q"]
        if pytest_bin
        else [sys.executable, "-m", "pytest", "tests/e2e/test_commercial_governance_gates.py", "-m", "gui", "-q"]
    )
    return [
        _run_subprocess_gate(
            gate_id="gui_visual_governance",
            title="Windows Visible-Window Visual & Layout Governance Suite",
            category="gui",
            cmd=cmd,
            cwd=repo_root,
            rule_id="GUI-VISUAL-GATE",
            fix_hint=(
                "Run `$env:QT_QPA_PLATFORM='windows'; .venv\\Scripts\\pytest.exe "
                "tests/e2e/test_commercial_governance_gates.py -m gui` and fix visual/layout gaps."
            ),
            env_override={"QT_QPA_PLATFORM": "windows"},
        )
    ]


_FORBIDDEN_OSS_LEAK_TOKENS: tuple[str, ...] = (
    "Users" + "\\lx",
    "换机完整" + "移植包",
    "qascade-release" + "-tools",
    "depence_" + "r4",
    "RECOVERED_" + "DEPENCE_KEYS",
    "RECOVERED_" + "DFIX_KEYS",
)
_FORBIDDEN_KEY_SHA256_DIGESTS: frozenset[str] = frozenset(
    {
        "099fec85180641ff650c1bd1bcfd6248b385fe48241c491ea188ebc8d3c32d0c",
        "e975104f2cc9444469583d4bf2fa4f7927ef2d4cf1863cde7d2b9a894560c5ea",
        "dfee78bb16a4e2ff9975c4e9a6855be320e986ddbe617960317211874750312b",
        "3f16881f56ec95dc4fd105ae19159dfd254d46013e73010c5318c609a3a4cee3",
        "7d2f1c1651b413dd12dc80dd7abf20a2925d8c182a36b59f35d25555171715aa",
        "6e1c027f5c6e2595ffa2f9aa7b5c99dcfb027c7be20a8f91bb2bcef7c2868376",
        "e047e855ea325013894efcc08eee82d12280b47f4a5b077317e80e0bd8f40835",
        "729199b6ee1f9e8a2442e2b15efb0878e79092153ea80095271c88a792197008",
    }
)
_HEX8_TOKEN_RE: re.Pattern[str] = re.compile(
    r"(?<![0-9a-fA-F_])(?:0[xX])?([0-9a-fA-F]{4}_?[0-9a-fA-F]{4})(?![0-9a-fA-F_])"
)
_HEX64_TOKEN_RE: re.Pattern[str] = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{64})(?![0-9a-fA-F])")
_OSS_LEAK_SCAN_EXTS: frozenset[str] = frozenset(
    {".py", ".rs", ".toml", ".md", ".json", ".yml", ".yaml", ".spec", ".txt", ".h", ".hpp", ".cpp", ".fbs"}
)
_OSS_LEAK_SKIP_DIRS: frozenset[str] = frozenset(
    {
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
)


def scan_oss_leak_findings(repo_root: Path = REPO_ROOT) -> list[GateFinding]:
    """Ensure zero local machine path leaks or third-party doc dumps remain in OSS-tracked files."""
    findings: list[GateFinding] = []
    if (repo_root / "assets" / "tutorial" / ("depence_" + "r4")).exists():
        findings.append(
            GateFinding(
                rule_id="OSS-LEAK",
                file_path="assets/tutorial",
                line=1,
                message="Third-party copyrighted tutorial dump directory still exists on disk",
                fix_hint="Delete the third-party tutorial dump directory and update assets/manifest.json.",
            )
        )
    lower_tokens = tuple(tok.casefold() for tok in _FORBIDDEN_OSS_LEAK_TOKENS)
    for path in sorted(repo_root.rglob("*")):
        if any(part in _OSS_LEAK_SKIP_DIRS for part in path.parts):
            continue
        if len(path.parts) >= 4 and path.parts[-4:-1] == ("third_party", "xess3", "inc"):
            continue
        if not path.is_file() or path.suffix.casefold() not in _OSS_LEAK_SCAN_EXTS:
            continue
        if path.name in {"test_oss_hygiene.py"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        folded = text.casefold()
        for tok in lower_tokens:
            if tok in folded:
                rel = path.relative_to(repo_root).as_posix()
                findings.append(
                    GateFinding(
                        rule_id="OSS-LEAK",
                        file_path=rel,
                        line=1,
                        message=f"Forbidden OSS leak token `{tok}` found in {rel}",
                        fix_hint=f"Scrub `{tok}` from {rel} before open-source commit.",
                    )
                )
        for match in _HEX8_TOKEN_RE.finditer(text):
            normalized = match.group(1).replace("_", "").lower()
            digest = hashlib.sha256(normalized.encode("ascii")).hexdigest()
            if digest in _FORBIDDEN_KEY_SHA256_DIGESTS:
                rel = path.relative_to(repo_root).as_posix()
                findings.append(
                    GateFinding(
                        rule_id="OSS-KEY-LEAK",
                        file_path=rel,
                        line=1,
                        message=f"Forbidden proprietary key token (sha256:{digest[:12]}) found in {rel}",
                        fix_hint=f"Remove proprietary key material from {rel} before open-source commit.",
                    )
                )
        for match in _HEX64_TOKEN_RE.finditer(text):
            normalized = match.group(1).lower()
            digest = hashlib.sha256(normalized.encode("ascii")).hexdigest()
            if digest in _FORBIDDEN_KEY_SHA256_DIGESTS:
                rel = path.relative_to(repo_root).as_posix()
                findings.append(
                    GateFinding(
                        rule_id="OSS-KEY-LEAK",
                        file_path=rel,
                        line=1,
                        message=f"Forbidden proprietary keystream (sha256:{digest[:12]}) found in {rel}",
                        fix_hint=f"Remove proprietary keystream material from {rel} before open-source commit.",
                    )
                )
    return findings


def run_release_gates(*, repo_root: Path = REPO_ROOT) -> list[GateResult]:
    """Verify licensing docs, PyInstaller spec icon/exclusions, and frozen bundle hygiene if built."""
    findings: list[GateFinding] = []
    for doc_name in ("LICENSES.md", "LGPL-CORRESPONDING-SOURCE-OFFER.md", "packaging/wubaiji_ultra.spec"):
        if not (repo_root / doc_name).is_file():
            findings.append(
                GateFinding(
                    rule_id="RELEASE-FILE-MISSING",
                    file_path=doc_name,
                    line=1,
                    message=f"Mandatory commercial release artifact `{doc_name}` is missing",
                    fix_hint=f"Restore `{doc_name}` before cutting a release.",
                )
            )
    findings.extend(scan_oss_leak_findings(repo_root))

    results: list[GateResult] = [
        check_brand_icon_assets(repo_root=repo_root),
        GateResult(
            gate_id="release_compliance_files",
            title="Release Licensing & Packaging Spec Compliance Gate",
            category="release",
            passed=len(findings) == 0,
            summary="All mandatory release compliance files present" if not findings else f"{len(findings)} missing",
            findings=tuple(findings),
        ),
    ]

    # Audit latest built plain bundle if present under dist/
    dist_dir = repo_root / "dist"
    bundles = sorted(dist_dir.glob("雾白纪ULTRA_v*_plain/雾白纪ULTRA")) if dist_dir.is_dir() else []
    if bundles:
        from tools.release.build_release import BundleHygieneError, run_bundle_hygiene_gate

        latest = bundles[-1]
        try:
            report = run_bundle_hygiene_gate(latest, enforce_size_budget=False)
            results.append(
                GateResult(
                    gate_id="release_bundle_hygiene",
                    title="Frozen Bundle Hygiene Gate",
                    category="release",
                    passed=report.passed,
                    summary=(
                        f"{report.file_count} files, {report.total_mb:.1f} MB, "
                        f"max path {report.max_relative_path_chars} chars"
                    ),
                    metrics={"bundle_dir": str(latest), "total_mb": report.total_mb},
                )
            )
        except BundleHygieneError as exc:
            results.append(
                GateResult(
                    gate_id="release_bundle_hygiene",
                    title="Frozen Bundle Hygiene Gate",
                    category="release",
                    passed=False,
                    summary=str(exc).splitlines()[0],
                    findings=(
                        GateFinding(
                            rule_id="RELEASE-HYGIENE",
                            file_path=latest.relative_to(repo_root).as_posix(),
                            line=1,
                            message=str(exc)[:300],
                            fix_hint=(
                                "Clean banned/oversized artifacts in packaging/wubaiji_ultra.spec and rebuild release."
                            ),
                        ),
                    ),
                )
            )
    return results


def render_table(
    results: Sequence[GateResult],
    *,
    visual_deltas: dict[str, PairwiseVisualDelta] | None = None,
    scorecard_path: Path | None = None,
) -> str:
    """Format a crisp human- and AI-readable governance pass/fail summary table."""
    lines: list[str] = [
        "========================================================================================",
        " Wubaiji ULTRA v3 — Commercial Software Engineering Governance Gate Report",
        "========================================================================================",
        f"{'STATUS':<8} {'CATEGORY':<13} {'GATE ID':<34} {'SUMMARY'}",
        "----------------------------------------------------------------------------------------",
    ]
    for res in results:
        badge = "PASS" if res.passed else "FAIL"
        lines.append(f"{badge:<8} {res.category:<13} {res.gate_id:<34} {res.summary}")
    lines.append("----------------------------------------------------------------------------------------")

    passed_n = sum(1 for r in results if r.passed)
    failed_n = len(results) - passed_n
    total_findings = sum(len(r.findings) for r in results)
    lines.append(f"TOTAL: {passed_n}/{len(results)} gates passed | {failed_n} failed | {total_findings} finding(s)")

    if visual_deltas:
        lines.append("")
        lines.append("v2.0.0 Visual Oracle Comparison (existing reports/screenshots/ vs reports/v2_screenshots/):")
        lines.append(
            f"  {'WORKSPACE':<16} {'SSIM':>7} {'MAD':>7} {'v3_LUMA':>8} {'v2_LUMA':>8} {'v3_DARK':>8} {'TITLEBAR':>9}"
        )
        for ws, delta in visual_deltas.items():
            lines.append(
                f"  {ws:<16} {delta.ssim:>7.4f} {delta.mad_rgb:>7.1f} "
                f"{delta.candidate_mean_luma:>8.1f} {delta.reference_mean_luma:>8.1f} "
                f"{delta.candidate_dark_ratio * 100:>7.1f}% {delta.candidate_titlebar_luma:>9.1f}"
            )

    actionable = format_actionable_findings(results, max_per_gate=20)
    if actionable:
        lines.append("")
        lines.append("ACTIONABLE VIOLATIONS ([RULE] file:line -> exact 1-line fix instruction):")
        for item in actionable:
            lines.append(f"  {item}")

    if scorecard_path is not None:
        lines.append("")
        lines.append(f"Scorecard JSON: {scorecard_path}")
    lines.append("========================================================================================")
    return "\n".join(lines) + "\n"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.quality.check_commercial_gates",
        description="Run Wubaiji ULTRA commercial software engineering & visual parity governance gates.",
    )
    parser.add_argument(
        "--static", action="store_true", help="Run AST, SSOT, QSS/Hex, clone, LOC/C901, icon & DAG gates"
    )
    parser.add_argument(
        "--fast", action="store_true", help="Skip external subprocess linters (lint-imports/deptry) in --static"
    )
    parser.add_argument("--rust", action="store_true", help="Run Rust cargo fmt/clippy/test/deny gates")
    parser.add_argument("--gui", action="store_true", help="Run real visible-window Windows GUI visual gates")
    parser.add_argument("--release", action="store_true", help="Run release licensing, spec & bundle hygiene gates")
    parser.add_argument("--all", action="store_true", help="Run ALL gate suites (static + rust + gui + release)")
    parser.add_argument("--json", action="store_true", help="Emit full JSON payload to stdout")
    parser.add_argument("--scorecard", type=Path, default=None, help="Override scorecard JSON output path")
    parser.add_argument(
        "--no-scorecard", action="store_true", help="Do not write reports/commercial_governance_scorecard.json"
    )
    return parser


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    _ensure_utf8_stdio()
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    run_static = bool(args.static or args.all or not (args.static or args.rust or args.gui or args.release or args.all))
    run_rust = bool(args.rust or args.all)
    run_gui = bool(args.gui or args.all)
    run_release = bool(args.release or args.all)

    results: list[GateResult] = []
    if run_static:
        results.extend(run_static_gates(repo_root=REPO_ROOT, src_root=SRC_ROOT, fast=bool(args.fast)))
    if run_rust:
        results.extend(run_rust_gates(repo_root=REPO_ROOT))
    if run_gui:
        results.extend(run_gui_gates(repo_root=REPO_ROOT))
    if run_release:
        results.extend(run_release_gates(repo_root=REPO_ROOT))

    visual_deltas = compare_screenshots_against_v2_oracle(repo_root=REPO_ROOT)

    scorecard_path: Path | None = None
    if not args.no_scorecard:
        scorecard_path = write_governance_scorecard(
            results,
            visual_deltas=visual_deltas,
            output_path=args.scorecard,
            repo_root=REPO_ROOT,
        )

    all_passed = all(r.passed for r in results)
    if args.json:
        payload: dict[str, Any] = {
            "overall_passed": all_passed,
            "gates": [r.to_dict() for r in results],
            "v2_visual_parity_deltas": {k: v.to_dict() for k, v in visual_deltas.items()},
            "scorecard_path": str(scorecard_path) if scorecard_path else None,
        }
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_table(results, visual_deltas=visual_deltas, scorecard_path=scorecard_path))

    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
