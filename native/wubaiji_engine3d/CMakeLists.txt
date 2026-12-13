cmake_minimum_required(VERSION 3.21)
project(wubaiji_engine3d VERSION 3.0.0 LANGUAGES C CXX)

include(CTest)
include(FetchContent)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT WIN32)
    message(FATAL_ERROR "wubaiji_engine3d requires Windows (DirectX 12 / DXGI 1.6)")
endif()

option(WUBAIJI_DEVELOPER_TRACY "Build the loopback-only developer Tracy profile" OFF)
option(WUBAIJI_ENABLE_SENTRY_NATIVE "Enable Sentry Native crash reporting" ON)
option(WUBAIJI_ENABLE_XESS3 "Enable Intel XeSS 3 SDK integration when SDK headers are present" ON)
set(WUBAIJI_FLATBUFFERS_SOURCE "" CACHE PATH "Optional local Google FlatBuffers source directory")
set(WUBAIJI_OFFLINE_DXC "" CACHE FILEPATH "Optional DXC executable for embedded volumetric PSO")
set(WUBAIJI_OFFLINE_FXC "" CACHE FILEPATH "Optional D3DCompiler library for embedded SM5 shaders")
set(WUBAIJI_OFFLINE_FXC_SHA256 "" CACHE STRING "SHA-256 of the embedded shader build compiler")

# Shared read-only ABI & FlatBuffers contracts owned by native/include and native/schemas
get_filename_component(WUBAIJI_ABI_INCLUDE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../include" ABSOLUTE)
get_filename_component(WUBAIJI_SCHEMA_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../schemas" ABSOLUTE)
set(WUBAIJI_ENGINE3D_SCHEMA "${WUBAIJI_SCHEMA_DIR}/engine3d.fbs")
if(NOT EXISTS "${WUBAIJI_ABI_INCLUDE_DIR}/wubaiji_abi.h")
    message(FATAL_ERROR "Missing C ABI contract header: ${WUBAIJI_ABI_INCLUDE_DIR}/wubaiji_abi.h")
endif()
if(NOT EXISTS "${WUBAIJI_ENGINE3D_SCHEMA}")
    message(FATAL_ERROR "Missing FlatBuffers schema: ${WUBAIJI_ENGINE3D_SCHEMA}")
endif()

# FlatBuffers (Apache-2.0, pinned commit 03fffb25e2d777462b719cb4964249c30b19d58f)
set(FLATBUFFERS_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(FLATBUFFERS_BUILD_FLATLIB OFF CACHE BOOL "" FORCE)
set(FLATBUFFERS_INSTALL OFF CACHE BOOL "" FORCE)
set(FLATBUFFERS_BUILD_FLATC ON CACHE BOOL "" FORCE)
if(NOT TARGET flatc)
    if(WUBAIJI_FLATBUFFERS_SOURCE AND EXISTS "${WUBAIJI_FLATBUFFERS_SOURCE}/CMakeLists.txt")
        add_subdirectory("${WUBAIJI_FLATBUFFERS_SOURCE}" "${CMAKE_CURRENT_BINARY_DIR}/flatbuffers" EXCLUDE_FROM_ALL)
    else()
        FetchContent_Declare(
            flatbuffers
            GIT_REPOSITORY https://github.com/google/flatbuffers.git
            GIT_TAG 03fffb25e2d777462b719cb4964249c30b19d58f
            GIT_SHALLOW FALSE
        )
        FetchContent_MakeAvailable(flatbuffers)
    endif()
endif()

set(WUBAIJI_FB_GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
set(WUBAIJI_FB_GEN_HEADER "${WUBAIJI_FB_GEN_DIR}/engine3d_generated.h")
add_custom_command(
    OUTPUT "${WUBAIJI_FB_GEN_HEADER}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${WUBAIJI_FB_GEN_DIR}"
    COMMAND $<TARGET_FILE:flatc> --cpp --scoped-enums
        -I "${WUBAIJI_SCHEMA_DIR}" -o "${WUBAIJI_FB_GEN_DIR}" "${WUBAIJI_ENGINE3D_SCHEMA}"
    DEPENDS flatc "${WUBAIJI_ENGINE3D_SCHEMA}"
    COMMENT "Generating C++ FlatBuffers wire header from native/schemas/engine3d.fbs"
    VERBATIM
)

# Self-contained MIT/BSD/Apache-2.0 third-party dependencies (ZERO legacy ../engine3d/ references)
set(WUBAIJI_TP "${CMAKE_CURRENT_SOURCE_DIR}/third_party")
set(WUBAIJI_HAS_XESS3_SDK 0)
if(WUBAIJI_ENABLE_XESS3
   AND EXISTS "${WUBAIJI_TP}/xess3/inc/xess/xess.h"
   AND EXISTS "${WUBAIJI_TP}/xess3/inc/xess_fg/xefg_swapchain.h"
   AND EXISTS "${WUBAIJI_TP}/xess3/inc/xell/xell.h")
    set(WUBAIJI_HAS_XESS3_SDK 1)
else()
    if(NOT WUBAIJI_ENABLE_XESS3)
        message(STATUS "wubaiji_engine3d: Intel XeSS 3 SDK disabled via WUBAIJI_ENABLE_XESS3=OFF; building OSS mode (DX12 + AMD FSR 3)")
    else()
        message(STATUS "wubaiji_engine3d: Intel XeSS 3 SDK not present under third_party/xess3/; building OSS mode (DX12 + AMD FSR 3)")
    endif()
endif()
set(WUBAIJI_IMGUI "${WUBAIJI_TP}/dear-imgui-1.93.0")
set(WUBAIJI_IMPLOT "${WUBAIJI_TP}/implot-1.1")
set(WUBAIJI_IMGUIZMO "${WUBAIJI_TP}/imguizmo-1.10")
set(WUBAIJI_IMGUI_DX12_SOURCE "${WUBAIJI_IMGUI}/backends/imgui_impl_dx12.cpp")
set(WUBAIJI_IMGUI_DX12_BACKEND "${WUBAIJI_IMGUI_DX12_SOURCE}")
if(WUBAIJI_OFFLINE_FXC)
    set(WUBAIJI_IMGUI_DX12_BACKEND "${WUBAIJI_IMGUI}/backends/imgui_impl_dx12_qascade.cpp")
endif()

add_library(wubaiji_engine3d_hud STATIC
    src/render/viewport_hud.cpp
    src/render/viewport_axis_gizmo.cpp
    src/render/viewport_view_cube.cpp
    ${WUBAIJI_IMGUI}/imgui.cpp
    ${WUBAIJI_IMGUI}/imgui_draw.cpp
    ${WUBAIJI_IMGUI}/imgui_tables.cpp
    ${WUBAIJI_IMGUI}/imgui_widgets.cpp
    ${WUBAIJI_IMGUI_DX12_BACKEND}
    ${WUBAIJI_IMPLOT}/implot.cpp
    ${WUBAIJI_IMPLOT}/implot_items.cpp
    ${WUBAIJI_IMGUIZMO}/ImGuizmo_qascade.cpp
)
target_include_directories(wubaiji_engine3d_hud PRIVATE
    src
    ${WUBAIJI_IMGUI}
    ${WUBAIJI_IMGUI}/backends
    ${WUBAIJI_IMPLOT}
    ${WUBAIJI_IMGUIZMO}
    ${WUBAIJI_TP}/glm
    ${WUBAIJI_TP}/nlohmann/include
)
target_compile_definitions(wubaiji_engine3d_hud PRIVATE
    IMGUI_USER_CONFIG="render/viewport_imgui_config.hpp" NOMINMAX WIN32_LEAN_AND_MEAN
)
if(MSVC)
    target_compile_options(wubaiji_engine3d_hud PRIVATE /EHsc /utf-8 /O2 /Zi)
endif()

add_library(wubaiji_engine3d_ufbx STATIC ${WUBAIJI_TP}/ufbx-0.23.1/ufbx.c)
target_include_directories(wubaiji_engine3d_ufbx SYSTEM PUBLIC ${WUBAIJI_TP}/ufbx-0.23.1)
target_compile_features(wubaiji_engine3d_ufbx PRIVATE c_std_99)
if(MSVC)
    target_compile_definitions(wubaiji_engine3d_ufbx PRIVATE _CRT_SECURE_NO_WARNINGS)
endif()

add_library(wubaiji_engine3d_core STATIC
    src/core/platform_intel.cpp
    src/dmx/rig_decoder.cpp
    src/dmx/nozzle_screensaver.cpp
    src/formats/show_package.cpp
    src/scene/cpu_admission.cpp
    src/scene/environment_look.cpp
    src/scene/model_loader.cpp
    src/scene/model_lod_sidecars.cpp
    ${WUBAIJI_TP}/meshoptimizer-v1.0/indexgenerator.cpp
    ${WUBAIJI_TP}/meshoptimizer-v1.0/simplifier.cpp
    src/scene/airburst_cap_mesh.cpp
    src/scene/ocean_level.cpp
    src/scene/ocean_spectrum.cpp
    src/scene/scene_assets.cpp
    src/scene/scene_asset_mips.cpp
    src/scene/scene_asset_fbx.cpp
    src/scene/programme_visual_sources.cpp
    src/scene/programme_visual_sources_v2.cpp
    src/render/drone_airframe_mesh.cpp
    src/render/video_gpu_transfer.cpp
    src/render/video_player_dx12.cpp
    src/render/video_projection_pass.cpp
    src/scene/takram_cloud_cascades.cpp
    src/scene/water_contact.cpp
    src/scene/water_particle_field.cpp
    src/scene/water_simulation.cpp
    src/interaction/camera_navigator.cpp
    src/interaction/cad_blueprint.cpp
    src/interaction/gizmo_controller.cpp
    src/rhi/dx12_device.cpp
    src/rhi/dx12_memory.cpp
    src/rhi/dx12_swapchain.cpp
    src/rhi/dx12_shaders.cpp
    src/rhi/atmosphere_luts.cpp
    src/rhi/upscaler_xess.cpp
    src/rhi/fsr3_frame_generation.cpp
    src/rhi/xess_fg_pipeline.cpp
    src/render/capture_export.cpp
    src/render/night_star_catalog.cpp
    src/render/dx12_renderer.cpp
    src/render/ocean_refraction.cpp
    src/render/ocean_spectrum_renderer.cpp
    src/render/precipitation_pass.cpp
    src/render/sky_reflection_atlas.cpp
    src/render/smaa_pass.cpp
    src/render/takram_cloud_cube.cpp
    src/render/takram_cloud_view.cpp
    src/render/takram_sky_aurora.cpp
    src/render/takram_cloud_resources.cpp
    src/render/takram_cloud_shadow.cpp
    src/render/water_impact_field.cpp
    src/api/engine_session.cpp
    src/api/wire_bridge.cpp
    "${WUBAIJI_FB_GEN_HEADER}"
)

if(WUBAIJI_OFFLINE_DXC)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    get_filename_component(volume_dxc_dir "${WUBAIJI_OFFLINE_DXC}" DIRECTORY)
    set(volume_dxc_dependencies "${WUBAIJI_OFFLINE_DXC}"
        "${volume_dxc_dir}/dxcompiler.dll" "${volume_dxc_dir}/dxil.dll")
    foreach(tool IN LISTS volume_dxc_dependencies)
        if(NOT EXISTS "${tool}")
            message(FATAL_ERROR "Missing offline DXC tool: ${tool}")
        endif()
    endforeach()
    set(volume_source "${CMAKE_CURRENT_SOURCE_DIR}/src/rhi/dx12_shaders.cpp")
    set(volume_display "${CMAKE_CURRENT_SOURCE_DIR}/src/render/display_hdr_hlsl.hpp")
    set(volume_script "${CMAKE_CURRENT_SOURCE_DIR}/cmake/compile_volume_dxil.py")
    set(volume_output "${CMAKE_CURRENT_BINARY_DIR}/offline-volume")
    set(volume_header "${volume_output}/volume_dxil.generated.hpp")
    add_custom_command(OUTPUT "${volume_header}"
        BYPRODUCTS "${volume_output}/vs_volumetric.dxil" "${volume_output}/ps_volumetric.dxil"
                   "${volume_output}/ps_volumetric_gather.dxil" "${volume_output}/volume-gather.hlsl"
                   "${volume_output}/volume.hlsl" "${volume_output}/volume-dxil.json"
        COMMAND "${Python3_EXECUTABLE}" "${volume_script}" "${WUBAIJI_OFFLINE_DXC}"
                "${volume_display}" "${volume_source}" "${volume_output}"
        DEPENDS "${volume_script}" "${volume_source}" "${volume_display}" ${volume_dxc_dependencies}
        COMMENT "Compiling signed volumetric VS/PS DXIL"
        VERBATIM
    )
    target_sources(wubaiji_engine3d_core PRIVATE "${volume_header}")
    set_property(SOURCE "${volume_source}" APPEND PROPERTY COMPILE_DEFINITIONS E3D_DX12_OFFLINE_VOLUME)
    set_property(SOURCE "${volume_source}" APPEND PROPERTY INCLUDE_DIRECTORIES "${volume_output}")
endif()

if(WUBAIJI_OFFLINE_FXC OR WUBAIJI_OFFLINE_FXC_SHA256)
    if(NOT EXISTS "${WUBAIJI_OFFLINE_FXC}" OR NOT WUBAIJI_OFFLINE_FXC_SHA256)
        message(FATAL_ERROR "Offline FXC needs an existing compiler DLL and its pinned SHA-256")
    endif()
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    set(dxbc_source "${CMAKE_CURRENT_SOURCE_DIR}/src")
    set(dxbc_core "${dxbc_source}/rhi/dx12_shaders.cpp")
    set(dxbc_hud "${WUBAIJI_IMGUI_DX12_BACKEND}")
    set(dxbc_script "${CMAKE_CURRENT_SOURCE_DIR}/cmake/generate_offline_dxbc.py")
    set(dxbc_inventory "${CMAKE_CURRENT_SOURCE_DIR}/cmake/shader_inventory.py")
    set(dxbc_output "${CMAKE_CURRENT_BINARY_DIR}/offline-dxbc")
    set(dxbc_header "${dxbc_output}/embedded_dxbc.generated.hpp")
    set(dxbc_hud_header "${dxbc_output}/embedded_imgui.generated.hpp")
    set(dxbc_inputs
        "${dxbc_core}" "${dxbc_hud}" "${WUBAIJI_IMGUI_DX12_SOURCE}"
        "${dxbc_source}/rhi/night_sky_shader.hpp"
        "${dxbc_source}/rhi/video_projector_shaders.hpp"
        "${dxbc_source}/rhi/water_particle_shader.hpp"
        "${dxbc_source}/render/display_hdr_hlsl.hpp"
        "${dxbc_source}/render/sky_reflection_cubeuv.hpp"
        "${dxbc_source}/render/sky_reflection_atlas.cpp"
        "${dxbc_source}/render/takram_cloud_cube.cpp"
        "${dxbc_source}/render/takram_cloud_resources.cpp"
        "${dxbc_source}/render/takram_cloud_media_hlsl.hpp"
        "${dxbc_source}/render/takram_cloud_shadow.cpp"
        "${dxbc_source}/render/takram_sky_aurora.cpp"
        "${dxbc_source}/render/ocean_spectrum_kernels.hpp"
        "${dxbc_source}/render/water_impact_field.cpp"
        "${dxbc_source}/render/takram_cloud_cube_hlsl.hpp"
        "${dxbc_source}/render/takram_cloud_view_hlsl.hpp"
        "${dxbc_source}/render/precipitation_shaders.hpp"
        "${dxbc_source}/render/smaa_shaders.hpp"
    )
    add_custom_command(OUTPUT "${dxbc_header}" "${dxbc_hud_header}"
        BYPRODUCTS "${dxbc_output}/embedded_dxbc.json"
        COMMAND "${Python3_EXECUTABLE}" "${dxbc_script}" --out "${dxbc_output}"
                --compiler "${WUBAIJI_OFFLINE_FXC}" --compiler-sha256 "${WUBAIJI_OFFLINE_FXC_SHA256}"
        DEPENDS "${dxbc_script}" "${dxbc_inventory}" "${WUBAIJI_OFFLINE_FXC}" ${dxbc_inputs}
        COMMENT "Compiling embedded FXC engine and ImGui shaders"
        VERBATIM
    )
    add_custom_target(wubaiji_engine3d_offline_dxbc DEPENDS "${dxbc_header}" "${dxbc_hud_header}")
    add_dependencies(wubaiji_engine3d_core wubaiji_engine3d_offline_dxbc)
    add_dependencies(wubaiji_engine3d_hud wubaiji_engine3d_offline_dxbc)
    foreach(source IN ITEMS "${dxbc_core}" "${dxbc_hud}")
        set_property(SOURCE "${source}" APPEND PROPERTY COMPILE_DEFINITIONS E3D_DX12_EMBED_DXBC)
        set_property(SOURCE "${source}" APPEND PROPERTY INCLUDE_DIRECTORIES "${dxbc_output}")
    endforeach()
endif()

target_include_directories(wubaiji_engine3d_core
    PUBLIC
        "${WUBAIJI_ABI_INCLUDE_DIR}"
        "${CMAKE_CURRENT_SOURCE_DIR}/src"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/formats"
        "${WUBAIJI_FB_GEN_DIR}"
)
if(WUBAIJI_HAS_XESS3_SDK)
    target_include_directories(wubaiji_engine3d_core SYSTEM PUBLIC "${WUBAIJI_TP}/xess3/inc")
endif()
target_compile_definitions(wubaiji_engine3d_core PUBLIC WUBAIJI_HAS_XESS3_SDK=${WUBAIJI_HAS_XESS3_SDK})
target_include_directories(wubaiji_engine3d_core SYSTEM PUBLIC
    "${WUBAIJI_TP}/meshoptimizer-v1.0"
    "${WUBAIJI_TP}/nlohmann/include"
    "${WUBAIJI_TP}/glm"
    "${WUBAIJI_TP}/cgltf"
    "${WUBAIJI_TP}/stb_image"
)
target_include_directories(wubaiji_engine3d_core SYSTEM PRIVATE
    "${WUBAIJI_TP}/fidelityfx-sdk-1.1.4/include"
)

target_link_libraries(wubaiji_engine3d_core PUBLIC
    FlatBuffers::FlatBuffers
    d3d12
    d3d11
    dxgi
    d3dcompiler
    mfplat
    mfreadwrite
    mfuuid
    dwmapi
    dxguid
    windowscodecs
    ole32
    bcrypt
    user32
    gdi32
)
target_link_libraries(wubaiji_engine3d_core PRIVATE wubaiji_engine3d_hud wubaiji_engine3d_ufbx)

if(MSVC)
    target_compile_options(wubaiji_engine3d_core PUBLIC /EHsc)
    target_compile_options(wubaiji_engine3d_core PRIVATE /W4 /utf-8 /arch:AVX2 /O2 /Zi)
    target_compile_definitions(wubaiji_engine3d_core PRIVATE
        _CRT_SECURE_NO_WARNINGS NOMINMAX WIN32_LEAN_AND_MEAN
        _SILENCE_CXX20_U8PATH_DEPRECATION_WARNING
        $<$<CONFIG:Release>:NDEBUG>)
    set_source_files_properties(${WUBAIJI_TP}/meshoptimizer-v1.0/simplifier.cpp PROPERTIES COMPILE_OPTIONS /fp:strict)
endif()

set(TRACY_ENABLE ${WUBAIJI_DEVELOPER_TRACY} CACHE BOOL "Enable Tracy profiling" FORCE)
message(STATUS "wubaiji_engine3d developer Tracy profile: ${WUBAIJI_DEVELOPER_TRACY}")
if(WUBAIJI_DEVELOPER_TRACY)
    set(TRACY_ON_DEMAND ON CACHE BOOL "On-demand Tracy profiling" FORCE)
    set(TRACY_ONLY_LOCALHOST ON CACHE BOOL "Bind Tracy to the loopback interface" FORCE)
    set(TRACY_NO_BROADCAST ON CACHE BOOL "Disable Tracy UDP discovery" FORCE)
    set(TRACY_STATIC ON CACHE BOOL "Build Tracy as a static library" FORCE)
    set(TRACY_NO_CRASH_HANDLER ON CACHE BOOL "Disable Tracy built-in crash handler" FORCE)
    set(TRACY_CLIENT_PYTHON OFF CACHE BOOL "Disable Tracy python client" FORCE)
    add_subdirectory("${WUBAIJI_TP}/tracy" "${CMAKE_CURRENT_BINARY_DIR}/tracy_build" EXCLUDE_FROM_ALL)
    if(MSVC)
        target_compile_options(TracyClient PRIVATE /W0 /Zi /EHsc $<$<CONFIG:Release>:/O2>)
        target_compile_definitions(TracyClient PRIVATE $<$<CONFIG:Release>:NDEBUG>)
    endif()
    target_link_libraries(wubaiji_engine3d_core PUBLIC Tracy::TracyClient ws2_32 dbghelp)
    target_compile_definitions(wubaiji_engine3d_core PUBLIC QASCADE_ENABLE_TRACY=1)
endif()

add_library(wubaiji_engine3d SHARED
    src/api/c_api.cpp
    src/core/native_diagnostics.cpp
)
target_include_directories(wubaiji_engine3d PUBLIC "${WUBAIJI_ABI_INCLUDE_DIR}")
target_link_libraries(wubaiji_engine3d PRIVATE wubaiji_engine3d_core dbghelp)
target_compile_definitions(wubaiji_engine3d PRIVATE WUBAIJI_DX12_BUILD)

if(WUBAIJI_ENABLE_SENTRY_NATIVE)
    set(SENTRY_BUILD_SHARED_LIBS OFF CACHE BOOL "Build sentry statically" FORCE)
    set(SENTRY_BACKEND "inproc" CACHE STRING "Sentry crash backend" FORCE)
    set(SENTRY_TRANSPORT "none" CACHE STRING "Sentry offline transport" FORCE)
    set(SENTRY_SCREENSHOT "none" CACHE STRING "Disable automatic desktop screenshots" FORCE)
    set(SENTRY_BUILD_TESTS OFF CACHE BOOL "" FORCE)
    set(SENTRY_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
    set(SENTRY_ENABLE_INSTALL OFF CACHE BOOL "" FORCE)
    add_subdirectory("${WUBAIJI_TP}/sentry-native" "${CMAKE_CURRENT_BINARY_DIR}/sentry_build" EXCLUDE_FROM_ALL)
    if(MSVC)
        target_compile_options(sentry PRIVATE /W0 /Zi $<$<CONFIG:Release>:/O2>)
        target_compile_definitions(sentry PRIVATE $<$<CONFIG:Release>:NDEBUG>)
    endif()
    target_link_libraries(wubaiji_engine3d PRIVATE sentry::sentry)
    target_compile_definitions(wubaiji_engine3d PRIVATE QASCADE_ENABLE_SENTRY_NATIVE=1)
endif()

set(WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR "${CMAKE_CURRENT_BINARY_DIR}/bin" CACHE PATH
    "Folder for the built wubaiji_engine3d DLL")
set_target_properties(wubaiji_engine3d PROPERTIES
    PREFIX ""
    RUNTIME_OUTPUT_DIRECTORY "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_RELEASE "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_RELWITHDEBINFO "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    RUNTIME_OUTPUT_DIRECTORY_DEBUG "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    PDB_OUTPUT_DIRECTORY "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    PDB_OUTPUT_DIRECTORY_RELEASE "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    PDB_OUTPUT_DIRECTORY_RELWITHDEBINFO "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
    PDB_OUTPUT_DIRECTORY_DEBUG "${WUBAIJI_ENGINE3D_RUNTIME_OUTPUT_DIR}"
)
if(MSVC)
    target_compile_options(wubaiji_engine3d PRIVATE /W4 /utf-8 /arch:AVX2 /O2 /Zi)
    target_compile_definitions(wubaiji_engine3d PRIVATE
        _CRT_SECURE_NO_WARNINGS NOMINMAX WIN32_LEAN_AND_MEAN $<$<CONFIG:Release>:NDEBUG>)
    target_link_options(wubaiji_engine3d PRIVATE /DEBUG /OPT:REF /OPT:ICF)
endif()
add_custom_command(TARGET wubaiji_engine3d POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E copy_if_different
        "$<TARGET_FILE:wubaiji_engine3d>"
        "${CMAKE_CURRENT_BINARY_DIR}/$<TARGET_FILE_NAME:wubaiji_engine3d>"
    COMMAND ${CMAKE_COMMAND} -E copy_if_different
        "$<TARGET_PDB_FILE:wubaiji_engine3d>"
        "${CMAKE_CURRENT_BINARY_DIR}/$<TARGET_PDB_FILE_NAME:wubaiji_engine3d>"
)

if(BUILD_TESTING)
    get_filename_component(WUBAIJI_REPO_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../.." ABSOLUTE)

    add_executable(test_dx12_control_presentation_receipts tests/test_dx12_control_presentation_receipts.cpp)
    target_include_directories(test_dx12_control_presentation_receipts PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
    if(MSVC)
        target_compile_options(test_dx12_control_presentation_receipts PRIVATE /W4 /utf-8 /EHsc)
    endif()
    add_test(NAME dx12_control_presentation_receipts COMMAND test_dx12_control_presentation_receipts)

    add_executable(test_dx12_core_cpu tests/test_dx12_core_cpu.cpp)
    target_link_libraries(test_dx12_core_cpu PRIVATE wubaiji_engine3d_core)
    if(MSVC)
        target_compile_options(test_dx12_core_cpu PRIVATE /W4 /utf-8)
    endif()
    add_test(NAME dx12_core_cpu COMMAND test_dx12_core_cpu WORKING_DIRECTORY "${WUBAIJI_REPO_ROOT}")

    add_executable(test_dx12_scene_fbx tests/test_dx12_scene_fbx.cpp)
    target_link_libraries(test_dx12_scene_fbx PRIVATE wubaiji_engine3d_core)
    add_test(NAME dx12_scene_fbx COMMAND test_dx12_scene_fbx
        "${CMAKE_CURRENT_SOURCE_DIR}/tests/fixtures/crate_lamp.fbx")

    add_executable(test_dx12_scene_mips tests/test_dx12_scene_mips.cpp)
    target_link_libraries(test_dx12_scene_mips PRIVATE wubaiji_engine3d_core)
    add_test(NAME dx12_scene_mips COMMAND test_dx12_scene_mips)

    add_executable(test_dx12_ocean_spectrum tests/test_dx12_ocean_spectrum.cpp)
    target_link_libraries(test_dx12_ocean_spectrum PRIVATE wubaiji_engine3d_core)
    add_test(NAME dx12_ocean_spectrum COMMAND test_dx12_ocean_spectrum)

    add_executable(test_dx12_swapchain_rtvs tests/test_dx12_swapchain_rtvs.cpp)
    target_link_libraries(test_dx12_swapchain_rtvs PRIVATE wubaiji_engine3d_core)
    add_test(NAME dx12_swapchain_rtvs COMMAND test_dx12_swapchain_rtvs)

    add_executable(test_wubaiji_abi_wire tests/test_wubaiji_abi_wire.cpp)
    target_link_libraries(test_wubaiji_abi_wire PRIVATE wubaiji_engine3d wubaiji_engine3d_core dbghelp)
    if(MSVC)
        target_compile_options(test_wubaiji_abi_wire PRIVATE /W4 /utf-8)
    endif()
    add_test(NAME wubaiji_abi_wire COMMAND test_wubaiji_abi_wire WORKING_DIRECTORY "${WUBAIJI_REPO_ROOT}")

    if(WUBAIJI_HAS_XESS3_SDK)
        add_executable(test_xess3_fg_abi tests/test_xess3_fg_abi.cpp)
        target_link_libraries(test_xess3_fg_abi PRIVATE wubaiji_engine3d_core)
        if(MSVC)
            target_compile_options(test_xess3_fg_abi PRIVATE /W4 /utf-8)
        endif()
        add_test(NAME xess3_fg_abi COMMAND test_xess3_fg_abi WORKING_DIRECTORY "${WUBAIJI_REPO_ROOT}")
    endif()

    add_executable(test_fsr3_offscreen tests/test_fsr3_offscreen.cpp)
    target_link_libraries(test_fsr3_offscreen PRIVATE wubaiji_engine3d_core)
    if(MSVC)
        target_compile_options(test_fsr3_offscreen PRIVATE /W4 /utf-8)
    endif()
    add_test(NAME fsr3_offscreen COMMAND test_fsr3_offscreen WORKING_DIRECTORY "${WUBAIJI_REPO_ROOT}")

    add_executable(bench_dx12_perf tests/bench_dx12_perf.cpp)
    target_link_libraries(bench_dx12_perf PRIVATE wubaiji_engine3d_core)
    if(MSVC)
        target_compile_options(bench_dx12_perf PRIVATE /W4 /utf-8 /O2)
    endif()
    add_test(NAME dx12_perf_bench COMMAND bench_dx12_perf)

    add_executable(test_dx12_diagnostics tests/test_dx12_diagnostics.cpp)
    target_link_libraries(test_dx12_diagnostics PRIVATE wubaiji_engine3d)
    target_compile_definitions(test_dx12_diagnostics PRIVATE E3D_EXPECT_TRACY=$<BOOL:${WUBAIJI_DEVELOPER_TRACY}>)
    target_include_directories(test_dx12_diagnostics PRIVATE
        "${WUBAIJI_ABI_INCLUDE_DIR}"
        "${WUBAIJI_TP}/nlohmann/include"
    )
    if(MSVC)
        target_compile_options(test_dx12_diagnostics PRIVATE /W4 /utf-8)
    endif()
    add_test(NAME dx12_diagnostics COMMAND test_dx12_diagnostics)
    add_test(NAME dx12_tracy_bridge COMMAND test_dx12_diagnostics --tracy-bridge-only)
endif()

if(NOT WUBAIJI_DEVELOPER_TRACY)
    install(TARGETS wubaiji_engine3d
        RUNTIME DESTINATION native/wubaiji_engine3d/bin
        COMPONENT wubaiji_engine3d_app
    )
endif()
