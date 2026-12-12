"""Local brand typography, bundled open fonts and the editor QPalette.

Font preference order:
1. Environment variables `WUBAIJI_UI_FONT_FILE` / `QASCADE_UI_FONT_FILE`
2. User setting `display.brand_font_file`
3. Repo `assets/brand/fonts/` & `assets/fonts/` (`HYWenHei-85W.{otf,ttf,ttc}`)
4. `%LOCALAPPDATA%\\WubaijiUltra\\fonts\\`
5. Windows Fonts registry (`HKCU` & `HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Fonts`)
6. Bundled Resource Han Rounded CN Medium, then Source Han Sans SC Bold
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any, Final

from .icons import resolve_repo_root
from .tokens import BRAND_BUNDLED_FAMILY, BRAND_FAMILIES, EDITOR_IVORY, UI_FONT_FAMILIES

_LOG = logging.getLogger(__name__)

_FONT_SUFFIXES: Final[frozenset[str]] = frozenset({".otf", ".ttf", ".ttc"})
_BUNDLED_FONTS: Final = (
    ("ResourceHanRoundedCN-Medium.ttf", BRAND_BUNDLED_FAMILY),
    ("SourceHanSansSC-Bold.otf", "Source Han Sans SC"),
)
_MAX_FONT_BYTES: Final[int] = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class BrandFaceInfo:
    """Resolved brand font registration summary."""

    family: str
    path: Path | None
    is_brand: bool
    bundled: bool


def _normalized(name: str) -> str:
    return "".join(ch for ch in name.casefold() if ch.isalnum())


_BRAND_NORMALIZED: Final[frozenset[str]] = frozenset(_normalized(f) for f in BRAND_FAMILIES)


def is_brand_family(family: str) -> bool:
    """Return True if `family` matches one of the official `HYWenHei-85W` family aliases."""
    norm = _normalized(family)
    return norm in _BRAND_NORMALIZED or any(norm.startswith(b) for b in _BRAND_NORMALIZED)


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
                    if (
                        is_brand_family(str(name))
                        or is_brand_family(candidate.stem)
                        or "hywenhei" in str(name).casefold()
                        or "汉仪文黑" in str(name)
                    ):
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
            if is_brand_family(entry.stem) or "hywenhei" in entry.stem.casefold():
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


def install_brand_fonts(
    app: Any,
    *,
    settings: Any = None,
    repo_root: Path | None = None,
) -> BrandFaceInfo:
    """Prefer licensed local brand faces and use one bundled CJK face for fallback."""
    from PySide6.QtGui import QFont, QFontDatabase, QFontInfo

    root = repo_root if repo_root is not None else resolve_repo_root()
    chosen_family = ""
    chosen_path: Path | None = None
    is_brand = False
    bundled = False

    # 1. Try explicit/system/registry HYWenHei-85W files
    for candidate in discover_brand_font_paths(settings=settings, repo_root=root):
        families = _register_font_file(candidate)
        matched = next((f for f in families if is_brand_family(f)), "")
        if matched:
            chosen_family = matched
            chosen_path = candidate.resolve()
            is_brand = True
            for alias in BRAND_FAMILIES:
                if alias.casefold() != matched.casefold():
                    QFont.insertSubstitution(alias, matched)
            break

    # 2. Check if HYWenHei-85W is already installed directly in system font database
    if not chosen_family:
        for fam in QFontDatabase.families():
            if is_brand_family(fam):
                chosen_family = fam
                is_brand = True
                break

    for filename, family in _BUNDLED_FONTS:
        bundled_path = root / "assets" / "brand" / "fonts" / filename
        fams = _register_font_file(bundled_path)
        if not fams:
            continue
        if not chosen_family:
            chosen_family = family if family in fams else fams[0]
            chosen_path = bundled_path.resolve()
            bundled = True
        break

    primary = chosen_family or UI_FONT_FAMILIES[0]
    app_font = QFont()
    ordered = (primary, *(name for name in UI_FONT_FAMILIES if name.casefold() != primary.casefold()))
    app_font.setFamilies(list(ordered))
    app_font.setPointSizeF(9.5)
    app_font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    if app is not None and hasattr(app, "setFont"):
        app.setFont(app_font)
    resolved = QFontInfo(app_font)
    _LOG.debug("Resolved UI font %s %s, bundled=%s", resolved.family(), resolved.styleName(), bundled)
    return BrandFaceInfo(family=resolved.family(), path=chosen_path, is_brand=is_brand, bundled=bundled)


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
    "build_editor_ivory_palette",
    "discover_brand_font_paths",
    "install_brand_fonts",
    "is_brand_family",
]
