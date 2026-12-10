#pragma once

#include "rhi/dx12_device.hpp"

#include <string>

namespace e3d::dx12 {

bool compile_dx12_hlsl(const char* source, const char* entry, const char* target,
                       ComPtr<ID3DBlob>& bytecode, std::string& error);

struct ShaderPipelineSet {
    ComPtr<ID3D12RootSignature> main_root_sig;
    ComPtr<ID3D12RootSignature> post_root_sig;
    ComPtr<ID3D12RootSignature> water_cull_root_sig;

    ComPtr<ID3D12PipelineState> pso_sky;
    ComPtr<ID3D12PipelineState> pso_sky_refl;
    ComPtr<ID3D12PipelineState> pso_sky_cube_uv;
    ComPtr<ID3D12PipelineState> pso_sky_publish_face;
    ComPtr<ID3D12PipelineState> pso_milky_way;
    ComPtr<ID3D12PipelineState> pso_star_catalog;
    ComPtr<ID3D12PipelineState> pso_star_catalog_refl;
    ComPtr<ID3D12PipelineState> pso_shadow;
    ComPtr<ID3D12PipelineState> pso_pbr;
    ComPtr<ID3D12PipelineState> pso_pbr_refl;
    ComPtr<ID3D12PipelineState> pso_pbr_depth;
    ComPtr<ID3D12PipelineState> pso_pbr_visible;
    ComPtr<ID3D12PipelineState> pso_pbr_visible_color;
    ComPtr<ID3D12PipelineState> pso_pbr_blueprint;
    ComPtr<ID3D12PipelineState> pso_pbr_blueprint_color;
    ComPtr<ID3D12PipelineState> pso_pbr_blueprint_xray;
    ComPtr<ID3D12PipelineState> pso_pbr_blueprint_xray_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_cull;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_cull_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_cull_refl;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_cull_depth;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_cull_visible;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_cull_visible_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_double;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_double_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_double_refl;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_double_depth;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_double_visible;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_double_visible_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_blend_cull;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_blend_cull_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_blend_cull_refl;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_blend_double;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_blend_double_color;
    ComPtr<ID3D12PipelineState> pso_scene_pbr_blend_double_refl;
    ComPtr<ID3D12PipelineState> pso_ocean;
    ComPtr<ID3D12PipelineState> pso_ocean_color;
    ComPtr<ID3D12PipelineState> pso_water_jets;
    ComPtr<ID3D12PipelineState> pso_water_jets_refl;
    ComPtr<ID3D12PipelineState> pso_water_jets_premul;
    ComPtr<ID3D12PipelineState> pso_water_jets_premul_refl;
    ComPtr<ID3D12PipelineState> pso_water_particles;
    ComPtr<ID3D12PipelineState> pso_water_particles_refl;
    ComPtr<ID3D12PipelineState> pso_water_particles_premul;
    ComPtr<ID3D12PipelineState> pso_water_particles_premul_refl;
    ComPtr<ID3D12PipelineState> pso_water_particles_compact;
    ComPtr<ID3D12PipelineState> pso_water_particles_compact_refl;
    ComPtr<ID3D12PipelineState> pso_water_particles_compact_premul;
    ComPtr<ID3D12PipelineState> pso_water_particles_compact_premul_refl;
    ComPtr<ID3D12PipelineState> pso_water_particles_reset;
    ComPtr<ID3D12PipelineState> pso_water_particles_cull;
    ComPtr<ID3D12PipelineState> pso_water_contact;
    ComPtr<ID3D12PipelineState> pso_water_contact_refl;
    ComPtr<ID3D12PipelineState> pso_fx_alpha;
    ComPtr<ID3D12PipelineState> pso_fx_alpha_refl;
    ComPtr<ID3D12PipelineState> pso_fx_gas;
    ComPtr<ID3D12PipelineState> pso_fx_gas_refl;
    ComPtr<ID3D12PipelineState> pso_fx_additive;
    ComPtr<ID3D12PipelineState> pso_fx_additive_refl;
    ComPtr<ID3D12PipelineState> pso_video_wall;
    ComPtr<ID3D12PipelineState> pso_video_wall_refl;
    ComPtr<ID3D12PipelineState> pso_video_wall_depth;
    ComPtr<ID3D12PipelineState> pso_projector_beam;
    ComPtr<ID3D12PipelineState> pso_projector_beam_refl;
    ComPtr<ID3D12PipelineState> pso_drone_mesh;
    ComPtr<ID3D12PipelineState> pso_drone_mesh_refl;
    ComPtr<ID3D12PipelineState> pso_visual_segment;
    ComPtr<ID3D12PipelineState> pso_visual_segment_refl;
    ComPtr<ID3D12PipelineState> pso_laser_fan;
    ComPtr<ID3D12PipelineState> pso_laser_fan_refl;
    ComPtr<ID3D12PipelineState> pso_laser_aperture;
    ComPtr<ID3D12PipelineState> pso_laser_aperture_refl;
    ComPtr<ID3D12PipelineState> pso_laser_surface;
    ComPtr<ID3D12PipelineState> pso_volumetric;
    ComPtr<ID3D12PipelineState> pso_painter_sunrays;
    ComPtr<ID3D12PipelineState> pso_bloom_prefilter;
    ComPtr<ID3D12PipelineState> pso_bloom_blur;
    ComPtr<ID3D12PipelineState> pso_bloom_composite;
    ComPtr<ID3D12PipelineState> pso_fsr_easu;
    ComPtr<ID3D12PipelineState> pso_fsr_rcas;
    ComPtr<ID3D12PipelineState> pso_fsr_easu_sdr;
    ComPtr<ID3D12PipelineState> pso_fsr_rcas_sdr;
    ComPtr<ID3D12PipelineState> pso_tonemap_sdr;
    ComPtr<ID3D12PipelineState> pso_tonemap_hdr;
    ComPtr<ID3D12PipelineState> pso_export_hdr_pq;
    ComPtr<ID3D12PipelineState> pso_preview_hdr_pq;
    ComPtr<ID3D12PipelineState> pso_overlay_3d_sdr;
    ComPtr<ID3D12PipelineState> pso_overlay_3d_hdr;
    ComPtr<ID3D12PipelineState> pso_overlay_2d_sdr;
    ComPtr<ID3D12PipelineState> pso_overlay_2d_hdr;

    bool initialize(Dx12Device& dev, std::string& out_error);
    void shutdown();
};

} // namespace e3d::dx12
