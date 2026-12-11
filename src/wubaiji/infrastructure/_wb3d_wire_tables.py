"""FlatBuffers table builders and normalization helpers for the WB3D wire codec.

Private submodule for `wubaiji.infrastructure._wb3d_wire`.
Matches `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire_fb import _FbBuilder

ENVIRONMENT_ART_KEYS: Final[frozenset[str]] = frozenset(
    {
        "sky",
        "weather",
        "ocean",
        "cloud_coverage_bias",
        "cloud_altitude_km",
        "wave_scale",
        "aerial",
        "aerial_distance_m",
        "stars",
        "aurora",
        "moon",
    }
)

LIGHTING_POLICY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "enabled",
        "integrated_lamps",
        "lamp_intensity",
        "range_m",
        "inner_degrees",
        "outer_degrees",
        "source_radius_m",
        "source_response",
        "volume_response",
        "night_lamp_only",
    }
)


def clamp_finite(value: Any, low: float, high: float, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num):
        return fallback
    return max(low, min(high, num))


def clamp_nonneg(value: Any, fallback: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(num):
        return fallback
    return max(0.0, num)


def as_vec2(val: Any, default: tuple[float, float]) -> tuple[float, float]:
    if isinstance(val, Sequence) and not isinstance(val, (str, bytes)) and len(val) >= 2:
        return (
            clamp_finite(val[0], -1e6, 1e6, default[0]),
            clamp_finite(val[1], -1e6, 1e6, default[1]),
        )
    return default


def as_vec3(val: Any, default: tuple[float, float, float]) -> tuple[float, float, float]:
    if isinstance(val, Sequence) and not isinstance(val, (str, bytes)) and len(val) >= 3:
        return (
            clamp_finite(val[0], -1e6, 1e6, default[0]),
            clamp_finite(val[1], -1e6, 1e6, default[1]),
            clamp_finite(val[2], -1e6, 1e6, default[2]),
        )
    return default


def as_vec4(val: Any, default: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    if isinstance(val, Sequence) and not isinstance(val, (str, bytes)) and len(val) >= 4:
        return (
            clamp_finite(val[0], -1e6, 1e6, default[0]),
            clamp_finite(val[1], -1e6, 1e6, default[1]),
            clamp_finite(val[2], -1e6, 1e6, default[2]),
            clamp_finite(val[3], -1e6, 1e6, default[3]),
        )
    return default


def default_environment_art() -> dict[str, Any]:
    """Return a fresh v2-parity `EnvironmentArt` mapping inside C++ admission bounds."""
    return {
        "sky": True,
        "weather": True,
        "ocean": True,
        "cloud_coverage_bias": 0.0,
        "cloud_altitude_km": 1.4,
        "wave_scale": 1.0,
        "aerial": True,
        "aerial_distance_m": 4200.0,
        "stars": True,
        "aurora": False,
        "moon": True,
    }


def default_lighting_policy() -> dict[str, Any]:
    """Return a fresh `LightingPolicy` mapping inside C++ admission bounds."""
    return {
        "enabled": False,
        "integrated_lamps": True,
        "lamp_intensity": 10.0,
        "range_m": 22.0,
        "inner_degrees": 25.0,
        "outer_degrees": 60.0,
        "source_radius_m": 0.15,
        "source_response": 0.18,
        "volume_response": 1.0,
        "night_lamp_only": False,
    }


def default_environment_state() -> dict[str, Any]:
    """Return a fresh v2-parity `EnvironmentConfig` state (`cloud_cover=0.45`, `clouds_enabled=True`)."""
    return {
        "visual_mode": Visual3DMode.FANTASY_AAA,
        "soft_kuwahara": False,
        "hdr_preview": True,
        "solar_hour": 10.5,
        "day_length_seconds": 0.0,
        "azimuth_radians": 0.4,
        "sunlight_scale": 1.0,
        "water_body_color": (0.025, 0.24, 0.30),
        "cloud_cover": 0.45,
        "fog_extinction": 0.0,
        "rain_mm_h": 0.0,
        "wind_xz": (0.0, 0.0),
        "snow_density": 0.0,
        "wetness": 0.0,
        "gust_amplitude": 0.0,
        "gust_period_seconds": 8.0,
        "atmosphere_enabled": True,
        "rain_enabled": True,
        "water_y": -0.02,
        "contact_splash": True,
        "wind_enabled": False,
        "water_enabled": True,
        "reflection_enabled": True,
        "rain_quality": 1,
        "clouds_enabled": True,
        "device_overlay": True,
        "art": default_environment_art(),
        "lighting_policy": default_lighting_policy(),
    }


def normalize_environment_art(art: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Merge optional `EnvironmentArt` overrides onto v2 defaults within `cpu_admission.cpp` bounds."""
    out = default_environment_art()
    if art is None:
        return out
    for flag in ("sky", "weather", "ocean", "aerial", "stars", "aurora", "moon"):
        if flag in art and art[flag] is not None:
            out[flag] = bool(art[flag])
    if "cloud_coverage_bias" in art and art["cloud_coverage_bias"] is not None:
        out["cloud_coverage_bias"] = clamp_finite(art["cloud_coverage_bias"], -0.3, 0.3, 0.0)
    if "cloud_altitude_km" in art and art["cloud_altitude_km"] is not None:
        out["cloud_altitude_km"] = clamp_finite(art["cloud_altitude_km"], 0.6, 4.0, 1.4)
    if "wave_scale" in art and art["wave_scale"] is not None:
        out["wave_scale"] = clamp_finite(art["wave_scale"], 0.25, 3.0, 1.0)
    if "aerial_distance_m" in art and art["aerial_distance_m"] is not None:
        out["aerial_distance_m"] = clamp_finite(art["aerial_distance_m"], 300.0, 20000.0, 4200.0)
    return out


def apply_lighting_source_preset(policy: dict[str, Any], source: str) -> None:
    """Translate UI `lighting_source` selector values into C++ `LightingPolicy` flags."""
    key = str(source or "").strip().lower()
    if key in ("legacy_compat", "legacy"):
        policy["enabled"] = False
        policy["night_lamp_only"] = False
    elif key in ("physical_sky", "actual"):
        policy["enabled"] = True
        policy["integrated_lamps"] = True
        policy["night_lamp_only"] = False
    elif key == "night_stage":
        policy["enabled"] = True
        policy["integrated_lamps"] = True
        policy["night_lamp_only"] = True


def normalize_lighting_policy(policy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Merge optional `LightingPolicy` overrides onto defaults within `cpu_admission.cpp` bounds."""
    out = default_lighting_policy()
    if policy is None:
        return out
    src = policy.get("source") or policy.get("lighting_source")
    if isinstance(src, str) and src:
        apply_lighting_source_preset(out, src)
    for flag in ("enabled", "integrated_lamps", "night_lamp_only"):
        if flag in policy and policy[flag] is not None:
            out[flag] = bool(policy[flag])
    if "lamp_intensity" in policy and policy["lamp_intensity"] is not None:
        out["lamp_intensity"] = clamp_finite(policy["lamp_intensity"], 0.0, 100.0, 10.0)
    if "range_m" in policy and policy["range_m"] is not None:
        out["range_m"] = clamp_finite(policy["range_m"], 0.1, 50.0, 22.0)
    if "inner_degrees" in policy and policy["inner_degrees"] is not None:
        out["inner_degrees"] = clamp_finite(policy["inner_degrees"], 0.0, 78.0, 25.0)
    if "outer_degrees" in policy and policy["outer_degrees"] is not None:
        out["outer_degrees"] = clamp_finite(policy["outer_degrees"], 0.5, 79.5, 60.0)
    if out["inner_degrees"] >= out["outer_degrees"]:
        out["outer_degrees"] = min(79.5, out["inner_degrees"] + 1.0)
        if out["inner_degrees"] >= out["outer_degrees"]:
            out["inner_degrees"] = max(0.0, out["outer_degrees"] - 1.0)
    if "source_radius_m" in policy and policy["source_radius_m"] is not None:
        out["source_radius_m"] = clamp_finite(policy["source_radius_m"], 0.001, 2.0, 0.15)
    if "source_response" in policy and policy["source_response"] is not None:
        out["source_response"] = clamp_finite(policy["source_response"], 0.0, 1.0, 0.18)
    if "volume_response" in policy and policy["volume_response"] is not None:
        out["volume_response"] = clamp_finite(policy["volume_response"], 0.0, 1.0, 1.0)
    return out


# ── FlatBuffers Sub-Table Builders ───────────────────────────────────────────


def build_environment_art(b: _FbBuilder, art: Mapping[str, Any] | None) -> int:
    cfg = normalize_environment_art(art)
    b.start_table(11)
    b.add_bool(0, bool(cfg["sky"]), default=True, force=True)
    b.add_bool(1, bool(cfg["weather"]), default=True, force=True)
    b.add_bool(2, bool(cfg["ocean"]), default=True, force=True)
    b.add_f32(3, float(cfg["cloud_coverage_bias"]), default=0.0, force=True)
    b.add_f32(4, float(cfg["cloud_altitude_km"]), default=1.4, force=True)
    b.add_f32(5, float(cfg["wave_scale"]), default=1.0, force=True)
    b.add_bool(6, bool(cfg["aerial"]), default=False, force=True)
    b.add_f32(7, float(cfg["aerial_distance_m"]), default=4200.0, force=True)
    b.add_bool(8, bool(cfg["stars"]), default=True, force=True)
    b.add_bool(9, bool(cfg["aurora"]), default=False, force=True)
    b.add_bool(10, bool(cfg["moon"]), default=True, force=True)
    return b.end_table()


def build_lighting_policy(b: _FbBuilder, lighting_policy: Mapping[str, Any] | None) -> int:
    lp = normalize_lighting_policy(lighting_policy)
    b.start_table(10)
    b.add_bool(0, bool(lp["enabled"]), default=False, force=True)
    b.add_bool(1, bool(lp["integrated_lamps"]), default=True, force=True)
    b.add_f32(2, float(lp["lamp_intensity"]), default=10.0, force=True)
    b.add_f32(3, float(lp["range_m"]), default=22.0, force=True)
    b.add_f32(4, float(lp["inner_degrees"]), default=25.0, force=True)
    b.add_f32(5, float(lp["outer_degrees"]), default=60.0, force=True)
    b.add_f32(6, float(lp["source_radius_m"]), default=0.15, force=True)
    b.add_f32(7, float(lp["source_response"]), default=0.18, force=True)
    b.add_f32(8, float(lp["volume_response"]), default=1.0, force=True)
    b.add_bool(9, bool(lp["night_lamp_only"]), default=False, force=True)
    return b.end_table()


def build_weather_key(b: _FbBuilder, entry: Mapping[str, Any]) -> int:
    st = entry.get("state")
    state_off = 0
    if isinstance(st, Mapping):
        wind = as_vec3(st.get("wind_m_s"), (0.0, 0.0, 0.0))
        b.start_table(6)
        b.add_struct_vec3f(0, wind)
        b.add_f32(1, clamp_nonneg(st.get("rain_mm_h", 0.0), 0.0), default=0.0, force=True)
        b.add_f32(2, clamp_finite(st.get("wetness", 0.0), 0.0, 1.0, 0.0), default=0.0, force=True)
        b.add_f32(3, clamp_nonneg(st.get("fog_extinction_per_m", 0.0), 0.0), default=0.0, force=True)
        b.add_f32(4, clamp_finite(st.get("cloud_cover", 0.0), 0.0, 1.0, 0.0), default=0.0, force=True)
        b.add_f32(5, clamp_nonneg(st.get("gust_amplitude_m_s", 0.0), 0.0), default=0.0, force=True)
        state_off = b.end_table()
    b.start_table(2)
    b.add_f64(0, clamp_nonneg(entry.get("time_seconds", 0.0), 0.0), default=0.0, force=True)
    b.add_offset(1, state_off)
    return b.end_table()


def build_imported_water_normal(b: _FbBuilder, cfg: Mapping[str, Any]) -> int:
    path_str = str(cfg.get("path", cfg.get("file", "")) or "")
    path_off = b.create_string(path_str) if path_str else 0
    origin = as_vec2(cfg.get("origin"), (0.0, 0.0))
    tu = as_vec2(cfg.get("tangent_u"), (1.0, 0.0))
    tv = as_vec2(cfg.get("tangent_v"), (0.0, 1.0))
    inv_p = as_vec2(cfg.get("inverse_period"), (1.0, 1.0))
    bump = clamp_nonneg(cfg.get("bump_scale", 0.0), 0.0)
    b.start_table(6)
    b.add_offset(0, path_off)
    b.add_struct_vec2f(1, origin)
    b.add_struct_vec2f(2, tu)
    b.add_struct_vec2f(3, tv)
    b.add_struct_vec2f(4, inv_p)
    b.add_f32(5, bump, default=0.0, force=True)
    return b.end_table()


def build_environment_config(b: _FbBuilder, env: Mapping[str, Any]) -> int:
    """Build full 30-slot `EnvironmentConfig` table (slots 0..29)."""
    defaults = default_environment_state()
    art_off = build_environment_art(b, env.get("art") if isinstance(env.get("art"), Mapping) else None)
    lp_off = build_lighting_policy(
        b, env.get("lighting_policy") if isinstance(env.get("lighting_policy"), Mapping) else None
    )
    wk_raw = env.get("weather_keys")
    wk_off = 0
    if isinstance(wk_raw, Sequence) and not isinstance(wk_raw, (str, bytes)) and wk_raw:
        wk_offsets = [build_weather_key(b, k) for k in wk_raw if isinstance(k, Mapping)]
        if wk_offsets:
            wk_off = b.create_offset_vector(wk_offsets)
    wn_raw = env.get("imported_water_normal")
    wn_off = build_imported_water_normal(b, wn_raw) if isinstance(wn_raw, Mapping) else 0

    wb_in = env.get("water_body_color", defaults["water_body_color"])
    wb_rgb = (
        clamp_nonneg(wb_in[0], 0.025) if isinstance(wb_in, Sequence) and len(wb_in) >= 1 else 0.025,
        clamp_nonneg(wb_in[1], 0.24) if isinstance(wb_in, Sequence) and len(wb_in) >= 2 else 0.24,
        clamp_nonneg(wb_in[2], 0.30) if isinstance(wb_in, Sequence) and len(wb_in) >= 3 else 0.30,
    )
    wind_in = env.get("wind_xz", defaults["wind_xz"])
    wind_pair = (
        clamp_finite(wind_in[0], -100.0, 100.0, 0.0) if isinstance(wind_in, Sequence) and len(wind_in) >= 1 else 0.0,
        clamp_finite(wind_in[1], -100.0, 100.0, 0.0) if isinstance(wind_in, Sequence) and len(wind_in) >= 2 else 0.0,
    )

    b.start_table(30)
    b.add_u8(0, max(0, min(2, int(env.get("visual_mode", defaults["visual_mode"])))), default=0, force=True)
    b.add_bool(1, bool(env.get("soft_kuwahara", False)), default=False, force=True)
    b.add_bool(2, bool(env.get("hdr_preview", True)), default=True, force=True)
    b.add_f32(3, clamp_finite(env.get("solar_hour", 10.5), 0.0, 24.0, 10.5), default=10.5, force=True)
    b.add_f32(4, clamp_nonneg(env.get("day_length_seconds", 0.0), 0.0), default=0.0, force=True)
    b.add_f32(5, clamp_finite(env.get("azimuth_radians", 0.4), -100.0, 100.0, 0.4), default=0.4, force=True)
    b.add_f32(6, clamp_nonneg(env.get("sunlight_scale", 1.0), 1.0), default=1.0, force=True)
    b.add_struct_vec3f(7, wb_rgb)
    b.add_f32(8, clamp_finite(env.get("cloud_cover", 0.45), 0.0, 1.0, 0.45), default=0.0, force=True)
    b.add_f32(9, clamp_nonneg(env.get("fog_extinction", 0.0), 0.0), default=0.0, force=True)
    b.add_f32(10, clamp_nonneg(env.get("rain_mm_h", 0.0), 0.0), default=0.0, force=True)
    b.add_struct_vec2f(11, wind_pair)
    b.add_f32(12, clamp_nonneg(env.get("snow_density", 0.0), 0.0), default=0.0, force=True)
    b.add_f32(13, clamp_finite(env.get("wetness", 0.0), 0.0, 1.0, 0.0), default=0.0, force=True)
    b.add_f32(14, clamp_nonneg(env.get("gust_amplitude", 0.0), 0.0), default=0.0, force=True)
    b.add_f32(15, clamp_finite(env.get("gust_period_seconds", 8.0), 0.5, 3600.0, 8.0), default=8.0, force=True)
    b.add_bool(16, bool(env.get("atmosphere_enabled", True)), default=True, force=True)
    b.add_bool(17, bool(env.get("rain_enabled", True)), default=True, force=True)
    b.add_f32(18, clamp_finite(env.get("water_y", -0.02), -100.0, 100.0, -0.02), default=-0.02, force=True)
    b.add_bool(19, bool(env.get("contact_splash", True)), default=True, force=True)
    b.add_bool(20, bool(env.get("wind_enabled", False)), default=False, force=True)
    b.add_bool(21, bool(env.get("water_enabled", True)), default=True, force=True)
    b.add_bool(22, bool(env.get("reflection_enabled", True)), default=True, force=True)
    b.add_i32(23, max(0, min(2, int(env.get("rain_quality", 1)))), default=1, force=True)
    b.add_bool(24, bool(env.get("clouds_enabled", True)), default=True, force=True)
    b.add_bool(25, bool(env.get("device_overlay", True)), default=True, force=True)
    b.add_offset(26, art_off)
    b.add_offset(27, lp_off)
    b.add_offset(28, wk_off)
    b.add_offset(29, wn_off)
    return b.end_table()


def build_camera_pose(b: _FbBuilder, pose: Mapping[str, Any]) -> int:
    """Build 9-slot `CameraPose` table (`0:eye..8:ortho`)."""
    eye = as_vec3(pose.get("eye"), (0.0, 0.0, 0.0)) if "eye" in pose else None
    target = as_vec3(pose.get("target"), (0.0, 0.0, 0.0)) if "target" in pose else None
    up = as_vec3(pose.get("up"), (0.0, 1.0, 0.0)) if "up" in pose else None
    if "fov_deg" in pose:
        fov_deg = clamp_finite(pose["fov_deg"], 5.0, 150.0, 45.0)
    elif "vertical_fov_radians" in pose:
        fov_deg = clamp_finite(float(pose["vertical_fov_radians"]) * (180.0 / math.pi), 5.0, 150.0, 45.0)
    else:
        fov_deg = 45.0
    yaw = clamp_finite(pose.get("yaw", pose.get("yaw_radians", 0.0)), -1e4, 1e4, 0.0)
    pitch = clamp_finite(pose.get("pitch", pose.get("pitch_radians", 0.12)), -1.56, 1.56, 0.12)
    roll = clamp_finite(pose.get("roll", pose.get("roll_radians", 0.0)), -1e4, 1e4, 0.0)
    distance = clamp_finite(pose.get("distance", 24.0), 0.1, 1e5, 24.0)
    ortho = bool(pose.get("ortho", False))

    b.start_table(9)
    b.add_struct_vec3f(0, eye)
    b.add_struct_vec3f(1, target)
    b.add_struct_vec3f(2, up)
    b.add_f32(3, fov_deg, default=45.0, force=True)
    b.add_f32(4, yaw, default=0.0, force=True)
    b.add_f32(5, pitch, default=0.12, force=True)
    b.add_f32(6, roll, default=0.0, force=True)
    b.add_f32(7, distance, default=24.0, force=True)
    b.add_bool(8, ortho, default=False, force=True)
    return b.end_table()


def build_camera_bookmark(b: _FbBuilder, bm: Mapping[str, Any]) -> int:
    """Build 2-slot `CameraBookmark` table (`0:key (required)`, `1:pose (required)`)."""
    key_off = b.create_string(str(bm.get("key", "")))
    pose_raw = bm.get("pose")
    pose_map: Mapping[str, Any] = pose_raw if isinstance(pose_raw, Mapping) else {}
    pose_off = build_camera_pose(b, pose_map)
    b.start_table(2)
    b.add_offset(0, key_off)
    b.add_offset(1, pose_off)
    return b.end_table()


def build_quality_config(b: _FbBuilder, quality: Mapping[str, Any]) -> int:
    """Build 11-slot `QualityConfig` table (`0..10`)."""
    prof = str(quality.get("b390_profile_json", "") or "")
    prof_off = b.create_string(prof) if prof else 0
    b.start_table(11)
    b.add_u8(0, max(0, min(4, int(quality.get("upscale_mode", 1)))), default=1, force=True)
    b.add_u8(1, max(0, min(4, int(quality.get("xess_quality", 2)))), default=2, force=True)
    b.add_u8(2, max(0, min(4, int(quality.get("fsr_quality", 2)))), default=2, force=True)
    b.add_bool(3, bool(quality.get("frame_gen_enabled", False)), default=False, force=True)
    b.add_f32(4, clamp_finite(quality.get("rcas_sharpness", 0.25), 0.0, 2.0, 0.25), default=0.25, force=True)
    b.add_f32(5, clamp_finite(quality.get("render_scale", 1.0), 0.5, 1.0, 1.0), default=1.0, force=True)
    b.add_u8(6, max(0, min(4, int(quality.get("shadow_quality", 2)))), default=2, force=True)
    b.add_u32(7, max(0, int(quality.get("particle_budget", 250000))), default=250000, force=True)
    b.add_bool(8, bool(quality.get("hdr_display_enabled", False)), default=False, force=True)
    b.add_u32(9, max(0, int(quality.get("max_fps", 120))), default=120, force=True)
    b.add_offset(10, prof_off)
    return b.end_table()


def build_fixture_rig_entry(b: _FbBuilder, f: Mapping[str, Any]) -> int:
    """Build 18-slot `FixtureRigEntry` table (`0..17`)."""
    fid_off = b.create_string(str(f.get("id", "")))
    name_off = b.create_string(str(f["name"])) if f.get("name") else 0
    label_off = b.create_string(str(f["label"])) if f.get("label") else 0
    fam_off = b.create_string(str(f["family"])) if f.get("family") else 0
    dev_off = b.create_string(str(f["device_library_id"])) if f.get("device_library_id") else 0
    lm_off = b.create_string(str(f["light_mode"])) if f.get("light_mode") else 0

    wi_raw = f.get("water_input_ids", f.get("water_inputs"))
    wi_off = 0
    if isinstance(wi_raw, Sequence) and not isinstance(wi_raw, (str, bytes)) and wi_raw:
        wi_off = b.create_string_vector([str(x) for x in wi_raw])

    alc_raw = f.get("alc")
    alc: Mapping[str, Any] = alc_raw if isinstance(alc_raw, Mapping) else {}
    alc_enabled = bool(f.get("alc_enabled", alc.get("enabled", False)))
    alc_target = str(f.get("alc_target_id", alc.get("target", "")) or "")
    alc_target_off = b.create_string(alc_target) if alc_target else 0
    alc_gain = clamp_finite(f.get("alc_gain", alc.get("gain", 1.0)), 0.05, 3.0, 1.0)
    spec_off = b.create_string(str(f["spec_json"])) if f.get("spec_json") else 0

    anchor = as_vec3(f.get("anchor"), (0.0, 0.0, 0.0)) if "anchor" in f else None
    rot_raw = f.get("rotation_deg", f.get("rotation"))
    rot = as_vec3(rot_raw, (0.0, 0.0, 0.0)) if rot_raw is not None else None

    b.start_table(18)
    b.add_offset(0, fid_off)
    b.add_offset(1, name_off)
    b.add_offset(2, label_off)
    b.add_offset(3, fam_off)
    b.add_offset(4, dev_off)
    b.add_u32(5, max(0, int(f.get("universe", 0))), default=0, force=True)
    b.add_i32(6, int(f.get("base_offset", -1)), default=-1, force=True)
    b.add_struct_vec3f(7, anchor)
    b.add_struct_vec3f(8, rot)
    b.add_offset(9, lm_off)
    b.add_offset(10, wi_off)
    b.add_f32(11, clamp_finite(f.get("pipe_loss", 0.0), 0.0, 0.9, 0.0), default=0.0)
    b.add_f32(12, clamp_finite(f.get("check_valve_decay", 0.0), 0.0, 1.0, 0.0), default=0.0)
    b.add_bool(13, alc_enabled, default=False)
    b.add_offset(14, alc_target_off)
    b.add_f32(15, alc_gain, default=1.0)
    b.add_bool(16, bool(f.get("move_in_dry", False)), default=False)
    b.add_offset(17, spec_off)
    return b.end_table()


def build_fixture_pose_update(b: _FbBuilder, u: Mapping[str, Any]) -> int:
    """Build 4-slot `FixturePoseUpdate` table (`0:fixture_id (required)..3:scale`)."""
    fid_off = b.create_string(str(u.get("fixture_id", u.get("id", ""))))
    pos_raw = u.get("position", u.get("anchor"))
    rot_raw = u.get("rotation_deg", u.get("rotation"))
    pos = as_vec3(pos_raw, (0.0, 0.0, 0.0)) if pos_raw is not None else None
    rot = as_vec3(rot_raw, (0.0, 0.0, 0.0)) if rot_raw is not None else None
    b.start_table(4)
    b.add_offset(0, fid_off)
    b.add_struct_vec3f(1, pos)
    b.add_struct_vec3f(2, rot)
    b.add_f32(3, clamp_finite(u.get("scale", 1.0), 0.01, 100.0, 1.0), default=1.0)
    return b.end_table()


def build_visual_object_ref(b: _FbBuilder, ref: Mapping[str, Any]) -> int:
    """Build 3-slot `VisualObjectRef` table (`0:kind`, `1:role`, `2:id`)."""
    role_off = b.create_string(str(ref["role"])) if ref.get("role") else 0
    id_off = b.create_string(str(ref["id"])) if ref.get("id") else 0
    b.start_table(3)
    b.add_u8(0, max(0, min(5, int(ref.get("kind", 0)))), default=0, force=True)
    b.add_offset(1, role_off)
    b.add_offset(2, id_off)
    return b.end_table()


__all__ = [
    "ENVIRONMENT_ART_KEYS",
    "LIGHTING_POLICY_KEYS",
    "apply_lighting_source_preset",
    "as_vec2",
    "as_vec3",
    "as_vec4",
    "build_camera_bookmark",
    "build_camera_pose",
    "build_environment_art",
    "build_environment_config",
    "build_fixture_pose_update",
    "build_fixture_rig_entry",
    "build_imported_water_normal",
    "build_lighting_policy",
    "build_quality_config",
    "build_visual_object_ref",
    "build_weather_key",
    "clamp_finite",
    "clamp_nonneg",
    "default_environment_art",
    "default_environment_state",
    "default_lighting_policy",
    "normalize_environment_art",
    "normalize_lighting_policy",
]
