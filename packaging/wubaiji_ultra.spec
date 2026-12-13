# -*- mode: python ; coding: utf-8 -*-
"""Single declarative PyInstaller `--onedir --plain` specification for 雾白纪 ULTRA v3.

Preserves LGPL dynamic-library swappability (`PySide6`, `PySide6-QtAds`, `PyAV` shared FFmpeg DLLs,
`libsndfile`, `libsoxr`) with `upx=False`, `strip=False`, single-EXE multi-mode dispatch
(`--fountain3d` and `--mcp` via `main.py`), and zero GPL/bloat leakage.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import logging
import os
import sys
from pathlib import Path

_LOG = logging.getLogger("wubaiji.packaging.spec")

APP_NAME = "雾白纪ULTRA"
APP_EXE_NAME = "雾白纪ULTRA.exe"
APP_ID = "Wubaiji.Ultra"
MAX_PATH_LIMIT = 240

_spec_dir_raw = globals().get("SPECPATH")
_SPEC_DIR = Path(str(_spec_dir_raw)).resolve() if _spec_dir_raw else Path(__file__).resolve().parent
REPO_ROOT = _SPEC_DIR.parent
SRC_ROOT = REPO_ROOT / "src"
ENTRY_SCRIPT = REPO_ROOT / "main.py"
ICON_PATH = REPO_ROOT / "resources" / "icons" / "app.ico"
EXPECTED_LIGHT_ICON_SHA256 = "ef496a967d8b3f9e6555e1994ae369d7bfb1c83bdbaeadd7246345941f86b938"
DEPRECATED_DARK_ICON_SHA256 = "f99daf1e849c6bfac6edec1b1b04fc029f85c30f6f7afca68381f495b629ac7b"


def verify_light_app_icon(icon_path: Path = ICON_PATH) -> Path:
    """Ensure PyInstaller embeds the official light brand `app.ico` (never legacy dark `Q`)."""
    if not icon_path.is_file():
        raise FileNotFoundError(f"Official light app icon missing: {icon_path}")
    digest = hashlib.sha256(icon_path.read_bytes()).hexdigest().lower()
    if digest == DEPRECATED_DARK_ICON_SHA256:
        raise ValueError(f"Deprecated legacy dark app.ico detected at {icon_path} ({digest})")
    if digest != EXPECTED_LIGHT_ICON_SHA256:
        raise ValueError(
            f"Unexpected app.ico SHA-256 at {icon_path}: got {digest}, expected {EXPECTED_LIGHT_ICON_SHA256}"
        )
    return icon_path
ENGINE3D_DLL_PATH = (
    REPO_ROOT / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.dll"
)

BUNDLE_XESS3 = os.environ.get("WUBAIJI_BUNDLE_XESS3", "1").strip().lower() not in {"0", "false", "no", "off"}
BUNDLE_FSR3 = os.environ.get("WUBAIJI_BUNDLE_FSR3", "1").strip().lower() not in {"0", "false", "no", "off"}

# ── Explicit Module Exclusions (Bloat, Dev Tools & GPL Landmines) ─────────────
EXCLUDED_MODULES: tuple[str, ...] = (
    # Banned GPL / legacy Qt bindings
    "PyQt6",
    "PyQt6.QtCore",
    "PyQt6.QtGui",
    "PyQt6.QtWidgets",
    "PyQt6.QtWebEngine",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.sip",
    "PyQt6Ads",
    # Unused / bloated PySide6 WebEngine & dev modules (offline help uses QTextBrowser + system browser)
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DExtras",
    # Heavy/banned MIR & scientific bloat (offline MIR uses pure scipy + optional external beat_this)
    "numba",
    "llvmlite",
    "librosa",
    "sklearn",
    "scikit_learn",
    "pooch",
    "joblib",
    "audioread",
    "lazy_loader",
    "pandas",
    "pygame",
    "pyqtgraph",
    # Build / lint / test / dev-only packages
    "Cython",
    "mypy",
    "mypy_extensions",
    "librt",
    "pytest",
    "pytestqt",
    "pytest_qt",
    "hypothesis",
    "ruff",
    "pyright",
    "import_linter",
    "grimp",
    "deptry",
    "maturin",
    "cyclonedx",
    "cyclonedx_bom",
    "cyclonedx_python_lib",
    "pip",
    "setuptools",
    "wheel",
    "tkinter",
    "_tkinter",
    # Legacy / removed first-party trees
    "tools",
    "render_lab",
    "qascade_ce",
    "qascade",
)

# ── Banned Binary / Data Patterns Filtered from TOC ───────────────────────────
BANNED_NAME_PREFIXES: tuple[str, ...] = (
    "pyqt6",
    "qt6webengine",
    "qtwebengine",
    "llvmlite",
    "numba",
    "librosa",
    "pandas",
    "pygame",
    "pyqtgraph",
    "cython",
    "mypy",
    "pytest",
    "ruff",
    "pyright",
    "qascade_ce",
    "render_lab",
    "smoke-evidence",
)

BANNED_EXACT_FILENAMES: frozenset[str] = frozenset(
    {
        "qtwebengine_devtools_resources.debug.pak",
        "qtwebengine_resources.pak",
        "qtwebengine_resources_100p.pak",
        "qtwebengine_resources_200p.pak",
        "qtwebengineprocess.exe",
        "engine3d.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
        "wubaijifastmcp.exe",
        "webview2host.exe",
        "llvmlite.dll",
    }
)

BANNED_SUFFIXES: tuple[str, ...] = (
    ".pdb",
    ".lib",
    ".exp",
    ".obj",
    ".debug.pak",
)

HIDDEN_IMPORTS: tuple[str, ...] = (
    "_wubaiji_core",
    "_wubaiji_core._wubaiji_core",
    "wubaiji",
    "wubaiji.app",
    "wubaiji.application",
    "wubaiji.application.context",
    "wubaiji.domain",
    "wubaiji.ports",
    "wubaiji.infrastructure",
    "wubaiji.infrastructure.native_adapters",
    "wubaiji.infrastructure.ai.mcp_server",
    "wubaiji.plugins",
    "wubaiji.ui",
    "wubaiji.ui.shell.main_window",
    "wubaiji.ui.shell.dx12_viewport",
    "wubaiji.ui.shell.help_viewer",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
    "PySide6.QtMultimedia",
    "PySide6QtAds",
    "shiboken6",
    "wgpu",
    "rendercanvas",
    "msgspec",
    "orjson",
    "zstandard",
    "psygnal",
    "pydantic",
    "pydantic_settings",
    "platformdirs",
    "pluggy",
    "httpx",
    "openai",
    "mcp",
    "uvicorn",
    "av",
    "soundfile",
    "soxr",
    "numpy",
    "scipy",
    "pygdtf",
    "jsonschema",
    "opentimelineio",
    "loguru",
    "sentry_sdk",
    "sentry_sdk.integrations.unraisablehook",
    "opentelemetry",
    "opentelemetry.sdk",
    "ifaddr",
    "diskcache",
)

RUNTIME_METADATA_DISTS: tuple[str, ...] = (
    "wubaiji",
    "wubaiji-core",
    "PySide6",
    "PySide6_Essentials",
    "PySide6_Addons",
    "PySide6-QtAds",
    "shiboken6",
    "av",
    "soundfile",
    "soxr",
    "wgpu",
    "rendercanvas",
    "numpy",
    "scipy",
    "msgspec",
    "orjson",
    "zstandard",
    "psygnal",
    "pydantic",
    "pydantic-settings",
    "platformdirs",
    "pluggy",
    "httpx",
    "openai",
    "mcp",
    "uvicorn",
    "pygdtf",
    "jsonschema",
    "OpenTimelineIO",
    "loguru",
    "sentry-sdk",
    "opentelemetry-api",
    "opentelemetry-sdk",
    "ifaddr",
    "diskcache",
)


def is_banned_bundle_entry(dest_rel: str, src_path: str = "") -> bool:
    """Return True if a TOC entry violates bundle hygiene or licensing policy."""
    norm_dest = dest_rel.replace("\\", "/").strip("/").casefold()
    norm_src = src_path.replace("\\", "/").strip("/").casefold()
    for candidate in (norm_dest, norm_src):
        if not candidate:
            continue
        parts = candidate.split("/")
        filename = parts[-1]
        # Developer machines can have a local HYWenHei override in either
        # font folder. Ship only the exact open faces covered by our notices.
        if filename.endswith((".ttf", ".otf", ".ttc", ".woff", ".woff2")) and (
            "/assets/brand/fonts/" in f"/{candidate}" or "/assets/fonts/" in f"/{candidate}"
        ):
            if filename not in {
                "chillroundgothic_medium.otf", "chillroundgothic_bold.otf", "sourcehansanssc-bold.otf",
            }:
                return True
        if filename in BANNED_EXACT_FILENAMES:
            return True
        if filename.endswith(BANNED_SUFFIXES):
            return True
        if ".bak" in filename or "smoke-evidence" in candidate:
            return True
        if "__pycache__" in parts:
            return True
        for part in parts:
            for prefix in BANNED_NAME_PREFIXES:
                if prefix == "cython":
                    if part == "cython" or part.startswith(("cython-", "cython.")):
                        return True
                elif part.startswith(prefix):
                    return True
    return False


def _collect_tree_datas(
    src_dir: Path,
    dest_root: str,
    *,
    excluded_top_subdirs: frozenset[str] = frozenset(),
) -> list[tuple[str, str]]:
    """Collect a directory tree while enforcing hygiene filters and MAX_PATH limits."""
    entries: list[tuple[str, str]] = []
    if not src_dir.is_dir():
        return entries
    for file_path in sorted(src_dir.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(src_dir)
        if rel.parts and rel.parts[0].casefold() in excluded_top_subdirs:
            continue
        dest_dir = (Path(dest_root) / rel.parent).as_posix().rstrip(".")
        dest_rel = (Path(dest_root) / rel).as_posix()
        if is_banned_bundle_entry(dest_rel, str(file_path)):
            continue
        if len(f"_internal/{dest_rel}") > MAX_PATH_LIMIT:
            raise ValueError(f"Bundled asset path exceeds {MAX_PATH_LIMIT} chars: {dest_rel}")
        entries.append((str(file_path), dest_dir or "."))
    return entries


def _collect_runtime_metadata(copy_metadata_fn: object) -> list[tuple[str, str]]:
    """Copy dist-info metadata for runtime distributions so SBOM scanning is exact."""
    collected: list[tuple[str, str]] = []
    if not callable(copy_metadata_fn):
        return collected
    for dist_name in RUNTIME_METADATA_DISTS:
        try:
            importlib.metadata.distribution(dist_name)
        except importlib.metadata.PackageNotFoundError:
            continue
        items = copy_metadata_fn(dist_name)
        if isinstance(items, list):
            collected.extend(items)
    return collected


def collect_declared_datas(*, copy_metadata_fn: object = None) -> list[tuple[str, str]]:
    """Collect all production data files (resources, assets, WGSL shaders, licenses, metadata)."""
    datas: list[tuple[str, str]] = []

    excluded_engine3d_dirs: set[str] = set()
    if not BUNDLE_XESS3:
        excluded_engine3d_dirs.add("xess3")
    if not BUNDLE_FSR3:
        excluded_engine3d_dirs.add("fsr3")

    datas.extend(_collect_tree_datas(REPO_ROOT / "resources" / "icons", "resources/icons"))
    datas.extend(
        _collect_tree_datas(
            REPO_ROOT / "resources" / "engine3d",
            "resources/engine3d",
            excluded_top_subdirs=frozenset(excluded_engine3d_dirs),
        )
    )
    datas.extend(_collect_tree_datas(REPO_ROOT / "assets", "assets"))
    # Executed by the separately configured interpreter. No model or external packages are bundled.
    datas.append((str(SRC_ROOT / "wubaiji" / "infrastructure" / "_music_worker.py"), "wubaiji/infrastructure"))

    wgsl_shader = SRC_ROOT / "wubaiji" / "ui" / "panels" / "topview" / "wgpu_shader.wgsl"
    if wgsl_shader.is_file():
        datas.append((str(wgsl_shader), "wubaiji/ui/panels/topview"))

    for license_doc in ("LICENSES.md", "LGPL-CORRESPONDING-SOURCE-OFFER.md"):
        doc_path = REPO_ROOT / license_doc
        if doc_path.is_file():
            datas.append((str(doc_path), "."))

    datas.extend(_collect_runtime_metadata(copy_metadata_fn))
    return datas


def collect_declared_binaries() -> list[tuple[str, str]]:
    """Collect compiled native binaries (`wubaiji_engine3d.dll` and `_wubaiji_core` `.pyd`)."""
    binaries: list[tuple[str, str]] = []
    if ENGINE3D_DLL_PATH.is_file():
        binaries.append((str(ENGINE3D_DLL_PATH), "."))

    spec = importlib.util.find_spec("_wubaiji_core")
    if spec is not None and spec.origin:
        origin_dir = Path(spec.origin).resolve().parent
        for pyd_file in sorted(origin_dir.glob("*.pyd")):
            binaries.append((str(pyd_file), "_wubaiji_core"))
    else:
        fallback_dir = REPO_ROOT / "crates" / "wubaiji_core" / "python" / "_wubaiji_core"
        if fallback_dir.is_dir():
            for pyd_file in sorted(fallback_dir.glob("*.pyd")):
                binaries.append((str(pyd_file), "_wubaiji_core"))
    return binaries


EXCLUDED_PYSIDE6_PREFIXES: tuple[str, ...] = (
    "pyside6/qt6pdf",
    "pyside6/qt6quick",
    "pyside6/qt6qml",
    "pyside6/qt6virtualkeyboard",
    "pyside6/avcodec-",
    "pyside6/avformat-",
    "pyside6/avutil-",
    "pyside6/swscale-",
    "pyside6/swresample-",
    "pyside6/qml",
)

EXCLUDED_PYSIDE6_EXACT: frozenset[str] = frozenset(
    {
        "pyside6/opengl32sw.dll",
        "pyside6/plugins/imageformats/qpdf.dll",
        "pyside6/plugins/multimedia/ffmpegmediaplugin.dll",
        "pyside6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll",
    }
)


def is_excluded_pyside6_entry(dest_rel: str) -> bool:
    """Return True for explicitly excluded Qt6 modules/plugins pulled indirectly by hooks."""
    norm = dest_rel.replace("\\", "/").strip("/").casefold()
    if norm in EXCLUDED_PYSIDE6_EXACT:
        return True
    return norm.startswith(EXCLUDED_PYSIDE6_PREFIXES)


def is_banned_pure_module(mod_name: str, src_path: str = "") -> bool:
    """Return True if a PYMODULE `(mod_name, src_path)` entry belongs to a banned package."""
    mod_parts = [part for part in mod_name.casefold().split(".") if part]
    if mod_parts:
        root_pkg = mod_parts[0]
        if any(root_pkg.startswith(prefix) for prefix in BANNED_NAME_PREFIXES):
            return True
        if any(part in BANNED_NAME_PREFIXES for part in mod_parts):
            return True
    norm_src = src_path.replace("\\", "/").strip("/").casefold()
    if norm_src:
        src_parts = norm_src.split("/")
        src_name = src_parts[-1]
        if ".bak" in src_name or "smoke-evidence" in norm_src:
            return True
    return False


def filter_toc_entries(entries: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Filter PyInstaller TOC tuples `(dest_name, src_name, typecode)` against hygiene rules."""
    return [
        row
        for row in entries
        if not is_banned_bundle_entry(row[0], row[1]) and not is_excluded_pyside6_entry(row[0])
    ]


# ── PyInstaller Build Execution ───────────────────────────────────────────────
if "Analysis" in globals():
    from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

    extra_hidden = (
        list(HIDDEN_IMPORTS)
        + collect_submodules("wubaiji")
        + collect_submodules("wubaiji.ui.panels")
        + collect_submodules("_wubaiji_core")
        + collect_submodules("mcp", filter=lambda name: not name.startswith("mcp.cli"))
    )
    all_datas = collect_declared_datas(copy_metadata_fn=copy_metadata)
    all_datas.extend(collect_data_files("mcp"))
    all_datas.extend(collect_data_files("rfc3987_syntax"))
    all_datas.extend(collect_data_files("opentimelineio"))
    all_binaries = collect_declared_binaries()

    for pkg_name in ("PySide6QtAds", "av", "wgpu", "rendercanvas"):
        try:
            p_datas, p_bins, p_hidden = collect_all(pkg_name)
        except (ImportError, OSError, RuntimeError) as exc:
            _LOG.warning("collect_all(%s) skipped: %s", pkg_name, exc)
            continue
        all_datas.extend(p_datas)
        all_binaries.extend(p_bins)
        extra_hidden.extend(p_hidden)

    a = Analysis(
        [str(ENTRY_SCRIPT)],
        pathex=[str(REPO_ROOT), str(SRC_ROOT)],
        binaries=all_binaries,
        datas=all_datas,
        hiddenimports=sorted(set(extra_hidden)),
        hookspath=[],
        hooksconfig={},
        runtime_hooks=[],
        excludes=list(EXCLUDED_MODULES),
        noarchive=False,
        optimize=0,
    )

    a.binaries = filter_toc_entries(a.binaries)
    a.datas = filter_toc_entries(a.datas)
    a.pure = [row for row in a.pure if not is_banned_pure_module(row[0], row[1])]

    pyz = PYZ(a.pure)

    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch="x86_64",
        icon=str(verify_light_app_icon(ICON_PATH)),
    )

    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=APP_NAME,
    )
