"""Stage HUD hit targets, keyboard navigation and compact high-DPI state changes."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from itertools import combinations, pairwise
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QAction, QImage, QKeyEvent, QMouseEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget
from tests.harness import ScenarioHarness

from wubaiji.app import discover_and_register_panels
from wubaiji.domain.enums import PlaybackState
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.infrastructure.world_weather import WEATHERS
from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY
from wubaiji.ui.shell._dx12_viewport_helpers import INPUT_POINTER_DOWN, INPUT_POINTER_UP, ViewportInputPacket
from wubaiji.ui.shell._world_commands import CommandDeck
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.registry import WorkspaceRegistry
from wubaiji.ui.shell.world import StageWorld

pytestmark = pytest.mark.gui


@pytest.fixture
def stage(gui: QApplication) -> Iterator[MainWindow]:
    clip = Clip(id="c", track_id="t", timing=ClipTiming(start_time=0, duration=30))
    document = ProjectDocument(tracks=(Track(id="t", clips=(clip,)),))
    # Register actual panel factories below without constructing unrelated network or AI adapters.
    with ScenarioHarness(initial_document=document, load_builtins=False) as harness:
        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, harness.ctx)
        window = MainWindow(harness.ctx, registry=registry)
        try:
            window.world.enter()
            window.show()
            window.activateWindow()
            gui.processEvents()
            yield window
            assert not harness.sent_dmx_frames()
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def _label(button: QAbstractButton, name: str) -> None:
    assert name
    assert button.text() == button.accessibleName() == name
    assert name in button.toolTip()


def _target(world: StageWorld, button: QAbstractButton) -> QRect:
    bounds = QRect(button.mapTo(world, QPoint()), button.size())
    context = (world.size(), button.objectName(), bounds)
    assert world.rect().contains(bounds), context
    assert min(bounds.width(), bounds.height()) >= 36, context
    assert button.focusPolicy() & Qt.FocusPolicy.TabFocus, context
    assert button.isEnabled(), context
    _label(button, button.text())
    for offset in (-12, 0, 12):
        point = button.rect().center() + QPoint(offset, 0)
        assert button.hitButton(point), context
        assert world.childAt(button.mapTo(world, point)) is button, context
    return bounds


def _check_stage_gaps(world: StageWorld, bounds: dict[str, QRect]) -> None:
    points = []
    for left, right in (("camera", "play"), ("stop", "file")):
        a, b = bounds[f"world_{left}"], bounds[f"world_{right}"]
        points.append(QPoint((a.right() + b.left()) // 2, a.center().y()))
    tabs = sorted((bounds[tab.objectName()] for tab in world.tabs.values()), key=lambda rect: rect.y())
    for a, b in pairwise(tabs):
        points.append(QPoint(a.center().x(), (a.bottom() + b.top()) // 2))
    for point in points:
        hit = world.childAt(point)
        assert hit is not None
        assert hit is world.view or world.view.isAncestorOf(hit), (world.width(), point, hit)


def test_resize_preserves_reachable_controls_and_stage_space(stage: MainWindow, gui: QApplication) -> None:
    world = stage.world
    top = world.top_keys
    assert set(top) == {"map", "file", "undo", "redo", "camera", "sky", "play", "stop", "exit"}
    assert set(world.tabs) == {"建造", "编排", "效果", "音乐", "控制"}
    for width in (1440, 730, 729, 480, 360, 1440):
        world.resize(width, 640)
        gui.processEvents()
        assert world.width() == width
        bar_width = min(872, width - 24)
        assert world.bar.geometry() == QRect((width - bar_width) // 2, 10, bar_width, 46)
        assert world.rail.geometry() == QRect(12, 195, 89, 250)
        assert world.view.geometry() == world.rect()
        for key, button in top.items():
            assert button.objectName() == f"world_{key}"
            assert button.isVisible() == (key not in {"undo", "redo"} or width >= 730)
        assert all(tab.isVisible() for tab in world.tabs.values())
        visible = [button for button in (*top.values(), *world.tabs.values()) if button.isVisible()]
        targets = {button.objectName(): _target(world, button) for button in visible}
        assert len(targets) == len(visible)
        for (first, a), (second, b) in combinations(targets.items(), 2):
            assert not a.intersects(b), (width, first, a, second, b)
        _check_stage_gaps(world, targets)


def _cycle(buttons: Sequence[QAbstractButton], forward: Qt.Key, backward: Qt.Key) -> None:
    buttons[0].setFocus()
    window = buttons[0].window()
    for key, route in ((forward, [*buttons[1:], buttons[0]]), (backward, reversed(buttons))):
        for expected in route:
            current = window.focusWidget()
            assert current is not None
            QTest.keyClick(current, key)
            assert window.focusWidget() is expected


def _deck(world: StageWorld, key: str) -> CommandDeck:
    assert QApplication.activePopupWidget() is None
    (deck,) = [item for item in world.findChildren(CommandDeck) if item.isVisible()]
    assert deck.objectName() == f"worldMenu_{key}"
    assert not deck.isWindow()
    assert deck.parentWidget() is world
    assert world.rect().contains(deck.geometry())
    assert deck.window().focusWidget() in deck.buttons
    return deck


def _open_menu(world: StageWorld, button: QAbstractButton, key: str) -> CommandDeck:
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Right if button in world.tabs.values() else Qt.Key.Key_Down)
    return _deck(world, key)


def _focused(deck: CommandDeck) -> QAbstractButton:
    current = deck.window().focusWidget()
    assert isinstance(current, QAbstractButton)
    assert current in deck.buttons
    assert current.isEnabled()
    return current


def _press(deck: CommandDeck, key: Qt.Key) -> None:
    QTest.keyClick(_focused(deck), key)
    assert QApplication.activePopupWidget() is None


def _closed(world: StageWorld) -> None:
    assert QApplication.activePopupWidget() is None
    assert not any(deck.isVisible() for deck in world.findChildren(CommandDeck))


def _branch(deck: CommandDeck, title: str) -> None:
    button = next(b for b in deck.buttons if b.text() == title and b.action.menu() is not None)
    button.setFocus()
    _press(deck, Qt.Key.Key_Right)
    assert deck.window().focusWidget() in deck.buttons


def _click(widget: QWidget, point: QPoint) -> None:
    pos = QPointF(point)
    left = Qt.MouseButton.LeftButton
    for kind, held in ((QEvent.Type.MouseButtonPress, left), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        event = QMouseEvent(kind, pos, widget.mapToGlobal(pos), left, held, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)


def _click_header(deck: CommandDeck, label: str) -> None:
    button = next(b for b in deck.findChildren(QAbstractButton) if b.isVisible() and b.accessibleName() == label)
    point = button.rect().center()
    assert deck.childAt(button.mapTo(deck, point)) is button
    _click(button, point)


def test_arrows_skip_hidden_controls_and_browsing_preserves_the_open_tool(stage: MainWindow, gui: QApplication) -> None:
    world = stage.world
    world.resize(480, 640)
    gui.processEvents()
    top = [button for button in world.top_keys.values() if button.isVisible()]
    _cycle(sorted(top, key=lambda b: b.mapTo(world, QPoint()).x()), Qt.Key.Key_Right, Qt.Key.Key_Left)
    _cycle(sorted(world.tabs.values(), key=lambda b: b.mapTo(world, QPoint()).y()), Qt.Key.Key_Down, Qt.Key.Key_Up)
    deck = _open_menu(world, world.tabs["编排"], "timeline")
    spec = stage.registry.get_spec("timeline")
    assert spec is not None
    timeline = next(button for button in deck.buttons if button.text() == spec.title)
    _click(timeline, timeline.rect().center())
    _closed(world)
    assert world.tool == "timeline"
    anchor = world.tabs["效果"]
    deck = _open_menu(world, anchor, "programmer")
    assert [name for name, tab in world.tabs.items() if tab.isChecked()] == ["编排"]
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)
    assert stage.focusWidget() is anchor
    assert world.tool == "timeline"
    assert [name for name, tab in world.tabs.items() if tab.isChecked()] == ["编排"]
    world.dismiss.click()
    assert [name for name, tab in world.tabs.items() if tab.isChecked()] == ["建造"]


def test_camera_menu_toggles_viewport_tools_without_moving_the_hud(stage: MainWindow) -> None:
    world = stage.world
    bounds = world.bar.geometry(), world.rail.geometry()
    for show in (True, False):
        deck = _open_menu(world, world.top_keys["camera"], "camera")
        toggle = next(button for button in deck.buttons if button.text() == "精细变换与相机工具")
        assert toggle.action.isCheckable()
        assert toggle.isCheckable()
        assert toggle.isChecked() != show
        toggle.setFocus()
        _press(deck, Qt.Key.Key_Return)
        _closed(world)
        assert world.tools_shown == show
        assert world.view.geometry() == world.rect().adjusted(0, 52 if show else 0, 0, 0)
        assert (world.bar.geometry(), world.rail.geometry()) == bounds


def test_project_branches_keep_real_actions_and_restore_each_level_of_focus(stage: MainWindow) -> None:
    world = stage.world
    anchor = world.top_keys["file"]
    stage.ctx.settings.set("shortcuts", {"transport.stop": "F8"})
    stage.apply_live_settings()
    deck = _open_menu(world, anchor, "file")
    assert {"新建工程", "打开工程…", "保存", "另存为…", "命令面板", "画质与选项", "高级首选项"} <= {
        row.text() for row in deck.buttons if row.action.menu() is None
    }
    branches = [row.action.menu() for row in deck.buttons if row.action.menu() is not None]
    assert branches == [action.menu() for action in stage.menuBar().actions() if action.menu() is not None]
    _branch(deck, "文件")
    _branch(deck, "导入")
    assert any(row.action.objectName() == "menu_action_import_mvr_gdtf" for row in deck.buttons)
    assert all("&" not in row.text() for row in deck.buttons)
    _press(deck, Qt.Key.Key_Escape)
    assert _focused(deck).text() == "导入"
    _press(deck, Qt.Key.Key_Backspace)
    assert _focused(deck).text() == "文件"
    _branch(deck, "传输")
    stop = next(row for row in deck.buttons if row.text() == "停止")
    assert "F8" in stop.accessibleDescription()
    assert stop.action is stage.findChild(QAction, "menu_action_transport_stop")
    _press(deck, Qt.Key.Key_Left)
    assert _focused(deck).text() == "传输"
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)
    assert stage.focusWidget() is anchor


def test_project_settings_and_advanced_preferences_dispatch_separately_after_dismissal(
    stage: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = stage.world

    def check_closed(*, exec_modal: bool) -> None:
        assert exec_modal
        _closed(world)

    legacy_dialog = Mock(side_effect=check_closed)
    monkeypatch.setattr(stage, "open_settings_dialog", legacy_dialog)
    begin = Mock(wraps=world.options.begin)
    monkeypatch.setattr(world.options, "begin", begin)
    deck = _open_menu(world, world.top_keys["file"], "file")
    (settings,) = [row for row in deck.buttons if row.action.property("worldCommand") == "file.settings"]
    assert settings.action.menu() is None
    assert settings.isEnabled()
    assert settings.text() == settings.accessibleName() == "画质与选项"
    settings.setFocus()
    _press(deck, Qt.Key.Key_Return)
    _closed(world)
    begin.assert_called_once_with()
    assert world.options.isVisible()
    assert world.options.window() is stage
    legacy_dialog.assert_not_called()
    world.escape()
    assert not world.options.isVisible()
    deck = _open_menu(world, world.top_keys["file"], "file")
    (advanced,) = [row for row in deck.buttons if row.action.property("worldCommand") == "file.preferences"]
    assert advanced.text() == advanced.accessibleName() == "高级首选项"
    assert advanced.isEnabled()
    _click(advanced, advanced.rect().center())
    legacy_dialog.assert_called_once_with(exec_modal=True)
    begin.assert_called_once_with()
    _closed(world)
    deck = _open_menu(world, world.top_keys["file"], "file")
    _branch(deck, "设置")
    next(row for row in deck.buttons if row.action.objectName() == "menu_action_file_settings").click()
    _closed(world)
    assert world.options.isVisible()
    assert begin.call_count == 2
    legacy_dialog.assert_called_once_with(exec_modal=True)
    world.escape()
    assert world.active


def test_build_branch_and_switching_anchors_do_not_stack_decks(stage: MainWindow) -> None:
    world = stage.world
    anchor = world.tabs["建造"]
    deck = _open_menu(world, anchor, "scene3d_library")
    assert {"舞台组件", "设备库", "地形画笔"} <= {row.text() for row in deck.buttons}
    _branch(deck, "视觉定位点")
    expected = [AUXILIARY_BY_KEY[key].label for key in ("drone", "firework", "stage_pyro", "laser")]
    assert [row.text() for row in deck.buttons] == expected
    _press(deck, Qt.Key.Key_Escape)
    assert _focused(deck).text() == "视觉定位点"
    for label, key in (("音乐", "audio_mod_draw"), ("控制", "patch")):
        anchor = world.tabs[label]
        _click(anchor, anchor.rect().center())
        spec = stage.registry.get_spec(key)
        assert spec is not None
        assert any(row.text() == spec.title for row in _deck(world, key).buttons)
    for key in ("camera", "sky", "file"):
        button = world.top_keys[key]
        _click(button, button.rect().center())
        _deck(world, key)
    file_button = world.top_keys["file"]
    _click(file_button, file_button.rect().center())
    _closed(world)
    assert not world.builder.active
    assert world.tool == ""


def test_panel_command_borrows_the_live_tool_and_header_buttons_preserve_its_state(stage: MainWindow) -> None:
    world = stage.world
    anchor = world.top_keys["file"]
    action = stage.findChild(QAction, "menu_action_panel_toggle_timeline")
    assert action is not None
    dock = stage.dock_host.ensure_panel_dock("timeline")
    panel = dock.widget()
    assert panel is not None
    checked_in_workbench = action.isChecked()
    for currently_open in (False, True):
        deck = _open_menu(world, anchor, "file")
        _branch(deck, "面板")
        row = next(item for item in deck.buttons if item.action is action)
        assert row.isCheckable()
        assert row.isChecked() == currently_open
        row.setFocus()
        _press(deck, Qt.Key.Key_Return)
        _closed(world)
        assert action.isChecked() == checked_in_workbench
        if not currently_open:
            assert world.tool == "timeline"
            assert world.frame.isAncestorOf(panel)
            deck = _open_menu(world, anchor, "file")
            _branch(deck, "文件")
            _click_header(deck, "返回上级")
            assert _focused(deck).text() == "文件"
            _click_header(deck, "关闭菜单")
            _closed(world)
            assert stage.focusWidget() is anchor
            assert world.tool == "timeline"
    assert world.tool == ""
    assert dock.widget() is panel


def test_programmatic_tool_changes_dismiss_open_commands(stage: MainWindow) -> None:
    world = stage.world
    _open_menu(world, world.top_keys["camera"], "camera")
    world.show_tool("timeline")
    _closed(world)
    assert world.tool == "timeline"
    world.close_tool()
    deck = _open_menu(world, world.top_keys["file"], "file")
    _branch(deck, "文件")
    world.commands["panel.cycle"]()
    _closed(world)
    assert world.tool == "timeline"


def test_deck_keeps_navigation_local_and_escape_does_not_stop_playback(stage: MainWindow) -> None:
    world = stage.world
    play = world.top_keys["play"]
    play.click()
    stage.ctx.playback.seek(8)
    deck = _open_menu(world, world.top_keys["camera"], "camera")
    for key in (Qt.Key.Key_1, Qt.Key.Key_Slash, Qt.Key.Key_Home):
        _press(deck, key)
        assert stage.focusWidget() in deck.buttons
        assert not world.builder.active
    assert stage.ctx.playback.telemetry().position_s >= 8
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)
    assert stage.ctx.playback.telemetry().state == PlaybackState.PLAYING
    QTest.keyClick(world.top_keys["camera"], Qt.Key.Key_Escape)
    assert stage.ctx.playback.telemetry().state == PlaybackState.IDLE
    assert world.bar.isVisible()


def test_outside_click_does_not_leak_pointer_packets_to_the_viewport(stage: MainWindow) -> None:
    world = stage.world
    surface = world.view.surface
    packets: list[ViewportInputPacket] = []
    surface.input_emitted.connect(packets.append)
    _open_menu(world, world.top_keys["file"], "file")
    point = QPoint(world.width() // 4, world.height() // 3)
    assert world.childAt(point) is surface
    _click(surface, surface.mapFrom(world, point))
    _closed(world)
    pair = [INPUT_POINTER_DOWN, INPUT_POINTER_UP]
    assert not any(packet.kind in pair for packet in packets)
    _click(surface, surface.mapFrom(world, point))
    assert [packet.kind for packet in packets if packet.kind in pair] == pair


def test_outside_press_dismisses_the_deck_without_placing_an_object(
    stage: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = stage.world
    pick = Mock(return_value=(0.0, 0.0, 0.0))
    monkeypatch.setattr("wubaiji.ui.shell._world_build.world_position", pick)
    world.builder.begin("wall")
    source = stage.ctx.session.document
    surface = world.view.surface
    deck = _open_menu(world, world.top_keys["file"], "file")
    point = QPoint(world.width() // 4, world.height() // 3)
    assert not deck.geometry().contains(point)
    assert world.childAt(point) is surface
    _click(surface, surface.mapFrom(world, point))
    _closed(world)
    pick.assert_not_called()
    assert world.builder.active
    assert stage.ctx.session.document is source
    _click(surface, surface.mapFrom(world, point))
    pick.assert_called_once()
    assert len(stage.ctx.session.document.substores.engine3d_state.scene_assets) == 1


def test_long_panel_list_stays_reachable_after_resize_and_skips_group_headings(
    stage: MainWindow, gui: QApplication
) -> None:
    world = stage.world
    deck = _open_menu(world, world.top_keys["file"], "file")
    _branch(deck, "面板")
    assert any(not item.isEnabled() for item in deck.buttons)
    for width, height in ((1440, 740), (360, 420), (480, 640), (730, 540)):
        world.resize(width, height)
        gui.processEvents()
        assert world.rect().contains(deck.geometry())
        assert not deck.geometry().intersects(world.bar.geometry())
        enabled = [row for row in deck.buttons if row.isEnabled()]
        _press(deck, Qt.Key.Key_End)
        assert _focused(deck) is enabled[-1]
        _press(deck, Qt.Key.Key_Home)
        for index, row in enumerate(enabled):
            if index:
                _press(deck, Qt.Key.Key_Down)
            assert _focused(deck) is row
            assert row.accessibleName()
            center = row.mapTo(world, row.rect().center())
            assert world.childAt(center) is row, (width, height, row.text(), center)
        _press(deck, Qt.Key.Key_Up)
        assert _focused(deck) is enabled[-2]
        _press(deck, Qt.Key.Key_Tab)
        assert _focused(deck) is enabled[-1]
        QTest.keyClick(_focused(deck), Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        assert _focused(deck) is enabled[-2]
    _press(deck, Qt.Key.Key_Escape)
    assert _focused(deck).text() == "面板"
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)


def test_refocusing_stop_refreshes_the_live_shortcut_and_binding(stage: MainWindow) -> None:
    world = stage.world
    stop = world.top_keys["stop"]
    play = world.top_keys["play"]
    play.setFocus()
    stage.ctx.settings.set("shortcuts", {"transport.stop": "F8"})
    stage.apply_live_settings()
    stop.setFocus()
    assert "F8" in stop.toolTip()
    play.click()
    assert stage.ctx.playback.telemetry().state == PlaybackState.PLAYING
    QTest.keyClick(stop, Qt.Key.Key_F8)
    assert stage.ctx.playback.telemetry().state == PlaybackState.IDLE
    assert world.bar.isVisible()


def _compact_frames(button: QAbstractButton) -> list[QImage]:
    frames = []
    for dpr in (1.0, 1.75, 2.0):
        size = button.size() * dpr
        image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        button.render(image)
        frames.append(image)
    return frames


def test_open_deck_tracks_engineering_inset_without_losing_focus(stage: MainWindow) -> None:
    world = stage.world
    world.resize(1440, 845)
    switch = world.top_keys["exit"]
    _label(switch, "工程模式")
    switch.click()
    assert world.engineering
    assert world.active
    _label(switch, "游玩模式")
    deck = _open_menu(world, world.tabs["建造"], "scene3d_library")
    current = _focused(deck)
    for width in (1440, 730, 1440):
        world.resize(width, 845)
        assert world.production.isVisible() == (width == 1440)
        assert deck.x() == world.content_left
        if world.production.isVisible():
            assert not deck.geometry().intersects(world.production.geometry())
        assert world.rect().contains(deck.geometry())
        assert _focused(deck) is current
    _click(switch, switch.rect().center())
    _closed(world)
    assert world.active
    assert not world.engineering
    _label(switch, "工程模式")


def test_compact_layout_switch_has_distinct_labels_without_activation(stage: MainWindow, gui: QApplication) -> None:
    world = stage.world
    world.resize(360, 640)
    gui.processEvents()
    switch = world.top_keys["exit"]
    clicks = QSignalSpy(switch.clicked)
    original = switch.geometry()
    frames: dict[str, list[QImage]] = {}
    for label in ("工程模式", "游玩布局", "游玩模式", "工程布局"):
        switch.setText(label)
        _label(switch, label)
        assert label in switch.accessibleDescription()
        assert switch.geometry() == original
        frames[label] = _compact_frames(switch)
    for a, b in combinations(frames, 2):
        for first, second in zip(frames[a], frames[b], strict=True):
            assert first != second, (a, b, first.devicePixelRatio())
    assert clicks.count() == 0


def test_playback_clock_follows_whole_seconds_and_clicks_refresh_immediately(stage: MainWindow) -> None:
    world = stage.world
    world.resize(1440, 640)
    play = world.top_keys["play"]
    initial = play.grab().toImage()
    stage.ctx.playback.seek(0.8)
    world.sync_transport()
    assert play.grab().toImage() == initial
    stage.ctx.playback.seek(1.1)
    world.sync_transport()
    assert play.grab().toImage() != initial
    play.click()
    _label(play, "暂停")
    world.top_keys["stop"].click()
    _label(play, "播放")
    assert play.grab().toImage() == initial


def test_enter_activates_once_and_compact_playback_has_distinct_states(stage: MainWindow, gui: QApplication) -> None:
    world = stage.world
    world.resize(360, 640)
    gui.processEvents()
    play = world.top_keys["play"]
    play.setFocus()
    _label(play, "播放")
    before = _compact_frames(play)
    clicks = QSignalSpy(play.clicked)
    repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "", True)
    gui.sendEvent(play, repeat)
    assert clicks.count() == 0
    QTest.keyClick(play, Qt.Key.Key_Return)
    assert clicks.count() == 1
    assert stage.ctx.playback.telemetry().state == PlaybackState.PLAYING
    world.sync_transport()
    _label(play, "暂停")
    for idle, playing in zip(before, _compact_frames(play), strict=True):
        assert idle != playing, idle.devicePixelRatio()
    QTest.keyClick(play, Qt.Key.Key_Escape)
    assert stage.ctx.playback.telemetry().state == PlaybackState.IDLE
    world.sync_transport()
    _label(play, "播放")
    assert world.bar.isVisible()


def test_weather_menu_selection_and_map_change_update_compact_labels(stage: MainWindow, gui: QApplication) -> None:
    world = stage.world
    world.resize(360, 640)
    gui.processEvents()
    source = stage.ctx.session.document
    sky = world.top_keys["sky"]
    stage.runtime_driver.world_changed.emit(WORLDS[0].key)
    _label(world.top_keys["map"], WORLDS[0].name)
    _label(sky, "天气")
    deck = _open_menu(world, sky, "sky")
    actions = {button.text(): button for button in deck.buttons if button.isCheckable()}
    assert all(weather.name in actions for weather in WEATHERS)
    rain = next(weather for weather in WEATHERS if weather.key == "rain")
    actions[rain.name].setFocus()
    _press(deck, Qt.Key.Key_Return)
    _closed(world)
    _label(sky, rain.name)
    deck = _open_menu(world, sky, "sky")
    assert [button.text() for button in deck.buttons if button.isChecked()] == [rain.name]
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)
    assert stage.focusWidget() is sky
    world.weather("baseline")
    frames = {"baseline": _compact_frames(sky)}
    for weather in WEATHERS:
        world.weather(weather.key)
        _label(sky, weather.name)
        frames[weather.key] = _compact_frames(sky)
    for a, b in combinations(frames, 2):
        for first, second in zip(frames[a], frames[b], strict=True):
            assert first != second, (a, b, first.devicePixelRatio())
    stage.runtime_driver.world_changing.emit()
    stage.runtime_driver.world_changed.emit(WORLDS[1].key)
    _label(sky, "天气")
    _label(world.top_keys["map"], WORLDS[1].name)
    assert stage.ctx.session.document is source
