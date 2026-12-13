"""Short map descriptions for the stage picker, independent of Qt and asset loading."""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from wubaiji.infrastructure.world_environments import WORLDS

# These are landmarks in tools/generate_worlds.py. Keep the environment copy in WORLDS.
_LANDMARKS: Final = MappingProxyType(
    {"tide": "海蚀拱桥", "cloud": "浮岛风亭", "aurora": "雪岭观测台", "forest": "林谷温室", "ember": "火山裂谷"}
)
_FEATURES: Final = MappingProxyType(
    {world.key: f"{world.subtitle} · {_LANDMARKS[world.key]}" for world in WORLDS if world.key in _LANDMARKS}
)


def map_details(key: str) -> tuple[str, str]:
    """Describe the authored backdrop only. Existing show objects may occupy the centre."""
    if key == "":
        return "导入模型 · 自建场景", "保留现有布置，可导入本地模型"
    feature = _FEATURES.get(key)
    if feature is None:
        return "未识别地图", "请选择内置地图或自由存档"
    # tests/unit/test_world_meshes.py checks every triangle against this minimum radius.
    return feature, "喷泉预留区半径至少 75 米"
