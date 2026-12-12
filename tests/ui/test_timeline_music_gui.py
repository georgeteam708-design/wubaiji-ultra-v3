"""Serial local analysis, source-safe handoff and a reversible note-to-cue proposal."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from threading import Event, get_ident

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QPushButton, QToolButton, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import AudioClipStateDoc, ProjectSubstores
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineMarker
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.ui.panels.timeline import _music_assistant as music
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


def _child[T: QWidget](parent: QWidget, kind: type[T], name: str = "") -> T:
    child = parent.findChild(kind, name) if name else parent.findChild(kind)
    assert child is not None
    return child


@pytest.fixture
def lane(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ScenarioHarness, TimelinePanel, music.MusicAssistant]]:
    monkeypatch.setattr(music, "_local_root", lambda: None)
    doc = ProjectDocument(
        markers=(TimelineMarker(0.25, "开场"),),
        substores=ProjectSubstores(audio_clip_state=AudioClipStateDoc(start_time=0.5)),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        panel = TimelinePanel(h.ctx)
        try:
            apply_master_stylesheet(panel)
            panel.resize(920, 480)
            panel.show()
            gui.processEvents()
            _child(panel, QToolButton, "timelineMusicToggle").click()
            gui.processEvents()
            yield h, panel, _child(panel, music.MusicAssistant)
        finally:
            panel.close()


def _finish(h: ScenarioHarness, gui: QApplication) -> None:
    end = time.monotonic() + 5
    while h.ctx.music_guide.busy and time.monotonic() < end:
        gui.processEvents()
        time.sleep(0.005)
    assert not h.ctx.music_guide.busy
    gui.processEvents()


def _notes() -> NoteTranscript:
    return NoteTranscript(tuple(TranscribedNote(t, t + 0.3, 60, 92, 0, 0) for t in (0.0, 1.0, 2.0, 4.0)), "MIDI")


def test_selected_notes_only_reach_explicit_local_request_and_preview_is_undoable(
    lane: tuple[ScenarioHarness, TimelinePanel, music.MusicAssistant],
    gui: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h, panel, widget = lane
    original = h.ctx.session.document
    calls: list[tuple[int, tuple[TranscribedNote, ...], str]] = []
    main = get_ident()

    def read(notes: tuple[TranscribedNote, ...], *, question: str, cancel: Event) -> str:
        calls.append((get_ident(), notes, question))
        return "音符测试结果"

    monkeypatch.setattr(music, "transcribe_file", lambda *args, **kwargs: _notes())
    monkeypatch.setattr(music, "read_music_locally", read)
    widget.load_path(Path("notes.mid"))
    _finish(h, gui)
    assert not calls
    assert not h.audio.loaded_path
    assert not widget.roll.grab().isNull()
    for kind, t in ((QEvent.Type.MouseButtonPress, 1.4), (QEvent.Type.MouseButtonRelease, 2.95)):
        pos = QPointF(panel.view_model.time_to_px(t), 14)
        event = QMouseEvent(
            kind,
            pos,
            widget.roll.mapToGlobal(pos),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(widget.roll, event)
    assert widget.roll.interval() == pytest.approx((0.9, 2.45))
    _child(widget, QLineEdit, "musicQuestion").setText("旋律如何变化")
    _child(widget, QPushButton, "musicRead").click()
    _finish(h, gui)
    assert calls[0][0] != main
    assert calls[0][1:] == (_notes().notes[1:3], "旋律如何变化")
    assert "音符测试结果" in _child(widget, QPlainTextEdit, "musicResult").toPlainText()
    _child(widget, QPushButton, "musicPreview").click()
    assert h.ctx.session.document is original
    _child(widget, QPushButton, "musicApply").click()
    assert tuple(m.t for m in h.ctx.session.document.markers) == (0.25, 1.5, 2.5)
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.markers == original.markers
    assert h.ctx.playback.telemetry().position_s == 0.0
    assert not h.dmx.sent_frames


def test_stale_result_cannot_replace_score_on_audio_source_change(
    lane: tuple[ScenarioHarness, TimelinePanel, music.MusicAssistant],
    gui: QApplication,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h, _, widget = lane
    started = Event()

    def load(path: Path, root: Path | None, *, cancel: Event) -> NoteTranscript:
        started.set()
        cancel.wait(timeout=3)
        return _notes()

    monkeypatch.setattr(music, "transcribe_file", load)
    widget.load_path(Path("test.wav"))
    assert started.wait(timeout=3)
    assert h.ctx.music_guide.begin() is None
    h.events.publish("audio.features_cleared", None)
    _finish(h, gui)
    assert h.ctx.music_guide.index is None
    assert _child(widget, QPlainTextEdit, "musicResult").isHidden()


def test_arrange_preview_is_ephemeral_and_accept_is_one_edit(
    lane: tuple[ScenarioHarness, TimelinePanel, music.MusicAssistant], gui: QApplication
) -> None:
    h, panel, widget = lane
    vm = panel.view_model
    tr = vm.add_track()
    assert vm.add_clip(tr.id, Clip("seed", timing=ClipTiming(duration=0.25), frames=(DmxFrame(1, 0),)))
    vm.select_clip("seed")
    ticket = h.ctx.music_guide.begin()
    assert ticket
    assert h.ctx.music_guide.finish(ticket, music.NoteIndex(_notes()))
    vm.notify_layout_changed()
    gui.processEvents()
    original = vm.document
    menu = _child(widget, QToolButton, "musicArrange").menu()
    assert menu is not None
    action = next(a for a in menu.actions() if "全部起音" in a.text())
    action.trigger()
    gui.processEvents()
    apply = _child(widget, QPushButton, "musicApply")
    assert apply.isVisible()
    assert vm.document is original
    assert not panel.canvas.grab().isNull()
    vm.toggle_lock(tr.id)
    assert apply.isHidden()
    vm.toggle_lock(tr.id)
    action.trigger()
    apply.click()
    assert [c.start_time for c in vm.tracks[0].clips] == [0.0, 0.5, 1.5, 2.5, 4.5]
    assert h.ctx.commands.undo() is not None
    assert vm.tracks == original.tracks
    assert not h.dmx.sent_frames
