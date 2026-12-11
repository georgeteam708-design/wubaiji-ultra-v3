"""Typed Command protocol, CommandBus with atomic undo & transaction batching, and pure-L2 UndoService.

Strictly Qt-free, zero global singletons, zero private attribute mutation.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Final, Protocol, runtime_checkable

import msgspec

from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument, ProjectMetadata, UndoPatch
from wubaiji.domain.timeline import Clip, LoopRegion, TimelineMarker, Track
from wubaiji.ports.services import IClock, IEventBus, IProjectSession, IUndoService

TOPIC_COMMAND_EXECUTED: Final[str] = "command.executed"
TOPIC_COMMAND_UNDONE: Final[str] = "command.undone"
TOPIC_COMMAND_REDONE: Final[str] = "command.redone"
TOPIC_TRANSACTION_COMMITTED: Final[str] = "command.transaction_committed"
TOPIC_TRANSACTION_ROLLED_BACK: Final[str] = "command.transaction_rolled_back"


class CommandEvent(msgspec.Struct, frozen=True):
    """Notification payload emitted by `CommandBus` onto `IEventBus`."""

    kind: str  # execute | undo | redo | transaction_commit | transaction_rollback
    label: str
    revision: int
    patch_rev: int
    can_undo: bool
    can_redo: bool


@runtime_checkable
class Command(Protocol):
    """Pure functional transformation over an immutable `ProjectDocument`."""

    @property
    def label(self) -> str: ...

    @property
    def bump_patch_rev(self) -> bool: ...

    def apply(self, document: ProjectDocument) -> ProjectDocument: ...


@dataclass(frozen=True, slots=True)
class TransformDocumentCommand:
    """Generic typed functional document transformation command."""

    transform: Callable[[ProjectDocument], ProjectDocument]
    label: str = "Edit project"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        return self.transform(document)


@dataclass(frozen=True, slots=True)
class SetProjectMetadataCommand:
    """Replace `ProjectDocument.metadata`."""

    metadata: ProjectMetadata
    label: str = "Update project metadata"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        return msgspec.structs.replace(document, metadata=self.metadata)


@dataclass(frozen=True, slots=True)
class UpsertTrackCommand:
    """Insert or replace a `Track` on the active program (or root) tracks."""

    track: Track
    label: str = "Upsert track"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        tracks = list(get_document_tracks(document))
        for idx, existing in enumerate(tracks):
            if existing.id == self.track.id:
                tracks[idx] = self.track
                return with_document_tracks(document, tracks)
        tracks.append(self.track)
        return with_document_tracks(document, tracks)


@dataclass(frozen=True, slots=True)
class DeleteTrackCommand:
    """Delete a `Track` by ID from the active program (or root) tracks."""

    track_id: str
    label: str = "Delete track"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        current_tracks = get_document_tracks(document)
        remaining = tuple(tr for tr in current_tracks if tr.id != self.track_id)
        if len(remaining) == len(current_tracks):
            return document
        return with_document_tracks(document, remaining)


@dataclass(frozen=True, slots=True)
class UpsertClipCommand:
    """Insert or replace a `Clip` on `track_id` in the active program (or root) tracks."""

    track_id: str
    clip: Clip
    label: str = "Upsert clip"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        updated_tracks: list[Track] = []
        found_track = False
        for tr in get_document_tracks(document):
            if tr.id != self.track_id:
                updated_tracks.append(tr)
                continue
            found_track = True
            clips = list(tr.clips)
            clip_to_store = msgspec.structs.replace(self.clip, track_id=self.track_id)
            replaced = False
            for idx, existing in enumerate(clips):
                if existing.id == clip_to_store.id:
                    clips[idx] = clip_to_store
                    replaced = True
                    break
            if not replaced:
                clips.append(clip_to_store)
            clips.sort(key=lambda c: (c.start_time, c.id))
            updated_tracks.append(msgspec.structs.replace(tr, clips=tuple(clips)))
        if not found_track:
            raise KeyError(f"Track not found: {self.track_id!r}")
        return with_document_tracks(document, updated_tracks)


@dataclass(frozen=True, slots=True)
class DeleteClipCommand:
    """Remove `clip_id` from `track_id` in the active program (or root) tracks."""

    track_id: str
    clip_id: str
    label: str = "Delete clip"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        updated_tracks: list[Track] = []
        changed = False
        for tr in get_document_tracks(document):
            if tr.id != self.track_id:
                updated_tracks.append(tr)
                continue
            remaining = tuple(c for c in tr.clips if c.id != self.clip_id)
            if len(remaining) != len(tr.clips):
                changed = True
            updated_tracks.append(msgspec.structs.replace(tr, clips=remaining))
        if not changed:
            return document
        return with_document_tracks(document, updated_tracks)


@dataclass(frozen=True, slots=True)
class UpsertFixtureCommand:
    """Insert or replace a patched `FixtureInstance` (bumps `patch_rev`)."""

    fixture: FixtureInstance
    label: str = "Upsert fixture"
    bump_patch_rev: bool = True

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        fixtures = list(document.fixtures)
        for idx, existing in enumerate(fixtures):
            if existing.id == self.fixture.id:
                fixtures[idx] = self.fixture
                return msgspec.structs.replace(document, fixtures=tuple(fixtures))
        fixtures.append(self.fixture)
        return msgspec.structs.replace(document, fixtures=tuple(fixtures))


@dataclass(frozen=True, slots=True)
class DeleteFixtureCommand:
    """Remove a patched `FixtureInstance` by ID (bumps `patch_rev`)."""

    fixture_id: str
    label: str = "Delete fixture"
    bump_patch_rev: bool = True

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        remaining = tuple(fx for fx in document.fixtures if fx.id != self.fixture_id)
        if len(remaining) == len(document.fixtures):
            return document
        return msgspec.structs.replace(document, fixtures=remaining)


@dataclass(frozen=True, slots=True)
class SetLoopRegionCommand:
    """Set or clear the active timeline `LoopRegion`."""

    loop: LoopRegion | None
    label: str = "Update loop region"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        return msgspec.structs.replace(document, loop=self.loop)


@dataclass(frozen=True, slots=True)
class SetMarkersCommand:
    """Replace sorted timeline cue markers."""

    markers: tuple[TimelineMarker, ...]
    label: str = "Update timeline markers"
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        ordered = tuple(sorted(self.markers, key=lambda m: (m.t, m.text)))
        return msgspec.structs.replace(document, markers=ordered)


@dataclass(frozen=True, slots=True)
class CompositeCommand:
    """Apply an ordered sequence of `Command`s as a single atomic unit."""

    commands: tuple[Command, ...]
    label: str = "Batch edit"

    @property
    def bump_patch_rev(self) -> bool:
        return any(cmd.bump_patch_rev for cmd in self.commands)

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        current = document
        for cmd in self.commands:
            current = cmd.apply(current)
        return current


class InMemoryUndoService:
    """Structural-sharing pure-Python `IUndoService` over immutable `ProjectDocument`s.

    Because `ProjectDocument` and every nested domain struct are frozen value trees,
    storing immutable references provides O(1) structural sharing with bounded depth.
    """

    def __init__(self, *, max_depth: int = 256, clock: IClock | None = None) -> None:
        if max_depth < 2:
            raise ValueError(f"max_depth must be >= 2, got {max_depth}")
        self._lock = threading.RLock()
        self._max_depth = max_depth
        self._clock = clock
        self._entries: list[tuple[DocumentSnapshotRef, ProjectDocument]] = []
        self._cursor: int = -1

    def _now_us(self) -> int:
        return self._clock.monotonic_us() if self._clock is not None else 0

    def capture(self, document: ProjectDocument, *, label: str = "") -> DocumentSnapshotRef:
        with self._lock:
            if self._cursor < len(self._entries) - 1:
                del self._entries[self._cursor + 1 :]
            parent_rev = self._entries[self._cursor][0].revision if self._cursor >= 0 else None
            ref = DocumentSnapshotRef(
                snapshot_id=uuid.uuid4().hex,
                revision=document.revision,
                parent_revision=parent_rev,
                timestamp_us=self._now_us(),
                label=label,
                patch_rev=document.patch_rev,
            )
            self._entries.append((ref, document))
            if len(self._entries) > self._max_depth:
                overflow = len(self._entries) - self._max_depth
                del self._entries[:overflow]
            self._cursor = len(self._entries) - 1
            return ref

    def push_patch(self, document: ProjectDocument, patch: UndoPatch) -> DocumentSnapshotRef:
        return self.capture(document, label=patch.label or f"patch:{patch.scope}")

    def can_undo(self) -> bool:
        with self._lock:
            return self._cursor > 0

    def can_redo(self) -> bool:
        with self._lock:
            return 0 <= self._cursor < len(self._entries) - 1

    def undo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        _ = current
        with self._lock:
            if self._cursor <= 0:
                return None
            self._cursor -= 1
            ref, doc = self._entries[self._cursor]
            return doc, ref

    def redo(self, current: ProjectDocument) -> tuple[ProjectDocument, DocumentSnapshotRef] | None:
        _ = current
        with self._lock:
            if self._cursor < 0 or self._cursor >= len(self._entries) - 1:
                return None
            self._cursor += 1
            ref, doc = self._entries[self._cursor]
            return doc, ref

    def history(self) -> tuple[DocumentSnapshotRef, ...]:
        with self._lock:
            return tuple(ref for ref, _ in self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._cursor = -1


@dataclass(slots=True)
class _TransactionFrame:
    label: str
    start_document: ProjectDocument
    record_undo: bool
    dirty: bool = False
    bump_patch_rev: bool = False


class CommandBus:
    """Executes typed `Command`s with atomic `IUndoService` snapshots & transaction batching."""

    def __init__(
        self,
        session: IProjectSession,
        undo_service: IUndoService,
        *,
        event_bus: IEventBus | None = None,
        clock: IClock | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._session = session
        self._undo = undo_service
        self._event_bus = event_bus
        self._clock = clock
        self._tx_stack: list[_TransactionFrame] = []
        if not self._undo.history():
            self._undo.capture(self._session.document, label="Initial")

    @property
    def in_transaction(self) -> bool:
        with self._lock:
            return bool(self._tx_stack)

    def can_undo(self) -> bool:
        return self._undo.can_undo()

    def can_redo(self) -> bool:
        return self._undo.can_redo()

    def history(self) -> tuple[DocumentSnapshotRef, ...]:
        return self._undo.history()

    def _emit(self, topic: str, kind: str, label: str, doc: ProjectDocument) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(
            topic,
            CommandEvent(
                kind=kind,
                label=label,
                revision=doc.revision,
                patch_rev=doc.patch_rev,
                can_undo=self._undo.can_undo(),
                can_redo=self._undo.can_redo(),
            ),
        )

    def _ensure_baseline_locked(self) -> None:
        if not self._undo.history():
            self._undo.capture(self._session.document, label="Initial")

    def execute(self, command: Command, *, record_undo: bool = True) -> ProjectDocument:
        """Apply `command` atomically against the active `IProjectSession`."""
        with self._lock:
            self._ensure_baseline_locked()
            current = self._session.document
            updated = command.apply(current)
            if updated == current:
                return current

            if self._tx_stack:
                top = self._tx_stack[-1]
                top.dirty = True
                top.bump_patch_rev = top.bump_patch_rev or command.bump_patch_rev
                return self._session.replace_document(
                    updated,
                    label=command.label,
                    record_undo=False,
                    bump_patch_rev=command.bump_patch_rev,
                )

            committed = self._session.replace_document(
                updated,
                label=command.label,
                record_undo=False,
                bump_patch_rev=command.bump_patch_rev,
            )
            if record_undo:
                self._undo.capture(committed, label=command.label)

        self._emit(TOPIC_COMMAND_EXECUTED, "execute", command.label, committed)
        return committed

    def begin_transaction(self, label: str = "Transaction", *, record_undo: bool = True) -> None:
        """Open a batched edit transaction (supports nesting for continuous drags/faders)."""
        with self._lock:
            self._ensure_baseline_locked()
            self._tx_stack.append(
                _TransactionFrame(
                    label=label,
                    start_document=self._session.document,
                    record_undo=record_undo,
                )
            )

    def commit_transaction(self) -> ProjectDocument:
        """Commit the innermost transaction, recording one atomic undo snapshot on outermost commit."""
        with self._lock:
            if not self._tx_stack:
                raise RuntimeError("No active CommandBus transaction to commit")
            frame = self._tx_stack.pop()
            current = self._session.document
            if self._tx_stack:
                parent = self._tx_stack[-1]
                parent.dirty = parent.dirty or frame.dirty
                parent.bump_patch_rev = parent.bump_patch_rev or frame.bump_patch_rev
                return current
            if not frame.dirty or current == frame.start_document:
                return current
            if frame.record_undo:
                self._undo.capture(current, label=frame.label)

        self._emit(TOPIC_TRANSACTION_COMMITTED, "transaction_commit", frame.label, current)
        return current

    def rollback_transaction(self) -> ProjectDocument:
        """Revert document state to the start of the active transaction with zero undo pollution."""
        with self._lock:
            if not self._tx_stack:
                raise RuntimeError("No active CommandBus transaction to roll back")
            frame = self._tx_stack.pop()
            current = self._session.document
            patch_changed = (
                frame.start_document.fixtures != current.fixtures
                or frame.start_document.fixture_profiles != current.fixture_profiles
            )
            restored = self._session.replace_document(
                frame.start_document,
                label=f"Rollback: {frame.label}",
                record_undo=False,
                bump_patch_rev=patch_changed,
            )

        self._emit(TOPIC_TRANSACTION_ROLLED_BACK, "transaction_rollback", frame.label, restored)
        return restored

    @contextmanager
    def transaction(self, label: str = "Transaction", *, record_undo: bool = True) -> Generator[None]:
        """Context manager batching all nested commands into one atomic Undo snapshot."""
        self.begin_transaction(label=label, record_undo=record_undo)
        try:
            yield
        except BaseException:
            if self.in_transaction:
                self.rollback_transaction()
            raise
        else:
            self.commit_transaction()

    def undo(self) -> ProjectDocument | None:
        """Step backward one atomic snapshot in `IUndoService`."""
        with self._lock:
            if self._tx_stack:
                raise RuntimeError("Cannot undo while a CommandBus transaction is active")
            current = self._session.document
            step = self._undo.undo(current)
            if step is None:
                return None
            prev_doc, ref = step
            patch_changed = (
                prev_doc.fixtures != current.fixtures or prev_doc.fixture_profiles != current.fixture_profiles
            )
            restored = self._session.replace_document(
                prev_doc,
                label=f"Undo: {ref.label}" if ref.label else "Undo",
                record_undo=False,
                bump_patch_rev=patch_changed,
            )
        self._emit(TOPIC_COMMAND_UNDONE, "undo", ref.label, restored)
        return restored

    def redo(self) -> ProjectDocument | None:
        """Step forward one atomic snapshot in `IUndoService`."""
        with self._lock:
            if self._tx_stack:
                raise RuntimeError("Cannot redo while a CommandBus transaction is active")
            current = self._session.document
            step = self._undo.redo(current)
            if step is None:
                return None
            next_doc, ref = step
            patch_changed = (
                next_doc.fixtures != current.fixtures or next_doc.fixture_profiles != current.fixture_profiles
            )
            restored = self._session.replace_document(
                next_doc,
                label=f"Redo: {ref.label}" if ref.label else "Redo",
                record_undo=False,
                bump_patch_rev=patch_changed,
            )
        self._emit(TOPIC_COMMAND_REDONE, "redo", ref.label, restored)
        return restored


def get_document_tracks(doc: ProjectDocument) -> tuple[Track, ...]:
    """Return active program tracks if a program is active, falling back to root tracks when `programs` is empty."""
    prog = doc.active_program()
    if prog is not None:
        return prog.tracks
    return doc.tracks


def with_document_tracks(doc: ProjectDocument, tracks: Sequence[Track]) -> ProjectDocument:
    """Return a new immutable `ProjectDocument` with `tracks` updated on active program and root."""
    new_tracks = tuple(tracks)
    prog = doc.active_program()
    if prog is not None:
        updated_prog = msgspec.structs.replace(prog, tracks=new_tracks)
        new_programs = tuple(updated_prog if p.id == prog.id else p for p in doc.programs)
        return msgspec.structs.replace(doc, programs=new_programs, tracks=new_tracks)
    return msgspec.structs.replace(doc, tracks=new_tracks)


def find_clip_in_tracks(tracks: Sequence[Track], clip_id: str) -> tuple[Track | None, Clip | None]:
    """Find `(track, clip)` matching `clip_id` across `tracks`, or `(None, None)`."""
    for track in tracks:
        for clip in track.clips:
            if clip.id == clip_id:
                return track, clip
    return None, None


__all__ = [
    "TOPIC_COMMAND_EXECUTED",
    "TOPIC_COMMAND_REDONE",
    "TOPIC_COMMAND_UNDONE",
    "TOPIC_TRANSACTION_COMMITTED",
    "TOPIC_TRANSACTION_ROLLED_BACK",
    "Command",
    "CommandBus",
    "CommandEvent",
    "CompositeCommand",
    "DeleteClipCommand",
    "DeleteFixtureCommand",
    "DeleteTrackCommand",
    "InMemoryUndoService",
    "SetLoopRegionCommand",
    "SetMarkersCommand",
    "SetProjectMetadataCommand",
    "TransformDocumentCommand",
    "UpsertClipCommand",
    "UpsertFixtureCommand",
    "UpsertTrackCommand",
    "find_clip_in_tracks",
    "get_document_tracks",
    "with_document_tracks",
]
