"""Check the Windows child HWNDs themselves, independently of Qt's grab()."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from wubaiji.ui.shell import _world_composition as composition
from wubaiji.ui.shell import _world_settings_key as settings
from wubaiji.ui.shell._world_home import WorldHome, raised
from wubaiji.ui.shell._world_palette import WorldPalette

pytestmark = pytest.mark.gui


def _native_alpha(widget: QWidget) -> int | None:
    alpha = ctypes.c_ubyte()
    flags = ctypes.c_ulong()
    get_alpha = ctypes.WinDLL("user32").GetLayeredWindowAttributes
    if not get_alpha(ctypes.c_void_p(int(widget.winId())), None, ctypes.byref(alpha), ctypes.byref(flags)):
        return None
    assert flags.value == 2  # LWA_ALPHA without a colour key
    return alpha.value


def _native_hit(host: QWidget, panel: QWidget) -> bool:
    center = panel.geometry().center()
    scale = host.devicePixelRatioF()
    point = wintypes.POINT(round(center.x() * scale), round(center.y() * scale))
    hit = ctypes.WinDLL("user32").ChildWindowFromPointEx
    hit.restype = ctypes.c_void_p
    # Skip invisible, disabled or transparent input targets.
    return hit(ctypes.c_void_p(int(host.winId())), point, 7) == int(panel.winId())


def _verify_settings_hit(host: QWidget, key: settings.OrbitSettingsKey, point: QPoint) -> None:
    assert key.hitButton(point)
    assert host.childAt(key.mapTo(host, point)) is key
    if sys.platform != "win32" or QApplication.platformName() != "windows":
        return
    user = ctypes.WinDLL("user32")
    user.WindowFromPoint.restype = user.GetAncestor.restype = ctypes.c_void_p
    handle = int(key.winId())
    scale = key.devicePixelRatioF()
    native = wintypes.POINT(round(point.x() * scale), round(point.y() * scale))
    assert user.ClientToScreen(ctypes.c_void_p(handle), ctypes.byref(native))
    hit = user.WindowFromPoint(native)
    # If another application covers this point, leave it alone. Within the
    # host, even the faint corners must target this child rather than its sibling.
    if user.GetAncestor(ctypes.c_void_p(hit), 2) == int(host.winId()):
        assert hit == handle
    assert _native_hit(host, key)


def test_settings_uses_only_the_glyphs_and_keeps_the_entire_click_target(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
) -> None:
    host = QWidget()
    host.resize(430, 180)
    viewport = QWidget(host)
    viewport.setGeometry(host.rect())
    raised(viewport)
    alternate = QPushButton("其他", host)
    alternate.setGeometry(24, 116, 92, 38)
    actions: list[str] = []
    key = settings.OrbitSettingsKey(host, lambda: actions.append("options"))
    key.setGeometry(250, 15, 92, 38)
    raised(key)
    composition.StageGlass(key, 228)
    uploads: list[bool] = []
    publish = settings.update_child_pixels

    def track(handle: int, image: QImage) -> bool:
        uploads.append(publish(handle, image))
        return uploads[-1]

    monkeypatch.setattr(settings, "update_child_pixels", track)
    try:
        host.show()
        alternate.setFocus()
        gui.processEvents()
        assert key.window() is host
        assert key.mask().isEmpty()
        assert key.accessibleName() == "选项"
        idle = key.grab().toImage()
        assert idle.pixelColor(1, 1).alpha() == 1
        assert idle.pixelColor(idle.width() - 2, idle.height() - 2).alpha() == 1
        if key.property("stagePerPixel"):
            assert uploads
            assert all(uploads)
        first = len(uploads)
        for _ in range(3):
            key.update()
            gui.processEvents()
        assert len(uploads) == first
        for point in (QPoint(2, 2), key.rect().center(), QPoint(88, 34)):
            _verify_settings_hit(host, key, point)
        pos = QPointF(key.rect().center())
        gui.sendEvent(key, QEnterEvent(pos, pos, key.mapToGlobal(pos)))
        # A busy event loop may not have delivered even one animation tick yet.
        qtbot.waitUntil(lambda: key._hover.currentValue() == 1.0, timeout=2000)
        assert key.grab().toImage() != idle
        gui.sendEvent(key, QEvent(QEvent.Type.Leave))
        key.setFocus(Qt.FocusReason.TabFocusReason)
        gui.processEvents()
        assert host.focusWidget() is key
        gui.sendEvent(key, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
        assert actions == ["options"]
        key.hide()
        key.show()
        gui.processEvents()
        _verify_settings_hit(host, key, QPoint(2, 2))
    finally:
        host.close()
        host.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gui.processEvents()


def test_unavailable_compositing_preserves_original_window_style(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform != "win32" or gui.platformName() != "windows":
        pytest.skip("Requires a real Windows widget platform")
    host = QWidget()
    panel = QWidget(host)
    raised(panel)
    guard = composition.StageGlass(panel, 232)
    user = composition._user32()
    hwnd = int(panel.winId())
    original = user.GetWindowLongW(hwnd, -20)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(user, "SetLayeredWindowAttributes", lambda *_args: 0)
            host.show()
            gui.processEvents()
            assert panel.property("stageOpacity") == 255
            assert _native_alpha(panel) is None
            assert user.GetWindowLongW(hwnd, -20) == original
        panel.hide()
        panel.show()
        gui.processEvents()
        assert _native_alpha(panel) == guard.opacity
    finally:
        host.close()
        host.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gui.processEvents()


def test_masked_children_blend_on_first_show_and_leave_native_sibling_untouched(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform != "win32" or gui.platformName() != "windows":
        pytest.skip("Requires a real Windows widget platform")
    host = QWidget()
    host.resize(950, 320)
    backing = QWidget(host)
    backing.setGeometry(host.rect())
    raised(backing)
    home = WorldHome(host)
    home.setGeometry(10, 10, 920, home.heightForWidth(920))
    palette = WorldPalette(host)
    palette.setGeometry(10, 172, 920, 112)
    children = ((home, 232), (palette, 228))
    for panel, alpha in children:
        raised(panel)
        composition.StageGlass(panel, alpha)
    try:
        host.show()
        gui.processEvents()
        assert _native_alpha(backing) is None
        assert _native_alpha(host) is None
        for panel, alpha in children:
            assert panel.window() is host
            assert not panel.mask().isEmpty()
            assert panel.property("stageOpacity") == alpha
            assert _native_alpha(panel) == alpha
            assert _native_hit(host, panel)
        # The first show must have finished registration. Neither a repaint
        # nor hiding and showing the same child should reconfigure its HWND.
        calls: list[int] = []

        def track(handle: int, opacity: int) -> bool:
            calls.append(handle)
            return False

        monkeypatch.setattr(composition, "_apply", track)
        for panel, alpha in children:
            panel.hide()
            panel.resize(750, panel.height())
            panel.show()
            panel.update()
            gui.processEvents()
            assert _native_alpha(panel) == alpha
            assert _native_hit(host, panel)
        assert not calls
    finally:
        host.close()
        host.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gui.processEvents()
