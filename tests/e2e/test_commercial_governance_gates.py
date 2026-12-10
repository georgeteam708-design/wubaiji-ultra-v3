"""Commercial-Grade Static & Visible-Window Visual Governance Gate Suite.

- Static governance gates (`@pytest.mark.e2e`):
  Enforce brand icon SHA-256 lock, SSOT symbol uniqueness, zero inline QSS / scattered hex,
  100% QSS `role="..."` coverage, normalized AST function clone bans, cross-panel/security
  isolation, and file LOC + McCabe C901 complexity budgets.

- Visible-window GUI visual gates (`@pytest.mark.e2e` + `@pytest.mark.gui`):
  Run on live Windows desktop (`QT_QPA_PLATFORM=windows`, never `offscreen`) to verify light
  titlebar luminance (`L>=200`), light brand icon (`L>=145`), Warm-Ivory 2D canvases (`L>=190`,
  dark px `<3.5%`), non-crushed docks/toolbars/tabs, non-empty 3D Construction & Minimal Mode
  content, and v2.0.0 oracle SSIM/MAD/dark-px scorecard generation.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.quality.ast_redundancy import (  # noqa: E402
    REPO_ROOT,
    SRC_ROOT,
    GateResult,
    check_ast_function_clones,
    check_isolation_and_security,
    check_loc_and_complexity,
    check_no_inline_qss_and_scattered_hex,
    check_qss_role_coverage,
    check_ssot_symbols,
    format_actionable_findings,
)
from tools.quality.visual_metrics import (  # noqa: E402
    MAX_CANVAS_DARK_RATIO,
    MIN_CANVAS_LUMA,
    MIN_ICON_OPAQUE_LUMA,
    MIN_TITLEBAR_LUMA,
    check_brand_icon_assets,
    compare_screenshots_against_v2_oracle,
    compute_luminance,
    evaluate_3d_construction_content,
    evaluate_canvas_luminance,
    evaluate_icon_luminance,
    evaluate_minimal_mode_content,
    evaluate_non_crushed_docks_and_toolbars,
    evaluate_titlebar_luminance,
    load_rgb_array,
    write_governance_scorecard,
)


def _assert_gate_passed(result: GateResult) -> None:
    if not result.passed:
        formatted = "\n".join(format_actionable_findings((result,), max_per_gate=30))
        pytest.fail(f"{result.title} FAILED: {result.summary}\n{formatted}")


# =============================================================================
# Static Commercial Governance Gates (`@pytest.mark.e2e`)
# =============================================================================


@pytest.mark.e2e
def test_brand_icon_sha256_and_spec_locked() -> None:
    _assert_gate_passed(check_brand_icon_assets(REPO_ROOT))


@pytest.mark.e2e
def test_ssot_canonical_symbols_unique() -> None:
    _assert_gate_passed(check_ssot_symbols(SRC_ROOT))


@pytest.mark.e2e
def test_zero_inline_qss_and_scattered_hex_outside_tokens() -> None:
    _assert_gate_passed(check_no_inline_qss_and_scattered_hex(SRC_ROOT))


@pytest.mark.e2e
def test_qss_dynamic_role_coverage_100_percent() -> None:
    _assert_gate_passed(check_qss_role_coverage(SRC_ROOT))


@pytest.mark.e2e
def test_zero_ast_function_clones_ge_30_stmts() -> None:
    _assert_gate_passed(check_ast_function_clones(SRC_ROOT))


@pytest.mark.e2e
def test_zero_cross_panel_imports_priv_getattr_globals_and_unsafe_calls() -> None:
    _assert_gate_passed(check_isolation_and_security(SRC_ROOT))


@pytest.mark.e2e
def test_file_loc_caps_and_mccabe_complexity_budget() -> None:
    _assert_gate_passed(check_loc_and_complexity(SRC_ROOT, repo_root=REPO_ROOT))


# =============================================================================
# Real Visible-Window Windows Visual Governance Gate (`@pytest.mark.gui`)
# =============================================================================


def _pump(app: Any, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.015)


def _is_ci_environment() -> bool:
    return (
        os.environ.get("CI", "").strip().lower() in {"1", "true", "yes"}
        or os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"
    )


def _is_non_blank_capture(qimg: Any) -> bool:
    if qimg is None or qimg.isNull() or qimg.width() <= 0 or qimg.height() <= 0:
        return False
    luma = compute_luminance(load_rgb_array(qimg))
    return float((luma > 8.0).mean()) > 0.01


def _position_main_window(win: Any, gui: Any) -> None:
    screen = gui.primaryScreen()
    avail = screen.availableGeometry() if screen is not None else None
    if avail is not None and (avail.width() < 1480 or avail.height() < 930):
        win.setGeometry(avail.left(), avail.top(), 1440, 900)
    else:
        win.setGeometry(40, 30, 1440, 900)


def _capture_win32_qimage_with_meta(win: Any) -> tuple[Any, bool]:
    from PySide6.QtGui import QImage

    hwnd = int(win.winId())
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    rect = wt.RECT()
    assert bool(user32.GetWindowRect(hwnd, ctypes.byref(rect))), f"GetWindowRect failed for HWND {hex(hwnd)}"
    width = max(1, rect.right - rect.left)
    height = max(1, rect.bottom - rect.top)

    qimg: Any = None
    includes_nc_frame = False
    hwnd_dc = user32.GetWindowDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old_obj = gdi32.SelectObject(mem_dc, bmp)
    try:
        if user32.PrintWindow(hwnd, mem_dc, 2):

            class _BmiHeader(ctypes.Structure):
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

            bmi = _BmiHeader()
            bmi.biSize = ctypes.sizeof(_BmiHeader)
            bmi.biWidth = width
            bmi.biHeight = -height
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            buf = ctypes.create_string_buffer(width * height * 4)
            if gdi32.GetDIBits(mem_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0) == height:
                candidate = QImage(buf.raw, width, height, width * 4, QImage.Format.Format_ARGB32).copy()
                if _is_non_blank_capture(candidate):
                    qimg = candidate
                    includes_nc_frame = True
    finally:
        gdi32.SelectObject(mem_dc, old_obj)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)

    if qimg is None:
        screen = win.screen()
        if screen is not None:
            candidate = screen.grabWindow(hwnd).toImage()
            if _is_non_blank_capture(candidate):
                qimg = candidate
                includes_nc_frame = True
    if qimg is None:
        qimg = win.grab().toImage()
        includes_nc_frame = False
    return qimg, includes_nc_frame


def _capture_win32_qimage(win: Any) -> Any:
    qimg, _ = _capture_win32_qimage_with_meta(win)
    return qimg


def _check_win32_light_chrome(chrome_info: dict[str, Any], win_build: int, failures: list[str]) -> None:
    if not chrome_info.get("applied"):
        failures.append(f"[GUI-CHROME-UNAPPLIED] apply_win11_light_chrome did not apply: {chrome_info}")
        return
    if int(chrome_info.get("dark_mode_hr", 0)) != 0:
        failures.append(f"[GUI-CHROME-DARK-HR] DWMWA_USE_IMMERSIVE_DARK_MODE=0 failed: {chrome_info}")
    if win_build >= 22000 and int(chrome_info.get("caption_hr", 0)) != 0:
        failures.append(f"[GUI-CHROME-CAPTION-HR] DWMWA_CAPTION_COLOR failed: {chrome_info}")


def _check_titlebar_gate(
    cap_img: Any,
    *,
    layout_id: str,
    includes_nc_frame: bool,
    is_ci: bool,
    win_build: int,
    failures: list[str],
) -> None:
    tb = evaluate_titlebar_luminance(cap_img, min_median_luma=MIN_TITLEBAR_LUMA)
    if not is_ci:
        if not tb.passed:
            failures.append(
                f"[GUI-DARK-TITLEBAR] layout:{layout_id} "
                f"titlebar median_luma={tb.median_luma:.1f} < {MIN_TITLEBAR_LUMA:.1f}"
            )
        return
    # On Windows Server CI: build < 22000 lacks DWMWA_CAPTION_COLOR, and non-composited
    # headless sessions can yield an all-black (L<=2) PrintWindow NC strip even when DWM
    # caption attributes succeeded. Still strictly reject real dark-mode captions on build >= 22000.
    if win_build >= 22000 and includes_nc_frame and tb.median_luma > 2.0 and not tb.passed:
        failures.append(
            f"[GUI-DARK-TITLEBAR] layout:{layout_id} "
            f"titlebar median_luma={tb.median_luma:.1f} < {MIN_TITLEBAR_LUMA:.1f}"
        )


def _check_canvas_widget_warm_ivory(widget: Any, surface_name: str, failures: list[str]) -> None:
    if widget is None or not widget.isVisible() or widget.width() < 40 or widget.height() < 40:
        failures.append(f"[GUI-CANVAS-MISSING] {surface_name}: widget missing or collapsed")
        return
    qimg = widget.grab().toImage()
    metrics = evaluate_canvas_luminance(
        qimg,
        surface_name=surface_name,
        min_median_luma=MIN_CANVAS_LUMA,
        max_dark_ratio=MAX_CANVAS_DARK_RATIO,
    )
    if not metrics.passed:
        failures.append(
            f"[GUI-DARK-CANVAS] {surface_name}: median_luma={metrics.median_luma:.1f} "
            f"(need >={MIN_CANVAS_LUMA:.0f}), dark_px={metrics.dark_pixel_ratio:.1%} "
            f"(need <{MAX_CANVAS_DARK_RATIO:.1%})"
        )


def _check_standalone_2d_panel(registry: Any, ctx: Any, panel_id: str, gui: Any, failures: list[str]) -> None:
    if registry.get_spec(panel_id) is None and registry.get_panel(panel_id) is None:
        return
    widget = registry.create_panel_widget(panel_id, ctx)
    try:
        widget.resize(720, 480)
        widget.show()
        _pump(gui, 0.15)
        _check_canvas_widget_warm_ivory(widget, f"panel:{panel_id}", failures)
    finally:
        widget.close()
        widget.deleteLater()
        _pump(gui, 0.05)


def _check_menubar_and_qtads_chrome(win: Any, layout_id: str, failures: list[str]) -> None:
    from PySide6.QtWidgets import QAbstractButton, QWidget

    dock_css = str(win.dock_host.manager.styleSheet() or "")
    if dock_css != "":
        failures.append(
            f"[GUI-QTADS-DARK-CSS] layout:{layout_id} CDockManager.styleSheet() not cleared ({len(dock_css)}B)"
        )

    menubar = win.menuBar()
    if menubar is None or not menubar.isVisible():
        failures.append(f"[GUI-MENUBAR-HIDDEN] layout:{layout_id} QMenuBar is missing or hidden")
        return

    actions = [act for act in menubar.actions() if act.isVisible()]
    if len(actions) != 9:
        failures.append(
            f"[GUI-MENUBAR-COUNT] layout:{layout_id} expected 9 visible top-level menus, got {len(actions)}"
        )

    for act in actions:
        rect = menubar.actionGeometry(act)
        if rect.width() < 20 or rect.height() < 14 or rect.right() > menubar.width():
            failures.append(
                f"[GUI-MENUBAR-COLLAPSED] layout:{layout_id} menu `{act.text()}` "
                f"geometry={rect.width()}x{rect.height()} right={rect.right()} bar_w={menubar.width()}"
            )

    ext_btn = menubar.findChild(QAbstractButton, "qt_menubar_ext_button")
    if ext_btn is not None and ext_btn.isVisible():
        failures.append(
            f"[GUI-MENUBAR-OVERFLOW] layout:{layout_id} qt_menubar_ext_button is visible (menus overflowed)"
        )

    vp = win.dx12_viewport
    if vp is not None and vp.isVisible():
        tb = vp.findChild(QWidget, "dx12_viewport_toolbar")
        if tb is not None and tb.isVisible():
            tb_w = int(tb.width())
            for child in tb.children():
                if isinstance(child, QWidget) and child.isVisible():
                    g = child.geometry()
                    if g.right() > tb_w + 1:
                        failures.append(
                            f"[GUI-VP-TOOLBAR-CLIP] layout:{layout_id} `{child.objectName()}` "
                            f"right={g.right()} > toolbar_w={tb_w}"
                        )


@pytest.mark.e2e
@pytest.mark.gui
def test_visible_window_commercial_visual_and_layout_governance(gui: Any, tmp_path: Path) -> None:
    """Real Windows desktop visual parity, luminance, layout & v2 oracle scorecard gate."""
    if sys.platform != "win32":
        pytest.skip("Visible-window Win32 visual governance runs on Windows desktop only")
    assert os.environ.get("QT_QPA_PLATFORM") == "windows", (
        f"Visual governance GUI gate requires QT_QPA_PLATFORM='windows', got {os.environ.get('QT_QPA_PLATFORM')!r}"
    )

    from wubaiji.app import discover_and_register_panels
    from wubaiji.application.context import create_application_context
    from wubaiji.domain.enums import UiMode
    from wubaiji.ui.shell.main_window import MainWindow
    from wubaiji.ui.shell.registry import CLASSIC_LAYOUT_IDS, MINIMAL_WORKSPACE_ID, WorkspaceRegistry
    from wubaiji.ui.shell.win32_chrome import apply_win11_light_chrome
    from wubaiji.ui.theme.fonts import build_editor_ivory_palette, install_brand_fonts
    from wubaiji.ui.theme.icons import load_app_icon
    from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

    gui.setStyle("Fusion")
    gui.setPalette(build_editor_ivory_palette())
    install_brand_fonts(gui)
    icon = load_app_icon()
    if not icon.isNull():
        gui.setWindowIcon(icon)
    apply_master_stylesheet(gui)

    ctx = create_application_context(settings_path=tmp_path / "gov_gui_settings.json")
    registry = WorkspaceRegistry()
    discover_and_register_panels(registry, ctx)

    screenshot_dir = REPO_ROOT / "reports" / "screenshots"
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    gate_results: list[GateResult] = []
    failures: list[str] = []
    is_ci = _is_ci_environment()
    win_build = int(sys.getwindowsversion().build)

    win = MainWindow(ctx, registry=registry)
    try:
        _position_main_window(win, gui)
        win.show()
        chrome_info = apply_win11_light_chrome(win)
        _check_win32_light_chrome(chrome_info, win_build, failures)
        win.raise_()
        win.activateWindow()
        _pump(gui, 0.35)

        # 1. Brand icon luminance
        icon_metrics = evaluate_icon_luminance(
            win.windowIcon().pixmap(64, 64).toImage(),
            min_mean_luma=MIN_ICON_OPAQUE_LUMA,
        )
        if not icon_metrics.passed:
            failures.append(
                f"[GUI-ICON-DARK] window_icon mean_luma={icon_metrics.mean_luma:.1f} < {MIN_ICON_OPAQUE_LUMA:.1f}"
            )

        # 2. Cycle all 5 Classic layouts
        for layout_id in CLASSIC_LAYOUT_IDS:
            win.activate_classic_workspace(layout_id, animate=False)
            _pump(gui, 0.80 if layout_id == "construction" else 0.25)

            _check_menubar_and_qtads_chrome(win, layout_id, failures)

            cap_img, includes_nc = _capture_win32_qimage_with_meta(win)
            cap_img.save(str(screenshot_dir / f"layout_{layout_id}.png"), "PNG")

            _check_titlebar_gate(
                cap_img,
                layout_id=layout_id,
                includes_nc_frame=includes_nc,
                is_ci=is_ci,
                win_build=win_build,
                failures=failures,
            )

            geom_res = evaluate_non_crushed_docks_and_toolbars(win, layout_id=layout_id)
            gate_results.append(geom_res)
            if not geom_res.passed:
                failures.extend(format_actionable_findings((geom_res,)))

            if layout_id == "construction":
                c3d = evaluate_3d_construction_content(win)
                gate_results.append(c3d)
                if not c3d.passed:
                    failures.extend(format_actionable_findings((c3d,)))
            elif layout_id == "arrangement":
                _check_canvas_widget_warm_ivory(win.dock_host.panel_widget("topview"), "arrangement:topview", failures)
            elif layout_id == "control":
                _check_canvas_widget_warm_ivory(win.dock_host.panel_widget("monitor"), "control:monitor", failures)
            elif layout_id == "oarsmen":
                _check_canvas_widget_warm_ivory(win.dock_host.panel_widget("oarsmen_stage"), "oarsmen:stage", failures)

        # 3. Minimal Mode verification
        win.switch_ui_mode(UiMode.MINIMAL, animate=False)
        _pump(gui, 0.30)
        _check_menubar_and_qtads_chrome(win, MINIMAL_WORKSPACE_ID, failures)
        min_img = _capture_win32_qimage(win)
        min_img.save(str(screenshot_dir / f"layout_{MINIMAL_WORKSPACE_ID}.png"), "PNG")

        min_geom = evaluate_non_crushed_docks_and_toolbars(win, layout_id=MINIMAL_WORKSPACE_ID)
        gate_results.append(min_geom)
        if not min_geom.passed:
            failures.extend(format_actionable_findings((min_geom,)))

        min_content = evaluate_minimal_mode_content(win)
        gate_results.append(min_content)
        if not min_content.passed:
            failures.extend(format_actionable_findings((min_content,)))

        # 4. Standalone 2D canvases (`route`, `audio_mod_draw`)
        for extra_pid in ("route", "audio_mod_draw"):
            _check_standalone_2d_panel(registry, ctx, extra_pid, gui, failures)

        # 5. Compute v2.0.0 oracle SSIM/MAD/dark-px scorecard
        deltas = compare_screenshots_against_v2_oracle(repo_root=REPO_ROOT)
        write_governance_scorecard(gate_results, visual_deltas=deltas, repo_root=REPO_ROOT)

        assert not failures, "Visible-window visual governance gate failures:\n" + "\n".join(failures)
    finally:
        win.shutdown()
        win.close()
        ctx.close()
        _pump(gui, 0.1)
