"""Read-only project and fixture details for the engineering strip."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument

if TYPE_CHECKING:
    from wubaiji.application.context import ApplicationContext


@dataclass(frozen=True, slots=True)
class EngineeringSnapshot:
    """Patch occupancy and configured output are independent of live transport state."""

    project_name: str
    dirty: bool
    has_path: bool
    fixture_count: int
    group_count: int
    universe_count: int
    output_count: int
    protocol: str
    selected_count: int
    fixture_name: str
    model: str
    address: str
    position_m: tuple[float, float, float] | None


class EngineeringData:
    """Keep one index per immutable collection, shared across unrelated document edits."""

    def __init__(self, ctx: ApplicationContext) -> None:
        self._session = ctx.session
        self._selection = ctx.selection
        self._last: EngineeringSnapshot | None = None
        self._fixtures: tuple[FixtureInstance, ...] = ()
        self._profiles: tuple[FixtureProfile, ...] = ()
        self._by_id: dict[str, FixtureInstance] = {}
        self._models: dict[str, str] = {}
        self._universe_count = 0
        self._outputs: tuple[int, ...] = ()
        self._output_count = 0
        self._ids: tuple[str, ...] = ()
        self._first: FixtureInstance | None = None
        self._selected_count = 0
        self._positions: dict[str, tuple[float, float, float]] | None = None

    def _index_fixtures(self, fixtures: tuple[FixtureInstance, ...]) -> None:
        by_id: dict[str, FixtureInstance] = {}
        universes: set[int] = set()
        for fixture in fixtures:
            by_id[fixture.id] = fixture
            if 1 <= fixture.universe <= 63999:
                universes.add(fixture.universe)
        self._fixtures = fixtures
        self._by_id = by_id
        self._universe_count = len(universes)

    def _select(self, ids: tuple[str, ...]) -> None:
        # A document replacement can reach the HUD before stale IDs are pruned.
        self._ids = ids
        self._first = None
        self._selected_count = 0
        for key in ids:
            fixture = self._by_id.get(key)
            if fixture is not None:
                self._selected_count += 1
                if self._first is None:
                    self._first = fixture

    def _update_sources(self, doc: ProjectDocument, ids: tuple[str, ...]) -> bool:
        # Retain only the displayed subtrees so a hidden strip cannot pin timeline data.
        patch_changed = doc.fixtures is not self._fixtures
        selection_changed = patch_changed or ids is not self._ids
        if patch_changed:
            self._index_fixtures(doc.fixtures)
        if selection_changed:
            self._select(ids)
        profiles_changed = doc.fixture_profiles is not self._profiles
        if profiles_changed:
            self._profiles = doc.fixture_profiles
            self._models = {profile.id: profile.name for profile in self._profiles}
        outputs = doc.network_config.output_universes
        outputs_changed = outputs is not self._outputs
        if outputs_changed:
            self._outputs = outputs
            self._output_count = len({u for u in outputs if 1 <= u <= 63999})
        positions = doc.substores.engine3d_state.owned_positions
        positions_changed = positions is not self._positions
        self._positions = positions
        return selection_changed or profiles_changed or outputs_changed or positions_changed

    def snapshot(self) -> EngineeringSnapshot:
        doc = self._session.document
        dirty = self._session.is_dirty
        has_path = bool(self._session.file_path)
        previous = self._last
        if (
            not self._update_sources(doc, self._selection.fixture_ids)
            and previous is not None
            and dirty == previous.dirty
            and has_path == previous.has_path
            and doc.metadata.name == previous.project_name
            and len(doc.fixture_groups) == previous.group_count
            and doc.network_config.protocol == previous.protocol
        ):
            return previous

        fx = self._first
        value = EngineeringSnapshot(
            project_name=doc.metadata.name,
            dirty=dirty,
            has_path=has_path,
            fixture_count=len(doc.fixtures),
            group_count=len(doc.fixture_groups),
            universe_count=self._universe_count,
            output_count=self._output_count,
            protocol=str(doc.network_config.protocol),
            selected_count=self._selected_count,
            fixture_name=(fx.name or fx.id) if fx else "",
            model=(self._models.get(fx.def_id) or fx.def_id) if fx else "",
            address=f"U{fx.universe} · {fx.start_channel:03d}" if fx else "",
            position_m=resolve_fixture_position_m(fx, doc.substores.engine3d_state.owned_positions) if fx else None,
        )
        if previous is not None and value == previous:
            return previous
        self._last = value
        return value
