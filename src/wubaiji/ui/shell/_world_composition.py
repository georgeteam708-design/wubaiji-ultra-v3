"""Let DWM mix native stage controls with the live DX12 child beneath them."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from functools import lru_cache
from typing import Final

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

_LOG = logging.getLogger(__name__)
_GWL_EXSTYLE: Final = -20
_WS_EX_LAYERED: Final = 0x80000
_LWA_ALPHA: Final = 2


@lru_cache(maxsize=1)
def _user32() -> ctypes.WinDLL:
    # Keep the argument signatures private to these calls.
    user = ctypes.WinDLL("user32")
    change = user.SetWindowLongW
    change.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    change.restype = ctypes.c_long
    read = user.GetWindowLongW
    read.argtypes = [ctypes.c_void_p, ctypes.c_int]
    read.restype = ctypes.c_long
    blend = user.SetLayeredWindowAttributes
    blend.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ubyte, ctypes.c_ulong]
    blend.restype = ctypes.c_int
    update = user.UpdateLayeredWindow
    update.argtypes = [ctypes.c_void_p] * 6 + [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong]
    update.restype = ctypes.c_int
    return user


@lru_cache(maxsize=1)
def _gdi32() -> ctypes.WinDLL:
    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi.SelectObject.restype = ctypes.c_void_p
    gdi.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi.DeleteDC.argtypes = [ctypes.c_void_p]
    return gdi


def _upload(hwnd: int, image: QImage) -> bool:
    """Send only the button-sized premultiplied pixels to its child window."""
    gdi = _gdi32()
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return False
    bitmap = old = None
    try:
        bitmap = image.toHBITMAP()
        if not bitmap:
            return False
        old = gdi.SelectObject(dc, bitmap)
        if not old:
            return False
        origin = wintypes.POINT()
        # A NULL size can succeed visually while WindowFromPoint still skips
        # the entire child. Supply the actual device-pixel extent on every upload.
        size = wintypes.SIZE(image.width(), image.height())
        blend = (ctypes.c_ubyte * 4)(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
        return bool(
            _user32().UpdateLayeredWindow(hwnd, None, None, ctypes.byref(size), dc, ctypes.byref(origin), 0, blend, 2)
        )
    finally:
        if old:
            gdi.SelectObject(dc, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def update_child_pixels(hwnd: int, image: QImage) -> bool:
    """Use per-pixel alpha on an existing child without moving or resizing it."""
    user = _user32()
    style = user.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    if not style & _WS_EX_LAYERED:
        user.SetWindowLongW(hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED)
    if _upload(hwnd, image):
        return True
    user.SetWindowLongW(hwnd, _GWL_EXSTYLE, style & ~_WS_EX_LAYERED)
    return False


def _apply(hwnd: int, opacity: int) -> bool:
    # A newly recreated native child must opt in again. Never alter the swap chain HWND.
    user = _user32()
    style = user.GetWindowLongW(hwnd, _GWL_EXSTYLE)
    added = not style & _WS_EX_LAYERED
    if added:
        # Qt's first show usually has a zero previous style. A successful
        # SetWindowLongW then returns zero and synchronous style callbacks can
        # leave an unrelated last error. Verify the actual bit on this HWND.
        user.SetWindowLongW(hwnd, _GWL_EXSTYLE, style | _WS_EX_LAYERED)
        if not user.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_LAYERED:
            return False
    if user.SetLayeredWindowAttributes(hwnd, 0, opacity, _LWA_ALPHA):
        return True
    if added:
        user.SetWindowLongW(hwnd, _GWL_EXSTYLE, style)
    return False


class StageGlass(QObject):
    """No copies of the scene, secondary windows or per-frame calls."""

    def __init__(self, panel: QWidget, opacity: int) -> None:
        super().__init__(panel)
        self.opacity = opacity
        self._hwnd = 0
        # Windows disallows UpdateLayeredWindow after SetLayeredWindowAttributes
        # on the same HWND. Each child uses exactly one of the two paths.
        if sys.platform == "win32" and QApplication.platformName() == "windows" and not panel.property("stagePerPixel"):
            panel.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.WinIdChange:
            self._hwnd = 0
        elif event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and not watched.isWindow():
            handle = int(watched.winId())
            if handle and self._hwnd != handle:
                try:
                    applied = _apply(handle, self.opacity)
                except (OSError, AttributeError):
                    _LOG.debug("Native child compositing unavailable", exc_info=True)
                    applied = False
                if applied:
                    self._hwnd = handle
                watched.setProperty("stageOpacity", self.opacity if applied else 255)
        return False
