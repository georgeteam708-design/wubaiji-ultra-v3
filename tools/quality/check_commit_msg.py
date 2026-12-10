"""Strict Conventional Commits 1.0.0 validator (`tools.quality.check_commit_msg`).

Used by:
- `.git/hooks/commit-msg`
- `.pre-commit-config.yaml` (`stages: [commit-msg]`)
- `.github/workflows/ci.yml` (PR title & PR commit range checks)

Usage:
    python tools/quality/check_commit_msg.py .git/COMMIT_EDITMSG
    python tools/quality/check_commit_msg.py --message "feat(dmx): add sACN priority clamp"
    python tools/quality/check_commit_msg.py --rev-range origin/main..HEAD
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

CONVENTIONAL_COMMIT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(feat|fix|refactor|perf|docs|style|test|build|ci|chore|revert)(\([a-z0-9][a-z0-9._/-]*\))?!?: .{3,100}$"
)
MERGE_COMMIT_RE: Final[re.Pattern[str]] = re.compile(
    r"^Merge (?:pull request #\d+|branch '.+'|remote-tracking branch '.+'|tag '.+')"
)
REVERT_COMMIT_RE: Final[re.Pattern[str]] = re.compile(r'^Revert ".+"$')
WIP_DESCRIPTION_RE: Final[re.Pattern[str]] = re.compile(r"^(?:wip|fixup|squash|tmp|temp)\b", re.IGNORECASE)
_GIT_SCISSORS_PREFIX: Final[str] = "# ------------------------ >8 ------------------------"

VALID_EXAMPLES: Final[tuple[str, ...]] = (
    "feat(dmx): support 16-bit motor interpolation in Rust mixer",
    "fix(timeline): preserve explicit precharge_lead_ms=0.0",
    "refactor(ui): extract shared timeline ruler helper",
    "chore(repo): align CI presets and commit-msg hook",
)


@dataclass(frozen=True, slots=True)
class CommitValidationResult:
    """Result of validating one commit message or subject line."""

    valid: bool
    subject: str
    reason: str = ""


def extract_subject_line(raw_message: str) -> str:
    """Extract the first non-comment line before any Git diff-scissors marker."""
    lines: list[str] = []
    for line in raw_message.splitlines():
        if line.startswith(_GIT_SCISSORS_PREFIX):
            break
        if line.lstrip().startswith("#"):
            continue
        lines.append(line.rstrip("\r"))
    while lines and not lines[0].strip():
        lines.pop(0)
    return lines[0].strip() if lines else ""


def validate_commit_message(raw_message: str) -> CommitValidationResult:
    """Validate a commit message against Conventional Commits 1.0.0."""
    subject = extract_subject_line(raw_message)
    if not subject:
        return CommitValidationResult(valid=False, subject="", reason="Commit message is blank.")

    if MERGE_COMMIT_RE.match(subject) or REVERT_COMMIT_RE.match(subject):
        return CommitValidationResult(valid=True, subject=subject)

    if WIP_DESCRIPTION_RE.match(subject):
        return CommitValidationResult(
            valid=False,
            subject=subject,
            reason="WIP/fixup/squash/temp commits are forbidden.",
        )

    match = CONVENTIONAL_COMMIT_RE.match(subject)
    if not match:
        return CommitValidationResult(
            valid=False,
            subject=subject,
            reason=(
                "Subject must match Conventional Commits 1.0.0: "
                "<type>(<scope>)!: <description> (3-100 chars, lowercase type/scope)."
            ),
        )

    description = subject.split(": ", 1)[1].strip()
    if WIP_DESCRIPTION_RE.match(description):
        return CommitValidationResult(
            valid=False,
            subject=subject,
            reason="WIP/fixup/squash/temp descriptions are forbidden.",
        )
    if description.endswith("."):
        return CommitValidationResult(
            valid=False,
            subject=subject,
            reason="Description should use imperative mood without a trailing period.",
        )

    return CommitValidationResult(valid=True, subject=subject)


def _format_failure(res: CommitValidationResult) -> str:
    examples = "\n".join(f"  - {ex}" for ex in VALID_EXAMPLES)
    return (
        f"[COMMIT-MSG] Invalid commit message: {res.reason}\n"
        f"  Got: {res.subject!r}\n"
        f"  Expected: <type>[optional (<scope>)][!]: <description>\n"
        f"  Allowed types: feat, fix, refactor, perf, docs, style, test, build, ci, chore, revert\n"
        f"  Examples:\n{examples}\n"
    )


def _validate_rev_range(rev_range: str) -> int:
    proc = subprocess.run(
        ["git", "log", "--format=%H%x1f%B%x1e", rev_range],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        sys.stderr.write(f"[COMMIT-MSG] git log failed for {rev_range!r}: {proc.stderr.strip()}\n")
        return 2
    records = [r for r in proc.stdout.split("\x1e") if r.strip()]
    if not records:
        sys.stdout.write(f"[COMMIT-MSG] No commits found in {rev_range}; skipping.\n")
        return 0
    failed = 0
    for rec in records:
        sha, _, msg = rec.partition("\x1f")
        res = validate_commit_message(msg)
        if not res.valid:
            failed += 1
            sys.stderr.write(f"Commit {sha.strip()[:12]}:\n{_format_failure(res)}")
    if failed:
        return 1
    sys.stdout.write(f"[COMMIT-MSG] OK: {len(records)} commit(s) validated in {rev_range}.\n")
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python tools/quality/check_commit_msg.py",
        description="Validate commit messages against strict Conventional Commits 1.0.0.",
    )
    parser.add_argument("commit_msg_file", nargs="?", type=Path, help="Path to Git COMMIT_EDITMSG file")
    parser.add_argument("-m", "--message", type=str, default=None, help="Direct commit message / PR title string")
    parser.add_argument("--rev-range", type=str, default=None, help="Validate git commit range (e.g. BASE..HEAD)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    if args.rev_range is not None:
        return _validate_rev_range(args.rev_range)
    if args.message is not None:
        res = validate_commit_message(args.message)
        if not res.valid:
            sys.stderr.write(_format_failure(res))
            return 1
        return 0
    if args.commit_msg_file is not None:
        raw = args.commit_msg_file.read_text(encoding="utf-8")
        res = validate_commit_message(raw)
        if not res.valid:
            sys.stderr.write(_format_failure(res))
            return 1
        return 0
    build_arg_parser().print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
