"""Dismiss the embedded command sheet without turning an outside click into a placement."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeySequence, QMouseEvent, QShortcut, QShortcutEvent
from PySide6.QtWidgets import QApplication, QWidget

_PRESS = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
_RESET = (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.ParentAboutToChange)


class _SurfaceRelease(QObject):
    """Finish one swallowed gesture locally, after the application filter has gone."""

    def __init__(self, parent: QObject, surface: QWidget) -> None:
        super().__init__(parent)
        self._surface = surface
        self._button = Qt.MouseButton.NoButton

    def await_release(self, button: Qt.MouseButton) -> None:
        self._button = button
        self._surface.installEventFilter(self)

    def clear(self) -> None:
        if self._button != Qt.MouseButton.NoButton:
            self._button = Qt.MouseButton.NoButton
            self._surface.removeEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        kind = event.type()
        if kind in _RESET:
            self.clear()
        elif isinstance(event, QMouseEvent):
            if kind == QEvent.Type.MouseMove:
                if event.buttons() & self._button:
                    event.accept()
                    return True
                self.clear()
            elif event.button() == self._button and kind == QEvent.Type.MouseButtonRelease:
                self.clear()
                event.accept()
                return True
            elif event.button() == self._button and kind in _PRESS:
                # A new press means the old release was lost outside this surface.
                self.clear()
        return False


class CommandGuard(QObject):
    """Watch only the active sheet's window, leaving the application's shortcuts in charge."""

    def __init__(self, deck: QWidget, surface: QWidget, dismiss: Callable[[], None]) -> None:
        super().__init__(deck)
        self._deck = deck
        self._window = deck.window()
        self._surface = surface
        self._dismiss = dismiss
        self._anchor: QWidget | None = None
        self._release = _SurfaceRelease(self, surface)

    def arm(self, anchor: QWidget) -> None:
        if self._anchor is None:
            app = QApplication.instance()
            assert app is not None
            app.installEventFilter(self)
        self._anchor = anchor

    def disarm(self) -> None:
        self._release.clear()
        if self._anchor is not None:
            self._anchor = None
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        anchor = self._anchor
        if anchor is None:
            return False
        kind = event.type()
        if kind in _RESET and (watched is self._window or watched is anchor or watched is self._deck):
            self._dismiss()
        elif kind == QEvent.Type.Shortcut and isinstance(watched, QShortcut) and isinstance(event, QShortcutEvent):
            owner = watched.parent()
            if (
                isinstance(owner, QWidget)
                and owner.window() is self._window
                and event.key() != QKeySequence(Qt.Key.Key_Escape)
            ):
                self._dismiss()
        elif kind in _PRESS and isinstance(watched, QWidget) and isinstance(event, QMouseEvent):
            if watched.window() is not self._window:
                return False
            if watched is self._deck or self._deck.isAncestorOf(watched):
                return False
            if watched is anchor or anchor.isAncestorOf(watched):
                return False
            self._dismiss()
            if watched is self._surface:
                self._release.await_release(event.button())
                event.accept()
                return True
        return False
