# 雾白纪 ULTRA (`wubaiji`) Third-Party Notices & License Compliance

For the Windows game, see section 5 and `StagePlayer/content/NOTICE.md` (source file `assets/stage/NOTICE.md`). The game includes [Godot Engine](https://godotengine.org/license/), seven world scenes, five public demo shows and a separately licensed soundtrack. Each third-party component retains its own terms.

**Product:** 雾白纪 ULTRA (`wubaiji` v3.0.0)  
**First-Party License:** MIT  
**Distribution Model:** Windows `--onedir --plain` (preserving LGPL dynamic-library swappability)  
**GPL / AGPL Policy:** **ZERO** `GPL` / `AGPL` runtime components (`PyQt6`, `PyQt6-WebEngine`, and `Qt6WebEngineCore` are permanently excluded).

---

## 1. First-Party Software License (MIT)

```text
MIT License

Copyright (c) 2024-2026 Wubaiji Team
Copyright (c) 2026 雾白纪 ULTRA Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2. LGPL Dynamic-Library Boundaries (User-Replaceable in `_internal/`)

In accordance with **GNU LGPL-3.0** (§4) and **GNU LGPL-2.1** (§4, §6), all LGPL-licensed libraries are distributed as unmodified, dynamically linked shared libraries or CPython extension modules inside `_internal/` in an uncompressed `--onedir` layout (UPX disabled). See [`LGPL-CORRESPONDING-SOURCE-OFFER.md`](LGPL-CORRESPONDING-SOURCE-OFFER.md) for replacement instructions and corresponding source details.

| Component | License | Replaceable Binary Path (`_internal/`) | Upstream Project |
|---|---|---|---|
| `PySide6` (`PySide6_Essentials`, `PySide6_Addons`, `shiboken6`, Qt6) | `LGPL-3.0-only` | `_internal/PySide6/*.pyd`, `_internal/PySide6/Qt6*.dll`, `_internal/shiboken6/` | https://code.qt.io/cgit/pyside/pyside-setup.git |
| `PySide6-QtAds` (Qt-Advanced-Docking-System) | `LGPL-2.1-or-later` | `_internal/PySide6QtAds/_ads.pyd`, `qtadvanceddocking*.dll` | https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System |
| `PyAV` (`av` + bundled shared FFmpeg DLLs) | `BSD-3-Clause` (`av`) / `LGPL-2.1-or-later` (FFmpeg DLLs) | `_internal/av/*.pyd`, `_internal/av.libs/avcodec-*.dll`, `avformat-*.dll`, `avutil-*.dll`, `swresample-*.dll`, `swscale-*.dll` | https://github.com/PyAV-Org/PyAV & https://ffmpeg.org |
| `libsndfile` (bundled by `soundfile`) | `LGPL-2.1-or-later` | `_internal/_soundfile_data/libsndfile*.dll` | https://github.com/libsndfile/libsndfile |
| `soxr` (`libsoxr` Python binding) | `LGPL-2.1-or-later` (+ PFFFT BSD-like) | `_internal/soxr/*.pyd` | https://github.com/dofuuz/python-soxr & https://sourceforge.net/p/soxr/ |

---

## 3. Optional Binary-Only GPU Upscaler (Intel XeSS 3) & AMD FidelityFX FSR 3

### Intel® Xe Super Sampling (XeSS) SDK (`resources/engine3d/xess3/`) — Optional

When `resources/engine3d/xess3/` (`libxess.dll`, `libxess_fg.dll`, `libxess_dx11.dll`, `libxell.dll`) is included in the bundle, it is redistributed unmodified in binary form under the **Intel Simplified Software License (Version October 2022)** (`resources/engine3d/xess3/LICENSE` and `native/wubaiji_engine3d/third_party/xess3/E3D-PROVENANCE.json`):

```text
Intel Simplified Software License (Version October 2022)

Intel(R) Xe Super Sampling (XeSS) SDK: Copyright (C) 2025 Intel Corporation

Use and Redistribution. You may use and redistribute the software, which is provided
in binary form only, (the "Software"), without modification, provided the following
conditions are met:
* Redistributions must reproduce the above copyright notice and these terms of use
  in the Software and in the documentation and/or other materials provided with the
  distribution.
* Neither the name of Intel nor the names of its suppliers may be used to endorse or
  promote products derived from this Software without specific prior written permission.
* No reverse engineering, decompilation, or disassembly of the Software is permitted,
  nor any modification or alteration of the Software or its operation at any time,
  including during execution.
```

### AMD FidelityFX SDK (`resources/engine3d/fsr3/`) — Optional

When `resources/engine3d/fsr3/amd_fidelityfx_dx12.dll` (`v1.1.4`) is included, it is distributed under the **MIT License** (`resources/engine3d/fsr3/LICENSE.txt`, Copyright © 2024 Advanced Micro Devices, Inc.).

---

## 4. Permissive OSS Runtime Dependencies (Python, Rust & C++20 DX12 Engine)

### 4.1 Python Runtime Dependencies (BSD / Apache-2.0 / MIT / MPL-2.0 / PSF-2.0)

| Component | License | Role in 雾白纪 ULTRA |
|---|---|---|
| `numpy`, `scipy`, `msgspec`, `zstandard`, `psygnal`, `superqt`, `httpx`, `httpcore`, `uvicorn`, `starlette`, `sse-starlette`, `click`, `idna`, `pycparser`, `python-dotenv`, `soundfile` (wrapper) | `BSD-3-Clause` | Numeric arrays, pure-SciPy MIR, zero-copy schema validation, Zstd frame compression, signals, Qt widgets, HTTP/MCP transport |
| `wgpu`, `rendercanvas`, `Pygments` | `BSD-2-Clause` | TopView ambient WGSL/D3D12 canvas & syntax styling |
| `openai`, `OpenTimelineIO`, `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-semantic-conventions`, `diskcache`, `python-multipart` | `Apache-2.0` | Cloud AI client, editorial timeline interchange, OTel telemetry, disk cache |
| `orjson` | `Apache-2.0 OR MIT` | High-speed JSON serialization |
| `pydantic`, `pydantic-core`, `pydantic-settings`, `platformdirs`, `pluggy`, `pymvr`, `pygdtf`, `coloraide`, `QtPy`, `loguru`, `sentry-sdk`, `ifaddr`, `watchfiles`, `mcp`, `jsonschema`, `anyio`, `attrs`, `cffi`, `urllib3`, `charset-normalizer`, `h11`, `win32-setctime` | `MIT` | Settings/models, platform paths, 6-point Pluggy SPI, MVR/GDTF codecs, OKLab/OKLCH color, logging, crash telemetry, mDNS/Net, MCP server |
| `cryptography` | `Apache-2.0 OR BSD-3-Clause` | TLS/cryptographic primitives |
| `certifi` | `MPL-2.0` | Mozilla CA root certificate bundle |
| `Python` (`3.13`), `typing_extensions`, `pywin32` | `PSF-2.0` | CPython 3.13 runtime & Windows API bindings |

### 4.2 Rust Core (`_wubaiji_core`, `crates/`)

Statically compiled into `_wubaiji_core*.pyd` and verified by `cargo-deny` (`crates/deny.toml` — zero GPL/LGPL/AGPL crates):

- **First-party crates (`MIT`):** `wubaiji_core`, `wubaiji_dmx`, `wubaiji_dx12_ffi`, `wubaiji_expr`, `wubaiji_io`, `wubaiji_timeline`
- **Upstream Rust crates (`MIT` / `Apache-2.0` / `BSD-2-Clause` / `BSD-3-Clause` / `ISC` / `Zlib` / `Unicode-3.0`):** `pyo3` (`MIT OR Apache-2.0`), `serde`, `serde_json`, `rmp-serde`, `rmpv`, `rayon`, `thiserror`, `socket2`, `libloading`, `sha2`, `crc32fast`, `flate2` (`MIT OR Apache-2.0`), `zip` (`MIT`), `zstd` (`MIT`), `zstd-sys` (`MIT OR Apache-2.0`, upstream BSD-3-Clause zstd), `quick-xml` (`MIT`), `base64` (`MIT OR Apache-2.0`), `target-lexicon` (`Apache-2.0 WITH LLVM-exception`), `unicode-ident` (`(MIT OR Apache-2.0) AND Unicode-3.0`).

### 4.3 Native C++20 DX12 Engine (`wubaiji_engine3d.dll`, `native/wubaiji_engine3d/third_party/`)

| Component | Version | License | Evidence File |
|---|---|---|---|
| `cgltf` | `1.15` | `MIT` | `native/wubaiji_engine3d/third_party/cgltf/LICENSE` |
| `Dear ImGui` | `1.93.0` | `MIT` | `native/wubaiji_engine3d/third_party/dear-imgui-1.93.0/LICENSE.txt` |
| `ImGuizmo` | `1.10` | `MIT` | `native/wubaiji_engine3d/third_party/imguizmo-1.10/LICENSE` |
| `ImPlot` | `1.1` | `MIT` | `native/wubaiji_engine3d/third_party/implot-1.1/LICENSE` |
| `FidelityFX SDK` | `1.1.4` | `MIT` | `native/wubaiji_engine3d/third_party/fidelityfx-sdk-1.1.4/LICENSE.txt` |
| `glm` | `1.0.1` | `MIT` | `native/wubaiji_engine3d/third_party/glm/LICENSE.txt` |
| `meshoptimizer` | `1.0` | `MIT` | `native/wubaiji_engine3d/third_party/meshoptimizer-v1.0/LICENSE.md` |
| `Mode2 Shaders` (Painted Valley / Petalwake refs) | `2.0.0` | `MIT` | `native/wubaiji_engine3d/third_party/mode2/NOTICE.md` |
| `nlohmann/json` | `3.11.3` | `MIT` | `native/wubaiji_engine3d/third_party/nlohmann/LICENSE.MIT` |
| `sentry-native` | `0.17.7` | `MIT` | `native/wubaiji_engine3d/third_party/sentry-native/LICENSE` |
| `stb_image` | `2.30` | `MIT OR Unlicense` | `native/wubaiji_engine3d/third_party/stb_image/LICENSE` |
| `Tracy Client` | `0.15.0` | `BSD-3-Clause` | `native/wubaiji_engine3d/third_party/tracy/LICENSE` |
| `ufbx` | `0.23.1` | `MIT` | `native/wubaiji_engine3d/third_party/ufbx-0.23.1/LICENSE` |
| `FlatBuffers` | `03fffb2` | `Apache-2.0` | `native/wubaiji_engine3d/CMakeLists.txt` |
| `BSL-1.0` / `Zlib` | `—` | `BSL-1.0` / `Zlib` | Permitted native & transitive C++/compression components (see `sbom.cyclonedx.json`) |

---

## 5. Fonts, Icons, Audio & Visual Assets

The tables below use source paths. In the combined Windows release, the game loads loose files from `StagePlayer/content/`. The workbench's bundled assets are under `雾白纪ULTRA/_internal/assets/` and its resources are under `雾白纪ULTRA/_internal/resources/`.

| Asset | License | Attribution / Location |
|---|---|---|
| [Chill Round Gothic 3.750, Medium and Bold](https://github.com/Warren2060/ChillRoundGothic/tree/53505f0818983d2fcdda00dc66e051ad13e81ffb) | `SIL Open Font License 1.1` (`OFL-1.1`) | Copyright 2023 The ChillRoundGothic Project Authors. The fonts also credit Adobe (2014–2021, reserved name “Source”) and ChillType (2023, “ChillRounded”). `assets/brand/fonts/ChillRoundGothic-LICENSE.txt` and `StagePlayer/content/fonts/ChillRoundGothic-LICENSE.txt` |
| [Source Han Sans SC Bold 2.005R](https://github.com/adobe-fonts/source-han-sans/releases/tag/2.005R) (workbench) | `SIL Open Font License 1.1` (`OFL-1.1`) | Copyright 2014–2025 Adobe, reserved name “Source”. `assets/brand/fonts/SourceHanSans-LICENSE.txt` |
| [Tabler Icons](https://github.com/tabler/tabler-icons) | `MIT` | Copyright (c) 2020–2026 Paweł Kuna. `resources/icons/tabler/LICENSE` and `StagePlayer/content/icons/LICENSE` for the selected outline SVGs |
| [Kenney Interface Sounds](https://kenney.nl/assets/interface-sounds) (mode click and five edited stage cues) | `CC0-1.0` | Kenney. `assets/ui_mode_audio/Kenney-Interface-Sounds/License.txt` and `assets/ui_mode_audio/Kenney-Interface-Sounds/world/NOTICE.md` |
| Wubaiji Team original stage effects (nine stereo WAV files) | `MIT` | Cue list and synthesis notes in `assets/ui_mode_audio/Wubaiji/NOTICE.md` |
| `Bootstrap Icons` / `Open Doodles` / `Kenney Pattern Pack` / `Poly Haven` / `Met Open Access` | `MIT` / Free Commercial / `CC0-1.0` | `resources/icons/art_assets/LICENSES.md` |
| `game-icons.net` (14 icons by `lorc`, `delapouite`) | `CC-BY-3.0` | Attributed in `resources/icons/art_assets/LICENSES.md` |
| `Hero Patterns` (12 patterns by Steve Schoger) | `CC-BY-4.0` | Attributed in `resources/icons/art_assets/LICENSES.md` |
| `Takram Atmosphere` (`0.19.1`) & `Takram Cloud Shape` | `MIT` / `Zlib` (`postprocessing`) | `resources/engine3d/atmosphere/takram-atmosphere-0.19.1/THIRD-PARTY-NOTICES.txt` |

### 5.1 Stage Music and Sound Effects

Music by Scott Buckley ([www.scottbuckley.com.au](https://www.scottbuckley.com.au/)), released under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/) (`CC-BY-4.0`). The excerpts retain this license. Please keep the credits, source links, license and modification details with redistributed copies.

| Original recording | License | File in `assets/ui_mode_audio/Ambient/` | Source time range | Duration |
|---|---|---|---|---|
| [Hymn To The Dawn](https://www.scottbuckley.com.au/library/hymn-to-the-dawn/) by Scott Buckley | CC BY 4.0 | `hymn.ogg` | 00:04–02:15 | 131 s |
| [Unraveling](https://www.scottbuckley.com.au/library/unraveling/) by Scott Buckley | CC BY 4.0 | `unraveling.ogg` | 00:03–01:57 | 114 s |
| [Sleep](https://www.scottbuckley.com.au/library/sleep/) by Scott Buckley | CC BY 4.0 | `sleep.ogg` | 00:04–02:27 | 143 s |

The Wubaiji Team trimmed the original MP3 recordings to the intervals above, resampled them to 48 kHz stereo, adjusted gain, applied a 2-second fade-in and a 6-second fade-out, and encoded the excerpts as Ogg Vorbis. `StagePlayer/content/Ambient/NOTICE.md` and `assets/ui_mode_audio/Ambient/NOTICE.md` carry the individual credits, gain adjustments and file hashes. See [Scott Buckley's guidance](https://www.scottbuckley.com.au/library/using-this-music/) for crediting recordings and videos. The five MIT-licensed DMXT examples omit audio. User-supplied and locally generated music is outside these credits.

The workbench also includes the Kenney click in two encodings and five edited cues. Keep `Kenney-Interface-Sounds/License.txt`, `Kenney-Interface-Sounds/NOTICE.md`, `Kenney-Interface-Sounds/world/NOTICE.md` and the separate `Wubaiji/NOTICE.md` for the nine project-synthesized effects under `assets/ui_mode_audio/`.

### 5.2 Stage Terrain Textures

[Poly Haven](https://polyhaven.com/license) publishes these surface maps and the HDR panoramas below under [CC0-1.0](https://creativecommons.org/publicdomain/zero/1.0/). Each listed world embeds three 1024 × 1024 JPEGs from `tools/asset_pipeline/terrain/`. This dedication applies to the listed scans and panoramas only. Other embedded textures include project-generated surface finishes, bark and foliage.

* The diffuse map (`_diff_1k.jpg`) is white-balanced and lightened so that the vertex colours still set the rock palette.
* The OpenGL tangent-space normal map (`_nor_gl_1k.jpg`) is unchanged.
* The ARM map (`_arm_1k.jpg`) was recompressed at the original resolution. Red stores ambient occlusion, green stores roughness and blue stores metalness.

The workbench SBOM records the nine distinct terrain JPEGs. The source file `tools/asset_pipeline/terrain/NOTICE.md` lists the original download checksums. Aurora, Tide, Ember, Cloud and Forest also have workbench versions under `assets/worlds/`. The game uses all seven files from `assets/stage/worlds/`.

| Texture set | Photography | Processing | Files in `StagePlayer/content/worlds/` |
|---|---|---|---|
| [Rock Face](https://polyhaven.com/a/rock_face) | Greg Zaal | Dario Barresi | `aurora.glb` |
| [Rock Face 03](https://polyhaven.com/a/rock_face_03) | Dario Barresi | Rico Cilliers | `tide.glb`, `ember.glb`, `aether.glb`, `quay.glb` |
| [Cliff Side](https://polyhaven.com/a/cliff_side) | Dario Barresi and James Ray Cock | Jenelle van Heerden | `cloud.glb`, `forest.glb` |

### 5.3 Stage Panoramas and Models

| Poly Haven panorama (CC0 1.0) | Creators | Radiance file in `StagePlayer/content/skies/` |
|---|---|---|
| [Kloppenheim 06 Pure Sky](https://polyhaven.com/a/kloppenheim_06_puresky) | Greg Zaal, Jarod Guest | `kloppenheim_06_puresky.hdr` |
| [Kloofendal 48d Partly Cloudy Pure Sky](https://polyhaven.com/a/kloofendal_48d_partly_cloudy_puresky) | Greg Zaal, Jarod Guest | `kloofendal_48d_partly_cloudy_puresky.hdr` |
| [Qwantani Dusk 2 Pure Sky](https://polyhaven.com/a/qwantani_dusk_2_puresky) | Greg Zaal, Jarod Guest | `qwantani_dusk_2_puresky.hdr` |
| [Rogland Clear Night](https://polyhaven.com/a/rogland_clear_night) | Greg Zaal | `rogland_clear_night.hdr` |

The Wubaiji Team built the scene geometry, construction pieces, orbital previews and procedural materials. The Blender authoring environment is external to the runtime. Public product dimensions and patent figures informed some equipment illustrations. See `StagePlayer/content/NOTICE.md` for the publications. No rights in manufacturers' designs, marks, source drawings or reference footage are granted by these credits.

**Device reference scope.** The display meshes for `jet_dual_rig`, `jet_duckbill`, `jet_phoenix`, `jet_vario_rig`, `jet_air_rig`, `jet_film`, `jet_hollow` and `jet_reversible` derive from project reference assemblies. The source catalogues carry local-use flags. Their metadata does not establish a separate public redistribution grant for these eight assemblies or their derivatives. Confirm the applicable rights before redistributing them. These reference models are outside the Poly Haven dedication.

### 5.4 Windows Stage Player

[Godot Engine 4.8.stable](https://godotengine.org/license/) is distributed under MIT. Copyright (c) 2014–present Godot Engine contributors and (c) 2007–2014 Juan Linietsky, Ariel Manzur. Keep `StagePlayer/GODOT-LICENSE.txt` and `StagePlayer/GODOT-COPYRIGHT.txt` beside the executable. They contain the [engine license](https://github.com/godotengine/godot/blob/4.8-stable/LICENSE.txt) and [third-party notices](https://github.com/godotengine/godot/blob/4.8-stable/COPYRIGHT.txt) for this release. Fonts, icons, audio and scene assets retain the terms above.

---

## 6. Packaging & Installer Tooling

- **PyInstaller** (`GPL-2.0-or-later WITH Bootloader-exception`): Bootloader exception expressly permits bundling non-GPL applications without affecting application licensing.
- **Velopack** (`MIT`): Windows installer (`Setup.exe`), portable archive (`Portable.zip`), and delta updater (`vpk`).

---

## 7. Third-Party Format Interoperability & Trademark Notice

Wubaiji ULTRA (`wubaiji`) is an independent open-source project and is **not** affiliated with, endorsed by, or sponsored by Syncronorm GmbH, Pangolin Laser Systems, DroneForge, or any third-party vendor. `Depence` is a trademark of Syncronorm GmbH. All product names, trademarks, and file extensions (`.depence`, `.dfix`, `.ddsf`, `BEYOND` / `SNTC`) belong to their respective owners and are used solely to identify interoperability targets.

- **Clean-Room Unencrypted Interoperability Only:** Built-in codecs for `.ddsf` (drone show JSON trajectories), `.depence` (import-only unencrypted ZIP/XML show & stage interchange), `.dfix` (unencrypted fixture definitions), CSV patch tables, and `BEYOND SNTC` (UDP 8405) are implemented independently for unencrypted, user-accessible data interchange.
- **Zero Encryption Circumvention & Zero Proprietary Asset Extraction:** Wubaiji ULTRA does **not** bundle, decrypt, circumvent, or extract proprietary third-party encrypted archives (`.depence` / `.dfix`) or proprietary binary 3D model/texture containers (`Content/Geometry.dat` / `resource.depack`). Encrypted third-party archives are cleanly refused; users should export open-standard **MVR 1.6 (`.mvr`)**, **GDTF 1.2 (`.gdtf`)**, **glTF 2.0 / GLB**, **FBX**, or unencrypted plain XML instead.
- **Zero Bundled Proprietary Assets or Keys:** This repository contains **zero** third-party commercial showfiles, **zero** copied vendor documentation or icons, **zero** copied vendor specifications, and **zero** decryption keys. All icons in `resources/icons/tabler/` are MIT-licensed Tabler Icons (`resources/icons/tabler/LICENSE`). Licenses for `resources/icons/art_assets/` are recorded in `resources/icons/art_assets/LICENSES.md`. See section 5.3 for the scope of the equipment reference meshes.
- **User Responsibility:** Users are solely responsible for ensuring they hold valid licenses, rights, and permissions for any third-party showfiles, media, or assets they import or convert.
