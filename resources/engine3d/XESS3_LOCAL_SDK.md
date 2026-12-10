# Optional Local Intel® XeSS 3.0.2 SDK Setup

The open-source Git repository of **雾白纪 ULTRA (`wubaiji` v3)** intentionally excludes closed-source Intel® XeSS 3 binaries and proprietary SDK headers under `.gitignore`:

- `resources/engine3d/xess3/`
- `native/wubaiji_engine3d/third_party/xess3/`

Out of the box, a fresh open-source clone builds and runs cleanly on **DirectX 12 + AMD FidelityFX FSR 3.1 (`resources/engine3d/fsr3/`, MIT)** + built-in DX12 HLSL FSR 1.0 upscaling without any proprietary binary blobs.

---

## Enabling Intel XeSS 3.0.2 Locally (Official / Local Builds)

To enable **Intel XeSS-SR + XeSS-FG / MFG + XeLL** by default in local runs, CMake builds, and PyInstaller `--onedir` official releases:

1. Obtain the official **Intel® XeSS SDK v3.0.2** (licensed under the *Intel Simplified Software License (Version October 2022)*).
2. Place the runtime DLLs in:
   ```text
   resources/engine3d/xess3/
   ├── libxess.dll
   ├── libxess_fg.dll
   ├── libxess_dx11.dll
   ├── libxell.dll
   └── LICENSE
   ```
3. Place the SDK headers, binaries, and license notice in:
   ```text
   native/wubaiji_engine3d/third_party/xess3/
   ├── inc/
   │   ├── xess/
   │   ├── xess_fg/
   │   └── xell/
   ├── bin/
   │   └── (SDK DLLs)
   └── LICENSE
   ```
4. Re-configure and rebuild `wubaiji_engine3d`:
   ```powershell
   cmake --preset windows-x64-relwithdebinfo
   cmake --build --preset windows-x64-relwithdebinfo --parallel
   ```
   When `native/wubaiji_engine3d/third_party/xess3/inc/` is detected, CMake automatically defines `WUBAIJI_HAS_XESS3_SDK=1`, enables XeSS 3.0.2 support, and registers `test_xess3_fg_abi`.

---

## Release Packaging Control

- Default local release build (bundles `resources/engine3d/xess3/` if present on disk):
  ```powershell
  .venv\Scripts\python.exe -m tools.release.build_release
  ```
- Slim OSS release build (excludes `xess3/` even if present locally):
  ```powershell
  .venv\Scripts\python.exe -m tools.release.build_release --without-xess3
  ```
