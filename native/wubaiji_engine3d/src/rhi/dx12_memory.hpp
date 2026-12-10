#pragma once

#include "rhi/dx12_device.hpp"

#include <cstdint>
#include <vector>

namespace e3d::dx12 {

/* Intel Arc B390 (Xe3) UMA Zero-Copy Dynamic Ring Buffer:
   On CacheCoherentUMA platforms, allocates on D3D12_HEAP_TYPE_CUSTOM + D3D12_MEMORY_POOL_L0
   with WRITE_COMBINE so CPU writes are directly GPU-visible over shared LPDDR5X with zero staging copy.
   On discrete GPUs, transparently falls back to D3D12_HEAP_TYPE_UPLOAD. */
class DynamicUploadArena {
public:
    struct Allocation {
        void* cpu_ptr = nullptr;
        D3D12_GPU_VIRTUAL_ADDRESS gpu_addr = 0;
        uint32_t offset = 0;
        uint32_t size = 0;
    };

    bool init(const Dx12Device& dev, uint32_t capacity_bytes);
    void shutdown();
    void reset();

    Allocation allocate(uint32_t size_bytes, uint32_t alignment = 256);

    ID3D12Resource* resource() const { return buffer_.Get(); }
    bool using_uma_l0_custom() const { return using_uma_l0_; }
    uint32_t capacity() const { return capacity_; }
    uint32_t used() const { return head_; }
    uint32_t overflow_chunk_count() const { return static_cast<uint32_t>(overflow_chunks_.size()); }
    uint64_t total_capacity() const;

private:
    struct OverflowChunk {
        ComPtr<ID3D12Resource> buffer;
        uint8_t* mapped = nullptr;
        D3D12_GPU_VIRTUAL_ADDRESS gpu_base = 0;
        uint32_t capacity = 0;
        uint32_t head = 0;
    };

    bool create_chunk(uint32_t capacity_bytes, ComPtr<ID3D12Resource>& out_buf,
                      uint8_t*& out_mapped, D3D12_GPU_VIRTUAL_ADDRESS& out_gpu, bool& out_uma_l0) const;

    ID3D12Device* device_ = nullptr;
    bool prefer_uma_l0_ = false;
    ComPtr<ID3D12Resource> buffer_;
    uint8_t* mapped_ = nullptr;
    D3D12_GPU_VIRTUAL_ADDRESS gpu_base_ = 0;
    uint32_t capacity_ = 0;
    uint32_t head_ = 0;
    bool using_uma_l0_ = false;
    std::vector<OverflowChunk> overflow_chunks_;
};

struct GpuMesh {
    ComPtr<ID3D12Resource> vertex_buffer;
    ComPtr<ID3D12Resource> index_buffer;
    D3D12_VERTEX_BUFFER_VIEW vbv{};
    D3D12_INDEX_BUFFER_VIEW ibv{};
    uint32_t vertex_count = 0;
    uint32_t index_count = 0;
    uint32_t stride = 0;
};

bool upload_static_mesh(
    Dx12Device& dev,
    const void* vertices,
    uint32_t vertex_count,
    uint32_t vertex_stride,
    const uint32_t* indices,
    uint32_t index_count,
    GpuMesh& out_mesh);

struct RenderTarget2D {
    ComPtr<ID3D12Resource> resource;
    DescriptorHandle rtv{};
    DescriptorHandle dsv{};
    DescriptorHandle srv{};
    DescriptorHandle uav{};
    DXGI_FORMAT format = DXGI_FORMAT_UNKNOWN;
    uint32_t width = 0;
    uint32_t height = 0;
    D3D12_RESOURCE_STATES state = D3D12_RESOURCE_STATE_COMMON;
};

bool create_render_target_2d(
    Dx12Device& dev,
    uint32_t width,
    uint32_t height,
    DXGI_FORMAT format,
    bool allow_uav,
    RenderTarget2D& out_rt,
    const float clear_color[4] = nullptr);

bool create_depth_target_2d(
    Dx12Device& dev,
    uint32_t width,
    uint32_t height,
    RenderTarget2D& out_depth);

void transition_resource(
    ID3D12GraphicsCommandList* cmd,
    ID3D12Resource* res,
    D3D12_RESOURCE_STATES& current_state,
    D3D12_RESOURCE_STATES target_state);

} // namespace e3d::dx12
