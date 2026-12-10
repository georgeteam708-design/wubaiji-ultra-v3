#pragma once

#include "rhi/dx12_device.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace e3d::dx12 {

/* Readback a DX12 2D texture (RGBA8 or RGBA16F) into tightly packed CPU bytes.
   If persistent_staging and persistent_capacity are provided, reuses the READBACK heap buffer across frames. */
bool readback_texture_2d(
    Dx12Device& dev,
    ID3D12Resource* src_texture,
    D3D12_RESOURCE_STATES& src_state,
    uint32_t width,
    uint32_t height,
    DXGI_FORMAT format,
    std::vector<uint8_t>& out_tight_bytes,
    ComPtr<ID3D12Resource>* persistent_staging = nullptr,
    uint64_t* persistent_capacity = nullptr);

/* Convert tight RGBA8 or RGBA16F bytes to RGBA8 PNG bytes using Windows Imaging Component (WIC). */
bool encode_png_rgba8(
    const uint8_t* rgba8,
    uint32_t width,
    uint32_t height,
    std::vector<uint8_t>& out_png);

/* Convert tight RGBA16F bytes (scRGB linear) into sRGB RGBA8 for PNG snapshot. */
void convert_rgba16f_to_rgba8_srgb(
    const uint8_t* rgba16f,
    uint32_t width,
    uint32_t height,
    std::vector<uint8_t>& out_rgba8);

/* Base64 encode & decode + SHA-256 hex digest (Windows CNG BCrypt). */
std::string base64_encode(const uint8_t* data, size_t len);
std::vector<uint8_t> base64_decode(const std::string& b64);
std::string sha256_hex(const uint8_t* data, size_t len);

} // namespace e3d::dx12
