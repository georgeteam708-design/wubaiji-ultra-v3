"""AST, Single-Source-of-Truth (SSOT), QSS/Hex, Clone, Isolation, Security & Complexity Gates.

Every violation carries an exact `[RULE] file:line -> 1-line fix instruction` payload so both
human engineers and lightweight coding assistants can remediate any failure deterministically.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
SRC_ROOT: Final[Path] = REPO_ROOT / "src" / "wubaiji"

# Hard LOC ceilings
MAX_FILE_LOC: Final[int] = 1500
MAX_UI_FILE_LOC: Final[int] = 900
MAX_MCCABE_COMPLEXITY: Final[int] = 20
MAX_DYNAMIC_QSS_ALLOWLIST: Final[int] = 3
CLONE_MIN_STATEMENTS: Final[int] = 30
MEDIUM_CLONE_MIN_STATEMENTS: Final[int] = 10

# Canonical SSOT symbols: symbol -> (ast_kind, canonical_modules)
# ast_kind: "const" (top-level Assign/AnnAssign), "class" (ClassDef), "func" (FunctionDef)
SSOT_EXACT_ONE: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "CANVAS_PAPER_TOKENS": ("const", ("ui/theme/tokens.py",)),
    "RHINE_PALETTE": ("const", ("ui/theme/tokens.py",)),
    "SecondOrderDynamics": ("class", ("plugins/engines/spatial_motion.py", "domain/math.py")),
    "SLIDE_ALL_PRESET_NAMES": ("const", ("plugins/matrix/slide_models.py",)),
    "PIXEL_MODES": ("const", ("plugins/matrix/pixel_modes.py",)),
    "FORMATION_GENERATORS": ("const", ("plugins/engines/spatial_motion.py",)),
    "LINK_PRESETS": ("const", ("plugins/engines/track_linker.py",)),
    "SELFMAP_PRESETS": ("const", ("plugins/engines/self_map.py",)),
    "STRICT_FUNCTION_NAMES": ("const", ("domain/effects.py",)),
    "RESOLUTION_PRESETS": ("const", ("infrastructure/video/pyav_exporter.py",)),
    "build_master_stylesheet": ("func", ("ui/theme/stylesheet.py",)),
}

SSOT_AT_MOST_ONE: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "build_qtads_stylesheet": ("func", ("ui/theme/stylesheet.py",)),
}

BANNED_DUPLICATE_PALETTE_SYMBOLS: Final[frozenset[str]] = frozenset(
    {
        "TIMELINE_PALETTE",
        "MINIMAL_PALETTE",
    }
)

BANNED_LEGACY_PALETTE_FILES: Final[tuple[str, ...]] = ("ui/widgets/_palette.py",)

# Explicit documented cross-panel compositions (all other A -> B imports are forbidden)
ALLOWED_CROSS_PANEL_EDGES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("joystick", "programmer"),
        ("minimal", "dispatch"),
        ("minimal", "programmer"),
        ("minimal", "timeline"),
    }
)

DARK_CANVAS_HEX_BANLIST: Final[frozenset[str]] = frozenset(
    {
        "#0F1420",
        "#101522",
        "#14171C",
        "#141824",
        "#151820",
        "#151922",
        "#16181D",
        "#161920",
        "#161922",
        "#181818",
        "#181A1F",
        "#181A20",
        "#181B21",
        "#1E222B",
        "#212733",
        "#22262E",
        "#222834",
        "#232833",
        "#24272E",
        "#242A35",
        "#252A36",
        "#252B37",
        "#252C3A",
        "#2F3440",
        "#2F3645",
    }
)

_HEX_LITERAL_RE: Final[re.Pattern[str]] = re.compile(r"^#(?:[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")
_ROLE_SELECTOR_RE: Final[re.Pattern[str]] = re.compile(r'\[role="([^"]+)"\]')
_BOILERPLATE_FUNC_NAMES: Final[frozenset[str]] = frozenset(
    {
        "__init__",
        "__repr__",
        "__str__",
        "register_panels",
    }
)
_SINGLETON_NAME_HINTS: Final[tuple[str, ...]] = (
    "instance",
    "singleton",
    "global",
    "registry",
    "manager",
    "store",
    "bus",
    "cache",
    "state",
    "current_",
    "active_",
)
_UI_LOC_CAPPED_PREFIXES: Final[tuple[str, ...]] = (
    "ui/panels/",
    "ui/shell/",
    "ui/widgets/",
    "ui/dialogs/",
)


@dataclass(frozen=True, slots=True)
class GateFinding:
    """Single actionable governance violation."""

    rule_id: str
    file_path: str
    line: int
    message: str
    fix_hint: str
    severity: str = "error"

    def format_actionable(self) -> str:
        """Render exact `[RULE] file:line -> exact 1-line fix instruction` line."""
        return f"[{self.rule_id}] {self.file_path}:{self.line} -> {self.fix_hint} ({self.message})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "file_path": self.file_path,
            "line": self.line,
            "message": self.message,
            "fix_hint": self.fix_hint,
            "severity": self.severity,
            "formatted": self.format_actionable(),
        }


@dataclass(frozen=True, slots=True)
class GateResult:
    """Structured pass/fail result for one commercial governance gate."""

    gate_id: str
    title: str
    category: str
    passed: bool
    summary: str
    findings: tuple[GateFinding, ...] = ()
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_id": self.gate_id,
            "title": self.title,
            "category": self.category,
            "passed": self.passed,
            "summary": self.summary,
            "finding_count": len(self.findings),
            "findings": [f.to_dict() for f in self.findings],
            "metrics": self.metrics,
        }


def iter_python_files(root: Path) -> list[Path]:
    """Return sorted Python files under `root`, excluding build/cache folders."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def _rel_posix(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()


def _parse_module(path: Path) -> tuple[str, list[str], ast.Module]:
    text = path.read_text(encoding="utf-8")
    return text, text.splitlines(), ast.parse(text, filename=str(path))


def _assigned_top_level_names(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
        return [node.target.id]
    return []


# =============================================================================
# 1. Single-Source-of-Truth (SSOT) Symbol Gate
# =============================================================================


def _collect_symbol_definitions(src_root: Path) -> dict[str, list[tuple[str, int, str]]]:
    defs: dict[str, list[tuple[str, int, str]]] = defaultdict(list)
    for path in iter_python_files(src_root):
        rel = _rel_posix(path, src_root)
        _, _, tree = _parse_module(path)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                defs[node.name].append((rel, node.lineno, "class"))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                defs[node.name].append((rel, node.lineno, "func"))
            else:
                for name in _assigned_top_level_names(node):
                    defs[name].append((rel, node.lineno, "const"))
    return defs


def check_ssot_symbols(src_root: Path = SRC_ROOT) -> GateResult:
    """Verify exact single canonical definition for all governed cross-layer SSOT symbols."""
    defs = _collect_symbol_definitions(src_root)
    findings: list[GateFinding] = []
    symbol_counts: dict[str, int] = {}

    for rel_banned in BANNED_LEGACY_PALETTE_FILES:
        if (src_root / rel_banned).is_file():
            findings.append(
                GateFinding(
                    rule_id="SSOT-BANNED-FILE",
                    file_path=f"src/wubaiji/{rel_banned}",
                    line=1,
                    message="Legacy duplicated palette module still exists",
                    fix_hint="Delete this file and import tokens/painting from wubaiji.ui.theme.tokens & painting.",
                )
            )

    for banned_sym in sorted(BANNED_DUPLICATE_PALETTE_SYMBOLS):
        for rel, lineno, _ in defs.get(banned_sym, ()):
            findings.append(
                GateFinding(
                    rule_id="SSOT-BANNED-PALETTE",
                    file_path=f"src/wubaiji/{rel}",
                    line=lineno,
                    message=f"Banned parallel palette dict `{banned_sym}` defined outside ui/theme/tokens.py",
                    fix_hint=(
                        f"Delete `{banned_sym}` and use RHINE_PALETTE/CANVAS_PAPER_TOKENS from wubaiji.ui.theme.tokens."
                    ),
                )
            )

    for sym, (kind, canonicals) in SSOT_EXACT_ONE.items():
        matches = [m for m in defs.get(sym, ()) if m[2] == kind]
        symbol_counts[sym] = len(matches)
        canonical_hint = " or ".join(f"src/wubaiji/{c}" for c in canonicals)
        if len(matches) == 0:
            findings.append(
                GateFinding(
                    rule_id="SSOT-MISSING",
                    file_path=f"src/wubaiji/{canonicals[0]}",
                    line=1,
                    message=f"Canonical symbol `{sym}` ({kind}) has 0 definitions",
                    fix_hint=f"Restore canonical `{sym}` definition in {canonical_hint}.",
                )
            )
        elif len(matches) > 1:
            for rel, lineno, _ in matches:
                if rel not in canonicals:
                    findings.append(
                        GateFinding(
                            rule_id="SSOT-DUP",
                            file_path=f"src/wubaiji/{rel}",
                            line=lineno,
                            message=f"Duplicate `{sym}` defined in {len(matches)} modules",
                            fix_hint=(
                                f"Delete duplicate `{sym}` here and import canonical symbol from {canonical_hint}."
                            ),
                        )
                    )
        elif matches[0][0] not in canonicals:
            rel, lineno, _ = matches[0]
            findings.append(
                GateFinding(
                    rule_id="SSOT-MISPLACED",
                    file_path=f"src/wubaiji/{rel}",
                    line=lineno,
                    message=f"Canonical symbol `{sym}` defined outside approved module",
                    fix_hint=f"Move `{sym}` to {canonical_hint} and import it from there.",
                )
            )

    for sym, (kind, canonicals) in SSOT_AT_MOST_ONE.items():
        matches = [m for m in defs.get(sym, ()) if m[2] == kind]
        symbol_counts[sym] = len(matches)
        if len(matches) > 1:
            for rel, lineno, _ in matches:
                if rel not in canonicals:
                    findings.append(
                        GateFinding(
                            rule_id="SSOT-DUP",
                            file_path=f"src/wubaiji/{rel}",
                            line=lineno,
                            message=f"Duplicate `{sym}` defined in {len(matches)} modules",
                            fix_hint=f"Remove duplicate `{sym}` and consolidate into src/wubaiji/{canonicals[0]}.",
                        )
                    )

    passed = len(findings) == 0
    return GateResult(
        gate_id="ssot_symbols",
        title="Single-Source-of-Truth (SSOT) Symbol Gate",
        category="static",
        passed=passed,
        summary=(
            f"All {len(SSOT_EXACT_ONE)} required SSOT symbols verified unique"
            if passed
            else f"{len(findings)} SSOT duplication/placement violation(s)"
        ),
        findings=tuple(findings),
        metrics={"symbol_counts": symbol_counts},
    )


# =============================================================================
# 2. No Inline QSS & No Scattered Hex / Dark Canvas Gate
# =============================================================================


def _is_qtads_stylesheet_call(node: ast.Call) -> bool:
    if not node.args:
        return False
    arg0 = node.args[0]
    if isinstance(arg0, ast.Call):
        fn = arg0.func
        if isinstance(fn, ast.Name) and fn.id == "build_qtads_stylesheet":
            return True
        if isinstance(fn, ast.Attribute) and fn.attr == "build_qtads_stylesheet":
            return True
    return False


def _scan_inline_qss(src_root: Path) -> tuple[list[GateFinding], int]:
    findings: list[GateFinding] = []
    allowlist_hits: list[tuple[str, int]] = []

    for path in iter_python_files(src_root):
        rel = _rel_posix(path, src_root)
        _, lines, tree = _parse_module(path)
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setStyleSheet"
            ):
                continue
            if rel.startswith("ui/theme/"):
                continue
            if rel == "ui/shell/dock_host.py" and _is_qtads_stylesheet_call(node):
                continue
            line_text = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
            if "# gate:dynamic-qss" in line_text:
                allowlist_hits.append((rel, node.lineno))
                continue
            findings.append(
                GateFinding(
                    rule_id="NO-INLINE-QSS",
                    file_path=f"src/wubaiji/{rel}",
                    line=node.lineno,
                    message="Inline `.setStyleSheet(...)` outside ui/theme/",
                    fix_hint=(
                        "Remove `.setStyleSheet(...)`, call `set_widget_semantic_props(w, role=...)`, "
                        "and style in ui/theme/stylesheet.py."
                    ),
                )
            )

    if len(allowlist_hits) > MAX_DYNAMIC_QSS_ALLOWLIST:
        for rel, lineno in allowlist_hits[MAX_DYNAMIC_QSS_ALLOWLIST:]:
            findings.append(
                GateFinding(
                    rule_id="NO-INLINE-QSS-BUDGET",
                    file_path=f"src/wubaiji/{rel}",
                    line=lineno,
                    message=(
                        f"Exceeded max {MAX_DYNAMIC_QSS_ALLOWLIST} `# gate:dynamic-qss` "
                        f"allowlist slots ({len(allowlist_hits)})"
                    ),
                    fix_hint="Move dynamic styling to semantic Qt properties in ui/theme/stylesheet.py.",
                )
            )
    return findings, len(allowlist_hits)


def _scan_scattered_hex_in_ui(src_root: Path) -> tuple[list[GateFinding], dict[str, int]]:
    ui_root = src_root / "ui"
    findings: list[GateFinding] = []
    per_file_counts: dict[str, int] = {}

    for path in iter_python_files(ui_root):
        rel = _rel_posix(path, src_root)
        if rel == "ui/theme/tokens.py":
            continue
        _, lines, tree = _parse_module(path)
        file_hits = 0

        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            val = node.value.strip()
            if not _HEX_LITERAL_RE.match(val):
                continue
            line_text = lines[node.lineno - 1] if 0 < node.lineno <= len(lines) else ""
            if "# gate:domain-color-default" in line_text:
                continue
            file_hits += 1
            upper = val.upper()
            if upper in DARK_CANVAS_HEX_BANLIST:
                findings.append(
                    GateFinding(
                        rule_id="NO-DARK-CANVAS-HEX",
                        file_path=f"src/wubaiji/{rel}",
                        line=node.lineno,
                        message=f"Banned dark-canvas hex `{val}` in UI module",
                        fix_hint=(
                            "Replace with Warm-Ivory CANVAS_PAPER_TOKENS/RHINE_PALETTE lookup "
                            "from wubaiji.ui.theme.tokens."
                        ),
                    )
                )
            else:
                findings.append(
                    GateFinding(
                        rule_id="NO-SCATTERED-HEX",
                        file_path=f"src/wubaiji/{rel}",
                        line=node.lineno,
                        message=f"Hardcoded hex literal `{val}` outside ui/theme/tokens.py",
                        fix_hint=(
                            "Replace literal with a named token from wubaiji.ui.theme.tokens "
                            "(RHINE_PALETTE/CANVAS_PAPER_TOKENS/GLASS_TOKENS)."
                        ),
                    )
                )

        if file_hits:
            per_file_counts[rel] = file_hits
    return findings, per_file_counts


def check_no_inline_qss_and_scattered_hex(src_root: Path = SRC_ROOT) -> GateResult:
    """Forbid inline `.setStyleSheet(` and hardcoded `#RRGGBB` palettes outside `ui/theme/tokens.py`."""
    qss_findings, allowlist_used = _scan_inline_qss(src_root)
    hex_findings, per_file_hex = _scan_scattered_hex_in_ui(src_root)
    all_findings = qss_findings + hex_findings
    passed = len(all_findings) == 0
    return GateResult(
        gate_id="no_inline_qss_and_scattered_hex",
        title="No Inline QSS & No Scattered UI Hex Gate",
        category="static",
        passed=passed,
        summary=(
            "0 inline setStyleSheet() leaks and 0 scattered hex literals outside ui/theme/tokens.py"
            if passed
            else (
                f"{len(qss_findings)} inline QSS + {len(hex_findings)} hardcoded UI hex literal(s) "
                f"across {len(per_file_hex)} file(s)"
            )
        ),
        findings=tuple(all_findings),
        metrics={
            "inline_qss_violations": len(qss_findings),
            "dynamic_qss_allowlist_used": allowlist_used,
            "scattered_hex_violations": len(hex_findings),
            "files_with_hex": per_file_hex,
        },
    )


# =============================================================================
# 3. 100% QSS `role="..."` Coverage Gate
# =============================================================================


def _extract_used_ui_roles(src_root: Path) -> dict[str, list[tuple[str, int]]]:
    ui_root = src_root / "ui"
    used: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for path in iter_python_files(ui_root):
        rel = _rel_posix(path, src_root)
        _, _, tree = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "setProperty"
                and len(node.args) >= 2
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "role"
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value
            ):
                used[node.args[1].value].append((rel, node.lineno))
                continue
            fname = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            )
            if fname in {"set_widget_semantic_props", "set_semantic_props"}:
                for kw in node.keywords:
                    if (
                        kw.arg == "role"
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                        and kw.value.value
                    ):
                        used[kw.value.value].append((rel, node.lineno))
    return used


def check_qss_role_coverage(src_root: Path = SRC_ROOT) -> GateResult:
    """Assert 100% of dynamic `role="..."` widget properties have matching selectors in `stylesheet.py`."""
    stylesheet_path = src_root / "ui" / "theme" / "stylesheet.py"
    if not stylesheet_path.is_file():
        return GateResult(
            gate_id="qss_role_coverage",
            title='100% QSS `role="..."` Coverage Gate',
            category="static",
            passed=False,
            summary="Missing src/wubaiji/ui/theme/stylesheet.py",
            findings=(
                GateFinding(
                    rule_id="QSS-STYLESHEET-MISSING",
                    file_path="src/wubaiji/ui/theme/stylesheet.py",
                    line=1,
                    message="Master stylesheet module is missing",
                    fix_hint="Restore src/wubaiji/ui/theme/stylesheet.py with build_master_stylesheet().",
                ),
            ),
        )

    defined_roles = set(_ROLE_SELECTOR_RE.findall(stylesheet_path.read_text(encoding="utf-8")))
    used_roles = _extract_used_ui_roles(src_root)
    missing = sorted(set(used_roles) - defined_roles)

    findings: list[GateFinding] = []
    for role in missing:
        for rel, lineno in used_roles[role]:
            findings.append(
                GateFinding(
                    rule_id="QSS-ROLE-MISSING",
                    file_path=f"src/wubaiji/{rel}",
                    line=lineno,
                    message=f'Dynamic property role="{role}" has no matching [role="{role}"] rule in stylesheet.py',
                    fix_hint=(
                        f'Add [role="{role}"] selector to src/wubaiji/ui/theme/stylesheet.py or reuse a canonical role.'
                    ),
                )
            )

    passed = len(findings) == 0
    return GateResult(
        gate_id="qss_role_coverage",
        title='100% QSS `role="..."` Coverage Gate',
        category="static",
        passed=passed,
        summary=(
            (
                f"100% coverage ({len(used_roles)}/{len(used_roles)} used roles styled; "
                f"{len(defined_roles)} selectors defined)"
            )
            if passed
            else f"{len(missing)} unstyled role(s): {', '.join(missing[:10])}"
        ),
        findings=tuple(findings),
        metrics={
            "defined_role_count": len(defined_roles),
            "used_role_count": len(used_roles),
            "missing_roles": missing,
        },
    )


# =============================================================================
# 4. Normalized AST Function Clone Detector
# =============================================================================


class _AstNormalizer(ast.NodeTransformer):
    """Alpha-rename local identifiers & strip docstrings/annotations for structural hashing."""

    def __init__(self) -> None:
        self._vmap: dict[str, str] = {}

    def _var(self, name: str) -> str:
        if name not in self._vmap:
            self._vmap[name] = f"v{len(self._vmap)}"
        return self._vmap[name]

    @staticmethod
    def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            return body[1:]
        return body

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        node.name = "FUNC"
        node.returns = None
        node.decorator_list = []
        node.type_comment = None
        node.body = self._strip_docstring(node.body)
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        node.name = "FUNC"
        node.returns = None
        node.decorator_list = []
        node.type_comment = None
        node.body = self._strip_docstring(node.body)
        return self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = self._var(node.arg)
        node.annotation = None
        node.type_comment = None
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        visited = self.generic_visit(node)
        if isinstance(visited, ast.AnnAssign) and visited.value is not None:
            return ast.Assign(targets=[visited.target], value=visited.value)
        return visited

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if isinstance(node.ctx, (ast.Store, ast.Del)) or node.id in self._vmap:
            node.id = self._var(node.id)
        return node


def _count_ast_statements(node: ast.AST) -> int:
    return sum(1 for child in ast.walk(node) if isinstance(child, ast.stmt))


def _structural_function_hash(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    cloned = copy.deepcopy(func_node)
    normalized = _AstNormalizer().visit(cloned)
    return hashlib.sha256(ast.dump(normalized, include_attributes=False).encode("utf-8")).hexdigest()[:16]


def check_ast_function_clones(
    src_root: Path = SRC_ROOT,
    *,
    min_statements: int = CLONE_MIN_STATEMENTS,
) -> GateResult:
    """Fail on exact normalized AST function clones (`>= min_statements`) across distinct modules."""
    buckets: dict[str, list[tuple[str, int, str, int]]] = defaultdict(list)
    medium_buckets: dict[str, list[tuple[str, int, str, int]]] = defaultdict(list)

    for path in iter_python_files(src_root):
        rel = _rel_posix(path, src_root)
        _, _, tree = _parse_module(path)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name in _BOILERPLATE_FUNC_NAMES:
                continue
            stmts = _count_ast_statements(node)
            if stmts < MEDIUM_CLONE_MIN_STATEMENTS:
                continue
            digest = _structural_function_hash(node)
            entry = (rel, node.lineno, node.name, stmts)
            if stmts >= min_statements:
                buckets[digest].append(entry)
            else:
                medium_buckets[digest].append(entry)

    findings: list[GateFinding] = []
    for digest, items in sorted(buckets.items()):
        modules = {item[0] for item in items}
        if len(modules) <= 1:
            continue
        primary_rel, primary_line, primary_name, stmts = items[0]
        for dup_rel, dup_line, dup_name, _ in items[1:]:
            if dup_rel == primary_rel:
                continue
            findings.append(
                GateFinding(
                    rule_id="AST-CLONE",
                    file_path=f"src/wubaiji/{dup_rel}",
                    line=dup_line,
                    message=(
                        f"Normalized AST clone ({stmts} stmts, hash {digest}) of "
                        f"`{primary_name}` at src/wubaiji/{primary_rel}:{primary_line}"
                    ),
                    fix_hint=(
                        f"Deduplicate `{dup_name}` by extracting/importing shared helper "
                        f"from src/wubaiji/{primary_rel}."
                    ),
                )
            )

    advisory_medium: list[dict[str, Any]] = []
    for digest, items in sorted(medium_buckets.items()):
        modules = {item[0] for item in items}
        names = {item[2] for item in items}
        if len(modules) > 1 and len(names) == 1:
            advisory_medium.append(
                {
                    "hash": digest,
                    "function": items[0][2],
                    "statements": items[0][3],
                    "locations": [f"src/wubaiji/{r}:{ln}" for r, ln, _, _ in items],
                }
            )

    passed = len(findings) == 0
    return GateResult(
        gate_id="ast_function_clones",
        title=f"Normalized AST Function Clone Detector (>= {min_statements} stmts)",
        category="static",
        passed=passed,
        summary=(
            (
                f"0 cross-module AST clones >= {min_statements} stmts "
                f"({len(advisory_medium)} advisory medium same-name clone(s))"
            )
            if passed
            else f"{len(findings)} exact cross-module AST function clone(s) >= {min_statements} stmts"
        ),
        findings=tuple(findings),
        metrics={
            "min_statements": min_statements,
            "hard_clone_count": len(findings),
            "advisory_medium_same_name_clones": advisory_medium,
        },
    )


# =============================================================================
# 5. Isolation, Private Attr, Global Mutable Singleton & Security AST Audit
# =============================================================================


def _known_panel_names(src_root: Path) -> set[str]:
    panels_dir = src_root / "ui" / "panels"
    if not panels_dir.is_dir():
        return set()
    return {d.name for d in panels_dir.iterdir() if d.is_dir() and not d.name.startswith("_")}


def _check_cross_panel_imports(
    rel: str,
    tree: ast.Module,
    known_panels: set[str],
) -> list[GateFinding]:
    if not rel.startswith("ui/panels/"):
        return []
    parts = rel.split("/")
    if len(parts) < 4:
        return []
    cur_panel = parts[2]
    if cur_panel not in known_panels:
        return []

    findings: list[GateFinding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported = [node.module]
        else:
            continue
        for mod in imported:
            if not mod.startswith("wubaiji.ui.panels."):
                continue
            mod_parts = mod.split(".")
            if len(mod_parts) < 4:
                continue
            target_panel = mod_parts[3]
            if target_panel == cur_panel or target_panel not in known_panels:
                continue
            if (cur_panel, target_panel) in ALLOWED_CROSS_PANEL_EDGES:
                continue
            findings.append(
                GateFinding(
                    rule_id="NO-CROSS-PANEL-IMPORT",
                    file_path=f"src/wubaiji/{rel}",
                    line=node.lineno,
                    message=f"Direct cross-panel import `{cur_panel}` -> `{target_panel}` (`{mod}`)",
                    fix_hint=(
                        "Move shared widgets/types to wubaiji.ui.widgets or wubaiji.ui.theme, "
                        "or communicate via ApplicationContext/EventBus."
                    ),
                )
            )
    return findings


def _check_private_getattr_setattr(rel: str, tree: ast.Module) -> list[GateFinding]:
    findings: list[GateFinding] = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"getattr", "setattr"}
            and len(node.args) >= 2
        ):
            continue
        attr_arg = node.args[1]
        if not (
            isinstance(attr_arg, ast.Constant)
            and isinstance(attr_arg.value, str)
            and attr_arg.value.startswith("_")
            and not attr_arg.value.startswith("__")
        ):
            continue
        target_expr = ast.unparse(node.args[0])
        if target_expr in {"self", "cls", "sys"} or attr_arg.value == "_MEIPASS":
            continue
        findings.append(
            GateFinding(
                rule_id="NO-PRIV-REFLECTION",
                file_path=f"src/wubaiji/{rel}",
                line=node.lineno,
                message=f"Private `{node.func.id}(..., {attr_arg.value!r})` on `{target_expr}`",
                fix_hint=(
                    f"Expose a public method/property or typed Protocol instead of "
                    f"`{node.func.id}(..., {attr_arg.value!r})`."
                ),
            )
        )
    return findings


def _check_global_mutable_singletons(rel: str, tree: ast.Module) -> list[GateFinding]:
    findings: list[GateFinding] = []
    for node in tree.body:
        name: str | None = None
        val: ast.expr | None = None
        is_readonly = False
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            val = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            name = node.target.id
            val = node.value
            ann = ast.unparse(node.annotation)
            if any(tok in ann for tok in ("Final", "Mapping", "Sequence", "frozenset", "tuple")):
                is_readonly = True
        if not name or name.startswith("__") or is_readonly or val is None:
            continue
        if name.isupper() or (name.startswith("_") and name[1:].isupper()):
            continue
        lower = name.lower()
        if isinstance(val, (ast.Dict, ast.List, ast.Set)):
            findings.append(
                GateFinding(
                    rule_id="NO-GLOBAL-SINGLETON",
                    file_path=f"src/wubaiji/{rel}",
                    line=node.lineno,
                    message=f"Module-level mutable container `{name}`",
                    fix_hint=(
                        "Inject state via ApplicationContext/constructor "
                        "or freeze as `Final[tuple/frozenset]` constant."
                    ),
                )
            )
        elif isinstance(val, ast.Constant) and val.value is None and any(h in lower for h in _SINGLETON_NAME_HINTS):
            findings.append(
                GateFinding(
                    rule_id="NO-GLOBAL-SINGLETON",
                    file_path=f"src/wubaiji/{rel}",
                    line=node.lineno,
                    message=f"Mutable module-level singleton slot `{name} = None`",
                    fix_hint="Remove global singleton slot and inject the dependency through ApplicationContext.",
                )
            )
    return findings


def _check_unsafe_calls(rel: str, tree: ast.Module) -> list[GateFinding]:
    findings: list[GateFinding] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "pickle" or alias.name.startswith("pickle."):
                    findings.append(
                        GateFinding(
                            rule_id="NO-UNSAFE-PICKLE",
                            file_path=f"src/wubaiji/{rel}",
                            line=node.lineno,
                            message="Forbidden `pickle` import",
                            fix_hint="Use msgspec/orjson structured schemas instead of `pickle`.",
                        )
                    )
        elif isinstance(node, ast.ImportFrom) and (
            node.module == "pickle" or (node.module or "").startswith("pickle.")
        ):
            findings.append(
                GateFinding(
                    rule_id="NO-UNSAFE-PICKLE",
                    file_path=f"src/wubaiji/{rel}",
                    line=node.lineno,
                    message="Forbidden `from pickle import ...`",
                    fix_hint="Use msgspec/orjson structured schemas instead of `pickle`.",
                )
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
                findings.append(
                    GateFinding(
                        rule_id="NO-EVAL-EXEC",
                        file_path=f"src/wubaiji/{rel}",
                        line=node.lineno,
                        message=f"Forbidden dynamic `{node.func.id}()` call",
                        fix_hint=(
                            "Replace with AST sandbox evaluator (`wubaiji.plugins.effects.ast_evaluator`) "
                            "or typed dispatch."
                        ),
                    )
                )
            if (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in {"loads", "load"}
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "pickle"
            ):
                findings.append(
                    GateFinding(
                        rule_id="NO-UNSAFE-PICKLE",
                        file_path=f"src/wubaiji/{rel}",
                        line=node.lineno,
                        message=f"Forbidden `pickle.{node.func.attr}()` call",
                        fix_hint="Replace with msgspec.json/orjson typed deserialization.",
                    )
                )
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    findings.append(
                        GateFinding(
                            rule_id="NO-SHELL-TRUE",
                            file_path=f"src/wubaiji/{rel}",
                            line=node.lineno,
                            message="Forbidden `shell=True` subprocess execution",
                            fix_hint="Pass an explicit argv list with `shell=False`.",
                        )
                    )
    return findings


def check_isolation_and_security(src_root: Path = SRC_ROOT) -> GateResult:
    """Enforce zero cross-panel imports, zero private reflection, zero global singletons, and zero unsafe calls."""
    known_panels = _known_panel_names(src_root)
    findings: list[GateFinding] = []
    for path in iter_python_files(src_root):
        rel = _rel_posix(path, src_root)
        _, _, tree = _parse_module(path)
        findings.extend(_check_cross_panel_imports(rel, tree, known_panels))
        findings.extend(_check_private_getattr_setattr(rel, tree))
        findings.extend(_check_global_mutable_singletons(rel, tree))
        findings.extend(_check_unsafe_calls(rel, tree))

    by_rule: dict[str, int] = defaultdict(int)
    for item in findings:
        by_rule[item.rule_id] += 1

    passed = len(findings) == 0
    return GateResult(
        gate_id="isolation_and_security",
        title="Cross-Panel Isolation, Private Reflection, Global Singleton & Security Gate",
        category="static",
        passed=passed,
        summary=(
            "0 cross-panel leaks, 0 private reflection calls, 0 global singletons, 0 eval/exec/pickle/shell=True"
            if passed
            else f"{len(findings)} isolation/security violation(s): {dict(by_rule)}"
        ),
        findings=tuple(findings),
        metrics={"by_rule": dict(by_rule), "panel_count": len(known_panels)},
    )


# =============================================================================
# 6. File LOC Caps & McCabe Cyclomatic Complexity (`C901 <= 20`) Audit
# =============================================================================


def _compute_mccabe_fallback(func_node: ast.AST) -> int:
    """Exact McCabe cyclomatic complexity fallback if `ruff` executable is absent."""
    branches = 1
    for child in ast.walk(func_node):
        if isinstance(
            child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)
        ):
            branches += 1
        elif isinstance(child, ast.BoolOp):
            branches += max(0, len(child.values) - 1)
        elif isinstance(child, ast.comprehension):
            branches += 1 + len(child.ifs)
        elif isinstance(child, ast.Match):
            branches += len(child.cases)
    return branches


def _locate_ruff_executable(repo_root: Path) -> str | None:
    venv_ruff = repo_root / ".venv" / "Scripts" / "ruff.exe"
    if venv_ruff.is_file():
        return str(venv_ruff)
    venv_ruff_posix = repo_root / ".venv" / "bin" / "ruff"
    if venv_ruff_posix.is_file():
        return str(venv_ruff_posix)
    return shutil.which("ruff")


def _run_ruff_mccabe(
    src_root: Path,
    repo_root: Path,
    max_complexity: int,
) -> tuple[list[GateFinding], str]:
    ruff_bin = _locate_ruff_executable(repo_root)
    if ruff_bin is not None:
        cmd = [
            ruff_bin,
            "check",
            "--select",
            "C901",
            "--config",
            f"lint.mccabe.max-complexity = {max_complexity}",
            "--output-format",
            "json",
            str(src_root),
        ]
        proc = subprocess.run(
            cmd,
            cwd=repo_root,
            env=dict(os.environ, PYTHONUTF8="1"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if raw.startswith("["):
            items: list[dict[str, Any]] = json.loads(raw)
            findings: list[GateFinding] = []
            for item in items:
                fpath = Path(str(item.get("filename", "")))
                try:
                    rel = fpath.resolve().relative_to(repo_root.resolve()).as_posix()
                except ValueError:
                    rel = fpath.as_posix()
                lineno = int(item.get("location", {}).get("row", 1))
                msg = str(item.get("message", "Function exceeds McCabe complexity limit"))
                findings.append(
                    GateFinding(
                        rule_id="COMPLEXITY-C901",
                        file_path=rel,
                        line=lineno,
                        message=msg,
                        fix_hint=f"Extract focused helper functions so McCabe complexity is <= {max_complexity}.",
                    )
                )
            return findings, "ruff"

    # Pure-Python AST fallback
    fallback_findings: list[GateFinding] = []
    for path in iter_python_files(src_root):
        rel = _rel_posix(path, src_root)
        _, _, tree = _parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                score = _compute_mccabe_fallback(node)
                if score > max_complexity:
                    fallback_findings.append(
                        GateFinding(
                            rule_id="COMPLEXITY-C901",
                            file_path=f"src/wubaiji/{rel}",
                            line=node.lineno,
                            message=f"`{node.name}` is too complex ({score} > {max_complexity})",
                            fix_hint=f"Split `{node.name}` into helper functions with complexity <= {max_complexity}.",
                        )
                    )
    return fallback_findings, "ast-fallback"


def check_loc_and_complexity(
    src_root: Path = SRC_ROOT,
    *,
    repo_root: Path = REPO_ROOT,
    max_file_loc: int = MAX_FILE_LOC,
    max_ui_file_loc: int = MAX_UI_FILE_LOC,
    max_complexity: int = MAX_MCCABE_COMPLEXITY,
) -> GateResult:
    """Enforce hard file LOC limits (`<=1500` global, `<=900` UI view/panel/shell) and `C901 <= 20`."""
    findings: list[GateFinding] = []
    oversized_all: list[tuple[str, int]] = []
    oversized_ui: list[tuple[str, int]] = []

    for path in iter_python_files(src_root):
        rel = _rel_posix(path, src_root)
        loc = len(path.read_text(encoding="utf-8").splitlines())
        if loc > max_file_loc:
            oversized_all.append((rel, loc))
            findings.append(
                GateFinding(
                    rule_id="LOC-MAX-1500",
                    file_path=f"src/wubaiji/{rel}",
                    line=1,
                    message=f"File has {loc} LOC (hard ceiling {max_file_loc})",
                    fix_hint=f"Split module into cohesive submodules each <= {max_file_loc} LOC.",
                )
            )
        elif rel.startswith(_UI_LOC_CAPPED_PREFIXES) and loc > max_ui_file_loc:
            oversized_ui.append((rel, loc))
            findings.append(
                GateFinding(
                    rule_id="LOC-UI-MAX-900",
                    file_path=f"src/wubaiji/{rel}",
                    line=1,
                    message=f"UI module has {loc} LOC (UI view/panel/shell cap is {max_ui_file_loc})",
                    fix_hint=(
                        f"Deduplicate catalogs/helpers or split sub-widgets so UI module is <= {max_ui_file_loc} LOC."
                    ),
                )
            )

    c901_findings, complexity_engine = _run_ruff_mccabe(src_root, repo_root, max_complexity)
    findings.extend(c901_findings)

    passed = len(findings) == 0
    return GateResult(
        gate_id="loc_and_complexity",
        title=f"File LOC Caps (<={max_file_loc} / UI <={max_ui_file_loc}) & McCabe C901 (<={max_complexity})",
        category="static",
        passed=passed,
        summary=(
            f"All files within LOC caps and C901 <= {max_complexity} ({complexity_engine})"
            if passed
            else (
                f"{len(oversized_all)} file(s) >{max_file_loc} LOC, "
                f"{len(oversized_ui)} UI file(s) >{max_ui_file_loc} LOC, "
                f"{len(c901_findings)} function(s) C901 >{max_complexity}"
            )
        ),
        findings=tuple(findings),
        metrics={
            "oversized_global": oversized_all,
            "oversized_ui": oversized_ui,
            "c901_count": len(c901_findings),
            "complexity_engine": complexity_engine,
        },
    )


def run_all_ast_gates(
    src_root: Path = SRC_ROOT,
    *,
    repo_root: Path = REPO_ROOT,
) -> tuple[GateResult, ...]:
    """Execute all 5 modular AST & redundancy governance gates."""
    return (
        check_ssot_symbols(src_root),
        check_no_inline_qss_and_scattered_hex(src_root),
        check_qss_role_coverage(src_root),
        check_ast_function_clones(src_root),
        check_isolation_and_security(src_root),
        check_loc_and_complexity(src_root, repo_root=repo_root),
    )


def format_actionable_findings(results: Sequence[GateResult], *, max_per_gate: int = 25) -> list[str]:
    """Format failing gate findings as `[RULE] file:line -> exact 1-line fix instruction`."""
    lines: list[str] = []
    for res in results:
        if not res.findings:
            continue
        for finding in res.findings[:max_per_gate]:
            lines.append(finding.format_actionable())
        if len(res.findings) > max_per_gate:
            rem = len(res.findings) - max_per_gate
            lines.append(f"[{res.gate_id.upper()}] ... +{rem} additional finding(s) omitted; see scorecard JSON.")
    return lines


__all__ = [
    "ALLOWED_CROSS_PANEL_EDGES",
    "BANNED_DUPLICATE_PALETTE_SYMBOLS",
    "BANNED_LEGACY_PALETTE_FILES",
    "CLONE_MIN_STATEMENTS",
    "DARK_CANVAS_HEX_BANLIST",
    "MAX_DYNAMIC_QSS_ALLOWLIST",
    "MAX_FILE_LOC",
    "MAX_MCCABE_COMPLEXITY",
    "MAX_UI_FILE_LOC",
    "REPO_ROOT",
    "SRC_ROOT",
    "SSOT_AT_MOST_ONE",
    "SSOT_EXACT_ONE",
    "GateFinding",
    "GateResult",
    "check_ast_function_clones",
    "check_isolation_and_security",
    "check_loc_and_complexity",
    "check_no_inline_qss_and_scattered_hex",
    "check_qss_role_coverage",
    "check_ssot_symbols",
    "format_actionable_findings",
    "iter_python_files",
    "run_all_ast_gates",
]
