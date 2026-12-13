"""Exercise the engineering controls as a child of the stage, without loading a renderer."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import combinations

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.ui.shell._world_engineering import EngineeringStrip
from wubaiji.ui.shell._world_home import raised
from wubaiji.ui.shell.registry import PANEL_SPECS_BY_ID
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui
type Stage = tuple[ScenarioHarness, EngineeringStrip]


@pytest.fixture
def stage(gui: QApplication) -> Iterator[Stage]:
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="夏夜 · " + "湖滨水舞联排 " * 5 + "终场"),
        fixtures=(
            FixtureInstance(id="a", def_id="rgb", name="西岸洗墙灯", universe=3, start_channel=123, pos_x=-125.0),
            FixtureInstance(id="b", def_id="spot", name="主舞台追光", universe=7, start_channel=23),
        ),
        fixture_profiles=(FixtureProfile(id="rgb", name="染色 RGB"), FixtureProfile(id="spot", name="切割 SPOT")),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        host = QWidget()
        host.resize(240, 1040)
        strip = EngineeringStrip(h.ctx, host)
        strip.setGeometry(12, 12, 196, 640)
        apply_master_stylesheet(host)
        raised(strip)
        host.show()
        gui.processEvents()
        try:
            yield h, strip
            assert not h.sent_dmx_frames()
        finally:
            host.close()
            host.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def test_selection_and_project_changes_refresh_text_and_painted_content(stage: Stage) -> None:
    h, strip = stage
    source = h.ctx.session.document
    assert source.metadata.name in strip.accessibleDescription()
    assert "西岸洗墙灯" not in strip.accessibleDescription()
    before = strip.grab().toImage()
    h.ctx.selection.set_fixtures(("a",))
    strip.refresh()
    selected = strip.accessibleDescription()
    for value in ("西岸洗墙灯", "染色 RGB", "U3 · 123", "-1.250"):
        assert value in selected
    first = strip.grab().toImage()
    assert first != before
    h.ctx.selection.set_fixtures(("b",))
    strip.refresh()
    changed = strip.accessibleDescription()
    assert "西岸洗墙灯" not in changed
    for value in ("主舞台追光", "切割 SPOT", "U7 · 023"):
        assert value in changed
    assert strip.grab().toImage() != first
    assert h.ctx.session.document is source
    h.ctx.session.new_project("空场")
    strip.refresh()
    assert "空场" in strip.accessibleDescription()
    assert "主舞台追光" not in strip.accessibleDescription()


def test_return_from_play_mode_shows_current_selection_before_next_tick(stage: Stage, gui: QApplication) -> None:
    h, strip = stage
    strip.hide()
    h.ctx.selection.set_fixtures(("b", "a"))
    gui.processEvents()
    assert "主舞台追光" not in strip.accessibleDescription()
    strip.show()
    for value in ("已选 2 台", "首台", "主舞台追光", "U7 · 023"):
        assert value in strip.accessibleDescription()


def _reach(strip: EngineeringStrip, button: QAbstractButton) -> QRect:
    target = QRect(button.mapTo(strip, QPoint()), button.size())
    assert strip.rect().contains(target), (button.objectName(), target, strip.size())
    assert min(target.width(), target.height()) >= 32
    assert strip.childAt(target.center()) is button
    assert button.hitButton(button.rect().center())
    assert button.isVisible()
    assert button.isEnabled()
    assert button.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert button.accessibleName()
    return target


def test_narrow_strip_routes_every_reachable_key_once_without_opening_windows(stage: Stage, gui: QApplication) -> None:
    h, strip = stage
    source = h.ctx.session.document
    assert strip.objectName() == "worldEngineering"
    assert not strip.isWindow()
    buttons = strip.findChildren(QAbstractButton)
    targets = {button.objectName().removeprefix("worldEngineering_"): button for button in buttons}
    assert len(targets) == len(buttons)
    assert targets.keys() == {
        "scene3d_objects",
        "scene3d_properties",
        "topview",
        "patch",
        "fixture_groups",
        "programmer",
        "timeline",
        "monitor",
    }
    assert targets.keys() <= PANEL_SPECS_BY_ID.keys()
    requests = QSignalSpy(strip.tool_requested)
    assert requests.isValid()
    windows = {w for w in gui.topLevelWidgets() if w.isVisible()}
    for height in (400, 510, 640, 851, 852, 1000, 400):
        strip.resize(196, height)
        gui.processEvents()
        assert strip.size() == QSize(196, height)
        bounds = [_reach(strip, button) for button in buttons]
        for a, b in combinations(bounds, 2):
            assert not a.intersects(b), (height, a, b)
        for panel_id, button in targets.items():
            index = requests.count()
            if height == 640:
                QTest.keyClick(button, Qt.Key.Key_Space)
            else:
                button.click()
            assert requests.count() == index + 1
            assert requests.at(index) == [panel_id]
        assert {w for w in gui.topLevelWidgets() if w.isVisible()} == windows
    assert h.ctx.session.document is source
    assert not h.ctx.selection.fixture_ids


def test_arrow_navigation_and_idle_refresh_keep_focus_without_polling(stage: Stage, gui: QApplication) -> None:
    _, strip = stage
    strip.resize(196, 400)
    gui.processEvents()
    buttons = strip.findChildren(QAbstractButton)
    first, right, below, *_ = sorted(buttons, key=lambda button: (button.y(), button.x()))
    requests = QSignalSpy(strip.tool_requested)
    first.setFocus()
    QTest.keyClick(first, Qt.Key.Key_Right)
    assert strip.window().focusWidget() is right
    QTest.keyClick(right, Qt.Key.Key_Left)
    assert strip.window().focusWidget() is first
    QTest.keyClick(first, Qt.Key.Key_Down)
    assert strip.window().focusWidget() is below
    for _ in range(100):
        strip.refresh()
    gui.processEvents()
    assert requests.count() == 0
    assert strip.findChildren(QAbstractButton) == buttons
    assert strip.window().focusWidget() is below
    assert not any(timer.isActive() for timer in strip.findChildren(QTimer))
