#include "scene/scene_asset_mips.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <new>
#include <utility>

namespace e3d::dx12 {
namespace {

constexpr uint32_t kMaxDimension = 1024; // Match the static scene WIC decoder.
constexpr uint32_t kLinearMax = 16383;

struct SrgbTables {
    std::array<float, 256> linear{};
    std::array<uint8_t, kLinearMax + 1> srgb{};

    SrgbTables() {
        // Build the inverse table from half-step thresholds to avoid pow()
        // in the pixel loop and keep constant colours unchanged across levels.
        auto decode = [](float value) {
            const float v = value / 255.0f;
            return kLinearMax * (v <= 0.04045f ? v / 12.92f : std::pow((v + 0.055f) / 1.055f, 2.4f));
        };
        uint32_t index = 0;
        for (uint32_t c = 0; c < 256; ++c) {
            linear[c] = decode(static_cast<float>(c));
            const float next = decode(static_cast<float>(c) + 0.5f);
            while (index <= kLinearMax && static_cast<float>(index) < next) {
                srgb[index++] = static_cast<uint8_t>(c);
            }
        }
    }
};

uint8_t byte(float x) {
    return static_cast<uint8_t>(std::clamp(x + 0.5f, 0.0f, 255.0f));
}

enum class Filter { Srgb, Normal, Linear };

template<Filter F>
struct Average {
    float x{}, y{}, z{}, a{};

    void add(const uint8_t* pixel, float weight, const SrgbTables& tables) {
        if constexpr (F == Filter::Srgb) {
            x += weight * tables.linear[pixel[0]];
            y += weight * tables.linear[pixel[1]];
            z += weight * tables.linear[pixel[2]];
        } else if constexpr (F == Filter::Linear) {
            x += weight * pixel[0];
            y += weight * pixel[1];
            z += weight * pixel[2];
        } else {
            x += weight * (pixel[0] - 127.5f);
            y += weight * (pixel[1] - 127.5f);
            z += weight * (pixel[2] - 127.5f);
        }
        a += weight * pixel[3];
    }

    void store(uint8_t* pixel, float scale, const SrgbTables& tables) const {
        if constexpr (F == Filter::Srgb) {
            auto encode = [&](float value) {
                return tables.srgb[std::min(kLinearMax, static_cast<uint32_t>(value * scale + 0.5f))];
            };
            pixel[0] = encode(x);
            pixel[1] = encode(y);
            pixel[2] = encode(z);
        } else if constexpr (F == Filter::Linear) {
            pixel[0] = byte(x * scale);
            pixel[1] = byte(y * scale);
            pixel[2] = byte(z * scale);
        } else {
            const float length = std::sqrt(x*x + y*y + z*z);
            if (length * scale < 1.0f) {
                // Opposing unit vectors can cancel to quantisation noise.
                pixel[0] = pixel[1] = 128;
                pixel[2] = 255;
            } else {
                const float factor = 127.5f / length;
                pixel[0] = byte(x * factor + 127.5f);
                pixel[1] = byte(y * factor + 127.5f);
                pixel[2] = byte(z * factor + 127.5f);
            }
        }
        pixel[3] = byte(a * scale);
    }
};

uint32_t half_size(uint32_t size) { return std::max(1u, size >> 1); }

template<Filter F>
bool downsample(const uint8_t* src, uint8_t* dest, uint32_t w, uint32_t h,
                const SrgbTables& tables, const std::function<bool()>& cancelled) {
    const uint32_t dw = half_size(w), dh = half_size(h);
    const bool pairs = (w % 2 == 0 && h % 2 == 0);
    const float scale = 1.0f / static_cast<float>(w * h);
    for (uint32_t y = 0; y < dh; ++y) {
        if ((y % 32 == 0) && cancelled && cancelled()) return false;
        if (pairs) {
            const auto* top = src + y * 2 * w * 4;
            for (uint32_t x = 0; x < dw; ++x, top += 8, dest += 4) {
                Average<F> value;
                value.add(top, 1.0f, tables);
                value.add(top + 4, 1.0f, tables);
                value.add(top + w * 4, 1.0f, tables);
                value.add(top + w * 4 + 4, 1.0f, tables);
                value.store(dest, 0.25f, tables);
            }
            continue;
        }
        // Exact area coverage for odd dimensions and 1xN levels. Express
        // both rectangles in integer units so no edge texel is dropped.
        const uint32_t y0 = y * h, y1 = y0 + h;
        for (uint32_t x = 0; x < dw; ++x, dest += 4) {
            const uint32_t x0 = x * w, x1 = x0 + w;
            Average<F> value;
            for (uint32_t j = y0 / dh; j * dh < y1; ++j) {
                const auto wy = std::min(y1, (j + 1) * dh) - std::max(y0, j * dh);
                for (uint32_t i = x0 / dw; i * dw < x1; ++i) {
                    const auto wx = std::min(x1, (i + 1) * dw) - std::max(x0, i * dw);
                    value.add(src + 4 * (j * w + i), static_cast<float>(wx * wy), tables);
                }
            }
            value.store(dest, scale, tables);
        }
    }
    return true;
}

} // namespace

bool build_scene_texture_mips(std::span<DecodedSceneTexture> textures,
                              const std::function<bool()>& cancelled, size_t budget) {
    if (textures.empty()) return true;
    static const SrgbTables tables;
    for (auto& texture : textures) {
        if (cancelled && cancelled()) return false;
        const auto width = texture.width, height = texture.height;
        if (texture.mip_count > 1) {
            budget -= std::min(budget, texture.mip_rgba8.size());
            continue;
        }
        if (!width || !height || width > kMaxDimension || height > kMaxDimension ||
            texture.rgba8.size() != width * height * 4u) continue;
        const auto count = static_cast<uint16_t>(std::bit_width(width | height));
        size_t bytes = 0;
        for (uint16_t mip = 1; mip < count; ++mip) {
            bytes += 4u * std::max(1u, width >> mip) * std::max(1u, height >> mip);
        }
        if (!bytes || bytes > budget) continue;
        std::vector<uint8_t> chain;
        try {
            chain.resize(bytes);
        } catch (const std::bad_alloc&) {
            return true; // Keep the base textures under memory pressure.
        }
        const auto* src = texture.rgba8.data();
        auto* dest = chain.data();
        uint32_t w = width, h = height;
        const auto reduce = texture.is_srgb ? downsample<Filter::Srgb> :
            (texture.is_linear_data ? downsample<Filter::Linear> : downsample<Filter::Normal>);
        for (uint16_t mip = 1; mip < count; ++mip) {
            if (!reduce(src, dest, w, h, tables, cancelled)) return false;
            src = dest;
            w = half_size(w);
            h = half_size(h);
            dest += w * h * 4;
        }
        texture.mip_rgba8 = std::move(chain);
        texture.mip_count = count;
        budget -= bytes;
    }
    return true;
}

} // namespace e3d::dx12
