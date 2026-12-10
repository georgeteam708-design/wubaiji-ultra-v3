"""Native Windows 11 Light Mica / DWM titlebar chrome, AppUserModelID, and Qt zh_CN translator.

Design invariants:
- Strictly PySide6 + stdlib `ctypes` (ZERO PyQt6, ZERO frameless window hacks).
- Forces light Win11 titlebar (`DWMWA_USE_IMMERSIVE_DARK_MODE=0`), Warm-Ivory caption
  color (`#F6F2EA`), dark ink text (`#231F1A`), warm border (`#C2B6A3`), and Win11 Mica
  (main window) / Acrylic (transient dialog) backdrop when running on Windows desktop.
- Safely no-ops on non-Windows platforms or `offscreen` Qt QPA runs.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Any, Final

from wubaiji.ui.theme.tokens import CHROME_COLOR_TOKENS

_LOG = logging.getLogger(__name__)

WINDOWS_APP_ID: Final[str] = "WuBaiJi.FogWhite.Ultra"

_DWMWA_USE_IMMERSIVE_DARK_MODE: Final[int] = 20
_DWMWA_BORDER_COLOR: Final[int] = 34
_DWMWA_CAPTION_COLOR: Final[int] = 35
_DWMWA_TEXT_COLOR: Final[int] = 36
_DWMWA_SYSTEMBACKDROP_TYPE: Final[int] = 38

_DWMSBT_MAINWINDOW: Final[int] = 2  # Win11 Mica
_DWMSBT_TRANSIENTWINDOW: Final[int] = 3  # Win11 Acrylic


def hex_to_colorref(hex_color: str) -> int:
    """Convert `#RRGGBB` into Win32 `COLORREF` (`0x00BBGGRR`)."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    r = int(cleaned[0:2], 16)
    g = int(cleaned[2:4], 16)
    b = int(cleaned[4:6], 16)
    return (b << 16) | (g << 8) | r


def set_windows_app_id(app_id: str = WINDOWS_APP_ID) -> bool:
    """Bind the explicit Windows taskbar AppUserModelID before `QApplication` creation."""
    if sys.platform != "win32":
        return False
    try:
        hr = int(ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id)))
        return hr == 0
    except (OSError, AttributeError, ValueError):
        _LOG.debug("SetCurrentProcessExplicitAppUserModelID failed", exc_info=True)
        return False


def install_standard_translations(app: Any) -> bool:
    """Install Qt's built-in `qtbase_zh_CN` translator so standard dialog buttons render in Chinese."""
    if app is None:
        return False
    from PySide6.QtCore import QLibraryInfo, QTranslator

    if app.property("_wubaiji_qt_translator") is not None:
        return True
    translator = QTranslator(app)
    translations_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load("qtbase_zh_CN", translations_dir) and app.installTranslator(translator):
        app.setProperty("_wubaiji_qt_translator", translator)
        return True
    translator.deleteLater()
    return False


def apply_win11_light_chrome(window: Any, *, transient: bool = False) -> dict[str, Any]:
    """Force light Warm-Ivory native Windows 11 titlebar + Mica/Acrylic backdrop on `window`."""
    result: dict[str, Any] = {"applied": False, "platform": sys.platform}
    if sys.platform != "win32" or window is None:
        return result

    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName().lower() != "windows":
        result["reason"] = "non_windows_qpa"
        return result

    try:
        hwnd = int(window.winId())
        if hwnd <= 0:
            result["reason"] = "invalid_hwnd"
            return result
        build = int(sys.getwindowsversion().build)
        dwm = ctypes.WinDLL("dwmapi")
        set_attr = dwm.DwmSetWindowAttribute
        set_attr.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        set_attr.restype = ctypes.c_long

        def _set_dword(attr_id: int, value: int) -> int:
            val = ctypes.c_int(int(value))
            return int(set_attr(ctypes.c_void_p(hwnd), attr_id, ctypes.byref(val), ctypes.sizeof(val)))

        # Always force light mode titlebar (0 = FALSE) even if Windows OS is in Dark Mode
        dark_hr = _set_dword(_DWMWA_USE_IMMERSIVE_DARK_MODE, 0)
        result["dark_mode_hr"] = dark_hr

        if build >= 22000:
            cap_col = hex_to_colorref(CHROME_COLOR_TOKENS["win_caption_ivory"])
            txt_col = hex_to_colorref(CHROME_COLOR_TOKENS["win_caption_text"])
            bdr_col = hex_to_colorref(CHROME_COLOR_TOKENS["win_caption_border"])
            result["caption_hr"] = _set_dword(_DWMWA_CAPTION_COLOR, cap_col)
            result["text_hr"] = _set_dword(_DWMWA_TEXT_COLOR, txt_col)
            result["border_hr"] = _set_dword(_DWMWA_BORDER_COLOR, bdr_col)

        if build >= 22621:
            backdrop = _DWMSBT_TRANSIENTWINDOW if transient else _DWMSBT_MAINWINDOW
            result["backdrop_hr"] = _set_dword(_DWMWA_SYSTEMBACKDROP_TYPE, backdrop)
            result["backdrop"] = "acrylic" if transient else "mica"

        result["applied"] = True
        result["build"] = build
    except (OSError, AttributeError, ValueError, RuntimeError):
        _LOG.debug("DwmSetWindowAttribute light chrome setup skipped", exc_info=True)
    return result


__all__ = [
    "WINDOWS_APP_ID",
    "apply_win11_light_chrome",
    "hex_to_colorref",
    "install_standard_translations",
    "set_windows_app_id",
]
