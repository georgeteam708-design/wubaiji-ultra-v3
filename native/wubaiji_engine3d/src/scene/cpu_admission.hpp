#pragma once

#include "scene/environment_look.hpp"
#include <nlohmann/json.hpp>

#include <cstdint>
#include <string>
#include <vector>

namespace e3d::dx12 {

/**
 * Pure-CPU validation, native defaults, and device-library catalog loader.
 *
 * Replaces all residual CPU-only metadata/admission calls that previously
 * instantiated the legacy OpenGL 3.3 `engine3d.dll` (`NativeEngine`).
 * Zero GPU / DX12 / GL device allocation is required.
 */
struct SimulationAdmissionSettings {
    uint64_t packet_capacity = 262144;
    double fixed_step_seconds = 1.0 / 120.0;
    uint32_t maximum_ports = 65536;
};

struct CpuAdmissionResult {
    bool ok = false;
    std::string error;
    nlohmann::json summary;
};

/** Exact native defaults matching legacy workspace / look / art / lighting / simulation contracts. */
nlohmann::json native_workspace_defaults_json();

/** Validate EnvironmentArt bounds (replaces legacy e3d_set_environment_look_v2 CPU preflight). */
bool validate_environment_art(const EnvironmentArt& art, std::string& out_error);

/** Validate LightingPolicy / water_source_policy bounds (replaces e3d_set_water_source_candidate_json). */
bool validate_lighting_policy(const LightingPolicy& policy, std::string& out_error);
bool validate_water_source_policy_json(const nlohmann::json& payload, std::string& out_error);

/** Validate simulation capacity & fixed-step bounds (replaces e3d_configure_simulation). */
bool validate_simulation_settings(const SimulationAdmissionSettings& settings, std::string& out_error);

/** Validate complete Workspace / EnvironmentState (replaces e3d_configure_workspace*). */
bool validate_workspace_environment(const EnvironmentState& env, std::string& out_error);

/**
 * Pure-CPU preflight admission for curve layout, device placement, or live control binding.
 * Replaces legacy `admit_main_layout` and `admit_placement_metadata` without GL or DX12 device creation.
 */
CpuAdmissionResult admit_cpu_section(
    const std::string& section,
    const EnvironmentState* env,
    const nlohmann::json& rig_fixtures,
    const std::vector<uint32_t>& domain_universes,
    const SimulationAdmissionSettings& sim_settings,
    const nlohmann::json& payload_json);

/**
 * Load verified visual device-library catalog from `resources/engine3d/verified_visual_registry.json`
 * (and optional `real-device-display-bindings.json` / `whole-rig-installation.json`).
 */
bool load_device_library_catalog(
    const std::string& resource_root,
    const std::string& family_filter,
    nlohmann::json& out_catalog,
    std::string& out_error);

} // namespace e3d::dx12
