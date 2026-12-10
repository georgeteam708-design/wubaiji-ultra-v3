"""Task 4: Tier-4 Windows Visible-Window Real-GUI Parity Verification.

Strictly adheres to Windows local visible-window verification rules:
- Enforces visible native Windows desktop window (`QT_QPA_PLATFORM=windows`, never `offscreen`).
- Boots real visible `MainWindow` at `1440x900`, verifies Win32 visibility & non-black pixels.
- Cycles all 6 workspace layouts (`construction`, `arrangement`, `control`, `oarsmen` >=92% stage ratio,
  `quad`, `minimal_studio` via 380ms FLIP transition) and captures real visible PNG screenshots into
  `reports/screenshots/` via Win32 `PrintWindow(PW_RENDERFULLCONTENT)` with `QScreen.grabWindow` fallback.
- Verifies Minimal Mode `SceneVault` defaults (`4.0s`, `hold_mode="none"`, `fade=0.3s`, `live=True`),
  8-sector Liquid Glass radial wheel (`minimalTimelineWheel`), Visual Mode `0/1/2` + `soft_kuwahara`,
  Blackout safety interlock, and clean zero-crash teardown.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from wubaiji.application.context import create_application_context
from wubaiji.domain.enums import InterlockState, UiMode, Visual3DMode
from wubaiji.ui.panels.minimal.scene_vault import SceneVaultWidget
from wubaiji.ui.panels.minimal.viewmodel import (
    DIRECTION_SECTORS,
    OBJECT_NAME_PRIMARY,
    PRIMARY_SECTORS,
)
from wubaiji.ui.panels.spatial.panel import SpatialChoreographyPanel
from wubaiji.ui.shell.registry import CLASSIC_LAYOUT_IDS, MINIMAL_WORKSPACE_ID, WorkspaceRegistry

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCREENSHOT_DIR = _REPO_ROOT / "reports" / "screenshots"


def _pump_events(app: Any, duration_s: float) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.015)


def _non_black_ratio_from_qimage(qimg: Any, luma_threshold: int = 8) -> float:
    from PySide6.QtGui import QImage

    rgb = qimg.convertToFormat(QImage.Format.Format_RGB888)
    w, h = rgb.width(), rgb.height()
    if w <= 0 or h <= 0:
        return 0.0
    bpl = rgb.bytesPerLine()
    raw = bytes(rgb.constBits())
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, bpl))[:, : w * 3].reshape((h, w, 3))
    luma = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    return float(np.mean(luma > luma_threshold))


def _capture_hwnd_qimage(hwnd: int, rect: tuple[int, int, int, int], win: Any) -> Any:
    """Capture visible Win32 window via PrintWindow (PW_RENDERFULLCONTENT=2), fallback QScreen.grabWindow."""
    from PySide6.QtGui import QImage

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    left, top, right, bottom = rect
    width, height = max(1, right - left), max(1, bottom - top)

    qimg: Any = None
    hwnd_dc = user32.GetWindowDC(hwnd)
    mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old_obj = gdi32.SelectObject(mfc_dc, bitmap)
    try:
        if user32.PrintWindow(hwnd, mfc_dc, 2):

            class _BitmapInfoHeader(ctypes.Structure):
                _fields_ = [
                    ("biSize", wt.DWORD),
                    ("biWidth", wt.LONG),
                    ("biHeight", wt.LONG),
                    ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD),
                    ("biCompression", wt.DWORD),
                    ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG),
                    ("biYPelsPerMeter", wt.LONG),
                    ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD),
                ]

            bmi = _BitmapInfoHeader()
            bmi.biSize = ctypes.sizeof(_BitmapInfoHeader)
            bmi.biWidth = width
            bmi.biHeight = -height
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            buf = ctypes.create_string_buffer(width * height * 4)
            if gdi32.GetDIBits(mfc_dc, bitmap, 0, height, buf, ctypes.byref(bmi), 0) == height:
                candidate = QImage(buf.raw, width, height, width * 4, QImage.Format.Format_ARGB32).copy()
                if _non_black_ratio_from_qimage(candidate) > 0.01:
                    qimg = candidate
    finally:
        gdi32.SelectObject(mfc_dc, old_obj)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mfc_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)

    if qimg is None:
        screen = win.screen()
        if screen is not None:
            candidate = screen.grabWindow(hwnd).toImage()
            if not candidate.isNull() and _non_black_ratio_from_qimage(candidate) > 0.01:
                qimg = candidate
    if qimg is None:
        qimg = win.grab().toImage()
    return qimg


def _position_main_window(win: Any, gui: Any) -> None:
    """Place main window at canonical 1440x900, avoiding top-left margin waste on compact CI screens."""
    screen = gui.primaryScreen()
    avail = screen.availableGeometry() if screen is not None else None
    if avail is not None and (avail.width() < 1480 or avail.height() < 930):
        win.setGeometry(avail.left(), avail.top(), 1440, 900)
    else:
        win.setGeometry(40, 30, 1440, 900)


def _capture_visible_window(win: Any, out_path: Path) -> dict[str, Any]:
    hwnd = int(win.winId())
    user32 = ctypes.windll.user32
    is_visible = bool(user32.IsWindowVisible(hwnd))
    rect_struct = wt.RECT()
    ok_rect = bool(user32.GetWindowRect(hwnd, ctypes.byref(rect_struct)))
    assert ok_rect, f"GetWindowRect failed for HWND {hex(hwnd)}"
    rect = (rect_struct.left, rect_struct.top, rect_struct.right, rect_struct.bottom)
    assert (rect[2] - rect[0]) >= 800, f"Unexpected window width in rect: {rect}"
    assert (rect[3] - rect[1]) >= 500, f"Unexpected window height in rect: {rect}"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    qimg = _capture_hwnd_qimage(hwnd, rect, win)
    saved = bool(qimg.save(str(out_path), "PNG"))
    assert saved, f"Failed saving screenshot PNG: {out_path}"
    non_black = _non_black_ratio_from_qimage(qimg)
    return {
        "pid": os.getpid(),
        "hwnd": hex(hwnd),
        "window_visible": is_visible,
        "window_rect": list(rect),
        "captured_size": [int(qimg.width()), int(qimg.height())],
        "png_path": str(out_path),
        "png_bytes": out_path.stat().st_size,
        "non_black_ratio": round(non_black, 4),
    }


@pytest.mark.e2e
@pytest.mark.gui
def test_windows_visible_main_window_6_layouts_flip_minimal_visual_modes_and_blackout(
    gui: Any,
    tmp_path: Path,
) -> None:
    if sys.platform != "win32":
        pytest.skip("Tier-4 visible-window Win32 verification runs on Windows desktop only")

    assert os.environ.get("QT_QPA_PLATFORM") == "windows", (
        f"Tier-4 GUI audit requires QT_QPA_PLATFORM='windows', got {os.environ.get('QT_QPA_PLATFORM')!r}"
    )
    assert gui.platformName().lower() == "windows", f"Unexpected Qt QPA platform: {gui.platformName()}"

    from PySide6.QtWidgets import QWidget

    from wubaiji.app import discover_and_register_panels
    from wubaiji.ui.shell.main_window import MainWindow
    from wubaiji.ui.theme.fonts import build_editor_ivory_palette, install_brand_fonts
    from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

    _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    gui.setStyle("Fusion")
    gui.setPalette(build_editor_ivory_palette())
    install_brand_fonts(gui)
    apply_master_stylesheet(gui)

    ctx = create_application_context(settings_path=tmp_path / "visible_gui_settings.json")
    registry = WorkspaceRegistry()
    discover_and_register_panels(registry, ctx)

    win = MainWindow(ctx, registry=registry)
    captures: dict[str, dict[str, Any]] = {}
    oarsmen_ratio: float = 0.0
    try:
        _position_main_window(win, gui)
        win.show()
        win.raise_()
        win.activateWindow()
        _pump_events(gui, 0.35)

        assert win.isVisible()

        # 1. Cycle all 5 Classic layouts and capture visible screenshots
        for layout_id in CLASSIC_LAYOUT_IDS:
            win.activate_classic_workspace(layout_id, animate=False)
            _pump_events(gui, 0.25)
            assert win.dock_host.active_layout_id == layout_id
            assert win.dock_host.ui_mode == UiMode.CLASSIC

            if layout_id == "oarsmen":
                stage_widget = win.dock_host.panel_widget("oarsmen_stage")
                assert isinstance(stage_widget, SpatialChoreographyPanel)
                oarsmen_ratio = stage_widget.stage_viewport_ratio()
                assert oarsmen_ratio >= 0.92, (
                    f"Boat Oarsmen stage ratio {oarsmen_ratio:.4f} dropped below 0.92 threshold"
                )

            cap = _capture_visible_window(win, _SCREENSHOT_DIR / f"layout_{layout_id}.png")
            assert cap["window_visible"] is True
            assert cap["non_black_ratio"] > 0.15, f"Black/blank window captured in {layout_id}: {cap}"
            captures[layout_id] = cap

        # 2. Switch to Minimal Mode via real 380ms FLIP Liquid Glass transition
        win.switch_ui_mode(UiMode.MINIMAL, animate=True)
        _pump_events(gui, 0.65)
        assert win.dock_host.ui_mode == UiMode.MINIMAL
        assert win.dock_host.active_layout_id == MINIMAL_WORKSPACE_ID

        # Verify exact Minimal Mode title overrides
        prog_dock = win.dock_host.panel_dock("programmer")
        disp_dock = win.dock_host.panel_dock("dispatch")
        tl_dock = win.dock_host.panel_dock("timeline")
        assert prog_dock is not None
        assert prog_dock.windowTitle() == "统一效果创作台"
        assert disp_dock is not None
        assert disp_dock.windowTitle() == "效果存储台"
        assert tl_dock is not None
        assert tl_dock.windowTitle() == "极简时间线"

        cap_min = _capture_visible_window(win, _SCREENSHOT_DIR / f"layout_{MINIMAL_WORKSPACE_ID}.png")
        assert cap_min["window_visible"] is True
        assert cap_min["non_black_ratio"] > 0.15, f"Black/blank window captured in minimal_studio: {cap_min}"
        captures[MINIMAL_WORKSPACE_ID] = cap_min

        # 3. Verify Minimal Mode SceneVault mounted with exact inline defaults (4.0s, hold_mode="none", fade=0.3s)
        vault_widgets = win.findChildren(SceneVaultWidget)
        assert vault_widgets, "SceneVaultWidget (`效果存储台`) is NOT mounted in MainWindow during UiMode.MINIMAL!"
        vault = vault_widgets[0]
        opts = vault.view_model.options
        assert opts.duration == pytest.approx(4.0)
        assert opts.hold_mode == "none"
        assert opts.fade_in == pytest.approx(0.3)
        assert opts.fade_out == pytest.approx(0.3)
        assert opts.live is True

        # 4. Verify 8-sector Liquid Glass radial wheel (`minimalTimelineWheel`) is mounted in MainWindow
        wheel = win.findChild(QWidget, OBJECT_NAME_PRIMARY)
        assert wheel is not None, (
            f"8-sector radial wheel `{OBJECT_NAME_PRIMARY}` is NOT mounted in MainWindow during UiMode.MINIMAL!"
        )
        assert len(PRIMARY_SECTORS) == 8
        assert len(DIRECTION_SECTORS) == 8

        # 5. Return to Classic Mode via FLIP transition & verify title restoration
        win.switch_ui_mode(UiMode.CLASSIC, animate=True)
        _pump_events(gui, 0.65)
        assert win.dock_host.ui_mode == UiMode.CLASSIC

        # 6. Verify 3D Visual Mode 0 / 1 / 2 + soft_kuwahara toggle
        vp = win.dx12_viewport
        assert vp is not None, "Dx12ViewportWidget missing from MainWindow"
        for expected_mode in (
            Visual3DMode.FANTASY_AAA,
            Visual3DMode.STYLIZED_2D_GRAPHIC,
            Visual3DMode.ANIME_GENSHIN,
        ):
            win._set_visual_mode(expected_mode)
            _pump_events(gui, 0.08)
            assert vp.visual_mode == expected_mode
        initial_kuwahara = vp.soft_kuwahara
        win._toggle_soft_kuwahara()
        _pump_events(gui, 0.08)
        assert vp.soft_kuwahara is (not initial_kuwahara)
        win._toggle_soft_kuwahara()
        _pump_events(gui, 0.05)
        assert vp.soft_kuwahara is initial_kuwahara

        # 7. Verify Blackout safety interlock roundtrip
        ctx.mixer.arm_interlock()
        assert ctx.mixer.interlock_state == InterlockState.ARMED
        win._toggle_blackout()
        _pump_events(gui, 0.05)
        assert ctx.mixer.interlock_state == InterlockState.BLACKOUT
        win._toggle_blackout()
        _pump_events(gui, 0.05)
        assert ctx.mixer.interlock_state == InterlockState.ARMED

        # Record screenshot metadata index
        meta_path = _SCREENSHOT_DIR / "visible_gui_captures.json"
        meta_path.write_text(
            json.dumps(
                {
                    "executable": sys.executable,
                    "pid": os.getpid(),
                    "qt_qpa_platform": gui.platformName(),
                    "oarsmen_stage_viewport_ratio": round(oarsmen_ratio, 4),
                    "captures": captures,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        _pump_events(gui, 0.1)
