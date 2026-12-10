"""Observable single-source-of-truth SelectionStore shared live across Classic & Minimal modes.

Strictly Qt-free, thread-safe, zero global singletons.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Final

import msgspec

from wubaiji.domain.enums import UiMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.services import IEventBus, UnsubscribeFn

CLASSIC_WORKSPACES: Final[tuple[str, ...]] = (
    "construction",
    "arrangement",
    "control",
    "oarsmen",
    "quad",
)
MINIMAL_WORKSPACE: Final[str] = "minimal_studio"
ALL_WORKSPACES: Final[tuple[str, ...]] = (*CLASSIC_WORKSPACES, MINIMAL_WORKSPACE)

TOPIC_SELECTION_CHANGED: Final[str] = "selection.changed"
TOPIC_FIXTURES_CHANGED: Final[str] = "selection.fixtures_changed"
TOPIC_TRACKS_CHANGED: Final[str] = "selection.tracks_changed"
TOPIC_CLIPS_CHANGED: Final[str] = "selection.clips_changed"
TOPIC_PROGRAMME_CHANGED: Final[str] = "selection.programme_changed"
TOPIC_UI_MODE_CHANGED: Final[str] = "selection.ui_mode_changed"


def _dedupe_ordered(items: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in items:
        item = str(raw).strip()
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return tuple(ordered)


class SelectionSnapshot(msgspec.Struct, frozen=True):
    """Immutable snapshot of active workbench selection and UI presentation mode."""

    fixture_ids: tuple[str, ...] = ()
    track_ids: tuple[str, ...] = ()
    clip_ids: tuple[str, ...] = ()
    active_programme_id: str = ""
    ui_mode: UiMode = UiMode.CLASSIC
    active_workspace: str = "construction"
    classic_workspace: str = "construction"
    revision: int = 0
    source: str = ""


class SelectionStore:
    """Observable single source of truth shared between all 5 Classic workspaces & Minimal mode."""

    def __init__(
        self,
        *,
        event_bus: IEventBus | None = None,
        initial_ui_mode: UiMode = UiMode.CLASSIC,
        initial_workspace: str = "construction",
        active_programme_id: str = "",
    ) -> None:
        classic_ws = initial_workspace if initial_workspace in CLASSIC_WORKSPACES else "construction"
        active_ws = MINIMAL_WORKSPACE if initial_ui_mode == UiMode.MINIMAL else classic_ws
        self._lock = threading.RLock()
        self._event_bus = event_bus
        self._listeners: list[Callable[[SelectionSnapshot], None]] = []
        self._snapshot = SelectionSnapshot(
            active_programme_id=str(active_programme_id or ""),
            ui_mode=initial_ui_mode,
            active_workspace=active_ws,
            classic_workspace=classic_ws,
            revision=0,
        )

    @property
    def snapshot(self) -> SelectionSnapshot:
        with self._lock:
            return self._snapshot

    @property
    def fixture_ids(self) -> tuple[str, ...]:
        with self._lock:
            return self._snapshot.fixture_ids

    @property
    def track_ids(self) -> tuple[str, ...]:
        with self._lock:
            return self._snapshot.track_ids

    @property
    def clip_ids(self) -> tuple[str, ...]:
        with self._lock:
            return self._snapshot.clip_ids

    @property
    def active_programme_id(self) -> str:
        with self._lock:
            return self._snapshot.active_programme_id

    @property
    def ui_mode(self) -> UiMode:
        with self._lock:
            return self._snapshot.ui_mode

    @property
    def active_workspace(self) -> str:
        with self._lock:
            return self._snapshot.active_workspace

    @property
    def classic_workspace(self) -> str:
        with self._lock:
            return self._snapshot.classic_workspace

    @property
    def revision(self) -> int:
        with self._lock:
            return self._snapshot.revision

    def subscribe(self, handler: Callable[[SelectionSnapshot], None]) -> UnsubscribeFn:
        """Subscribe to every SelectionSnapshot revision bump."""
        with self._lock:
            self._listeners.append(handler)

        def _unsubscribe() -> None:
            with self._lock:
                if handler in self._listeners:
                    self._listeners.remove(handler)

        return _unsubscribe

    def _commit(
        self,
        new_snapshot: SelectionSnapshot,
        changed_topics: tuple[str, ...],
    ) -> SelectionSnapshot:
        with self._lock:
            self._snapshot = new_snapshot
            listeners = tuple(self._listeners)
            bus = self._event_bus
        for listener in listeners:
            listener(new_snapshot)
        if bus is not None:
            bus.publish(TOPIC_SELECTION_CHANGED, new_snapshot)
            for topic in changed_topics:
                bus.publish(topic, new_snapshot)
        return new_snapshot

    def set_fixtures(self, fixture_ids: Sequence[str], *, source: str = "") -> SelectionSnapshot:
        """Replace ordered fixture selection (deduplicated preserving selection order)."""
        ordered = _dedupe_ordered(fixture_ids)
        with self._lock:
            cur = self._snapshot
            if ordered == cur.fixture_ids:
                return cur
            nxt = msgspec.structs.replace(
                cur,
                fixture_ids=ordered,
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, (TOPIC_FIXTURES_CHANGED,))

    def toggle_fixture(self, fixture_id: str, *, source: str = "") -> SelectionSnapshot:
        """Toggle a single fixture ID while keeping existing selection order intact."""
        fid = str(fixture_id).strip()
        if not fid:
            return self.snapshot
        with self._lock:
            current = list(self._snapshot.fixture_ids)
            if fid in current:
                current.remove(fid)
            else:
                current.append(fid)
        return self.set_fixtures(current, source=source)

    def clear_fixtures(self, *, source: str = "") -> SelectionSnapshot:
        return self.set_fixtures((), source=source)

    def set_tracks(self, track_ids: Sequence[str], *, source: str = "") -> SelectionSnapshot:
        ordered = _dedupe_ordered(track_ids)
        with self._lock:
            cur = self._snapshot
            if ordered == cur.track_ids:
                return cur
            nxt = msgspec.structs.replace(
                cur,
                track_ids=ordered,
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, (TOPIC_TRACKS_CHANGED,))

    def set_clips(self, clip_ids: Sequence[str], *, source: str = "") -> SelectionSnapshot:
        ordered = _dedupe_ordered(clip_ids)
        with self._lock:
            cur = self._snapshot
            if ordered == cur.clip_ids:
                return cur
            nxt = msgspec.structs.replace(
                cur,
                clip_ids=ordered,
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, (TOPIC_CLIPS_CHANGED,))

    def set_active_programme(self, programme_id: str, *, source: str = "") -> SelectionSnapshot:
        pid = str(programme_id or "").strip()
        with self._lock:
            cur = self._snapshot
            if pid == cur.active_programme_id:
                return cur
            nxt = msgspec.structs.replace(
                cur,
                active_programme_id=pid,
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, (TOPIC_PROGRAMME_CHANGED,))

    def set_ui_mode(
        self,
        ui_mode: UiMode,
        *,
        workspace: str | None = None,
        source: str = "",
    ) -> SelectionSnapshot:
        """Switch between Classic and Minimal mode while preserving live selection state."""
        with self._lock:
            cur = self._snapshot
            classic_ws = cur.classic_workspace
            if ui_mode == UiMode.MINIMAL:
                active_ws = MINIMAL_WORKSPACE
            else:
                if workspace is not None:
                    if workspace not in CLASSIC_WORKSPACES:
                        raise ValueError(f"Unsupported Classic workspace: {workspace!r}")
                    classic_ws = workspace
                active_ws = classic_ws
            if ui_mode == cur.ui_mode and active_ws == cur.active_workspace and classic_ws == cur.classic_workspace:
                return cur
            nxt = msgspec.structs.replace(
                cur,
                ui_mode=ui_mode,
                active_workspace=active_ws,
                classic_workspace=classic_ws,
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, (TOPIC_UI_MODE_CHANGED,))

    def set_workspace(self, workspace: str, *, source: str = "") -> SelectionSnapshot:
        """Activate any of the 6 supported Classic or Minimal workspaces."""
        ws = str(workspace or "").strip()
        if ws == MINIMAL_WORKSPACE:
            return self.set_ui_mode(UiMode.MINIMAL, source=source)
        if ws not in CLASSIC_WORKSPACES:
            raise ValueError(f"Unsupported workspace {ws!r}; expected one of {ALL_WORKSPACES}")
        return self.set_ui_mode(UiMode.CLASSIC, workspace=ws, source=source)

    def toggle_ui_mode(self, *, source: str = "") -> SelectionSnapshot:
        """Flip between Classic (restoring remembered workspace) and Minimal mode."""
        target = UiMode.MINIMAL if self.ui_mode == UiMode.CLASSIC else UiMode.CLASSIC
        return self.set_ui_mode(target, source=source)

    def clear_all(self, *, source: str = "") -> SelectionSnapshot:
        """Clear fixture, track, and clip selections while keeping active programme & UI mode."""
        with self._lock:
            cur = self._snapshot
            if not (cur.fixture_ids or cur.track_ids or cur.clip_ids):
                return cur
            topics: list[str] = []
            if cur.fixture_ids:
                topics.append(TOPIC_FIXTURES_CHANGED)
            if cur.track_ids:
                topics.append(TOPIC_TRACKS_CHANGED)
            if cur.clip_ids:
                topics.append(TOPIC_CLIPS_CHANGED)
            nxt = msgspec.structs.replace(
                cur,
                fixture_ids=(),
                track_ids=(),
                clip_ids=(),
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, tuple(topics))

    def prune_to_document(self, document: ProjectDocument, *, source: str = "document_prune") -> SelectionSnapshot:
        """Drop any selected IDs that no longer exist in `document`."""
        valid_fixtures = {fx.id for fx in document.fixtures}
        all_tracks = list(document.tracks)
        for prog in document.programs:
            all_tracks.extend(prog.tracks)
        valid_tracks = {tr.id for tr in all_tracks}
        valid_clips = {cl.id for tr in all_tracks for cl in tr.clips}
        valid_programmes = {prog.id for prog in document.programs}

        with self._lock:
            cur = self._snapshot
            new_fx = tuple(fid for fid in cur.fixture_ids if fid in valid_fixtures)
            new_tr = tuple(tid for tid in cur.track_ids if tid in valid_tracks)
            new_cl = tuple(cid for cid in cur.clip_ids if cid in valid_clips)
            new_prog = cur.active_programme_id
            if valid_programmes and (not new_prog or new_prog not in valid_programmes):
                active = document.active_program()
                new_prog = active.id if active is not None else ""

            topics: list[str] = []
            if new_fx != cur.fixture_ids:
                topics.append(TOPIC_FIXTURES_CHANGED)
            if new_tr != cur.track_ids:
                topics.append(TOPIC_TRACKS_CHANGED)
            if new_cl != cur.clip_ids:
                topics.append(TOPIC_CLIPS_CHANGED)
            if new_prog != cur.active_programme_id:
                topics.append(TOPIC_PROGRAMME_CHANGED)
            if not topics:
                return cur
            nxt = msgspec.structs.replace(
                cur,
                fixture_ids=new_fx,
                track_ids=new_tr,
                clip_ids=new_cl,
                active_programme_id=new_prog,
                revision=cur.revision + 1,
                source=source,
            )
        return self._commit(nxt, tuple(topics))


__all__ = [
    "ALL_WORKSPACES",
    "CLASSIC_WORKSPACES",
    "MINIMAL_WORKSPACE",
    "TOPIC_CLIPS_CHANGED",
    "TOPIC_FIXTURES_CHANGED",
    "TOPIC_PROGRAMME_CHANGED",
    "TOPIC_SELECTION_CHANGED",
    "TOPIC_TRACKS_CHANGED",
    "TOPIC_UI_MODE_CHANGED",
    "SelectionSnapshot",
    "SelectionStore",
]
