"""Task 1: Static Commercial Discipline & Zero-Legacy Regression Audit.

Programmatically verifies across `src/wubaiji/` and `pyproject.toml`:
- ZERO `PyQt6`, `QtWebEngine`, `QGraphicsView` (code), `render_lab`, `qascade_ce`
- ZERO legacy `engine3d.dll` (distinct from `wubaiji_engine3d.dll`), ZERO `window.lite.` (code)
- ZERO `http.client` / `urllib` in AI code
- ZERO `pygame`, `numba`, `llvmlite`, `librosa` in code AND runtime dependencies (`pyproject.toml`)
- ZERO silent bare `except:` or `except Exception: pass`
- ZERO cross-panel `getattr(..., "_priv")`
- ZERO files > 1,500 LOC in `src/wubaiji/`
- ZERO circular top-level module imports across `src/wubaiji/`
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_ROOT = _REPO_ROOT / "src" / "wubaiji"
_PYPROJECT_PATH = _REPO_ROOT / "pyproject.toml"
_MAX_LOC = 1500


def _iter_src_files() -> list[Path]:
    return sorted(_SRC_ROOT.rglob("*.py"))


def _docstring_line_ranges(tree: ast.AST) -> set[int]:
    """Collect line numbers belonging strictly to module/class/function docstrings."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                start = first.lineno
                end = first.end_lineno or start
                lines.update(range(start, end + 1))
    return lines


def _scan_import_node_for_legacy(
    node: ast.AST,
    rel: str,
    is_ai_module: bool,
    hits: dict[str, list[tuple[str, int, str]]],
) -> None:
    if isinstance(node, ast.Import):
        for alias in node.names:
            _record_legacy_module(alias.name, alias.name, rel, node.lineno, is_ai_module, hits)
    elif isinstance(node, ast.ImportFrom):
        mod = node.module or ""
        for alias in node.names:
            full = f"{mod}.{alias.name}" if mod else alias.name
            if alias.name == "QWebEngineView":
                hits["QtWebEngine"].append((rel, node.lineno, full))
            if "QGraphicsView" in full:
                hits["QGraphicsView"].append((rel, node.lineno, full))
            _record_legacy_module(full, mod or full, rel, node.lineno, is_ai_module, hits)


def _record_legacy_module(
    full_name: str,
    mod_prefix: str,
    rel: str,
    lineno: int,
    is_ai_module: bool,
    hits: dict[str, list[tuple[str, int, str]]],
) -> None:
    top = full_name.split(".")[0]
    for needle in ("PyQt6", "QtWebEngine", "render_lab", "qascade_ce"):
        if needle in full_name:
            hits[needle].append((rel, lineno, full_name))
    if top == "pygame":
        hits["pygame"].append((rel, lineno, full_name))
    if top in {"numba", "llvmlite", "librosa"}:
        hits["numba_llvmlite_librosa"].append((rel, lineno, full_name))
    if is_ai_module and (
        mod_prefix.startswith(("http.client", "urllib")) or full_name.startswith(("http.client", "urllib"))
    ):
        hits["ai_http_urllib"].append((rel, lineno, full_name))


def _scan_lines_for_legacy(
    text: str,
    rel: str,
    doc_lines: set[int],
    hits: dict[str, list[tuple[str, int, str]]],
) -> None:
    legacy_dll_re = re.compile(r"(?<![A-Za-z0-9_])engine3d\.dll\b")
    render_lab_re = re.compile(r"\brender_lab\b")
    qascade_ce_re = re.compile(r"\bqascade_ce\b")
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or lineno in doc_lines:
            continue
        if legacy_dll_re.search(line):
            hits["engine3d.dll"].append((rel, lineno, stripped))
        if "window.lite." in line:
            hits["window.lite."].append((rel, lineno, stripped))
        if "QGraphicsView" in line:
            hits["QGraphicsView"].append((rel, lineno, stripped))
        if render_lab_re.search(line):
            hits["render_lab"].append((rel, lineno, stripped))
        if qascade_ce_re.search(line):
            hits["qascade_ce"].append((rel, lineno, stripped))


@pytest.mark.e2e
def test_zero_forbidden_legacy_imports_and_patterns() -> None:
    hits: dict[str, list[tuple[str, int, str]]] = {
        "PyQt6": [],
        "QtWebEngine": [],
        "QGraphicsView": [],
        "render_lab": [],
        "qascade_ce": [],
        "engine3d.dll": [],
        "window.lite.": [],
        "ai_http_urllib": [],
        "pygame": [],
        "numba_llvmlite_librosa": [],
    }

    for path in _iter_src_files():
        rel = path.relative_to(_SRC_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))
        doc_lines = _docstring_line_ranges(tree)
        is_ai_module = "/ai/" in f"/{rel}" or path.name.startswith("ai_")
        for node in ast.walk(tree):
            _scan_import_node_for_legacy(node, rel, is_ai_module, hits)
        _scan_lines_for_legacy(text, rel, doc_lines, hits)

    violations = {k: v for k, v in hits.items() if v}
    assert not violations, f"Forbidden legacy regressions detected: {violations}"


@pytest.mark.e2e
def test_pyproject_runtime_dependencies_clean() -> None:
    data = tomllib.loads(_PYPROJECT_PATH.read_text(encoding="utf-8"))
    deps: list[str] = list(data.get("project", {}).get("dependencies", []))
    dep_names = {re.split(r"[<>=!~;\[\s]", d, maxsplit=1)[0].strip().lower() for d in deps}

    forbidden_runtime = {"pyqt6", "pyqt6-webengine", "pygame", "numba", "llvmlite", "librosa", "pandas"}
    leaked = sorted(dep_names & forbidden_runtime)
    assert not leaked, f"Forbidden legacy dependencies still declared in pyproject.toml: {leaked}"


@pytest.mark.e2e
def test_zero_silent_bare_except_and_zero_cross_panel_priv_getattr() -> None:
    silent_excepts: list[tuple[str, int, str]] = []
    cross_priv_getattrs: list[tuple[str, int, str]] = []

    for path in _iter_src_files():
        rel = path.relative_to(_SRC_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=str(path))

        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                is_bare = node.type is None
                is_pass_only = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
                if is_bare or (
                    is_pass_only and isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"}
                ):
                    label = ast.unparse(node.type) if node.type is not None else "bare"
                    silent_excepts.append((rel, node.lineno, label))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
            ):
                arg1 = node.args[1]
                if (
                    isinstance(arg1, ast.Constant)
                    and isinstance(arg1.value, str)
                    and arg1.value.startswith("_")
                    and not arg1.value.startswith("__")
                ):
                    target_expr = ast.unparse(node.args[0])
                    if (
                        target_expr not in {"self", "cls", "sys"}
                        and arg1.value != "_MEIPASS"
                        and rel.startswith("ui/panels/")
                    ):
                        cross_priv_getattrs.append((rel, node.lineno, ast.unparse(node)))

    assert not silent_excepts, f"Silent/bare except handlers found: {silent_excepts}"
    assert not cross_priv_getattrs, f"Private getattr(..., '_priv') inside ui/panels/: {cross_priv_getattrs}"


@pytest.mark.e2e
def test_zero_files_exceeding_1500_loc() -> None:
    oversized: list[tuple[str, int]] = []
    for path in _iter_src_files():
        loc = len(path.read_text(encoding="utf-8").splitlines())
        if loc > _MAX_LOC:
            oversized.append((path.relative_to(_REPO_ROOT).as_posix(), loc))
    assert not oversized, f"Files exceeding {_MAX_LOC} LOC ({len(oversized)}): {oversized}"


def _resolve_rel_module(cur_mod: str, is_pkg: bool, level: int, module: str | None) -> str:
    parts = cur_mod.split(".")
    if not is_pkg:
        parts = parts[:-1]
    if level > 1:
        parts = parts[: -(level - 1)]
    if module:
        parts.extend(module.split("."))
    return ".".join(parts)


def _collect_top_level_import_edges(mod: str, path: Path, modules: dict[str, Path]) -> set[str]:
    edges: set[str] = set()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    is_pkg = path.name == "__init__.py"
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules and alias.name != mod:
                    edges.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_rel_module(mod, is_pkg, node.level, node.module) if node.level else (node.module or "")
            matched_sub = False
            for alias in node.names:
                cand = f"{base}.{alias.name}" if base else alias.name
                if cand in modules and cand != mod:
                    edges.add(cand)
                    matched_sub = True
            if not matched_sub and base in modules and base != mod:
                edges.add(base)
    return edges


@pytest.mark.e2e
def test_zero_circular_imports() -> None:
    src_base = _REPO_ROOT / "src"
    modules: dict[str, Path] = {}
    for path in _iter_src_files():
        rel = path.relative_to(src_base).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        modules[".".join(parts)] = path

    graph: dict[str, set[str]] = {
        mod: _collect_top_level_import_edges(mod, path, modules) for mod, path in modules.items()
    }

    idx_counter = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    index_map: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    cycles: list[list[str]] = []

    def _strongconnect(v: str) -> None:
        nonlocal idx_counter
        index_map[v] = lowlink[v] = idx_counter
        idx_counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph.get(v, ()):
            if w not in index_map:
                _strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index_map[w])
        if lowlink[v] == index_map[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                cycles.append(sorted(comp))

    for mod_name in modules:
        if mod_name not in index_map:
            _strongconnect(mod_name)

    assert not cycles, f"Circular top-level imports detected: {cycles}"
