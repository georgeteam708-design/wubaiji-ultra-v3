#include "rhi/atmosphere_luts.hpp"

#include "core/math_types.hpp"

#include <cstring>
#include <filesystem>
#include <fstream>

namespace e3d::dx12 {
namespace {

constexpr DXGI_FORMAT kFormat = DXGI_FORMAT_R16G16B16A16_FLOAT;
constexpr UINT kBytesPerPixel = 8;

ComPtr<ID3D12Resource> upload_lut(
    Dx12Device& dev, const std::filesystem::path& file, UINT width, UINT height, UINT16 depth) {
    const UINT64 byte_count = static_cast<UINT64>(width) * height * depth * kBytesPerPixel;
    std::ifstream input(file, std::ios::binary | std::ios::ate);
    if (!input || input.tellg() != static_cast<std::streamoff>(byte_count)) return {};
    input.seekg(0, std::ios::beg);

    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = depth == 1 ? D3D12_RESOURCE_DIMENSION_TEXTURE2D : D3D12_RESOURCE_DIMENSION_TEXTURE3D;
    desc.Width = width;
    desc.Height = height;
    desc.DepthOrArraySize = depth;
    desc.MipLevels = 1;
    desc.Format = kFormat;
    desc.SampleDesc.Count = 1;
    D3D12_HEAP_PROPERTIES gpu_heap{};
    gpu_heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    ComPtr<ID3D12Resource> texture;
    if (FAILED(dev.device()->CreateCommittedResource(&gpu_heap, D3D12_HEAP_FLAG_NONE,
        &desc, D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&texture)))) return {};

    UINT64 upload_size = 0;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT footprint{};
    dev.device()->GetCopyableFootprints(&desc, 0, 1, 0, &footprint, nullptr, nullptr, &upload_size);
    D3D12_RESOURCE_DESC upload_desc{};
    upload_desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    upload_desc.Width = upload_size;
    upload_desc.Height = 1;
    upload_desc.DepthOrArraySize = 1;
    upload_desc.MipLevels = 1;
    upload_desc.SampleDesc.Count = 1;
    upload_desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    D3D12_HEAP_PROPERTIES cpu_heap{};
    cpu_heap.Type = D3D12_HEAP_TYPE_UPLOAD;
    ComPtr<ID3D12Resource> upload;
    if (FAILED(dev.device()->CreateCommittedResource(&cpu_heap, D3D12_HEAP_FLAG_NONE,
        &upload_desc, D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&upload)))) return {};
    void* data = nullptr;
    const D3D12_RANGE empty{0, 0};
    if (FAILED(upload->Map(0, &empty, &data))) return {};
    const auto rows = static_cast<size_t>(height) * depth;
    const auto linear_pitch = static_cast<std::streamsize>(width) * kBytesPerPixel;
    auto* target = static_cast<char*>(data) + footprint.Offset;
    for (size_t row = 0; row < rows && input; ++row)
        input.read(target + row * footprint.Footprint.RowPitch, linear_pitch);
    upload->Unmap(0, nullptr);
    if (!input) return {};

    if (!dev.execute_immediate([&](ID3D12GraphicsCommandList* cmd) {
        D3D12_TEXTURE_COPY_LOCATION src{};
        src.pResource = upload.Get();
        src.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        src.PlacedFootprint = footprint;
        D3D12_TEXTURE_COPY_LOCATION dst{};
        dst.pResource = texture.Get();
        dst.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        cmd->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barrier.Transition = {texture.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
            D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_ALL_SHADER_RESOURCE};
        cmd->ResourceBarrier(1, &barrier);
    })) return {};
    return texture;
}

void create_lut_srv(Dx12Device& device, ID3D12Resource* texture,
                    D3D12_CPU_DESCRIPTOR_HANDLE destination, bool volume) {
    D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
    srv.Format = kFormat;
    srv.ViewDimension = volume ? D3D12_SRV_DIMENSION_TEXTURE3D : D3D12_SRV_DIMENSION_TEXTURE2D;
    srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    if (volume) srv.Texture3D.MipLevels = 1;
    else srv.Texture2D.MipLevels = 1;
    device.device()->CreateShaderResourceView(texture, &srv, destination);
}

} // namespace

void AtmosphereLuts::initialize(Dx12Device& device, const std::string& application_root) {
    reset();
    table_ = device.srv_heap().allocate();
    const auto scatter_slot = device.srv_heap().allocate();
    if (!application_root.empty()) {
        const auto root = path_from_utf8(application_root);
        std::error_code ec;
        auto base = root / "resources/engine3d/atmosphere/takram-atmosphere-0.19.1";
        if (!std::filesystem::is_directory(base, ec)) {
            base = root / "assets/fountain_lite/vendor/takram-atmosphere-0.19.1";
        }
        transmittance_ = upload_lut(device, base / "transmittance.bin", 256, 64, 1);
        scattering_ = upload_lut(device, base / "scattering.bin", 256, 128, 32);
    }
    create_lut_srv(device, transmittance_.Get(), table_.cpu, false);
    create_lut_srv(device, scattering_.Get(), scatter_slot.cpu, true);
}

void AtmosphereLuts::reset() {
    scattering_.Reset();
    transmittance_.Reset();
    table_ = {};
}

} // namespace e3d::dx12
