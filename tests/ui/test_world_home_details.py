"""Headless checks for the selected 3D backdrop and fountain clearance copy."""

from __future__ import annotations

import pytest

from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.infrastructure.world_maps import with_world, world_key
from wubaiji.ui.shell._world_home_details import map_details

pytestmark = pytest.mark.unit


def _details(key: str) -> tuple[str, str]:
    feature, hint = map_details(key)
    assert 0 < len(feature.strip()) <= 16
    assert 0 < len(hint.strip()) <= 20
    assert len(feature.splitlines()) == 1
    assert len(hint.splitlines()) == 1
    return feature, "".join(hint.split())


@pytest.mark.parametrize(
    ("key", "landmark"),
    [
        ("tide", "海蚀拱桥"),
        ("cloud", "浮岛风亭"),
        ("aurora", "雪岭观测台"),
        ("forest", "林谷温室"),
        ("ember", "火山裂谷"),
    ],
)
def test_builtin_map_pairs_its_landmark_with_minimum_fountain_radius(key: str, landmark: str) -> None:
    world = next(entry for entry in WORLDS if entry.key == key)
    feature, hint = _details(key)
    assert world.subtitle in feature
    assert landmark in feature
    assert "喷泉" in hint
    assert "半径至少75米" in hint


def test_free_map_describes_custom_scenery_without_promising_clearance() -> None:
    mapped = with_world(ProjectDocument(), "tide")
    free = with_world(mapped, "")
    assert world_key(free) == ""
    feature, hint = _details(world_key(free))
    assert "自建场景" in feature
    assert "保留现有布置" in hint
    assert "导入本地模型" in hint
    assert "75" not in feature + hint


def test_unknown_key_prompts_reselection_without_claiming_a_known_map_or_radius() -> None:
    feature, hint = _details("unavailable-map")
    assert "未识别" in feature
    assert "选择" in hint
    assert "75" not in feature + hint
