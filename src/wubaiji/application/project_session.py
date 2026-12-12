"""Headless ProjectSession implementing IProjectSession with atomic save, import/export, merge & autosave.

100% Qt-free, zero widget save-slicing, zero global singletons.
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any, Final

import msgspec

from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import TimelineProgram
from wubaiji.ports.registries import CodecExportResult, CodecImportResult, IFormatCodec, IFormatCodecRegistry
from wubaiji.ports.services import IClock, IEventBus, IUndoService, UnsubscribeFn

TOPIC_PROJECT_CHANGED: Final[str] = "project.changed"
TOPIC_PROJECT_CREATED: Final[str] = "project.created"
TOPIC_PROJECT_OPENED: Final[str] = "project.opened"
TOPIC_PROJECT_SAVED: Final[str] = "project.saved"
TOPIC_PROJECT_DIRTY_CHANGED: Final[str] = "project.dirty_changed"
TOPIC_PROJECT_AUTOSAVED: Final[str] = "project.autosaved"
TOPIC_PROJECT_MERGED: Final[str] = "project.merged"


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    """Write `payload` atomically via sibling tempfile + fsync + os.replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _merge_by_id[T](existing: tuple[T, ...], incoming: tuple[T, ...], key_fn: Callable[[T], str]) -> tuple[T, ...]:
    merged: list[T] = list(existing)
    index: dict[str, int] = {key_fn(item): idx for idx, item in enumerate(merged)}
    for item in incoming:
        k = key_fn(item)
        if k in index:
            merged[index[k]] = item
        else:
            index[k] = len(merged)
            merged.append(item)
    return tuple(merged)


def _promote_root_tracks(doc: ProjectDocument, *, reserved_ids: Collection[str] = ()) -> ProjectDocument:
    """Keep an existing root-only arrangement when entering programme mode.

    Once any programme exists the root tracks are only the active programme's
    mirror. Reuse the immutable track tuple, including its original DMX frames.
    """
    if doc.programs or not doc.tracks:
        return doc
    meta = doc.metadata
    program_id = meta.current_program_id
    if not program_id or program_id in reserved_ids:
        seed = f"wubaiji:draft:{meta.created_at}:{doc.tracks[0].id}"
        prefix = f"prog_{uuid.uuid5(uuid.NAMESPACE_URL, seed).hex}"
        program_id = prefix
        suffix = 1
        while program_id in reserved_ids:
            suffix += 1
            program_id = f"{prefix}_{suffix}"
    draft = TimelineProgram(
        id=program_id,
        name=meta.name if meta.name and meta.name != ProjectMetadata().name else "节目 1",
        tracks=doc.tracks,
        audio_path=meta.audio_path,
        created_at=meta.created_at,
        updated_at=meta.created_at,
    )
    return msgspec.structs.replace(
        doc, programs=(draft,), metadata=msgspec.structs.replace(meta, current_program_id=program_id)
    )


def programmes_with_current_tracks(doc: ProjectDocument) -> tuple[TimelineProgram, ...]:
    """Flush the outgoing arrangement before a switch, duplicate or new programme."""
    active = doc.active_program()
    if active is None:
        return doc.programs
    tracks = doc.tracks or active.tracks
    audio_path = active.audio_path or doc.metadata.audio_path
    if tracks == active.tracks and audio_path == active.audio_path:
        return doc.programs
    updated = msgspec.structs.replace(active, tracks=tracks, audio_path=audio_path)
    return tuple(updated if p.id == active.id else p for p in doc.programs)


def create_programme(doc: ProjectDocument, name: str = "") -> ProjectDocument:
    """Append and select a blank programme in a single undoable document mutation."""
    doc = _promote_root_tracks(doc)
    programs = programmes_with_current_tracks(doc)
    prog = TimelineProgram(
        id=f"prog_{uuid.uuid4().hex[:8]}",
        name=name.strip() or f"节目 {len(programs) + 1}",
        audio_path="" if programs else doc.metadata.audio_path,
    )
    meta = msgspec.structs.replace(doc.metadata, current_program_id=prog.id, audio_path=prog.audio_path)
    return msgspec.structs.replace(doc, metadata=meta, programs=(*programs, prog), tracks=())


def merge_project_documents(base: ProjectDocument, incoming: ProjectDocument) -> ProjectDocument:
    """Pure deterministic merge combining `incoming` entities into `base` without losing existing items."""
    merged_markers = tuple(
        sorted(
            {(m.t, m.text, m.color): m for m in (*base.markers, *incoming.markers)}.values(),
            key=lambda m: (m.t, m.text),
        )
    )
    merged_unknown = dict(base.unknown_fields)
    merged_unknown.update(incoming.unknown_fields)
    if base.programs or incoming.programs:
        base = _promote_root_tracks(base, reserved_ids={p.id for p in incoming.programs})
        incoming = _promote_root_tracks(incoming, reserved_ids={p.id for p in base.programs})
        programs = _merge_by_id(
            programmes_with_current_tracks(base), programmes_with_current_tracks(incoming), lambda p: p.id
        )
        active_id = (base if base.programs else incoming).metadata.current_program_id
        active = next((p for p in programs if p.id == active_id), programs[0])
        metadata = msgspec.structs.replace(base.metadata, current_program_id=active.id, audio_path=active.audio_path)
        tracks = active.tracks
    else:
        metadata = base.metadata
        programs = ()
        tracks = _merge_by_id(base.tracks, incoming.tracks, lambda t: t.id)
    return msgspec.structs.replace(
        base,
        metadata=metadata,
        fixture_profiles=_merge_by_id(base.fixture_profiles, incoming.fixture_profiles, lambda p: p.id),
        fixtures=_merge_by_id(base.fixtures, incoming.fixtures, lambda f: f.id),
        fixture_groups=_merge_by_id(base.fixture_groups, incoming.fixture_groups, lambda g: g.id),
        logical_devices=_merge_by_id(base.logical_devices, incoming.logical_devices, lambda d: d.id),
        splines=_merge_by_id(base.splines, incoming.splines, lambda s: s.id),
        tracks=tracks,
        programs=programs,
        markers=merged_markers,
        loop=incoming.loop if incoming.loop is not None else base.loop,
        unknown_fields=merged_unknown,
    )


def _normalize_doc_content(doc: ProjectDocument) -> ProjectDocument:
    """Strip monotonic revision counters so content equality recognizes undo back to a saved state."""
    return msgspec.structs.replace(doc, revision=0, patch_rev=0)


def _same_document_content(a: ProjectDocument, b_normalized: ProjectDocument) -> bool:
    if a is b_normalized:
        return True
    return _normalize_doc_content(a) == b_normalized


class ProjectSession:
    """Authoritative headless owner of the active immutable `ProjectDocument`."""

    def __init__(
        self,
        *,
        initial_document: ProjectDocument | None = None,
        codec_registry: IFormatCodecRegistry | None = None,
        undo_service: IUndoService | None = None,
        event_bus: IEventBus | None = None,
        clock: IClock | None = None,
        autosave_dir: Path | str | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._document: ProjectDocument = initial_document if initial_document is not None else ProjectDocument()
        self._codec_registry = codec_registry
        self._undo = undo_service
        self._event_bus = event_bus
        self._clock = clock
        self._autosave_dir = Path(autosave_dir) if autosave_dir is not None else None
        self._file_path: str | None = None
        self._dirty: bool = False
        self._saved_revision: int = self._document.revision
        self._saved_content: ProjectDocument = _normalize_doc_content(self._document)
        self._listeners: list[Callable[[ProjectDocument], None]] = []

    @property
    def document(self) -> ProjectDocument:
        with self._lock:
            return self._document

    @property
    def file_path(self) -> str | None:
        with self._lock:
            return self._file_path

    @property
    def is_dirty(self) -> bool:
        with self._lock:
            return self._dirty

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> UnsubscribeFn:
        with self._lock:
            self._listeners.append(handler)

        def _unsubscribe() -> None:
            with self._lock:
                if handler in self._listeners:
                    self._listeners.remove(handler)

        return _unsubscribe

    def _notify_document(
        self,
        doc: ProjectDocument,
        *,
        dirty_changed: bool,
        extra_topics: tuple[tuple[str, Any], ...] = (),
    ) -> None:
        with self._lock:
            listeners = tuple(self._listeners)
            bus = self._event_bus
            dirty_now = self._dirty
        for listener in listeners:
            listener(doc)
        if bus is not None:
            bus.publish(TOPIC_PROJECT_CHANGED, doc)
            if dirty_changed:
                bus.publish(TOPIC_PROJECT_DIRTY_CHANGED, dirty_now)
            for topic, payload in extra_topics:
                bus.publish(topic, payload)

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        """Atomically commit a new immutable `ProjectDocument` revision."""
        with self._lock:
            prev = self._document
            patch_changed = (
                bump_patch_rev
                or (document.fixtures is not prev.fixtures and document.fixtures != prev.fixtures)
                or (
                    document.fixture_profiles is not prev.fixture_profiles
                    and document.fixture_profiles != prev.fixture_profiles
                )
            )
            next_rev = max(document.revision, prev.revision) + 1 if document != prev else document.revision
            next_patch = (
                max(document.patch_rev, prev.patch_rev) + 1
                if patch_changed
                else max(document.patch_rev, prev.patch_rev)
            )
            if document.revision != next_rev or document.patch_rev != next_patch:
                committed = msgspec.structs.replace(document, revision=next_rev, patch_rev=next_patch)
            else:
                committed = document

            self._document = committed
            was_dirty = self._dirty
            self._dirty = not _same_document_content(committed, self._saved_content)
            dirty_changed = self._dirty != was_dirty
            if record_undo and self._undo is not None:
                if not self._undo.history():
                    self._undo.capture(prev, label="Initial")
                self._undo.capture(committed, label=label)

        self._notify_document(committed, dirty_changed=dirty_changed)
        return committed

    def mark_saved(self, file_path: str) -> None:
        """Record canonical file path and clear dirty flag at current revision."""
        with self._lock:
            self._file_path = str(file_path)
            self._saved_revision = self._document.revision
            self._saved_content = _normalize_doc_content(self._document)
            was_dirty = self._dirty
            self._dirty = False
            doc = self._document
        if was_dirty and self._event_bus is not None:
            self._event_bus.publish(TOPIC_PROJECT_DIRTY_CHANGED, False)
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_PROJECT_SAVED, {"file_path": self._file_path, "revision": doc.revision})

    def new_project(
        self,
        name: str = "Untitled Project",
        *,
        document: ProjectDocument | None = None,
    ) -> ProjectDocument:
        """Reset session to a clean new `ProjectDocument`."""
        now_s = self._clock.wall_timestamp_s() if self._clock is not None else time.time()
        fresh = (
            document if document is not None else ProjectDocument(metadata=ProjectMetadata(name=name, created_at=now_s))
        )
        with self._lock:
            was_dirty = self._dirty
            self._document = fresh
            self._file_path = None
            self._saved_revision = fresh.revision
            self._saved_content = _normalize_doc_content(fresh)
            self._dirty = False
            if self._undo is not None:
                self._undo.clear()
                self._undo.capture(fresh, label="New project")
        self._notify_document(
            fresh,
            dirty_changed=was_dirty,
            extra_topics=((TOPIC_PROJECT_CREATED, fresh),),
        )
        return fresh

    def _resolve_codec(
        self,
        *,
        codec_id: str | None = None,
        filename: str = "",
        header_bytes: bytes = b"",
        for_export: bool = False,
    ) -> IFormatCodec:
        if self._codec_registry is None:
            raise RuntimeError("ProjectSession requires an IFormatCodecRegistry for codec operations")
        if codec_id:
            codec = self._codec_registry.get(codec_id)
            if codec is None:
                raise LookupError(f"Unknown format codec: {codec_id!r}")
            if for_export and not codec.descriptor.can_export:
                raise ValueError(f"Codec {codec_id!r} does not support export")
            if not for_export and not codec.descriptor.can_import:
                raise ValueError(f"Codec {codec_id!r} does not support import")
            return codec

        ext = Path(filename).suffix.lower() if filename else ""
        if ext:
            matches = self._codec_registry.find_by_extension(ext, for_export=for_export)
            if matches:
                if not for_export and header_bytes:
                    for candidate in matches:
                        if candidate.sniff(header_bytes, filename=filename):
                            return candidate
                return matches[0]

        if not for_export and header_bytes:
            for candidate in self._codec_registry.list_all():
                if candidate.descriptor.can_import and candidate.sniff(header_bytes, filename=filename):
                    return candidate

        direction = "export" if for_export else "import"
        raise LookupError(f"No registered {direction} codec matches filename={filename!r}")

    def open_bytes(
        self,
        payload: bytes,
        *,
        filename: str = "show.dmxt",
        codec_id: str | None = None,
        options: Mapping[str, Any] | None = None,
        file_path: str | None = None,
    ) -> CodecImportResult:
        """Decode raw showfile bytes headlessly and make it the active clean document."""
        codec = self._resolve_codec(
            codec_id=codec_id,
            filename=filename,
            header_bytes=payload[:64],
            for_export=False,
        )
        result = codec.decode(payload, options=options)
        with self._lock:
            was_dirty = self._dirty
            self._document = result.document
            self._file_path = file_path
            self._saved_revision = result.document.revision
            self._saved_content = _normalize_doc_content(result.document)
            self._dirty = False
            if self._undo is not None:
                self._undo.clear()
                self._undo.capture(result.document, label=f"Open {filename}")
        self._notify_document(
            result.document,
            dirty_changed=was_dirty,
            extra_topics=((TOPIC_PROJECT_OPENED, {"file_path": file_path, "warnings": result.warnings}),),
        )
        return result

    def open_file(
        self,
        path: str | Path,
        *,
        codec_id: str | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        """Open a project file headlessly via `IFormatCodecRegistry`."""
        target = Path(path)
        payload = target.read_bytes()
        return self.open_bytes(
            payload,
            filename=target.name,
            codec_id=codec_id,
            options=options,
            file_path=str(target),
        )

    def export_bytes(
        self,
        *,
        codec_id: str | None = None,
        filename: str = "show.dmxt",
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        """Serialize the active document to bytes without modifying session dirty/path state."""
        codec = self._resolve_codec(codec_id=codec_id, filename=filename, for_export=True)
        return codec.encode(self.document, options=options)

    def export_to_file(
        self,
        path: str | Path,
        *,
        codec_id: str | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        """Atomically export the active document without mutating `file_path` or `is_dirty`."""
        target = Path(path)
        result = self.export_bytes(codec_id=codec_id, filename=target.name, options=options)
        _atomic_write_bytes(target, result.payload)
        return result

    def save_as(
        self,
        path: str | Path,
        *,
        codec_id: str | None = None,
        options: Mapping[str, Any] | None = None,
        create_backup: bool = True,
        backup_dir: str | Path | None = None,
        max_backups: int = 10,
        max_total_bytes: int = 1024**3,
    ) -> CodecExportResult:
        """Atomically save active document to `path`, optionally rotating pre-overwrite backups."""
        target = Path(path)
        result = self.export_bytes(codec_id=codec_id, filename=target.name, options=options)
        if create_backup and target.is_file():
            bdir = (
                Path(backup_dir)
                if backup_dir is not None
                else (self._autosave_dir if self._autosave_dir is not None else target.parent / ".wubaiji_backups")
            )
            self._write_rotating_backup(
                bdir,
                stem=target.stem,
                suffix=target.suffix or ".dmxt",
                payload=target.read_bytes(),
                max_backups=max_backups,
                max_total_bytes=max_total_bytes,
            )
        _atomic_write_bytes(target, result.payload)
        self.mark_saved(str(target))
        return result

    def save(
        self,
        *,
        codec_id: str | None = None,
        options: Mapping[str, Any] | None = None,
        create_backup: bool = True,
    ) -> CodecExportResult:
        """Save to the active `file_path` (raises `ValueError` if unsaved)."""
        path = self.file_path
        if not path:
            raise ValueError("ProjectSession has no file_path; call save_as(path) first")
        return self.save_as(path, codec_id=codec_id, options=options, create_backup=create_backup)

    def import_bytes(
        self,
        payload: bytes,
        *,
        filename: str,
        codec_id: str | None = None,
        merge: bool = True,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        """Decode bytes and either merge into or replace the active document (recording Undo)."""
        codec = self._resolve_codec(
            codec_id=codec_id,
            filename=filename,
            header_bytes=payload[:64],
            for_export=False,
        )
        result = codec.decode(payload, options=options)
        if merge:
            merged = self.merge_document(result.document, label=f"Import {filename}")
            return msgspec.structs.replace(result, document=merged)
        replaced = self.replace_document(
            result.document,
            label=f"Import {filename}",
            record_undo=True,
            bump_patch_rev=True,
        )
        return msgspec.structs.replace(result, document=replaced)

    def import_from_file(
        self,
        path: str | Path,
        *,
        codec_id: str | None = None,
        merge: bool = True,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        """Import fixtures/tracks/media from `path` headlessly via `IFormatCodecRegistry`."""
        target = Path(path)
        return self.import_bytes(
            target.read_bytes(),
            filename=target.name,
            codec_id=codec_id,
            merge=merge,
            options=options,
        )

    def merge_document(
        self,
        incoming: ProjectDocument,
        *,
        label: str = "Merge project",
    ) -> ProjectDocument:
        """Merge `incoming` into the active document atomically and emit `project.merged`."""
        merged_raw = merge_project_documents(self.document, incoming)
        committed = self.replace_document(
            merged_raw,
            label=label,
            record_undo=True,
            bump_patch_rev=True,
        )
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_PROJECT_MERGED, committed)
        return committed

    def create_autosave_backup(
        self,
        backup_dir: str | Path | None = None,
        *,
        codec_id: str | None = None,
        force: bool = False,
        max_backups: int = 10,
        max_total_bytes: int = 1024**3,
    ) -> Path | None:
        """Write a rotating headless autosave snapshot if dirty (or when `force=True`)."""
        if not force and not self.is_dirty:
            return None
        current_path = self.file_path
        if backup_dir is not None:
            target_dir = Path(backup_dir)
        elif self._autosave_dir is not None:
            target_dir = self._autosave_dir
        elif current_path is not None:
            target_dir = Path(current_path).parent / ".wubaiji_autosave"
        else:
            raise ValueError("Autosave requires backup_dir, autosave_dir, or an existing file_path")

        stem = Path(current_path).stem if current_path else (self.document.metadata.name or "untitled")
        safe_stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in stem).strip("_") or "untitled"
        suffix = Path(current_path).suffix if current_path else ".dmxt"
        result = self.export_bytes(codec_id=codec_id, filename=f"{safe_stem}{suffix}")
        written = self._write_rotating_backup(
            target_dir,
            stem=safe_stem,
            suffix=suffix,
            payload=result.payload,
            max_backups=max_backups,
            max_total_bytes=max_total_bytes,
        )
        if self._event_bus is not None:
            self._event_bus.publish(
                TOPIC_PROJECT_AUTOSAVED,
                {"backup_path": str(written), "byte_count": len(result.payload), "revision": self.document.revision},
            )
        return written

    def _write_rotating_backup(
        self,
        directory: Path,
        *,
        stem: str,
        suffix: str,
        payload: bytes,
        max_backups: int,
        max_total_bytes: int,
    ) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        now_ms = int((self._clock.wall_timestamp_s() if self._clock is not None else time.time()) * 1000)
        candidate = directory / f"{stem}.{now_ms}.bak{suffix}"
        seq = 1
        while candidate.exists():
            candidate = directory / f"{stem}.{now_ms}_{seq}.bak{suffix}"
            seq += 1
        _atomic_write_bytes(candidate, payload)
        self._prune_backups(
            directory,
            prefix=f"{stem}.",
            suffix=f".bak{suffix}",
            max_backups=max_backups,
            max_total_bytes=max_total_bytes,
        )
        return candidate

    @staticmethod
    def _prune_backups(
        directory: Path,
        *,
        prefix: str,
        suffix: str,
        max_backups: int,
        max_total_bytes: int,
    ) -> None:
        files = sorted(
            (p for p in directory.iterdir() if p.is_file() and p.name.startswith(prefix) and p.name.endswith(suffix)),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
            reverse=True,
        )
        total = 0
        for idx, path in enumerate(files):
            size = path.stat().st_size
            if idx >= max_backups or (idx > 0 and total + size > max_total_bytes):
                path.unlink(missing_ok=True)
            else:
                total += size


__all__ = [
    "TOPIC_PROJECT_AUTOSAVED",
    "TOPIC_PROJECT_CHANGED",
    "TOPIC_PROJECT_CREATED",
    "TOPIC_PROJECT_DIRTY_CHANGED",
    "TOPIC_PROJECT_MERGED",
    "TOPIC_PROJECT_OPENED",
    "TOPIC_PROJECT_SAVED",
    "ProjectSession",
    "create_programme",
    "merge_project_documents",
    "programmes_with_current_tracks",
]
