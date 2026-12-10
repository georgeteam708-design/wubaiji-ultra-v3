"""Smoke tests verifying the clean scaffold, Rust extension, and Qt-free unit boundary."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import _wubaiji_core
import wubaiji
import wubaiji.application
import wubaiji.infrastructure
import wubaiji.plugins


@pytest.mark.unit
def test_package_markers_import_without_qt() -> None:
    assert wubaiji.__version__ == "3.0.0"
    assert wubaiji.application.__doc__
    assert wubaiji.infrastructure.__doc__
    assert wubaiji.plugins.__doc__

    # Verify in a clean interpreter that non-UI packages do not import Qt bindings.
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, wubaiji, wubaiji.application, wubaiji.infrastructure, wubaiji.plugins; "
                "assert 'PySide6' not in sys.modules; "
                "assert 'PyQt6' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


@pytest.mark.unit
def test_no_autouse_qapplication() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                f"import sys; sys.path.insert(0, {str(repo_root)!r}); "
                "import wubaiji, tests.conftest; "
                "from PySide6.QtWidgets import QApplication; "
                "assert QApplication.instance() is None, 'Unexpected autouse QApplication'"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr or probe.stdout


@pytest.mark.unit
def test_rust_core_extension_version() -> None:
    version = _wubaiji_core.core_version()
    assert isinstance(version, str)
    assert version == "0.1.0"
