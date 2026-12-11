#include "rhi/dx12_memory.hpp"

#include <algorithm>
#include <cstring>

namespace e3d::dx12 {
namespace {

uint32_t align_up(uint32_t v, uint32_t a) {
    return (v + a - 1u) & ~(a - 1u);
}

D3D12_RESOURCE_DESC buffer_desc(uint64_t bytes) {
    D3D12_RESOURCE_DESC d{};
    d.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    d.Alignment = 0;
    d.Width = std::max<uint64_t>(256, bytes);
    d.Height = 1;
    d.DepthOrArraySize = 1;
    d.MipLevels = 1;
    d.Format = DXGI_FORMAT_UNKNOWN;
    d.SampleDesc.Count = 1;
    d.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    return d;
}

} // namespace

bool DynamicUploadArena::create_chunk(
    uint32_t capacity_bytes,
    ComPtr<ID3D12Resource>& out_buf,
    uint8_t*& out_mapped,
    D3D12_GPU_VIRTUAL_ADDRESS& out_gpu,
    bool& out_uma_l0) const {
    if (!device_) return false;
    const D3D12_RESOURCE_DESC rdesc = buffer_desc(capacity_bytes);
    HRESULT hr = E_FAIL;
    out_uma_l0 = false;
    if (prefer_uma_l0_) {
        D3D12_HEAP_PROPERTIES hp{};
        hp.Type = D3D12_HEAP_TYPE_CUSTOM;
        hp.CPUPageProperty = D3D12_CPU_PAGE_PROPERTY_WRITE_COMBINE;
        hp.MemoryPoolPreference = D3D12_MEMORY_POOL_L0;
        hp.CreationNodeMask = 1;
        hp.VisibleNodeMask = 1;
        hr = device_->CreateCommittedResource(
            &hp,
            D3D12_HEAP_FLAG_NONE,
            &rdesc,
            D3D12_RESOURCE_STATE_GENERIC_READ,
            nullptr,
            IID_PPV_ARGS(&out_buf));
        if (SUCCEEDED(hr)) {
            out_uma_l0 = true;
        }
    }
    if (FAILED(hr)) {
        D3D12_HEAP_PROPERTIES hp{};
        hp.Type = D3D12_HEAP_TYPE_UPLOAD;
        hr = device_->CreateCommittedResource(
            &hp,
            D3D12_HEAP_FLAG_NONE,
            &rdesc,
            D3D12_RESOURCE_STATE_GENERIC_READ,
            nullptr,
            IID_PPV_ARGS(&out_buf));
        out_uma_l0 = false;
    }
    if (FAILED(hr) || !out_buf) return false;
    D3D12_RANGE read_range{0, 0};
    if (FAILED(out_buf->Map(0, &read_range, reinterpret_cast<void**>(&out_mapped)))) {
        out_buf.Reset();
        out_mapped = nullptr;
        return false;
    }
    out_gpu = out_buf->GetGPUVirtualAddress();
    return true;
}

bool DynamicUploadArena::init(const Dx12Device& dev, uint32_t capacity_bytes) {
    shutdown();
    device_ = dev.device();
    prefer_uma_l0_ = dev.gpu_profile().prefer_zero_copy_l0_upload;
    capacity_ = align_up(std::max<uint32_t>(capacity_bytes, 65536u), 65536u);
    if (!create_chunk(capacity_, buffer_, mapped_, gpu_base_, using_uma_l0_)) {
        capacity_ = 0;
        device_ = nullptr;
        return false;
    }
    head_ = 0;
    return true;
}

void DynamicUploadArena::reset() {
    head_ = 0;
    /* Retain up to 2 overflow chunks across steady-state dense frames so we never churn CreateCommittedResource,
       and release any extra transient spike chunks cleanly after the GPU fence for this frame slot completed. */
    constexpr size_t kMaxRetainedOverflow = 2;
    while (overflow_chunks_.size() > kMaxRetainedOverflow) {
        auto& back = overflow_chunks_.back();
        if (back.buffer && back.mapped) back.buffer->Unmap(0, nullptr);
        overflow_chunks_.pop_back();
    }
    for (auto& chunk : overflow_chunks_) {
        chunk.head = 0;
    }
}

void DynamicUploadArena::shutdown() {
    for (auto& chunk : overflow_chunks_) {
        if (chunk.buffer && chunk.mapped) {
            chunk.buffer->Unmap(0, nullptr);
            chunk.mapped = nullptr;
        }
        chunk.buffer.Reset();
    }
    overflow_chunks_.clear();
    if (buffer_ && mapped_) {
        buffer_->Unmap(0, nullptr);
        mapped_ = nullptr;
    }
    buffer_.Reset();
    device_ = nullptr;
    prefer_uma_l0_ = false;
    gpu_base_ = 0;
    capacity_ = 0;
    head_ = 0;
    using_uma_l0_ = false;
}

uint64_t DynamicUploadArena::total_capacity() const {
    uint64_t total = capacity_;
    for (const auto& chunk : overflow_chunks_) total += chunk.capacity;
    return total;
}

DynamicUploadArena::Allocation DynamicUploadArena::allocate(uint32_t size_bytes, uint32_t alignment) {
    Allocation a{};
    if (!mapped_ || size_bytes == 0) return a;
    const uint32_t align = std::max(1u, alignment);
    const uint32_t off = align_up(head_, align);
    if (off >= head_ && static_cast<uint64_t>(off) + size_bytes <= capacity_) {
        head_ = off + size_bytes;
        a.cpu_ptr = mapped_ + off;
        a.gpu_addr = gpu_base_ + off;
        a.offset = off;
        a.size = size_bytes;
        return a;
    }
    for (auto& chunk : overflow_chunks_) {
        const uint32_t coff = align_up(chunk.head, align);
        if (coff >= chunk.head && static_cast<uint64_t>(coff) + size_bytes <= chunk.capacity) {
            chunk.head = coff + size_bytes;
            a.cpu_ptr = chunk.mapped + coff;
            a.gpu_addr = chunk.gpu_base + coff;
            a.offset = coff;
            a.size = size_bytes;
            return a;
        }
    }
    /* Automatic overflow growth up to a safe 512 MiB per-frame arena ceiling (never silently aliases FrameCB). */
    constexpr uint64_t kMaxArenaBytes = 512ull * 1024ull * 1024ull;
    const uint32_t min_chunk = std::max<uint32_t>(capacity_, 16u * 1024u * 1024u);
    const uint32_t needed = align_up(std::max<uint32_t>(size_bytes + align, min_chunk), 65536u);
    if (!device_ || total_capacity() + needed > kMaxArenaBytes) {
        return a;
    }
    OverflowChunk next{};
    next.capacity = needed;
    bool chunk_uma = false;
    if (!create_chunk(next.capacity, next.buffer, next.mapped, next.gpu_base, chunk_uma)) {
        return a;
    }
    next.head = size_bytes;
    a.cpu_ptr = next.mapped;
    a.gpu_addr = next.gpu_base;
    a.offset = 0;
    a.size = size_bytes;
    overflow_chunks_.push_back(std::move(next));
    return a;
}

bool upload_static_mesh(
    Dx12Device& dev,
    const void* vertices,
    uint32_t vertex_count,
    uint32_t vertex_stride,
    const uint32_t* indices,
    uint32_t index_count,
    GpuMesh& out_mesh) {
    if (!vertices || vertex_count == 0 || vertex_stride == 0) return false;
    const uint64_t vb_bytes = static_cast<uint64_t>(vertex_count) * vertex_stride;
    const bool has_ib = (indices != nullptr && index_count > 0);
    const uint64_t ib_bytes = has_ib ? static_cast<uint64_t>(index_count) * sizeof(uint32_t) : 0ull;
    const uint64_t ib_offset = has_ib ? ((vb_bytes + 15ull) & ~15ull) : 0ull;
    const uint64_t staging_bytes = has_ib ? (ib_offset + ib_bytes) : vb_bytes;

    D3D12_HEAP_PROPERTIES default_hp{};
    default_hp.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_HEAP_PROPERTIES upload_hp{};
    upload_hp.Type = D3D12_HEAP_TYPE_UPLOAD;

    /* Single combined staging buffer for VB + IB cuts CreateCommittedResource calls & kernel transitions in half. */
    ComPtr<ID3D12Resource> vb_default, ib_default, staging_upload;
    const D3D12_RESOURCE_DESC vb_desc = buffer_desc(vb_bytes);
    const D3D12_RESOURCE_DESC stage_desc = buffer_desc(staging_bytes);
    if (FAILED(dev.device()->CreateCommittedResource(&default_hp, D3D12_HEAP_FLAG_NONE, &vb_desc,
                                                     D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&vb_default))) ||
        FAILED(dev.device()->CreateCommittedResource(&upload_hp, D3D12_HEAP_FLAG_NONE, &stage_desc,
                                                     D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&staging_upload)))) {
        return false;
    }
    if (has_ib) {
        const D3D12_RESOURCE_DESC ib_desc = buffer_desc(ib_bytes);
        if (FAILED(dev.device()->CreateCommittedResource(&default_hp, D3D12_HEAP_FLAG_NONE, &ib_desc,
                                                         D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&ib_default)))) {
            return false;
        }
    }

    uint8_t* mapped = nullptr;
    D3D12_RANGE none{0, 0};
    if (FAILED(staging_upload->Map(0, &none, reinterpret_cast<void**>(&mapped)))) return false;
    std::memcpy(mapped, vertices, static_cast<size_t>(vb_bytes));
    if (has_ib) {
        std::memcpy(mapped + ib_offset, indices, static_cast<size_t>(ib_bytes));
    }
    staging_upload->Unmap(0, nullptr);

    const bool ok = dev.execute_immediate([&](ID3D12GraphicsCommandList* cmd) {
        cmd->CopyBufferRegion(vb_default.Get(), 0, staging_upload.Get(), 0, vb_bytes);
        D3D12_RESOURCE_BARRIER barriers[2]{};
        UINT count = 1;
        barriers[0].Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barriers[0].Transition = {vb_default.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                                  D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_VERTEX_AND_CONSTANT_BUFFER};
        if (ib_default) {
            cmd->CopyBufferRegion(ib_default.Get(), 0, staging_upload.Get(), ib_offset, ib_bytes);
            barriers[1].Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
            barriers[1].Transition = {ib_default.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                                      D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_INDEX_BUFFER};
            count = 2;
        }
        cmd->ResourceBarrier(count, barriers);
    });
    if (!ok) return false;

    out_mesh.vertex_buffer = vb_default;
    out_mesh.index_buffer = ib_default;
    out_mesh.vertex_count = vertex_count;
    out_mesh.index_count = index_count;
    out_mesh.stride = vertex_stride;
    out_mesh.vbv.BufferLocation = vb_default->GetGPUVirtualAddress();
    out_mesh.vbv.SizeInBytes = static_cast<UINT>(vb_bytes);
    out_mesh.vbv.StrideInBytes = vertex_stride;
    if (ib_default) {
        out_mesh.ibv.BufferLocation = ib_default->GetGPUVirtualAddress();
        out_mesh.ibv.SizeInBytes = static_cast<UINT>(ib_bytes);
        out_mesh.ibv.Format = DXGI_FORMAT_R32_UINT;
    }
    return true;
}

bool create_render_target_2d(
    Dx12Device& dev,
    uint32_t width,
    uint32_t height,
    DXGI_FORMAT format,
    bool allow_uav,
    RenderTarget2D& out_rt,
    const float clear_color[4]) {
    out_rt.width = std::max(1u, width);
    out_rt.height = std::max(1u, height);
    out_rt.format = format;

    D3D12_HEAP_PROPERTIES hp{};
    hp.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    desc.Width = out_rt.width;
    desc.Height = out_rt.height;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.Format = format;
    desc.SampleDesc.Count = 1;
    desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET | (allow_uav ? D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS : D3D12_RESOURCE_FLAG_NONE);

    D3D12_CLEAR_VALUE cv{};
    cv.Format = format;
    if (clear_color) {
        std::memcpy(cv.Color, clear_color, sizeof(float) * 4);
    }

    out_rt.state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    if (FAILED(dev.device()->CreateCommittedResource(&hp, D3D12_HEAP_FLAG_NONE, &desc, out_rt.state, &cv, IID_PPV_ARGS(&out_rt.resource)))) {
        return false;
    }
    if (out_rt.rtv.cpu.ptr == 0) out_rt.rtv = dev.rtv_heap().allocate();
    if (out_rt.srv.cpu.ptr == 0) out_rt.srv = dev.srv_heap().allocate();
    if (out_rt.rtv.cpu.ptr == 0 || out_rt.srv.cpu.ptr == 0) {
        out_rt.resource.Reset();
        return false;
    }
    dev.device()->CreateRenderTargetView(out_rt.resource.Get(), nullptr, out_rt.rtv.cpu);

    D3D12_SHADER_RESOURCE_VIEW_DESC srvd{};
    srvd.Format = format;
    srvd.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    srvd.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    srvd.Texture2D.MipLevels = 1;
    dev.device()->CreateShaderResourceView(out_rt.resource.Get(), &srvd, out_rt.srv.cpu);

    if (allow_uav) {
        if (out_rt.uav.cpu.ptr == 0) out_rt.uav = dev.srv_heap().allocate();
        if (out_rt.uav.cpu.ptr == 0) {
            out_rt.resource.Reset();
            return false;
        }
        D3D12_UNORDERED_ACCESS_VIEW_DESC uavd{};
        uavd.Format = format;
        uavd.ViewDimension = D3D12_UAV_DIMENSION_TEXTURE2D;
        dev.device()->CreateUnorderedAccessView(out_rt.resource.Get(), nullptr, &uavd, out_rt.uav.cpu);
    }
    return true;
}

bool create_depth_target_2d(Dx12Device& dev, uint32_t width, uint32_t height, RenderTarget2D& out_depth) {
    out_depth.width = std::max(1u, width);
    out_depth.height = std::max(1u, height);
    out_depth.format = DXGI_FORMAT_R32_TYPELESS;

    D3D12_HEAP_PROPERTIES hp{};
    hp.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    desc.Width = out_depth.width;
    desc.Height = out_depth.height;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.Format = DXGI_FORMAT_R32_TYPELESS;
    desc.SampleDesc.Count = 1;
    desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL;

    D3D12_CLEAR_VALUE cv{};
    cv.Format = DXGI_FORMAT_D32_FLOAT;
    cv.DepthStencil.Depth = 1.0f;
    cv.DepthStencil.Stencil = 0;

    out_depth.state = D3D12_RESOURCE_STATE_DEPTH_WRITE;
    if (FAILED(dev.device()->CreateCommittedResource(&hp, D3D12_HEAP_FLAG_NONE, &desc, out_depth.state, &cv, IID_PPV_ARGS(&out_depth.resource)))) {
        return false;
    }
    if (out_depth.dsv.cpu.ptr == 0) out_depth.dsv = dev.dsv_heap().allocate();
    if (out_depth.srv.cpu.ptr == 0) out_depth.srv = dev.srv_heap().allocate();
    if (out_depth.dsv.cpu.ptr == 0 || out_depth.srv.cpu.ptr == 0) {
        out_depth.resource.Reset();
        return false;
    }

    D3D12_DEPTH_STENCIL_VIEW_DESC dsvd{};
    dsvd.Format = DXGI_FORMAT_D32_FLOAT;
    dsvd.ViewDimension = D3D12_DSV_DIMENSION_TEXTURE2D;
    dev.device()->CreateDepthStencilView(out_depth.resource.Get(), &dsvd, out_depth.dsv.cpu);

    D3D12_SHADER_RESOURCE_VIEW_DESC srvd{};
    srvd.Format = DXGI_FORMAT_R32_FLOAT;
    srvd.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    srvd.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    srvd.Texture2D.MipLevels = 1;
    dev.device()->CreateShaderResourceView(out_depth.resource.Get(), &srvd, out_depth.srv.cpu);
    return true;
}

void transition_resource(
    ID3D12GraphicsCommandList* cmd,
    ID3D12Resource* res,
    D3D12_RESOURCE_STATES& current_state,
    D3D12_RESOURCE_STATES target_state) {
    if (!res || current_state == target_state) return;
    D3D12_RESOURCE_BARRIER b{};
    b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    b.Transition.pResource = res;
    b.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    b.Transition.StateBefore = current_state;
    b.Transition.StateAfter = target_state;
    cmd->ResourceBarrier(1, &b);
    current_state = target_state;
}

} // namespace e3d::dx12
