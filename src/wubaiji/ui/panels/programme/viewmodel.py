"""Pure headless ViewModel for the `programme` panel (ZERO Qt imports)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import msgspec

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
        self._unsub_session: Callable[[], None] | None = None
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            self._unsub_session = self._session.subscribe_changes(lambda _doc: self._notify())

    def close(self) -> None:
        if self._unsub_session is not None:
            self._unsub_session()
            self._unsub_session = None
        self._listeners.clear()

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

    def list_items(self) -> tuple[ProgrammeItemView, ...]:
        doc = self._doc()
        active_id = self.active_program_id()
        rows: list[ProgrammeItemView] = []
        for prog in doc.programs:
            if (
                self._filter_text
                and self._filter_text not in prog.name.lower()
                and self._filter_text not in prog.id.lower()
            ):
                continue
            rows.append(
                ProgrammeItemView(
                    program_id=prog.id,
                    name=prog.name,
                    track_count=len(prog.tracks),
                    clip_count=sum(len(t.clips) for t in prog.tracks),
                    audio_path=prog.audio_path,
                    is_active=prog.id == active_id,
                )
            )
        return tuple(rows)

    def _commit(self, new_doc: ProjectDocument, label: str) -> None:
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._session.replace_document(new_doc, label=label, record_undo=True)
        else:
            self._notify()

    @staticmethod
    def _flush_active_program_tracks(doc: ProjectDocument) -> tuple[TimelineProgram, ...]:
        """Flush outgoing active program's tracks back into its `TimelineProgram` before switching."""
        active = doc.active_program()
        if active is None:
            return doc.programs
        effective_tracks = doc.tracks if (doc.tracks or not active.tracks) else active.tracks
        if effective_tracks == active.tracks:
            return doc.programs
        updated_active = msgspec.structs.replace(active, tracks=effective_tracks)
        return tuple(updated_active if p.id == active.id else p for p in doc.programs)

    def activate_program(self, program_id: str) -> bool:
        doc = self._doc()
        flushed_programs = self._flush_active_program_tracks(doc)
        target = next((p for p in flushed_programs if p.id == program_id), None)
        if target is None:
            return False
        new_meta = msgspec.structs.replace(doc.metadata, current_program_id=target.id)
        new_doc = msgspec.structs.replace(doc, metadata=new_meta, programs=flushed_programs, tracks=target.tracks)
        self._commit(new_doc, f"切换节目: {target.name}")
        if self._selection is not None and hasattr(self._selection, "set_active_programme"):
            self._selection.set_active_programme(target.id)
        return True

    def create_program(self, name: str = "") -> ProgrammeItemView:
        doc = self._doc()
        flushed_programs = self._flush_active_program_tracks(doc)
        prog_id = f"prog_{uuid.uuid4().hex[:8]}"
        title = name.strip() or f"节目 {len(flushed_programs) + 1}"
        prog = TimelineProgram(id=prog_id, name=title)
        new_meta = msgspec.structs.replace(doc.metadata, current_program_id=prog.id)
        new_doc = msgspec.structs.replace(doc, metadata=new_meta, programs=(*flushed_programs, prog), tracks=())
        self._commit(new_doc, f"新建节目: {title}")
        if self._selection is not None and hasattr(self._selection, "set_active_programme"):
            self._selection.set_active_programme(prog.id)
        return ProgrammeItemView(prog.id, prog.name, 0, 0, "", True)

    def duplicate_program(self, program_id: str) -> ProgrammeItemView | None:
        doc = self._doc()
        flushed_programs = self._flush_active_program_tracks(doc)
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
        next_active = remaining[0]
        new_meta = (
            msgspec.structs.replace(doc.metadata, current_program_id=next_active.id)
            if doc.metadata.current_program_id == program_id
            else doc.metadata
        )
        new_tracks = next_active.tracks if doc.metadata.current_program_id == program_id else doc.tracks
        self._commit(
            msgspec.structs.replace(doc, metadata=new_meta, programs=remaining, tracks=new_tracks),
            "删除节目",
        )
        return True
