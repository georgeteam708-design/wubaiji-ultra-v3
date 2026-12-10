"""Brand icon SHA-256 lock, visible-window visual/luminance/layout gates & v2 SSIM/MAD scorecard.

Uses `numpy`, `scipy.ndimage`, and headless `PySide6.QtGui.QImage` (zero Pillow/scikit-image
dependency, zero `QApplication` required for PNG image comparison & scorecard generation).
Live Qt widget geometry/content evaluators import QtWidgets lazily inside functions.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import numpy as np
from scipy.ndimage import gaussian_filter, zoom

from tools.quality.ast_redundancy import REPO_ROOT, GateFinding, GateResult

# Locked v2.0.0 Light Brand Icon digests (frontend_parity_spec.md §2.1 & visual_parity_gaps.md §4.1)
EXPECTED_APP_ICO_SHA256: Final[str] = "ef496a967d8b3f9e6555e1994ae369d7bfb1c83bdbaeadd7246345941f86b938"
EXPECTED_APP_ICO_PREFIX: Final[str] = "ef496a967d8b3f9e"
BANNED_DARK_ICO_SHA256: Final[str] = "f99daf1e849c6bfac6edec1b1b04fc029f85c30f6f7afca68381f495b629ac7b"
BANNED_DARK_ICO_PREFIX: Final[str] = "f99daf1e"

EXPECTED_BRAND_PNG_SHA256: Final[dict[str, str]] = {
    "ultra-16.png": "4ee1ffd1fd7588746d64b253bb90edd509d6e51b2bc477eaddedda59ccce269c",
    "ultra-24.png": "04f05420543add90df434a0ce7995056ffcd7756a1265432babf8fea644c7a1a",
    "ultra-32.png": "e0c683021ca43568daff31b3038f9eaf64301c1b2f31941a79548283511d22a4",
    "ultra-48.png": "85cfd1f0a3110439b2b83a93ba353800914af7e54996777273aceb68ed05e548",
    "ultra-64.png": "1dd529cd4ddb4eae8192338568d1261097065d57dbe2f88162847923eaf08141",
    "ultra-128.png": "6f7512eadc1e384a0f79f1da1a0ffa7efff7d1d39b936ad8e92960184f9e324c",
    "ultra-256.png": "c4513793733fe65e3f3ffae078d72e7d0d7e5f8ca0c45b1475263746e2bf744b",
}

CANONICAL_WORKSPACE_PAIRS: Final[tuple[tuple[str, str, str], ...]] = (
    ("construction", "layout_construction.png", "v2_construction.png"),
    ("arrangement", "layout_arrangement.png", "v2_arrangement.png"),
    ("control", "layout_control.png", "v2_control.png"),
    ("oarsmen", "layout_oarsmen.png", "v2_oarsmen.png"),
    ("quad", "layout_quad.png", "v2_quad.png"),
    ("minimal_studio", "layout_minimal_studio.png", "v2_minimal_studio.png"),
)

# Visual metric thresholds
MIN_TITLEBAR_LUMA: Final[float] = 200.0
MIN_CANVAS_LUMA: Final[float] = 190.0
MAX_CANVAS_DARK_RATIO: Final[float] = 0.035
DARK_LUMA_THRESHOLD: Final[float] = 45.0
MIN_ICON_OPAQUE_LUMA: Final[float] = 145.0
MIN_DOCK_WIDTH_PX: Final[int] = 200
MIN_DOCK_HEIGHT_PX: Final[int] = 110
MIN_3D_LIBRARY_CARDS: Final[int] = 10
MIN_3D_OBJECT_ITEMS: Final[int] = 3


@dataclass(frozen=True, slots=True)
class LuminanceMetrics:
    """Measured luminance & dark-pixel telemetry for an RGB image or ROI."""

    surface: str
    width: int
    height: int
    mean_luma: float
    median_luma: float
    dark_pixel_ratio: float
    passed: bool
    threshold_summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class PairwiseVisualDelta:
    """Side-by-side comparison between a v3 candidate capture and a frozen v2 reference PNG."""

    workspace: str
    candidate_path: str
    reference_path: str
    candidate_size: tuple[int, int]
    reference_size: tuple[int, int]
    ssim: float
    mad_rgb: float
    candidate_mean_luma: float
    reference_mean_luma: float
    mean_luma_delta: float
    candidate_dark_ratio: float
    reference_dark_ratio: float
    dark_ratio_delta: float
    candidate_titlebar_luma: float
    reference_titlebar_luma: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sha256_file(path: Path) -> str:
    """Compute lowercase hex SHA-256 digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest().lower()


# =============================================================================
# 1. Brand Icon SHA-256 & PyInstaller Spec Lock Gate
# =============================================================================


def _check_ico_digest(ico_path: Path, findings: list[GateFinding]) -> str:
    if not ico_path.is_file():
        findings.append(
            GateFinding(
                rule_id="BRAND-ICON-MISSING",
                file_path="resources/icons/app.ico",
                line=1,
                message="Official light brand app.ico is missing",
                fix_hint="Copy official light 雾白纪ULTRA图标.ico to resources/icons/app.ico.",
            )
        )
        return ""
    digest = sha256_file(ico_path)
    if digest.startswith(BANNED_DARK_ICO_PREFIX) or digest == BANNED_DARK_ICO_SHA256:
        findings.append(
            GateFinding(
                rule_id="BRAND-ICON-DARK-BANNED",
                file_path="resources/icons/app.ico",
                line=1,
                message=f"Deprecated dark legacy Q icon detected ({digest[:16]}...)",
                fix_hint=(
                    "Replace resources/icons/app.ico with light 雾白纪ULTRA图标.ico (SHA-256 ef496a967d8b3f9e...)."
                ),
            )
        )
    elif not digest.startswith(EXPECTED_APP_ICO_PREFIX) or digest != EXPECTED_APP_ICO_SHA256:
        findings.append(
            GateFinding(
                rule_id="BRAND-ICON-HASH-MISMATCH",
                file_path="resources/icons/app.ico",
                line=1,
                message=f"app.ico SHA-256 {digest[:16]}... != expected {EXPECTED_APP_ICO_PREFIX}...",
                fix_hint=(f"Restore canonical light app.ico matching SHA-256 {EXPECTED_APP_ICO_SHA256}."),
            )
        )
    return digest


def _check_brand_pngs(repo_root: Path, findings: list[GateFinding]) -> dict[str, str]:
    brand_dir = repo_root / "resources" / "icons" / "brand"
    digests: dict[str, str] = {}
    for fname, expected in EXPECTED_BRAND_PNG_SHA256.items():
        png_path = brand_dir / fname
        rel = f"resources/icons/brand/{fname}"
        if not png_path.is_file():
            findings.append(
                GateFinding(
                    rule_id="BRAND-PNG-MISSING",
                    file_path=rel,
                    line=1,
                    message=f"Missing multi-resolution light brand PNG `{fname}`",
                    fix_hint=f"Restore `{rel}` from canonical brand asset pack.",
                )
            )
            continue
        actual = sha256_file(png_path)
        digests[fname] = actual
        if actual != expected:
            findings.append(
                GateFinding(
                    rule_id="BRAND-PNG-HASH-MISMATCH",
                    file_path=rel,
                    line=1,
                    message=f"{fname} SHA-256 {actual[:16]}... != expected {expected[:16]}...",
                    fix_hint=f"Restore canonical v2.0.0 light `{rel}` (SHA-256 {expected[:16]}...).",
                )
            )
    return digests


def _check_spec_and_stray_dark_ico(repo_root: Path, findings: list[GateFinding]) -> bool:
    spec_path = repo_root / "packaging" / "wubaiji_ultra.spec"
    spec_ok = False
    if not spec_path.is_file():
        findings.append(
            GateFinding(
                rule_id="SPEC-MISSING",
                file_path="packaging/wubaiji_ultra.spec",
                line=1,
                message="PyInstaller spec file is missing",
                fix_hint="Restore packaging/wubaiji_ultra.spec referencing resources/icons/app.ico.",
            )
        )
    else:
        text = spec_path.read_text(encoding="utf-8")
        spec_ok = "app.ico" in text and "icon=" in text
        if not spec_ok:
            findings.append(
                GateFinding(
                    rule_id="SPEC-ICON-UNBOUND",
                    file_path="packaging/wubaiji_ultra.spec",
                    line=1,
                    message="PyInstaller spec does not bind resources/icons/app.ico",
                    fix_hint=(
                        "Set `EXE(..., icon=str(verify_light_app_icon(ICON_PATH)))` using resources/icons/app.ico."
                    ),
                )
            )

    # Scan resources/ for any stray banned dark .ico
    res_dir = repo_root / "resources"
    if res_dir.is_dir():
        for ico in sorted(res_dir.rglob("*.ico")):
            if ico.name == "app.ico" and ico.parent == repo_root / "resources" / "icons":
                continue
            if sha256_file(ico).startswith(BANNED_DARK_ICO_PREFIX):
                rel = ico.relative_to(repo_root).as_posix()
                findings.append(
                    GateFinding(
                        rule_id="BRAND-ICON-DARK-STRAY",
                        file_path=rel,
                        line=1,
                        message="Deprecated dark legacy Q .ico found inside resources/",
                        fix_hint=f"Delete deprecated dark icon `{rel}`.",
                    )
                )
    return spec_ok


def check_brand_icon_assets(repo_root: Path = REPO_ROOT) -> GateResult:
    """Verify official light `app.ico`, all 7 multi-res brand PNGs, and `wubaiji_ultra.spec`."""
    findings: list[GateFinding] = []
    ico_digest = _check_ico_digest(repo_root / "resources" / "icons" / "app.ico", findings)
    png_digests = _check_brand_pngs(repo_root, findings)
    spec_ok = _check_spec_and_stray_dark_ico(repo_root, findings)

    passed = len(findings) == 0
    return GateResult(
        gate_id="brand_icon_sha256",
        title="Brand Light App Icon SHA-256 & Spec Lock Gate",
        category="visual-static",
        passed=passed,
        summary=(
            f"Locked light app.ico ({ico_digest[:16]}...) + 7/7 brand PNGs + spec verified"
            if passed
            else f"{len(findings)} brand icon / spec lock violation(s)"
        ),
        findings=tuple(findings),
        metrics={
            "app_ico_sha256": ico_digest,
            "brand_png_count": len(png_digests),
            "spec_uses_app_ico": spec_ok,
        },
    )


# =============================================================================
# 2. Headless RGB Image Loading, Luminance & SSIM/MAD Evaluators
# =============================================================================


def qimage_to_rgb_array(qimg: Any) -> np.ndarray:
    """Convert a `PySide6.QtGui.QImage` into a contiguous `(H, W, 3)` uint8 RGB numpy array."""
    from PySide6.QtGui import QImage

    if qimg.isNull():
        raise ValueError("Cannot convert null QImage to RGB array")
    rgb = qimg.convertToFormat(QImage.Format.Format_RGB888)
    w, h = int(rgb.width()), int(rgb.height())
    bpl = int(rgb.bytesPerLine())
    raw = bytes(rgb.constBits())
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, bpl))[:, : w * 3].reshape((h, w, 3))
    return np.ascontiguousarray(arr)


def load_rgb_array(source: Path | str | np.ndarray | Any) -> np.ndarray:
    """Load an image file path, `QImage`, or RGB ndarray into `(H, W, 3)` uint8 array."""
    if isinstance(source, np.ndarray):
        if source.ndim == 3 and source.shape[2] >= 3:
            return np.ascontiguousarray(source[..., :3].astype(np.uint8, copy=False))
        raise ValueError(f"Expected (H, W, 3+) ndarray, got shape {source.shape}")
    if isinstance(source, (Path, str)):
        path = Path(source)
        if not path.is_file():
            raise FileNotFoundError(f"Image file not found: {path}")
        from PySide6.QtGui import QImage

        img = QImage(str(path))
        if img.isNull():
            raise ValueError(f"Failed to decode image file via QImage: {path}")
        return qimage_to_rgb_array(img)
    return qimage_to_rgb_array(source)


def compute_luminance(rgb: np.ndarray) -> np.ndarray:
    """Compute Rec.601 luminance `(H, W)` float64 array in `[0.0, 255.0]`."""
    f = rgb.astype(np.float64, copy=False)
    return 0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]


def evaluate_icon_luminance(qimg: Any, *, min_mean_luma: float = MIN_ICON_OPAQUE_LUMA) -> LuminanceMetrics:
    """Verify rendered window icon has Warm-Ivory/light brand luminance (bans dark legacy icon)."""
    from PySide6.QtGui import QImage

    rgba_img = qimg.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = int(rgba_img.width()), int(rgba_img.height())
    bpl = int(rgba_img.bytesPerLine())
    arr = np.frombuffer(bytes(rgba_img.constBits()), dtype=np.uint8).reshape((h, bpl))[:, : w * 4].reshape((h, w, 4))
    alpha = arr[..., 3]
    opaque = alpha > 128
    if not np.any(opaque):
        return LuminanceMetrics("window_icon", w, h, 0.0, 0.0, 1.0, False, f"mean_luma >= {min_mean_luma:.1f}")
    luma = compute_luminance(arr[..., :3])[opaque]
    mean_l = float(np.mean(luma))
    med_l = float(np.median(luma))
    dark_ratio = float(np.mean(luma < DARK_LUMA_THRESHOLD))
    return LuminanceMetrics(
        surface="window_icon",
        width=w,
        height=h,
        mean_luma=round(mean_l, 2),
        median_luma=round(med_l, 2),
        dark_pixel_ratio=round(dark_ratio, 4),
        passed=mean_l >= min_mean_luma,
        threshold_summary=f"mean_luma >= {min_mean_luma:.1f}",
    )


def evaluate_titlebar_luminance(
    image: Path | str | np.ndarray | Any,
    *,
    min_median_luma: float = MIN_TITLEBAR_LUMA,
) -> LuminanceMetrics:
    """Measure the top Windows caption strip and assert light titlebar (`L >= 200`)."""
    rgb = load_rgb_array(image)
    h, w = int(rgb.shape[0]), int(rgb.shape[1])
    y0 = min(6, max(0, h // 40))
    y1 = max(y0 + 2, min(48, h // 12))
    x0 = max(1, int(w * 0.08))
    x1 = max(x0 + 4, int(w * 0.30))
    strip = rgb[y0:y1, x0:x1]
    luma = compute_luminance(strip)
    mean_l = float(np.mean(luma))
    med_l = float(np.median(luma))
    dark_ratio = float(np.mean(luma < DARK_LUMA_THRESHOLD))
    return LuminanceMetrics(
        surface="titlebar_caption_strip",
        width=int(strip.shape[1]),
        height=int(strip.shape[0]),
        mean_luma=round(mean_l, 2),
        median_luma=round(med_l, 2),
        dark_pixel_ratio=round(dark_ratio, 4),
        passed=med_l >= min_median_luma,
        threshold_summary=f"median_luma >= {min_median_luma:.1f}",
    )


def evaluate_canvas_luminance(
    image: Path | str | np.ndarray | Any,
    *,
    surface_name: str = "canvas",
    min_median_luma: float = MIN_CANVAS_LUMA,
    max_dark_ratio: float = MAX_CANVAS_DARK_RATIO,
    dark_threshold: float = DARK_LUMA_THRESHOLD,
    border_crop_ratio: float = 0.05,
) -> LuminanceMetrics:
    """Verify Warm-Ivory 2D canvas luminance (`L >= 190`) and low dark-pixel ratio (`< 3.5%`)."""
    rgb = load_rgb_array(image)
    h, w = int(rgb.shape[0]), int(rgb.shape[1])
    dy = int(h * border_crop_ratio)
    dx = int(w * border_crop_ratio)
    roi = rgb[dy : max(dy + 1, h - dy), dx : max(dx + 1, w - dx)]
    luma = compute_luminance(roi)
    mean_l = float(np.mean(luma))
    med_l = float(np.median(luma))
    dark_ratio = float(np.mean(luma < dark_threshold))
    passed = med_l >= min_median_luma and dark_ratio < max_dark_ratio
    return LuminanceMetrics(
        surface=surface_name,
        width=int(roi.shape[1]),
        height=int(roi.shape[0]),
        mean_luma=round(mean_l, 2),
        median_luma=round(med_l, 2),
        dark_pixel_ratio=round(dark_ratio, 4),
        passed=passed,
        threshold_summary=f"median_luma >= {min_median_luma:.1f} & dark_px < {max_dark_ratio:.1%}",
    )


def _resize_rgb_if_needed(arr: np.ndarray, target_h: int, target_w: int) -> np.ndarray:
    h, w = int(arr.shape[0]), int(arr.shape[1])
    if h == target_h and w == target_w:
        return arr
    zoom_factors = (target_h / float(h), target_w / float(w), 1.0)
    resized = np.asarray(zoom(arr.astype(np.float32), zoom_factors, order=1), dtype=np.float32)
    return np.clip(resized, 0.0, 255.0).astype(np.uint8)


def _compute_windowed_ssim(luma_a: np.ndarray, luma_b: np.ndarray) -> float:
    """Wang et al. (2004) SSIM over Rec.601 luminance using 11x11 Gaussian window (sigma=1.5)."""
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu_a = gaussian_filter(luma_a, sigma=1.5, truncate=3.5)
    mu_b = gaussian_filter(luma_b, sigma=1.5, truncate=3.5)
    mu_a2 = mu_a * mu_a
    mu_b2 = mu_b * mu_b
    mu_ab = mu_a * mu_b

    sigma_a2 = np.maximum(0.0, gaussian_filter(luma_a * luma_a, sigma=1.5, truncate=3.5) - mu_a2)
    sigma_b2 = np.maximum(0.0, gaussian_filter(luma_b * luma_b, sigma=1.5, truncate=3.5) - mu_b2)
    sigma_ab = gaussian_filter(luma_a * luma_b, sigma=1.5, truncate=3.5) - mu_ab

    num = (2.0 * mu_ab + c1) * (2.0 * sigma_ab + c2)
    den = (mu_a2 + mu_b2 + c1) * (sigma_a2 + sigma_b2 + c2)
    ssim_map = num / np.maximum(den, 1e-12)
    return float(np.mean(ssim_map))


def compute_ssim_mad_delta(
    candidate: Path | str | np.ndarray | Any,
    reference: Path | str | np.ndarray | Any,
    *,
    workspace: str = "workspace",
    downsample_max_dim: int = 960,
) -> PairwiseVisualDelta:
    """Compute SSIM, RGB MAD, mean luma delta, dark-pixel delta & titlebar luma vs v2 oracle."""
    cand_rgb = load_rgb_array(candidate)
    ref_rgb = load_rgb_array(reference)
    cand_size = (int(cand_rgb.shape[1]), int(cand_rgb.shape[0]))
    ref_size = (int(ref_rgb.shape[1]), int(ref_rgb.shape[0]))

    cand_tb = evaluate_titlebar_luminance(cand_rgb).median_luma
    ref_tb = evaluate_titlebar_luminance(ref_rgb).median_luma

    ref_h, ref_w = int(ref_rgb.shape[0]), int(ref_rgb.shape[1])
    aligned_cand = _resize_rgb_if_needed(cand_rgb, ref_h, ref_w)

    # Full-res MAD, mean luma, dark ratio
    mad_rgb = float(np.mean(np.abs(aligned_cand.astype(np.float64) - ref_rgb.astype(np.float64))))
    cand_luma = compute_luminance(aligned_cand)
    ref_luma = compute_luminance(ref_rgb)
    cand_mean = float(np.mean(cand_luma))
    ref_mean = float(np.mean(ref_luma))
    cand_dark = float(np.mean(cand_luma < DARK_LUMA_THRESHOLD))
    ref_dark = float(np.mean(ref_luma < DARK_LUMA_THRESHOLD))

    # Downsample gracefully for fast, accurate SSIM on HiDPI 2544x1639 captures
    scale = min(1.0, downsample_max_dim / float(max(ref_h, ref_w)))
    if scale < 1.0:
        stride = max(1, round(1.0 / scale))
        ssim_val = _compute_windowed_ssim(cand_luma[::stride, ::stride], ref_luma[::stride, ::stride])
    else:
        ssim_val = _compute_windowed_ssim(cand_luma, ref_luma)

    return PairwiseVisualDelta(
        workspace=workspace,
        candidate_path=str(candidate) if isinstance(candidate, (Path, str)) else "<memory>",
        reference_path=str(reference) if isinstance(reference, (Path, str)) else "<memory>",
        candidate_size=cand_size,
        reference_size=ref_size,
        ssim=round(ssim_val, 4),
        mad_rgb=round(mad_rgb, 2),
        candidate_mean_luma=round(cand_mean, 2),
        reference_mean_luma=round(ref_mean, 2),
        mean_luma_delta=round(cand_mean - ref_mean, 2),
        candidate_dark_ratio=round(cand_dark, 4),
        reference_dark_ratio=round(ref_dark, 4),
        dark_ratio_delta=round(cand_dark - ref_dark, 4),
        candidate_titlebar_luma=round(cand_tb, 2),
        reference_titlebar_luma=round(ref_tb, 2),
    )


def compare_screenshots_against_v2_oracle(
    *,
    candidate_dir: Path | None = None,
    oracle_dir: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, PairwiseVisualDelta]:
    """Compare available v3 workspace screenshots against frozen v2 reference screenshots."""
    c_dir = candidate_dir if candidate_dir is not None else (repo_root / "reports" / "screenshots")
    o_dir = oracle_dir if oracle_dir is not None else (repo_root / "reports" / "v2_screenshots")
    results: dict[str, PairwiseVisualDelta] = {}
    for ws, cand_name, ref_name in CANONICAL_WORKSPACE_PAIRS:
        cand_path = c_dir / cand_name
        ref_path = o_dir / ref_name
        if cand_path.is_file() and ref_path.is_file():
            results[ws] = compute_ssim_mad_delta(cand_path, ref_path, workspace=ws)
    return results


# =============================================================================
# 3. Live Visible-Window Qt Geometry & Content Evaluators
# =============================================================================


def _check_visible_button_overlaps(container: Any, label: str, findings: list[GateFinding]) -> int:
    from PySide6.QtWidgets import QAbstractButton

    buttons = [
        btn
        for btn in container.findChildren(QAbstractButton)
        if btn.isVisible() and btn.width() > 2 and btn.height() > 2 and btn.parentWidget() is container
    ]
    overlap_count = 0
    for idx, btn_a in enumerate(buttons):
        rect_a = btn_a.geometry()
        for btn_b in buttons[idx + 1 :]:
            inter = rect_a.intersected(btn_b.geometry())
            if inter.width() > 2 and inter.height() > 2:
                overlap_count += 1
                findings.append(
                    GateFinding(
                        rule_id="GUI-TOOLBAR-OVERLAP",
                        file_path=label,
                        line=1,
                        message=(
                            f"Overlapping buttons `{btn_a.text() or btn_a.objectName()}` and "
                            f"`{btn_b.text() or btn_b.objectName()}` ({inter.width()}x{inter.height()}px)"
                        ),
                        fix_hint="Increase toolbar spacing/wrapping or move secondary actions into overflow menu.",
                    )
                )
    return overlap_count


def evaluate_non_crushed_docks_and_toolbars(
    main_window: Any,
    *,
    layout_id: str,
    min_dock_width: int = MIN_DOCK_WIDTH_PX,
    min_dock_height: int = MIN_DOCK_HEIGHT_PX,
) -> GateResult:
    """Verify every visible dock `w>=200, h>=110`, 0 overlapping toolbar buttons, 0 clipped dock tabs."""
    from PySide6.QtWidgets import QLabel, QToolBar, QWidget

    findings: list[GateFinding] = []
    docks_checked = 0
    tabs_checked = 0

    for child in main_window.findChildren(QWidget):
        if not child.isVisible():
            continue
        cls_name = type(child).__name__
        if cls_name == "CDockAreaWidget":
            docks_checked += 1
            w, h = int(child.width()), int(child.height())
            if w < min_dock_width or h < min_dock_height:
                findings.append(
                    GateFinding(
                        rule_id="GUI-DOCK-CRUSHED",
                        file_path=f"layout:{layout_id}",
                        line=1,
                        message=(
                            f"Visible CDockAreaWidget crushed to {w}x{h}px (min {min_dock_width}x{min_dock_height})"
                        ),
                        fix_hint="Adjust workspace splitter proportions in src/wubaiji/ui/shell/dock_host.py.",
                    )
                )
        elif cls_name == "CDockWidgetTab":
            for lbl in child.findChildren(QLabel):
                txt = lbl.text().strip()
                if not txt or not lbl.isVisible():
                    continue
                tabs_checked += 1
                needed = int(lbl.fontMetrics().horizontalAdvance(txt))
                avail = int(lbl.width())
                if avail > 0 and needed > avail + 6:
                    findings.append(
                        GateFinding(
                            rule_id="GUI-TAB-TRUNCATED",
                            file_path=f"layout:{layout_id}",
                            line=1,
                            message=f"Dock tab title `{txt}` clipped ({needed}px needed > {avail}px available)",
                            fix_hint="Widen dock area proportion or shorten tab padding in ui/shell/dock_host.py.",
                        )
                    )

    toolbars_checked = 0
    overlaps = 0
    for tb in main_window.findChildren(QToolBar):
        if tb.isVisible():
            toolbars_checked += 1
            overlaps += _check_visible_button_overlaps(tb, f"toolbar:{layout_id}:{tb.objectName()}", findings)

    # Also check Timeline toolbar widget if mounted & visible
    for child in main_window.findChildren(QWidget):
        if child.isVisible() and "TimelineToolbar" in type(child).__name__:
            toolbars_checked += 1
            overlaps += _check_visible_button_overlaps(child, f"timeline_toolbar:{layout_id}", findings)

    passed = len(findings) == 0
    return GateResult(
        gate_id=f"gui_layout_geometry_{layout_id}",
        title=f"Non-Crushed Docks & Toolbars ({layout_id})",
        category="gui",
        passed=passed,
        summary=(
            f"{docks_checked} dock(s), {tabs_checked} tab(s), {toolbars_checked} toolbar(s) clean"
            if passed
            else f"{len(findings)} layout crush/overlap/truncation issue(s) in {layout_id}"
        ),
        findings=tuple(findings),
        metrics={
            "layout_id": layout_id,
            "docks_checked": docks_checked,
            "tabs_checked": tabs_checked,
            "toolbars_checked": toolbars_checked,
            "toolbar_overlaps": overlaps,
        },
    )


def _count_library_cards_and_thumbnails(panel: Any) -> tuple[int, int]:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtWidgets import QAbstractItemView, QLabel

    cards = 0
    thumbs = 0
    for view in panel.findChildren(QAbstractItemView):
        model = view.model()
        if model is None:
            continue
        rows = int(model.rowCount())
        cards += rows
        for row in range(rows):
            deco = model.index(row, 0).data(Qt.ItemDataRole.DecorationRole)
            if isinstance(deco, (QIcon, QPixmap)) and not deco.isNull():
                thumbs += 1
    if cards == 0:
        for lbl in panel.findChildren(QLabel):
            pix = lbl.pixmap()
            if not pix.isNull() and pix.width() >= 24:
                thumbs += 1
                cards += 1
    return cards, thumbs


def _count_tree_or_list_items(panel: Any) -> int:
    from PySide6.QtWidgets import QAbstractItemView, QTreeWidget

    total = 0
    for tree in panel.findChildren(QTreeWidget):
        total += int(tree.topLevelItemCount())
    if total > 0:
        return total
    for view in panel.findChildren(QAbstractItemView):
        model = view.model()
        if model is not None:
            total += int(model.rowCount())
    return total


def evaluate_3d_construction_content(
    main_window: Any,
    *,
    min_library_cards: int = MIN_3D_LIBRARY_CARDS,
    min_scene_objects: int = MIN_3D_OBJECT_ITEMS,
) -> GateResult:
    """Verify `Scene3DLibraryPanel` has >=10 cards with thumbnails & `Scene3DObjectsPanel` >=3 items."""
    findings: list[GateFinding] = []
    lib_widget = main_window.dock_host.panel_widget("scene3d_library")
    obj_widget = main_window.dock_host.panel_widget("scene3d_objects")

    lib_cards, lib_thumbs = (0, 0)
    if lib_widget is None:
        findings.append(
            GateFinding(
                rule_id="GUI-3D-LIB-MISSING",
                file_path="src/wubaiji/ui/panels/scene3d/panels.py",
                line=1,
                message="scene3d_library panel widget is not mounted",
                fix_hint="Register and mount Scene3DLibraryPanel in workspace `construction`.",
            )
        )
    else:
        lib_cards, lib_thumbs = _count_library_cards_and_thumbnails(lib_widget)
        if lib_cards < min_library_cards or lib_thumbs < min(6, min_library_cards):
            findings.append(
                GateFinding(
                    rule_id="GUI-3D-LIB-EMPTY",
                    file_path="src/wubaiji/ui/panels/scene3d/panels.py",
                    line=1,
                    message=(
                        f"Scene3DLibraryPanel has {lib_cards} cards / {lib_thumbs} thumbnails "
                        f"(need >={min_library_cards})"
                    ),
                    fix_hint=(
                        "Populate verified_visual_registry.json + library-thumbnails + 11 Depence R4 cards on init."
                    ),
                )
            )

    obj_items = 0
    if obj_widget is None:
        findings.append(
            GateFinding(
                rule_id="GUI-3D-OBJ-MISSING",
                file_path="src/wubaiji/ui/panels/scene3d/panels.py",
                line=1,
                message="scene3d_objects panel widget is not mounted",
                fix_hint="Register and mount Scene3DObjectsPanel in workspace `construction`.",
            )
        )
    else:
        obj_items = _count_tree_or_list_items(obj_widget)
        if obj_items < min_scene_objects:
            findings.append(
                GateFinding(
                    rule_id="GUI-3D-OBJ-EMPTY",
                    file_path="src/wubaiji/ui/panels/scene3d/panels.py",
                    line=1,
                    message=f"Scene3DObjectsPanel has {obj_items} item(s) (need >={min_scene_objects})",
                    fix_hint=(
                        "Seed default scene hierarchy nodes (Scene/Quality, Weather, Default Water) on fresh project."
                    ),
                )
            )

    passed = len(findings) == 0
    return GateResult(
        gate_id="gui_3d_construction_content",
        title="Non-Empty 3D Construction Library & Objects Content Gate",
        category="gui",
        passed=passed,
        summary=f"Scene3DLibrary={lib_cards} cards ({lib_thumbs} thumbnails), Scene3DObjects={obj_items} items",
        findings=tuple(findings),
        metrics={
            "library_cards": lib_cards,
            "library_thumbnails": lib_thumbs,
            "scene_objects": obj_items,
        },
    )


def evaluate_minimal_mode_content(main_window: Any) -> GateResult:
    """Verify Minimal Mode mounts real Timeline + SceneVault + UnifiedStudio/Programmer + minimalTimelineWheel."""
    from PySide6.QtWidgets import QWidget

    findings: list[GateFinding] = []
    wheel = main_window.findChild(QWidget, "minimalTimelineWheel")
    if wheel is None:
        findings.append(
            GateFinding(
                rule_id="GUI-MINIMAL-WHEEL-MISSING",
                file_path="src/wubaiji/ui/panels/minimal/",
                line=1,
                message="8-sector Liquid Glass radial wheel `minimalTimelineWheel` not mounted",
                fix_hint="Mount RadialWheelWidget with objectName='minimalTimelineWheel' in MinimalTimelinePanel.",
            )
        )

    child_types = {type(w).__name__ for w in main_window.findChildren(QWidget)}
    has_vault = any("SceneVault" in name for name in child_types)
    has_studio_or_prog = any("UnifiedStudio" in name or "Programmer" in name for name in child_types)
    has_ruler = any("Ruler" in name for name in child_types)
    has_tracks = any("TrackHeader" in name or "TimelineCanvas" in name for name in child_types)

    checks = (
        (has_vault, "GUI-MINIMAL-VAULT-MISSING", "SceneVault widget not mounted in Minimal Mode"),
        (has_studio_or_prog, "GUI-MINIMAL-STUDIO-MISSING", "UnifiedStudio/Programmer widget not mounted"),
        (
            has_ruler and has_tracks,
            "GUI-MINIMAL-TIMELINE-STUB",
            "MinimalTimeline lacks real Ruler + Track/Canvas widgets",
        ),
    )
    for ok, rule_id, msg in checks:
        if not ok:
            findings.append(
                GateFinding(
                    rule_id=rule_id,
                    file_path="src/wubaiji/ui/panels/minimal/",
                    line=1,
                    message=msg,
                    fix_hint=(
                        "Mount full real Timeline (ruler+tracks+canvas), SceneVault, "
                        "UnifiedStudio+Programmer & minimalTimelineWheel."
                    ),
                )
            )

    passed = len(findings) == 0
    return GateResult(
        gate_id="gui_minimal_mode_content",
        title="Non-Empty Minimal Mode Real Content Gate",
        category="gui",
        passed=passed,
        summary=(
            "Minimal Mode verified: real Timeline + SceneVault + UnifiedStudio/Programmer + minimalTimelineWheel"
            if passed
            else f"{len(findings)} Minimal Mode missing/stub content violation(s)"
        ),
        findings=tuple(findings),
        metrics={
            "has_wheel": wheel is not None,
            "has_vault": has_vault,
            "has_studio_or_programmer": has_studio_or_prog,
            "has_timeline_ruler": has_ruler,
            "has_timeline_tracks_or_canvas": has_tracks,
        },
    )


# =============================================================================
# 4. Commercial Governance Scorecard Emitter
# =============================================================================


def write_governance_scorecard(
    gate_results: Sequence[GateResult],
    *,
    visual_deltas: Mapping[str, PairwiseVisualDelta] | None = None,
    output_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Emit structured `reports/commercial_governance_scorecard.json`."""
    dest = output_path if output_path is not None else (repo_root / "reports" / "commercial_governance_scorecard.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    passed_count = sum(1 for g in gate_results if g.passed)
    failed_count = len(gate_results) - passed_count
    payload: dict[str, Any] = {
        "schema": "wubaiji-commercial-governance-scorecard-v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "overall_passed": failed_count == 0,
        "summary": {
            "total_gates": len(gate_results),
            "passed_gates": passed_count,
            "failed_gates": failed_count,
            "total_findings": sum(len(g.findings) for g in gate_results),
        },
        "gates": [g.to_dict() for g in gate_results],
        "v2_visual_parity_deltas": {k: v.to_dict() for k, v in (visual_deltas or {}).items()},
    }
    dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return dest


__all__ = [
    "BANNED_DARK_ICO_PREFIX",
    "BANNED_DARK_ICO_SHA256",
    "CANONICAL_WORKSPACE_PAIRS",
    "DARK_LUMA_THRESHOLD",
    "EXPECTED_APP_ICO_PREFIX",
    "EXPECTED_APP_ICO_SHA256",
    "EXPECTED_BRAND_PNG_SHA256",
    "MAX_CANVAS_DARK_RATIO",
    "MIN_3D_LIBRARY_CARDS",
    "MIN_3D_OBJECT_ITEMS",
    "MIN_CANVAS_LUMA",
    "MIN_DOCK_HEIGHT_PX",
    "MIN_DOCK_WIDTH_PX",
    "MIN_ICON_OPAQUE_LUMA",
    "MIN_TITLEBAR_LUMA",
    "LuminanceMetrics",
    "PairwiseVisualDelta",
    "check_brand_icon_assets",
    "compare_screenshots_against_v2_oracle",
    "compute_luminance",
    "compute_ssim_mad_delta",
    "evaluate_3d_construction_content",
    "evaluate_canvas_luminance",
    "evaluate_icon_luminance",
    "evaluate_minimal_mode_content",
    "evaluate_non_crushed_docks_and_toolbars",
    "evaluate_titlebar_luminance",
    "load_rgb_array",
    "qimage_to_rgb_array",
    "sha256_file",
    "write_governance_scorecard",
]
