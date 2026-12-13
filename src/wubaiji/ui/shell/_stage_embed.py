"""Host the linked Godot window and keep the existing StageWorld sheets interactive."""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QEvent, QObject, QRect, QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ._world_commands import CommandDeck
from ._world_home import Key, Surface, raised

_GW_OWNER = 4
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_ASYNCWINDOWPOS = 0x4000
_SWP_SHOWWINDOW = 0x0040


def _owns_window(handle: int, pid: int) -> bool:
    if not pid or not handle:
        return False
    actual = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(handle), ctypes.byref(actual))
    return actual.value == pid


class StageHost(Surface):
    """Keep a single native surface. In StageWorld it fits above the real tool sheet."""

    @classmethod
    def attach(cls, owner: Any, handle: int, pid: int, current: Callable[[], bool]) -> StageHost | None:
        if not _owns_window(handle, pid):
            return None
        # --wid creates an owned popup. Like Godot's own Windows editor, place
        # that popup over a reserved native slot. Reparenting a live swap chain
        # with createWindowContainer can deadlock both GUI threads on Windows.
        get_window = ctypes.WinDLL("user32").GetWindow
        get_window.restype = wintypes.HWND
        if get_window(wintypes.HWND(handle), _GW_OWNER) != int(owner.winId()):
            return None
        host = cls(owner, handle, pid, current)
        host.show_stage()
        return host

    def __init__(self, owner: Any, handle: int, pid: int, current: Callable[[], bool]) -> None:
        super().__init__(owner.world if owner.world.active else owner)
        self.setObjectName("linkedStage")
        self.owner = owner
        self.pid = pid
        self.handle = handle
        self._bounds: tuple[int, int, int, int] | None = None
        self._deck: CommandDeck | None = None
        self._pending = False
        self._disposed = False
        self._stale: bool | None = None
        self.current = current
        self.full = False
        self._covered: QWidget | None = None
        self._frame: QWidget | None = None
        self._unsubs: list[Callable[[], None]] = []
        self._return = Key("返回舞台", "sparkles", owner.status_bar_widget, self.show_stage)
        self._return.setFixedHeight(22)
        owner.status_bar_widget.addPermanentWidget(self._return)
        self._return.hide()
        self._bar = QWidget(self)
        self._notice = QLabel(self._bar)
        row = QHBoxLayout(self._bar)
        row.setContentsMargins(10, 0, 0, 0)
        row.setSpacing(1)
        row.addWidget(self._notice, 1)
        for title, icon, action in (
            ("工作台", "layout", self.show_editor),
            ("关闭舞台", "x", self.request_close),
        ):
            button = Key(title, icon, self._bar, action)
            button.setFixedSize(104, 30)
            row.addWidget(button)
        raised(self)
        self.container = QWidget(self)
        raised(self.container)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._bar)
        layout.addWidget(self.container, 1)
        self.container.installEventFilter(self)
        owner.installEventFilter(self)
        owner.world.installEventFilter(self)
        self._watch_deck()
        bridge = getattr(owner, "event_bridge", None)
        if bridge is not None:
            for topic in ("project.changed", "project.saved"):
                self._unsubs.append(bridge.subscribe(topic, self._sync_notice))

    def _sync_notice(self, _payload: Any = None) -> None:
        stale = not self.current()
        if stale == self._stale:
            return
        self._stale = stale
        self._notice.setText("旧预览 · 工作台已更改，关闭舞台后可重新生成" if stale else "")
        self._return.setText("返回旧预览" if stale else "返回舞台")
        self._return.setAccessibleName(self._return.text())
        self._return.updateGeometry()

    def show_stage(self) -> None:
        self.full = True
        world = self.owner.world
        parent = world if world.active else self.owner
        if parent is not self.parentWidget():
            self.setParent(parent)
        self._sync_notice()
        self._return.hide()
        self._bar.show()
        self.setGeometry(parent.rect())
        self._cover_view()
        self.show()
        self.raise_()
        self._place()

    def _place(self) -> None:
        self._pending = False
        if self._disposed or not _owns_window(self.handle, self.pid):
            return
        api = ctypes.windll.user32
        handle = wintypes.HWND(self.handle)
        if not self.container.isVisible() or self.owner.isMinimized() or (self._deck and self._deck.isVisible()):
            if self._bounds is not None or api.IsWindowVisible(handle):
                api.ShowWindowAsync(handle, 0)
                self._bounds = None
            return
        box = wintypes.RECT()
        if not api.GetWindowRect(wintypes.HWND(int(self.container.winId())), ctypes.byref(box)):
            return
        bounds = (box.left, box.top, box.right - box.left, box.bottom - box.top)
        flags = _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_ASYNCWINDOWPOS | _SWP_SHOWWINDOW
        if self._bounds != bounds and api.SetWindowPos(handle, None, *bounds, flags):
            self._bounds = bounds

    def _cover_view(self) -> None:
        # Dx12ViewportWidget.hideEvent tells its renderer to stop presenting.
        # Keep the dock, host, swap chain and camera alive for the return trip.
        viewport = self.owner.dx12_viewport
        if viewport is not None and viewport.isVisible():
            self._covered = viewport
            viewport.hide()

    def _restore_view(self) -> None:
        viewport, self._covered = self._covered, None
        if viewport is not None:
            viewport.show()

    def show_editor(self) -> None:
        self.full = False
        self.hide()
        self._restore_view()
        self._bar.hide()
        self._return.show()
        self.arrange()

    def route_to_editor(self) -> None:
        if self.full:
            self.show_editor()
        # Keyboard focus follows a command issued by our foreground game only.
        # A late pipe notification must never activate a background workbench.
        if not self.owner.isMinimized() and ctypes.windll.user32.GetForegroundWindow() == self.handle:
            self.owner.activateWindow()

    def arrange(self) -> None:
        world = self.owner.world
        if self.full:
            self.setGeometry((world if world.active else self.owner).rect())
            return
        if not world.active or not world.ready:
            self.hide()
            self._restore_view()
            return
        if self._frame is None:
            self._frame = world.frame
            world.frame.installEventFilter(self)
            world.view.installEventFilter(self)
        frame = world.frame.geometry()
        area = QRect(frame.x(), 64, frame.width(), frame.y() - 70)
        if not world.frame.isVisible() or not world.view.isEnabled() or area.width() < 480 or area.height() < 220:
            self.hide()
            self._restore_view()
            return
        if world.engineering and area.contains(world.view.geometry()):
            self._cover_view()
        else:
            self._restore_view()
        if self.parentWidget() is not world:
            self.setParent(world)
        self.setGeometry(area)
        # Keep all of StageWorld's native command decks, dialogs and HUD above the game.
        self.lower()
        world.view.lower()
        self.show()
        self._place()

    def request_close(self) -> None:
        # The child handles WM_CLOSE itself, including unsent edits and draft saving.
        if _owns_window(self.handle, self.pid):
            self.show_stage()
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(self.handle), 0x0010, 0, 0)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        kind = event.type()
        if watched is self.owner and kind == QEvent.Type.Close and _owns_window(self.handle, self.pid):
            event.ignore()
            self.request_close()
            return True
        if watched is self.owner.world and kind == QEvent.Type.ChildPolished:
            self._watch_deck()
        if watched is self.container or watched is self._deck or watched is self.owner:
            if not self._pending and kind in (
                QEvent.Type.Move,
                QEvent.Type.Resize,
                QEvent.Type.Hide,
                QEvent.Type.Show,
                QEvent.Type.WindowStateChange,
            ):
                self._pending = True
                QTimer.singleShot(0, self, self._place)
            if watched is not self.owner:
                return False
        if (
            kind == QEvent.Type.Resize
            or (watched is self._frame and kind in (QEvent.Type.Move, QEvent.Type.Show, QEvent.Type.Hide))
            or kind == QEvent.Type.EnabledChange
        ):
            self.arrange()
        return False

    def _watch_deck(self) -> None:
        if self._deck is None:
            self._deck = self.owner.world.findChild(CommandDeck)
            if self._deck is not None:
                self._deck.installEventFilter(self)

    def dispose(self) -> None:
        self._disposed = True
        if self._deck is not None:
            self._deck.removeEventFilter(self)
        self.owner.removeEventFilter(self)
        self.owner.world.removeEventFilter(self)
        if self._frame is not None:
            self._frame.removeEventFilter(self)
            self.owner.world.view.removeEventFilter(self)
        for unsubscribe in self._unsubs:
            unsubscribe()
        self._unsubs.clear()
        self.hide()
        self._restore_view()
        self.owner.status_bar_widget.removeWidget(self._return)
        self._return.deleteLater()
        self.deleteLater()
