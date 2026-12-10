# Wubaiji ULTRA DirectX 12 3D Engine (`wubaiji_engine3d`)

Clean C++20 DirectX 12 real-time viewport & deterministic offline 3D video renderer for 雾白纪 ULTRA v3.

## Architectural Changes (Route B De-Shim)
1. **Zero Legacy OpenGL 3.3 `engine3d.dll` Dependency**:
   - The 54k-LOC legacy GL renderer (`native/engine3d/`) is permanently eliminated.
   - All residual CPU-only metadata/validation/admission responsibilities (`environment_art`, `workspace`, `water_source_policy`, `simulation_settings`, `curve_layout`, `device_placement`, native defaults, and `verified_visual_registry.json` device-library catalog) are consolidated into `src/scene/cpu_admission.{hpp,cpp}` and exposed as stateless pure-CPU queries (`wubaiji_dx12_query_fb(NULL, ...)`).
   - `show_package.{hpp,cpp}` and vetted MIT/BSD third-party headers (`glm`, `nlohmann`, `cgltf`, `stb_image`, `sentry-native`, `tracy`) are self-contained inside `native/wubaiji_engine3d/`.
2. **Zero `window.lite.*` JS-String / `QWebChannel` Impersonation**:
   - Exports exclusively the ABI v3 contract in `native/include/wubaiji_abi.h` (`wubaiji_dx12_*`, `wubaiji_diag_*`, `wubaiji_tracy_*`).
   - Structured commands, synchronous queries, and batched outgoing events use the unified verified FlatBuffers wire schema `native/schemas/engine3d.fbs` (`wubaiji.engine3d.wire`, file identifier `"WB3D"`).
   - 60–120 Hz DMX universes (`wubaiji_dx12_push_dmx_universes`) and spatial pose overrides (`wubaiji_dx12_push_spatial_poses`) travel zero-copy via `#[repr(C)]`-verified C structs.
3. **100% Visual & Feature Parity**:
   - All 3 visual modes: Mode 0 Fantasy AAA, Mode 1 Stylized 2D Graphic, Mode 2 Anime/Genshin (`petalwake` + `painted-valley` + optional Soft Kuwahara).
   - Native 120 Hz Dear ImGui + ImPlot + ImGuizmo HUD (standard axes + ViewCube).
   - All 5 display types: FBX/GLB models (`ufbx` / `cgltf`), DDSF drones, read-only visual fireworks, BEYOND laser preview, GPU video/waterscreen (water reflection off by default), plus virtual fill lights.
   - Deterministic offline video export (`wubaiji_dx12_render_offline_frame`: 720p–4K, 24–120 fps, SDR Rec.709 & HDR10 PQ, XeSS-FG frozen).
   - Optional dynamic Intel XeSS 3.0.2 (`resources/engine3d/xess3/`) & AMD FSR 3.1 (`resources/engine3d/fsr3/`) loading, plus DX12 WARP software fallback (`WUBAIJI_CREATE_PREFER_WARP`).
   - Lossless compressed & content-addressed whole-rig mesh loader (`"bin_ref"` + `.bin.zlib` via MIT `stb_image` zlib decoder, 100% bit-exact float32 & `model_lod_sidecars` SHA-256 parity).
   - Relocated Takram atmosphere/cloud LUTs loaded from `resources/engine3d/atmosphere/` (with legacy fallback).
   - Offline `sentry-native` crash reporting / Win32 minidump + optional loopback-only `tracy` hooks.

## Build & Test (Standard MSVC + Ninja + CMake)

Zero hardcoded machine paths. Run from a Visual Studio x64 Developer shell (or discover via `vswhere.exe`):

```powershell
cmake -S native/wubaiji_engine3d -B build/wubaiji_engine3d/windows-x64-relwithdebinfo -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DBUILD_TESTING=ON
cmake --build build/wubaiji_engine3d/windows-x64-relwithdebinfo --parallel
ctest --test-dir build/wubaiji_engine3d/windows-x64-relwithdebinfo --output-on-failure
```

### Third-Party License Compliance (Zero GPL)
- `dear-imgui-1.93.0`, `implot-1.1`, `imguizmo-1.10`, `ufbx-0.23.1`, `meshoptimizer-v1.0`, `fidelityfx-sdk-1.1.4`, `glm`, `nlohmann`, `cgltf`, `stb_image`, `sentry-native`, `mode2` notices: **MIT**
- `tracy`: **BSD-3-Clause**
- `flatbuffers` (FetchContent pinned `03fffb25e2d777462b719cb4964249c30b19d58f`): **Apache-2.0**
- `xess3` SDK headers (`inc/` only; optional runtime DLLs live in `resources/engine3d/xess3/`): **Intel Simplified Software License**
