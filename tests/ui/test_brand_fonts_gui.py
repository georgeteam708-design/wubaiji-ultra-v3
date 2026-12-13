"""Confirm the faces that Qt actually uses after the application stylesheet is active."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QFontMetricsF, QTextLayout
from PySide6.QtWidgets import QApplication, QLabel, QMenu

from wubaiji.ui.theme import fonts
from wubaiji.ui.theme.fonts import current_brand_face, font_glyph_runs, install_brand_fonts, is_brand_face
from wubaiji.ui.theme.painting import mono_font, ui_font
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet
from wubaiji.ui.theme.tokens import BRAND_BUNDLED_FAMILIES, BRAND_BUNDLED_FAMILY, BRAND_FAMILIES

pytestmark = pytest.mark.gui


def _assert_glyphs(font: QFont, text: str, *, bold: bool = False) -> None:
    layout = QTextLayout(text, font)
    layout.beginLayout()
    layout.createLine().setLineWidth(800)
    layout.endLayout()
    runs = layout.glyphRuns()
    assert runs
    for run in runs:
        assert run.rawFont().familyName() in BRAND_BUNDLED_FAMILIES
        assert run.rawFont().styleName() == ("Bold" if bold else "Medium")
        assert run.rawFont().weight() == (700 if bold else 500)
        assert 0 not in run.glyphIndexes()


def test_resolved_brand_glyphs_and_repeat_registration(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    old_font = gui.font()
    previous = current_brand_face(gui)
    text = "雾白纪 舞臺佈置 设备库 圆弧 確認 LED 0123456789 05:08.075"
    label = QLabel(text)
    menu = QMenu(label)
    try:
        chosen = install_brand_fonts(gui)
        assert chosen.family == QFontInfo(gui.font()).family()
        assert chosen.style == QFontInfo(gui.font()).styleName()
        assert chosen == current_brand_face(gui)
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
        menu.ensurePolished()
        if chosen.is_brand:
            for f in (gui.font(), label.font(), menu.font(), ui_font(bold=True), mono_font()):
                runs = font_glyph_runs(f)
                assert runs
                assert all(is_brand_face(name, style) and missing == 0 for name, style, missing in runs)
        else:
            assert chosen.bundled
            assert chosen.path is not None
            assert chosen.path.name == "ChillRoundGothic_Medium.otf"
            assert chosen.style == "Medium"
            for f in (gui.font(), label.font(), menu.font()):
                _assert_glyphs(f, text)
                assert not set(f.families()).intersection(BRAND_FAMILIES)
            for size in (9, 10, 11):
                for bold in (False, True):
                    font = ui_font(size, bold=bold)
                    _assert_glyphs(font, text, bold=bold)
                    # Qt's bold() is true for any weight above Normal, including Medium.
                    assert QFontInfo(font).weight() == (QFont.Weight.Bold if bold else QFont.Weight.Medium)
                    metrics = QFontMetricsF(mono_font(size, bold=bold))
                    assert len({metrics.horizontalAdvance(digit) for digit in "0123456789"}) == 1
    finally:
        label.close()
        gui.setFont(old_font)
        gui.setProperty("_wubaiji_brand_face", previous)


def test_verified_style_survives_qss_and_custom_painting(gui: QApplication) -> None:
    """Exercise style propagation with a local control face, without proprietary test assets."""
    previous = current_brand_face(gui)
    old_font = gui.font()
    widget = QLabel("设备库")
    widget.setProperty("role", "readout")
    try:
        install_brand_fonts(gui)
        name = "Microsoft YaHei UI"
        family, style = (name, "Light") if "Light" in QFontDatabase.styles(name) else (BRAND_BUNDLED_FAMILY, "Medium")
        control = QFontDatabase.font(family, style, 10)
        control.setStyleName(style)
        gui.setFont(control)
        expected = font_glyph_runs(control)
        assert expected
        assert all(missing == 0 for _, _, missing in expected)
        face = fonts.BrandFaceInfo(family, None, True, False, style, int(QFontInfo(control).weight()))
        gui.setProperty("_wubaiji_brand_face", face)
        apply_master_stylesheet(widget)
        widget.ensurePolished()
        for font in (widget.font(), ui_font(bold=True), ui_font(weight=QFont.Weight.DemiBold), mono_font(bold=True)):
            assert font.families()[0] == family
            assert font_glyph_runs(font) == expected
    finally:
        widget.close()
        gui.setFont(old_font)
        gui.setProperty("_wubaiji_brand_face", previous)


@pytest.mark.parametrize("variant", ["warm_ivory", "rhine_dark"])
def test_two_real_weights_for_controls_and_painters(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch, variant: str
) -> None:
    """Force only the fallback choice, even on workstations with a licensed 85W face."""
    monkeypatch.setattr(fonts, "select_brand_face", lambda *_args, **_kwargs: None)
    previous = current_brand_face(gui)
    old_font = gui.font()
    text = "雾白纪  森屿庭  Clip 08 流光溢彩 00:17:38.625"
    try:
        face = install_brand_fonts(gui)
        assert face.family in BRAND_BUNDLED_FAMILIES
        assert face.weight == 500
        body = QLabel(text)
        title = QLabel(text, body)
        title.setProperty("role", "card-title")
        readout = QLabel(text, body)
        readout.setProperty("role", "readout")
        apply_master_stylesheet(body, variant=variant)
        for label in (body, title, readout):
            label.ensurePolished()
        for font in (gui.font(), body.font(), ui_font(), mono_font(), ui_font(weight=QFont.Weight.Normal)):
            _assert_glyphs(font, text)
        for font in (
            title.font(),
            readout.font(),
            ui_font(bold=True),
            mono_font(bold=True),
            ui_font(weight=QFont.Weight.DemiBold),
        ):
            _assert_glyphs(font, text, bold=True)
        body.close()
    finally:
        gui.setFont(old_font)
        gui.setProperty("_wubaiji_brand_face", previous)
