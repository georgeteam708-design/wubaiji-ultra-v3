"""Native construction palette signals and scene-catalog coverage."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLineEdit, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY, load_builtin_device_cards
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder
from wubaiji.ui.shell._world_palette import WorldPalette
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui

_PLACEABLE = ("projector", "wall", "waterscreen_arc", "fill")
_BRUSHES = ("land", "water", "house", "village", "bridge", "tree", "erase")


@pytest.fixture
def palette(gui: QApplication) -> Iterator[WorldPalette]:
    host = QWidget()
    host.resize(1000, 150)
    bar = WorldPalette(host)
    apply_master_stylesheet(host)
    bar.resize(bar.sizeHint())
    host.show()
    gui.processEvents()
    try:
        yield bar
    finally:
        host.close()
        host.deleteLater()
        gui.processEvents()


def _button(bar: WorldPalette, key: str) -> QAbstractButton:
    button = bar.findChild(QAbstractButton, f"world_{key}")
    assert button is not None
    return button


def _events(bar: WorldPalette) -> list[str]:
    events: list[str] = []
    bar.selected.connect(events.append)
    bar.cancelled.connect(lambda: events.append("cancelled"))
    return events


def _checked(bar: WorldPalette) -> list[str]:
    return [key for key in (*_PLACEABLE, "scene_model") if _button(bar, key).isChecked()]


def _right_press(widget: QWidget) -> None:
    pos = QPointF(3, 3)
    right = Qt.MouseButton.RightButton
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress, pos, widget.mapToGlobal(pos), right, right, Qt.KeyboardModifier.NoModifier
    )
    QApplication.sendEvent(widget, event)


def test_replace_toggle_and_silent_host_reset(palette: WorldPalette) -> None:
    events = _events(palette)
    for key in _PLACEABLE:
        button = _button(palette, key)
        assert button.accessibleName() == AUXILIARY_BY_KEY[key].label
        button.click()
        assert _checked(palette) == [key]
        assert "点击场景放置" in _button(palette, "fold").accessibleDescription()
        assert "右键取消" in _button(palette, "fold").accessibleDescription()
    _button(palette, "fill").click()
    assert not _checked(palette)
    _button(palette, "projector").click()
    palette.clear_selection()
    palette.clear_selection()
    assert not _checked(palette)
    assert events == [*_PLACEABLE, "cancelled", "projector"]


@pytest.mark.parametrize("target", ["wall", "fill", "fold", ""])
def test_right_press_cancels_once_even_over_another_button(palette: WorldPalette, target: str) -> None:
    events = _events(palette)
    _button(palette, "wall").click()
    widget = _button(palette, target) if target else palette
    _right_press(widget)
    _right_press(widget)
    assert events == ["wall", "cancelled"]
    assert not _checked(palette)


def test_model_is_an_import_action_even_when_switching_from_placement(palette: WorldPalette) -> None:
    events = _events(palette)
    assert AUXILIARY_BY_KEY["scene_model"].op == "import_prompt"
    _button(palette, "fill").click()
    model = _button(palette, "scene_model")
    model.click()
    model.click()
    assert not _checked(palette)
    assert events == ["fill", "cancelled", "scene_model", "scene_model"]
    assert not _button(palette, "fold").accessibleDescription()


@pytest.mark.parametrize("width", [296, 460, 780, 880, 980])
def test_fold_and_restore_with_selection(gui: QApplication, palette: WorldPalette, width: int) -> None:
    events = _events(palette)
    palette.resize(width, 124)
    gui.processEvents()
    assert palette.width() == width
    assert palette.height() <= 124
    tools = [_button(palette, key) for key in (*_PLACEABLE, "scene_model")]
    for button in tools:
        assert button.isVisible()
        assert button.width() >= 44
        assert button.height() >= 44
        assert palette.rect().contains(button.geometry())
    assert all(a.geometry().right() < b.geometry().left() for a, b in pairwise(tools))
    height = palette.height()
    _button(palette, "waterscreen_arc").click()
    fold = _button(palette, "fold")
    fold.click()
    gui.processEvents()
    assert palette.height() < height
    assert all(tool.isHidden() for tool in tools)
    assert fold.text() == "展开"
    assert "右键取消" in fold.accessibleDescription()
    fold.click()
    gui.processEvents()
    assert all(tool.isVisible() for tool in tools)
    assert palette.height() == height
    assert _checked(palette) == ["waterscreen_arc"]
    _right_press(fold)
    assert events == ["waterscreen_arc", "cancelled"]


def test_catalog_requests_match_real_undoable_scene_rows(palette: WorldPalette) -> None:
    events = _events(palette)
    with ScenarioHarness(load_builtins=False) as harness:
        vm = Scene3DViewModel(harness.ctx)
        session = harness.ctx.session
        try:
            for key in _PLACEABLE:
                before = session.document
                _button(palette, key).click()
                assert session.document is before
                row = vm.spawn_component_card(events.pop())
                assert row is not None
                palette.clear_selection()
                env = session.document.substores.engine3d_state
                entries = env.virtual_fill_points if key == "fill" else env.scene_assets
                assert entries[-1]["component"] == key
                assert entries[-1]["id"] == row.item_id
                assert harness.ctx.commands.undo() is not None
                assert session.document.substores.engine3d_state == before.substores.engine3d_state
            assert not harness.dmx.sent_frames
        finally:
            vm.close()


@pytest.mark.parametrize("width", [620, 980])
def test_pages_cancel_previous_tool_and_keep_compact_brush_row(
    gui: QApplication, palette: WorldPalette, width: int
) -> None:
    events = _events(palette)
    palette.resize(width, 112)
    _button(palette, "wall").click()
    _button(palette, "page_terrain").click()
    gui.processEvents()
    assert palette.page == "terrain"
    assert not _checked(palette)
    assert events == ["wall", "cancelled"]
    brushes = [_button(palette, f"brush:{key}") for key in _BRUSHES]
    for tool in brushes:
        assert tool.isVisible()
        assert tool.width() >= 76
        assert palette.rect().contains(tool.geometry())
        tool.click()
        assert [b for b in brushes if b.isChecked()] == [tool]
    assert events[2:] == [f"brush:{key}" for key in _BRUSHES]
    _button(palette, "fold").click()
    assert palette.height() == 38
    palette.show_page("devices")
    gui.processEvents()
    assert events[-1] == "cancelled"
    assert palette.height() == 112
    assert palette.width() == width
    assert all(b.isHidden() for b in brushes)
    palette.show_page("stage")
    assert events.count("cancelled") == 2
    assert _button(palette, "wall").isVisible()


def _visible_devices(bar: WorldPalette) -> list[QAbstractButton]:
    return [
        button
        for button in bar.findChildren(QAbstractButton)
        if button.objectName().startswith("world_fixture:") and button.isVisible()
    ]


def test_device_paging_and_filtering_bound_widget_count(gui: QApplication) -> None:
    profiles = tuple(FixtureProfile(id=f"desk-{i}", name=f"舞台光束 {i}") for i in range(2000))
    with ScenarioHarness(initial_document=ProjectDocument(fixture_profiles=profiles), load_builtins=False) as h:
        bar = WorldPalette(ctx=h.ctx)
        apply_master_stylesheet(bar)
        bar.resize(620, 112)
        bar.show()
        try:
            events = _events(bar)
            bar.show_page("devices")
            gui.processEvents()
            first = _visible_devices(bar)
            assert len(first) == 3
            assert len(bar.findChildren(QAbstractButton)) < 32
            _button(bar, "devices_next").click()
            assert _visible_devices(bar)[0].objectName() == "world_fixture:desk-3"
            pos = QPointF(12, 12)
            wheel = QWheelEvent(
                pos,
                bar.mapToGlobal(pos),
                QPoint(),
                QPoint(0, 120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.ScrollUpdate,
                False,
            )
            QApplication.sendEvent(bar, wheel)
            assert _visible_devices(bar)[0].objectName() == "world_fixture:desk-0"
            edit = bar.findChild(QLineEdit, "world_device_filter")
            assert edit is not None
            # 11 results fill three pages and part of the last page.
            edit.setText("desk-190")
            for _ in range(3):
                _button(bar, "devices_next").click()
            assert _visible_devices(bar)[-1].objectName() == "world_fixture:desk-1909"
            _button(bar, "devices_previous").click()
            assert _visible_devices(bar)[0].objectName() == "world_fixture:desk-1905"
            edit.setText("光束 DESK-1634")
            assert len(_visible_devices(bar)) == 1
            _button(bar, "fixture:desk-1634").click()
            assert events == ["fixture:desk-1634"]
            edit.clear()
            assert _button(bar, "fixture:desk-1634").isChecked()
            edit.setText("不存在的设备")
            assert events == ["fixture:desk-1634", "cancelled"]
            assert not _visible_devices(bar)
            edit.clear()
            assert _visible_devices(bar)[0].objectName() == "world_fixture:desk-0"
            assert not h.ctx.session.is_dirty
        finally:
            bar.close()
            bar.deleteLater()
            gui.processEvents()


def test_builtin_remains_placeable_after_first_profile_creation(gui: QApplication) -> None:
    with ScenarioHarness(load_builtins=False) as h:
        bar = WorldPalette(ctx=h.ctx)
        bar.resize(980, 112)
        bar.show()
        try:
            bar.show_page("devices")
            gui.processEvents()
            source = bar.findChild(QComboBox, "world_device_group")
            assert source is not None
            source.setCurrentIndex(source.findData("内置"))
            events = _events(bar)
            card = load_builtin_device_cards()[0]
            key = f"fixture:{card.card_id}"
            _button(bar, key).click()
            builder = WorldBuilder(h.ctx)
            builder.place(events[-1], ((0.0, 1.0, 0.0),))
            assert _button(bar, key).isChecked()
            assert events == [key]
            assert len([b for b in _visible_devices(bar) if b.objectName() == f"world_{key}"]) == 1
            source.setCurrentIndex(source.findData("工程"))
            assert _visible_devices(bar) == [_button(bar, key)]
            h.ctx.session.new_project()
            assert not _visible_devices(bar)
            assert events == [key, "cancelled"]
        finally:
            bar.close()
            bar.deleteLater()
            gui.processEvents()
