#pragma once
#include <array>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>
#include <string_view>
#include <vector>
namespace e3d::formats {
using Vec3 = std::array<double,3>;
struct Time { std::int64_t ticks=0; std::uint32_t rate=1; double seconds() const; };
struct Point { std::string id; Vec3 position{}, emission{}; double radius=0; };
struct Segment { std::string id; Vec3 from{}, to{}, emission{}; double radius=0; Vec3 emission_from{}; bool has_emission_from=false; };
struct Particle { std::string id; Vec3 position{}, previous{}, emission{}; double radius=0; };
struct VisualFrame { std::vector<Point> drones; std::vector<Segment> lasers; std::vector<Particle> fireworks; };
// Exact source-derived occupancy, not rendered geometry or simulated samples.
// Each change applies on [tick, next_tick); the final change returns to zero.
struct OutputCounts {
 std::uint32_t drone_points=0, laser_segments=0, firework_particles=0;
 std::uint64_t total() const noexcept {return static_cast<std::uint64_t>(drone_points)+laser_segments+firework_particles;}
};
struct OutputChange { std::int64_t tick=0; OutputCounts counts; };
struct Texture { std::string id, path, role, color_space; std::vector<std::uint8_t> bytes; };
struct Surface { std::string id, texture, projection; Vec3 origin{}, extent{}; double wetness_response=0; };
struct Key { std::int64_t tick=0; Vec3 position{}, emission{}; double yaw=0.0; bool has_yaw=false; };
struct DronePoint { Vec3 position{}, emission{}; double radius=0; Vec3 velocity{}; double yaw=0.0; bool has_yaw=false; };
struct Drone { std::string id; bool step=false; double radius=0; std::vector<Key> keys; };
struct LaserPoint { Vec3 position{}, emission{}; bool blank=true; };
struct LaserFrame { std::int64_t tick=0; std::vector<LaserPoint> points; };
struct Laser { std::string id; double radius=0; std::vector<LaserFrame> frames; };
struct Burst {
 std::string id; std::int64_t start=0, duration=0; Vec3 origin{}, velocity{}, acceleration{}, emission{};
 double radius=0, spread=0, trail_seconds=0; std::uint32_t seed=0, count=0;
 std::string pattern;
 Vec3 color_end{}; bool has_color_end=false;
 double drag=-1.0, glitter=-1.0, smoke_density=0.35, flash_intensity=0.8;
 std::uint32_t sub_burst_count=0;
 double sub_burst_delay=0.45;
 Vec3 ring_axis{0.0, 0.0, 1.0};
 double strobe_hz=12.0;
};
struct Limits {
 std::size_t json_bytes=8*1024*1024, asset_bytes=64*1024*1024, total_asset_bytes=128*1024*1024,
             records=100000, particles=100000;
 bool drones_only=false;
 const void* cancellation_context=nullptr;
 bool (*cancelled)(const void*)=nullptr;
};
// Imported snapshots have no mutating access; parser copies all arrays and asset bytes.
class Package {
 std::uint32_t rate_=1; std::int64_t duration_=1;
 std::vector<Drone> drones_; std::vector<Laser> lasers_; std::vector<Burst> bursts_;
 std::vector<Texture> textures_; std::vector<Surface> surfaces_;
 std::vector<OutputChange> output_changes_;
 friend std::shared_ptr<const Package> parse(std::string_view,const std::filesystem::path&,Limits);
public:
 VisualFrame evaluate(Time local_time) const;
 void visit_drone_points(Time local_time, void* user, void (*emit)(void*, const DronePoint&)) const;
 std::size_t drone_count() const noexcept {return drones_.size();}
 const std::vector<Burst>& bursts() const noexcept {return bursts_;}
 const std::vector<Texture>& textures() const noexcept {return textures_;}
 const std::vector<Surface>& surfaces() const noexcept {return surfaces_;}
 std::uint32_t tick_rate() const noexcept {return rate_;}
 std::int64_t duration_ticks() const noexcept {return duration_;}
 const std::vector<OutputChange>& output_changes() const noexcept {return output_changes_;}
};
// Throws std::exception subclasses on malformed/unsupported input. No network, scripts, decoder or hardware IO.
std::shared_ptr<const Package> parse(std::string_view json,const std::filesystem::path& project_root,Limits limits={});
}
