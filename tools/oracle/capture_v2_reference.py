"""Strictly read-only Windows visible-window reference capture for frozen v2.0.0.

Runs against `01-源码-worktree` using its release Python venv with:
- `QT_QPA_PLATFORM=windows` (visible native desktop window, NEVER offscreen)
- `PYTHONDONTWRITEBYTECODE=1` + isolated temp `QSettings` INI & `QASCADE_LOG_DIR`
  so ZERO files or registry keys in `01-源码-worktree` or user profile are mutated.
- Captures all 6 canonical workspaces + key individual drawing canvases/panels
  at `1440x900` logical geometry into `05-重构-v3-clean/reports/v2_screenshots/`.
- Cleanly shuts down all workers and closes the window so zero stray processes remain.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import shutil
import sys
import tempfile
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Hard read-only guard: never drop .pyc files into 01-源码-worktree
sys.dont_write_bytecode = True

WORKSPACE_ROOT = Path(os.environ.get("WUBAIJI_ORACLE_ROOT") or Path(__file__).resolve().parents[3])
V2_ROOT = WORKSPACE_ROOT / "01-源码-worktree"
V3_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = V3_ROOT / "reports" / "v2_screenshots"

LOGICAL_WIDTH = 1440
LOGICAL_HEIGHT = 900
WIN_X = 40
WIN_Y = 20

_CANONICAL_WORKSPACES = frozenset(
    {
        "v2_construction",
        "v2_arrangement",
        "v2_control",
        "v2_oarsmen",
        "v2_quad",
        "v2_minimal_studio",
    }
)


def _log(msg: str) -> None:
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def _non_black_ratio(rgb_bytes: bytes, width: int, height: int, luma_threshold: int = 8) -> float:
    import numpy as np

    arr = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape((height, width, 3))
    luma = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    return float(np.mean(luma > luma_threshold))


def _capture_hwnd_png(hwnd: int, out_path: Path) -> dict[str, Any]:
    """Capture visible window via Win32 PrintWindow (PW_RENDERFULLCONTENT=2)."""
    from PIL import Image, ImageGrab

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
    width, height = max(1, right - left), max(1, bottom - top)
    visible = bool(user32.IsWindowVisible(hwnd))

    img: Image.Image | None = None
    method = "PrintWindow"
    try:
        hwnd_dc = user32.GetWindowDC(hwnd)
        mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
        old_obj = gdi32.SelectObject(mfc_dc, bitmap)
        # PW_RENDERFULLCONTENT = 0x00000002 composites DX12 / DirectComposition surfaces
        ok = user32.PrintWindow(hwnd, mfc_dc, 2)
        if ok:

            class _BITMAPINFOHEADER(ctypes.Structure):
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

            bmi = _BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            buf = ctypes.create_string_buffer(width * height * 4)
            lines = gdi32.GetDIBits(mfc_dc, bitmap, 0, height, buf, ctypes.byref(bmi), 0)
            if lines == height:
                candidate = Image.frombuffer("RGBA", (width, height), buf, "raw", "BGRA", 0, 1).convert("RGB")
                if _non_black_ratio(candidate.tobytes(), width, height) > 0.01:
                    img = candidate
        gdi32.SelectObject(mfc_dc, old_obj)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mfc_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)
    except (OSError, RuntimeError, ValueError, TypeError, ctypes.ArgumentError):
        img = None

    if img is None:
        method = "ImageGrab"
        img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True).convert("RGB")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    nb_ratio = _non_black_ratio(img.tobytes(), img.width, img.height)
    return {
        "file": out_path.name,
        "path": str(out_path),
        "hwnd": hex(hwnd),
        "visible": visible,
        "window_rect": [left, top, right, bottom],
        "captured_size": [img.width, img.height],
        "capture_method": method,
        "bytes": out_path.stat().st_size,
        "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
        "non_black_ratio": round(nb_ratio, 4),
    }


def _collect_panel_geometries(win: Any) -> dict[str, Any]:
    ws = getattr(win, "_workbench_docking", None)
    if ws is None:
        return {}
    out: dict[str, Any] = {}
    for key, pane in ws.panels.items():
        with contextlib.suppress(RuntimeError, AttributeError):
            if pane.isClosed():
                continue
            area = pane.dockAreaWidget()
            is_cur = area is not None and area.currentDockWidget() is pane
            out[key] = {
                "title": pane.windowTitle(),
                "active_tab": bool(is_cur),
                "visible": bool(pane.isVisible()),
                "size": [pane.width(), pane.height()],
            }
    return out


def _setup_v2_environment() -> Path:
    if os.environ.get("QT_QPA_PLATFORM") != "windows":
        os.environ["QT_QPA_PLATFORM"] = "windows"
    os.environ["QASCADE_ALLOW_MULTI"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

    tmp_dir = Path(tempfile.mkdtemp(prefix="wubaiji_v2_oracle_capture_"))
    tmp_logs = tmp_dir / "logs"
    tmp_settings = tmp_dir / "settings"
    tmp_logs.mkdir(parents=True, exist_ok=True)
    tmp_settings.mkdir(parents=True, exist_ok=True)
    os.environ["QASCADE_LOG_DIR"] = str(tmp_logs)

    os.chdir(str(V2_ROOT))
    for p in (str(V2_ROOT / "render_lab"), str(V2_ROOT / "src"), str(V2_ROOT)):
        if p not in sys.path:
            sys.path.insert(0, p)

    os.environ.setdefault("QASCADE_CT_ENGINE", "1")
    os.environ.setdefault("QASCADE_CE_K2_KERNEL", "0")
    try:
        from qascade_ce._mount_ce import _mount_ce
        from qascade_ce.k2_kernel_veto import install as _install_k2_veto

        _mount_ce()
        _install_k2_veto()
    except (ImportError, OSError, RuntimeError) as exc:
        _log(f"[WARN] qascade_ce mount skipped: {exc}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    from PyQt6.QtCore import QSettings

    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_settings))
    return tmp_dir


def _build_capture_plan(win: Any, only_targets: set[str]) -> list[tuple[Any, int, str]]:
    from src.ui.workbench_dock_panels import open_dock_panel

    ws = getattr(win, "_workbench_docking", None)
    work_areas = getattr(win, "_main_work_areas", None)
    ui_mode = getattr(win, "_main_ui_mode", None)

    def _ensure_classic_area(area: str) -> None:
        if ui_mode is not None and ui_mode.mode != "classic":
            ui_mode.switch("classic", animate=False)
        if ws is not None and hasattr(ws, "quad_switcher"):
            ws.quad_switcher.restore_maximized()
        if work_areas is not None:
            work_areas.activate(area, animate=False, finalize_sizes=True)
            if getattr(work_areas, "_pending_size_area", None) == area:
                work_areas._recommended_sizes()

    def _ensure_minimal() -> None:
        if ws is not None and hasattr(ws, "quad_switcher"):
            ws.quad_switcher.restore_maximized()
        if ui_mode is not None:
            ui_mode.switch("minimal", animate=False)
        if work_areas is not None and getattr(work_areas, "_pending_size_area", None) == "minimal_studio":
            work_areas._recommended_sizes()

    def _open_and_maximize_panel(key: str) -> None:
        if ui_mode is not None and ui_mode.mode != "classic":
            ui_mode.switch("classic", animate=False)
        if ws is not None and hasattr(ws, "quad_switcher"):
            ws.quad_switcher.restore_maximized()
        open_dock_panel(win, key)
        from PyQt6.QtWidgets import QApplication

        QApplication.processEvents()
        if ws is not None and key in ws.panels:
            panel = ws.panels[key]
            area = panel.dockAreaWidget()
            if area is not None and hasattr(ws, "quad_switcher"):
                ws.quad_switcher.toggle_maximize(area)

    plan: list[tuple[Any, int, str]] = [
        (lambda: _ensure_classic_area("construction"), 4500, "v2_construction"),
        (lambda: _open_and_maximize_panel("scene3d_properties"), 1200, "v2_scene3d_properties"),
        (lambda: _ensure_classic_area("arrangement"), 2000, "v2_arrangement"),
        (lambda: _ensure_classic_area("control"), 2000, "v2_control"),
        (lambda: _ensure_classic_area("oarsmen"), 2500, "v2_oarsmen"),
        (lambda: _ensure_classic_area("quad"), 2500, "v2_quad"),
        (_ensure_minimal, 2500, "v2_minimal_studio"),
        (lambda: _ensure_classic_area("arrangement"), 800, ""),
        (lambda: _open_and_maximize_panel("topview"), 1400, "v2_topview"),
        (lambda: _open_and_maximize_panel("timeline"), 1200, "v2_timeline"),
        (lambda: _open_and_maximize_panel("programmer"), 1200, "v2_programmer"),
        (lambda: _open_and_maximize_panel("effects"), 1800, "v2_effect_browser"),
        (lambda: _open_and_maximize_panel("matrix"), 1400, "v2_matrix"),
        (lambda: _open_and_maximize_panel("route_animator"), 1400, "v2_route"),
        (lambda: _open_and_maximize_panel("modifier_studio"), 1400, "v2_modifier_studio"),
        (lambda: _open_and_maximize_panel("clip_studio"), 1400, "v2_clip_studio"),
        (lambda: _open_and_maximize_panel("dispatch"), 1200, "v2_dispatch"),
        (lambda: _open_and_maximize_panel("processor"), 1200, "v2_processor"),
        (lambda: _open_and_maximize_panel("audio_mod_draw"), 1400, "v2_audio_mod_draw"),
    ]
    return [item for item in plan if item[2] in only_targets] if only_targets else plan


def _write_manifest_and_close(
    win: Any,
    app: Any,
    manifest: dict[str, Any],
    only_targets: set[str],
) -> None:
    manifest_path = OUT_DIR / "v2_capture_manifest.json"
    manifest_to_write = manifest
    if only_targets and manifest_path.exists():
        with contextlib.suppress(OSError, ValueError, TypeError):
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            existing.setdefault("captures", {}).update(manifest["captures"])
            existing["menubar"] = manifest["menubar"]
            manifest_to_write = existing
    manifest_path.write_text(json.dumps(manifest_to_write, ensure_ascii=False, indent=2), encoding="utf-8")
    _log(f"[DONE] Wrote manifest: {manifest_path}")
    ws = getattr(win, "_workbench_docking", None)
    with contextlib.suppress(RuntimeError, AttributeError):
        if ws is not None and hasattr(ws, "quad_switcher"):
            ws.quad_switcher.restore_maximized()
    for dirty_attr in ("_dirty", "_is_dirty"):
        if hasattr(win, dirty_attr):
            with contextlib.suppress(RuntimeError, AttributeError):
                setattr(win, dirty_attr, False)
    if getattr(win, "_pm", None) is not None and hasattr(win._pm, "dirty"):
        with contextlib.suppress(RuntimeError, AttributeError):
            win._pm.dirty = False
    win.close()
    from PyQt6.QtCore import QTimer

    QTimer.singleShot(250, app.quit)


def main() -> int:
    tmp_dir = _setup_v2_environment()
    import main as v2_main
    from PyQt6.QtCore import QTimer

    app = v2_main._create_app(["capture_v2_reference.py"])
    splash = v2_main._build_splash()
    splash.show()
    app.processEvents()

    nm = v2_main._load_network_manager()
    pm = v2_main._load_project_manager()
    engine = v2_main._load_engine(nm, pm)

    for _ in range(18):
        splash._tick()
        app.processEvents()
    try:
        splash_record: dict[str, Any] = _capture_hwnd_png(int(splash.winId()), OUT_DIR / "v2_splash.png")
    except (OSError, RuntimeError, ValueError) as exc:
        splash_record = {"error": repr(exc)}
    splash.close()
    splash.deleteLater()
    app.processEvents()

    win = v2_main._build_ui(engine, nm, defer_native_layout=True)
    win.resize(LOGICAL_WIDTH, LOGICAL_HEIGHT)
    win.move(WIN_X, WIN_Y)
    v2_main._show_restored_window(win)
    win.showNormal()
    win.resize(LOGICAL_WIDTH, LOGICAL_HEIGHT)
    win.move(WIN_X, WIN_Y)
    win.raise_()
    win.activateWindow()
    app.processEvents()

    mb = win.menuBar()
    menubar_info = {
        "visible": bool(mb.isVisible()) if mb is not None else False,
        "geometry": [mb.x(), mb.y(), mb.width(), mb.height()] if mb is not None else [],
        "actions": [a.text() for a in mb.actions()] if mb is not None else [],
        "stylesheet": mb.styleSheet() if mb is not None else "",
    }
    _log(f"[MENUBAR] {menubar_info}")

    manifest: dict[str, Any] = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "executable": sys.executable,
        "pid": os.getpid(),
        "v2_root": str(V2_ROOT),
        "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM"),
        "logical_target_size": [LOGICAL_WIDTH, LOGICAL_HEIGHT],
        "device_pixel_ratio": float(win.devicePixelRatioF()),
        "window_title": win.windowTitle(),
        "splash": splash_record,
        "menubar": menubar_info,
        "captures": {},
        "errors": [],
    }

    only_targets = set(sys.argv[2:]) if len(sys.argv) >= 3 and sys.argv[1] == "--only" else set()
    plan = _build_capture_plan(win, only_targets)
    work_areas = getattr(win, "_main_work_areas", None)
    ui_mode = getattr(win, "_main_ui_mode", None)
    state = {"idx": 0}

    def _snap(name: str) -> None:
        win.raise_()
        app.processEvents()
        rec = _capture_hwnd_png(int(win.winId()), OUT_DIR / f"{name}.png")
        rec["logical_size"] = [win.width(), win.height()]
        rec["active_work_area"] = getattr(work_areas, "active", None)
        rec["ui_mode"] = getattr(ui_mode, "mode", None)
        rec["open_panels"] = _collect_panel_geometries(win)
        manifest["captures"][name] = rec
        _log(
            f"[CAPTURED] {name}.png size={rec['captured_size']} "
            f"visible={rec['visible']} non_black={rec['non_black_ratio']}"
        )

    def _step() -> None:
        idx = state["idx"]
        if idx >= len(plan):
            _write_manifest_and_close(win, app, manifest, only_targets)
            return
        action_fn, settle_ms, cap_name = plan[idx]
        state["idx"] = idx + 1
        try:
            action_fn()
        except (RuntimeError, OSError, ValueError, KeyError, AttributeError) as exc:
            err = f"step {cap_name or idx} action failed: {exc}\n{traceback.format_exc()}"
            _log(f"[ERROR] {err}")
            manifest["errors"].append(err)
            QTimer.singleShot(100, _step)
            return

        def _after_settle() -> None:
            if cap_name:
                try:
                    if (
                        cap_name in _CANONICAL_WORKSPACES
                        and work_areas is not None
                        and getattr(work_areas, "_pending_size_area", None) == work_areas.active
                    ):
                        work_areas._recommended_sizes()
                        app.processEvents()
                    _snap(cap_name)
                except (RuntimeError, OSError, ValueError, KeyError, AttributeError) as exc:
                    err = f"step {cap_name} capture failed: {exc}\n{traceback.format_exc()}"
                    _log(f"[ERROR] {err}")
                    manifest["errors"].append(err)
            QTimer.singleShot(150, _step)

        QTimer.singleShot(settle_ms, _after_settle)

    QTimer.singleShot(300, _step)
    code = app.exec()
    with contextlib.suppress(ImportError, RuntimeError, AttributeError):
        from qascade_ce import send_pipeline as _ce_send_pipeline

        _ce_send_pipeline.stop()
    with contextlib.suppress(RuntimeError, AttributeError):
        v2_main._destroy_python_owned_windows()
        v2_main._shutdown_observability()
    shutil.rmtree(tmp_dir, ignore_errors=True)
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
