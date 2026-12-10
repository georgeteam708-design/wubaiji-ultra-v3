"""Cached SVG / icon / art asset loader backed by `resources/icons/manifest.json`.

Design invariants:
- `IconManifestIndex` is pure Python (ZERO Qt imports) so Tier-1 unit tests verify all
  737 pruned Tabler SVGs (537 names), 122 art assets, 4 splitters, 8 brand assets (`app.ico`),
  and all 52 toolbar icon entries cleanly without `QApplication`.
- Qt rendering (`load_tabler_pixmap`, `load_tabler_icon`, `load_toolbar_icon`, `load_art_pixmap`,
  `load_app_icon`) rasterizes crisp HiDPI `QPixmap`s at `round(size * dpr)` with
  `setDevicePixelRatio(dpr)` and LRU caching via `PySide6.QtSvg.QSvgRenderer`.
- Zero `qtawesome` or emoji fallback hacks.
"""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from .tokens import RECORD_RED, RHINE_PALETTE

if TYPE_CHECKING:
    from PySide6.QtGui import QIcon, QPixmap

_LOG = logging.getLogger(__name__)

DEFAULT_ICON_COLOR: Final[str] = RHINE_PALETTE["ink"]
BRAND_ICON_SIZES: Final[tuple[int, ...]] = (16, 24, 32, 48, 64, 128, 256)

# Exact 52 toolbar icon entries matching `golden_baselines/feature_ui_parity_manifest.json`.
# Value tuple: (tabler_icon_name, optional_override_hex_color).
TOOLBAR_ICON_MAP: Final[dict[str, tuple[str, str]]] = {
    "about": ("info-circle", ""),
    "audio_bridge": ("headphones", ""),
    "audio_file": ("music", ""),
    "audio_mic": ("microphone", ""),
    "audio_sim": ("broadcast", ""),
    "choreography": ("robot", ""),
    "clear_output": ("circle-x", ""),
    "dispatch": ("layout-dashboard", ""),
    "effects": ("wand", ""),
    "exit": ("logout", ""),
    "export": ("file-export", ""),
    "fit": ("arrows-diagonal", ""),
    "fixture_group": ("puzzle", ""),
    "joystick_device": ("device-gamepad", ""),
    "layout_full": ("arrows-maximize", ""),
    "layout_minimal": ("arrows-minimize", ""),
    "layout_monitoring": ("device-desktop", ""),
    "layout_programming": ("code", ""),
    "layout_reset": ("refresh", ""),
    "lock": ("lock", ""),
    "matrix": ("layout-grid", ""),
    "monitor": ("chart-line", ""),
    "network": ("network", ""),
    "network_start": ("player-play", ""),
    "network_stop": ("player-stop", ""),
    "panel_default": ("layout-sidebar", ""),
    "patch": ("plug", ""),
    "pause": ("player-pause", ""),
    "play": ("player-play", ""),
    "processor": ("link", ""),
    "programmer": ("keyboard", ""),
    "programs": ("list-details", ""),
    "project_new": ("file", ""),
    "project_open": ("folder-open", ""),
    "project_save": ("device-floppy", ""),
    "project_save_as": ("device-floppy", ""),
    "record": ("point", RECORD_RED),
    "redo": ("arrow-forward-up", ""),
    "render": ("player-play", ""),
    "route_order": ("route", ""),
    "select_all": ("checkbox", ""),
    "skip_back": ("player-track-prev", ""),
    "skip_forward": ("player-track-next", ""),
    "smooth": ("adjustments-horizontal", ""),
    "stop": ("player-stop", ""),
    "topview": ("map", ""),
    "track_add": ("circle-plus", ""),
    "track_delete": ("trash", ""),
    "undo": ("arrow-back-up", ""),
    "unlock": ("lock-open", ""),
    "zoom_in": ("zoom-in", ""),
    "zoom_out": ("zoom-out", ""),
}


def resolve_repo_root() -> Path:
    """Resolve the repository or frozen bundle root containing `resources/` and `assets/`."""
    meipass = getattr(sys, "_MEIPASS", None)
    if isinstance(meipass, str) and meipass:
        candidate = Path(meipass)
        if (candidate / "resources").is_dir():
            return candidate
    if getattr(sys, "frozen", False):
        exe_parent = Path(sys.executable).resolve().parent
        if (exe_parent / "resources").is_dir():
            return exe_parent
    # src/wubaiji/ui/theme/icons.py -> parents[4] is repo root
    return Path(__file__).resolve().parents[4]


def default_icons_root(root: Path | None = None) -> Path:
    """Return the `resources/icons` directory path."""
    base = root if root is not None else resolve_repo_root()
    return base / "resources" / "icons"


@dataclass(frozen=True, slots=True)
class IconManifestStats:
    """Summary counts from `resources/icons/manifest.json`."""

    tabler_name_count: int
    tabler_svg_count: int
    art_assets_count: int
    splitter_count: int
    brand_count: int
    missing_references_count: int


class IconManifestIndex:
    """In-memory read-only index over `resources/icons/manifest.json` (zero Qt imports)."""

    def __init__(self, icons_root: Path, raw_manifest: dict[str, Any]) -> None:
        self._root = icons_root
        self._schema = str(raw_manifest.get("schema", ""))
        stats_dict = raw_manifest.get("stats", {})
        self._stats = IconManifestStats(
            tabler_name_count=int(stats_dict.get("tabler_pruned_name_count", 0)),
            tabler_svg_count=int(stats_dict.get("tabler_pruned_svg_count", 0)),
            art_assets_count=int(stats_dict.get("art_assets_count", 0)),
            splitter_count=int(stats_dict.get("splitter_count", 0)),
            brand_count=int(stats_dict.get("brand_count", 0)),
            missing_references_count=int(stats_dict.get("missing_references_count", 0)),
        )
        self._tabler: dict[str, dict[str, Path]] = {}
        for name, entry in raw_manifest.get("tabler", {}).items():
            variants = entry.get("variants", {}) if isinstance(entry, dict) else {}
            resolved: dict[str, Path] = {}
            for variant_name, meta in variants.items():
                rel = meta.get("path") if isinstance(meta, dict) else None
                if isinstance(rel, str) and rel:
                    resolved[variant_name] = icons_root / rel
            if resolved:
                self._tabler[name] = resolved

        self._art_assets: dict[str, Path] = self._extract_path_table(raw_manifest.get("art_assets", {}))
        self._splitter: dict[str, Path] = self._extract_path_table(raw_manifest.get("splitter", {}))
        self._brand: dict[str, Path] = self._extract_path_table(raw_manifest.get("brand", {}))

    def _extract_path_table(self, table: Any) -> dict[str, Path]:
        out: dict[str, Path] = {}
        if not isinstance(table, dict):
            return out
        for key, meta in table.items():
            rel = meta.get("path") if isinstance(meta, dict) else None
            if isinstance(rel, str) and rel:
                out[str(key)] = self._root / rel
        return out

    @property
    def root(self) -> Path:
        return self._root

    @property
    def schema(self) -> str:
        return self._schema

    @property
    def stats(self) -> IconManifestStats:
        return self._stats

    def tabler_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tabler.keys()))

    def tabler_svg_count(self) -> int:
        return sum(len(variants) for variants in self._tabler.values())

    def resolve_tabler(self, name: str, *, variant: str = "outline") -> Path | None:
        """Resolve a kebab-case Tabler icon name (outline preferred, filled fallback)."""
        safe = "".join(ch for ch in str(name or "").strip().lower() if ch.isalnum() or ch == "-")
        if not safe:
            return None
        variants = self._tabler.get(safe)
        if not variants:
            return None
        if variant in variants and variants[variant].is_file():
            return variants[variant]
        for fallback_variant in ("outline", "filled"):
            candidate = variants.get(fallback_variant)
            if candidate is not None and candidate.is_file():
                return candidate
        return None

    def resolve_toolbar_key(self, key: str) -> tuple[Path | None, str]:
        """Resolve a logical toolbar key (`TOOLBAR_ICON_MAP`) into `(svg_path, override_color)`."""
        mapping = TOOLBAR_ICON_MAP.get(key)
        if mapping is None:
            return self.resolve_tabler(key), ""
        tabler_name, override_color = mapping
        return self.resolve_tabler(tabler_name), override_color

    def resolve_art_asset(self, key: str) -> Path | None:
        normalized = str(key).replace("\\", "/")
        candidate = self._art_assets.get(normalized)
        if candidate is not None and candidate.is_file():
            return candidate
        return None

    def resolve_splitter(self, key: str) -> Path | None:
        candidate = self._splitter.get(key)
        if candidate is not None and candidate.is_file():
            return candidate
        return None

    def resolve_brand(self, key: str = "app.ico") -> Path | None:
        candidate = self._brand.get(key)
        if candidate is not None and candidate.is_file():
            return candidate
        return None

    def art_asset_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._art_assets.keys()))

    def brand_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._brand.keys()))

    def read_tabler_svg(self, name: str, *, variant: str = "outline") -> str | None:
        path = self.resolve_tabler(name, variant=variant)
        if path is None:
            return None
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            _LOG.debug("Failed to read Tabler SVG: %s", path, exc_info=True)
            return None


@lru_cache(maxsize=4)
def load_icon_manifest(icons_root: Path | None = None) -> IconManifestIndex:
    """Load and cache `resources/icons/manifest.json`."""
    root = icons_root.resolve() if icons_root is not None else default_icons_root()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        _LOG.warning("Icon manifest not found at %s", manifest_path)
        return IconManifestIndex(root, {})
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _LOG.warning("Failed to parse icon manifest at %s", manifest_path, exc_info=True)
        raw = {}
    return IconManifestIndex(root, raw if isinstance(raw, dict) else {})


def _screen_dpr() -> float:
    from PySide6.QtGui import QGuiApplication

    screen = QGuiApplication.primaryScreen()
    dpr = float(screen.devicePixelRatio()) if screen is not None else 1.0
    return max(1.0, min(4.0, dpr))


@lru_cache(maxsize=2048)
def _render_svg_pixmap_cached(
    svg_path_str: str,
    size: int,
    color: str,
    dpr: float,
) -> QPixmap:
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer

    path = Path(svg_path_str)
    if not path.is_file():
        return QPixmap()
    try:
        svg_text = path.read_text(encoding="utf-8")
    except OSError:
        return QPixmap()

    tinted = svg_text.replace("currentColor", color) if color else svg_text
    renderer = QSvgRenderer(QByteArray(tinted.encode("utf-8")))
    if not renderer.isValid():
        return QPixmap()

    logical = max(8, int(size))
    pixel_size = max(8, round(logical * dpr))
    pix = QPixmap(pixel_size, pixel_size)
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0.0, 0.0, float(logical), float(logical)))
    painter.end()
    return pix


def load_tabler_pixmap(
    name: str,
    *,
    size: int = 16,
    color: str = DEFAULT_ICON_COLOR,
    variant: str = "outline",
    dpr: float | None = None,
    manifest: IconManifestIndex | None = None,
) -> QPixmap:
    """Render a crisp HiDPI DPR-aware `QPixmap` for a Tabler SVG icon."""
    from PySide6.QtGui import QPixmap

    index = manifest if manifest is not None else load_icon_manifest()
    svg_path = index.resolve_tabler(name, variant=variant)
    if svg_path is None:
        return QPixmap()
    eff_dpr = _screen_dpr() if dpr is None else max(1.0, min(4.0, float(dpr)))
    return _render_svg_pixmap_cached(str(svg_path), max(8, int(size)), str(color), eff_dpr)


def load_tabler_icon(
    name: str,
    *,
    size: int = 16,
    color: str = DEFAULT_ICON_COLOR,
    variant: str = "outline",
    dpr: float | None = None,
    manifest: IconManifestIndex | None = None,
) -> QIcon:
    """Load a tinted HiDPI `QIcon` from the pruned Tabler manifest."""
    from PySide6.QtGui import QIcon

    pix = load_tabler_pixmap(name, size=size, color=color, variant=variant, dpr=dpr, manifest=manifest)
    return QIcon(pix) if not pix.isNull() else QIcon()


def load_toolbar_icon(
    key: str,
    *,
    size: int = 16,
    color: str = DEFAULT_ICON_COLOR,
    dpr: float | None = None,
    manifest: IconManifestIndex | None = None,
) -> QIcon:
    """Load one of the 52 canonical toolbar icons by logical key."""
    from PySide6.QtGui import QIcon

    index = manifest if manifest is not None else load_icon_manifest()
    svg_path, override_color = index.resolve_toolbar_key(key)
    if svg_path is None:
        return QIcon()
    eff_color = override_color or color
    eff_dpr = _screen_dpr() if dpr is None else max(1.0, min(4.0, float(dpr)))
    pix = _render_svg_pixmap_cached(str(svg_path), max(8, int(size)), str(eff_color), eff_dpr)
    return QIcon(pix) if not pix.isNull() else QIcon()


def load_art_pixmap(
    key: str,
    *,
    size: int = 32,
    color: str = "",
    dpr: float | None = None,
    manifest: IconManifestIndex | None = None,
) -> QPixmap:
    """Load one of the 122 art assets (SVG or raster) with HiDPI support."""
    from PySide6.QtGui import QPixmap

    index = manifest if manifest is not None else load_icon_manifest()
    asset_path = index.resolve_art_asset(key)
    if asset_path is None:
        return QPixmap()
    if asset_path.suffix.lower() == ".svg":
        eff_dpr = _screen_dpr() if dpr is None else max(1.0, min(4.0, float(dpr)))
        return _render_svg_pixmap_cached(str(asset_path), max(8, int(size)), color, eff_dpr)
    return QPixmap(str(asset_path))


def load_app_icon(*, manifest: IconManifestIndex | None = None) -> QIcon:
    """Load multi-res light brand PNGs (`ultra-{16..256}.png`) first, falling back to `app.ico`."""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon

    index = manifest if manifest is not None else load_icon_manifest()
    icon = QIcon()
    loaded_png = False
    for side in BRAND_ICON_SIZES:
        png_path = index.resolve_brand(f"ultra-{side}.png")
        if png_path is not None and png_path.is_file():
            icon.addFile(str(png_path), QSize(side, side))
            loaded_png = True
    if loaded_png and not icon.isNull():
        return icon

    ico_path = index.resolve_brand("app.ico")
    if ico_path is not None and ico_path.is_file():
        return QIcon(str(ico_path))
    return icon


def load_app_icon_pixmap(size: int = 200, *, manifest: IconManifestIndex | None = None) -> QPixmap:
    """Return a crisp light brand icon `QPixmap` at the requested square `size`."""
    icon = load_app_icon(manifest=manifest)
    side = max(16, int(size))
    return icon.pixmap(side, side)


def clear_icon_caches() -> None:
    """Clear LRU icon and manifest caches (useful after DPI/theme changes or in tests)."""
    _render_svg_pixmap_cached.cache_clear()
    load_icon_manifest.cache_clear()


__all__ = [
    "BRAND_ICON_SIZES",
    "DEFAULT_ICON_COLOR",
    "RECORD_RED",
    "TOOLBAR_ICON_MAP",
    "IconManifestIndex",
    "IconManifestStats",
    "clear_icon_caches",
    "default_icons_root",
    "load_app_icon",
    "load_app_icon_pixmap",
    "load_art_pixmap",
    "load_icon_manifest",
    "load_tabler_icon",
    "load_tabler_pixmap",
    "load_toolbar_icon",
    "resolve_repo_root",
]
