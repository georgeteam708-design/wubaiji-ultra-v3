"""A spent water parcel and its original fan slot must share the same roll."""

from __future__ import annotations

import base64
from pathlib import Path

import numpy as np
import pytest
from tests.unit.test_godot_stage import _read, _rig

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.infrastructure._godot_motion import Motion
from wubaiji.infrastructure.godot_stage import export_stage

pytestmark = pytest.mark.unit


def _unit(kind: str, role: str, axes: int, offset: int) -> tuple[FixtureProfile, FixtureInstance]:
    motors = ("motor_x", "motor_y", "motor_z")[:axes]
    profile = FixtureProfile(id=kind, channels=("pump", *motors), motor_ranges=dict.fromkeys(motors, (0, 90)))
    fixture = FixtureInstance(id=kind, def_id=kind, start_channel=offset, preview_physical={"water": {"role": role}})
    return profile, fixture


def test_roll_is_sparse_and_does_not_consume_direction_slots(tmp_path: Path) -> None:
    dual = _unit("dual", "fan", 2, 1)
    jet = _unit("jet", "jet", 3, 4)
    fan = _unit("fan", "fan", 3, 8)
    old = bytes([240, 0, 0, 245, 0, 0, 255])
    data = _read(export_stage(_rig(old, dual, jet), tmp_path / "legacy.json", fps=1))
    assert "roll_count" not in data
    assert "rolls" not in data
    assert all("roll_index" not in row for row in data["fixtures"])
    doc = _rig(old + bytes([249, 0, 0, 255]), dual, jet, fan)
    data = _read(export_stage(doc, tmp_path / "fan.json", fps=65))
    assert data["roll_count"] == 1
    assert [row.get("roll_index") for row in data["fixtures"]] == [None, None, 0]
    assert base64.b64decode(data["rolls"]) == bytes([64]) * 65
    assert base64.b64decode(data["directions"]) == bytes([128, 255, 128]) * 3 * 65
    assert base64.b64decode(data["samples"]) == bytes([240, 0, 0, 0, 245, 0, 0, 0, 249, 0, 0, 0]) * 65


def test_rolled_slot_matches_composed_joints_and_mount() -> None:
    # Real fan mappings use Y-X-Y including an axial motor_z over 540 degrees.
    motion = Motion()
    kinds = ["motor_x", "motor_y", "motor_z"]
    axes = [[0, 1, 0], [1, 0, 0], [0, 1, 0]]
    extents = np.array([70, 70, 270])
    spec = {
        "channels": [(0, -1, kinds[0]), (1, -1, kinds[1]), (2, 3, kinds[2])],
        "joints": [
            {"kind": kind, "role": "rotate", "axis": axis, "min": -limit, "max": limit}
            for kind, axis, limit in zip(kinds, axes, extents, strict=True)
        ],
    }
    metadata = {"role": "fan", "rotation_deg": [20, 75, 5]}
    motion.add(metadata, 5, spec, (), nozzle=True)
    signals = np.random.default_rng(1).integers(0, 256, size=(137, 4))
    row, writer = motion.prepare(len(signals))
    assert writer is not None
    for frame, values in enumerate(signals):
        writer.append(frame, {5: bytes(values.tolist()) + bytes(510)}, b"", frame + 1 == len(signals))
    directions = np.frombuffer(row["directions"], np.uint8).reshape(-1, 3).astype(float) - 128
    assert np.any(np.abs(directions[:, 0]) > 100)
    for values, raw, turn in zip(signals, directions, row["rolls"], strict=True):
        levels = [values[0] / 255, values[1] / 255, (values[2] * 256 + values[3]) / 65535]
        theta = np.deg2rad((2 * np.array(levels) - 1) * extents)
        matrix = np.eye(3)
        for index, angle in zip([1, 0, 2, 1, 0, 1], [*np.deg2rad([75, 20, 5]), *theta], strict=True):
            j, k = (index + 1) % 3, (index + 2) % 3
            step = np.eye(3)
            step[j, j] = step[k, k] = np.cos(angle)
            step[k, j], step[j, k] = np.sin(angle), -np.sin(angle)
            matrix = matrix @ step
        ref = [1, 0, 0] if abs(raw[0]) <= 100 else [0, 0, 1]
        d = raw / np.linalg.norm(raw)
        tangent = np.cross(d, ref)
        tangent /= np.linalg.norm(tangent)
        phase = turn * np.pi / 128
        slot = np.cross(tangent, d) * np.cos(phase) + tangent * np.sin(phase)
        assert np.linalg.norm(matrix[:, 1] - d) < 0.007
        assert np.dot(matrix[:, 0], slot) > np.cos(np.deg2rad(0.85))
