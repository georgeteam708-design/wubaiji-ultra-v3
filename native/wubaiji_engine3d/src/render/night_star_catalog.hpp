#pragma once

#include "rhi/dx12_memory.hpp"

#include <string>

namespace e3d::dx12 {

struct NightStarCatalog {
    void initialize(Dx12Device& device, const std::string& application_root);
    void reset() { *this = {}; }
    uint32_t count() const { return count_; }
    D3D12_GPU_VIRTUAL_ADDRESS address() const { return gpu_ ? gpu_->GetGPUVirtualAddress() : 0; }

private:
    ComPtr<ID3D12Resource> gpu_;
    uint32_t count_ = 0;
};

} // namespace e3d::dx12
