"""Dependency boundaries for AI, audio, and video infrastructure."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_zero_forbidden_imports_across_ai_audio_video() -> None:
    forbidden_roots = {
        "PySide6",
        "PyQt6",
        "PySide6QtAds",
        "superqt",
        "http",
        "urllib",
        "pygame",
        "ctypes",
        "librosa",
        "numba",
        "llvmlite",
        "pyqtgraph",
    }
    pkg_dirs = [
        REPO_ROOT / "src" / "wubaiji" / "infrastructure" / "ai",
        REPO_ROOT / "src" / "wubaiji" / "infrastructure" / "audio",
        REPO_ROOT / "src" / "wubaiji" / "infrastructure" / "video",
    ]
    scanned = 0
    for pkg_dir in pkg_dirs:
        for py_file in sorted(pkg_dir.rglob("*.py")):
            scanned += 1
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        assert top not in forbidden_roots, f"Forbidden import {alias.name} in {py_file}"
                        assert not alias.name.startswith("wubaiji.ui"), f"UI import in {py_file}"
                        if py_file.parent.name == "video":
                            assert top != "subprocess", f"subprocess forbidden in video exporter: {py_file}"
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    assert top not in forbidden_roots, f"Forbidden import-from {node.module} in {py_file}"
                    assert not node.module.startswith("wubaiji.ui"), f"UI import-from in {py_file}"
                    if py_file.parent.name == "video":
                        assert top != "subprocess", f"subprocess forbidden in video exporter: {py_file}"
    assert scanned >= 12
