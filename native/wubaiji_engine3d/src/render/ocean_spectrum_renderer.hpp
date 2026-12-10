#pragma once

#include "rhi/dx12_memory.hpp"
#include "scene/ocean_spectrum.hpp"

#include <array>
#include <span>
#include <string>

namespace e3d::dx12 {

/* Keeps CPU setup and GPU FFT resources out of the main scene renderer. */
class OceanSpectrumRenderer {
public:
    bool initialize(Dx12Device& device, std::string& error, const std::string& resource_root = {});
    void prepare_foam(ID3D12GraphicsCommandList* command);
    bool update(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                double time, float wind_x, float wind_z, std::string& error);
    D3D12_GPU_DESCRIPTOR_HANDLE scene_table() const { return scene_tables_[front_].gpu; }
    D3D12_GPU_DESCRIPTOR_HANDLE foam_table() const { return foam_table_.gpu; }

private:
    static constexpr uint32_t kNormalMips = 8;
    static constexpr uint32_t kFoamSize = 256;
    static constexpr uint32_t kFoamMips = 9;

    struct Texture {
        ComPtr<ID3D12Resource> resource;
        std::array<DescriptorHandle, kFoamMips> srv;
        std::array<DescriptorHandle, kFoamMips> uav;
        std::array<D3D12_RESOURCE_STATES, kFoamMips> states{};
        uint32_t width = 0;
        uint32_t layers = 0;
        uint32_t mips = 0;
    };

    struct Constants {
        float time = 0.0f;
        float delta = 0.0f;
        float wind = 0.0f;
        uint32_t history = 0;
        std::array<float, kOceanCascades> rms{};
        uint32_t mip_size = 0;
    };
    static_assert(sizeof(Constants) == sizeof(uint32_t) * 8);

    bool create_pipelines(Dx12Device& device, std::string& error, bool generate_foam);
    bool create_texture(Dx12Device& device, Texture& texture, uint32_t width, uint32_t layers,
                        uint32_t mips, DXGI_FORMAT format);
    bool upload_initial(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena);
    bool upload_reference_foam(Dx12Device& device, std::span<const uint8_t> bytes);
    void build_mips(ID3D12GraphicsCommandList* command, Texture& texture);
    void bind_output(ID3D12GraphicsCommandList* command, Texture& texture, uint32_t mip);
    static void finish_output(ID3D12GraphicsCommandList* command, Texture& texture, uint32_t mip);
    static void transition(ID3D12GraphicsCommandList* command, Texture& texture, uint32_t mip,
                           D3D12_RESOURCE_STATES state);

    OceanSpectrum spectrum_;
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> rows_, columns_, derivatives_, mip_, foam_generator_;
    ComPtr<ID3D12Resource> initial_;
    D3D12_RESOURCE_STATES initial_state_ = D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE;
    Texture scratch_, displacement_, foam_;
    std::array<Texture, 2> normals_;
    std::array<DescriptorHandle, 2> scene_tables_;
    DescriptorHandle foam_table_;
    double last_time_ = -1.0;
    uint32_t front_ = 0;
    bool needs_upload_ = true;
    bool foam_ready_ = false;
};

}  // namespace e3d::dx12
