"""Place an approved batch of Y-up scene points in one project revision."""

from __future__ import annotations

import uuid
from typing import Any, Final

import msgspec

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.scene_snapshot import MAX_VIRTUAL_FILL_POINTS

from .catalog import AUXILIARY_BY_KEY, load_builtin_device_cards

type Point = tuple[float, float, float]
type Points = tuple[Point, ...]

MAX_BATCH: Final = 512
MAX_UNIVERSE: Final = 63999


class UnknownProfileError(ValueError):
    """The requested fixture profile is not in the project or an installed library."""


def library_profiles(doc: ProjectDocument, effects: Any) -> tuple[FixtureProfile, ...]:
    """Prefer authored profiles to library defaults with the same identifier."""
    merged = list(doc.fixture_profiles)
    if effects is not None and hasattr(effects, "list_fixture_profiles"):
        seen = {p.id for p in merged}
        for profile in effects.list_fixture_profiles():
            if profile.id not in seen:
                seen.add(profile.id)
                merged.append(profile)
    return tuple(merged)


def _profile(doc: ProjectDocument, effects: Any, profile_id: str) -> FixtureProfile:
    if profile_id:
        for profile in library_profiles(doc, effects):
            if profile.id == profile_id:
                return profile
        for card in load_builtin_device_cards():
            if card.card_id == profile_id:
                return FixtureProfile(
                    id=card.card_id,
                    name=card.name,
                    family=card.family_id,
                    channel_count=card.channel_count,
                    channels=card.channels,
                )
    raise UnknownProfileError("请从当前工程或设备库选择有效设备。")


def _validate(points: Points) -> None:
    if not isinstance(points, tuple) or not 1 <= len(points) <= MAX_BATCH:
        raise ValueError(f"一次可放置 1 至 {MAX_BATCH} 个对象。")
    for point in points:
        if (
            not isinstance(point, tuple)
            or len(point) != 3
            or not all(type(v) in (int, float) and -1e6 <= v <= 1e6 for v in point)
        ):
            raise ValueError("每个位置都需要有效的 X、Y、Z 米制坐标。")


def _occupied(doc: ProjectDocument, extra: FixtureProfile | None) -> dict[int, bytearray]:
    """Index existing footprints once. Skip universes with unresolved footprints."""
    widths = {p.id: p.effective_channel_count() for p in doc.fixture_profiles}
    if extra is not None:
        widths[extra.id] = extra.effective_channel_count()
    size = DMX_CHANNELS_PER_UNIVERSE
    occupied: dict[int, bytearray] = {}
    for fx in doc.fixtures:
        if fx.universe not in occupied:
            occupied[fx.universe] = bytearray(size)
        row = occupied[fx.universe]
        start = fx.start_channel - 1
        width = widths.get(fx.def_id, 0)
        if width < 1 or start < 0 or start + width > size:
            row[:] = b"\x01" * size
        else:
            row[start : start + width] = b"\x01" * width
    return occupied


def plan_addresses(
    doc: ProjectDocument,
    width: int,
    *,
    count: int = 1,
    universe: int = 1,
    start_channel: int | None = None,
    profile: FixtureProfile | None = None,
) -> tuple[tuple[int, int], ...]:
    """First-fit contiguous one-based DMX spans. No fixture can straddle universes."""
    size = DMX_CHANNELS_PER_UNIVERSE
    if not 1 <= width <= size or not 1 <= count <= MAX_BATCH or not 1 <= universe <= MAX_UNIVERSE:
        raise ValueError("设备通道数、数量或宇宙编号超出范围。")
    occupied = _occupied(doc, profile)
    empty, block = bytearray(size), bytes(width)
    plan: list[tuple[int, int]] = []
    offset = 0
    if start_channel is not None:
        offset = start_channel - 1
        if offset < 0 or occupied.get(universe, empty)[offset : offset + width] != block:
            raise ValueError("该通道范围已占用或超界，请使用智能建议。")
    while len(plan) < count:
        if universe > MAX_UNIVERSE:
            raise ValueError("没有足够的空闲通道，未放置设备。")
        start = occupied.get(universe, empty).find(block, offset)
        if start == -1:
            universe += 1
            offset = 0
            continue
        plan.append((universe, start + 1))
        offset = start + width
    return tuple(plan)


class WorldBuilder:
    """Create when placement starts and call place only after the preview is accepted."""

    def __init__(self, ctx: Any) -> None:
        self._session = ctx.session
        self._source: ProjectDocument = self._session.document
        self._effects = getattr(ctx, "effects", None)

    def _check_target(self) -> None:
        if self._session.document is not self._source:
            raise ValueError("工程或节目已变化，请重新确认位置。")

    def _commit(self, updated: ProjectDocument, label: str, *, patch: bool = False) -> None:
        self._check_target()
        self._source = self._session.replace_document(updated, label=label, record_undo=True, bump_patch_rev=patch)

    def place(self, component: str, points: Points) -> tuple[str, ...]:
        self._check_target()
        if not isinstance(component, str):
            raise ValueError("请选择有效的三维组件。")
        if component.startswith("fixture:"):
            instances = self.place_fixtures(component.removeprefix("fixture:"), points)
            return tuple(fx.id for fx in instances)
        _validate(points)
        spec = AUXILIARY_BY_KEY.get(component)
        if spec is None:
            raise ValueError("请选择有效的三维组件。")
        if spec.op == "import_prompt":
            raise ValueError("请从三维组件库选择本地模型文件。")
        doc = self._source
        env = doc.substores.engine3d_state
        if component == "fill":
            enabled = sum(row.get("enabled", True) is not False for row in env.virtual_fill_points)
            if enabled + len(points) > MAX_VIRTUAL_FILL_POINTS:
                raise ValueError(f"同时启用的虚拟补光点最多为 {MAX_VIRTUAL_FILL_POINTS} 个。")
        first = len(env.scene_assets) + len(env.virtual_fill_points) + 1
        ids = tuple(f"aux_{component}_{uuid.uuid4().hex}" for _ in points)
        entries = tuple(
            {"id": key, "component": component, "name": f"{spec.label} #{i}", "position": list(point)}
            for i, (key, point) in enumerate(zip(ids, points, strict=True), first)
        )
        if component == "fill":
            updated = msgspec.structs.replace(env, virtual_fill_points=(*env.virtual_fill_points, *entries))
        else:
            updated = msgspec.structs.replace(env, scene_assets=(*env.scene_assets, *entries))
        subs = msgspec.structs.replace(doc.substores, engine3d_state=updated)
        self._commit(msgspec.structs.replace(doc, substores=subs), f"放置{spec.label} × {len(ids)}")
        return ids

    def place_fixtures(
        self,
        profile_id: str,
        points: Points,
        *,
        universe: int = 1,
        start_channel: int | None = None,
    ) -> tuple[FixtureInstance, ...]:
        self._check_target()
        _validate(points)
        doc = self._source
        profile = _profile(doc, self._effects, profile_id)
        plan = plan_addresses(
            doc,
            profile.effective_channel_count(),
            count=len(points),
            universe=universe,
            start_channel=start_channel,
            profile=profile,
        )
        fixtures = tuple(
            FixtureInstance(
                id=f"fx_{uuid.uuid4().hex}",
                def_id=profile.id,
                name=f"{profile.name} #{i}",
                universe=uni,
                start_channel=address,
                pos_x=x * 100.0,
                pos_y=z * 100.0,
                pos_z=y * 100.0,
            )
            for i, ((x, y, z), (uni, address)) in enumerate(zip(points, plan, strict=True), len(doc.fixtures) + 1)
        )
        env = doc.substores.engine3d_state
        owned = dict(env.owned_positions)
        owned.update((fx.id, point) for fx, point in zip(fixtures, points, strict=True))
        subs = msgspec.structs.replace(
            doc.substores, engine3d_state=msgspec.structs.replace(env, owned_positions=owned)
        )
        profiles = doc.fixture_profiles
        if doc.get_fixture_profile(profile.id) is None:
            profiles = (*profiles, profile)
        updated = msgspec.structs.replace(
            doc, fixtures=(*doc.fixtures, *fixtures), fixture_profiles=profiles, substores=subs
        )
        self._commit(updated, f"放置{profile.name} × {len(fixtures)}", patch=True)
        return fixtures
