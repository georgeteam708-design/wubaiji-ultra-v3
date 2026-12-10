#pragma once

#include <functional>
#include <string>

namespace e3d::dx12 {

struct SceneAssetGeometry;

bool load_fbx_scene(const std::string& local_path, SceneAssetGeometry& out,
                    const std::function<bool()>& cancelled);

} // namespace e3d::dx12
