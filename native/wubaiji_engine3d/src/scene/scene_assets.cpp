#define CGLTF_IMPLEMENTATION
#include <cgltf.h>
#include <meshoptimizer.h>

#include "scene/scene_assets.hpp"
#include "scene/scene_asset_fbx.hpp"

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>
#include <objbase.h>
#include <wincodec.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <cmath>
#include <condition_variable>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <sstream>
#include <tuple>
#include <thread>
#include <unordered_set>

namespace fs = std::filesystem;
using Microsoft::WRL::ComPtr;

namespace e3d::dx12 {
namespace {

enum class GltfMap : size_t { Color, Normal, Orm };

struct GltfImageViews {
    int first = -1;
    int indices[3]{-1, -1, -1};
};

// PbrVertex has one UV stream. Compare effective coordinates, including
// KHR_texture_transform overrides, before sharing it across maps.
struct GltfUv {
    int set = 0;
    glm::vec2 offset{0.0f};
    glm::mat2 matrix{1.0f};

    GltfUv() = default;
    explicit GltfUv(const cgltf_texture_view& view) : set(view.texcoord) {
        if (!view.has_transform) return;
        const auto& t = view.transform;
        if (t.has_texcoord) set = t.texcoord;
        offset = glm::vec2(t.offset[0], t.offset[1]);
        const float c = std::cos(t.rotation), s = std::sin(t.rotation);
        // Match the bundled GLTFLoader's Texture.updateMatrix with flipY disabled.
        matrix = glm::mat2(t.scale[0] * c, -t.scale[1] * s, t.scale[0] * s, t.scale[1] * c);
    }
    bool operator==(const GltfUv&) const = default;
};

std::string geometry_key(const std::string& format, const std::string& path) {
    return format + "|" + path;
}

void assign_geometry(ImportedSceneAsset& asset, std::shared_ptr<SceneAssetGeometry> geometry) {
    asset.geometry = std::move(geometry);
    asset.awaiting_geometry = false;
    asset.loaded = asset.geometry->loaded;
    asset.error = asset.geometry->error;
    asset.local_bounds = asset.geometry->local_bounds;
    asset.lights = asset.geometry->lights;
    if (asset.geometry->anim_data) {
        asset.animated_submeshes = asset.geometry->submeshes;
        asset.animated_seconds_ = -1.0;
    } else {
        asset.animated_submeshes.clear();
    }
}

bool eval_anim_channel_floats(const SceneAnimChannel& ch, float t, float* out_vals, uint32_t max_comp) {
    if (ch.times.empty() || ch.values.empty() || ch.components == 0) return false;
    const uint32_t n = std::min(ch.components, max_comp);
    if (t <= ch.times.front() || ch.times.size() == 1) {
        const size_t base = (ch.interp == SceneAnimInterp::CubicSpline) ? ch.components : 0u;
        if (base + n > ch.values.size()) return false;
        std::memcpy(out_vals, ch.values.data() + base, n * sizeof(float));
        return true;
    }
    if (t >= ch.times.back()) {
        const size_t idx = ch.times.size() - 1;
        const size_t stride = (ch.interp == SceneAnimInterp::CubicSpline) ? ch.components * 3u : ch.components;
        const size_t base = idx * stride + ((ch.interp == SceneAnimInterp::CubicSpline) ? ch.components : 0u);
        if (base + n > ch.values.size()) return false;
        std::memcpy(out_vals, ch.values.data() + base, n * sizeof(float));
        return true;
    }
    auto it = std::upper_bound(ch.times.begin(), ch.times.end(), t);
    const size_t hi = static_cast<size_t>(it - ch.times.begin());
    const size_t lo = hi - 1;
    const float t0 = ch.times[lo];
    const float t1 = ch.times[hi];
    const float dt = std::max(1e-6f, t1 - t0);
    const float u = std::clamp((t - t0) / dt, 0.0f, 1.0f);
    if (ch.interp == SceneAnimInterp::Step) {
        const size_t base = lo * ch.components;
        if (base + n > ch.values.size()) return false;
        std::memcpy(out_vals, ch.values.data() + base, n * sizeof(float));
        return true;
    }
    if (ch.interp == SceneAnimInterp::CubicSpline) {
        const size_t stride = ch.components * 3u;
        const size_t b0 = lo * stride;
        const size_t b1 = hi * stride;
        if (b1 + ch.components * 2u + n > ch.values.size()) return false;
        const float u2 = u * u, u3 = u2 * u;
        const float h00 = 2.0f * u3 - 3.0f * u2 + 1.0f;
        const float h10 = (u3 - 2.0f * u2 + u) * dt;
        const float h01 = -2.0f * u3 + 3.0f * u2;
        const float h11 = (u3 - u2) * dt;
        for (uint32_t c = 0; c < n; ++c) {
            const float v0 = ch.values[b0 + ch.components + c];
            const float out_tan = ch.values[b0 + ch.components * 2u + c];
            const float in_tan = ch.values[b1 + c];
            const float v1 = ch.values[b1 + ch.components + c];
            out_vals[c] = h00 * v0 + h10 * out_tan + h01 * v1 + h11 * in_tan;
        }
        return true;
    }
    const size_t b0 = lo * ch.components;
    const size_t b1 = hi * ch.components;
    if (b1 + n > ch.values.size()) return false;
    if (ch.path == SceneAnimPath::Rotation && n >= 4) {
        const glm::quat q0(ch.values[b0 + 3], ch.values[b0], ch.values[b0 + 1], ch.values[b0 + 2]);
        const glm::quat q1(ch.values[b1 + 3], ch.values[b1], ch.values[b1 + 1], ch.values[b1 + 2]);
        const glm::quat qr = glm::normalize(glm::slerp(glm::normalize(q0), glm::normalize(q1), u));
        out_vals[0] = qr.x; out_vals[1] = qr.y; out_vals[2] = qr.z; out_vals[3] = qr.w;
        return true;
    }
    for (uint32_t c = 0; c < n; ++c) {
        out_vals[c] = ch.values[b0 + c] + (ch.values[b1 + c] - ch.values[b0 + c]) * u;
    }
    return true;
}

glm::vec3 json_v3(const nlohmann::json& j, const glm::vec3& fb) {
    if (!j.is_array() || j.size() < 3) return fb;
    return glm::vec3(
        j[0].is_number() ? j[0].get<float>() : fb.x,
        j[1].is_number() ? j[1].get<float>() : fb.y,
        j[2].is_number() ? j[2].get<float>() : fb.z);
}

glm::mat4 node_world_matrix(const cgltf_node* node) {
    float m[16];
    cgltf_node_transform_world(node, m);
    return glm::make_mat4(m);
}

std::vector<const cgltf_node*> default_scene_nodes(const cgltf_data& data) {
    const cgltf_scene* scene = data.scene;
    if (!scene && data.scenes_count != 0) scene = &data.scenes[0];

    std::vector<const cgltf_node*> nodes;
    if (!scene) {
        for (cgltf_size index = 0; index < data.nodes_count; ++index) nodes.push_back(&data.nodes[index]);
        return nodes;
    }

    std::vector<const cgltf_node*> pending;
    for (cgltf_size root = 0; root < scene->nodes_count; ++root) pending.push_back(scene->nodes[root]);
    std::unordered_set<const cgltf_node*> visited;
    for (size_t i = 0; i < pending.size(); ++i) {
        const auto* node = pending[i];
        if (!node || !visited.insert(node).second) continue;
        nodes.push_back(node);
        for (cgltf_size child = 0; child < node->children_count; ++child)
            pending.push_back(node->children[child]);
    }
    return nodes;
}

/* Custom UTF-8 cgltf file callbacks: fixes Windows ANSI fopen failures on Chinese/Unicode paths
   for both .glb archives and .gltf files referencing external .bin / image assets! */
cgltf_result cgltf_utf8_read(
    const cgltf_memory_options* /*mem_opts*/,
    const cgltf_file_options* /*file_opts*/,
    const char* path,
    cgltf_size* size,
    void** data) {
    if (!path || !size || !data) return cgltf_result_invalid_options;
    std::ifstream in(path_from_utf8(path), std::ios::binary | std::ios::ate);
    if (!in.is_open()) return cgltf_result_file_not_found;
    const auto sz = in.tellg();
    if (sz < 0) return cgltf_result_io_error;
    const size_t n = static_cast<size_t>(sz);
    void* buf = std::malloc(std::max<size_t>(1, n));
    if (!buf) return cgltf_result_out_of_memory;
    in.seekg(0, std::ios::beg);
    if (n > 0 && !in.read(static_cast<char*>(buf), static_cast<std::streamsize>(n))) {
        std::free(buf);
        return cgltf_result_io_error;
    }
    *size = n;
    *data = buf;
    return cgltf_result_success;
}

void cgltf_utf8_release(
    const cgltf_memory_options* /*mem_opts*/,
    const cgltf_file_options* /*file_opts*/,
    void* data) {
    std::free(data);
}

std::vector<uint8_t> decode_data_uri_base64(const std::string& uri) {
    const size_t comma = uri.find(',');
    if (comma == std::string::npos || uri.find(";base64") == std::string::npos) return {};
    static const int8_t kDec[256] = {
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,62,-1,-1,-1,63,52,53,54,55,56,57,58,59,60,61,-1,-1,-1,-1,-1,-1,
        -1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,-1,-1,-1,-1,-1,
        -1,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1
    };
    std::vector<uint8_t> out;
    out.reserve((uri.size() - comma) * 3 / 4);
    int val = 0, valb = -8;
    for (size_t i = comma + 1; i < uri.size(); ++i) {
        const int8_t d = kDec[static_cast<unsigned char>(uri[i])];
        if (d < 0) continue;
        val = (val << 6) + d;
        valb += 6;
        if (valb >= 0) {
            out.push_back(static_cast<uint8_t>((val >> valb) & 0xFF));
            valb -= 8;
        }
    }
    return out;
}

} // namespace

struct SceneAssetManager::DecodeWorker {
    using Result = std::pair<std::string, std::shared_ptr<SceneAssetGeometry>>;
    struct Job {
        std::string key, format, path;
        uint64_t generation;
    };

    std::mutex mutex;
    std::condition_variable_any wake;
    std::atomic<uint64_t> generation{0};
    std::deque<Job> queued;
    std::vector<Result> ready;
    std::unordered_set<std::string> pending;
    std::jthread thread;

    DecodeWorker() : thread([this](std::stop_token stop) { run(stop); }) {}

    void request(const std::string& format, const std::string& path) {
        const auto key = geometry_key(format, path);
        std::lock_guard lock(mutex);
        if (pending.insert(key).second) {
            queued.push_back({key, format, path, generation.load(std::memory_order_relaxed)});
            wake.notify_one();
        }
    }

    void cancel() {
        std::lock_guard lock(mutex);
        generation.fetch_add(1, std::memory_order_relaxed);
        queued.clear();
        ready.clear();
        pending.clear();
    }

    std::vector<Result> take_ready() {
        std::lock_guard lock(mutex);
        std::vector<Result> batch;
        batch.swap(ready);
        for (const auto& [key, _] : batch) pending.erase(key);
        return batch;
    }

    void run(std::stop_token stop) {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
        while (!stop.stop_requested()) {
            Job job;
            {
                std::unique_lock lock(mutex);
                if (!wake.wait(lock, stop, [this] { return !queued.empty(); })) return;
                job = std::move(queued.front());
                queued.pop_front();
            }
            const auto cancelled = [&] {
                return stop.stop_requested() || job.generation != generation.load(std::memory_order_relaxed);
            };
            std::shared_ptr<SceneAssetGeometry> result;
            try {
                result = decode_geometry(job.format, job.path, cancelled);
            } catch (const std::exception& error) {
                result = std::make_shared<SceneAssetGeometry>();
                result->error = error.what();
            }
            std::lock_guard lock(mutex);
            if (!cancelled()) ready.emplace_back(std::move(job.key), std::move(result));
        }
    }
};

SceneAssetManager::SceneAssetManager() = default;
SceneAssetManager::~SceneAssetManager() = default;

void build_scene_asset_lod(ImportedSceneSubMesh& mesh, const std::function<bool()>& cancelled) {
    mesh.lod_bounds = AABB{};
    mesh.lod_levels.clear();
    for (const auto& vertex : mesh.vertices) mesh.lod_bounds.expand(glm::make_vec3(vertex.pos));
    const size_t vertex_count = mesh.vertices.size();
    if (mesh.indices.size() < 12288 || mesh.indices.size() % 3 != 0 || vertex_count < 3
        || !mesh.lod_bounds.valid() || (cancelled && cancelled())) return;
    if (*std::max_element(mesh.indices.begin(), mesh.indices.end()) >= vertex_count) return;
    for (const auto& vertex : mesh.vertices) {
        const auto values = std::bit_cast<std::array<float, 13>>(vertex);
        if (!std::all_of(values.begin(), values.end(), [](float value) { return std::isfinite(value); })) return;
    }

    // Connect duplicated vertices only when all attributes match exactly. The
    // original vertices and indices remain available for full-detail draws.
    constexpr std::array weights{1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f};
    const auto* const vertex = mesh.vertices.data();
    const float length = meshopt_simplifyScale(vertex->pos, vertex_count, sizeof(PbrVertex));
    if (!std::isfinite(length) || length <= 0.0f) return;
    std::vector<uint32_t> connected_indices(mesh.indices.size());
    meshopt_generateShadowIndexBuffer(connected_indices.data(), mesh.indices.data(), mesh.indices.size(),
        vertex, vertex_count, sizeof(PbrVertex), sizeof(PbrVertex));
    constexpr unsigned flags = meshopt_SimplifyLockBorder | meshopt_SimplifyErrorAbsolute | meshopt_SimplifyPermissive;
    for (const float fraction : {0.0025f, 0.01f}) {
        if (cancelled && cancelled()) break;
        const size_t old_size = mesh.lod_levels.empty() ? mesh.indices.size() : mesh.lod_levels.back().indices.size();
        std::vector<uint32_t> candidate(mesh.indices.size());
        float error = 0.0f;
        const size_t reduced = meshopt_simplifyWithAttributes(candidate.data(), connected_indices.data(), connected_indices.size(),
            vertex->pos, vertex_count, sizeof(PbrVertex), vertex->normal, sizeof(PbrVertex),
            weights.data(), weights.size(), nullptr, 0, fraction * length, flags, &error);
        if (reduced < 3 || reduced % 3 != 0 || reduced >= old_size - old_size / 10
            || !std::isfinite(error) || error < 0.0f) continue;
        candidate.resize(reduced);
        candidate.shrink_to_fit();
        mesh.lod_levels.push_back({std::move(candidate), error});
    }
}

/* Decode embedded PNG/JPEG/BMP bytes to tight RGBA8 using Windows Imaging Component (WIC).
   Caps texture dimension at 1024px (Fant scaler) for fast UMA upload on 50+ texture stage architectural scenes. */
bool decode_image_wic_rgba8(
    const uint8_t* encoded,
    size_t encoded_size,
    uint32_t max_dim,
    DecodedSceneTexture& out_tex) {
    if (!encoded || encoded_size == 0) return false;
    const HRESULT co_hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const bool did_init = SUCCEEDED(co_hr);

    bool ok = false;
    do {
        ComPtr<IWICImagingFactory> factory;
        if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&factory)))) break;

        ComPtr<IWICStream> stream;
        if (FAILED(factory->CreateStream(&stream))) break;
        if (FAILED(stream->InitializeFromMemory(const_cast<BYTE*>(encoded), static_cast<DWORD>(encoded_size)))) break;

        ComPtr<IWICBitmapDecoder> decoder;
        if (FAILED(factory->CreateDecoderFromStream(stream.Get(), nullptr, WICDecodeMetadataCacheOnDemand, &decoder))) break;

        ComPtr<IWICBitmapFrameDecode> frame;
        if (FAILED(decoder->GetFrame(0, &frame))) break;

        UINT w = 0, h = 0;
        if (FAILED(frame->GetSize(&w, &h)) || w == 0 || h == 0) break;

        ComPtr<IWICBitmapSource> source = frame;
        if (w > max_dim || h > max_dim) {
            const double scale = static_cast<double>(max_dim) / static_cast<double>(std::max(w, h));
            const UINT nw = std::max<UINT>(1, static_cast<UINT>(std::round(w * scale)));
            const UINT nh = std::max<UINT>(1, static_cast<UINT>(std::round(h * scale)));
            ComPtr<IWICBitmapScaler> scaler;
            if (FAILED(factory->CreateBitmapScaler(&scaler)) ||
                FAILED(scaler->Initialize(source.Get(), nw, nh, WICBitmapInterpolationModeFant))) break;
            source = scaler;
            w = nw;
            h = nh;
        }

        ComPtr<IWICFormatConverter> conv;
        if (FAILED(factory->CreateFormatConverter(&conv))) break;
        if (FAILED(conv->Initialize(source.Get(), GUID_WICPixelFormat32bppRGBA,
                                    WICBitmapDitherTypeNone, nullptr, 0.0, WICBitmapPaletteTypeCustom))) {
            break;
        }

        out_tex.mip_rgba8.clear();
        out_tex.mip_count = 1;
        out_tex.width = w;
        out_tex.height = h;
        out_tex.rgba8.resize(static_cast<size_t>(w) * h * 4);
        if (FAILED(conv->CopyPixels(nullptr, w * 4, static_cast<UINT>(out_tex.rgba8.size()), out_tex.rgba8.data()))) {
            out_tex.rgba8.clear();
            break;
        }
        ok = true;
    } while (false);

    if (did_init) CoUninitialize();
    return ok;
}

void ImportedSceneAsset::update_transform() {
    prev_world_matrix = world_matrix;
    const glm::mat4 t = glm::translate(glm::mat4(1.0f), position);
    const glm::mat4 r = mount_matrix_deg(rotation_deg);
    const glm::mat4 s = glm::scale(glm::mat4(1.0f), glm::vec3(scale));
    world_matrix = t * r * s;
    world_bounds = AABB{};
    if (local_bounds.valid()) {
        const glm::vec3 lo = local_bounds.min_pt;
        const glm::vec3 hi = local_bounds.max_pt;
        for (int c = 0; c < 8; ++c) {
            const glm::vec3 corner(
                (c & 1) ? hi.x : lo.x,
                (c & 2) ? hi.y : lo.y,
                (c & 4) ? hi.z : lo.z);
            world_bounds.expand(glm::vec3(world_matrix * glm::vec4(corner, 1.0f)));
        }
    }
}

void SceneAssetManager::clear() {
    if (decode_worker_) decode_worker_->cancel();
    entries_.clear();
    palette_order_.clear();
    geometry_cache_.clear();
    ++revision_;
}

bool SceneAssetManager::load_gltf(const std::string& local_path, SceneAssetGeometry& out,
                                  const CancelDecode& cancelled) {
    cgltf_options options{};
    options.file.read = &cgltf_utf8_read;
    options.file.release = &cgltf_utf8_release;

    cgltf_data* data = nullptr;
    cgltf_result res = cgltf_parse_file(&options, local_path.c_str(), &data);
    if (res != cgltf_result_success || !data) {
        out.error = "cgltf parse failed";
        return false;
    }
    std::unique_ptr<cgltf_data, decltype(&cgltf_free)> owner(data, cgltf_free);
    if (cancelled && cancelled()) return false;
    res = cgltf_load_buffers(&options, data, local_path.c_str());
    if (res != cgltf_result_success) {
        out.error = "cgltf load buffers failed";
        return false;
    }

    out.submeshes.clear();
    out.textures.clear();
    out.lights.clear();
    out.local_bounds = AABB{};
    out.total_triangles = 0;

    // Decode on first actual use. One source may need several incompatible
    // mip chains, but duplicated texture handles never require another decode.
    std::unordered_map<const cgltf_image*, GltfImageViews> images;
    const fs::path base_dir = path_from_utf8(local_path).parent_path();
    auto get_texture = [&](const cgltf_image* img, GltfMap role) -> int {
        auto [it, inserted] = images.try_emplace(img);
        auto& views = it->second;
        auto& index = views.indices[static_cast<size_t>(role)];
        if (!inserted && (index >= 0 || views.first < 0)) return index;
        if (cancelled && cancelled()) return -1;
        DecodedSceneTexture decoded;
        bool got = false;
        if (!inserted) {
            decoded = out.textures[static_cast<size_t>(views.first)];
            got = true;
        } else if (img->buffer_view && img->buffer_view->buffer && img->buffer_view->buffer->data) {
            const auto& view = *img->buffer_view;
            if (view.offset > view.buffer->size || view.size > view.buffer->size - view.offset) return -1;
            const auto* raw = static_cast<const uint8_t*>(img->buffer_view->buffer->data) + img->buffer_view->offset;
            got = decode_image_wic_rgba8(raw, img->buffer_view->size, 1024u, decoded);
        } else if (img->uri && img->uri[0] != '\0') {
            const std::string uri(img->uri);
            if (uri.rfind("data:", 0) == 0) {
                const auto raw = decode_data_uri_base64(uri);
                if (!raw.empty()) got = decode_image_wic_rgba8(raw.data(), raw.size(), 1024u, decoded);
            } else {
                std::ifstream fin(base_dir / path_from_utf8(uri), std::ios::binary | std::ios::ate);
                if (fin.is_open()) {
                    const auto sz = fin.tellg();
                    if (sz > 0) {
                        std::vector<uint8_t> raw(static_cast<size_t>(sz));
                        fin.seekg(0, std::ios::beg);
                        if (fin.read(reinterpret_cast<char*>(raw.data()), sz)) {
                            got = decode_image_wic_rgba8(raw.data(), raw.size(), 1024u, decoded);
                        }
                    }
                }
            }
        }
        if (got && !decoded.rgba8.empty()) {
            decoded.is_srgb = role == GltfMap::Color;
            decoded.is_linear_data = role == GltfMap::Orm;
            index = static_cast<int>(out.textures.size());
            if (inserted) views.first = index;
            out.textures.push_back(std::move(decoded));
        }
        return index;
    };

    // Group primitives per distinct named/semantic glTF material (preserving named surfaces like 'water', 'Glass_Windows*', '*LightCore*'),
    // while still batching anonymous Standard/default primitives that share identical texture/emissive/alpha state.
    using MaterialKey = std::tuple<int, int, int, int, float, bool, float, float, float, bool, uint8_t, float, float>;
    std::map<MaterialKey, size_t> material_submeshes;
    auto get_submesh = [&](int mat_idx, const std::string& mat_name, bool has_explicit_name, int tex_idx, int norm_tex_idx,
                           int orm_idx, float occlusion, bool has_mr,
                           const glm::vec3& emissive, const glm::vec3& base_col, float metallic,
                           bool double_sided, SceneAlphaMode alpha_mode, float alpha_cutoff, float base_alpha) -> ImportedSceneSubMesh& {
        const SurfaceSemantic sem = classify_surface_semantic(mat_name, emissive, metallic, base_alpha, alpha_mode);
        const bool keep_distinct = has_explicit_name ||
            (sem != SurfaceSemantic::Standard && sem != SurfaceSemantic::Metal);
        const int bucket_mat_idx = keep_distinct ? mat_idx : -1;
        const MaterialKey key{bucket_mat_idx, tex_idx, norm_tex_idx, orm_idx, occlusion, has_mr,
                              emissive.r, emissive.g, emissive.b, double_sided,
                              static_cast<uint8_t>(alpha_mode), alpha_cutoff, base_alpha};
        const auto [group, inserted] = material_submeshes.try_emplace(key, out.submeshes.size());
        if (inserted) {
            auto& sm = out.submeshes.emplace_back();
            sm.material_index = mat_idx;
            sm.material_name = mat_name;
            sm.base_color_hint = base_col;
            sm.texture_index = tex_idx;
            sm.normal_texture_index = norm_tex_idx;
            sm.orm_texture_index = orm_idx;
            sm.occlusion_strength = occlusion;
            sm.has_metallic_roughness_map = has_mr;
            sm.emissive_radiance = emissive;
            sm.double_sided = double_sided;
            sm.alpha_mode = alpha_mode;
            sm.alpha_cutoff = alpha_cutoff;
            sm.base_alpha = base_alpha;
            sm.semantic = sem;
        }
        return out.submeshes[group->second];
    };

    const auto scene_nodes = default_scene_nodes(*data);
    bool has_morphs = false;
    for (const auto* n : scene_nodes) {
        if (n->mesh) {
            for (cgltf_size pi = 0; pi < n->mesh->primitives_count; ++pi) {
                if (n->mesh->primitives[pi].targets_count > 0) { has_morphs = true; break; }
            }
        }
        if (has_morphs) break;
    }
    const bool has_anim = data->animations_count > 0 || data->skins_count > 0 || has_morphs;
    std::shared_ptr<SceneAssetAnimationData> anim_data;
    std::unordered_map<const cgltf_node*, int> node_to_idx;
    std::unordered_map<const cgltf_skin*, int> skin_to_idx;
    if (has_anim) {
        anim_data = std::make_shared<SceneAssetAnimationData>();
        anim_data->nodes.reserve(scene_nodes.size());
        for (size_t ni = 0; ni < scene_nodes.size(); ++ni) {
            const auto* node = scene_nodes[ni];
            node_to_idx[node] = static_cast<int>(ni);
            SceneAnimNode an;
            if (node->parent) {
                auto pit = node_to_idx.find(node->parent);
                if (pit != node_to_idx.end()) an.parent = pit->second;
            }
            if (node->has_matrix) {
                an.has_trs = false;
                an.static_local = glm::make_mat4(node->matrix);
            } else {
                an.has_trs = true;
                if (node->has_translation) an.t = glm::vec3(node->translation[0], node->translation[1], node->translation[2]);
                if (node->has_rotation) an.r = glm::quat(node->rotation[3], node->rotation[0], node->rotation[1], node->rotation[2]);
                if (node->has_scale) an.s = glm::vec3(node->scale[0], node->scale[1], node->scale[2]);
            }
            if (node->weights && node->weights_count > 0) {
                an.weights.assign(node->weights, node->weights + node->weights_count);
            } else if (node->mesh && node->mesh->weights && node->mesh->weights_count > 0) {
                an.weights.assign(node->mesh->weights, node->mesh->weights + node->mesh->weights_count);
            }
            anim_data->nodes.push_back(std::move(an));
        }
        for (cgltf_size si = 0; si < data->skins_count; ++si) {
            const cgltf_skin& sk = data->skins[si];
            skin_to_idx[&sk] = static_cast<int>(anim_data->skins.size());
            SceneAnimSkin dst;
            dst.joints.reserve(sk.joints_count);
            dst.inverse_bind.resize(sk.joints_count, glm::mat4(1.0f));
            for (cgltf_size ji = 0; ji < sk.joints_count; ++ji) {
                auto jit = node_to_idx.find(sk.joints[ji]);
                dst.joints.push_back(jit != node_to_idx.end() ? jit->second : -1);
                if (sk.inverse_bind_matrices) {
                    float m[16];
                    if (cgltf_accessor_read_float(sk.inverse_bind_matrices, ji, m, 16)) {
                        dst.inverse_bind[ji] = glm::make_mat4(m);
                    }
                }
            }
            anim_data->skins.push_back(std::move(dst));
        }
        for (cgltf_size ai = 0; ai < data->animations_count; ++ai) {
            const cgltf_animation& anim = data->animations[ai];
            SceneAnimClip clip;
            clip.name = anim.name ? anim.name : "";
            for (cgltf_size ci = 0; ci < anim.channels_count; ++ci) {
                const cgltf_animation_channel& ch = anim.channels[ci];
                if (!ch.target_node || !ch.sampler || !ch.sampler->input || !ch.sampler->output) continue;
                auto nit = node_to_idx.find(ch.target_node);
                if (nit == node_to_idx.end()) continue;
                SceneAnimChannel dst;
                dst.node = nit->second;
                if (ch.target_path == cgltf_animation_path_type_translation) { dst.path = SceneAnimPath::Translation; dst.components = 3; }
                else if (ch.target_path == cgltf_animation_path_type_rotation) { dst.path = SceneAnimPath::Rotation; dst.components = 4; }
                else if (ch.target_path == cgltf_animation_path_type_scale) { dst.path = SceneAnimPath::Scale; dst.components = 3; }
                else if (ch.target_path == cgltf_animation_path_type_weights) { dst.path = SceneAnimPath::Weights; }
                else continue;

                if (ch.sampler->interpolation == cgltf_interpolation_type_step) dst.interp = SceneAnimInterp::Step;
                else if (ch.sampler->interpolation == cgltf_interpolation_type_cubic_spline) dst.interp = SceneAnimInterp::CubicSpline;
                else dst.interp = SceneAnimInterp::Linear;

                const cgltf_size kcount = ch.sampler->input->count;
                if (kcount == 0) continue;
                dst.times.resize(kcount);
                for (cgltf_size ki = 0; ki < kcount; ++ki) {
                    float tv = 0.0f;
                    cgltf_accessor_read_float(ch.sampler->input, ki, &tv, 1);
                    dst.times[ki] = tv;
                }
                clip.duration = std::max(clip.duration, dst.times.back());
                const cgltf_size vcount = ch.sampler->output->count;
                const cgltf_size num_comp = cgltf_num_components(ch.sampler->output->type);
                const cgltf_size total_floats = vcount * num_comp;
                if (dst.path == SceneAnimPath::Weights) {
                    const cgltf_size mult = (dst.interp == SceneAnimInterp::CubicSpline) ? 3u : 1u;
                    dst.components = static_cast<uint32_t>(std::max<cgltf_size>(1u, vcount / std::max<cgltf_size>(1u, kcount * mult)));
                    dst.values.resize(vcount);
                    for (cgltf_size vi = 0; vi < vcount; ++vi) {
                        cgltf_accessor_read_float(ch.sampler->output, vi, &dst.values[vi], 1);
                    }
                } else {
                    dst.values.resize(total_floats);
                    for (cgltf_size vi = 0; vi < vcount; ++vi) {
                        cgltf_accessor_read_float(ch.sampler->output, vi, &dst.values[vi * num_comp], num_comp);
                    }
                }
                clip.channels.push_back(std::move(dst));
            }
            if (!clip.channels.empty()) anim_data->clips.push_back(std::move(clip));
        }
    }

    for (const cgltf_node* node : scene_nodes) {
        const glm::mat4 xform = node_world_matrix(node);
        const glm::mat3 basis(xform);
        // Three.js r185 uses the world determinant to set front-face orientation.
        // Baking node transforms into vertices requires baking the winding as well.
        const bool mirrored = glm::determinant(basis) < 0.0f;
        const glm::mat3 nmat = glm::transpose(glm::inverse(basis));

        if (node->light && (node->light->type == cgltf_light_type_point ||
                            node->light->type == cgltf_light_type_spot ||
                            node->light->type == cgltf_light_type_directional)) {
            ImportedLightSource l;
            l.local_pos = glm::vec3(xform[3]);
            const glm::vec3 raw_dir = glm::mat3(xform) * glm::vec3(0.0f, 0.0f, -1.0f);
            l.local_dir = glm::length(raw_dir) > 1e-5f ? glm::normalize(raw_dir) : glm::vec3(0.0f, -1.0f, 0.0f);
            l.color = glm::vec3(node->light->color[0], node->light->color[1], node->light->color[2]);
            l.range = std::max(0.0f, node->light->range);
            if (node->light->type == cgltf_light_type_directional) {
                l.kind = ImportedLightKind::Directional;
                l.directional = true;
                l.intensity = node->light->intensity;
            } else if (node->light->type == cgltf_light_type_spot) {
                l.kind = ImportedLightKind::Spot;
                l.directional = true;
                l.intensity = node->light->intensity * 0.05f;
                const float inner_ang = std::clamp(node->light->spot_inner_cone_angle, 0.0f, 1.5707f);
                const float outer_ang = std::clamp(std::max(node->light->spot_outer_cone_angle, inner_ang + 1e-4f),
                                                   0.001f, 1.5707f);
                l.spot_inner_cos = std::cos(inner_ang);
                l.spot_outer_cos = std::cos(outer_ang);
            } else {
                l.kind = ImportedLightKind::Point;
                l.directional = false;
                l.intensity = node->light->intensity * 0.05f;
            }
            if (anim_data) {
                auto nit = node_to_idx.find(node);
                if (nit != node_to_idx.end()) {
                    anim_data->nodes[static_cast<size_t>(nit->second)].light_index = static_cast<int>(out.lights.size());
                    anim_data->nodes[static_cast<size_t>(nit->second)].light_local_dir = glm::vec3(0.0f, 0.0f, -1.0f);
                }
            }
            out.lights.push_back(l);
        }

        if (!node->mesh) continue;
        const cgltf_mesh* mesh = node->mesh;
        for (cgltf_size pi = 0; pi < mesh->primitives_count; ++pi) {
            if (cancelled && cancelled()) return false;
            const cgltf_primitive& prim = mesh->primitives[pi];
            if (prim.type != cgltf_primitive_type_triangles) continue;
            const auto* pos_acc = cgltf_find_accessor(&prim, cgltf_attribute_type_position, 0);
            const auto* nrm_acc = cgltf_find_accessor(&prim, cgltf_attribute_type_normal, 0);
            const auto* col_acc = cgltf_find_accessor(&prim, cgltf_attribute_type_color, 0);
            if (!pos_acc || pos_acc->count == 0) continue;

            glm::vec3 mat_color(1.0f);
            float base_alpha = 1.0f;
            float metallic = 1.0f;
            float roughness = 1.0f;
            int tex_idx = -1;
            int norm_tex_idx = -1;
            int orm_idx = -1;
            float occlusion = 0.0f;
            bool has_mr = false;
            GltfUv mapping;
            const cgltf_accessor* uv_acc = nullptr;
            auto bind_texture = [&](const cgltf_texture_view& view, GltfMap role) -> int {
                if (!view.texture || !view.texture->image) return -1;
                const GltfUv uv(view);
                if (uv_acc && uv != mapping) return -1;
                const auto* coords = uv_acc ? uv_acc :
                    cgltf_find_accessor(&prim, cgltf_attribute_type_texcoord, uv.set);
                if (!coords || coords->type != cgltf_type_vec2 || coords->count != pos_acc->count) return -1;
                const int index = get_texture(view.texture->image, role);
                if (index >= 0) {
                    mapping = uv;
                    uv_acc = coords;
                }
                return index;
            };
            const bool double_sided = prim.material && prim.material->double_sided != 0;
            SceneAlphaMode alpha_mode = SceneAlphaMode::Opaque;
            float alpha_cutoff = 0.5f;
            if (prim.material) {
                if (prim.material->alpha_mode == cgltf_alpha_mode_mask) {
                    alpha_mode = SceneAlphaMode::Mask;
                    alpha_cutoff = prim.material->alpha_cutoff;
                } else if (prim.material->alpha_mode == cgltf_alpha_mode_blend) {
                    alpha_mode = SceneAlphaMode::Blend;
                }
            }
            if (prim.material && prim.material->has_pbr_metallic_roughness) {
                const auto& pbr = prim.material->pbr_metallic_roughness;
                mat_color = glm::vec3(pbr.base_color_factor[0], pbr.base_color_factor[1], pbr.base_color_factor[2]);
                base_alpha = std::clamp(pbr.base_color_factor[3], 0.0f, 1.0f);
                metallic = pbr.metallic_factor;
                roughness = std::max(0.04f, pbr.roughness_factor);
                tex_idx = bind_texture(pbr.base_color_texture, GltfMap::Color);
            }
            if (const auto* mat = prim.material) {
                norm_tex_idx = bind_texture(mat->normal_texture, GltfMap::Normal);
                const auto& mr = mat->pbr_metallic_roughness.metallic_roughness_texture;
                const auto& ao = mat->occlusion_texture;
                if (mat->has_pbr_metallic_roughness) orm_idx = bind_texture(mr, GltfMap::Orm);
                has_mr = orm_idx >= 0;
                // One linear slot. Never infer AO from the red channel of a
                // different texture, or from the same image at different UVs.
                if (ao.texture && ao.scale > 0.0f &&
                    (!has_mr || ao.texture->image == mr.texture->image)) {
                    const int ao_idx = bind_texture(ao, GltfMap::Orm);
                    if (ao_idx >= 0) {
                        orm_idx = ao_idx;
                        occlusion = std::min(ao.scale, 1.0f);
                    }
                }
            }
            if (!uv_acc) {
                const auto* uv = cgltf_find_accessor(&prim, cgltf_attribute_type_texcoord, 0);
                if (uv && uv->type == cgltf_type_vec2 && uv->count == pos_acc->count) uv_acc = uv;
            }

            glm::vec3 emissive(0.0f);
            int mat_idx = -1;
            std::string mat_name;
            bool has_explicit_name = false;
            if (const auto* mat = prim.material; mat) {
                if (data->materials && mat >= data->materials && mat < data->materials + data->materials_count) {
                    mat_idx = static_cast<int>(mat - data->materials);
                }
                if (mat->name && mat->name[0] != '\0') {
                    mat_name = mat->name;
                    has_explicit_name = true;
                } else if (mat_idx >= 0) {
                    mat_name = "mat:" + std::to_string(mat_idx);
                }
                if (!mat->unlit && !mat->emissive_texture.texture) {
                    const float strength = mat->has_emissive_strength ? mat->emissive_strength.emissive_strength : 1.0f;
                    emissive = glm::make_vec3(mat->emissive_factor) * strength;
                }
            }
            auto& sm = get_submesh(mat_idx, mat_name, has_explicit_name, tex_idx, norm_tex_idx, orm_idx, occlusion, has_mr,
                                   emissive, mat_color, metallic,
                                   double_sided, alpha_mode, alpha_cutoff, base_alpha);
            const size_t submesh_idx = static_cast<size_t>(&sm - out.submeshes.data());
            const uint32_t base_v = static_cast<uint32_t>(sm.vertices.size());
            std::vector<PbrVertex> flat_vertices;
            const bool keep_shared = (nrm_acc != nullptr) || (anim_data != nullptr);
            auto& primitive_vertices = keep_shared ? sm.vertices : flat_vertices;
            primitive_vertices.reserve(primitive_vertices.size() + pos_acc->count);
            SceneAnimPrim aprim;
            if (anim_data) {
                aprim.submesh_index = submesh_idx;
                aprim.vertex_offset = base_v;
                aprim.vertex_count = static_cast<uint32_t>(pos_acc->count);
                auto nit = node_to_idx.find(node);
                aprim.node_index = nit != node_to_idx.end() ? nit->second : -1;
                if (node->skin) {
                    auto sit = skin_to_idx.find(node->skin);
                    aprim.skin_index = sit != skin_to_idx.end() ? sit->second : -1;
                }
                aprim.rest_pos.resize(pos_acc->count);
                aprim.rest_nrm.resize(pos_acc->count, glm::vec3(0.0f, 1.0f, 0.0f));
                if (aprim.skin_index >= 0) {
                    const auto* j_acc = cgltf_find_accessor(&prim, cgltf_attribute_type_joints, 0);
                    const auto* w_acc = cgltf_find_accessor(&prim, cgltf_attribute_type_weights, 0);
                    aprim.joints4.resize(pos_acc->count, glm::u16vec4(0));
                    aprim.weights4.resize(pos_acc->count, glm::vec4(1.0f, 0.0f, 0.0f, 0.0f));
                    for (cgltf_size vi = 0; vi < pos_acc->count; ++vi) {
                        if (j_acc && w_acc) {
                            cgltf_uint jv[4] = {0, 0, 0, 0};
                            float wv[4] = {1, 0, 0, 0};
                            cgltf_accessor_read_uint(j_acc, vi, jv, 4);
                            cgltf_accessor_read_float(w_acc, vi, wv, 4);
                            aprim.joints4[vi] = glm::u16vec4(jv[0], jv[1], jv[2], jv[3]);
                            const float sum = wv[0] + wv[1] + wv[2] + wv[3];
                            aprim.weights4[vi] = sum > 1e-6f ? glm::vec4(wv[0], wv[1], wv[2], wv[3]) / sum
                                                             : glm::vec4(1.0f, 0.0f, 0.0f, 0.0f);
                        }
                    }
                }
                if (prim.targets_count > 0) {
                    aprim.morph_pos.resize(prim.targets_count);
                    aprim.morph_nrm.resize(prim.targets_count);
                    if (aprim.node_index >= 0) {
                        aprim.default_weights = anim_data->nodes[static_cast<size_t>(aprim.node_index)].weights;
                    }
                    aprim.default_weights.resize(prim.targets_count, 0.0f);
                    for (cgltf_size ti = 0; ti < prim.targets_count; ++ti) {
                        const auto& tgt = prim.targets[ti];
                        const cgltf_accessor* tp = nullptr;
                        const cgltf_accessor* tn = nullptr;
                        for (cgltf_size ai = 0; ai < tgt.attributes_count; ++ai) {
                            if (tgt.attributes[ai].type == cgltf_attribute_type_position) tp = tgt.attributes[ai].data;
                            else if (tgt.attributes[ai].type == cgltf_attribute_type_normal) tn = tgt.attributes[ai].data;
                        }
                        if (tp) {
                            aprim.morph_pos[ti].resize(pos_acc->count, glm::vec3(0.0f));
                            for (cgltf_size vi = 0; vi < pos_acc->count; ++vi) {
                                float d[3] = {0, 0, 0};
                                cgltf_accessor_read_float(tp, vi, d, 3);
                                aprim.morph_pos[ti][vi] = glm::vec3(d[0], d[1], d[2]);
                            }
                        }
                        if (tn) {
                            aprim.morph_nrm[ti].resize(pos_acc->count, glm::vec3(0.0f));
                            for (cgltf_size vi = 0; vi < pos_acc->count; ++vi) {
                                float d[3] = {0, 0, 0};
                                cgltf_accessor_read_float(tn, vi, d, 3);
                                aprim.morph_nrm[ti][vi] = glm::vec3(d[0], d[1], d[2]);
                            }
                        }
                    }
                }
            }
            /* Fast direct strided float32/index bulk reader for non-sparse standard glTF accessors (10x faster on large meshes). */
            struct FastFloatReader {
                const uint8_t* base = nullptr;
                size_t stride = 0;
                const cgltf_accessor* acc = nullptr;
                int comps = 3;
                void init(const cgltf_accessor* a, int c) {
                    acc = a;
                    comps = c;
                    if (a && !a->is_sparse && a->component_type == cgltf_component_type_r_32f &&
                        !a->normalized && a->buffer_view && a->buffer_view->buffer && a->buffer_view->buffer->data) {
                        base = static_cast<const uint8_t*>(a->buffer_view->buffer->data) + a->buffer_view->offset + a->offset;
                        stride = a->stride ? a->stride : static_cast<size_t>(c) * sizeof(float);
                    }
                }
                inline void read(cgltf_size i, float* dst) const {
                    if (base) {
                        std::memcpy(dst, base + i * stride, static_cast<size_t>(comps) * sizeof(float));
                    } else if (acc) {
                        cgltf_accessor_read_float(acc, i, dst, static_cast<cgltf_size>(comps));
                    }
                }
            };
            FastFloatReader pos_rdr, nrm_rdr, col_rdr, uv_rdr;
            pos_rdr.init(pos_acc, 3);
            if (nrm_acc) nrm_rdr.init(nrm_acc, 3);
            if (col_acc) col_rdr.init(col_acc, col_acc->type == cgltf_type_vec4 ? 4 : 3);
            if (uv_acc) uv_rdr.init(uv_acc, 2);

            for (cgltf_size vi = 0; vi < pos_acc->count; ++vi) {
                if ((vi & 4095u) == 0u && cancelled && cancelled()) return false;
                float p[3] = {0, 0, 0};
                float n[3] = {0, 1, 0};
                float c[4] = {1, 1, 1, 1};
                float uv[2] = {0, 0};
                pos_rdr.read(vi, p);
                if (nrm_acc) nrm_rdr.read(vi, n);
                if (col_acc) col_rdr.read(vi, c);
                if (uv_acc) uv_rdr.read(vi, uv);

                const glm::vec3 wp = glm::vec3(xform * glm::vec4(p[0], p[1], p[2], 1.0f));
                const glm::vec2 mapped_uv = mapping.matrix * glm::vec2(uv[0], uv[1]) + mapping.offset;
                PbrVertex v{};
                v.pos[0] = wp.x; v.pos[1] = wp.y; v.pos[2] = wp.z;
                if (nrm_acc) {
                    glm::vec3 wn = nmat * glm::vec3(n[0], n[1], n[2]);
                    wn = glm::length(wn) > 1e-5f ? glm::normalize(wn) : glm::vec3(0.0f, 1.0f, 0.0f);
                    v.normal[0] = wn.x; v.normal[1] = wn.y; v.normal[2] = wn.z;
                }
                v.color[0] = mat_color.r * c[0];
                v.color[1] = mat_color.g * c[1];
                v.color[2] = mat_color.b * c[2];
                v.metallic = metallic;
                v.roughness = roughness;
                v.uv[0] = mapped_uv.x;
                v.uv[1] = mapped_uv.y;
                out.local_bounds.expand(wp);
                if (anim_data) {
                    aprim.rest_pos[vi] = glm::vec3(p[0], p[1], p[2]);
                    aprim.rest_nrm[vi] = nrm_acc ? glm::vec3(n[0], n[1], n[2]) : glm::vec3(0.0f, 1.0f, 0.0f);
                }
                primitive_vertices.push_back(v);
            }

            const uint8_t* idx_u16 = nullptr;
            const uint8_t* idx_u32 = nullptr;
            size_t idx_stride = 0;
            if (prim.indices && !prim.indices->is_sparse && prim.indices->buffer_view &&
                prim.indices->buffer_view->buffer && prim.indices->buffer_view->buffer->data) {
                const uint8_t* ibase = static_cast<const uint8_t*>(prim.indices->buffer_view->buffer->data) +
                                       prim.indices->buffer_view->offset + prim.indices->offset;
                if (prim.indices->component_type == cgltf_component_type_r_16u) {
                    idx_u16 = ibase;
                    idx_stride = prim.indices->stride ? prim.indices->stride : sizeof(uint16_t);
                } else if (prim.indices->component_type == cgltf_component_type_r_32u) {
                    idx_u32 = ibase;
                    idx_stride = prim.indices->stride ? prim.indices->stride : sizeof(uint32_t);
                }
            }
            const auto index_at = [&](cgltf_size i) -> cgltf_size {
                if (idx_u16) {
                    uint16_t v16 = 0;
                    std::memcpy(&v16, idx_u16 + i * idx_stride, sizeof(uint16_t));
                    return v16;
                }
                if (idx_u32) {
                    uint32_t v32 = 0;
                    std::memcpy(&v32, idx_u32 + i * idx_stride, sizeof(uint32_t));
                    return v32;
                }
                return prim.indices ? cgltf_accessor_read_index(prim.indices, i) : i;
            };
            const cgltf_size index_count = prim.indices ? prim.indices->count : pos_acc->count;
            sm.indices.reserve(sm.indices.size() + index_count);
            if (keep_shared) {
                for (cgltf_size triangle = 0; triangle < index_count / 3; ++triangle) {
                    if ((triangle & 4095u) == 0u && cancelled && cancelled()) return false;
                    const cgltf_size first = triangle * 3;
                    sm.indices.push_back(base_v + static_cast<uint32_t>(index_at(first)));
                    sm.indices.push_back(base_v + static_cast<uint32_t>(index_at(first + (mirrored ? 2 : 1))));
                    sm.indices.push_back(base_v + static_cast<uint32_t>(index_at(first + (mirrored ? 1 : 2))));
                }
                if (anim_data) anim_data->primitives.push_back(std::move(aprim));
            } else {
                // glTF without NORMAL uses one geometric normal per triangle, including shared indices.
                sm.vertices.reserve(sm.vertices.size() + index_count);
                for (cgltf_size ii = 0; ii + 2 < index_count; ii += 3) {
                    if ((ii & 4095u) == 0u && cancelled && cancelled()) return false;
                    const auto a = index_at(ii);
                    const auto b = index_at(ii + (mirrored ? 2 : 1));
                    const auto c = index_at(ii + (mirrored ? 1 : 2));
                    if (a >= flat_vertices.size() || b >= flat_vertices.size() || c >= flat_vertices.size()) continue;
                    PbrVertex corners[] = {flat_vertices[a], flat_vertices[b], flat_vertices[c]};
                    const glm::vec3 p0 = glm::make_vec3(corners[0].pos);
                    const glm::vec3 p1 = glm::make_vec3(corners[1].pos);
                    const glm::vec3 p2 = glm::make_vec3(corners[2].pos);
                    const glm::vec3 cross = glm::cross(p1 - p0, p2 - p0);
                    const float length = glm::length(cross);
                    const glm::vec3 normal = length > 0.0f ? cross / length : glm::vec3(0.0f, 1.0f, 0.0f);
                    for (auto& corner : corners) {
                        corner.normal[0] = normal.x; corner.normal[1] = normal.y; corner.normal[2] = normal.z;
                        sm.indices.push_back(static_cast<uint32_t>(sm.vertices.size()));
                        sm.vertices.push_back(corner);
                    }
                }
            }
        }
    }

    if (anim_data) {
        anim_data->base_lights = out.lights;
        out.anim_data = std::move(anim_data);
    }
    for (auto& sm : out.submeshes) {
        if (cancelled && cancelled()) return false;
        out.total_triangles += sm.indices.size() / 3;
        if (sm.semantic == SurfaceSemantic::Lamp) {
            extract_submesh_light_centroids(sm, 9.0f, 18u);
        }
        if (!out.anim_data) build_scene_asset_lod(sm, cancelled);
    }
    out.loaded = out.total_triangles > 0;
    if (!out.loaded) out.error = "glTF contains no triangles";
    return out.loaded;
}

bool SceneAssetManager::load_obj(const std::string& local_path, SceneAssetGeometry& out,
                                 const CancelDecode& cancelled) {
    std::ifstream in(path_from_utf8(local_path));
    if (!in.is_open()) {
        out.error = "Cannot open OBJ file";
        return false;
    }
    std::vector<glm::vec3> positions;
    std::vector<glm::vec3> normals;
    std::vector<glm::vec2> uvs;
    out.submeshes.clear();
    out.local_bounds = AABB{};
    ImportedSceneSubMesh sm;
    sm.texture_index = -1;

    std::string line;
    size_t line_count = 0;
    while (std::getline(in, line)) {
        if ((line_count++ & 4095u) == 0u && cancelled && cancelled()) return false;
        if (line.empty() || line[0] == '#') continue;
        std::istringstream ss(line);
        std::string tag;
        ss >> tag;
        if (tag == "v") {
            glm::vec3 p(0.0f);
            ss >> p.x >> p.y >> p.z;
            positions.push_back(p);
            out.local_bounds.expand(p);
        } else if (tag == "vn") {
            glm::vec3 n(0.0f, 1.0f, 0.0f);
            ss >> n.x >> n.y >> n.z;
            normals.push_back(n);
        } else if (tag == "vt") {
            glm::vec2 t(0.0f);
            ss >> t.x >> t.y;
            uvs.push_back(t);
        } else if (tag == "f") {
            std::vector<uint32_t> face_verts;
            std::string tok;
            while (ss >> tok) {
                int vi = 0, ti = 0, ni = 0;
                const size_t s1 = tok.find('/');
                if (s1 == std::string::npos) {
                    vi = std::stoi(tok);
                } else {
                    vi = std::stoi(tok.substr(0, s1));
                    const size_t s2 = tok.find('/', s1 + 1);
                    if (s2 == std::string::npos) {
                        if (s1 + 1 < tok.size()) ti = std::stoi(tok.substr(s1 + 1));
                    } else {
                        if (s2 > s1 + 1) ti = std::stoi(tok.substr(s1 + 1, s2 - s1 - 1));
                        if (s2 + 1 < tok.size()) ni = std::stoi(tok.substr(s2 + 1));
                    }
                }
                const int pi = vi < 0 ? static_cast<int>(positions.size()) + vi : vi - 1;
                if (pi < 0 || static_cast<size_t>(pi) >= positions.size()) continue;
                PbrVertex pv{};
                const glm::vec3 p = positions[static_cast<size_t>(pi)];
                pv.pos[0] = p.x; pv.pos[1] = p.y; pv.pos[2] = p.z;
                if (ni != 0) {
                    const int nidx = ni < 0 ? static_cast<int>(normals.size()) + ni : ni - 1;
                    if (nidx >= 0 && static_cast<size_t>(nidx) < normals.size()) {
                        pv.normal[0] = normals[static_cast<size_t>(nidx)].x;
                        pv.normal[1] = normals[static_cast<size_t>(nidx)].y;
                        pv.normal[2] = normals[static_cast<size_t>(nidx)].z;
                    }
                } else {
                    pv.normal[1] = 1.0f;
                }
                if (ti != 0) {
                    const int tidx = ti < 0 ? static_cast<int>(uvs.size()) + ti : ti - 1;
                    if (tidx >= 0 && static_cast<size_t>(tidx) < uvs.size()) {
                        pv.uv[0] = uvs[static_cast<size_t>(tidx)].x;
                        pv.uv[1] = uvs[static_cast<size_t>(tidx)].y;
                    }
                }
                pv.color[0] = 0.72f; pv.color[1] = 0.74f; pv.color[2] = 0.78f;
                pv.metallic = 0.1f; pv.roughness = 0.55f;
                face_verts.push_back(static_cast<uint32_t>(sm.vertices.size()));
                sm.vertices.push_back(pv);
            }
            for (size_t i = 1; i + 1 < face_verts.size(); ++i) {
                sm.indices.push_back(face_verts[0]);
                sm.indices.push_back(face_verts[i]);
                sm.indices.push_back(face_verts[i + 1]);
            }
        }
    }
    out.total_triangles = sm.indices.size() / 3;
    if (!sm.vertices.empty()) out.submeshes.push_back(std::move(sm));
    out.loaded = out.total_triangles > 0;
    if (!out.loaded) out.error = "OBJ contains no geometry";
    return out.loaded;
}

std::shared_ptr<SceneAssetGeometry> SceneAssetManager::load_geometry_cached(
    const std::string& format,
    const std::string& local_path) {
    const std::string key = geometry_key(format, local_path);
    auto it = geometry_cache_.find(key);
    if (it != geometry_cache_.end()) {
        return it->second;
    }
    auto geom = decode_geometry(format, local_path);
    if (geom->loaded) {
        geometry_cache_[key] = geom;
    }
    return geom;
}

std::shared_ptr<SceneAssetGeometry> SceneAssetManager::decode_geometry(
    const std::string& format, const std::string& local_path, const CancelDecode& cancelled) {
    auto geom = std::make_shared<SceneAssetGeometry>();
    if (cancelled && cancelled()) return geom;
    if (format == "glb" || format == "gltf") {
        load_gltf(local_path, *geom, cancelled);
    } else if (format == "fbx") {
        load_fbx_scene(local_path, *geom, cancelled);
    } else if (format == "obj") {
        load_obj(local_path, *geom, cancelled);
    } else {
        ImportedSceneSubMesh sm;
        build_procedural_box(sm.vertices, sm.indices, glm::vec3(0.5f), glm::vec3(0.65f, 0.7f, 0.8f), 0.2f, 0.5f);
        geom->total_triangles = sm.indices.size() / 3;
        geom->submeshes.push_back(std::move(sm));
        geom->local_bounds.expand(glm::vec3(-0.5f));
        geom->local_bounds.expand(glm::vec3(0.5f));
        geom->loaded = true;
    }
    if (geom->loaded && !build_scene_texture_mips(geom->textures, cancelled)) geom->loaded = false;
    return geom;
}

SurfaceSemantic parse_surface_semantic(const std::string& label) {
    std::string s;
    s.reserve(label.size());
    for (unsigned char c : label) s.push_back(static_cast<char>(std::tolower(c)));
    if (s == "water" || s == "水面" || s == "水体") return SurfaceSemantic::Water;
    if (s == "lamp" || s == "light" || s == "路灯" || s == "灯具") return SurfaceSemantic::Lamp;
    if (s == "window" || s == "窗户" || s == "窗灯") return SurfaceSemantic::Window;
    if (s == "glass" || s == "玻璃") return SurfaceSemantic::Glass;
    if (s == "metal" || s == "金属") return SurfaceSemantic::Metal;
    if (s == "snow" || s == "雪") return SurfaceSemantic::Snow;
    return SurfaceSemantic::Standard;
}

SurfaceSemantic classify_surface_semantic(const std::string& material_name, const glm::vec3& emissive,
                                          float metallic, float base_alpha, SceneAlphaMode alpha_mode) {
    std::string s;
    s.reserve(material_name.size());
    for (unsigned char c : material_name) s.push_back(static_cast<char>(std::tolower(c)));
    auto has = [&](const char* needle) { return s.find(needle) != std::string::npos; };
    const bool exclude_water = has("inlay") || has("foliage") || has("wall") || has("stone") || has("tile") ||
                               has("rim") || has("border") || has("pipe") || has("nozzle") || has("jet");
    if (!exclude_water && (s == "water" || has("water") || has("pond") || has("lake") || has("river") ||
                           has("pool_water") || has("basin") || has("水面") || has("水池") || has("湖面") || has("泳池"))) {
        return SurfaceSemantic::Water;
    }
    const bool exclude_lamp = has("stonefoot") || has("stone_foot") || has("pillar") || has("base") || has("post") || has("crystal_light");
    if (!exclude_lamp && (has("lantern") || has("lightcore") || has("light_core") || has("pierlamp") || has("groundlight") ||
        has("streetlight") || has("street_light") || has("lamp") || has("bulb") ||
        has("路灯") || has("灯笼") || has("灯芯") || has("灯球"))) {
        return SurfaceSemantic::Lamp;
    }
    if (has("window") || has("窗户") || has("窗灯") || (has("glass") && has("emissive"))) {
        return SurfaceSemantic::Window;
    }
    if (has("glass") || has("crystal") || has("ice") || has("frost") || has("玻璃") ||
        (alpha_mode == SceneAlphaMode::Blend && base_alpha < 0.85f)) {
        return SurfaceSemantic::Glass;
    }
    if (has("gold") || has("brass") || has("bronze") || has("iron") || has("steel") || has("metal") ||
        has("金属") || has("黄金") || metallic >= 0.78f) {
        return SurfaceSemantic::Metal;
    }
    if (has("snow") || has("雪")) {
        return SurfaceSemantic::Snow;
    }
    if (glm::max(emissive.r, glm::max(emissive.g, emissive.b)) > 1.05f) {
        return SurfaceSemantic::Lamp;
    }
    return SurfaceSemantic::Standard;
}

void extract_submesh_light_centroids(ImportedSceneSubMesh& sm, float cell_m, size_t max_lights) {
    sm.auto_light_centroids.clear();
    if (sm.vertices.empty() || max_lights == 0u) return;
    struct Accum { glm::dvec3 sum{0.0}; uint64_t count = 0; };
    std::map<std::tuple<int, int, int>, Accum> cells;
    const float inv_cell = 1.0f / std::max(1.0f, cell_m);
    for (const auto& v : sm.vertices) {
        const int cx = static_cast<int>(std::floor(v.pos[0] * inv_cell));
        const int cy = static_cast<int>(std::floor(v.pos[1] * inv_cell));
        const int cz = static_cast<int>(std::floor(v.pos[2] * inv_cell));
        auto& a = cells[{cx, cy, cz}];
        a.sum += glm::dvec3(v.pos[0], v.pos[1], v.pos[2]);
        ++a.count;
    }
    std::vector<std::pair<uint64_t, glm::vec3>> ranked;
    ranked.reserve(cells.size());
    for (const auto& [_, a] : cells) {
        if (a.count > 0) {
            ranked.emplace_back(a.count, glm::vec3(a.sum / static_cast<double>(a.count)));
        }
    }
    std::sort(ranked.begin(), ranked.end(), [](const auto& a, const auto& b) { return a.first > b.first; });
    const size_t n = std::min(ranked.size(), max_lights);
    sm.auto_light_centroids.reserve(n);
    for (size_t i = 0; i < n; ++i) sm.auto_light_centroids.push_back(ranked[i].second);
}

namespace {
void parse_surface_overrides_json(const nlohmann::json& row,
                                  std::unordered_map<std::string, SurfaceOverride>& out) {
    out.clear();
    if (!row.contains("surfaces") || !row["surfaces"].is_object()) return;
    for (auto it = row["surfaces"].begin(); it != row["surfaces"].end(); ++it) {
        if (!it.value().is_object()) continue;
        const auto& sj = it.value();
        SurfaceOverride ov{};
        if (sj.contains("visible") && sj["visible"].is_boolean()) {
            ov.has_visible = true; ov.visible = sj["visible"].get<bool>();
        }
        if (sj.contains("semantic") && sj["semantic"].is_string()) {
            const auto sem_s = sj["semantic"].get<std::string>();
            if (!sem_s.empty() && sem_s != "auto") {
                ov.has_semantic = true; ov.semantic = parse_surface_semantic(sem_s);
            }
        }
        if (sj.contains("emissive_gain") && sj["emissive_gain"].is_number()) {
            ov.has_emissive_gain = true; ov.emissive_gain = std::clamp(sj["emissive_gain"].get<float>(), 0.0f, 30.0f);
        }
        if (sj.contains("emissive_color") && sj["emissive_color"].is_array() && sj["emissive_color"].size() >= 3) {
            ov.has_emissive_color = true;
            ov.emissive_color = glm::vec3(sj["emissive_color"][0].get<float>(),
                                          sj["emissive_color"][1].get<float>(),
                                          sj["emissive_color"][2].get<float>());
        }
        if (sj.contains("auto_light") && sj["auto_light"].is_boolean()) {
            ov.has_auto_light = true; ov.auto_light = sj["auto_light"].get<bool>();
        }
        if (sj.contains("water_wave_scale") && sj["water_wave_scale"].is_number()) {
            ov.has_water_wave_scale = true; ov.water_wave_scale = std::clamp(sj["water_wave_scale"].get<float>(), 0.0f, 4.0f);
        }
        if (sj.contains("roughness") && sj["roughness"].is_number()) {
            ov.has_roughness = true; ov.roughness = std::clamp(sj["roughness"].get<float>(), 0.04f, 1.0f);
        }
        if (sj.contains("metallic") && sj["metallic"].is_number()) {
            ov.has_metallic = true; ov.metallic = std::clamp(sj["metallic"].get<float>(), 0.0f, 1.0f);
        }
        if (sj.contains("opacity") && sj["opacity"].is_number()) {
            ov.has_opacity = true; ov.opacity = std::clamp(sj["opacity"].get<float>(), 0.0f, 1.0f);
        }
        out[it.key()] = ov;
    }
}
} // namespace

void SceneAssetManager::sync_rows(const nlohmann::json& rows_json, bool defer_geometry) {
    if (!rows_json.is_array()) return;
    std::unordered_map<std::string, nlohmann::json> wanted;
    std::vector<std::string> wanted_order;
    for (const auto& r : rows_json) {
        if (r.is_object() && r.contains("id") && r["id"].is_string()) {
            const auto id = r["id"].get<std::string>();
            if (!wanted.contains(id)) wanted_order.push_back(id);
            wanted[id] = r;
        }
    }
    for (auto it = entries_.begin(); it != entries_.end();) {
        auto wit = wanted.find(it->first);
        if (wit == wanted.end() || wit->second.value("url", "") != it->second.url) {
            it = entries_.erase(it);
        } else {
            ++it;
        }
    }
    std::erase_if(palette_order_, [&](const std::string& id) { return !entries_.contains(id); });
    for (const auto& id : wanted_order) {
        if (!entries_.contains(id)) palette_order_.push_back(id);
    }
    for (const auto& [id, r] : wanted) {
        auto it = entries_.find(id);
        if (it == entries_.end()) {
            ImportedSceneAsset asset;
            asset.id = id;
            asset.palette_serial = ++palette_serial_;
            asset.name = r.value("name", id);
            asset.format = r.value("format", "glb");
            asset.url = r.value("url", "");
            asset.local_path = DeviceModelLibrary::url_to_local_path(asset.url);
            asset.visible = r.value("visible", true);
            asset.locked = r.value("locked", false);
            asset.position = json_v3(r.value("position", nlohmann::json::array()), glm::vec3(0.0f));
            asset.rotation_deg = json_v3(r.value("rotation_deg", nlohmann::json::array()), glm::vec3(0.0f));
            asset.scale = r.value("scale", 1.0f);
            if (r.contains("lights") && r["lights"].is_object()) {
                asset.lights_enabled = r["lights"].value("enabled", true);
                asset.light_intensity_scale = r["lights"].value("intensity", 1.0f);
            } else {
                asset.lights_enabled = r.value("lights_enabled", true);
                asset.light_intensity_scale = r.value("light_intensity", 1.0f);
            }
            parse_surface_overrides_json(r, asset.surface_overrides);
            if (!defer_geometry) {
                assign_geometry(asset, load_geometry_cached(asset.format, asset.local_path));
            } else if (auto cached = geometry_cache_.find(geometry_key(asset.format, asset.local_path));
                       cached != geometry_cache_.end()) {
                assign_geometry(asset, cached->second);
            } else {
                if (!decode_worker_) decode_worker_ = std::make_unique<DecodeWorker>();
                decode_worker_->request(asset.format, asset.local_path);
                asset.awaiting_geometry = true;
            }
            asset.update_transform();
            entries_[id] = std::move(asset);
        } else {
            auto& asset = it->second;
            asset.name = r.value("name", asset.name);
            asset.visible = r.value("visible", asset.visible);
            asset.locked = r.value("locked", asset.locked);
            asset.position = json_v3(r.value("position", nlohmann::json::array()), asset.position);
            asset.rotation_deg = json_v3(r.value("rotation_deg", nlohmann::json::array()), asset.rotation_deg);
            asset.scale = r.value("scale", asset.scale);
            if (r.contains("lights") && r["lights"].is_object()) {
                asset.lights_enabled = r["lights"].value("enabled", asset.lights_enabled);
                asset.light_intensity_scale = r["lights"].value("intensity", asset.light_intensity_scale);
            } else {
                asset.lights_enabled = r.value("lights_enabled", asset.lights_enabled);
                asset.light_intensity_scale = r.value("light_intensity", asset.light_intensity_scale);
            }
            parse_surface_overrides_json(r, asset.surface_overrides);
            asset.update_transform();
        }
    }
    ++revision_;
}

bool SceneAssetManager::poll_pending() {
    if (!decode_worker_) return false;
    const auto ready = decode_worker_->take_ready();
    bool changed = false;
    for (const auto& [key, geometry] : ready) {
        bool used = false;
        for (auto& [_, asset] : entries_) {
            if (!asset.awaiting_geometry || key != geometry_key(asset.format, asset.local_path)) continue;
            assign_geometry(asset, geometry);
            asset.update_transform();
            used = true;
        }
        if (used && geometry->loaded) geometry_cache_[key] = geometry;
        changed |= used;
    }
    if (changed) ++revision_;
    return changed;
}

bool SceneAssetManager::update_animations(double show_seconds) {
    bool any_updated = false;
    const double t_in = std::max(0.0, show_seconds);
    std::vector<glm::vec3> node_t;
    std::vector<glm::quat> node_r;
    std::vector<glm::vec3> node_s;
    std::vector<glm::mat4> node_global;
    std::vector<std::vector<float>> node_weights;
    std::vector<glm::mat4> skin_mats;

    for (auto& [_, asset] : entries_) {
        if (!asset.visible || !asset.loaded || !asset.geometry || !asset.geometry->anim_data) continue;
        const auto& anim = *asset.geometry->anim_data;
        if (anim.clips.empty() && anim.skins.empty()) continue;
        if (asset.animated_seconds_ == t_in) continue;
        asset.animated_seconds_ = t_in;
        if (asset.animated_submeshes.size() != asset.geometry->submeshes.size()) {
            asset.animated_submeshes = asset.geometry->submeshes;
        }

        const size_t ncount = anim.nodes.size();
        node_t.resize(ncount);
        node_r.resize(ncount);
        node_s.resize(ncount);
        node_weights.resize(ncount);
        node_global.assign(ncount, glm::mat4(1.0f));
        for (size_t i = 0; i < ncount; ++i) {
            node_t[i] = anim.nodes[i].t;
            node_r[i] = anim.nodes[i].r;
            node_s[i] = anim.nodes[i].s;
            node_weights[i] = anim.nodes[i].weights;
        }
        if (!anim.clips.empty()) {
            const auto& clip = anim.clips[0];
            const float local_t = clip.duration > 1e-5f
                ? static_cast<float>(std::fmod(t_in, static_cast<double>(clip.duration)))
                : 0.0f;
            for (const auto& ch : clip.channels) {
                if (ch.node < 0 || static_cast<size_t>(ch.node) >= ncount) continue;
                const size_t ni = static_cast<size_t>(ch.node);
                if (ch.path == SceneAnimPath::Weights) {
                    if (node_weights[ni].size() < ch.components) node_weights[ni].resize(ch.components, 0.0f);
                    eval_anim_channel_floats(ch, local_t, node_weights[ni].data(), ch.components);
                } else {
                    float buf[4]{};
                    if (!eval_anim_channel_floats(ch, local_t, buf, 4)) continue;
                    if (ch.path == SceneAnimPath::Translation) node_t[ni] = glm::vec3(buf[0], buf[1], buf[2]);
                    else if (ch.path == SceneAnimPath::Rotation) node_r[ni] = glm::normalize(glm::quat(buf[3], buf[0], buf[1], buf[2]));
                    else if (ch.path == SceneAnimPath::Scale) node_s[ni] = glm::vec3(buf[0], buf[1], buf[2]);
                }
            }
        }
        for (size_t i = 0; i < ncount; ++i) {
            const glm::mat4 local = anim.nodes[i].has_trs
                ? (glm::translate(glm::mat4(1.0f), node_t[i]) * glm::mat4_cast(node_r[i]) * glm::scale(glm::mat4(1.0f), node_s[i]))
                : anim.nodes[i].static_local;
            const int parent = anim.nodes[i].parent;
            node_global[i] = (parent >= 0 && static_cast<size_t>(parent) < i) ? (node_global[static_cast<size_t>(parent)] * local) : local;
            if (anim.nodes[i].light_index >= 0 && static_cast<size_t>(anim.nodes[i].light_index) < asset.lights.size()) {
                auto& l = asset.lights[static_cast<size_t>(anim.nodes[i].light_index)];
                l.local_pos = glm::vec3(node_global[i][3]);
                const glm::vec3 d = glm::mat3(node_global[i]) * anim.nodes[i].light_local_dir;
                if (glm::length(d) > 1e-5f) l.local_dir = glm::normalize(d);
            }
        }

        std::vector<std::vector<glm::mat4>> evaluated_skins(anim.skins.size());
        for (size_t si = 0; si < anim.skins.size(); ++si) {
            const auto& sk = anim.skins[si];
            auto& mats = evaluated_skins[si];
            mats.resize(sk.joints.size(), glm::mat4(1.0f));
            for (size_t ji = 0; ji < sk.joints.size(); ++ji) {
                const int jnode = sk.joints[ji];
                const glm::mat4 g = (jnode >= 0 && static_cast<size_t>(jnode) < ncount) ? node_global[static_cast<size_t>(jnode)] : glm::mat4(1.0f);
                mats[ji] = g * sk.inverse_bind[ji];
            }
        }

        AABB new_local_bounds;
        for (const auto& aprim : anim.primitives) {
            if (aprim.submesh_index >= asset.animated_submeshes.size()) continue;
            auto& verts = asset.animated_submeshes[aprim.submesh_index].vertices;
            if (aprim.vertex_offset + aprim.vertex_count > verts.size()) continue;
            const std::vector<float>* w = nullptr;
            if (!aprim.morph_pos.empty()) {
                if (aprim.node_index >= 0 && static_cast<size_t>(aprim.node_index) < ncount && !node_weights[static_cast<size_t>(aprim.node_index)].empty()) {
                    w = &node_weights[static_cast<size_t>(aprim.node_index)];
                } else {
                    w = &aprim.default_weights;
                }
            }
            const glm::mat4 node_mat = (aprim.node_index >= 0 && static_cast<size_t>(aprim.node_index) < ncount)
                ? node_global[static_cast<size_t>(aprim.node_index)] : glm::mat4(1.0f);
            const glm::mat3 node_nmat = glm::transpose(glm::inverse(glm::mat3(node_mat)));
            const std::vector<glm::mat4>* smats = (aprim.skin_index >= 0 && static_cast<size_t>(aprim.skin_index) < evaluated_skins.size())
                ? &evaluated_skins[static_cast<size_t>(aprim.skin_index)] : nullptr;

            for (uint32_t vi = 0; vi < aprim.vertex_count; ++vi) {
                glm::vec3 p = aprim.rest_pos[vi];
                glm::vec3 n = aprim.rest_nrm[vi];
                if (w && !aprim.morph_pos.empty()) {
                    const size_t tcount = std::min(w->size(), aprim.morph_pos.size());
                    for (size_t ti = 0; ti < tcount; ++ti) {
                        const float wt = (*w)[ti];
                        if (std::abs(wt) <= 1e-6f) continue;
                        if (!aprim.morph_pos[ti].empty()) p += wt * aprim.morph_pos[ti][vi];
                        if (ti < aprim.morph_nrm.size() && !aprim.morph_nrm[ti].empty()) n += wt * aprim.morph_nrm[ti][vi];
                    }
                }
                glm::vec3 wp;
                glm::vec3 wn;
                if (smats && !smats->empty() && vi < aprim.joints4.size()) {
                    const auto j4 = aprim.joints4[vi];
                    const auto w4 = aprim.weights4[vi];
                    const size_t msz = smats->size();
                    const glm::mat4 skin_m =
                        (j4.x < msz ? (*smats)[j4.x] * w4.x : glm::mat4(0.0f)) +
                        (j4.y < msz ? (*smats)[j4.y] * w4.y : glm::mat4(0.0f)) +
                        (j4.z < msz ? (*smats)[j4.z] * w4.z : glm::mat4(0.0f)) +
                        (j4.w < msz ? (*smats)[j4.w] * w4.w : glm::mat4(0.0f));
                    wp = glm::vec3(skin_m * glm::vec4(p, 1.0f));
                    wn = glm::mat3(skin_m) * n;
                } else {
                    wp = glm::vec3(node_mat * glm::vec4(p, 1.0f));
                    wn = node_nmat * n;
                }
                wn = glm::length(wn) > 1e-5f ? glm::normalize(wn) : glm::vec3(0.0f, 1.0f, 0.0f);
                auto& dst = verts[aprim.vertex_offset + vi];
                dst.pos[0] = wp.x; dst.pos[1] = wp.y; dst.pos[2] = wp.z;
                dst.normal[0] = wn.x; dst.normal[1] = wn.y; dst.normal[2] = wn.z;
                new_local_bounds.expand(wp);
            }
        }
        if (new_local_bounds.valid()) {
            asset.local_bounds = new_local_bounds;
            asset.update_transform();
        }
        ++asset.dynamic_revision_;
        any_updated = true;
    }
    return any_updated;
}

void SceneAssetManager::set_asset_pose(const std::string& id, const glm::vec3& position, const glm::vec3& rotation_deg) {
    auto it = entries_.find(id);
    if (it == entries_.end() || it->second.is_world_backdrop()) return;
    it->second.position = position;
    it->second.rotation_deg = rotation_deg;
    it->second.update_transform();
    ++revision_;
}

std::string SceneAssetManager::pick(const Ray& ray, float max_distance) const {
    float best_t = max_distance;
    std::string best_id;
    for (const auto& [id, asset] : entries_) {
        if (!asset.interactive() || !asset.loaded || !asset.world_bounds.valid()) continue;
        float t = 0.0f;
        if (ray_intersects_aabb(ray, asset.world_bounds.min_pt, asset.world_bounds.max_pt, t) && t < best_t) {
            best_t = t;
            best_id = id;
        }
    }
    return best_id;
}

const ImportedSceneAsset* SceneAssetManager::find(const std::string& id) const {
    auto it = entries_.find(id);
    return it != entries_.end() ? &it->second : nullptr;
}

ImportedSceneAsset* SceneAssetManager::find(const std::string& id) {
    auto it = entries_.find(id);
    return it != entries_.end() ? &it->second : nullptr;
}

nlohmann::json SceneAssetManager::inspect() const {
    size_t loaded_count = 0;
    size_t loading_count = 0;
    size_t failed_count = 0;
    size_t tris = 0;
    size_t lights = 0;
    size_t textures = 0;
    nlohmann::json errors = nlohmann::json::object();
    for (const auto& [id, a] : entries_) {
        if (a.loaded && a.geometry) {
            ++loaded_count;
            tris += a.geometry->total_triangles;
            lights += a.lights.size();
            textures += a.geometry->textures.size();
        } else if (a.awaiting_geometry) {
            ++loading_count;
        } else {
            ++failed_count;
            errors[id] = a.error;
        }
    }
    return nlohmann::json{
        {"models", loaded_count},
        {"loading", loading_count},
        {"failed", failed_count},
        {"triangles", tris},
        {"textures", textures},
        {"lights", lights},
        {"activeLights", lights},
        {"errors", errors},
    };
}

} // namespace e3d::dx12
