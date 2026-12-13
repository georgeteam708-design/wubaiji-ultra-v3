"""Local brand typography, bundled open fonts and the editor QPalette.

Font preference order:
1. Environment variables `WUBAIJI_UI_FONT_FILE` / `QASCADE_UI_FONT_FILE`
2. User setting `display.brand_font_file`
3. Repo `assets/brand/fonts/` & `assets/fonts/` (`HYWenHei-85W.{otf,ttf,ttc}`)
4. `%LOCALAPPDATA%\\WubaijiUltra\\fonts\\`
5. Windows Fonts registry (`HKCU` & `HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Fonts`)
6. Installed Qt families (including separately named styles)
7. Bundled Chill Round Gothic Medium and Bold, then Source Han Sans SC Bold

An explicit 85W match takes precedence over a compatible style alias.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Any, Final

from .icons import resolve_repo_root
from .tokens import (
    BRAND_BODY_WEIGHT,
    BRAND_BUNDLED_FAMILIES,
    BRAND_BUNDLED_FAMILY,
    BRAND_FAMILIES,
    BRAND_TITLE_WEIGHT,
    EDITOR_IVORY,
    UI_FONT_FAMILIES,
)

_LOG = logging.getLogger(__name__)

_FONT_SUFFIXES: Final[frozenset[str]] = frozenset({".otf", ".ttf", ".ttc"})
_ROUND_FONTS: Final = (
    ("ChillRoundGothic_Medium.otf", BRAND_BODY_WEIGHT),
    ("ChillRoundGothic_Bold.otf", BRAND_TITLE_WEIGHT),
)
_MAX_FONT_BYTES: Final[int] = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class BrandFaceInfo:
    """Resolved brand font registration summary."""

    family: str
    path: Path | None
    is_brand: bool
    bundled: bool
    style: str = ""
    weight: int | None = None


def current_brand_face(app: Any = None) -> BrandFaceInfo | None:
    """Return the last verified face for this application without loading fonts."""
    if app is None:
        from PySide6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
    info = app.property("_wubaiji_brand_face") if app is not None else None
    return info if isinstance(info, BrandFaceInfo) else None


@lru_cache(maxsize=12)
def preferred_families(families: tuple[str, ...], primary: str) -> tuple[str, ...]:
    """Keep rejected aliases out of the resolved fallback chain, including QSS."""
    return (primary, *(name for name in families if name != primary and name not in BRAND_FAMILIES))


def font_glyph_runs(font: Any, text: str = "雾白纪设备库") -> tuple[tuple[str, str, int], ...]:
    """Report actual glyph faces, including per-script fallback and missing glyphs."""
    from PySide6.QtGui import QTextLayout

    layout = QTextLayout(text, font)
    layout.beginLayout()
    layout.createLine().setLineWidth(1024)
    layout.endLayout()
    return tuple(
        (run.rawFont().familyName(), run.rawFont().styleName(), run.glyphIndexes().count(0))
        for run in layout.glyphRuns()
    )


def _normalized(name: str) -> str:
    value = unicodedata.normalize("NFKC", name).casefold().strip().replace("漢儀", "汉仪")
    # The registry adds the format, and Qt can append a foundry in brackets.
    value = re.sub(r"\s*\((?:truetype|opentype)\)$", "", value)
    value = re.sub(r"\s*\[[\w .-]+\]$", "", value)
    return re.sub(r"[\s_‐‑–—-]+", "", value)


_BRAND_NORMALIZED: Final[frozenset[str]] = frozenset(_normalized(f) for f in BRAND_FAMILIES)
_BASE_NAMES: Final = frozenset(name.removesuffix("85w") for name in _BRAND_NORMALIZED if name.endswith("85w"))


def is_brand_family(family: str) -> bool:
    """Return True if `family` matches one of the official `HYWenHei-85W` family aliases."""
    return _normalized(family) in _BRAND_NORMALIZED


def _matching_styles(name: str, styles: Iterable[str]) -> Iterator[str]:
    if name not in _BRAND_NORMALIZED and name not in _BASE_NAMES:
        return
    available = {_normalized(s): s for s in styles}
    if not available and name in _BRAND_NORMALIZED:
        yield ""
    accepted: tuple[str, ...] = ("85w", "extrabold")
    if name in _BRAND_NORMALIZED:
        accepted += ("heavy", "regular", "normal", "常规", "常規", "")
    yield from (available[key] for key in accepted if key in available)


def brand_style(family: str, styles: Iterable[str]) -> str | None:
    """Match either a dedicated face or an exact style within a multi-weight family."""
    return next(_matching_styles(_normalized(family), styles), None)


def is_brand_face(family: str, style: str) -> bool:
    """Check a resolved Qt family/style pair, not a file or requested alias."""
    return brand_style(family, (style,)) is not None


def select_brand_face(
    candidates: Iterable[tuple[Path | None, str]],
    styles: Callable[[str], Iterable[str]],
    *,
    verify: Callable[[BrandFaceInfo], bool] | None = None,
) -> BrandFaceInfo | None:
    """Prefer explicit 85W names, preserving source order among equivalent faces."""
    fallback = None
    for path, family in candidates:
        name = _normalized(family)
        if name not in _BRAND_NORMALIZED and name not in _BASE_NAMES:
            continue
        for style in _matching_styles(name, styles(family)):
            face = BrandFaceInfo(family, path, is_brand=True, bundled=False, style=style)
            if verify is not None and not verify(face):
                continue
            if name.endswith("85w") or _normalized(style) == "85w":
                return face
            if fallback is None:
                fallback = face
            break
    return fallback


def _possible_family(value: str) -> bool:
    # File and registry names are only discovery hints. Always validate Qt metadata.
    name = _normalized(value)
    return any(base in name for base in _BASE_NAMES)


def _iter_windows_registry_fonts() -> Iterator[Path]:
    if sys.platform != "win32":
        return
    import winreg

    local_app = os.environ.get("LOCALAPPDATA", "")
    win_dir = os.environ.get("WINDIR", "")
    for hive, base_root, subfolder in (
        (winreg.HKEY_CURRENT_USER, local_app, "Microsoft/Windows/Fonts"),
        (winreg.HKEY_LOCAL_MACHINE, win_dir, "Fonts"),
    ):
        if not base_root:
            continue
        fonts_dir = Path(base_root) / subfolder
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as reg_key:
                _subkeys, val_count, _mtime = winreg.QueryInfoKey(reg_key)
                for idx in range(val_count):
                    name, raw_filename, _kind = winreg.EnumValue(reg_key, idx)
                    if not isinstance(raw_filename, str):
                        continue
                    candidate = Path(os.path.expandvars(raw_filename))
                    if not candidate.is_absolute():
                        candidate = fonts_dir / candidate
                    if _possible_family(name) or _possible_family(candidate.stem):
                        yield candidate
        except OSError:
            continue


def _iter_dir_fonts(directory: Path) -> Iterator[Path]:
    if not directory.is_dir():
        return
    try:
        entries = (p for p in sorted(directory.iterdir()) if p.is_file() and p.suffix.casefold() in _FONT_SUFFIXES)
        yield from islice(entries, 64)
    except OSError:
        return


def discover_brand_font_paths(
    *,
    settings: Any = None,
    repo_root: Path | None = None,
) -> tuple[Path, ...]:
    """Return ordered candidate `HYWenHei-85W` font paths (pure Python, ZERO Qt imports)."""
    root = repo_root if repo_root is not None else resolve_repo_root()
    candidates: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p).casefold()
        if key not in seen:
            seen.add(key)
            candidates.append(p)

    for env_key in ("WUBAIJI_UI_FONT_FILE", "QASCADE_UI_FONT_FILE"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            _add(Path(env_val))

    if settings is not None and hasattr(settings, "get"):
        pref = settings.get("display.brand_font_file", "")
        if isinstance(pref, str) and pref.strip():
            _add(Path(pref.strip()))

    for font_dir in (root / "assets" / "brand" / "fonts", root / "assets" / "fonts"):
        for suffix in sorted(_FONT_SUFFIXES):
            _add(font_dir / f"HYWenHei-85W{suffix}")
        for entry in _iter_dir_fonts(font_dir):
            if _possible_family(entry.stem):
                _add(entry)

    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        for entry in _iter_dir_fonts(Path(local_app) / "WubaijiUltra" / "fonts"):
            _add(entry)

    for reg_path in _iter_windows_registry_fonts():
        _add(reg_path)

    return tuple(candidates)


def _register_font_file(path: Path) -> tuple[str, ...]:
    from PySide6.QtGui import QFontDatabase, QGuiApplication

    if not path.is_file():
        return ()
    try:
        stat = path.stat()
    except OSError:
        return ()
    if stat.st_size <= 0 or stat.st_size > _MAX_FONT_BYTES:
        return ()
    # The application and a stand-alone shell both bootstrap typography. Reuse
    # successful registrations only for this Qt application and file revision.
    app = QGuiApplication.instance()
    registered = (app.property("_wubaiji_font_ids") if app else None) or {}
    key = f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}"
    if key in registered:
        names = QFontDatabase.applicationFontFamilies(registered[key])
        if names:
            return tuple(names)
    font_id = QFontDatabase.addApplicationFont(str(path))
    if font_id < 0:
        return ()
    if app:
        app.setProperty("_wubaiji_font_ids", {**registered, key: font_id})
    return tuple(QFontDatabase.applicationFontFamilies(font_id))


def _candidate_families(paths: Iterable[Path]) -> Iterator[tuple[Path | None, str]]:
    from PySide6.QtGui import QFontDatabase

    for path in paths:
        for family in _register_font_file(path):
            yield path.resolve(), family
    for family in QFontDatabase.families():
        yield None, family


def _application_font(face: BrandFaceInfo) -> Any:
    from PySide6.QtGui import QFont, QFontDatabase

    # Ask the database for the face's native weight. The product number 85
    # is not a Qt font weight, and requesting Bold can select the 75W face.
    font = QFontDatabase.font(face.family, face.style, 10) if face.style else QFont(face.family)
    font.setFamilies(list(preferred_families(UI_FONT_FAMILIES, face.family)))
    font.setStyleName(face.style)
    if face.bundled and face.weight is not None:
        # Pinning the style name to Medium would prevent Qt selecting the real Bold file.
        font.setWeight(QFont.Weight(face.weight))
    font.setPointSizeF(9.5)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def _renders_brand(face: BrandFaceInfo) -> bool:
    from PySide6.QtGui import QFontInfo

    font = _application_font(face)
    info = QFontInfo(font)
    if not is_brand_face(info.family(), info.styleName()):
        return False
    runs = font_glyph_runs(font)
    return bool(runs) and all(not missing and is_brand_face(name, style) for name, style, missing in runs)


def _bundled_face(root: Path) -> BrandFaceInfo | None:
    directory = root / "assets" / "brand" / "fonts"
    default = None
    for filename, weight in _ROUND_FONTS:
        path = directory / filename
        families = _register_font_file(path)
        family = next((name for name in BRAND_BUNDLED_FAMILIES if name in families), None)
        if family and default is None:
            default = BrandFaceInfo(family, path.resolve(), False, True, weight=weight)
    if default:
        return default
    path = directory / "SourceHanSansSC-Bold.otf"
    families = _register_font_file(path)
    if families:
        return BrandFaceInfo(families[0], path.resolve(), False, True, weight=BRAND_TITLE_WEIGHT)
    return None


def install_brand_fonts(
    app: Any,
    *,
    settings: Any = None,
    repo_root: Path | None = None,
) -> BrandFaceInfo:
    """Keep an exact licensed local face ahead of the bundled two-weight CJK family."""
    from PySide6.QtGui import QFont, QFontDatabase, QFontInfo

    root = repo_root if repo_root is not None else resolve_repo_root()
    paths = discover_brand_font_paths(settings=settings, repo_root=root)
    brand = select_brand_face(_candidate_families(paths), QFontDatabase.styles, verify=_renders_brand)
    bundled = _bundled_face(root)
    chosen = brand or bundled or BrandFaceInfo(BRAND_BUNDLED_FAMILY, None, False, False)
    if brand:
        for alias in BRAND_FAMILIES:
            if alias.casefold() != brand.family.casefold():
                QFont.insertSubstitution(alias, brand.family)
    app_font = _application_font(chosen)
    if app is not None and hasattr(app, "setFont"):
        app.setFont(app_font)
    resolved = QFontInfo(app.font() if app is not None and hasattr(app, "font") else app_font)
    matched = chosen.is_brand and is_brand_face(resolved.family(), resolved.styleName())
    info = BrandFaceInfo(
        resolved.family(),
        chosen.path if matched or chosen.bundled else None,
        matched,
        chosen.bundled,
        resolved.styleName(),
        int(resolved.weight()),
    )
    if app is not None:
        app.setProperty("_wubaiji_brand_face", info)
    _LOG.debug("Resolved UI font %s %s, bundled=%s", info.family, info.style, info.bundled)
    return info


def build_editor_ivory_palette() -> Any:
    """Build the canonical light Warm-Ivory `QPalette` matching `EDITOR_IVORY` for Fusion style."""
    from PySide6.QtGui import QColor, QPalette

    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(EDITOR_IVORY["root"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(EDITOR_IVORY["ink"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(EDITOR_IVORY["surface"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(EDITOR_IVORY["panel"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(EDITOR_IVORY["surface"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(EDITOR_IVORY["ink"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(EDITOR_IVORY["ink"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(EDITOR_IVORY["surface"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(EDITOR_IVORY["ink"]))
    pal.setColor(QPalette.ColorRole.BrightText, QColor(EDITOR_IVORY["accent"]))
    pal.setColor(QPalette.ColorRole.Link, QColor(EDITOR_IVORY["accent"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(EDITOR_IVORY["selected"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(EDITOR_IVORY["ink"]))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(EDITOR_IVORY["disabled"]))

    disabled_col = QColor(EDITOR_IVORY["disabled"])
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled_col)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled_col)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled_col)
    return pal


__all__ = [
    "BRAND_BUNDLED_FAMILY",
    "BrandFaceInfo",
    "brand_style",
    "build_editor_ivory_palette",
    "current_brand_face",
    "discover_brand_font_paths",
    "font_glyph_runs",
    "install_brand_fonts",
    "is_brand_face",
    "is_brand_family",
    "preferred_families",
    "select_brand_face",
]
