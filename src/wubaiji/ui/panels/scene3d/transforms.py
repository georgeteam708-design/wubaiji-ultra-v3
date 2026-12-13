"""Pure, atomic edits of Y-up fixture and scene component poses."""

from __future__ import annotations

from dataclasses import dataclass

import msgspec

from wubaiji.domain.fixtures import FixtureInstance, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc
from wubaiji.infrastructure._wb3d_wire_tables import as_vec3
from wubaiji.infrastructure.scene_snapshot import Row, Vec, _vector

from .catalog import AUXILIARY_BY_KEY

_ORIGIN: Vec = (0.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class Scene3DTransformView:
    """Editable 3D transform projection in RH Y-up meters for the active selection."""

    fixture_id: str
    fixture_name: str
    x_m: float
    y_m: float
    z_m: float
    universe: int
    start_channel: int
    rotation_deg: Vec | None = None
    count: int = 1
    kind: str = "fixture"
    locked: bool = False


@dataclass(frozen=True, slots=True)
class _Target:
    index: int
    kind: str
    source: FixtureInstance | Row
    locked: bool

    def pose(self, env: Environment3DDoc) -> tuple[Vec, Vec | None]:
        item = self.source
        if isinstance(item, FixtureInstance):
            # The rig adds anchor_m after placement. Never bake that offset into the base position.
            position = resolve_fixture_position_m(item, env.owned_positions)
            rotation = env.owned_orientations.get(item.id)
            if rotation is None:
                rotation = as_vec3(item.preview_physical.get("rotation_deg"), (item.rot_x, item.rot_y, item.rot_z))
            return _checked(position), _checked(rotation)
        position = _checked(item.get("position", _ORIGIN))
        return position, None if self.kind == "fill" else _checked(item.get("rotation_deg", _ORIGIN))


def _checked(value: object) -> Vec:
    # Match SceneSnapshotSync's input range, including its rejection of bool and non-finite values.
    try:
        return _vector(value)
    except ValueError as exc:
        raise ValueError("位置和角度均需三个有效数值，每个数值的绝对值不能超过 1 000 000。") from exc


def _targets(doc: ProjectDocument, ids: tuple[str, ...], fixtures: bool, locked_ids: set[str]) -> tuple[_Target, ...]:
    if not isinstance(ids, tuple) or not ids or any(not isinstance(key, str) or not key.strip() for key in ids):
        raise ValueError("请先选择可编辑的对象。")
    wanted = set(ids)
    found: dict[str, _Target] = {}
    if fixtures:
        for i, fx in enumerate(doc.fixtures):
            if fx.id in wanted:
                if fx.id in found:
                    raise ValueError("设备标识重复，无法确定编辑对象。")
                found[fx.id] = _Target(i, "fixture", fx, fx.id in locked_ids)
    else:
        env = doc.substores.engine3d_state
        for kind, rows in (("asset", env.scene_assets), ("fill", env.virtual_fill_points)):
            for i, row in enumerate(rows):
                key = row.get("id")
                if not isinstance(key, str) or key not in wanted:
                    continue
                if key in found:
                    raise ValueError("组件标识重复，无法确定编辑对象。")
                component = row.get("component", "scene_model")
                landscape = component == "landscape"
                if kind == "asset" and not landscape:
                    _check_component(component)
                locked = landscape or key in locked_ids or bool(row.get("locked"))
                found[key] = _Target(i, kind, row, locked)
    if len(found) != len(ids):
        raise ValueError("选中对象已失效或重复，请重新选择。")
    return tuple(found[key] for key in ids)


def _check_component(component: object) -> None:
    excluded = ("camera", "camera_switcher", "fill")
    if not isinstance(component, str) or component not in AUXILIARY_BY_KEY or component in excluded:
        raise ValueError("该组件不支持位置或角度编辑。")


def read_transform(
    doc: ProjectDocument, ids: tuple[str, ...], *, fixtures: bool, locked_ids: set[str]
) -> Scene3DTransformView | None:
    """Project the primary selection. A locked member protects the entire group."""
    try:
        targets = _targets(doc, ids, fixtures, locked_ids)
        first = targets[0]
        position, rotation = first.pose(doc.substores.engine3d_state)
    except ValueError:
        return None
    item = first.source
    if isinstance(item, FixtureInstance):
        name, universe, channel = item.name, item.universe, item.start_channel
    else:
        name, universe, channel = str(item.get("name") or ids[0]), 0, 0
    return Scene3DTransformView(
        ids[0],
        name,
        *position,
        universe,
        channel,
        rotation_deg=None if any(t.kind == "fill" for t in targets) else rotation,
        count=len(targets),
        kind=first.kind,
        locked=any(t.locked for t in targets),
    )


def _shift(values: Vec, primary: Vec, requested: Vec) -> Vec:
    """Use exact inputs on the primary object, and never round an unedited axis."""
    if values == primary:
        return requested
    return _checked(
        [v if old == new else v + (new - old) for v, old, new in zip(values, primary, requested, strict=True)]
    )


def _edit_fixtures(
    doc: ProjectDocument, targets: tuple[_Target, ...], moved: dict[str, Vec], turned: dict[str, Vec]
) -> ProjectDocument:
    env = doc.substores.engine3d_state
    fixtures = list(doc.fixtures)
    for target in targets:
        fx = fixtures[target.index]
        if fx.id in moved:
            x, y, z = moved[fx.id]
            old_x, old_y, old_z = resolve_fixture_position_m(fx, env.owned_positions)
            # The local TopView origin may differ from a calibrated world origin.
            fx = msgspec.structs.replace(
                fx,
                pos_x=fx.pos_x if x == old_x else x * 100,
                pos_y=fx.pos_y if z == old_z else z * 100,
                pos_z=fx.pos_z if y == old_y else y * 100,
            )
        if fx.id in turned:
            rx, ry, rz = turned[fx.id]
            # MVR prefers an imported quaternion. An explicit Euler edit supersedes it.
            fx = msgspec.structs.replace(fx, rot_x=rx, rot_y=ry, rot_z=rz, installation_quaternion=None)
        fixtures[target.index] = fx
    updated = msgspec.structs.replace(
        env,
        owned_positions=env.owned_positions | moved if moved else env.owned_positions,
        owned_orientations=env.owned_orientations | turned if turned else env.owned_orientations,
    )
    subs = msgspec.structs.replace(doc.substores, engine3d_state=updated)
    return msgspec.structs.replace(doc, fixtures=tuple(fixtures), substores=subs)


def _edit_assets(
    doc: ProjectDocument, targets: tuple[_Target, ...], moved: dict[str, Vec], turned: dict[str, Vec]
) -> ProjectDocument:
    env = doc.substores.engine3d_state
    updates: dict[str, list[Row]] = {}
    for target in targets:
        field = "scene_assets" if target.kind == "asset" else "virtual_fill_points"
        if field not in updates:
            updates[field] = list(env.scene_assets if target.kind == "asset" else env.virtual_fill_points)
        rows = updates[field]
        row = rows[target.index]
        key = row["id"]
        if key in moved or key in turned:
            entry = dict(row)
            if key in moved:
                entry["position"] = list(moved[key])
            if key in turned:
                entry["rotation_deg"] = list(turned[key])
            rows[target.index] = entry
    updated = msgspec.structs.replace(env, **{field: tuple(rows) for field, rows in updates.items()})
    return msgspec.structs.replace(doc, substores=msgspec.structs.replace(doc.substores, engine3d_state=updated))


def apply_transform(
    doc: ProjectDocument,
    ids: tuple[str, ...],
    position: Vec,
    rotation_deg: Vec | None,
    *,
    fixtures: bool,
    locked_ids: set[str],
) -> ProjectDocument:
    """Translate as a group and offset each local Euler triplet without orbiting the primary."""
    targets = _targets(doc, ids, fixtures, locked_ids)
    if any(t.locked for t in targets):
        raise ValueError("选择中含锁定对象，无法应用变换。")
    position = _checked(position)
    if rotation_deg is not None:
        rotation_deg = _checked(rotation_deg)
        if any(t.kind == "fill" for t in targets):
            raise ValueError("补光点仅支持位置编辑。")
    env = doc.substores.engine3d_state
    anchor, angles = targets[0].pose(env)
    moved: dict[str, Vec] = {}
    turned: dict[str, Vec] = {}
    for key, target in zip(ids, targets, strict=True):
        old_pos, old_rot = (anchor, angles) if target is targets[0] else target.pose(env)
        if position != anchor:
            moved[key] = _shift(old_pos, anchor, position)
        if rotation_deg is not None and angles is not None and old_rot is not None and rotation_deg != angles:
            turned[key] = _shift(old_rot, angles, rotation_deg)
    if not moved and not turned:
        return doc
    edit = _edit_fixtures if fixtures else _edit_assets
    return edit(doc, targets, moved, turned)
