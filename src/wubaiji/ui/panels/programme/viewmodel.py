"""Pure headless ViewModel for the `programme` panel (ZERO Qt imports)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import msgspec

from wubaiji.application.project_session import create_programme, programmes_with_current_tracks
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import TimelineProgram


@dataclass(frozen=True, slots=True)
class ProgrammeItemView:
    """Read-only projection of a `TimelineProgram` row for the Programme panel."""

    program_id: str
    name: str
    track_count: int
    clip_count: int
    audio_path: str
    is_active: bool


class ProgrammeViewModel:
    """Headless ViewModel managing `TimelineProgram` creation, switching, renaming, and duplication."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self._session = getattr(ctx, "session", None)
        self._selection = getattr(ctx, "selection", None)
        self._listeners: list[Callable[[], None]] = []
        self._filter_text: str = ""
        self._programs: tuple[TimelineProgram, ...] = ()
        self._current_id = ""
        self._rows: tuple[ProgrammeItemView, ...] = ()
        self._unsub_session: Callable[[], None] | None = None
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            self._unsub_session = self._session.subscribe_changes(self._on_document)

    def close(self) -> None:
        if self._unsub_session is not None:
            self._unsub_session()
            self._unsub_session = None
        self._listeners.clear()
        self._programs = ()
        self._rows = ()

    def dispose(self) -> None:
        self.close()

    def subscribe(self, fn: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(fn)

        def _unsub() -> None:
            if fn in self._listeners:
                self._listeners.remove(fn)

        return _unsub

    def _notify(self) -> None:
        for fn in tuple(self._listeners):
            fn()

    def _doc(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            doc = self._session.document
            if isinstance(doc, ProjectDocument):
                return doc
        return ProjectDocument()

    def set_filter(self, text: str) -> None:
        cleaned = str(text or "").strip().lower()
        if cleaned != self._filter_text:
            self._filter_text = cleaned
            self._notify()

    def active_program_id(self) -> str:
        doc = self._doc()
        active = doc.active_program()
        if active is not None:
            return active.id
        return doc.metadata.current_program_id

    @property
    def total_count(self) -> int:
        return len(self._doc().programs)

    def _on_document(self, doc: ProjectDocument) -> None:
        if self._listeners and self._update_rows(doc):
            self._notify()

    def _update_rows(self, doc: ProjectDocument) -> bool:
        """Reuse immutable programme projections across edits, switches and searches."""
        if doc.programs is self._programs and doc.metadata.current_program_id == self._current_id:
            return False
        active_id = self.active_program_id()
        rows: list[ProgrammeItemView] = []
        for index, prog in enumerate(doc.programs):
            is_active = prog.id == active_id
            if (
                index < len(self._programs)
                and self._programs[index] is prog
                and self._rows[index].is_active == is_active
            ):
                rows.append(self._rows[index])
                continue
            rows.append(
                ProgrammeItemView(
                    program_id=prog.id,
                    name=prog.name,
                    track_count=len(prog.tracks),
                    clip_count=sum(len(t.clips) for t in prog.tracks),
                    audio_path=prog.audio_path,
                    is_active=is_active,
                )
            )
        self._programs = doc.programs
        self._current_id = doc.metadata.current_program_id
        projected = tuple(rows)
        if projected == self._rows:
            return False
        self._rows = projected
        return True

    def list_items(self) -> tuple[ProgrammeItemView, ...]:
        self._update_rows(self._doc())
        query = self._filter_text
        if not query:
            return self._rows
        return tuple(row for row in self._rows if query in row.name.lower() or query in row.program_id.lower())

    def _commit(self, new_doc: ProjectDocument, label: str) -> None:
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._session.replace_document(new_doc, label=label, record_undo=True)
        else:
            self._notify()

    def activate_program(self, program_id: str) -> bool:
        doc = self._doc()
        flushed_programs = programmes_with_current_tracks(doc)
        target = next((p for p in flushed_programs if p.id == program_id), None)
        if target is None:
            return False
        new_meta = msgspec.structs.replace(doc.metadata, current_program_id=target.id, audio_path=target.audio_path)
        new_doc = msgspec.structs.replace(doc, metadata=new_meta, programs=flushed_programs, tracks=target.tracks)
        self._commit(new_doc, f"切换节目: {target.name}")
        if self._selection is not None and hasattr(self._selection, "set_active_programme"):
            self._selection.set_active_programme(target.id)
        return True

    def create_program(self, name: str = "") -> ProgrammeItemView:
        new_doc = create_programme(self._doc(), name)
        prog = new_doc.programs[-1]
        self._commit(new_doc, f"新建节目: {prog.name}")
        if self._selection is not None and hasattr(self._selection, "set_active_programme"):
            self._selection.set_active_programme(prog.id)
        return ProgrammeItemView(prog.id, prog.name, 0, 0, prog.audio_path, True)

    def duplicate_program(self, program_id: str) -> ProgrammeItemView | None:
        doc = self._doc()
        flushed_programs = programmes_with_current_tracks(doc)
        src = next((p for p in flushed_programs if p.id == program_id), None)
        if src is None:
            return None
        dup_id = f"prog_{uuid.uuid4().hex[:8]}"
        dup = msgspec.structs.replace(src, id=dup_id, name=f"{src.name} 副本")
        new_doc = msgspec.structs.replace(doc, programs=(*flushed_programs, dup))
        self._commit(new_doc, f"复制节目: {src.name}")
        return ProgrammeItemView(
            dup.id,
            dup.name,
            len(dup.tracks),
            sum(len(t.clips) for t in dup.tracks),
            dup.audio_path,
            False,
        )

    def rename_program(self, program_id: str, new_name: str) -> bool:
        cleaned = new_name.strip()
        if not cleaned:
            return False
        doc = self._doc()
        if doc.get_program(program_id) is None:
            return False
        updated = tuple(msgspec.structs.replace(p, name=cleaned) if p.id == program_id else p for p in doc.programs)
        self._commit(msgspec.structs.replace(doc, programs=updated), f"重命名节目: {cleaned}")
        return True

    def delete_program(self, program_id: str) -> bool:
        doc = self._doc()
        if len(doc.programs) <= 1 or doc.get_program(program_id) is None:
            return False
        remaining = tuple(p for p in doc.programs if p.id != program_id)
        updated = msgspec.structs.replace(doc, programs=remaining)
        if self.active_program_id() == program_id:
            next_active = remaining[0]
            metadata = msgspec.structs.replace(
                doc.metadata, current_program_id=next_active.id, audio_path=next_active.audio_path
            )
            updated = msgspec.structs.replace(updated, metadata=metadata, tracks=next_active.tracks)
        self._commit(updated, "删除节目")
        return True
