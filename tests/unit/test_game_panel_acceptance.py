"""Keep panel acceptance scenarios and evidence links in sync with the UI catalogue."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from wubaiji.ui.panels.minimal import get_panel_descriptors
from wubaiji.ui.shell._builtin_registry_specs import PANEL_SPECS

pytestmark = pytest.mark.unit
_GUIDE = Path(__file__).resolve().parents[2] / "docs/engineering/GAME_PANEL_ACCEPTANCE.md"


def test_acceptance_covers_classic_minimal_and_direct_channel_panels_once() -> None:
    expected = [spec.panel_id for spec in PANEL_SPECS]
    expected.extend(item.descriptor.panel_id for item in get_panel_descriptors(None))
    expected.append("channel_controller")
    guide = _GUIDE.read_text(encoding="utf-8")
    headings = re.findall(r"^### .+ `([a-z0-9_]+)`$", guide, re.MULTILINE)
    assert Counter(headings) == Counter(expected)


def test_each_panel_has_a_scenario_visual_motion_and_local_test_evidence() -> None:
    guide = _GUIDE.read_text(encoding="utf-8")
    for section in re.split(r"^#{2,3} ", guide, flags=re.MULTILINE):
        title, _, body = section.partition("\n")
        if not title.endswith("`"):
            continue
        for field in ("[Qt](", "**Godot ", "**操作** ", "**视觉** ", "**动效** ", "**测试** "):
            assert any(
                line.startswith("- " + field) and line.removeprefix("- " + field).strip() for line in body.splitlines()
            ), (title, field)
        test_line = next(line for line in body.splitlines() if line.startswith("- **测试** "))
        assert re.search(r"\(\.\./\.\./tests/(?:(?:unit|ui)/test_\w+\.py|godot/test_\w+\.gd)\)", test_line), title
    for target in re.findall(r"\]\(([^)]+)\)", guide):
        if target.startswith("#"):
            assert f"\n## {target[1:]}\n" in guide, target
        elif not target.startswith("https://"):
            assert (_GUIDE.parent / target.partition("#")[0]).is_file(), target
