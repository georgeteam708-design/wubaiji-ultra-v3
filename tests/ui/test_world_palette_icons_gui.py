"""Check the world builder's compact and high-DPI tool artwork on Qt's Windows platform."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from wubaiji.ui.panels.scene3d.cards import build_device_card_pixmap
from wubaiji.ui.panels.scene3d.catalog import load_builtin_device_cards
from wubaiji.ui.shell._world_palette_icons import device_miniature, paint_tool_icon

pytestmark = [pytest.mark.gui, pytest.mark.usefixtures("gui")]

_PAGES = ("stage", "devices", "terrain")
_TOOLS = ("projector", "wall", "waterscreen_arc", "fill", "scene_model")
_BRUSHES = ("land", "water", "house", "village", "bridge", "tree", "erase")
_ICONS = (*_PAGES, *_TOOLS, *(f"brush:{brush}" for brush in _BRUSHES))


def _icon(key: str, side: int, dpr: float, *, active: bool = False) -> QImage:
    size = round((side + 16) * dpr)
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as p:
        paint_tool_icon(p, key, QRectF(0, 8, side + 16, side), active)
    return image


@pytest.mark.parametrize("dpr", [1.0, 1.75])
@pytest.mark.parametrize("side", [18, 28, 42])
def test_miniatures_are_distinct_and_centered(side: int, dpr: float) -> None:
    seen: set[bytes] = set()
    for key in _ICONS:
        image = _icon(key, side, dpr)
        pixels = bytes(image.constBits())
        assert pixels not in seen, key
        seen.add(pixels)
        assert image != _icon(key, side, dpr, active=True), key
        assert image == _icon(key, side, dpr), key
        bounds = image.createAlphaMask()
        margin = round(8 * dpr)
        area = 0
        for y in range(bounds.height()):
            for x in range(bounds.width()):
                if bounds.pixelIndex(x, y):
                    assert margin <= x < bounds.width() - margin, key
                    assert margin <= y < bounds.height() - margin, key
                    area += 1
        assert area > (side * dpr) ** 2 * 0.1, key


@pytest.mark.parametrize("dpr", [1.0, 1.75])
@pytest.mark.parametrize("side", [18, 28, 42])
@pytest.mark.parametrize("active", [False, True])
def test_miniatures_keep_green_cyan_and_blue_out_of_the_palette(side: int, dpr: float, active: bool) -> None:
    margin = round(8 * dpr)
    for key in _ICONS:
        image = _icon(key, side, dpr, active=active)
        visible = cool = 0
        for y in range(margin, image.height() - margin):
            for x in range(margin, image.width() - margin):
                color = image.pixelColor(x, y)
                alpha = color.alpha()
                # Weight translucent beams by coverage. Near-neutral edges have unstable hue.
                visible += alpha
                if alpha and color.hsvSaturation() >= 48 and 85 <= color.hsvHue() <= 255:
                    cool += alpha
        assert visible > 0, key
        assert cool / visible <= 0.02, f"{key} has {cool / visible:.1%} green, cyan or blue coverage"


def test_unillustrated_profiles_use_a_common_device_glyph() -> None:
    assert _icon("fixture:alpha", 28, 1) == _icon("fixture:beta", 28, 1) == _icon("devices", 28, 1)


def test_shelf_keeps_library_preview_and_badge_shape_without_tinting_the_original() -> None:
    card = next(card for card in load_builtin_device_cards() if card.status_badge == "实景")
    source = build_device_card_pixmap(card)
    original = source.toImage()
    result = device_miniature(source)
    assert device_miniature(source).cacheKey() == result.cacheKey()
    assert original == build_device_card_pixmap(card).toImage()
    preview = result.toImage()
    assert preview != original
    assert preview.createAlphaMask() == original.createAlphaMask()
    shades = set()
    for y in range(preview.height()):
        for x in range(preview.width()):
            color = preview.pixelColor(x, y)
            if color.alpha() == 255:
                assert color.red() >= color.green() >= color.blue()
                shades.add(color.red())
    assert len(shades) >= 16
