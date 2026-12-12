"""Original construction environments for the existing WB3D render session."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_tables import default_environment_state
from wubaiji.ports.services import IRender3DHost


@dataclass(frozen=True, slots=True)
class World:
    key: str
    name: str
    subtitle: str
    mode: Visual3DMode
    hour: float
    azimuth: float
    light_scale: float
    water: tuple[float, float, float]
    cloud_cover: float
    cloud_altitude_km: float
    wave_scale: float
    aerial_distance_m: float
    aurora: bool = False
    fog_extinction: float = 0.0
    stars: bool = False


WORLDS: Final = (
    World(
        "tide",
        "潮汐原",
        "金色落日",
        Visual3DMode.FANTASY_AAA,
        hour=17.68,
        azimuth=1.79,
        light_scale=1.64,
        water=(0.24, 0.15, 0.105),
        cloud_cover=0.36,
        cloud_altitude_km=1.08,
        wave_scale=0.69,
        aerial_distance_m=1700.0,
    ),
    World(
        "cloud",
        "浮云海",
        "青蓝昼光",
        Visual3DMode.ANIME_GENSHIN,
        hour=14.7,
        azimuth=-0.53,
        light_scale=0.86,
        water=(0.021, 0.75, 0.72),
        cloud_cover=0.46,
        cloud_altitude_km=1.65,
        wave_scale=0.57,
        aerial_distance_m=3300.0,
    ),
    World(
        "aurora",
        "极光湾",
        "冷蓝星夜",
        Visual3DMode.FANTASY_AAA,
        hour=21.85,
        azimuth=0.31,
        light_scale=6.35,
        water=(0.02, 0.72, 0.89),
        cloud_cover=0.09,
        cloud_altitude_km=1.28,
        wave_scale=0.37,
        aerial_distance_m=2400.0,
        aurora=True,
        stars=True,
    ),
    World(
        "forest",
        "森屿庭",
        "晨光飞瀑",
        Visual3DMode.FANTASY_AAA,
        hour=7.17,
        azimuth=0.37,
        light_scale=1.47,
        water=(0.02, 0.58, 0.32),
        cloud_cover=0.33,
        cloud_altitude_km=1.18,
        wave_scale=0.43,
        aerial_distance_m=860.0,
        fog_extinction=0.0018,
    ),
    World(
        "ember",
        "熔星环",
        "紫暮熔河",
        Visual3DMode.FANTASY_AAA,
        hour=18.56,
        azimuth=2.12,
        light_scale=2.55,
        water=(0.72, 0.19, 0.31),
        cloud_cover=0.41,
        cloud_altitude_km=1.37,
        wave_scale=0.68,
        aerial_distance_m=1800.0,
        fog_extinction=0.0012,
        stars=True,
    ),
)


def world_environment(key: str) -> dict[str, Any]:
    """Fresh parameters for one environment command, without viewport or fixture changes."""
    world = next((item for item in WORLDS if item.key == key), None)
    if world is None:
        raise ValueError(f"Unknown world: {key!r}")
    return {
        "visual_mode": world.mode,
        "soft_kuwahara": False,
        "solar_hour": world.hour,
        "day_length_seconds": 0.0,
        "azimuth_radians": world.azimuth,
        "sunlight_scale": world.light_scale,
        "water_body_color": world.water,
        "cloud_cover": world.cloud_cover,
        "clouds_enabled": True,
        "atmosphere_enabled": True,
        "water_enabled": True,
        "reflection_enabled": True,
        "fog_extinction": world.fog_extinction,
        "rain_mm_h": 0.0,
        "snow_density": 0.0,
        "art": {
            "sky": True,
            "ocean": True,
            "aerial": True,
            "aerial_distance_m": world.aerial_distance_m,
            "cloud_coverage_bias": 0.0,
            "cloud_altitude_km": world.cloud_altitude_km,
            "wave_scale": world.wave_scale,
            "stars": world.stars,
            "aurora": world.aurora,
            "moon": world.aurora,
        },
        "lighting_policy": {"night_lamp_only": False},
    }


def apply_world(host: IRender3DHost, key: str) -> dict[str, Any]:
    """Return the previous look. Keep the first snapshot when auditioning several worlds."""
    patch = world_environment(key)
    current = getattr(host, "environment_state", {})
    defaults = default_environment_state()
    previous: dict[str, Any] = {}
    for field, value in patch.items():
        if isinstance(value, dict):
            group = current.get(field, {})
            previous[field] = {k: group.get(k, defaults[field][k]) for k in value}
        else:
            previous[field] = current.get(field, defaults[field])
    host.set_environment_state(instant=True, **patch)
    return previous


def restore_world(host: IRender3DHost, snapshot: Mapping[str, Any]) -> None:
    """Restore only the environment fields owned by the construction preview."""
    host.set_environment_state(instant=True, **snapshot)


def world_camera_pose() -> dict[str, Any]:
    """Aim at the build plane so a center click lands at the stage instead of the horizon."""
    return {"target": (0.0, 0.0, 0.0), "distance": 78.0, "yaw": 0.0, "pitch": 0.084, "fov_deg": 39.0}


def focus_world(host: IRender3DHost, *, token: str = "main", construction: bool = False) -> None:
    """Use once on entry or when the operator requests a reset. Leave free navigation enabled."""
    pose = world_camera_pose()
    if construction:
        pose.update(distance=62.0, pitch=0.59, fov_deg=42.0)
    host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_camera(pose=pose, token=token))
