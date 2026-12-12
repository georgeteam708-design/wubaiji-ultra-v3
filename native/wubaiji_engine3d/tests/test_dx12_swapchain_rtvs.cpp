#include "render/ocean_refraction.hpp"
#include "rhi/dx12_swapchain.hpp"

#include <cstdio>
#include <stdexcept>

using namespace e3d::dx12;

namespace {

// A real DXGI flip chain on WARP. The test window is never shown or activated.
struct HiddenWindow {
    HWND hwnd = CreateWindowExW(WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, L"STATIC", L"", WS_POPUP,
                                0, 0, 320, 180, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
    ~HiddenWindow() { if (hwnd) DestroyWindow(hwnd); }
};

void check(bool success, const char* operation, const std::string& error = {}) {
    if (!success) throw std::runtime_error(std::string(operation) + ": " + error);
}

} // namespace

int main() {
    try {
        HiddenWindow window;
        check(window.hwnd != nullptr, "Create hidden HWND");
        Dx12Device dev;
        std::string error;
        check(dev.initialize(true, false, error), "Initialize WARP", error);
        Dx12SwapChain chain;
        check(chain.initialize(dev, window.hwnd, 320, 180, false, error), "Create swap chain", error);
        check(!chain.is_headless(), "Expected DXGI back buffers");
        WaterCaptureTargets water;
        check(water.resize(dev, 160, 90), "Create water captures");
        const auto used = dev.rtv_heap().used();
        const auto reflection = water.reflection.rtv.cpu.ptr;
        for (uint32_t i = 0; i < 4; ++i) {
            const uint32_t width = i % 2 ? 320 : 384;
            check(chain.resize(dev, width, 180, false, error), "Resize swap chain", error);
            check(water.resize(dev, width / 2, 90), "Resize water captures");
            check(water.reflection.rtv.cpu.ptr == reflection, "Reflection RTV moved");
            check(dev.rtv_heap().used() == used, "Resize leaked an RTV");
        }
        // Exercise native restoration after proxy removal without requiring a vendor SDK.
        for (uint32_t i = 0; i < dev.rtv_heap().capacity() / kFrameCount + 1; ++i) {
            chain.detach_raw().Reset();
            check(chain.restore_native(dev, error), "Restore native preview", error);
            check(chain.current_resource() && chain.current_rtv().cpu.ptr, "Missing back buffer");
            check(chain.current_rtv().cpu.ptr != reflection, "Back buffer aliases a water capture");
        }
        check(dev.rtv_heap().used() == used, "Preview restoration leaked RTVs");
        // HDR10 is deliberately unavailable on this SDR-only chain. Reopening the
        // native format must keep the original slots even after a failed attempt.
        check(!chain.restore_native(dev, error, true), "Unexpected HDR10 activation");
        error.clear();
        check(chain.restore_native(dev, error), "Recover SDR preview", error);
        check(dev.rtv_heap().used() == used, "HDR fallback leaked RTVs");
        chain.shutdown();
        check(!chain.raw() && !chain.current_resource() && !chain.current_rtv().cpu.ptr, "Stale shutdown state");
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "%s\n", e.what());
        return 1;
    }
}
