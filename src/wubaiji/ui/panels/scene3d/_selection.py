"""Transient scene selection shared by the object tree, placement and the inspector."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from wubaiji.application.project_session import TOPIC_PROJECT_CREATED, TOPIC_PROJECT_OPENED
from wubaiji.domain.project import ProjectDocument

_REQUEST = "scene3d.selection.request"


class SceneSelection:
    """Keep asset IDs out of the application's fixture selection and out of project files."""

    def __init__(self, ctx: Any) -> None:
        self.store = getattr(ctx, "selection", None)
        self.assets: tuple[str, ...] = ()
        self.item = "env:scene_quality" if not self.fixtures else ""
        self.locked: set[str] = set()
        self.hidden: set[str] = set()
        self._listeners: list[Callable[[bool], None]] = []
        self._previous = self.fixtures
        if self.store is not None and hasattr(self.store, "subscribe"):
            self.store.subscribe(self._selection_changed)
        session = getattr(ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            session.subscribe_changes(self._document_changed)

    @property
    def fixtures(self) -> tuple[str, ...]:
        direct = getattr(self.store, "fixture_ids", None)
        if direct is not None:
            return tuple(direct)
        snapshot = getattr(self.store, "snapshot", None)
        snap = snapshot() if callable(snapshot) else snapshot
        return tuple(getattr(snap, "fixture_ids", getattr(self.store, "selected_fixture_ids", ())))

    def subscribe(self, handler: Callable[[bool], None]) -> Callable[[], None]:
        self._listeners.append(handler)
        return lambda: self._listeners.remove(handler)

    def notify(self, *, selection: bool = False) -> None:
        for fn in tuple(self._listeners):
            fn(selection)

    def _document_changed(self, doc: ProjectDocument) -> None:
        if self.assets:
            env = doc.substores.engine3d_state
            valid = {str(row.get("id")) for rows in (env.scene_assets, env.virtual_fill_points) for row in rows}
            self.assets = tuple(key for key in self.assets if key in valid)
        self.notify()

    def reset(self, _event: object) -> None:
        self.assets = ()
        self.item = "env:scene_quality" if not self.fixtures else ""
        self.hidden.clear()
        self.locked.clear()
        self.notify()

    def _selection_changed(self, _snapshot: object) -> None:
        current = self.fixtures
        if self._previous == current:
            return
        self._previous = current
        if current:
            self.assets = ()
            self.item = ""
        self.notify(selection=True)

    def select(self, ids: Sequence[str], *, fixtures: bool = False, item: str = "") -> None:
        keys = tuple(dict.fromkeys(key for key in ids if key))
        target = keys if fixtures else ()
        assets = () if fixtures else keys
        changed = (self.assets, self.item) != (assets, item)
        self.assets, self.item = assets, item
        if target != self.fixtures and self.store is not None and hasattr(self.store, "set_fixtures"):
            self.store.set_fixtures(target)
            # Lightweight standalone panel contexts may not expose a subscription API.
            if not hasattr(self.store, "subscribe"):
                self._selection_changed(None)
        elif changed:
            self.notify(selection=True)


def scene_selection(ctx: Any) -> SceneSelection:
    """Resolve once per consumer via the context's synchronous in-process bus.

    A builder can run before either dock has been created. The bus owns the state for
    this context's lifetime, without a process-wide cache or fields on SelectionStore.
    """
    bus = getattr(ctx, "events", None)
    if bus is None:
        return SceneSelection(ctx)
    existing: list[SceneSelection] = []
    bus.publish(_REQUEST, existing.append)
    if existing:
        return existing[0]
    selection = SceneSelection(ctx)
    bus.subscribe(_REQUEST, lambda receive: receive(selection))
    bus.subscribe(TOPIC_PROJECT_CREATED, selection.reset)
    bus.subscribe(TOPIC_PROJECT_OPENED, selection.reset)
    return selection
