"""Global pytest configuration for Wubaiji ULTRA.

Pure unit and contract tests run without instantiating Qt or QApplication.
GUI tests must explicitly opt into the ``gui`` (or ``qapp``/``qtbot``) fixture.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def gui_app() -> Iterator[QApplication]:
    """Opt-in session QApplication with isolated QSettings (never autouse)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")

    from PySide6.QtCore import QCoreApplication, QSettings, Qt
    from PySide6.QtWidgets import QApplication

    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

    settings_dir = tempfile.mkdtemp(prefix="wubaiji_pytest_qsettings_")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, settings_dir)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.SystemScope, settings_dir)

    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        yield existing
        return

    app = QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def gui(gui_app: QApplication) -> QApplication:
    """Opt-in per-test GUI fixture exposing the shared QApplication."""
    return gui_app
