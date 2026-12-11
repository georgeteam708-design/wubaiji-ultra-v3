#include "render/capture_export.hpp"
#include "rhi/dx12_memory.hpp"

#include <bcrypt.h>
#include <DirectXPackedVector.h>
#include <objbase.h>
#include <wincodec.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace e3d::dx12 {
namespace {

uint32_t bytes_per_pixel(DXGI_FORMAT fmt) {
    switch (fmt) {
        case DXGI_FORMAT_R16G16B16A16_FLOAT:
        case DXGI_FORMAT_R16G16B16A16_UINT: return 8;
        case DXGI_FORMAT_R32G32B32A32_FLOAT: return 16;
        case DXGI_FORMAT_R10G10B10A2_UNORM:
        default: return 4;
    }
}

uint32_t align_256(uint32_t v) {
    return (v + 255u) & ~255u;
}

} // namespace

bool readback_texture_2d(
    Dx12Device& dev,
    ID3D12Resource* src_texture,
    D3D12_RESOURCE_STATES& src_state,
    uint32_t width,
    uint32_t height,
    DXGI_FORMAT format,
    std::vector<uint8_t>& out_tight_bytes,
    ComPtr<ID3D12Resource>* persistent_staging,
    uint64_t* persistent_capacity) {
    if (!src_texture || width == 0 || height == 0) return false;
    const uint32_t bpp = bytes_per_pixel(format);
    const uint32_t row_bytes = width * bpp;
    const uint32_t row_pitch = align_256(row_bytes);
    const uint64_t total_bytes = static_cast<uint64_t>(row_pitch) * height;

    ComPtr<ID3D12Resource> local_staging;
    ComPtr<ID3D12Resource>& staging = persistent_staging ? *persistent_staging : local_staging;
    const uint64_t cur_cap = (persistent_staging && persistent_capacity) ? *persistent_capacity : 0ull;

    if (!staging || cur_cap < total_bytes) {
        staging.Reset();
        D3D12_HEAP_PROPERTIES hp{};
        hp.Type = D3D12_HEAP_TYPE_READBACK;
        D3D12_RESOURCE_DESC bd{};
        bd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        bd.Width = total_bytes;
        bd.Height = 1;
        bd.DepthOrArraySize = 1;
        bd.MipLevels = 1;
        bd.SampleDesc.Count = 1;
        bd.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;

        if (FAILED(dev.device()->CreateCommittedResource(&hp, D3D12_HEAP_FLAG_NONE, &bd,
                                                         D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&staging)))) {
            if (persistent_capacity) *persistent_capacity = 0;
            return false;
        }
        if (persistent_capacity) *persistent_capacity = total_bytes;
    }

    const D3D12_RESOURCE_STATES orig_state = src_state;
    const bool ok = dev.execute_immediate([&](ID3D12GraphicsCommandList* cmd) {
        transition_resource(cmd, src_texture, src_state, D3D12_RESOURCE_STATE_COPY_SOURCE);
        D3D12_TEXTURE_COPY_LOCATION src_loc{};
        src_loc.pResource = src_texture;
        src_loc.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        src_loc.SubresourceIndex = 0;

        D3D12_TEXTURE_COPY_LOCATION dst_loc{};
        dst_loc.pResource = staging.Get();
        dst_loc.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        dst_loc.PlacedFootprint.Offset = 0;
        dst_loc.PlacedFootprint.Footprint.Format = format;
        dst_loc.PlacedFootprint.Footprint.Width = width;
        dst_loc.PlacedFootprint.Footprint.Height = height;
        dst_loc.PlacedFootprint.Footprint.Depth = 1;
        dst_loc.PlacedFootprint.Footprint.RowPitch = row_pitch;

        cmd->CopyTextureRegion(&dst_loc, 0, 0, 0, &src_loc, nullptr);
        transition_resource(cmd, src_texture, src_state, orig_state);
    });
    if (!ok) return false;

    uint8_t* mapped = nullptr;
    D3D12_RANGE range{0, static_cast<SIZE_T>(total_bytes)};
    if (FAILED(staging->Map(0, &range, reinterpret_cast<void**>(&mapped)))) return false;

    out_tight_bytes.resize(static_cast<size_t>(row_bytes) * height);
    for (uint32_t y = 0; y < height; ++y) {
        std::memcpy(out_tight_bytes.data() + static_cast<size_t>(y) * row_bytes,
                    mapped + static_cast<size_t>(y) * row_pitch,
                    row_bytes);
    }
    D3D12_RANGE written{0, 0};
    staging->Unmap(0, &written);
    return true;
}

void convert_rgba16f_to_rgba8_srgb(
    const uint8_t* rgba16f,
    uint32_t width,
    uint32_t height,
    std::vector<uint8_t>& out_rgba8) {
    const size_t pixels = static_cast<size_t>(width) * height;
    out_rgba8.resize(pixels * 4);
    const auto* halves = reinterpret_cast<const DirectX::PackedVector::HALF*>(rgba16f);
    for (size_t i = 0; i < pixels; ++i) {
        for (int c = 0; c < 3; ++c) {
            float v = DirectX::PackedVector::XMConvertHalfToFloat(halves[i * 4 + c]);
            v = std::clamp(v, 0.0f, 1.0f);
            const float s = (v <= 0.0031308f) ? (v * 12.92f) : (1.055f * std::pow(v, 1.0f / 2.4f) - 0.055f);
            out_rgba8[i * 4 + c] = static_cast<uint8_t>(std::clamp(s * 255.0f + 0.5f, 0.0f, 255.0f));
        }
        out_rgba8[i * 4 + 3] = 255u;
    }
}

bool encode_png_rgba8(
    const uint8_t* rgba8,
    uint32_t width,
    uint32_t height,
    std::vector<uint8_t>& out_png) {
    if (!rgba8 || width == 0 || height == 0) return false;
    const HRESULT co_hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const bool did_init = SUCCEEDED(co_hr);

    bool ok = false;
    do {
        ComPtr<IWICImagingFactory> factory;
        if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&factory)))) break;

        ComPtr<IStream> mem_stream;
        if (FAILED(CreateStreamOnHGlobal(nullptr, TRUE, &mem_stream))) break;

        ComPtr<IWICBitmapEncoder> encoder;
        if (FAILED(factory->CreateEncoder(GUID_ContainerFormatPng, nullptr, &encoder))) break;
        if (FAILED(encoder->Initialize(mem_stream.Get(), WICBitmapEncoderNoCache))) break;

        ComPtr<IWICBitmapFrameEncode> frame;
        if (FAILED(encoder->CreateNewFrame(&frame, nullptr))) break;
        if (FAILED(frame->Initialize(nullptr))) break;
        if (FAILED(frame->SetSize(width, height))) break;
        WICPixelFormatGUID fmt = GUID_WICPixelFormat32bppRGBA;
        if (FAILED(frame->SetPixelFormat(&fmt))) break;

        std::vector<uint8_t> temp;
        const uint8_t* src = rgba8;
        if (fmt == GUID_WICPixelFormat32bppBGRA) {
            temp.resize(static_cast<size_t>(width) * height * 4);
            for (size_t i = 0; i < static_cast<size_t>(width) * height; ++i) {
                temp[i * 4 + 0] = rgba8[i * 4 + 2];
                temp[i * 4 + 1] = rgba8[i * 4 + 1];
                temp[i * 4 + 2] = rgba8[i * 4 + 0];
                temp[i * 4 + 3] = rgba8[i * 4 + 3];
            }
            src = temp.data();
        }
        if (FAILED(frame->WritePixels(height, width * 4, width * height * 4, const_cast<BYTE*>(src)))) break;
        if (FAILED(frame->Commit())) break;
        if (FAILED(encoder->Commit())) break;

        STATSTG stat{};
        if (FAILED(mem_stream->Stat(&stat, STATFLAG_NONAME))) break;
        const size_t png_len = static_cast<size_t>(stat.cbSize.QuadPart);
        LARGE_INTEGER zero{};
        mem_stream->Seek(zero, STREAM_SEEK_SET, nullptr);
        out_png.resize(png_len);
        ULONG read_n = 0;
        if (FAILED(mem_stream->Read(out_png.data(), static_cast<ULONG>(png_len), &read_n)) || read_n != png_len) break;
        ok = true;
    } while (false);

    if (did_init) CoUninitialize();
    return ok;
}

std::string base64_encode(const uint8_t* data, size_t len) {
    static constexpr char kTab[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((len + 2) / 3) * 4);
    for (size_t i = 0; i < len; i += 3) {
        const uint32_t v = (static_cast<uint32_t>(data[i]) << 16) |
                           (i + 1 < len ? (static_cast<uint32_t>(data[i + 1]) << 8) : 0u) |
                           (i + 2 < len ? static_cast<uint32_t>(data[i + 2]) : 0u);
        out.push_back(kTab[(v >> 18) & 63u]);
        out.push_back(kTab[(v >> 12) & 63u]);
        out.push_back(i + 1 < len ? kTab[(v >> 6) & 63u] : '=');
        out.push_back(i + 2 < len ? kTab[v & 63u] : '=');
    }
    return out;
}

std::vector<uint8_t> base64_decode(const std::string& b64) {
    static const auto dec = []() {
        std::array<int8_t, 256> t{};
        t.fill(-1);
        const char* chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
        for (int i = 0; i < 64; ++i) t[static_cast<uint8_t>(chars[i])] = static_cast<int8_t>(i);
        return t;
    }();
    std::vector<uint8_t> out;
    out.reserve((b64.size() * 3) / 4);
    uint32_t val = 0;
    int bits = -8;
    for (unsigned char c : b64) {
        if (c == '=') break;
        const int8_t d = dec[c];
        if (d < 0) continue;
        val = (val << 6) | static_cast<uint32_t>(d);
        bits += 6;
        if (bits >= 0) {
            out.push_back(static_cast<uint8_t>((val >> bits) & 0xFFu));
            bits -= 8;
        }
    }
    return out;
}

std::string sha256_hex(const uint8_t* data, size_t len) {
    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    uint8_t digest[32]{};
    if (SUCCEEDED(BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0))) {
        if (SUCCEEDED(BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0))) {
            BCryptHashData(hash, const_cast<PUCHAR>(data), static_cast<ULONG>(len), 0);
            BCryptFinishHash(hash, digest, sizeof(digest), 0);
            BCryptDestroyHash(hash);
        }
        BCryptCloseAlgorithmProvider(alg, 0);
    }
    char hex[65]{};
    for (int i = 0; i < 32; ++i) {
        std::snprintf(hex + i * 2, 3, "%02x", digest[i]);
    }
    return std::string(hex, 64);
}

} // namespace e3d::dx12
