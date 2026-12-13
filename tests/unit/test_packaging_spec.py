"""Unit tests for declarative PyInstaller spec, Bundle Hygiene Gate, SBOM scanner, and license docs."""

from __future__ import annotations

import ast
import json
import runpy
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.release.build_release import (  # noqa: E402
    BundleHygieneError,
    archive_pdb_symbols,
    check_build_prerequisites,
    locate_vpk,
    run_bundle_hygiene_gate,
    verify_velopack_outputs,
)
from tools.release.generate_sbom import SbomComplianceError, generate_sbom  # noqa: E402

SPEC_PATH = REPO_ROOT / "packaging" / "wubaiji_ultra.spec"
LICENSES_PATH = REPO_ROOT / "LICENSES.md"
LGPL_OFFER_PATH = REPO_ROOT / "LGPL-CORRESPONDING-SOURCE-OFFER.md"


def _load_spec_namespace() -> dict[str, object]:
    """Execute the declarative helper section of `wubaiji_ultra.spec` without PyInstaller."""
    return runpy.run_path(str(SPEC_PATH), init_globals={"SPECPATH": str(SPEC_PATH.parent)})


def _write_dist_info(internal_dir: Path, name: str, version: str, license_expr: str) -> None:
    dist_name = f"{name.replace('-', '_')}-{version}.dist-info"
    dist_dir = internal_dir / dist_name
    dist_dir.mkdir(parents=True, exist_ok=True)
    (dist_dir / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nLicense: {license_expr}\n",
        encoding="utf-8",
    )


def _create_clean_mock_bundle(root: Path, *, include_xess3: bool = True) -> Path:
    bundle = root / "雾白纪ULTRA"
    internal = bundle / "_internal"
    internal.mkdir(parents=True, exist_ok=True)
    (bundle / "雾白纪ULTRA.exe").write_bytes(b"MZ-MOCK-EXE")
    (internal / "wubaiji_engine3d.dll").write_bytes(b"MZ-MOCK-DX12")

    core_dir = internal / "_wubaiji_core"
    core_dir.mkdir(parents=True, exist_ok=True)
    (core_dir / "_wubaiji_core.cp313-win_amd64.pyd").write_bytes(b"MZ-MOCK-PYO3")

    (internal / "LICENSES.md").write_text("MIT", encoding="utf-8")
    (internal / "LGPL-CORRESPONDING-SOURCE-OFFER.md").write_text("LGPL", encoding="utf-8")

    (internal / "resources" / "icons").mkdir(parents=True, exist_ok=True)
    (internal / "resources" / "icons" / "manifest.json").write_text("{}", encoding="utf-8")
    (internal / "resources" / "icons" / "tabler").mkdir(parents=True, exist_ok=True)
    (internal / "resources" / "icons" / "tabler" / "LICENSE").write_text("MIT", encoding="utf-8")

    (internal / "assets" / "tutorial").mkdir(parents=True, exist_ok=True)
    (internal / "assets" / "tutorial" / "用户手册.html").write_text("<html></html>", encoding="utf-8")
    (internal / "assets" / "brand" / "fonts").mkdir(parents=True, exist_ok=True)
    (internal / "assets" / "brand" / "fonts" / "SourceHanSans-LICENSE.txt").write_text("OFL-1.1", encoding="utf-8")

    pyside_dir = internal / "PySide6"
    pyside_dir.mkdir(parents=True, exist_ok=True)
    (pyside_dir / "Qt6Core.dll").write_bytes(b"MZ-QT6CORE")
    qtads_dir = internal / "PySide6QtAds"
    qtads_dir.mkdir(parents=True, exist_ok=True)
    (qtads_dir / "_ads.pyd").write_bytes(b"MZ-QTADS")
    av_libs = internal / "av.libs"
    av_libs.mkdir(parents=True, exist_ok=True)
    (av_libs / "avcodec-61.dll").write_bytes(b"MZ-AVCODEC")

    if include_xess3:
        xess_dir = internal / "resources" / "engine3d" / "xess3"
        xess_dir.mkdir(parents=True, exist_ok=True)
        (xess_dir / "libxess.dll").write_bytes(b"MZ-XESS")

    _write_dist_info(internal, "wubaiji", "3.0.0", "MIT")
    _write_dist_info(internal, "PySide6", "6.12.0", "LGPL-3.0-only")
    _write_dist_info(internal, "PySide6-QtAds", "5.1.1.1", "LGPL-2.1-or-later")
    _write_dist_info(internal, "av", "19.0.2", "BSD-3-Clause")
    _write_dist_info(internal, "numpy", "2.5.5", "BSD-3-Clause")
    return bundle


@pytest.mark.unit
def test_spec_exclusions_and_onedir_layout() -> None:
    ns = _load_spec_namespace()
    excluded = set(ns["EXCLUDED_MODULES"])  # type: ignore[arg-type]

    required_exclusions = {
        "PyQt6",
        "PyQt6.QtWebEngineCore",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "numba",
        "llvmlite",
        "librosa",
        "pandas",
        "pygame",
        "pyqtgraph",
        "Cython",
        "mypy",
        "pytest",
        "ruff",
        "pyright",
        "tools",
        "render_lab",
        "qascade_ce",
    }
    assert required_exclusions.issubset(excluded)

    is_banned = ns["is_banned_bundle_entry"]
    assert callable(is_banned)
    for bad_path in (
        "PyQt6/Qt6Core.dll",
        "PySide6/Qt6WebEngineCore.dll",
        "PySide6/resources/qtwebengine_devtools_resources.debug.pak",
        "llvmlite/binding/llvmlite.dll",
        "pandas/core/frame.py",
        "pygame/base.pyd",
        "engine3d.dll",
        "ffmpeg.exe",
        "ffprobe.exe",
        "WubaijiFastMcp.exe",
        "WebView2Host.exe",
        "assets/manual.html.bak",
        "assets/brand/fonts/HYWenHei-85W.ttf",
        "assets/fonts/汉仪文黑 85W.otf",
        "assets/fonts/local-override.ttc",
        "smoke-evidence/frame.png",
        "wubaiji_engine3d.pdb",
    ):
        assert is_banned(bad_path), f"Expected banned entry to be rejected: {bad_path}"

    for valid_path in (
        "PySide6/Qt6Core.dll",
        "PySide6QtAds/_ads.pyd",
        "av.libs/avcodec-61.dll",
        "_wubaiji_core/_wubaiji_core.cp313-win_amd64.pyd",
        "wubaiji_engine3d.dll",
        "assets/tutorial/用户手册.html",
        "resources/icons/manifest.json",
        "scipy/linalg/cython_blas.cp313-win_amd64.pyd",
        "scipy/linalg/cython_lapack.cp313-win_amd64.pyd",
        "scipy/special/cython_special.cp313-win_amd64.pyd",
    ):
        assert not is_banned(valid_path), f"Unexpected rejection for valid entry: {valid_path}"
    assert is_banned("Cython/Compiler/Code.py")
    assert is_banned("cython-3.1.0.dist-info/METADATA")

    is_banned_pure = ns["is_banned_pure_module"]
    assert callable(is_banned_pure)
    for valid_mod in ("numpy.lib", "openai.lib", "pygments.lexers.numbair", "openai._extras.pandas_proxy"):
        assert not is_banned_pure(valid_mod), f"Unexpected rejection for pure module: {valid_mod}"
    for bad_mod in ("PyQt6.QtCore", "rendercanvas.pyqt6", "pytest.main", "llvmlite.binding"):
        assert is_banned_pure(bad_mod), f"Expected banned pure module to be rejected: {bad_mod}"

    # Verify single-EXE --onedir --plain flags in AST/source
    spec_text = SPEC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(spec_text)
    assert tree is not None
    assert "exclude_binaries=True" in spec_text
    assert "upx=False" in spec_text
    assert "strip=False" in spec_text
    assert "COLLECT(" in spec_text

    collect_datas = ns["collect_declared_datas"]
    assert callable(collect_datas)
    datas = collect_datas()
    assert isinstance(datas, list)
    dest_dirs = {dest for _, dest in datas}
    assert "." in dest_dirs
    assert "assets/tutorial" in dest_dirs
    assert "resources/icons" in dest_dirs
    shipped = {Path(dest) / Path(src).name for src, dest in datas}
    assert Path("LICENSES.md") in shipped
    for key in ("tide", "cloud", "aurora", "forest", "ember"):
        assert Path("assets/worlds") / f"{key}.glb" in shipped
    # The GLBs already embed the surface maps. Keep authoring copies out of the bundle.
    assert all("asset_pipeline/terrain" not in Path(src).as_posix() for src, _ in datas)
    for folder in ("Kenney-Interface-Sounds", "Kenney-Interface-Sounds/world", "Ambient", "Wubaiji"):
        assert Path("assets/ui_mode_audio") / folder / "NOTICE.md" in shipped
    for cue in ("hymn", "sleep", "unraveling"):
        assert Path("assets/ui_mode_audio/Ambient") / f"{cue}.ogg" in shipped
    released_fonts = {Path(src).name for src, dest in datas if dest == "assets/brand/fonts"}
    assert released_fonts == {
        "ChillRoundGothic_Medium.otf",
        "ChillRoundGothic_Bold.otf",
        "ChillRoundGothic-LICENSE.txt",
        "SourceHanSansSC-Bold.otf",
        "SourceHanSans-LICENSE.txt",
        "web-ui.css",
    }


@pytest.mark.unit
def test_bundle_hygiene_gate_passes_clean_bundle_and_catches_violations(tmp_path: Path) -> None:
    bundle = _create_clean_mock_bundle(tmp_path)
    report = run_bundle_hygiene_gate(bundle)
    assert report.passed
    assert report.within_size_budget
    assert report.max_relative_path_chars <= 240
    assert report.file_count > 0

    # 1. Inject GPL PyQt6 binary
    gpl_file = bundle / "_internal" / "PyQt6" / "Qt6Core.dll"
    gpl_file.parent.mkdir(parents=True, exist_ok=True)
    gpl_file.write_bytes(b"GPL")
    with pytest.raises(BundleHygieneError, match="pyqt6"):
        run_bundle_hygiene_gate(bundle)
    gpl_file.unlink()
    gpl_file.parent.rmdir()

    # 2. Inject debug.pak
    pak = bundle / "_internal" / "qtwebengine_devtools_resources.debug.pak"
    pak.write_bytes(b"PAK")
    with pytest.raises(BundleHygieneError, match=r"qtwebengine_devtools_resources\.debug\.pak"):
        run_bundle_hygiene_gate(bundle)
    pak.unlink()

    # 3. Inject llvmlite.dll & dev tool & .bak
    for rel, pattern in (
        ("_internal/llvmlite.dll", "llvmlite"),
        ("_internal/pandas/frame.pyc", "pandas"),
        ("_internal/mypy/stub.py", "mypy"),
        ("_internal/pytest/plugin.py", "pytest"),
        ("_internal/assets/test.bak", "backup artifact"),
        ("_internal/wubaiji_engine3d.pdb", "banned file suffix"),
    ):
        target = bundle / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"BAD")
        with pytest.raises(BundleHygieneError, match=pattern):
            run_bundle_hygiene_gate(bundle)
        target.unlink()

    # 4. Inject MAX_PATH > 240 chars violation (each NTFS segment < 255, total relative > 240)
    long_rel = "_internal/assets/" + ("dir_" * 25) + "/" + ("sub_" * 25) + "/" + ("file_" * 10) + "deep.txt"
    assert len(long_rel) > 240
    long_file = Path(f"\\\\?\\{(bundle / long_rel).resolve()}")
    long_file.parent.mkdir(parents=True, exist_ok=True)
    long_file.write_text("too-long", encoding="utf-8")
    with pytest.raises(BundleHygieneError, match="exceeds 240 chars"):
        run_bundle_hygiene_gate(Path(f"\\\\?\\{bundle.resolve()}"))


@pytest.mark.unit
def test_sbom_scanner_is_truthful_and_rejects_gpl_or_dev_tools(tmp_path: Path) -> None:
    bundle = _create_clean_mock_bundle(tmp_path, include_xess3=True)
    internal = bundle / "_internal"

    sbom = generate_sbom(internal_dir=internal, repo_root=REPO_ROOT)
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.5"
    components = sbom["components"]
    assert isinstance(components, list)

    names = {str(c["name"]) for c in components}
    # Zero false positives from dev tools or excluded MIR packages installed in .venv
    for excluded_name in ("pytest", "ruff", "mypy", "pyright", "librosa", "numba", "llvmlite", "PyQt6"):
        assert excluded_name not in names

    # Zero false negatives: runtime dists, LGPL boundaries, native DLL/PYD, Rust, engine3d third_party, XeSS3
    assert "PySide6" in names
    assert "PySide6-QtAds" in names
    assert "ffmpeg-shared/avcodec-61.dll" in names
    assert "_wubaiji_core" in names
    assert "wubaiji_engine3d" in names
    assert "intel-xess-sdk/libxess.dll" in names
    assert "dear-imgui-1.93.0" in names
    assert "pyo3" in names

    # Verify optional XeSS3 disappears cleanly when omitted from _internal/
    bundle_no_xess = _create_clean_mock_bundle(tmp_path / "slim", include_xess3=False)
    sbom_slim = generate_sbom(internal_dir=bundle_no_xess / "_internal", repo_root=REPO_ROOT)
    slim_names = {str(c["name"]) for c in sbom_slim["components"]}  # type: ignore[union-attr]
    assert "intel-xess-sdk/libxess.dll" not in slim_names
    assert "xess3" not in slim_names

    # Inject GPL-3.0 package into mock _internal/ and verify SBOM gate rejects it
    _write_dist_info(internal, "evil-gpl-pkg", "1.0.0", "GPL-3.0-only")
    with pytest.raises(SbomComplianceError, match="GPL"):
        generate_sbom(internal_dir=internal, repo_root=REPO_ROOT)

    # Inject dev tool into clean bundle and verify SBOM gate rejects it
    bundle_dev = _create_clean_mock_bundle(tmp_path / "devleak")
    _write_dist_info(bundle_dev / "_internal", "pytest", "9.2.0", "MIT")
    with pytest.raises(SbomComplianceError, match="pytest"):
        generate_sbom(internal_dir=bundle_dev / "_internal", repo_root=REPO_ROOT)


@pytest.mark.unit
def test_velopack_delta_gate_and_pdb_archiving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    updates = tmp_path / "updates"
    updates.mkdir()
    pack_id = "Wubaiji.Ultra"
    version = "3.0.0"

    full = updates / f"{pack_id}-{version}-full.nupkg"
    setup = updates / f"{pack_id}-win-Setup.exe"
    portable = updates / f"{pack_id}-win-Portable.zip"
    delta = updates / f"{pack_id}-{version}-delta.nupkg"

    full.write_bytes(b"F" * 1000)
    setup.write_bytes(b"S" * 100)
    portable.write_bytes(b"P" * 100)
    delta.write_bytes(b"D" * 50)  # 5% < 10%

    ok_report = verify_velopack_outputs(updates, pack_id=pack_id, version=version)
    assert ok_report["delta_ratio"] == 0.05

    delta.write_bytes(b"D" * 150)  # 15% >= 10%
    with pytest.raises(RuntimeError, match="exceeding <10% gate"):
        verify_velopack_outputs(updates, pack_id=pack_id, version=version)

    fake_vpk = tmp_path / "tools" / "vpk.exe"
    fake_vpk.parent.mkdir(parents=True)
    fake_vpk.write_bytes(b"VPK")
    monkeypatch.setenv("WUBAIJI_VPK_PATH", str(fake_vpk))
    assert locate_vpk() == [str(fake_vpk)]

    fake_pdb = tmp_path / "custom.pdb"
    fake_pdb.write_bytes(b"PDB-DATA")
    archived = archive_pdb_symbols(
        symbols_root=tmp_path / "symbols",
        version=version,
        repo_root=REPO_ROOT,
        extra_pdb_paths=(fake_pdb,),
    )
    assert "custom.pdb" in archived
    assert (tmp_path / "symbols" / version / "symbols-manifest.json").is_file()

    # Verify JSON-serializability of SBOM + prereq check without PyInstaller
    prereq = check_build_prerequisites(repo_root=REPO_ROOT, require_pyinstaller=False)
    assert Path(prereq.spec_path).is_file()
    assert json.loads(json.dumps(ok_report))["pack_id"] == pack_id


@pytest.mark.unit
def test_licenses_and_lgpl_offer_completeness() -> None:
    licenses_text = LICENSES_PATH.read_text(encoding="utf-8")
    offer_text = LGPL_OFFER_PATH.read_text(encoding="utf-8")

    for required_token in (
        "MIT License",
        "BSD-3-Clause",
        "BSD-2-Clause",
        "Apache-2.0",
        "Zlib",
        "BSL-1.0",
        "Intel Simplified Software License",
        "PySide6",
        "LGPL-3.0",
        "PySide6-QtAds",
        "LGPL-2.1",
        "PyAV",
        "ZERO",
    ):
        assert required_token in licenses_text, f"Missing token in LICENSES.md: {required_token}"

    for required_offer_token in (
        "--onedir",
        "PySide6",
        "PySide6-QtAds",
        "PyAV",
        "libsndfile",
        "soxr",
        "LGPL-2.1",
        "LGPL-3.0",
        "three (3) years",
    ):
        assert required_offer_token in offer_text, f"Missing token in LGPL offer: {required_offer_token}"
