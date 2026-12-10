"""Tier-4 Windows Visible-Window Visual & Interaction Parity Harness.

Strictly adheres to local Windows desktop verification rules:
- Always launches GUI processes in the active Windows login session with
  explicit `QT_QPA_PLATFORM=windows` (NEVER `offscreen` or hidden windows).
- Uses the frozen reference EXE with its parent directory as `cwd` by default:
    `01-源码-worktree/dist/雾白纪ULTRA_v2_0_0_plain/雾白纪ULTRA/雾白纪ULTRA.exe`
- Captures visible client-area screenshots via Win32 `PrintWindow` (with
  `PW_RENDERFULLCONTENT` so DX12 swapchains and Qt chrome composite cleanly),
  falling back to desktop region `ImageGrab` when needed.
- Always records `(executable, pid, hwnd, visible, rect, dpi_scale, sha256,
  non_black_ratio)` and closes launched windows cleanly unless `--keep-open`.
- Provides windowed multi-channel SSIM (Wang et al. 2004, 11x11 Gaussian,
  sigma=1.5), PSNR, mean/max pixel delta, and visual diff heatmaps.

Usage:
    python tools/oracle/capture_ui_baseline.py emit-spec
    python tools/oracle/capture_ui_baseline.py self-test
    python tools/oracle/capture_ui_baseline.py capture-window --slot classic_construction_landing --dpi 100
    python tools/oracle/capture_ui_baseline.py compare --golden a.png --candidate b.png --min-ssim 0.99
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageGrab
from scipy.ndimage import gaussian_filter

WORKSPACE_ROOT = Path(os.environ.get("WUBAIJI_ORACLE_ROOT") or Path(__file__).resolve().parents[3])
REF_ROOT = WORKSPACE_ROOT / "01-源码-worktree"
FROZEN_EXE = REF_ROOT / "dist" / "雾白纪ULTRA_v2_0_0_plain" / "雾白纪ULTRA" / "雾白纪ULTRA.exe"
CLEAN_ROOT = Path(__file__).resolve().parents[2]
UI_BASELINE_DIR = CLEAN_ROOT / "golden_baselines" / "ui_visual"
SPEC_PATH = UI_BASELINE_DIR / "ui_baseline_spec.json"


# ── Golden Visual & Interaction Slot Spec ────────────────────────────────────

CANONICAL_GEOMETRIES = [
    {"id": "primary_1440x900", "width": 1440, "height": 900, "x": 80, "y": 40},
    {"id": "fhd_1920x1080", "width": 1920, "height": 1080, "x": 0, "y": 0},
]

DPI_SCALE_TARGETS = [
    {"percent": 100, "qt_scale_factor": "1.0", "dpi": 96},
    {"percent": 150, "qt_scale_factor": "1.5", "dpi": 144},
    {"percent": 200, "qt_scale_factor": "2.0", "dpi": 192},
]

GOLDEN_SCREENSHOT_SLOTS: list[dict[str, Any]] = [
    {
        "slot_id": "classic_construction_landing",
        "mode": "classic",
        "work_area": "construction",
        "title": "Classic 3D 建造 (Default Landing)",
        "shortcut": "Ctrl+Shift+1",
        "expected_panels": ["scene3d_view", "scene3d_objects", "scene3d_library", "scene3d_properties"],
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
    {
        "slot_id": "classic_arrangement_timeline",
        "mode": "classic",
        "work_area": "arrangement",
        "title": "Classic 编曲与时间线",
        "shortcut": "Ctrl+Shift+2",
        "expected_panels": ["timeline", "programme", "programmer", "topview"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "classic_control_network",
        "mode": "classic",
        "work_area": "control",
        "title": "Classic 控制接入与输出",
        "shortcut": "Ctrl+Shift+3",
        "expected_panels": ["network", "monitor", "fixture_groups", "patch"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "classic_oarsmen_stage",
        "mode": "classic",
        "work_area": "oarsmen",
        "title": "Classic 平面编排舞台 (Boat Oarsmen 92%+ GPU Stage)",
        "shortcut": None,
        "expected_panels": ["oarsmen_stage", "dispatch", "timeline"],
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
    {
        "slot_id": "classic_quad_all",
        "mode": "classic",
        "work_area": "quad",
        "title": "Classic 四分屏全能",
        "shortcut": "Ctrl+Shift+4",
        "expected_panels": [
            "scene3d_view",
            "scene3d_properties",
            "programmer",
            "timeline",
            "scene3d_library",
            "effects",
            "topview",
        ],
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
    {
        "slot_id": "minimal_mode_studio",
        "mode": "minimal",
        "work_area": "minimal_studio",
        "title": "Minimal Mode (统一效果创作台 + 效果存储台 SceneVault + 极简时间线)",
        "shortcut": "Ctrl+Shift+M",
        "expected_panels": ["scene3d_view", "programmer", "dispatch", "timeline"],
        "expected_title_overrides": {
            "programmer": "统一效果创作台",
            "dispatch": "效果存储台",
            "timeline": "极简时间线",
        },
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
    {
        "slot_id": "minimal_mode_radial_menu",
        "mode": "minimal",
        "work_area": "minimal_studio",
        "title": "MinimalTimeline 8-Sector Liquid Glass Radial Menu (394x394)",
        "interaction": "Hold RMB >= 120ms on DMX clip; verify 8 primary sectors + direction sub-ring",
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.20,
    },
    {
        "slot_id": "minimal_mode_parameter_lanes",
        "mode": "minimal",
        "work_area": "minimal_studio",
        "title": "MinimalTimeline BEYOND Expandable Bezier/ARM Parameter Lanes",
        "interaction": "Click bottom 9px edge of clip with effect_program_v3 or post_process_programs",
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "flip_transition_midpoint_190ms",
        "mode": "transition",
        "work_area": "classic_to_minimal",
        "title": "380ms Interruptible FLIP Liquid Glass Transition Midpoint (0 DX12 Black-Frame)",
        "interaction": "Trigger Ctrl+Shift+M; capture at ~190ms; verify live _GpuOverlay & non-black DX12 hero",
        "contains_dx12": True,
        "min_ssim": 0.950,
        "max_mean_rgb_diff": 6.0,
        "min_non_black_ratio": 0.20,
    },
    {
        "slot_id": "panel_effect_browser",
        "mode": "classic",
        "work_area": "arrangement",
        "title": "效果预设库 (Rhine Lab Dossier / CD Showcase)",
        "shortcut": "Ctrl+3",
        "expected_panels": ["effects"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "panel_matrix_slideshow",
        "mode": "classic",
        "work_area": "arrangement",
        "title": "矩阵幻灯片 (Matrix PPT + Pixel Engine)",
        "shortcut": "Ctrl+7",
        "expected_panels": ["matrix"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "panel_modifier_studio",
        "mode": "classic",
        "work_area": "arrangement",
        "title": "5-in-1 信号修改器工坊 (Modifier Studio)",
        "shortcut": None,
        "expected_panels": ["modifier_studio"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "panel_clip_studio",
        "mode": "classic",
        "work_area": "arrangement",
        "title": "Clip 附加处理 (Clip Studio)",
        "shortcut": "Ctrl+8",
        "expected_panels": ["clip_studio"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "panel_route_animator",
        "mode": "classic",
        "work_area": "arrangement",
        "title": "跑动编排 (Route Animator)",
        "shortcut": None,
        "expected_panels": ["route_animator"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "panel_processor_linker",
        "mode": "classic",
        "work_area": "control",
        "title": "关联器 Linker (Track Linker / SelfMap)",
        "shortcut": None,
        "expected_panels": ["processor"],
        "contains_dx12": False,
        "min_ssim": 0.990,
        "max_mean_rgb_diff": 1.5,
        "min_non_black_ratio": 0.25,
    },
    {
        "slot_id": "scene3d_mode0_fantasy_aaa",
        "mode": "classic",
        "work_area": "construction",
        "title": "3D Engine Mode 0 (Fantasy AAA)",
        "visual_3d_mode": 0,
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
    {
        "slot_id": "scene3d_mode1_stylized_2d",
        "mode": "classic",
        "work_area": "construction",
        "title": "3D Engine Mode 1 (Stylized 2D Graphic)",
        "visual_3d_mode": 1,
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
    {
        "slot_id": "scene3d_mode2_anime_genshin",
        "mode": "classic",
        "work_area": "construction",
        "title": "3D Engine Mode 2 (Anime / Genshin petalwake + painted-valley)",
        "visual_3d_mode": 2,
        "contains_dx12": True,
        "min_ssim": 0.980,
        "max_mean_rgb_diff": 3.0,
        "min_non_black_ratio": 0.15,
    },
]

INTERACTION_JOURNEYS = [
    {
        "id": "journey_mode_flip_zero_interrupt",
        "steps": [
            "Open real show 水仙十字.dmxt in Classic Mode (construction)",
            "Start playback (Space) -> verify DMX output flowing",
            "Press Ctrl+Shift+M to switch to Minimal Mode -> verify 380ms FLIP overlay, "
            "0 DX12 black frames, uninterrupted playback",
            "Rapidly press Ctrl+Shift+M mid-transition (~120ms) -> verify smooth spring velocity reversal",
            "Verify ui_mode persistence across cold restart",
        ],
    },
    {
        "id": "journey_scene_vault_drop_defaults",
        "steps": [
            "In Minimal Mode SceneVault, confirm inline defaults: "
            "duration=4.0s, hold_mode='none', fade_in=0.3s, fade_out=0.3s, live=True",
            "Click scene (< 6px drag) -> verify immediate live trigger without drag ghost",
            "Drag scene (>= 6px cross-slot) onto DMX track -> verify 156x33 drag ghost and non-modal drop preview",
        ],
    },
    {
        "id": "journey_radial_wheel_and_pen_brush",
        "steps": [
            "Pen tool (or Alt+LMB drag >= 0.024s) on DMX track -> creates placeholder clip '制作效果'",
            "Right-button hold >= 120ms on clip -> 8-sector radial wheel opens (394px logical diameter)",
            "Drag >= 70px through '过渡方向' (-45 deg) -> direction sub-ring opens with 8 directions",
            "Release on '左 → 右' (ltr) -> undoable clip fade direction update committed",
        ],
    },
    {
        "id": "journey_dpi_layout_fidelity",
        "steps": [
            "Run primary layout capture at QT_SCALE_FACTOR = 1.0 (100%), 1.5 (150%), 2.0 (200%)",
            "Assert zero clipped toolbar buttons, zero overlapping tabs, and bounding-box delta <= 2 logical px",
        ],
    },
    {
        "id": "journey_heavy_show_no_stall",
        "steps": [
            "Load 喷泉编曲至冬7.0.dmxt (4,889 fixtures, night show) with DX12 viewport visible",
            "Play for 30s and measure frame intervals -> assert zero >100ms frame stalls",
        ],
    },
]


def build_spec() -> dict[str, Any]:
    return {
        "schema_version": "wubaiji.ui_visual_baseline_spec/v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "qt_qpa_platform": "windows",
        "reference_exe": "<external-v2-oracle>/dist/雾白纪ULTRA_v2_0_0_plain/雾白纪ULTRA/雾白纪ULTRA.exe",
        "reference_exe_cwd": "<external-v2-oracle>/dist/雾白纪ULTRA_v2_0_0_plain/雾白纪ULTRA",
        "reference_exe_exists": FROZEN_EXE.exists(),
        "reference_source_entry": "<external-v2-oracle>/main.py",
        "canonical_geometries": CANONICAL_GEOMETRIES,
        "dpi_scale_targets": DPI_SCALE_TARGETS,
        "layout_bbox_tolerance_logical_px": 2,
        "slot_count": len(GOLDEN_SCREENSHOT_SLOTS),
        "slots": GOLDEN_SCREENSHOT_SLOTS,
        "interaction_journeys": INTERACTION_JOURNEYS,
        "matrix_total_captures": len(GOLDEN_SCREENSHOT_SLOTS) * len(DPI_SCALE_TARGETS),
    }


def emit_spec(path: Path = SPEC_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    spec = build_spec()
    raw = json.dumps(spec, ensure_ascii=False, indent=2)
    path.write_text(raw, encoding="utf-8")
    sys.stdout.write(
        f"[OK] Wrote UI visual baseline spec: {path} "
        f"({spec['slot_count']} slots x {len(DPI_SCALE_TARGETS)} DPI "
        f"= {spec['matrix_total_captures']} target captures)\n"
    )
    return path


# ── Pure NumPy/SciPy Windowed Multi-Channel SSIM ─────────────────────────────


@dataclass(frozen=True)
class ImageCompareResult:
    golden_path: str
    candidate_path: str
    golden_size: tuple[int, int]
    candidate_size: tuple[int, int]
    size_matched: bool
    ssim: float
    psnr_db: float
    mean_abs_rgb_diff: float
    max_abs_rgb_diff: int
    golden_non_black_ratio: float
    candidate_non_black_ratio: float
    min_ssim_threshold: float
    passed: bool


def _non_black_ratio(rgb_u8: np.ndarray, luma_threshold: int = 8) -> float:
    luma = 0.299 * rgb_u8[..., 0] + 0.587 * rgb_u8[..., 1] + 0.114 * rgb_u8[..., 2]
    return float(np.mean(luma > luma_threshold))


def compute_ssim_rgb(img_a: np.ndarray, img_b: np.ndarray, *, sigma: float = 1.5) -> float:
    """Compute Wang et al. (2004) mean Gaussian-windowed SSIM across RGB channels."""
    if img_a.shape != img_b.shape:
        raise ValueError(f"Image shapes differ: {img_a.shape} vs {img_b.shape}")
    a = img_a.astype(np.float64)
    b = img_b.astype(np.float64)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    scores = []
    for ch in range(a.shape[2] if a.ndim == 3 else 1):
        xa = a[..., ch] if a.ndim == 3 else a
        xb = b[..., ch] if b.ndim == 3 else b
        mu_a = gaussian_filter(xa, sigma=sigma, truncate=3.5)
        mu_b = gaussian_filter(xb, sigma=sigma, truncate=3.5)
        mu_a2 = mu_a * mu_a
        mu_b2 = mu_b * mu_b
        mu_ab = mu_a * mu_b
        sig_a2 = np.maximum(0.0, gaussian_filter(xa * xa, sigma=sigma, truncate=3.5) - mu_a2)
        sig_b2 = np.maximum(0.0, gaussian_filter(xb * xb, sigma=sigma, truncate=3.5) - mu_b2)
        sig_ab = gaussian_filter(xa * xb, sigma=sigma, truncate=3.5) - mu_ab
        num = (2.0 * mu_ab + c1) * (2.0 * sig_ab + c2)
        den = (mu_a2 + mu_b2 + c1) * (sig_a2 + sig_b2 + c2)
        scores.append(float(np.mean(num / den)))
    return float(np.mean(scores))


def compare_images(
    golden_path: Path,
    candidate_path: Path,
    *,
    min_ssim: float = 0.990,
    max_mean_diff: float = 1.5,
    min_non_black: float = 0.10,
    diff_out: Path | None = None,
) -> ImageCompareResult:
    ga = Image.open(golden_path).convert("RGB")
    cb = Image.open(candidate_path).convert("RGB")
    size_matched = ga.size == cb.size
    if not size_matched:
        return ImageCompareResult(
            golden_path=str(golden_path),
            candidate_path=str(candidate_path),
            golden_size=ga.size,
            candidate_size=cb.size,
            size_matched=False,
            ssim=0.0,
            psnr_db=0.0,
            mean_abs_rgb_diff=255.0,
            max_abs_rgb_diff=255,
            golden_non_black_ratio=_non_black_ratio(np.asarray(ga)),
            candidate_non_black_ratio=_non_black_ratio(np.asarray(cb)),
            min_ssim_threshold=min_ssim,
            passed=False,
        )
    a = np.asarray(ga, dtype=np.uint8)
    b = np.asarray(cb, dtype=np.uint8)
    abs_diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    mse = float(np.mean(abs_diff.astype(np.float64) ** 2))
    psnr = float("inf") if mse == 0.0 else float(20.0 * np.log10(255.0 / np.sqrt(mse)))
    mean_diff = float(np.mean(abs_diff))
    max_diff = int(np.max(abs_diff))
    ssim_val = 1.0 if mse == 0.0 else compute_ssim_rgb(a, b)
    nb_g = _non_black_ratio(a)
    nb_c = _non_black_ratio(b)

    if diff_out is not None:
        amplified = np.clip(abs_diff * 8, 0, 255).astype(np.uint8)
        diff_out.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(amplified, mode="RGB").save(diff_out)

    passed = (ssim_val >= min_ssim) and (mean_diff <= max_mean_diff) and (nb_c >= min_non_black)
    return ImageCompareResult(
        golden_path=str(golden_path),
        candidate_path=str(candidate_path),
        golden_size=ga.size,
        candidate_size=cb.size,
        size_matched=True,
        ssim=round(ssim_val, 6),
        psnr_db=999.0 if np.isinf(psnr) else round(psnr, 3),
        mean_abs_rgb_diff=round(mean_diff, 4),
        max_abs_rgb_diff=max_diff,
        golden_non_black_ratio=round(nb_g, 4),
        candidate_non_black_ratio=round(nb_c, 4),
        min_ssim_threshold=min_ssim,
        passed=passed,
    )


# ── Win32 Visible Window Discovery, Positioning & Capture ────────────────────


def _find_visible_windows_for_pid(pid: int) -> list[tuple[int, str, tuple[int, int, int, int]]]:
    user32 = ctypes.windll.user32
    found: list[tuple[int, str, tuple[int, int, int, int]]] = []
    enum_proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        win_pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
        if win_pid.value != pid:
            return True
        rect = wt.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 200 or h < 150:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        found.append((int(hwnd), buf.value, (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    user32.EnumWindows(enum_proc(_cb), 0)
    found.sort(key=lambda item: (item[2][2] - item[2][0]) * (item[2][3] - item[2][1]), reverse=True)
    return found


def _capture_hwnd_png(hwnd: int, rect: tuple[int, int, int, int], out_path: Path) -> tuple[int, int]:
    """Capture visible window via PrintWindow (PW_RENDERFULLCONTENT=2), fallback ImageGrab."""
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    left, top, right, bottom = rect
    width, height = max(1, right - left), max(1, bottom - top)

    img: Image.Image | None = None
    try:
        hwnd_dc = user32.GetWindowDC(hwnd)
        mfc_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
        old_obj = gdi32.SelectObject(mfc_dc, bitmap)
        # PW_RENDERFULLCONTENT = 0x00000002 captures DirectComposition/DX12 surfaces on Win10/11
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
                if _non_black_ratio(np.asarray(candidate)) > 0.01:
                    img = candidate
        gdi32.SelectObject(mfc_dc, old_obj)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mfc_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)
    except (OSError, RuntimeError, ValueError, TypeError, ctypes.ArgumentError):
        img = None

    if img is None:
        img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True).convert("RGB")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return img.size


def _close_process_cleanly(proc: subprocess.Popen[Any], hwnd: int | None, timeout_sec: float = 8.0) -> bool:
    wm_close = 0x0010
    if hwnd is not None and proc.poll() is None:
        with contextlib.suppress(OSError, ValueError):
            ctypes.windll.user32.PostMessageW(hwnd, wm_close, 0, 0)
        try:
            proc.wait(timeout=timeout_sec)
            return True
        except subprocess.TimeoutExpired:
            pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
            return True
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)
    return proc.poll() is not None


def capture_window(
    *,
    executable: Path,
    extra_args: list[str],
    cwd: Path,
    slot_id: str,
    dpi_percent: int,
    width: int,
    height: int,
    startup_timeout_sec: float,
    settle_sec: float,
    out_dir: Path,
    keep_open: bool,
) -> dict[str, Any]:
    if not executable.exists():
        raise FileNotFoundError(f"Executable not found: {executable}")

    env = os.environ.copy()
    # Hard rule: visible native Windows desktop window; never offscreen!
    env["QT_QPA_PLATFORM"] = "windows"
    env["QT_SCALE_FACTOR"] = f"{dpi_percent / 100.0:.2f}"

    cmd = [str(executable), *extra_args]
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env)
    hwnd: int | None = None
    title = ""
    rect = (0, 0, 0, 0)
    try:
        deadline = time.monotonic() + startup_timeout_sec
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Process exited prematurely with code {proc.returncode}")
            wins = _find_visible_windows_for_pid(proc.pid)
            # Prefer main window with non-splash dimensions (>= 640x400)
            main_wins = [w for w in wins if (w[2][2] - w[2][0]) >= 640 and (w[2][3] - w[2][1]) >= 400]
            if main_wins:
                hwnd, title, rect = main_wins[0]
                break
            time.sleep(0.25)
        if hwnd is None:
            wins = _find_visible_windows_for_pid(proc.pid)
            if not wins:
                raise TimeoutError(f"No visible window appeared for PID {proc.pid} within {startup_timeout_sec}s")
            hwnd, title, rect = wins[0]

        user32 = ctypes.windll.user32
        user32.MoveWindow(hwnd, 40, 20, width, height, True)
        time.sleep(settle_sec)
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        rect = (r.left, r.top, r.right, r.bottom)
        is_visible = bool(user32.IsWindowVisible(hwnd))

        png_path = out_dir / f"{slot_id}_dpi{dpi_percent}.png"
        cap_w, cap_h = _capture_hwnd_png(hwnd, rect, png_path)
        arr = np.asarray(Image.open(png_path).convert("RGB"))
        record = {
            "slot_id": slot_id,
            "captured_at_utc": datetime.now(UTC).isoformat(),
            "executable": str(executable),
            "cwd": str(cwd),
            "pid": proc.pid,
            "hwnd": hex(hwnd),
            "window_title": title,
            "window_visible": is_visible,
            "window_rect": list(rect),
            "captured_size": [cap_w, cap_h],
            "dpi_percent": dpi_percent,
            "qt_qpa_platform": "windows",
            "png_file": png_path.name,
            "png_bytes": png_path.stat().st_size,
            "png_sha256": hashlib.sha256(png_path.read_bytes()).hexdigest(),
            "non_black_ratio": round(_non_black_ratio(arr), 4),
            "kept_open": keep_open,
        }
        meta_path = out_dir / f"{slot_id}_dpi{dpi_percent}.json"
        meta_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        sys.stdout.write(
            f"[OK] Captured {png_path.name}: exe={executable.name} pid={proc.pid} "
            f"visible={is_visible} size={cap_w}x{cap_h} non_black={record['non_black_ratio']}\n"
        )
        return record
    finally:
        if not keep_open:
            exited = _close_process_cleanly(proc, hwnd)
            # Clean up any child helper processes launched under the exact EXE if still alive
            if not exited:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)


def run_self_test() -> int:
    import tempfile

    rng = np.random.default_rng(42)
    base = np.zeros((128, 128, 3), dtype=np.uint8)
    base[:, :, 0] = np.linspace(40, 240, 128, dtype=np.uint8)[None, :]
    base[:, :, 1] = np.linspace(220, 60, 128, dtype=np.uint8)[:, None]
    base[:, :, 2] = 140
    noisy = np.clip(base.astype(np.int16) + rng.integers(-40, 41, size=base.shape), 0, 255).astype(np.uint8)
    black = np.zeros_like(base)

    with tempfile.TemporaryDirectory(prefix="wubaiji_ui_ssim_") as tmp:
        tp = Path(tmp)
        p_base = tp / "base.png"
        p_same = tp / "same.png"
        p_noisy = tp / "noisy.png"
        p_black = tp / "black.png"
        p_diff = tp / "diff.png"
        Image.fromarray(base).save(p_base)
        Image.fromarray(base).save(p_same)
        Image.fromarray(noisy).save(p_noisy)
        Image.fromarray(black).save(p_black)

        r_same = compare_images(p_base, p_same, min_ssim=0.99)
        r_noisy = compare_images(p_base, p_noisy, min_ssim=0.99, diff_out=p_diff)
        r_black = compare_images(p_base, p_black, min_ssim=0.99, min_non_black=0.15)
        assert r_same.passed, f"Identity failed: {r_same}"
        assert r_same.ssim == 1.0, f"Identity failed: {r_same}"
        assert not r_noisy.passed, f"Noise probe failed: {r_noisy}"
        assert r_noisy.ssim < 0.85, f"Noise probe failed: {r_noisy}"
        assert p_diff.exists(), f"Noise probe failed: {r_noisy}"
        assert not r_black.passed, f"Black-frame probe failed: {r_black}"
        assert r_black.candidate_non_black_ratio == 0.0, f"Black-frame probe failed: {r_black}"
        sys.stdout.write(
            f"[PASS] UI Visual Harness self-test OK: identical_ssim={r_same.ssim}, "
            f"noisy_ssim={r_noisy.ssim}, black_non_black_ratio={r_black.candidate_non_black_ratio}\n"
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Tier-4 Windows Visual & Interaction Parity Harness.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_spec = sub.add_parser("emit-spec", help="Write golden_baselines/ui_visual/ui_baseline_spec.json")
    p_spec.add_argument("--out", type=Path, default=SPEC_PATH)

    sub.add_parser("self-test", help="Verify SSIM math, diff image output, and black-frame detector")

    p_cap = sub.add_parser("capture-window", help="Launch visible Windows app and capture golden screenshot")
    p_cap.add_argument("--exe", type=Path, default=FROZEN_EXE)
    p_cap.add_argument("--cwd", type=Path, default=None)
    p_cap.add_argument("--arg", action="append", default=[], dest="extra_args")
    p_cap.add_argument("--slot", default="classic_construction_landing")
    p_cap.add_argument("--dpi", type=int, default=100, choices=[100, 150, 200])
    p_cap.add_argument("--width", type=int, default=1440)
    p_cap.add_argument("--height", type=int, default=900)
    p_cap.add_argument("--startup-timeout", type=float, default=35.0)
    p_cap.add_argument("--settle", type=float, default=3.0)
    p_cap.add_argument("--out-dir", type=Path, default=UI_BASELINE_DIR / "reference")
    p_cap.add_argument("--keep-open", action="store_true")

    p_cmp = sub.add_parser("compare", help="Compare candidate screenshot against golden baseline")
    p_cmp.add_argument("--golden", type=Path, required=True)
    p_cmp.add_argument("--candidate", type=Path, required=True)
    p_cmp.add_argument("--min-ssim", type=float, default=0.990)
    p_cmp.add_argument("--max-mean-diff", type=float, default=1.5)
    p_cmp.add_argument("--min-non-black", type=float, default=0.10)
    p_cmp.add_argument("--diff-out", type=Path, default=None)
    p_cmp.add_argument("--json-out", type=Path, default=None)

    args = parser.parse_args()
    if args.cmd == "emit-spec":
        emit_spec(args.out)
        return 0
    if args.cmd == "self-test":
        return run_self_test()
    if args.cmd == "capture-window":
        cwd = args.cwd if args.cwd is not None else args.exe.parent
        capture_window(
            executable=args.exe,
            extra_args=args.extra_args,
            cwd=cwd,
            slot_id=args.slot,
            dpi_percent=args.dpi,
            width=args.width,
            height=args.height,
            startup_timeout_sec=args.startup_timeout,
            settle_sec=args.settle,
            out_dir=args.out_dir,
            keep_open=args.keep_open,
        )
        return 0
    if args.cmd == "compare":
        res = compare_images(
            args.golden,
            args.candidate,
            min_ssim=args.min_ssim,
            max_mean_diff=args.max_mean_diff,
            min_non_black=args.min_non_black,
            diff_out=args.diff_out,
        )
        if args.json_out:
            args.json_out.write_text(json.dumps(asdict(res), ensure_ascii=False, indent=2), encoding="utf-8")
        sys.stdout.write(
            f"[{'PASS' if res.passed else 'FAIL'}] ssim={res.ssim} psnr={res.psnr_db}dB "
            f"mean_diff={res.mean_abs_rgb_diff} non_black={res.candidate_non_black_ratio}\n"
        )
        return 0 if res.passed else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
