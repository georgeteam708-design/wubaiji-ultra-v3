#include "render/capture_export.hpp"
#include "rhi/dx12_memory.hpp"
#include "rhi/fsr3_frame_generation.hpp"

#include <cmath>
#include <cstdio>
#include <stdexcept>
#include <string_view>
#include <vector>

using namespace e3d::dx12;

namespace {

constexpr uint32_t kWidth = 320;
constexpr uint32_t kHeight = 192;
constexpr uint32_t kMovement = 12;
constexpr DXGI_FORMAT kFormat = DXGI_FORMAT_R8G8B8A8_UNORM;

void check(bool success, std::string_view operation, const std::string& error = {}) {
    if (!success) throw std::runtime_error(std::string(operation) + ": " + error);
}

} // namespace

int main() {
    try {
        Dx12Device dev;
        Fsr3FrameGeneration fg;
        std::string error;
        check(dev.initialize(true, false, error), "Initialize WARP", error);
        check(fg.load(L"resources/engine3d/fsr3/amd_fidelityfx_dx12.dll", error), "Load AMD SDK", error);
        check(fg.initialize(dev.device(), {kWidth, kHeight, kWidth, kHeight, kFormat}, error),
              "Create AMD SDK context", error);

        RenderTarget2D color, motion, depth, output;
        check(create_render_target_2d(dev, kWidth, kHeight, kFormat, false, color), "Create color");
        check(create_render_target_2d(dev, kWidth, kHeight, kFormat, true, output), "Create interpolation output");
        check(create_render_target_2d(dev, kWidth, kHeight, DXGI_FORMAT_R16G16_FLOAT, false, motion), "Create motion");
        check(create_depth_target_2d(dev, kWidth, kHeight, depth), "Create depth");

        std::vector<uint8_t> bytes;
        for (uint64_t index = 0; index < 4; ++index) {
            const LONG left = 96 + static_cast<LONG>(kMovement * index);
            constexpr LONG object_width = 45, top = 76, bottom = 115;
            const D3D12_RECT object{left, top, left + object_width, bottom};
            const float background[]{0.08f, 0.18f, 0.13f, 1.0f};
            const float foreground[]{1.00f, 0.15f, 0.10f, 1.0f};
            const float stationary[4]{};
            const float movement[]{index ? static_cast<float>(kMovement) / kWidth : 0.0f, 0.0f, 0.0f, 0.0f};
            bool dispatched = false, generated = false;
            check(dev.execute_immediate([&](ID3D12GraphicsCommandList* list) {
                transition_resource(list, color.resource.Get(), color.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
                transition_resource(list, depth.resource.Get(), depth.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
                transition_resource(list, motion.resource.Get(), motion.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
                transition_resource(list, output.resource.Get(), output.state, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
                list->ClearRenderTargetView(color.rtv.cpu, background, 0, nullptr);
                list->ClearRenderTargetView(color.rtv.cpu, foreground, 1, &object);
                list->ClearDepthStencilView(depth.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 0.99f, 0, 0, nullptr);
                list->ClearDepthStencilView(depth.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 0.70f, 0, 1, &object);
                list->ClearRenderTargetView(motion.rtv.cpu, stationary, 0, nullptr);
                list->ClearRenderTargetView(motion.rtv.cpu, movement, 1, &object);
                transition_resource(list, color.resource.Get(), color.state, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
                transition_resource(list, depth.resource.Get(), depth.state, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
                transition_resource(list, motion.resource.Get(), motion.state, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);

                Fsr3FrameGenerationFrame frame{};
                frame.color = {color.resource.Get(), color.state};
                frame.depth = {depth.resource.Get(), depth.state};
                frame.motion = {motion.resource.Get(), motion.state};
                frame.output = {output.resource.Get(), output.state};
                frame.render_width = kWidth;
                frame.render_height = kHeight;
                frame.frame_id = index + 1;
                frame.reset = index == 3;
                dispatched = fg.dispatch_offscreen(list, frame, generated, error);
            }), "Execute direct queue");
            check(dispatched, "Dispatch AMD SDK", error);
            check(generated == (index == 1 || index == 2), "Honor first-frame and camera-cut resets");
            check(readback_texture_2d(dev, output.resource.Get(), output.state,
                                      kWidth, kHeight, kFormat, bytes), "Read SDK output");
            double sum = 0.0;
            uint32_t count = 0;
            for (uint32_t y = 0; y < kHeight; ++y) {
                for (uint32_t x = 0; x < kWidth; ++x) {
                    if (bytes[(static_cast<size_t>(y) * kWidth + x) * 4] < 192) continue;
                    sum += x;
                    ++count;
                }
            }
            constexpr double area = (bottom - top) * object_width;
            check(count >= area * 0.85 && count <= area * 1.15, "Preserve moving object area");
            const double current = left + (object_width - 1) * 0.5;
            const double expected = current - (generated ? kMovement * 0.5 : 0.0);
            check(std::abs(sum / count - expected) < 2.0, "Produce the actual midpoint geometry");
        }
        dev.wait_idle();
        return 0;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "FSR3 offscreen regression failed: %s\n", error.what());
        return 1;
    }
}
