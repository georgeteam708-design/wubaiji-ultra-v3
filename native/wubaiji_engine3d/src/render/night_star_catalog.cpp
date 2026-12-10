#include "render/night_star_catalog.hpp"

#include "core/math_types.hpp"

#include <algorithm>
#include <array>
#include <fstream>

namespace e3d::dx12 {

void NightStarCatalog::initialize(Dx12Device& device, const std::string& application_root) {
    reset();
    if (application_root.empty()) return;

    constexpr uint32_t kStarCount = 9096;
    constexpr uint32_t kRecordBytes = 10;
    const auto root = path_from_utf8(application_root);
    std::error_code ec;
    auto file = root / "resources/engine3d/atmosphere/takram-atmosphere-0.19.1/stars.bin";
    if (!std::filesystem::is_regular_file(file, ec)) {
        file = root / "assets/fountain_lite/vendor/takram-atmosphere-0.19.1/stars.bin";
    }
    std::ifstream input(file, std::ios::binary | std::ios::ate);
    if (!input || input.tellg() != kStarCount * kRecordBytes) return;
    input.seekg(0, std::ios::beg);

    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_UPLOAD;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    desc.Width = kStarCount * sizeof(glm::vec4) * 2;
    desc.Height = 1;
    desc.DepthOrArraySize = 1;
    desc.MipLevels = 1;
    desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    ComPtr<ID3D12Resource> buffer;
    if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
        D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&buffer)))) return;

    void* mapped = nullptr;
    const D3D12_RANGE no_reads{0, 0};
    if (FAILED(buffer->Map(0, &no_reads, &mapped))) return;
    auto* destination = static_cast<glm::vec4*>(mapped);
    for (uint32_t index = 0; index < kStarCount; ++index) {
        std::array<uint8_t, kRecordBytes> bytes{};
        input.read(reinterpret_cast<char*>(bytes.data()), bytes.size());
        if (!input) break;
        // Preserve the pinned Three StarsGeometry SNORM16 and UNORM8 vertex decoding.
        for (uint32_t axis = 0; axis < 3; ++axis) {
            const int packed = bytes[axis * 2] | (bytes[axis * 2 + 1] << 8);
            const int signed_value = packed >= 32768 ? packed - 65536 : packed;
            destination[index * 2][axis] = std::max(-1.0f, signed_value / 32767.0f);
        }
        destination[index * 2].w = bytes[6] / 255.0f;
        destination[index * 2 + 1] = glm::vec4(bytes[7], bytes[8], bytes[9], 0.0f) / 255.0f;
    }
    buffer->Unmap(0, nullptr);
    if (!input) return;
    gpu_ = std::move(buffer);
    count_ = kStarCount;
}

} // namespace e3d::dx12
