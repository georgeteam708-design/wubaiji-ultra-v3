"""Truthful CycloneDX 1.5 SBOM scanner over the ACTUAL frozen `_internal/` directory.

Scans:
1. Actual `.dist-info/METADATA` distributions inside `_internal/` (zero dev-tool leakage).
2. Actual native `.dll` / `.pyd` / `.exe` binaries inside `_internal/` (including LGPL shared
   boundaries: PySide6/Qt6, PySide6-QtAds, PyAV/FFmpeg, libsndfile, libsoxr; plus optional
   Intel XeSS3 and AMD FSR3).
3. Rust dependencies from `cargo metadata` / `crates/Cargo.lock` (only when `_wubaiji_core*.pyd`
   is actually bundled).
4. C++20 DX12 engine third-party dependencies in `native/wubaiji_engine3d/third_party/`
   (only when `wubaiji_engine3d.dll` is actually bundled).
5. Shipped assets, including the individual menu edits and the embedded JPEGs inside world GLBs.

Enforces ZERO GPL/AGPL components and ZERO banned dev/bloat artifacts inside `_internal/`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from email.message import Message
from email.parser import Parser
from pathlib import Path
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
CYCLONEDX_SCHEMA_1_5 = "http://cyclonedx.org/schema/bom-1.5.schema.json"
_ROUND_FONT_DIR = Path("assets/brand/fonts")
_ROUND_LICENSE = _ROUND_FONT_DIR / "ChillRoundGothic-LICENSE.txt"
_ROUND_SOURCE = "https://github.com/Warren2060/ChillRoundGothic/tree/53505f0818983d2fcdda00dc66e051ad13e81ffb"
_STAGE_MUSIC = (
    ("hymn", "Hymn to the Dawn", "hymn-to-the-dawn"),
    ("sleep", "Sleep", "sleep"),
    ("unraveling", "Unraveling", "unraveling"),
)
# Keep the two-map layout readable for audits of previous frozen releases.
_TERRAIN_IMAGE = re.compile(r"(rock_face(?:_03)?|cliff_side)_(diff|nor_gl|arm|ao)_1k")

# Matches GPL / AGPL tokens while NOT matching LGPL (because of the preceding 'L').
_FORBIDDEN_GPL_RE = re.compile(r"(?<![A-Za-z])A?GPL(?:[-_ ]?[0-9.]+)?(?![A-Za-z])", re.IGNORECASE)

_BANNED_INTERNAL_DISTS: frozenset[str] = frozenset(
    {
        "pyqt6",
        "pyqt6-qt6",
        "pyqt6-sip",
        "pyqt6-webengine",
        "pyqt6-webengine-qt6",
        "pyqt6ads",
        "pyside6-webengine",
        "pyside6_webengine",
        "pytest",
        "pytest-qt",
        "hypothesis",
        "ruff",
        "mypy",
        "mypy-extensions",
        "pyright",
        "cython",
        "import-linter",
        "grimp",
        "deptry",
        "maturin",
        "cyclonedx-bom",
        "cyclonedx-python-lib",
        "numba",
        "llvmlite",
        "librosa",
        "scikit-learn",
        "pandas",
        "pygame",
        "pyqtgraph",
    }
)

_BANNED_BINARY_PREFIXES: tuple[str, ...] = (
    "pyqt6",
    "qt6webengine",
    "qtwebengine",
    "llvmlite",
    "numba",
    "pandas",
    "pygame",
    "pyqtgraph",
)

_BANNED_BINARY_EXACT_NAMES: frozenset[str] = frozenset(
    {
        "engine3d.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
        "wubaijifastmcp.exe",
        "webview2host.exe",
        "llvmlite.dll",
        "qtwebengine_devtools_resources.debug.pak",
    }
)

# Canonical license overrides/mappings for runtime Python packages whose METADATA may omit SPDX IDs.
_PYPI_LICENSE_MAP: dict[str, str] = {
    "wubaiji": "MIT",
    "wubaiji-core": "MIT",
    "pyside6": "LGPL-3.0-only",
    "pyside6-essentials": "LGPL-3.0-only",
    "pyside6_essentials": "LGPL-3.0-only",
    "pyside6-addons": "LGPL-3.0-only",
    "pyside6_addons": "LGPL-3.0-only",
    "pyside6-qtads": "LGPL-2.1-or-later",
    "shiboken6": "LGPL-3.0-only",
    "av": "BSD-3-Clause",
    "soundfile": "BSD-3-Clause",
    "soxr": "LGPL-2.1-or-later",
    "numpy": "BSD-3-Clause",
    "scipy": "BSD-3-Clause",
    "wgpu": "BSD-2-Clause",
    "rendercanvas": "BSD-2-Clause",
    "msgspec": "BSD-3-Clause",
    "orjson": "Apache-2.0 OR MIT",
    "zstandard": "BSD-3-Clause",
    "psygnal": "BSD-3-Clause",
    "pydantic": "MIT",
    "pydantic-core": "MIT",
    "pydantic-settings": "MIT",
    "platformdirs": "MIT",
    "pluggy": "MIT",
    "httpx": "BSD-3-Clause",
    "httpcore": "BSD-3-Clause",
    "openai": "Apache-2.0",
    "mcp": "MIT",
    "uvicorn": "BSD-3-Clause",
    "pymvr": "MIT",
    "pygdtf": "MIT",
    "opentimelineio": "Apache-2.0",
    "coloraide": "MIT",
    "superqt": "BSD-3-Clause",
    "qtpy": "MIT",
    "pygments": "BSD-2-Clause",
    "loguru": "MIT",
    "sentry-sdk": "MIT",
    "opentelemetry-api": "Apache-2.0",
    "opentelemetry-sdk": "Apache-2.0",
    "opentelemetry-semantic-conventions": "Apache-2.0",
    "ifaddr": "MIT",
    "watchfiles": "MIT",
    "diskcache": "Apache-2.0",
    "certifi": "MPL-2.0",
    "charset-normalizer": "MIT",
    "idna": "BSD-3-Clause",
    "urllib3": "MIT",
    "anyio": "MIT",
    "sniffio": "MIT OR Apache-2.0",
    "h11": "MIT",
    "starlette": "BSD-3-Clause",
    "sse-starlette": "BSD-3-Clause",
    "click": "BSD-3-Clause",
    "jsonschema": "MIT",
    "jsonschema-specifications": "MIT",
    "referencing": "MIT",
    "rpds-py": "MIT",
    "attrs": "MIT",
    "cffi": "MIT",
    "pycparser": "BSD-3-Clause",
    "typing-extensions": "PSF-2.0",
    "typing_extensions": "PSF-2.0",
    "annotated-types": "MIT",
    "win32-setctime": "MIT",
    "win32_setctime": "MIT",
    "python-dotenv": "BSD-3-Clause",
    "python-multipart": "Apache-2.0",
    "cryptography": "Apache-2.0 OR BSD-3-Clause",
    "pywin32": "PSF-2.0",
}

# Known third-party native dependencies inside `native/wubaiji_engine3d/third_party/`.
_ENGINE3D_THIRD_PARTY_LICENSES: dict[str, tuple[str, str, str]] = {
    "cgltf": ("1.15", "MIT", "native/wubaiji_engine3d/third_party/cgltf/LICENSE"),
    "dear-imgui-1.93.0": ("1.93.0", "MIT", "native/wubaiji_engine3d/third_party/dear-imgui-1.93.0/LICENSE.txt"),
    "fidelityfx-sdk-1.1.4": (
        "1.1.4",
        "MIT",
        "native/wubaiji_engine3d/third_party/fidelityfx-sdk-1.1.4/LICENSE.txt",
    ),
    "glm": ("1.0.1", "MIT", "native/wubaiji_engine3d/third_party/glm/LICENSE.txt"),
    "imguizmo-1.10": ("1.10", "MIT", "native/wubaiji_engine3d/third_party/imguizmo-1.10/LICENSE"),
    "implot-1.1": ("1.1", "MIT", "native/wubaiji_engine3d/third_party/implot-1.1/LICENSE"),
    "meshoptimizer-v1.0": ("1.0", "MIT", "native/wubaiji_engine3d/third_party/meshoptimizer-v1.0/LICENSE.md"),
    "mode2": ("2.0.0", "MIT", "native/wubaiji_engine3d/third_party/mode2/NOTICE.md"),
    "nlohmann": ("3.11.3", "MIT", "native/wubaiji_engine3d/third_party/nlohmann/LICENSE.MIT"),
    "sentry-native": ("0.17.7", "MIT", "native/wubaiji_engine3d/third_party/sentry-native/LICENSE"),
    "stb_image": ("2.30", "MIT OR Unlicense", "native/wubaiji_engine3d/third_party/stb_image/LICENSE"),
    "tracy": ("0.15.0", "BSD-3-Clause", "native/wubaiji_engine3d/third_party/tracy/LICENSE"),
    "ufbx-0.23.1": ("0.23.1", "MIT", "native/wubaiji_engine3d/third_party/ufbx-0.23.1/LICENSE"),
    "xess3": (
        "3.0.2",
        "Intel Simplified Software License (Version October 2022)",
        "native/wubaiji_engine3d/third_party/xess3/LICENSE",
    ),
}

_RUST_CRATE_FALLBACK_LICENSES: dict[str, str] = {
    "pyo3": "MIT OR Apache-2.0",
    "pyo3-ffi": "MIT OR Apache-2.0",
    "pyo3-macros": "MIT OR Apache-2.0",
    "pyo3-macros-backend": "MIT OR Apache-2.0",
    "pyo3-build-config": "MIT OR Apache-2.0",
    "target-lexicon": "Apache-2.0 WITH LLVM-exception",
    "unicode-ident": "(MIT OR Apache-2.0) AND Unicode-3.0",
    "zstd": "MIT",
    "zstd-safe": "MIT OR Apache-2.0",
    "zstd-sys": "MIT OR Apache-2.0",
    "ring": "ISC AND MIT AND OpenSSL",
}


class SbomComplianceError(RuntimeError):
    """Raised for forbidden components, banned artifacts or missing asset notices."""


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _is_forbidden_gpl(license_text: str) -> bool:
    if not license_text:
        return False
    # Explicitly allow known bootloader/LLVM exceptions if ever encountered in build metadata.
    if "Bootloader-exception" in license_text or "WITH LLVM-exception" in license_text:
        cleaned = license_text.replace("GPL-2.0-or-later WITH Bootloader-exception", "")
        return bool(_FORBIDDEN_GPL_RE.search(cleaned))
    return bool(_FORBIDDEN_GPL_RE.search(license_text))


def _license_entry(license_expr: str) -> dict[str, dict[str, str]]:
    text = license_expr.strip() or "NOASSERTION"
    # Use SPDX `id` for single clean SPDX identifiers; `expression`/`name` otherwise.
    if " " not in text and text != "NOASSERTION" and not text.startswith("Intel "):
        return {"license": {"id": text}}
    return {"license": {"name": text}}


def _infer_license_from_metadata(msg: Message, pkg_name: str) -> str:
    norm = _normalize_pkg_name(pkg_name)
    if norm in _PYPI_LICENSE_MAP:
        return _PYPI_LICENSE_MAP[norm]
    spdx_expr = str(msg.get("License-Expression") or "").strip()
    if spdx_expr:
        return spdx_expr
    lic_field = str(msg.get("License") or "").strip()
    if lic_field and lic_field.upper() != "UNKNOWN" and len(lic_field) <= 80 and "\n" not in lic_field:
        return lic_field
    classifiers = [str(c) for c in msg.get_all("Classifier", [])]
    for cls in classifiers:
        if cls.startswith("License :: OSI Approved :: "):
            return cls.removeprefix("License :: OSI Approved :: ").strip()
    return "NOASSERTION"


def _load_uv_lock_hashes(repo_root: Path) -> dict[tuple[str, str], str]:
    lock_path = repo_root / "uv.lock"
    if not lock_path.is_file():
        return {}
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    hashes: dict[tuple[str, str], str] = {}
    for pkg in data.get("package", []):
        name = _normalize_pkg_name(str(pkg.get("name", "")))
        version = str(pkg.get("version", ""))
        for wheel in pkg.get("wheels", []):
            url = str(wheel.get("url", ""))
            digest = str(wheel.get("hash", ""))
            if ("win_amd64" in url or "py3-none-any" in url) and digest.startswith("sha256:"):
                hashes[(name, version)] = digest.split(":", 1)[1]
                break
    return hashes


def _scan_internal_dist_infos(
    internal_dir: Path,
    uv_hashes: dict[tuple[str, str], str],
) -> tuple[list[dict[str, object]], list[str]]:
    """Scan actual `*.dist-info` directories inside `_internal/`."""
    components: list[dict[str, object]] = []
    violations: list[str] = []
    seen: set[tuple[str, str]] = set()
    parser = Parser()

    for dist_dir in sorted(internal_dir.rglob("*.dist-info")):
        if not dist_dir.is_dir():
            continue
        meta_path = dist_dir / "METADATA"
        if not meta_path.is_file():
            continue
        msg = parser.parsestr(meta_path.read_text(encoding="utf-8", errors="replace"))
        name = str(msg.get("Name") or dist_dir.name.split("-", 1)[0]).strip()
        version = str(msg.get("Version") or "0.0.0").strip()
        norm = _normalize_pkg_name(name)
        if (norm, version) in seen:
            continue
        seen.add((norm, version))

        lic_text = _infer_license_from_metadata(msg, name)
        raw_meta_lic = " ".join(
            [
                str(msg.get("License-Expression") or ""),
                str(msg.get("License") or ""),
                *msg.get_all("Classifier", []),
            ]
        )
        if norm in _BANNED_INTERNAL_DISTS:
            violations.append(f"Banned distribution found in _internal/: {name}=={version}")
        if _is_forbidden_gpl(lic_text) or (norm not in _PYPI_LICENSE_MAP and _is_forbidden_gpl(raw_meta_lic)):
            violations.append(f"Forbidden GPL/AGPL distribution in _internal/: {name}=={version} ({lic_text})")

        entry: dict[str, object] = {
            "bom-ref": f"pypi:{norm}@{version}",
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{norm}@{version}",
            "licenses": [_license_entry(lic_text)],
            "properties": [
                {"name": "wubaiji:origin", "value": "frozen-dist-info"},
                {"name": "wubaiji:path", "value": dist_dir.relative_to(internal_dir).as_posix()},
            ],
        }
        sha = uv_hashes.get((norm, version))
        if sha:
            entry["hashes"] = [{"alg": "SHA-256", "content": sha}]
        components.append(entry)

    return components, violations


def _scan_internal_native_binaries(internal_dir: Path) -> tuple[list[dict[str, object]], list[str], dict[str, bool]]:
    """Scan actual `.dll` / `.pyd` / `.exe` files in `_internal/` for native & LGPL boundaries."""
    components: list[dict[str, object]] = []
    violations: list[str] = []
    detected = {
        "has_wubaiji_core": False,
        "has_engine3d_dll": False,
        "has_xess3": False,
        "has_fsr3": False,
    }
    seen_refs: set[str] = set()

    def _add_native(
        bom_ref: str,
        name: str,
        version: str,
        license_expr: str,
        file_path: Path,
        origin: str,
    ) -> None:
        if bom_ref in seen_refs:
            return
        seen_refs.add(bom_ref)
        components.append(
            {
                "bom-ref": bom_ref,
                "type": "library",
                "name": name,
                "version": version,
                "licenses": [_license_entry(license_expr)],
                "hashes": [{"alg": "SHA-256", "content": _sha256_file(file_path)}],
                "properties": [
                    {"name": "wubaiji:origin", "value": origin},
                    {"name": "wubaiji:path", "value": file_path.relative_to(internal_dir).as_posix()},
                ],
            }
        )

    for bin_path in sorted(internal_dir.rglob("*")):
        if not bin_path.is_file():
            continue
        suffix = bin_path.suffix.lower()
        if suffix not in {".dll", ".pyd", ".exe"}:
            continue
        rel = bin_path.relative_to(internal_dir).as_posix()
        rel_lower = rel.casefold()
        name_lower = bin_path.name.casefold()

        rel_parts = rel_lower.split("/")
        if name_lower in _BANNED_BINARY_EXACT_NAMES or any(
            part.startswith(_BANNED_BINARY_PREFIXES) for part in rel_parts
        ):
            violations.append(f"Banned native binary in _internal/: {rel}")

        if name_lower.startswith(("pyqt6", "qt6webengine")):
            _add_native(f"binary:{rel}", bin_path.name, "unknown", "GPL-3.0-only", bin_path, "frozen-binary")
            violations.append(f"GPL binary leaked into _internal/: {rel}")
            continue

        if name_lower.startswith("_wubaiji_core") and suffix == ".pyd":
            detected["has_wubaiji_core"] = True
            _add_native("native:wubaiji-core", "_wubaiji_core", "0.1.0", "MIT", bin_path, "frozen-native-pyd")
        elif name_lower == "wubaiji_engine3d.dll":
            detected["has_engine3d_dll"] = True
            _add_native(
                "native:wubaiji-engine3d",
                "wubaiji_engine3d",
                "3.0.0",
                "MIT",
                bin_path,
                "frozen-native-dll",
            )
        elif name_lower.startswith("libxess") or name_lower == "libxell.dll":
            detected["has_xess3"] = True
            _add_native(
                f"native:intel-xess3:{name_lower}",
                f"intel-xess-sdk/{bin_path.name}",
                "3.0.2",
                "Intel Simplified Software License (Version October 2022)",
                bin_path,
                "frozen-native-dll",
            )
        elif name_lower == "amd_fidelityfx_dx12.dll":
            detected["has_fsr3"] = True
            _add_native(
                "native:amd-fsr3",
                "fidelityfx-sdk-dx12",
                "1.1.4",
                "MIT",
                bin_path,
                "frozen-native-dll",
            )
        elif name_lower.startswith(("avcodec-", "avformat-", "avutil-", "swresample-", "swscale-")):
            _add_native(
                f"lgpl:ffmpeg:{name_lower}",
                f"ffmpeg-shared/{bin_path.name}",
                "PyAV-bundled",
                "LGPL-2.1-or-later",
                bin_path,
                "lgpl-dynamic-boundary",
            )
        elif name_lower.startswith("libsndfile"):
            _add_native(
                f"lgpl:libsndfile:{name_lower}",
                "libsndfile",
                "soundfile-bundled",
                "LGPL-2.1-or-later",
                bin_path,
                "lgpl-dynamic-boundary",
            )
        elif name_lower.startswith("_ads") and suffix == ".pyd":
            _add_native(
                "lgpl:pyside6-qtads-ext",
                "PySide6-QtAds (_ads.pyd)",
                "5.1.1.1",
                "LGPL-2.1-or-later",
                bin_path,
                "lgpl-dynamic-boundary",
            )

    # Also detect leaked top-level directories lacking `.dist-info`
    for top_dir in sorted(p for p in internal_dir.iterdir() if p.is_dir()):
        if _normalize_pkg_name(top_dir.name) in _BANNED_INTERNAL_DISTS:
            violations.append(f"Banned package directory found in _internal/: {top_dir.name}")

    return components, violations, detected


def _locate_cargo_exe() -> str | None:
    which = shutil.which("cargo")
    if which:
        return which
    fallback = Path.home() / ".cargo" / "bin" / "cargo.exe"
    return str(fallback) if fallback.is_file() else None


def _scan_rust_dependencies(repo_root: Path) -> tuple[list[dict[str, object]], list[str]]:
    """Collect Rust dependency inventory via `cargo metadata` or `Cargo.lock`."""
    manifest = repo_root / "crates" / "Cargo.toml"
    components: list[dict[str, object]] = []
    violations: list[str] = []
    if not manifest.is_file():
        return components, violations

    cargo_exe = _locate_cargo_exe()
    if cargo_exe is not None:
        try:
            proc = subprocess.run(
                [cargo_exe, "metadata", "--manifest-path", str(manifest), "--format-version", "1", "--locked"],
                check=True,
                capture_output=True,
                encoding="utf-8",
            )
            meta = json.loads(proc.stdout)
            for pkg in meta.get("packages", []):
                name = str(pkg.get("name", ""))
                version = str(pkg.get("version", ""))
                if not name or name.startswith("wubaiji"):
                    continue
                lic = str(pkg.get("license") or _RUST_CRATE_FALLBACK_LICENSES.get(name, "MIT OR Apache-2.0"))
                if _is_forbidden_gpl(lic):
                    violations.append(f"Forbidden GPL/AGPL Rust crate: {name}@{version} ({lic})")
                components.append(
                    {
                        "bom-ref": f"cargo:{name}@{version}",
                        "type": "library",
                        "name": name,
                        "version": version,
                        "purl": f"pkg:cargo/{name}@{version}",
                        "licenses": [_license_entry(lic)],
                        "properties": [{"name": "wubaiji:origin", "value": "cargo-metadata"}],
                    }
                )
            if components:
                return components, violations
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
            # Fall back cleanly to parsing Cargo.lock when offline/unmerged.
            pass

    seen: set[tuple[str, str]] = set()
    lock_files = [repo_root / "crates" / "Cargo.lock", *sorted((repo_root / "crates").glob("*/Cargo.lock"))]
    for lock_path in lock_files:
        if not lock_path.is_file():
            continue
        lock_data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
        for pkg in lock_data.get("package", []):
            name = str(pkg.get("name", ""))
            version = str(pkg.get("version", ""))
            if not name or name.startswith("wubaiji") or (name, version) in seen:
                continue
            seen.add((name, version))
            lic = _RUST_CRATE_FALLBACK_LICENSES.get(name, "MIT OR Apache-2.0")
            entry: dict[str, object] = {
                "bom-ref": f"cargo:{name}@{version}",
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"pkg:cargo/{name}@{version}",
                "licenses": [_license_entry(lic)],
                "properties": [
                    {"name": "wubaiji:origin", "value": "cargo-lock"},
                    {"name": "wubaiji:lockfile", "value": lock_path.relative_to(repo_root).as_posix()},
                ],
            }
            checksum = str(pkg.get("checksum") or "")
            if checksum:
                entry["hashes"] = [{"alg": "SHA-256", "content": checksum}]
            components.append(entry)

    return components, violations


def _scan_engine3d_third_party(repo_root: Path, *, has_xess3: bool, has_fsr3: bool) -> list[dict[str, object]]:
    """Collect third-party libraries statically linked into `wubaiji_engine3d.dll`."""
    tp_root = repo_root / "native" / "wubaiji_engine3d" / "third_party"
    components: list[dict[str, object]] = []
    if not tp_root.is_dir():
        return components

    for entry_dir in sorted(p for p in tp_root.iterdir() if p.is_dir()):
        dir_name = entry_dir.name
        if dir_name == "xess3" and not has_xess3:
            # Header-only XeSS stubs are inert when libxess DLLs are omitted; keep metadata minimal.
            continue
        if dir_name == "fidelityfx-sdk-1.1.4" and not has_fsr3:
            continue
        info = _ENGINE3D_THIRD_PARTY_LICENSES.get(dir_name)
        if info is None:
            components.append(
                {
                    "bom-ref": f"native-tp:{dir_name}",
                    "type": "library",
                    "name": dir_name,
                    "version": "unknown",
                    "licenses": [_license_entry("NOASSERTION")],
                    "properties": [{"name": "wubaiji:origin", "value": "engine3d-third-party"}],
                }
            )
            continue
        version, lic_expr, evidence_rel = info
        comp: dict[str, object] = {
            "bom-ref": f"native-tp:{dir_name}@{version}",
            "type": "library",
            "name": dir_name,
            "version": version,
            "licenses": [_license_entry(lic_expr)],
            "properties": [{"name": "wubaiji:origin", "value": "engine3d-third-party"}],
        }
        if (repo_root / evidence_rel).is_file():
            comp["evidence"] = {"identity": {"field": "name", "concludedValue": evidence_rel}}
        components.append(comp)

    # FlatBuffers is fetched/built by `native/wubaiji_engine3d/CMakeLists.txt` (`03fffb2`).
    components.append(
        {
            "bom-ref": "native-tp:flatbuffers@03fffb2",
            "type": "library",
            "name": "flatbuffers",
            "version": "03fffb2",
            "licenses": [_license_entry("Apache-2.0")],
            "properties": [{"name": "wubaiji:origin", "value": "engine3d-cmake-dep"}],
        }
    )
    return components


def _require_notice(root: Path, notice: Path, violations: list[str]) -> None:
    """A notice in the source tree does not establish that the frozen copy includes it."""
    if not notice.is_file() or not notice.read_bytes().strip():
        violations.append(f"Bundled assets require {notice.relative_to(root).as_posix()}")


def _stage_component(
    ref: str,
    name: str,
    author: str,
    license_id: str,
    locations: Sequence[str],
    notice: str,
    *,
    version: str = "bundled",
    source: str = "",
    digest: str = "",
) -> dict[str, object]:
    result: dict[str, object] = {
        "bom-ref": f"asset:{ref}@{version}",
        "type": "data",
        "name": name,
        "version": version,
        "author": author,
        "licenses": [_license_entry(license_id)],
        "properties": [
            {"name": "wubaiji:origin", "value": "frozen-asset"},
            {"name": "wubaiji:notice", "value": notice},
        ],
        "evidence": {"occurrences": [{"location": path} for path in locations]},
    }
    if digest:
        result["hashes"] = [{"alg": "SHA-256", "content": digest}]
    if source:
        result["externalReferences"] = [{"type": "website", "url": source}]
    return result


def _stage_audio(root: Path, violations: list[str]) -> Iterator[dict[str, object]]:
    audio = root / "assets" / "ui_mode_audio"
    kenney = audio / "Kenney-Interface-Sounds"
    archived = sorted(p for p in kenney.rglob("*") if p.is_file() and p.suffix.lower() in {".wav", ".ogg"})
    if archived:
        _require_notice(root, kenney / "License.txt", violations)
        for folder in sorted({p.parent for p in archived}):
            _require_notice(root, folder / "NOTICE.md", violations)
        yield _stage_component(
            "kenney-interface-sounds",
            "Kenney Interface Sounds",
            "Kenney",
            "CC0-1.0",
            [p.relative_to(root).as_posix() for p in archived],
            (kenney / "License.txt").relative_to(root).as_posix(),
            version="1.0",
            source="https://kenney.nl/assets/interface-sounds",
        )

    original = audio / "Wubaiji"
    effects = sorted(p for p in original.glob("*.wav") if p.is_file())
    if effects:
        _require_notice(root, original / "NOTICE.md", violations)
    for effect in effects:
        yield _stage_component(
            f"wubaiji-stage-{effect.stem}",
            f"Wubaiji stage effect — {effect.stem}",
            "Wubaiji ULTRA Contributors",
            "MIT",
            [effect.relative_to(root).as_posix()],
            (original / "NOTICE.md").relative_to(root).as_posix(),
            digest=_sha256_file(effect),
        )

    ambient = audio / "Ambient"
    tracks = {p.name: p for p in ambient.glob("*.ogg") if p.is_file()}
    if tracks:
        _require_notice(root, ambient / "NOTICE.md", violations)
    for key, title, slug in _STAGE_MUSIC:
        track = tracks.pop(f"{key}.ogg", None)
        if track is not None:
            yield _stage_component(
                f"scott-buckley-{slug}",
                f"Scott Buckley — {title}",
                "Scott Buckley",
                "CC-BY-4.0",
                [track.relative_to(root).as_posix()],
                (ambient / "NOTICE.md").relative_to(root).as_posix(),
                source=f"https://www.scottbuckley.com.au/library/{slug}/",
                digest=_sha256_file(track),
            )
    for filename in sorted(tracks):
        violations.append(f"Uncredited menu music: {tracks[filename].relative_to(root).as_posix()}")


def _terrain_inventory(images: Sequence[dict[str, str]], credit: str) -> Iterator[tuple[int, str, str]]:
    """Reject partial sets so a broken embedded map cannot disappear from the inventory."""
    channels: dict[str, set[str]] = {}
    for index, image in enumerate(images):
        name = image.get("name", "")
        match = _TERRAIN_IMAGE.fullmatch(name)
        if not match:
            continue
        slug, kind = match.groups()
        seen = channels.setdefault(slug, set())
        if kind in seen or image.get("mimeType") != "image/jpeg":
            raise ValueError(f"invalid or duplicate terrain image {name}")
        seen.add(kind)
        yield index, slug, kind
    if "polyhaven.com/a/" in credit and credit.rsplit("/", 1)[-1] not in channels:
        raise ValueError("declared terrain source has no matching images")
    for slug, kinds in channels.items():
        if kinds not in ({"diff", "nor_gl", "arm"}, {"ao", "nor_gl"}):
            raise ValueError(f"incomplete terrain map set for {slug}")


def _embedded_maps(scene: Path) -> Iterator[tuple[str, str, str]]:
    """Read the image buffer views written by tools.world_surface, without a renderer or authoring assets."""
    with scene.open("rb") as stream:
        magic, version, length, size, kind = struct.unpack("<4sIII4s", stream.read(20))
        if (magic, version, length, kind) != (b"glTF", 2, scene.stat().st_size, b"JSON") or size > length - 20:
            raise ValueError("invalid GLB header")
        doc = json.loads(stream.read(size))
        images = doc.get("images", [])
        inventory = tuple(_terrain_inventory(images, doc.get("asset", {}).get("copyright", "")))
        if not inventory:
            return
        binary_size, tag = struct.unpack("<I4s", stream.read(8))
        start = stream.tell()
        if tag != b"BIN\0" or start + binary_size > length:
            raise ValueError("invalid GLB binary chunk")
        for index, slug, channel in inventory:
            view = doc["bufferViews"][images[index]["bufferView"]]
            offset = view.get("byteOffset", 0)
            count = view["byteLength"]
            if view["buffer"] != 0 or offset < 0 or count <= 0 or offset + count > binary_size:
                raise ValueError("invalid terrain image range")
            stream.seek(start + offset)
            yield slug, channel, hashlib.sha256(stream.read(count)).hexdigest()


def _stage_surfaces(root: Path, violations: list[str]) -> Iterator[dict[str, object]]:
    # Two sets are reused by multiple worlds. Attribute each distinct embedded image once.
    labels = {
        "diff": "white-balanced diffuse",
        "nor_gl": "OpenGL tangent-space normal",
        "arm": "recompressed ambient occlusion, roughness and metalness",
        "ao": "ambient occlusion",
    }
    uses: dict[tuple[str, str, str], list[str]] = {}
    for scene in sorted((root / "assets/worlds").glob("*.glb")):
        relative = scene.relative_to(root).as_posix()
        try:
            # Finish validation before recording any claims about this scene.
            for key in tuple(_embedded_maps(scene)):
                uses.setdefault(key, []).append(relative)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, struct.error, OSError) as error:
            violations.append(f"Cannot identify embedded textures in {relative}: {error}")
    if uses:
        # The authoring-side terrain/NOTICE.md stays with the local JPGs. LICENSES.md ships.
        _require_notice(root, root / "LICENSES.md", violations)
    for (slug, kind, digest), paths in sorted(uses.items()):
        yield _stage_component(
            f"poly-haven-{slug}-{kind}-{digest[:12]}",
            f"Poly Haven {slug} ({labels[kind]})",
            "Poly Haven",
            "CC0-1.0",
            paths,
            "LICENSES.md",
            version="1k",
            source=f"https://polyhaven.com/a/{slug}",
            digest=digest,
        )


def _scan_bundled_assets_notices(internal_dir: Path) -> tuple[list[dict[str, object]], list[str]]:
    """Inventory actual assets and report missing credits from the same frozen directory."""
    violations: list[str] = []
    assets = list(_stage_audio(internal_dir, violations))
    assets.extend(_stage_surfaces(internal_dir, violations))
    for weight in ("Medium", "Bold"):
        font_path = internal_dir / _ROUND_FONT_DIR / f"ChillRoundGothic_{weight}.otf"
        if not font_path.is_file():
            continue
        if not (internal_dir / _ROUND_LICENSE).is_file():
            violations.append(f"{font_path.name} requires {_ROUND_LICENSE.as_posix()} in the bundle")
        assets.append(
            {
                "bom-ref": f"asset:chill-round-gothic-{weight.lower()}@3.750",
                "type": "data",
                "name": f"Chill Round Gothic {weight}",
                "version": "3.750",
                "licenses": [{"license": {"id": "OFL-1.1"}}],
                "hashes": [{"alg": "SHA-256", "content": _sha256_file(font_path)}],
                "externalReferences": [{"type": "distribution", "url": _ROUND_SOURCE}],
                "properties": [{"name": "wubaiji:origin", "value": "frozen-asset"}],
            }
        )
    if (internal_dir / "assets" / "brand" / "fonts" / "SourceHanSans-LICENSE.txt").is_file():
        assets.append(
            {
                "bom-ref": "asset:source-han-sans-sc@2.005R",
                "type": "data",
                "name": "Source Han Sans SC Bold",
                "version": "2.005R",
                "licenses": [_license_entry("OFL-1.1")],
                "properties": [{"name": "wubaiji:origin", "value": "frozen-asset"}],
            }
        )
    if (internal_dir / "resources" / "icons" / "tabler" / "LICENSE").is_file():
        assets.append(
            {
                "bom-ref": "asset:tabler-icons",
                "type": "data",
                "name": "Tabler Icons (pruned)",
                "version": "bundled",
                "licenses": [_license_entry("MIT")],
                "properties": [{"name": "wubaiji:origin", "value": "frozen-asset"}],
            }
        )
    if (internal_dir / "resources" / "engine3d" / "atmosphere" / "takram-atmosphere-0.19.1").is_dir():
        assets.append(
            {
                "bom-ref": "asset:takram-atmosphere@0.19.1",
                "type": "data",
                "name": "takram-atmosphere",
                "version": "0.19.1",
                "licenses": [_license_entry("MIT")],
                "properties": [{"name": "wubaiji:origin", "value": "frozen-asset"}],
            }
        )
    return assets, violations


def generate_sbom(
    *,
    internal_dir: Path,
    repo_root: Path = REPO_ROOT,
    signature: str = "unsigned",
    enforce_compliance: bool = True,
) -> dict[str, object]:
    """Build a truthful CycloneDX 1.5 SBOM from the ACTUAL frozen `_internal/` directory."""
    internal_dir = Path(internal_dir).resolve()
    if not internal_dir.is_dir():
        raise FileNotFoundError(f"Frozen _internal directory not found: {internal_dir}")

    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    app_version = str(pyproject["project"]["version"])
    uv_hashes = _load_uv_lock_hashes(repo_root)

    dist_components, dist_violations = _scan_internal_dist_infos(internal_dir, uv_hashes)
    bin_components, bin_violations, detected = _scan_internal_native_binaries(internal_dir)

    rust_components: list[dict[str, object]] = []
    rust_violations: list[str] = []
    if detected["has_wubaiji_core"]:
        rust_components, rust_violations = _scan_rust_dependencies(repo_root)

    engine_components: list[dict[str, object]] = []
    if detected["has_engine3d_dll"]:
        engine_components = _scan_engine3d_third_party(
            repo_root,
            has_xess3=detected["has_xess3"],
            has_fsr3=detected["has_fsr3"],
        )

    asset_components, asset_violations = _scan_bundled_assets_notices(internal_dir)
    all_violations = [*dist_violations, *bin_violations, *rust_violations, *asset_violations]
    if enforce_compliance and all_violations:
        raise SbomComplianceError(
            f"SBOM compliance check failed ({len(all_violations)} violations):\n  - "
            + "\n  - ".join(all_violations[:25])
        )

    all_components = [
        *dist_components,
        *bin_components,
        *rust_components,
        *engine_components,
        *asset_components,
    ]
    all_components.sort(key=lambda c: (str(c["type"]), str(c["name"]).casefold(), str(c["version"])))

    signed = bool(signature and signature != "unsigned")
    return {
        "$schema": CYCLONEDX_SCHEMA_1_5,
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(UTC).isoformat(),
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": "wubaiji-release-sbom-scanner",
                        "version": "3.0.0",
                    }
                ]
            },
            "component": {
                "bom-ref": f"pkg:wubaiji/wubaiji-ultra@{app_version}",
                "type": "application",
                "name": "wubaiji",
                "version": app_version,
                "licenses": [{"license": {"id": "MIT"}}],
            },
            "properties": [
                {"name": "wubaiji:lgpl_source_offer", "value": "LGPL-CORRESPONDING-SOURCE-OFFER.md"},
                {"name": "wubaiji:licenses_notice", "value": "LICENSES.md"},
                {"name": "wubaiji:authenticode_signing", "value": "SIGNED" if signed else "BLOCKED_EXTERNAL_CERT"},
                {"name": "wubaiji:gpl_violations_count", "value": str(len(all_violations) - len(asset_violations))},
                {"name": "wubaiji:asset_violations_count", "value": str(len(asset_violations))},
                {"name": "wubaiji:xess3_bundled", "value": str(detected["has_xess3"]).lower()},
                {"name": "wubaiji:fsr3_bundled", "value": str(detected["has_fsr3"]).lower()},
            ],
        },
        "components": all_components,
    }


def write_sbom(
    destination: Path,
    *,
    internal_dir: Path,
    repo_root: Path = REPO_ROOT,
    signature: str = "unsigned",
    enforce_compliance: bool = True,
) -> dict[str, object]:
    """Generate and write CycloneDX 1.5 SBOM JSON to `destination`."""
    payload = generate_sbom(
        internal_dir=internal_dir,
        repo_root=repo_root,
        signature=signature,
        enforce_compliance=enforce_compliance,
    )
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--internal-dir", type=Path, required=True, help="Frozen _internal directory to scan")
    parser.add_argument("--out", type=Path, required=True, help="Output CycloneDX 1.5 JSON path")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root for Rust/native metadata")
    parser.add_argument("--signature", type=str, default="unsigned", help="Authenticode signature status")
    parser.add_argument(
        "--allow-violations",
        action="store_true",
        help="Emit SBOM even if compliance violations are found (for audit diagnostics)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(list(argv) if argv is not None else None)
    payload = write_sbom(
        args.out,
        internal_dir=args.internal_dir,
        repo_root=args.repo_root,
        signature=args.signature,
        enforce_compliance=not args.allow_violations,
    )
    components = payload.get("components")
    count = len(components) if isinstance(components, list) else 0
    sys.stdout.write(f"Wrote CycloneDX 1.5 SBOM ({count} components): {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
