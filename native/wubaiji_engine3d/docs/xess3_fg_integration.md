# Intel XeSS 3.0.2 SDK (XeSS-SR + XeSS-FG / MFG 2x/3x/4x + XeLL) & B390 Integration Guide

Target platform: **Lenovo XiaoXin Pro 16 GT (Intel Core Ultra 9 + Arc B390 iGPU, Panther Lake / Xe3 Architecture, 2880×1800 120Hz OLED, Shared LPDDR5X Cache-Coherent UMA)**.

All files delivered by `@xess3-fg-sdk` are self-contained and conflict-free:
- `native/engine3d_dx12/third_party/xess3/inc/` (`xess/`, `xess_fg/`, `xell/` official v3.0.2 headers)
- `native/engine3d_dx12/third_party/xess3/bin/` (`libxess.dll`, `libxess_fg.dll`, `libxell.dll`, `libxess_dx11.dll`)
- `native/engine3d_dx12/third_party/xess3/LICENSE` & `E3D-PROVENANCE.json`
- `resources/engine3d/xess3/` (`libxess.dll`, `libxess_fg.dll`, `libxell.dll`, `libxess_dx11.dll`)
- `native/engine3d_dx12/src/rhi/xess_fg_pipeline.hpp` & `src/rhi/xess_fg_pipeline.cpp`
- `native/engine3d_dx12/tests/test_xess3_fg_abi.cpp`
- `src/ui/engine3d_b390_controls.py` & `tests/test_engine3d_b390_controls.py`

---

## 1. `native/engine3d_dx12/CMakeLists.txt` Hook Points

1. Add `src/rhi/xess_fg_pipeline.cpp` to `engine3d_dx12_core`:
   ```cmake
   add_library(engine3d_dx12_core STATIC
       ...
       src/rhi/upscaler_xess.cpp
       src/rhi/xess_fg_pipeline.cpp
       ...
   )
   ```
2. Add `${CMAKE_CURRENT_SOURCE_DIR}/third_party/xess3/inc` to `target_include_directories(engine3d_dx12_core ...)`:
   ```cmake
   target_include_directories(engine3d_dx12_core
       PUBLIC
           ${CMAKE_CURRENT_SOURCE_DIR}/include
           ${CMAKE_CURRENT_SOURCE_DIR}/src
       SYSTEM PUBLIC
           ${CMAKE_CURRENT_SOURCE_DIR}/third_party/xess3/inc
           ${E3D_LEGACY_THIRD_PARTY}/nlohmann/include
           ...
   )
   ```
3. Under `if(BUILD_TESTING)`, register `test_xess3_fg_abi`:
   ```cmake
   add_executable(test_xess3_fg_abi tests/test_xess3_fg_abi.cpp)
   target_link_libraries(test_xess3_fg_abi PRIVATE engine3d_dx12_core)
   if(MSVC)
       target_compile_options(test_xess3_fg_abi PRIVATE /W4 /utf-8)
   endif()
   add_test(NAME xess3_fg_abi COMMAND test_xess3_fg_abi)
   ```

---

## 2. `native/engine3d_dx12/src/rhi/upscaler_xess.cpp` Official Header Flag Alignment Note

In official Intel XeSS `v3.0.2` (`third_party/xess3/inc/xess/xess.h`), `xess_init_flags_t` bit values are:
- `XESS_INIT_FLAG_HIGH_RES_MV = 1 << 0`
- `XESS_INIT_FLAG_INVERTED_DEPTH = 1 << 1`
- `XESS_INIT_FLAG_EXPOSURE_SCALE_TEXTURE = 1 << 2`
- `XESS_INIT_FLAG_RESPONSIVE_PIXEL_MASK = 1 << 3`
- `XESS_INIT_FLAG_USE_NDC_VELOCITY = 1 << 4`
- `XESS_INIT_FLAG_EXTERNAL_DESCRIPTOR_HEAP = 1 << 5`
- `XESS_INIT_FLAG_LDR_INPUT_COLOR = 1 << 6`
- `XESS_INIT_FLAG_JITTERED_MV = 1 << 7`
- `XESS_INIT_FLAG_ENABLE_AUTOEXPOSURE = 1 << 8`

And `xess_d3d12_execute_params_t` (`third_party/xess3/inc/xess/xess_d3d12.h`) has separate `uint32_t inputWidth; uint32_t inputHeight;` followed by `inputColorBase`..`outputColorBase`, `ID3D12DescriptorHeap* pDescriptorHeap`, `uint32_t descriptorHeapOffset`.
Replace the local anonymous struct mirror in `upscaler_xess.cpp` with `#include "xess/xess_d3d12.h"` so `upscaler_xess.cpp` and `xess_fg_pipeline.hpp` share the exact official Intel v3.0.2 header definitions.

---

## 3. `native/engine3d_dx12/src/rhi/dx12_swapchain.*` Hook Points

To enable XeSS-FG / MFG proxy swapchain wrapping when on a windowed HWND:
1. Add optional method to `Dx12SwapChain`:
   ```cpp
   bool adopt_proxy_swapchain(Dx12Device& dev, ComPtr<IDXGISwapChain4> proxy, std::string& out_error) {
       if (!proxy) return false;
       for (auto& b : buffers_) b.Reset();
       swapchain_ = std::move(proxy);
       return create_backbuffer_views(dev, out_error);
   }
   ```
2. During `Dx12Renderer::initialize` (or when the user first enables XeSS-FG mode from `Off`), call:
   ```cpp
   ComPtr<IDXGISwapChain4> sc = swapchain_.raw();
   if (sc && frame_gen_.init_proxy_swapchain_from_existing(dev_, sc, err)) {
       swapchain_.adopt_proxy_swapchain(dev_, sc, err);
   }
   ```
   (And on resize, if `frame_gen_.is_fg_active()`, call `frame_gen_.resize_proxy_swapchain(...)`.)

---

## 4. `native/engine3d_dx12/src/render/dx12_renderer.*` Hook Points (Zero-Overhead Pass-Through!)

1. In `dx12_renderer.hpp`, `#include "rhi/xess_fg_pipeline.hpp"` and add member:
   ```cpp
   B390FrameGenSuite frame_gen_;
   ```
   With accessors:
   ```cpp
   B390FrameGenSuite& frame_gen() { return frame_gen_; }
   const B390FrameGenSuite& frame_gen() const { return frame_gen_; }
   ```
2. In `Dx12Renderer::initialize(...)`:
   ```cpp
   std::string fg_err;
   frame_gen_.initialize(&dev_, xess_dll_dir, fg_err);
   ```
3. In `Dx12Renderer::shutdown()`:
   ```cpp
   frame_gen_.shutdown();
   ```
4. In `Dx12Renderer::render_frame(const FrameRenderInput& in, bool present_to_screen, std::string& out_error)`:
   ```cpp
   const bool is_cad = (in.cad && in.cad->is_cad_mode());
   const bool is_offline = !present_to_screen;
   frame_gen_.evaluate_frame_policy(last_frame_ms_, is_cad, is_offline);
   const uint32_t present_id = frame_gen_.next_present_id();

   /* When FG=Off and XeLL=Off, is_fast_passthrough() is true -> 0 extra calls, 0 allocations, 0 overhead! */
   if (!frame_gen_.is_fast_passthrough()) {
       frame_gen_.begin_simulation(present_id);
       frame_gen_.end_simulation(present_id);
       frame_gen_.begin_render_submit(present_id);
   }
   ```
   Before closing the command list (after Pass 10 tone-mapping and before Pass 11 2D/3D overlay, or with HUD-less color from `final_hdr_src`):
   ```cpp
   if (frame_gen_.is_fg_active()) {
       FrameGenResourceInputs fg_res{};
       fg_res.hudless_color = final_hdr_src->resource.Get();
       fg_res.hudless_color_state = final_hdr_src->state;
       fg_res.hudless_width = final_hdr_src->width;
       fg_res.hudless_height = final_hdr_src->height;

       fg_res.motion_vectors = motion_vectors_.resource.Get();
       fg_res.motion_vectors_state = motion_vectors_.state;
       fg_res.mv_width = motion_vectors_.width;
       fg_res.mv_height = motion_vectors_.height;

       fg_res.depth = scene_depth_.resource.Get();
       fg_res.depth_state = scene_depth_.state;
       fg_res.depth_width = scene_depth_.width;
       fg_res.depth_height = scene_depth_.height;

       fg_res.reactive_mask = reactive_mask_.resource.Get();
       fg_res.reactive_mask_state = reactive_mask_.state;
       fg_res.reactive_width = reactive_mask_.width;
       fg_res.reactive_height = reactive_mask_.height;

       frame_gen_.tag_frame_resources(cmd, present_id, fg_res);

       FrameGenConstantInputs fg_const{};
       fg_const.view_matrix = view;
       fg_const.projection_matrix = proj;
       fg_const.jitter_offset_x = jitter_px.x;
       fg_const.jitter_offset_y = jitter_px.y;
       fg_const.motion_vector_scale_x = 1.0f;
       fg_const.motion_vector_scale_y = 1.0f;
       fg_const.camera_near = in.camera->near_plane;
       fg_const.camera_far = in.camera->effective_far();
       fg_const.frame_render_time_ms = std::max(0.5f, last_frame_ms_);
       fg_const.reset_history = !has_prev_vp_;
       frame_gen_.tag_frame_constants(present_id, fg_const);
       frame_gen_.prepare_present(present_id);
   }
   ```
   Around `ExecuteCommandLists` and `swapchain_.present(use_vsync)`:
   ```cpp
   ID3D12CommandList* lists[] = {cmd};
   dev_.queue()->ExecuteCommandLists(1, lists);
   if (!frame_gen_.is_fast_passthrough()) {
       frame_gen_.end_render_submit(present_id);
   }
   if (present_to_screen) {
       if (!frame_gen_.is_fast_passthrough()) frame_gen_.begin_present(present_id);
       const bool use_vsync = in.quality->limit_fps <= 60;
       swapchain_.present(use_vsync);
       if (!frame_gen_.is_fast_passthrough()) frame_gen_.end_present(present_id);
   }
   ```

---

## 5. `native/engine3d_dx12/src/api/engine_session.cpp` Hook Points

1. In `EngineSession::process_command_locked(const std::string& method, const nlohmann::json& arg)`:
   ```cpp
   if (method == "setB390Config") {
       std::string err;
       renderer_.frame_gen().apply_config_json(arg, err);
       if (arg.contains("upscale_mode") && arg["upscale_mode"].is_string()) {
           renderer_.upscaler().set_mode( renderer_.frame_gen().config().upscale_mode );
       }
       if (arg.contains("rcas_sharpness") && arg["rcas_sharpness"].is_number()) {
           renderer_.upscaler().set_sharpness( renderer_.frame_gen().config().rcas_sharpness );
       }
       return;
   }
   ```
2. In `EngineSession::build_inspect_json_locked()` and `build_capabilities_json_locked()`:
   ```cpp
   j["b390_framegen"] = renderer_.frame_gen().to_json();
   ```
3. In `EngineSession::on_pointer` / `on_wheel` / `on_key`:
   ```cpp
   renderer_.frame_gen().on_input_sample(renderer_.frame_gen().current_present_id());
   ```

---

## 6. `src/ui/engine3d_workspace_shell.py` Hook Point

In `arrange_workspace(window)` (right after `install_cad_view_controls(window, window.workspace_header)`):
```python
from .engine3d_b390_controls import install_b390_toolbar_action

install_b390_toolbar_action(window, window.workspace_header)
```
