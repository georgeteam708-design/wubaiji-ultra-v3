#pragma once

#include <nlohmann/json.hpp>

#include <filesystem>
#include <span>
#include <string>
#include <utility>

namespace e3d::dx12 {

struct ModelPartGroup;

// Uses the bundled indices or builds the original screen_lod.js fallback once per asset.
class ModelLodLibrary {
public:
    explicit ModelLodLibrary(const std::string& resource_root);

    void attach(const std::string& asset, const std::string& lod, const nlohmann::json& model,
                const nlohmann::json& authored_node,
                std::span<const std::pair<size_t, size_t>> ranges, std::span<const float> raw,
                ModelPartGroup& group) const;

private:
    std::filesystem::path directory_;
    nlohmann::json manifest_;
};

} // namespace e3d::dx12
