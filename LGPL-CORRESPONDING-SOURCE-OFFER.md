# LGPL Corresponding Source Offer & Replaceable Dynamic Library Notice

**Product:** 雾白纪 ULTRA (`wubaiji` v3.0.0)  
**Distribution Format:** Uncompressed Windows Directory Release (`--onedir --plain`, `upx=False`, `strip=False`)

This distribution is assembled as an uncompressed Windows directory bundle so that every LGPL-licensed dynamic library and CPython extension module inside `_internal/` remains directly user-replaceable in full compliance with **GNU LGPL-2.1 (§4, §6)** and **GNU LGPL-3.0 (§4)**.

---

## 1. Covered LGPL Components in `_internal/`

| Component | License | Replaceable Binary Path (`_internal/`) | Upstream Corresponding Source |
|---|---|---|---|
| `PySide6` (`PySide6_Essentials`, `PySide6_Addons`, `shiboken6`, Qt6) | `LGPL-3.0-only` | `_internal/PySide6/*.pyd`, `_internal/PySide6/Qt6*.dll`, `_internal/shiboken6/` | https://code.qt.io/cgit/pyside/pyside-setup.git & https://download.qt.io/official_releases/qt/ |
| `PySide6-QtAds` (Qt Advanced Docking System) | `LGPL-2.1-or-later` | `_internal/PySide6QtAds/_ads.pyd`, `_internal/PySide6QtAds/qtadvanceddocking*.dll` | https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System & https://github.com/mborn0/PySide6-QtAds |
| `PyAV` (shared FFmpeg DLLs) | `LGPL-2.1-or-later` (FFmpeg DLLs) / `BSD-3-Clause` (`av` wrapper) | `_internal/av.libs/avcodec-*.dll`, `avformat-*.dll`, `avutil-*.dll`, `swresample-*.dll`, `swscale-*.dll` | https://ffmpeg.org/download.html & https://github.com/PyAV-Org/PyAV |
| `libsndfile` (bundled by `soundfile`) | `LGPL-2.1-or-later` | `_internal/_soundfile_data/libsndfile*.dll` | https://github.com/libsndfile/libsndfile |
| `soxr` (`libsoxr`) | `LGPL-2.1-or-later` | `_internal/soxr/*.pyd` | https://sourceforge.net/p/soxr/code/ & https://github.com/dofuuz/python-soxr |

---

## 2. How to Replace LGPL Dynamic Libraries

Because 雾白纪 ULTRA is packaged as an uncompressed `--onedir` distribution without UPX packing or static LGPL linking:

1. Locate the application installation directory containing `雾白纪ULTRA.exe` and `_internal/`.
2. Replace the target ABI-compatible `.dll` or `.pyd` file inside `_internal/` (for example `_internal/PySide6/Qt6Widgets.dll`, `_internal/PySide6QtAds/_ads.pyd`, or `_internal/av.libs/avcodec-*.dll`) with your own compiled version of the same ABI/version series.
3. Relaunch `雾白纪ULTRA.exe` — the application loads the replaced dynamic libraries directly at runtime.

---

## 3. Written Offer for Corresponding Source

Under **GNU LGPL-2.1 §6(b)** and **GNU LGPL-3.0 §4(d)**, the distributor offers to provide any recipient of this binary distribution, upon written request, a complete machine-readable copy of the Corresponding Source code (including any build scripts and configuration files needed to build and relink the LGPL libraries listed above) on a physical medium or via electronic transfer at no charge beyond the reasonable cost of physically performing the source distribution.

- **Offer Validity:** At least three (3) years from the date of distribution of the corresponding binary release, and for as long as spare parts or customer support are offered for that product model.
- **SBOM Provenance:** Exact packaged versions and SHA-256 checksums for every component present in `_internal/` are recorded alongside this notice in `_internal/sbom.cyclonedx.json`.
