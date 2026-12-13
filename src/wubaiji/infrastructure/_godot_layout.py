"""Apply game TopView anchor moves in X/Z without baking the nozzle or lamp offset."""

from __future__ import annotations

import math
from struct import pack
from typing import TYPE_CHECKING

import msgspec
from msgspec.structs import replace

from wubaiji.domain.fixtures import resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument

from ._godot_arrangement import Identifier
from ._wb3d_wire_tables import as_vec3
from .scene_snapshot import Vec, _vector

if TYPE_CHECKING:
    from .godot_stage import _Rig


class LayoutEdit(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """One changed DeviceIndex row. Unpatched draft points have no project identity."""

    id: Identifier
    row: int
    position: Vec

    def __post_init__(self) -> None:
        if not self.id.strip() or self.row < 0 or not all(-1e6 <= v <= 1e6 for v in self.position):
            raise ValueError("平面设备或位置无效")


def _base_coordinate(value: float, anchor: float, base: float, offset: float) -> float:
    # Plan.points is a PackedVector2Array. Editing just Z must not quantize the
    # original double-precision X, including when a calibrated TopView differs.
    projected = pack("<f", value)
    if projected == pack("<f", anchor):
        return base
    if projected == pack("<f", offset):
        return 0.0
    return value - offset


def move_layout(document: ProjectDocument, changes: tuple[LayoutEdit, ...], rig: _Rig) -> ProjectDocument:
    """Match game/probe/device_index.gd order, then apply absolute metre anchors once."""
    rows = [*rig.fixtures, *(row for row in rig.devices if "lamp_index" in row)]
    indexes = {fixture.id: i for i, fixture in enumerate(document.fixtures)}
    if len(indexes) != len(document.fixtures) or len({change.id for change in changes}) != len(changes):
        raise ValueError("平面设备编号重复")
    env = document.substores.engine3d_state
    fixtures = list(document.fixtures)
    moved: dict[str, Vec] = {}
    for change in changes:
        if change.row >= len(rows) or rows[change.row]["id"] != change.id or change.id not in indexes:
            raise ValueError("平面设备与舞台索引不一致，请重新打开工程")
        anchor = _vector(rows[change.row]["position"])
        x, y, z = change.position
        if not math.isclose(y, anchor[1], rel_tol=1e-15, abs_tol=1e-9):
            raise ValueError("平面编辑不能修改设备高度")
        index = indexes[change.id]
        fixture = fixtures[index]
        offset = as_vec3(fixture.preview_physical.get("anchor_m"), (0, 0, 0))
        old_x, height, old_z = resolve_fixture_position_m(fixture, env.owned_positions)
        new_x = _base_coordinate(x, anchor[0], old_x, offset[0])
        new_z = _base_coordinate(z, anchor[2], old_z, offset[2])
        if new_x == old_x and new_z == old_z:
            continue
        try:
            moved[change.id] = _vector((new_x, height, new_z))
        except ValueError as exc:
            raise ValueError("平面设备扣除安装偏移后超出场景范围") from exc
        # Same axis and unit convention as the Qt scene inspector. Preserve any
        # untouched local coordinates, raw import fields and installation pose.
        fixtures[index] = replace(
            fixture,
            pos_x=fixture.pos_x if new_x == old_x else new_x * 100,
            pos_y=fixture.pos_y if new_z == old_z else new_z * 100,
        )
    if not moved:
        return document
    updated = replace(env, owned_positions=env.owned_positions | moved)
    return replace(document, fixtures=tuple(fixtures), substores=replace(document.substores, engine3d_state=updated))
