#include "render/takram_cloud_resources.hpp"

#include "core/math_types.hpp"
#include "rhi/dx12_shaders.hpp"

#include <wincodec.h>

#include <algorithm>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <vector>

namespace e3d::dx12 {
namespace {

constexpr uint32_t kWeatherSize = 512;
constexpr uint16_t kWeatherMips = 10;

struct TextureData {
    D3D12_RESOURCE_DESC description{};
    std::vector<std::vector<uint8_t>> levels;
};

TextureData texture_data(uint32_t width, uint32_t height, uint16_t depth, DXGI_FORMAT format) {
    TextureData texture;
    auto& description = texture.description;
    description.Dimension = depth == 1 ? D3D12_RESOURCE_DIMENSION_TEXTURE2D : D3D12_RESOURCE_DIMENSION_TEXTURE3D;
    description.Width = width;
    description.Height = height;
    description.DepthOrArraySize = depth;
    description.MipLevels = 1;
    description.Format = format;
    description.SampleDesc.Count = 1;
    return texture;
}

bool read_raw(const std::filesystem::path& path, size_t size, TextureData& output) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    if (!file || file.tellg() != static_cast<std::streamoff>(size)) return false;
    file.seekg(0);
    auto& bytes = output.levels.emplace_back(size);
    return static_cast<bool>(file.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(bytes.size())));
}

bool decode_weather(const std::filesystem::path& path, std::vector<uint8_t>& pixels) {
    const HRESULT apartment = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const bool decoded = [&]() {
        ComPtr<IWICImagingFactory> factory;
        ComPtr<IWICBitmapDecoder> decoder;
        ComPtr<IWICBitmapFrameDecode> frame;
        ComPtr<IWICFormatConverter> converter;
        if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&factory)))
            || FAILED(factory->CreateDecoderFromFilename(path.c_str(), nullptr, GENERIC_READ, WICDecodeMetadataCacheOnLoad, &decoder))
            || FAILED(decoder->GetFrame(0, &frame))
            || FAILED(factory->CreateFormatConverter(&converter))
            || FAILED(converter->Initialize(frame.Get(), GUID_WICPixelFormat32bppRGBA, WICBitmapDitherTypeNone,
                                            nullptr, 0.0, WICBitmapPaletteTypeCustom))) return false;
        UINT width = 0, height = 0;
        if (FAILED(converter->GetSize(&width, &height)) || width != kWeatherSize || height != kWeatherSize) return false;
        pixels.resize(width * height * 4);
        return SUCCEEDED(converter->CopyPixels(nullptr, width * 4, static_cast<UINT>(pixels.size()), pixels.data()));
    }();
    if (SUCCEEDED(apartment)) CoUninitialize();
    return decoded;
}

bool load_weather(const std::filesystem::path& path, TextureData& output) {
    output.description.MipLevels = kWeatherMips;
    output.description.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
    auto& base = output.levels.emplace_back();
    if (!decode_weather(path, base)) return false;
    // TextureLoader uploads this PNG with flipY enabled; typed volume assets below are not flipped.
    for (uint32_t row = 0; row < kWeatherSize / 2; ++row) {
        const uint32_t row_bytes = kWeatherSize * 4;
        const auto from = base.begin() + row * row_bytes;
        const auto to = base.begin() + (kWeatherSize - row - 1) * row_bytes;
        std::swap_ranges(from, from + row_bytes, to);
    }
    return true;
}

struct PendingTexture {
    ComPtr<ID3D12Resource> texture;
    ComPtr<ID3D12Resource> upload;
    std::vector<D3D12_PLACED_SUBRESOURCE_FOOTPRINT> footprints;
};

bool stage_texture(Dx12Device& device, const TextureData& asset, PendingTexture& pending) {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &asset.description,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&pending.texture)))) return false;

    const auto count = static_cast<UINT>(asset.levels.size());
    pending.footprints.resize(count);
    std::vector<UINT64> row_sizes(count);
    std::vector<UINT> rows(count);
    UINT64 byte_count = 0;
    device.device()->GetCopyableFootprints(&asset.description, 0, count, 0,
        pending.footprints.data(), rows.data(), row_sizes.data(), &byte_count);
    D3D12_RESOURCE_DESC buffer{};
    buffer.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    buffer.Width = byte_count;
    buffer.Height = buffer.DepthOrArraySize = buffer.MipLevels = buffer.SampleDesc.Count = 1;
    buffer.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    heap.Type = D3D12_HEAP_TYPE_UPLOAD;
    if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &buffer,
            D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&pending.upload)))) return false;

    void* mapping = nullptr;
    const D3D12_RANGE empty{};
    if (FAILED(pending.upload->Map(0, &empty, &mapping))) return false;
    for (UINT i = 0; i < count; ++i) {
        const auto& footprint = pending.footprints[i];
        const auto row_bytes = static_cast<size_t>(row_sizes[i]);
        const auto total_rows = static_cast<size_t>(rows[i]) * footprint.Footprint.Depth;
        auto* destination = static_cast<uint8_t*>(mapping) + footprint.Offset;
        for (size_t row = 0; row < total_rows; ++row) {
            std::memcpy(destination + row * footprint.Footprint.RowPitch,
                asset.levels[i].data() + row * row_bytes, row_bytes);
        }
    }
    pending.upload->Unmap(0, nullptr);
    return true;
}

void upload_texture(ID3D12GraphicsCommandList* command, const PendingTexture& pending) {
    D3D12_TEXTURE_COPY_LOCATION source{}, target{};
    source.pResource = pending.upload.Get();
    source.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    target.pResource = pending.texture.Get();
    target.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    for (UINT mip = 0; mip < pending.footprints.size(); ++mip) {
        target.SubresourceIndex = mip;
        source.PlacedFootprint = pending.footprints[mip];
        command->CopyTextureRegion(&target, 0, 0, 0, &source, nullptr);
    }
    D3D12_RESOURCE_BARRIER read{};
    read.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    read.Transition = {pending.texture.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
        D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE};
    command->ResourceBarrier(1, &read);
}

struct WeatherMips {
    ComPtr<ID3D12RootSignature> root;
    ComPtr<ID3D12PipelineState> pipeline;
    ComPtr<ID3D12DescriptorHeap> srv_heap, rtv_heap;
    std::array<D3D12_GPU_DESCRIPTOR_HANDLE, kWeatherMips - 1> sources;
    std::array<D3D12_CPU_DESCRIPTOR_HANDLE, kWeatherMips - 1> targets;

    bool prepare(ID3D12Device* device, ID3D12Resource* texture, std::string& error) {
        constexpr const char* source = R"HLSL(
Texture2D<float4> gSource : register(t0);
SamplerState gLinear : register(s0);
struct Point {
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
};
Point vs_weather_mip(uint id : SV_VertexID) {
    Point output;
    output.uv = float2((id << 1) & 2u, id & 2u);
    output.position = float4(output.uv.x * 2.0 - 1.0, 1.0 - output.uv.y * 2.0, 0.0, 1.0);
    return output;
}
float4 ps_weather_mip(Point input) : SV_Target0 {
    return gSource.SampleLevel(gLinear, input.uv, 0);
}
)HLSL";
        ComPtr<ID3DBlob> vertex, pixel;
        if (!compile_dx12_hlsl(source, "vs_weather_mip", "vs_5_1", vertex, error)
            || !compile_dx12_hlsl(source, "ps_weather_mip", "ps_5_1", pixel, error)) return false;
        const D3D12_DESCRIPTOR_RANGE range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 0, 0, 0};
        D3D12_ROOT_PARAMETER param{};
        param.ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        param.DescriptorTable = {1, &range};
        param.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        D3D12_STATIC_SAMPLER_DESC sampler{};
        sampler.Filter = D3D12_FILTER_MIN_MAG_LINEAR_MIP_POINT;
        sampler.AddressU = sampler.AddressV = sampler.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        sampler.MaxAnisotropy = 1;
        sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
        sampler.MaxLOD = D3D12_FLOAT32_MAX;
        sampler.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        const D3D12_ROOT_SIGNATURE_DESC signature{1, &param, 1, &sampler, D3D12_ROOT_SIGNATURE_FLAG_NONE};
        ComPtr<ID3DBlob> blob;
        HRESULT status = D3D12SerializeRootSignature(&signature, D3D_ROOT_SIGNATURE_VERSION_1, &blob, nullptr);
        if (SUCCEEDED(status)) {
            status = device->CreateRootSignature(0, blob->GetBufferPointer(), blob->GetBufferSize(), IID_PPV_ARGS(&root));
        }
        if (FAILED(status)) {
            error = hr_to_string(status, "Cloud weather mip root");
            return false;
        }

        D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};
        desc.pRootSignature = root.Get();
        desc.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
        desc.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
        desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
        desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        desc.RasterizerState.DepthClipEnable = TRUE;
        auto& blend = desc.BlendState.RenderTarget[0];
        blend.SrcBlend = blend.SrcBlendAlpha = D3D12_BLEND_ONE;
        blend.DestBlend = blend.DestBlendAlpha = D3D12_BLEND_ZERO;
        blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        blend.LogicOp = D3D12_LOGIC_OP_NOOP;
        blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        desc.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
        desc.SampleMask = UINT_MAX;
        desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
        desc.NumRenderTargets = 1;
        desc.RTVFormats[0] = DXGI_FORMAT_R8G8B8A8_UNORM;
        desc.SampleDesc.Count = 1;
        status = device->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&pipeline));
        const D3D12_DESCRIPTOR_HEAP_DESC srv_desc{D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, kWeatherMips - 1,
            D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
        const D3D12_DESCRIPTOR_HEAP_DESC rtv_desc{D3D12_DESCRIPTOR_HEAP_TYPE_RTV, kWeatherMips - 1,
            D3D12_DESCRIPTOR_HEAP_FLAG_NONE, 0};
        if (SUCCEEDED(status)) status = device->CreateDescriptorHeap(&srv_desc, IID_PPV_ARGS(&srv_heap));
        if (SUCCEEDED(status)) status = device->CreateDescriptorHeap(&rtv_desc, IID_PPV_ARGS(&rtv_heap));
        if (FAILED(status)) {
            error = hr_to_string(status, "Cloud weather mip pipeline or descriptors");
            return false;
        }

        auto srv_cpu = srv_heap->GetCPUDescriptorHandleForHeapStart();
        auto srv_gpu = srv_heap->GetGPUDescriptorHandleForHeapStart();
        auto rtv_cpu = rtv_heap->GetCPUDescriptorHandleForHeapStart();
        const auto srv_stride = device->GetDescriptorHandleIncrementSize(srv_desc.Type);
        const auto rtv_stride = device->GetDescriptorHandleIncrementSize(rtv_desc.Type);
        for (UINT level = 0; level < sources.size(); ++level) {
            D3D12_SHADER_RESOURCE_VIEW_DESC view{};
            view.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
            view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
            view.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
            view.Texture2D.MostDetailedMip = level;
            view.Texture2D.MipLevels = 1;
            device->CreateShaderResourceView(texture, &view, srv_cpu);
            D3D12_RENDER_TARGET_VIEW_DESC target{};
            target.Format = view.Format;
            target.ViewDimension = D3D12_RTV_DIMENSION_TEXTURE2D;
            target.Texture2D.MipSlice = level + 1;
            device->CreateRenderTargetView(texture, &target, rtv_cpu);
            sources[level] = srv_gpu;
            targets[level] = rtv_cpu;
            srv_cpu.ptr += srv_stride;
            srv_gpu.ptr += srv_stride;
            rtv_cpu.ptr += rtv_stride;
        }
        return true;
    }

    void draw(ID3D12GraphicsCommandList* command, ID3D12Resource* texture) const {
        ID3D12DescriptorHeap* heaps[]{srv_heap.Get()};
        command->SetDescriptorHeaps(1, heaps);
        command->SetGraphicsRootSignature(root.Get());
        command->SetPipelineState(pipeline.Get());
        command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        for (UINT level = 0; level < sources.size(); ++level) {
            const auto size = static_cast<LONG>(kWeatherSize >> (level + 1));
            const D3D12_VIEWPORT viewport{0.0f, 0.0f, static_cast<float>(size), static_cast<float>(size), 0.0f, 1.0f};
            const D3D12_RECT scissor{0, 0, size, size};
            D3D12_RESOURCE_BARRIER transition{};
            transition.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
            transition.Transition = {texture, level + 1, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, D3D12_RESOURCE_STATE_RENDER_TARGET};
            command->ResourceBarrier(1, &transition);
            command->RSSetViewports(1, &viewport);
            command->RSSetScissorRects(1, &scissor);
            command->OMSetRenderTargets(1, &targets[level], FALSE, nullptr);
            command->SetGraphicsRootDescriptorTable(0, sources[level]);
            command->DrawInstanced(3, 1, 0, 0);
            std::swap(transition.Transition.StateBefore, transition.Transition.StateAfter);
            command->ResourceBarrier(1, &transition);
        }
    }
};

}  // namespace

bool TakramCloudResources::initialize(Dx12Device& device, const std::string& application_root, std::string& error) {
    if (ready()) return true;
    const auto root = path_from_utf8(application_root);
    std::error_code ec;
    auto vendor = root / "resources/engine3d/atmosphere";
    if (!std::filesystem::is_directory(vendor / "takram-cloud-shape", ec)) {
        vendor = root / "assets/fountain_lite/vendor";
    }
    const auto cloud = vendor / "takram-cloud-shape";
    const auto atmosphere = vendor / "takram-atmosphere-0.19.1";
    std::array assets{
        texture_data(kWeatherSize, kWeatherSize, 1, DXGI_FORMAT_R8G8B8A8_UNORM),
        texture_data(128, 128, 128, DXGI_FORMAT_R8_UNORM),
        texture_data(32, 32, 32, DXGI_FORMAT_R8_UNORM),
        texture_data(128, 128, 64, DXGI_FORMAT_R8_UNORM),
        texture_data(64, 16, 1, DXGI_FORMAT_R16G16B16A16_FLOAT),
        texture_data(256, 128, 32, DXGI_FORMAT_R16G16B16A16_FLOAT),
    };
    if (!load_weather(cloud / "local_weather.png", assets[0])
        || !read_raw(cloud / "shape.bin", 128 * 128 * 128, assets[1])
        || !read_raw(cloud / "shape_detail.bin", 32 * 32 * 32, assets[2])
        || !read_raw(atmosphere / "stbn.bin", 128 * 128 * 64, assets[3])
        || !read_raw(atmosphere / "irradiance.bin", 64 * 16 * 8, assets[4])
        || !read_raw(atmosphere / "higher_order_scattering.bin", 256 * 128 * 32 * 8, assets[5])) {
        error = "Failed to read the bundled Takram cloud textures";
        return false;
    }

    std::array<PendingTexture, assets.size()> pending;
    for (size_t i = 0; i < pending.size(); ++i) {
        if (!stage_texture(device, assets[i], pending[i])) {
            error = "Failed to stage the Takram cloud textures";
            return false;
        }
    }
    WeatherMips mips;
    if (!mips.prepare(device.device(), pending[0].texture.Get(), error)) return false;
    if (!device.execute_immediate([&](ID3D12GraphicsCommandList* command) {
            for (const auto& texture : pending) upload_texture(command, texture);
            mips.draw(command, pending[0].texture.Get());
            D3D12_RESOURCE_BARRIER irradiance{};
            irradiance.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
            irradiance.Transition = {pending[4].texture.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, D3D12_RESOURCE_STATE_ALL_SHADER_RESOURCE};
            command->ResourceBarrier(1, &irradiance);
        })) {
        error = "Failed to upload the Takram cloud textures";
        return false;
    }

    for (size_t i = 0; i < kDescriptorCount; ++i) {
        const auto slot = device.srv_heap().allocate();
        if (!slot.cpu.ptr) {
            error = "Failed to allocate the Takram cloud texture bindings";
            return false;
        }
        if (i == 0) table_ = slot;
        const auto& description = assets[i].description;
        D3D12_SHADER_RESOURCE_VIEW_DESC view{};
        view.Format = description.Format;
        view.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        if (description.Dimension == D3D12_RESOURCE_DIMENSION_TEXTURE3D) {
            view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE3D;
            view.Texture3D.MipLevels = description.MipLevels;
        } else {
            view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
            view.Texture2D.MipLevels = description.MipLevels;
        }
        device.device()->CreateShaderResourceView(pending[i].texture.Get(), &view, slot.cpu);
    }
    for (size_t i = 0; i < pending.size(); ++i) resources_[i] = std::move(pending[i].texture);
    return true;
}

}  // namespace e3d::dx12
