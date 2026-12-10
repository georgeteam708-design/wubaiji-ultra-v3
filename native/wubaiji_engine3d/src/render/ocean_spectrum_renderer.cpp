#include "render/ocean_spectrum_renderer.hpp"

#include "core/math_types.hpp"
#include "render/capture_export.hpp"
#include "render/ocean_spectrum_kernels.hpp"
#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <cassert>
#include <cstddef>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <vector>

namespace e3d::dx12 {
namespace {

constexpr auto kFormat = DXGI_FORMAT_R32G32B32A32_FLOAT;
constexpr auto kFoamFormat = DXGI_FORMAT_R8G8B8A8_UNORM;
constexpr auto kReadState = static_cast<D3D12_RESOURCE_STATES>(
    D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
constexpr uint32_t kInitialBytes = kOceanSize * kOceanSize * kOceanCascades * sizeof(OceanFrequency);
constexpr size_t kReferenceFoamBytes = 349524;
constexpr char kReferenceFoamHash[] = "a7a64065394b681238d9b672dae7699eb48c77ce10ed49096d224d6ff496e56f";

bool load_reference_foam(const std::string& resource_root, std::vector<uint8_t>& bytes, std::string& error) {
    if (resource_root.empty()) return true;
    const auto root = path_from_utf8(resource_root);
    const auto reference = root / "resources/engine3d/ocean/reference-foam-rgba8.bin";
    std::error_code ec;
    const bool reference_present = std::filesystem::exists(reference, ec);
    if (ec) {
        error = "Unable to locate the released ocean foam texture";
        return false;
    }
    if (!reference_present) {
        return true; // Procedural ocean foam fallback when optional reference texture is absent.
    }
    std::ifstream file(reference, std::ios::binary | std::ios::ate);
    if (!file || file.tellg() != static_cast<std::streamoff>(kReferenceFoamBytes)) {
        error = "Invalid released ocean foam texture length";
        return false;
    }
    bytes.resize(kReferenceFoamBytes);
    file.seekg(0);
    if (!file.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(bytes.size())) ||
        sha256_hex(bytes.data(), bytes.size()) != kReferenceFoamHash) {
        error = "Released ocean foam texture failed its SHA-256 check";
        return false;
    }
    return true;
}

D3D12_HEAP_PROPERTIES default_heap() {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    heap.CreationNodeMask = 1;
    heap.VisibleNodeMask = 1;
    return heap;
}

void texture_srv(ID3D12Device* device, ID3D12Resource* resource,
                 D3D12_CPU_DESCRIPTOR_HANDLE slot, uint32_t top, uint32_t count) {
    const auto description = resource->GetDesc();
    D3D12_SHADER_RESOURCE_VIEW_DESC view{};
    view.Format = description.Format;
    view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2DARRAY;
    view.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    view.Texture2DArray.MostDetailedMip = top;
    view.Texture2DArray.MipLevels = count;
    view.Texture2DArray.ArraySize = description.DepthOrArraySize;
    device->CreateShaderResourceView(resource, &view, slot);
}

bool compute_pipeline(ID3D12Device* device, ID3D12RootSignature* root, const char* entry,
                      ComPtr<ID3D12PipelineState>& result, std::string& error) {
    ComPtr<ID3DBlob> code;
    if (!compile_dx12_hlsl(kOceanSpectrumHlsl, entry, "cs_5_1", code, error)) return false;
    D3D12_COMPUTE_PIPELINE_STATE_DESC desc{};
    desc.pRootSignature = root;
    desc.CS = {code->GetBufferPointer(), code->GetBufferSize()};
    const HRESULT status = device->CreateComputePipelineState(&desc, IID_PPV_ARGS(&result));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, entry);
    return false;
}

}  // namespace

bool OceanSpectrumRenderer::create_pipelines(Dx12Device& device, std::string& error, bool generate_foam) {
    D3D12_ROOT_PARAMETER params[5]{};
    params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    params[0].Constants = {0, 0, sizeof(Constants) / sizeof(uint32_t)};
    params[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
    params[1].Descriptor.ShaderRegister = 0;
    D3D12_DESCRIPTOR_RANGE tables[3]{};
    for (uint32_t i = 0; i < 3; ++i) {
        tables[i].RangeType = i == 2 ? D3D12_DESCRIPTOR_RANGE_TYPE_UAV : D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        tables[i].NumDescriptors = 1;
        tables[i].BaseShaderRegister = i == 2 ? 0 : i + 1;
        params[i + 2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[i + 2].DescriptorTable = {1, &tables[i]};
    }
    D3D12_STATIC_SAMPLER_DESC sampler{};
    sampler.Filter = D3D12_FILTER_MIN_MAG_LINEAR_MIP_POINT;
    sampler.AddressU = sampler.AddressV = sampler.AddressW = D3D12_TEXTURE_ADDRESS_MODE_WRAP;
    sampler.MaxAnisotropy = 1;
    sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler.MaxLOD = D3D12_FLOAT32_MAX;
    D3D12_ROOT_SIGNATURE_DESC signature{};
    signature.NumParameters = _countof(params);
    signature.pParameters = params;
    signature.NumStaticSamplers = 1;
    signature.pStaticSamplers = &sampler;
    ComPtr<ID3DBlob> blob, errors;
    HRESULT status = D3D12SerializeRootSignature(&signature, D3D_ROOT_SIGNATURE_VERSION_1, &blob, &errors);
    if (SUCCEEDED(status)) {
        status = device.device()->CreateRootSignature(
            0, blob->GetBufferPointer(), blob->GetBufferSize(), IID_PPV_ARGS(&root_));
    }
    if (FAILED(status)) {
        error = errors ? static_cast<const char*>(errors->GetBufferPointer()) : hr_to_string(status, "Ocean root signature");
        return false;
    }
    return compute_pipeline(device.device(), root_.Get(), "cs_ocean_rows", rows_, error)
        && compute_pipeline(device.device(), root_.Get(), "cs_ocean_columns", columns_, error)
        && compute_pipeline(device.device(), root_.Get(), "cs_ocean_derivatives", derivatives_, error)
        && compute_pipeline(device.device(), root_.Get(), "cs_ocean_mip", mip_, error)
        && (!generate_foam ||
            compute_pipeline(device.device(), root_.Get(), "cs_ocean_foam", foam_generator_, error));
}

bool OceanSpectrumRenderer::create_texture(Dx12Device& device, Texture& texture, uint32_t width,
                                           uint32_t layers, uint32_t mips, DXGI_FORMAT format) {
    const auto heap = default_heap();
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    desc.Width = desc.Height = width;
    desc.DepthOrArraySize = static_cast<uint16_t>(layers);
    desc.MipLevels = static_cast<uint16_t>(mips);
    desc.Format = format;
    desc.SampleDesc.Count = 1;
    desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
    if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
                   kReadState, nullptr, IID_PPV_ARGS(&texture.resource)))) return false;
    texture.width = width;
    texture.layers = layers;
    texture.mips = mips;
    texture.states.fill(kReadState);
    for (uint32_t i = 0; i < mips; ++i) {
        texture.srv[i] = device.srv_heap().allocate();
        texture.uav[i] = device.srv_heap().allocate();
        if (!texture.uav[i].cpu.ptr) return false;
        texture_srv(device.device(), texture.resource.Get(), texture.srv[i].cpu, i, 1);
        D3D12_UNORDERED_ACCESS_VIEW_DESC view{};
        view.Format = format;
        view.ViewDimension = D3D12_UAV_DIMENSION_TEXTURE2DARRAY;
        view.Texture2DArray.MipSlice = i;
        view.Texture2DArray.ArraySize = layers;
        device.device()->CreateUnorderedAccessView(texture.resource.Get(), nullptr, &view, texture.uav[i].cpu);
    }
    return true;
}

bool OceanSpectrumRenderer::initialize(Dx12Device& device, std::string& error, const std::string& resource_root) {
    std::vector<uint8_t> reference_foam;
    if (!load_reference_foam(resource_root, reference_foam, error) ||
        !create_pipelines(device, error, reference_foam.empty())) return false;
    const auto heap = default_heap();
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    desc.Width = kInitialBytes;
    desc.Height = desc.DepthOrArraySize = desc.MipLevels = desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
                   initial_state_, nullptr, IID_PPV_ARGS(&initial_)))
        || !create_texture(device, scratch_, kOceanSize, kOceanCascades, 1, kFormat)
        || !create_texture(device, displacement_, kOceanSize, kOceanCascades, 1, kFormat)
        || !create_texture(device, normals_[0], kOceanSize, kOceanCascades, kNormalMips, kFormat)
        || !create_texture(device, normals_[1], kOceanSize, kOceanCascades, kNormalMips, kFormat)
        || !create_texture(device, foam_, kFoamSize, 1, kFoamMips, kFoamFormat)) {
        error = "Failed to allocate the native spectral ocean surfaces";
        return false;
    }
    for (uint32_t i = 0; i < normals_.size(); ++i) {
        scene_tables_[i] = device.srv_heap().allocate();
        const DescriptorHandle normal = device.srv_heap().allocate();
        if (!normal.cpu.ptr) {
            error = "Failed to allocate the spectral ocean scene descriptors";
            return false;
        }
        texture_srv(device.device(), displacement_.resource.Get(), scene_tables_[i].cpu, 0, 1);
        texture_srv(device.device(), normals_[i].resource.Get(), normal.cpu, 0, kNormalMips);
    }
    foam_table_ = device.srv_heap().allocate();
    if (!foam_table_.cpu.ptr) {
        error = "Failed to allocate the ocean foam descriptor";
        return false;
    }
    texture_srv(device.device(), foam_.resource.Get(), foam_table_.cpu, 0, kFoamMips);
    if (!reference_foam.empty() && !upload_reference_foam(device, reference_foam)) {
        error = "Failed to upload the released ocean foam texture";
        return false;
    }
    return true;
}

bool OceanSpectrumRenderer::upload_reference_foam(Dx12Device& device, std::span<const uint8_t> bytes) {
    const auto description = foam_.resource->GetDesc();
    std::array<D3D12_PLACED_SUBRESOURCE_FOOTPRINT, kFoamMips> layouts{};
    std::array<UINT, kFoamMips> rows{};
    std::array<UINT64, kFoamMips> row_bytes{};
    UINT64 staging_size = 0;
    device.device()->GetCopyableFootprints(&description, 0, kFoamMips, 0,
        layouts.data(), rows.data(), row_bytes.data(), &staging_size);
    DynamicUploadArena staging;
    if (staging_size > UINT32_MAX || !staging.init(device, static_cast<uint32_t>(staging_size))) return false;
    const auto upload = staging.allocate(static_cast<uint32_t>(staging_size), D3D12_TEXTURE_DATA_PLACEMENT_ALIGNMENT);
    if (!upload.cpu_ptr) return false;
    size_t offset = 0;
    for (UINT level = 0; level < kFoamMips; ++level) {
        const auto& layout = layouts[level];
        auto* dst = static_cast<uint8_t*>(upload.cpu_ptr) + layout.Offset;
        const auto level_bytes = row_bytes[level] * rows[level];
        if (level_bytes > bytes.size() - offset) return false;
        for (UINT row = 0; row < rows[level]; ++row) {
            std::memcpy(dst + row * layout.Footprint.RowPitch, bytes.data() + offset, row_bytes[level]);
            offset += row_bytes[level];
        }
    }
    if (offset != bytes.size()) return false;
    foam_ready_ = device.execute_immediate([&](ID3D12GraphicsCommandList* command) {
        for (UINT level = 0; level < kFoamMips; ++level) {
            transition(command, foam_, level, D3D12_RESOURCE_STATE_COPY_DEST);
            D3D12_TEXTURE_COPY_LOCATION src{};
            src.pResource = staging.resource();
            src.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
            src.PlacedFootprint = layouts[level];
            src.PlacedFootprint.Offset += upload.offset;
            D3D12_TEXTURE_COPY_LOCATION dst{};
            dst.pResource = foam_.resource.Get();
            dst.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
            dst.SubresourceIndex = level;
            command->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
            finish_output(command, foam_, level);
        }
    });
    return foam_ready_;
}

bool OceanSpectrumRenderer::upload_initial(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena) {
    const auto staging = arena.allocate(kInitialBytes);
    if (!staging.cpu_ptr) return false;
    std::memcpy(staging.cpu_ptr, spectrum_.frequencies().data(), kInitialBytes);
    transition_resource(command, initial_.Get(), initial_state_, D3D12_RESOURCE_STATE_COPY_DEST);
    command->CopyBufferRegion(initial_.Get(), 0, arena.resource(), staging.offset, kInitialBytes);
    transition_resource(command, initial_.Get(), initial_state_, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    needs_upload_ = false;
    return true;
}

void OceanSpectrumRenderer::transition(ID3D12GraphicsCommandList* command, Texture& texture, uint32_t mip,
                                        D3D12_RESOURCE_STATES state) {
    if (texture.states[mip] == state) return;
    if (texture.mips == 1) {
        transition_resource(command, texture.resource.Get(), texture.states[mip], state);
        return;
    }
    D3D12_RESOURCE_BARRIER barriers[kOceanCascades]{};
    for (uint32_t i = 0; i < texture.layers; ++i) {
        auto& barrier = barriers[i];
        barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barrier.Transition = {texture.resource.Get(), mip + i * texture.mips, texture.states[mip], state};
    }
    command->ResourceBarrier(texture.layers, barriers);
    texture.states[mip] = state;
}

void OceanSpectrumRenderer::bind_output(ID3D12GraphicsCommandList* command, Texture& texture, uint32_t mip) {
    transition(command, texture, mip, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
    command->SetComputeRootDescriptorTable(4, texture.uav[mip].gpu);
}

void OceanSpectrumRenderer::finish_output(ID3D12GraphicsCommandList* command, Texture& texture, uint32_t mip) {
    transition(command, texture, mip, kReadState);
}

void OceanSpectrumRenderer::build_mips(ID3D12GraphicsCommandList* command, Texture& texture) {
    constexpr uint32_t mip_size_slot = offsetof(Constants, mip_size) / sizeof(uint32_t);
    command->SetPipelineState(mip_.Get());
    for (uint32_t level = 1; level < texture.mips; ++level) {
        const uint32_t size = texture.width >> level;
        const uint32_t groups = (size + 7) / 8;
        command->SetComputeRoot32BitConstant(0, size, mip_size_slot);
        command->SetComputeRootDescriptorTable(2, texture.srv[level - 1].gpu);
        bind_output(command, texture, level);
        command->Dispatch(groups, groups, texture.layers);
        finish_output(command, texture, level);
    }
}

void OceanSpectrumRenderer::prepare_foam(ID3D12GraphicsCommandList* command) {
    if (foam_ready_) return;
    Constants constants{};
    constants.mip_size = kFoamSize;
    command->SetComputeRootSignature(root_.Get());
    command->SetComputeRoot32BitConstants(0, sizeof(Constants) / sizeof(uint32_t), &constants, 0);
    command->SetPipelineState(foam_generator_.Get());
    bind_output(command, foam_, 0);
    command->Dispatch(kFoamSize / 8, kFoamSize / 8, 1);
    finish_output(command, foam_, 0);
    build_mips(command, foam_);
    foam_ready_ = true;
}

bool OceanSpectrumRenderer::update(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                                   double time, float wind_x, float wind_z, std::string& error) {
    const bool reseed = spectrum_.update(wind_x, wind_z);
    needs_upload_ |= reseed;
    if (!needs_upload_ && time == last_time_) return true;
    if (needs_upload_ && !upload_initial(command, arena)) {
        error = "Native spectral ocean initial buffer upload staging is full";
        return false;
    }
    const bool use_history = !reseed && last_time_ >= 0.0 && time >= last_time_;
    Constants constants{};
    constants.time = static_cast<float>(time);
    constants.delta = use_history ? static_cast<float>(std::min(0.1, time - last_time_)) : 1.0f / 60.0f;
    constants.wind = spectrum_.wind_speed();
    constants.history = use_history ? 1u : 0u;
    constants.rms = spectrum_.height_rms();
    command->SetComputeRootSignature(root_.Get());
    command->SetComputeRoot32BitConstants(0, sizeof(Constants) / sizeof(uint32_t), &constants, 0);
    command->SetComputeRootShaderResourceView(1, initial_->GetGPUVirtualAddress());

    command->SetPipelineState(rows_.Get());
    bind_output(command, scratch_, 0);
    command->Dispatch(kOceanSize, kOceanCascades, 1);
    finish_output(command, scratch_, 0);

    command->SetPipelineState(columns_.Get());
    command->SetComputeRootDescriptorTable(2, scratch_.srv[0].gpu);
    bind_output(command, displacement_, 0);
    command->Dispatch(kOceanSize, kOceanCascades, 1);
    finish_output(command, displacement_, 0);

    auto& output = normals_[1 - front_];
    // This side of the ping-pong contains only shader-readable mips. Each mip
    // returns to that state immediately after its write for the following level.
    assert(std::all_of(output.states.begin(), output.states.begin() + output.mips,
                       [](auto state) { return state == kReadState; }));
    transition_resource(command, output.resource.Get(), output.states[0], D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
    output.states.fill(D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
    command->SetPipelineState(derivatives_.Get());
    command->SetComputeRootDescriptorTable(2, displacement_.srv[0].gpu);
    command->SetComputeRootDescriptorTable(3, normals_[front_].srv[0].gpu);
    bind_output(command, output, 0);
    command->Dispatch(kOceanSize / 8, kOceanSize / 8, kOceanCascades);
    finish_output(command, output, 0);
    build_mips(command, output);
    front_ = 1 - front_;
    last_time_ = time;
    return true;
}

}  // namespace e3d::dx12
