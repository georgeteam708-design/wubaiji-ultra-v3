"""Confirm the faces that Qt actually uses after the application stylesheet is active."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QFontDatabase, QFontInfo, QTextLayout
from PySide6.QtWidgets import QApplication, QLabel

from wubaiji.ui.theme.fonts import install_brand_fonts
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet
from wubaiji.ui.theme.tokens import BRAND_BUNDLED_FAMILY

pytestmark = pytest.mark.gui


def test_resolved_brand_glyphs_and_repeat_registration(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    old_font = gui.font()
    text = "雾白纪 舞臺佈置 圆弧 確認 LED 0123456789"
    label = QLabel(text)
    try:
        chosen = install_brand_fonts(gui)
        assert chosen.family == QFontInfo(gui.font()).family()
        calls: list[str] = []
        register = QFontDatabase.addApplicationFont

        def track_registration(path: str) -> int:
            calls.append(path)
            return register(path)

        monkeypatch.setattr(QFontDatabase, "addApplicationFont", track_registration)
        assert install_brand_fonts(gui) == chosen
        assert not calls
        apply_master_stylesheet(label)
        label.ensurePolished()
        if not chosen.is_brand:
            assert chosen.bundled
            assert chosen.family.startswith(BRAND_BUNDLED_FAMILY)
            layout = QTextLayout(text, label.font())
            layout.beginLayout()
            layout.createLine().setLineWidth(800)
            layout.endLayout()
            runs = layout.glyphRuns()
            assert runs
            assert all(run.rawFont().familyName().startswith(BRAND_BUNDLED_FAMILY) for run in runs)
            assert all(0 not in run.glyphIndexes() for run in runs)
    finally:
        label.close()
        gui.setFont(old_font)
