"""The stage must retain the rig's pulse lengths without reshaping the control track."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from tests.unit.test_godot_stage import _read, _rig

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.infrastructure.godot_stage import export_preview

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("role", "durations", "expected"),
    [
        ("airburst", {"shot_seconds": 0.25, "refill_seconds": 0.42}, {"shot_seconds": 0.25, "refill_seconds": 0.42}),
        ("airburst", {"shot_seconds": 0.0, "refill_seconds": 0.0}, {"shot_seconds": 1e-5, "refill_seconds": 0.0}),
        ("airburst", {"refill_seconds": 0.23}, {"refill_seconds": 0.23}),
        ("airburst", {}, {}),
        ("jet", {"shot_seconds": 0.2, "refill_seconds": 0.3}, {}),
    ],
)
def test_export_preserves_burst_timing(
    tmp_path: Path, role: str, durations: dict[str, float], expected: dict[str, float]
) -> None:
    profile = FixtureProfile(id="profile", channels=("valve", "pump", "R", "G", "B"))
    fixture = FixtureInstance(id="unit", def_id=profile.id, preview_physical={"water": {"role": role, **durations}})
    doc = _rig(bytes([1, 197, 8, 55, 120]), (profile, fixture))
    stage = _read(export_preview(doc, tmp_path / "burst.json"))
    (row,) = stage["fixtures"]
    assert {k: row[k] for k in ("shot_seconds", "refill_seconds") if k in row} == expected
    assert base64.b64decode(stage["samples"]) == bytes([1, 8, 55, 120]) * stage["frame_count"]
