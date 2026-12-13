"""Geometry and input targets of the controls over the native DX12 map picker."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import combinations

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, QSize
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QWidget

from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.ui.shell._world_home import WorldHome, raised
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


@pytest.fixture
def home(gui: QApplication) -> Iterator[WorldHome]:
    host = QWidget()
    host.resize(1020, 220)
    picker = WorldHome(host)
    picker.title = "雾白纪 · " + "滨水艺术节开幕演出彩排 2026 / " * 6 + "保留当前布置"
    picker.setGeometry(16, 12, 980, picker.heightForWidth(980))
    picker.select(WORLDS[0].key, notify=False)
    apply_master_stylesheet(host)
    raised(picker)
    host.show()
    gui.processEvents()
    try:
        yield picker
    finally:
        host.close()
        host.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gui.processEvents()


def _controls(home: WorldHome) -> tuple[QAbstractButton, ...]:
    return home.previous, home.next, home.free, home.start, home.open, home.engineering


def _target(home: WorldHome, button: QAbstractButton) -> QRect:
    bounds = QRect(button.mapTo(home, QPoint()), button.size())
    context = (home.size(), button.objectName(), bounds)
    assert button.isVisible(), context
    assert button.isEnabled(), context
    assert bounds.isValid(), context
    assert home.rect().contains(bounds), context
    hit = home.childAt(bounds.center())
    assert hit is not None, context
    assert hit is button or button.isAncestorOf(hit), context
    assert button.hitButton(button.rect().center()), context
    return bounds


def test_six_actions_are_reachable_on_both_sides_of_the_breakpoint(gui: QApplication, home: WorldHome) -> None:
    controls = _controls(home)
    assert len(set(controls)) == 6
    for width in (980, 900, 760, 759, 640, 480, 340, 760):
        height = home.heightForWidth(width)
        assert height == (92 if width >= 760 else 142)
        home.resize(width, height)
        gui.processEvents()
        assert home.size() == QSize(width, height)
        assert _controls(home) == controls
        # Include hidden descendants. A transparent or stale button must not intercept a stage pick.
        assert set(home.findChildren(QAbstractButton)) == set(controls)
        targets = [_target(home, button) for button in controls]
        for a, b in combinations(targets, 2):
            assert not a.intersects(b), (home.size(), a, b)


def test_native_selection_reuses_controls_and_keeps_map_images_out_of_the_overlay(
    gui: QApplication, home: WorldHome
) -> None:
    controls = _controls(home)
    for index, key in enumerate([*(world.key for world in WORLDS), "", WORLDS[0].key]):
        width = 340 if index % 2 else 980
        home.resize(width, home.heightForWidth(width))
        home.select(key, notify=False)
        gui.processEvents()
        assert home.key == key
        assert _controls(home) == controls
        assert set(home.findChildren(QAbstractButton)) == set(controls)
        for label in home.findChildren(QLabel):
            image = label.pixmap()
            assert image is None or image.isNull()
        frame = home.grab()
        assert not frame.isNull()
        logical = frame.deviceIndependentSize()
        assert abs(logical.width() - home.width()) <= 1
        assert abs(logical.height() - home.height()) <= 1
