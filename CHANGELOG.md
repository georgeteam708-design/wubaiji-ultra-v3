# Changelog

All notable changes to **雾白纪 ULTRA (`wubaiji`)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.0.0] - 2026-12-10

### Added
- **5-Layer Modular Architecture (`src/wubaiji/`):** Acyclic DAG (`ui` -> `plugins | infrastructure` -> `application` -> `ports` -> `domain`) verified by `import-linter`, `pyright`, and `mypy --strict`, with 6-point Pluggy SPI (`WubaijiHookSpec`) and headless `ScenarioHarness`.
- **Rust PyO3 Real-Time Core (`crates/wubaiji_core`):** 15-layer DMX mixer (`BASE`/`SHAPE`/`CLIP`), 6-state `SafetyInterlock`, Grand Master, Art-Net 4 / sACN E1.31 / BEYOND SNTC UDP 8405 wire codecs, Win32 high-resolution timer pacing, monotonic cubic Bezier evaluator, batch timeline baking, structural-sharing `PersistentUndoStore`, Zstd/Zlib frame blobs, and bounded AST expression VM.
- **Native C++20 DirectX 12 Engine (`native/wubaiji_engine3d`):** C ABI v3 (`wubaiji_abi.h`), FlatBuffers `"WB3D"` wire schema (`engine3d.fbs`), and NNG named-pipe IPC (`wubaiji_ipc`), supporting realistic / 2D / stylized NPR render modes, Dear ImGui/ImGuizmo viewport controls, deterministic 4K offline export, AMD FSR 3.1 (MIT), DX12 WARP fallback, and optional local Intel XeSS 3 SDK integration.
- **Desktop Workbench (`PySide6` + `PySide6-QtAds`):** Warm-Ivory design token system (`tokens.py` + `stylesheet.py`), 5 classic workspaces plus Minimal Studio mode, 20 isolated workspace panels, `wgpu` 2D TopView canvas, and 8-sector radial timeline wheel.
- **Format Codecs & Extensions:** Headless import/export for `.dmxt`, `.depence` (import-only), `.dfix`, MVR 1.6, GDTF 1.2, OpenTimelineIO, `.qfpyro.json`, `.ddsf`, and CSV patch tables, plus 1,060 built-in effect presets, 427 matrix slide presets, 51 pixel modes, and in-process FastMCP tooling.
- **Developer Tooling & Packaging:** Environment diagnostics (`tools.debug.diag_doctor`), single-panel sandbox (`tools.debug.panel_sandbox`), module scaffolder (`tools.scaffold`), automated quality & visual checks (`tools.quality.check_commercial_gates`), PyInstaller `--onedir --plain` spec, CycloneDX SBOM generation, and Windows CI workflows.

### Licensing
- First-party source code released under the MIT License with LGPL-3.0 / LGPL-2.1 dynamic library compliance (`PySide6`, `PySide6-QtAds`, `PyAV`, `libsndfile`, `soxr`) and zero GPL/AGPL dependencies.
