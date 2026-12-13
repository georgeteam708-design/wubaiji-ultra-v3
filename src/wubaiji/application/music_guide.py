"""Session-only score. It never changes the playback source or enters a project file."""

from __future__ import annotations

import threading
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from operator import attrgetter

from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.ports.services import IAudioEngine, IEventBus

from .project_session import TOPIC_PROJECT_CREATED, TOPIC_PROJECT_OPENED, ProjectSession

MIN_ONSET_CONFIDENCE = 0.5


def is_reliable_onset(note: TranscribedNote) -> bool:
    """Unknown confidence is usable for both MIDI and local transcription."""
    return note.confidence is None or note.confidence >= MIN_ONSET_CONFIDENCE


class NoteIndex:
    """Half-open interval lookup including notes that started to the left of the viewport."""

    def __init__(self, transcript: NoteTranscript) -> None:
        self.source = transcript.source
        self.notes = tuple(sorted(transcript.notes, key=attrgetter("start_s", "pitch")))
        self.starts = tuple(n.start_s for n in self.notes)
        maximum = 0.0
        ends: list[float] = []
        for note in self.notes:
            maximum = max(maximum, note.end_s)
            ends.append(maximum)
        self._ends = tuple(ends)
        self.duration_s = maximum
        self.low = min((n.pitch for n in self.notes), default=48)
        self.high = max((n.pitch for n in self.notes), default=72)

    def between(self, start: float, end: float) -> tuple[TranscribedNote, ...]:
        if start >= end:
            return ()
        i, j = bisect_right(self._ends, start), bisect_left(self.starts, end)
        return tuple(n for n in self.notes[i:j] if n.end_s > start)

    def accents(
        self,
        start: float,
        end: float,
        *,
        gap: float = 0.30,
        limit: int = 16,
        accept: Callable[[TranscribedNote], bool] | None = None,
    ) -> tuple[float, ...]:
        """One onset per chord. Skip low-confidence predictions and unplayably rapid runs."""
        i = bisect_left(self.starts, start)
        result: list[float] = []
        while i < len(self.notes) and len(result) < limit and self.starts[i] < end:
            note = self.notes[i]
            if not is_reliable_onset(note) or (accept is not None and not accept(note)):
                i += 1
                continue
            result.append(note.start_s)
            i = bisect_left(self.starts, note.start_s + gap, i + 1)
        return tuple(result)


class MusicGuide:
    """Single serial job slot shared by transcription and local analysis for one application."""

    def __init__(self, session: ProjectSession, bus: IEventBus, audio: IAudioEngine) -> None:
        self._audio = audio
        self._manual_source = ""
        self._latest: threading.Event | None = None
        self._lock = threading.RLock()
        self._key = self._identity(session.document)
        self._pending: threading.Event | None = None
        self._index: NoteIndex | None = None
        self._unsub = [session.subscribe_changes(self._on_document)]
        self._unsub.append(bus.subscribe("audio.features_cleared", self._on_source))
        for topic in (TOPIC_PROJECT_CREATED, TOPIC_PROJECT_OPENED):
            self._unsub.append(bus.subscribe(topic, self._on_project))

    def _on_source(self, payload: object) -> None:
        # The engine can keep a previous project's audio loaded. Only take the
        # override from a successful file selection in the current programme.
        with self._lock:
            self._manual_source = str(getattr(self._audio, "loaded_path", "") or "")
            self.clear()

    def _on_project(self, payload: object) -> None:
        with self._lock:
            self._manual_source = ""
            self.clear()

    @property
    def source_path(self) -> str:
        with self._lock:
            return self._manual_source or self._key[1]

    @staticmethod
    def _identity(doc: ProjectDocument) -> tuple[str, str]:
        return doc.metadata.current_program_id, doc.metadata.audio_path

    def _on_document(self, doc: ProjectDocument) -> None:
        current = self._identity(doc)
        with self._lock:
            if self._key != current:
                self._key = current
                self._on_project(doc)

    @property
    def index(self) -> NoteIndex | None:
        with self._lock:
            return self._index

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._pending is not None

    def begin(self) -> threading.Event | None:
        with self._lock:
            if self._pending is not None:
                return None
            if self._latest is not None:
                self._latest.set()
            self._pending = self._latest = threading.Event()
            return self._pending

    def finish(self, ticket: threading.Event, index: NoteIndex | None = None) -> bool:
        with self._lock:
            if ticket is not self._pending:
                return False
            self._pending = None
            if ticket.is_set():
                return False
            if index is not None:
                self._index = index
            return True

    def clear(self, payload: object = None) -> None:
        with self._lock:
            if self._latest is not None:
                self._latest.set()
                self._latest = None
            self._index = None

    def close(self) -> None:
        self.clear()
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()
