"""Native construction palette signals and scene-catalog coverage."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence, QMouseEvent, QShortcut, QWheelEvent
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


def _key(target: QWidget, key: Qt.Key, text: str = "") -> None:
    for event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QApplication.sendEvent(target, QKeyEvent(event_type, key, Qt.KeyboardModifier.NoModifier, text))


def test_slot_keys_switch_tools_without_typing_into_the_scene(gui: QApplication, palette: WorldPalette) -> None:
    events = _events(palette)
    anchor = _button(palette, "page_stage")
    anchor.setFocus()
    gui.processEvents()
    _key(anchor, Qt.Key.Key_1, "1")
    _key(anchor, Qt.Key.Key_3, "3")
    assert events == ["projector", "waterscreen_arc"]
    assert _checked(palette) == ["waterscreen_arc"]
    _key(anchor, Qt.Key.Key_Slash, "/")
    assert palette.page == "devices"
    edit = palette.findChild(QLineEdit, "world_device_filter")
    assert edit is not None
    assert edit.hasFocus()
    _key(edit, Qt.Key.Key_2, "2")
    _key(edit, Qt.Key.Key_Slash, "/")
    assert edit.text() == "2/"
    assert events == ["projector", "waterscreen_arc", "cancelled"]
    _key(edit, Qt.Key.Key_Escape)
    assert not edit.text()
    first = _visible_devices(palette)[0]
    _key(edit, Qt.Key.Key_Return)
    assert first.isChecked()
    assert first.hasFocus()
    assert events[-1] == first.objectName().removeprefix("world_")
    _key(first, Qt.Key.Key_1, "1")
    assert events[-1] == "cancelled"


def test_arrow_focus_wraps_without_starting_placement(gui: QApplication, palette: WorldPalette) -> None:
    events = _events(palette)
    palette.show_page("terrain")
    gui.processEvents()
    first = _button(palette, "brush:land")
    first.setFocus()
    _key(first, Qt.Key.Key_Left)
    last = _button(palette, "brush:erase")
    assert last.hasFocus()
    assert not events
    _key(last, Qt.Key.Key_Right)
    assert first.hasFocus()
    _key(first, Qt.Key.Key_Return)
    assert events == ["brush:land"]
    _key(first, Qt.Key.Key_7, "7")
    assert last.isChecked()
    assert events[-1] == "brush:erase"
    _button(palette, "fold").click()
    _key(_button(palette, "fold"), Qt.Key.Key_1, "1")
    assert events == ["brush:land", "brush:erase"]


@pytest.mark.parametrize("width", [296, 440, 559, 560, 620, 739, 740, 980])
def test_filters_are_reachable_and_stable_when_empty(gui: QApplication, palette: WorldPalette, width: int) -> None:
    palette.resize(width, palette.height())
    palette.show_page("devices")
    gui.processEvents()
    edit = palette.findChild(QLineEdit, "world_device_filter")
    origin = palette.findChild(QComboBox, "world_device_group")
    assert edit is not None
    assert origin is not None
    assert edit.isVisible()
    assert origin.isVisible()
    assert edit.width() >= 100
    assert palette.height() == (145 if width < 560 else 112)
    y = edit.mapTo(palette, QPoint()).y()
    origin.setCurrentIndex(origin.findData("工程"))
    edit.setText("找不到的灯")
    gui.processEvents()
    assert not _visible_devices(palette)
    assert edit.mapTo(palette, QPoint()).y() == y
    reset = _button(palette, "devices_reset")
    assert reset.isVisible()
    reset.click()
    gui.processEvents()
    assert not edit.text()
    assert not origin.currentData()
    assert _visible_devices(palette)
    assert not reset.isVisibleTo(palette)
    assert edit.mapTo(palette, QPoint()).y() == y


def test_reveal_paged_device_and_anchor_across_folded_resize(gui: QApplication, palette: WorldPalette) -> None:
    events = _events(palette)
    palette.resize(980, 112)
    _button(palette, "quick_search").click()
    gui.processEvents()
    button = _visible_devices(palette)[-1]
    key = button.objectName().removeprefix("world_")
    label = button.accessibleName()
    button.click()
    _key(button, Qt.Key.Key_PageDown)
    assert not any(b.isChecked() for b in _visible_devices(palette))
    status = _button(palette, "current")
    assert label in status.accessibleDescription()
    status.click()
    assert _button(palette, key).isChecked()
    fold = _button(palette, "fold")
    fold.click()
    palette.resize(296, 38)
    gui.processEvents()
    assert palette.height() == 38
    assert label in fold.accessibleDescription()
    fold.click()
    gui.processEvents()
    assert _visible_devices(palette) == [_button(palette, key)]
    assert _button(palette, key).isChecked()
    assert events == [key]
    palette.clear_selection()
    assert not status.accessibleDescription()
    assert events == [key]


def test_viewport_keys_respect_text_editors_hidden_bar_and_custom_bindings(
    gui: QApplication, palette: WorldPalette
) -> None:
    events = _events(palette)
    host = palette.window()
    viewport = QWidget(host)
    viewport.show()
    viewport.setFocus()
    primary = QShortcut(QKeySequence("1"), host)
    primary.activated.connect(lambda: events.append("host"))
    gui.processEvents()
    _key(viewport, Qt.Key.Key_1, "1")
    _key(viewport, Qt.Key.Key_2, "2")
    assert events == ["host", "wall"]
    repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_2, Qt.KeyboardModifier.NoModifier, "2", True)
    QApplication.sendEvent(viewport, repeat)
    assert events == ["host", "wall"]
    other = QLineEdit(host)
    other.show()
    other.setFocus()
    _key(other, Qt.Key.Key_3, "3")
    _key(other, Qt.Key.Key_Slash, "/")
    assert other.text() == "3/"
    assert palette.page == "stage"
    viewport.setFocus()
    _key(viewport, Qt.Key.Key_Slash, "/")
    assert palette.page == "devices"
    viewport.setFocus()
    first = _visible_devices(palette)[0].objectName()
    _key(viewport, Qt.Key.Key_PageDown)
    assert _visible_devices(palette)[0].objectName() != first
    palette.hide()
    _key(viewport, Qt.Key.Key_2, "2")
    assert events == ["host", "wall", "cancelled"]
