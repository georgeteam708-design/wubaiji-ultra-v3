"""The music lane uses the same review for reading, marking and editable clips."""

from __future__ import annotations

from threading import Event

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QTableWidget,
    QToolButton,
)
from tests.harness import ScenarioHarness
from tests.ui.test_timeline_music_gui import _child, _finish
from tests.ui.test_timeline_music_gui import lane as lane

from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.music_phrase_selection import PhraseFilter
from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.timeline import Clip, ClipTiming
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.ui.panels.timeline import _music_assistant as music
from wubaiji.ui.panels.timeline._music_selection import MusicSelectionDialog
from wubaiji.ui.panels.timeline.panel import TimelinePanel

pytestmark = pytest.mark.gui
type Lane = tuple[ScenarioHarness, TimelinePanel, music.MusicAssistant]


def _install(lane: Lane, gui: QApplication) -> NoteIndex:
    h, panel, _ = lane
    notes = (
        TranscribedNote(0.1, 0.4, 46, 0, 0, -1),
        TranscribedNote(0.12, 0.6, 74, 0, 0, -1),
        TranscribedNote(0.75, 0.9, 40, 0, 9, -1),
        TranscribedNote(1.4, 1.6, 62, 0, 0, -1),
        TranscribedNote(2.4, 2.7, 67, 0, 0, -1),
    )
    score = NoteIndex(NoteTranscript(notes, "synthetic"))
    ticket = h.ctx.music_guide.begin()
    assert ticket is not None
    assert h.ctx.music_guide.finish(ticket, score)
    panel.view_model.notify_layout_changed()
    gui.processEvents()
    return score


def _review(lane: Lane, gui: QApplication, mode: PhraseFilter) -> MusicSelectionDialog:
    widget = lane[2]
    button = _child(widget, QPushButton, "musicChooseNotes")
    assert button.isEnabled()
    assert button.width() >= button.fontMetrics().horizontalAdvance(button.text())
    button.click()
    gui.processEvents()
    dialog = next(d for d in widget.findChildren(MusicSelectionDialog) if d.isVisible())
    _child(dialog, QComboBox, "musicSelectionMode").setCurrentText(mode.value)
    return dialog


def _exclude(dialog: MusicSelectionDialog, row: int) -> None:
    model = _child(dialog, QTableView, "musicSelectionNotes").model()
    assert model is not None
    cell = model.index(row, 0)
    role = Qt.ItemDataRole.CheckStateRole
    assert model.data(cell, role) == Qt.CheckState.Checked
    assert model.setData(cell, Qt.CheckState.Unchecked.value, role)
    assert model.data(cell, role) == Qt.CheckState.Unchecked
    assert model.data(model.index(row, 6)) == "已排除"


def test_review_flows_through_reading_markers_and_clip_preview(
    lane: Lane, gui: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    h, panel, widget = lane
    vm = panel.view_model
    track = vm.add_track()
    assert vm.add_clip(track.id, Clip("src", timing=ClipTiming(duration=0.2), frames=(DmxFrame(1, 0),)))
    vm.select_clip("src")
    score = _install(lane, gui)
    original = vm.document
    calls: list[tuple[tuple[TranscribedNote, ...], str]] = []

    def read(notes: tuple[TranscribedNote, ...], *, question: str, cancel: Event) -> str:
        calls.append((notes, question))
        return "两处切换"

    monkeypatch.setattr(music, "read_music_locally", read)
    dialog = _review(lane, gui, PhraseFilter.TOP)
    table = _child(dialog, QTableView, "musicSelectionNotes")
    model = table.model()
    assert model is not None
    assert model.rowCount() == 3
    assert model.data(model.index(0, 1)) == "0.620"
    assert model.data(model.index(0, 4)) == "未知"
    _exclude(dialog, 1)
    mode = _child(dialog, QComboBox, "musicSelectionMode")
    mode.setCurrentText(PhraseFilter.DRUMS.value)
    assert model.rowCount() == 1
    mode.setCurrentText(PhraseFilter.TOP.value)
    assert model.data(model.index(1, 0), Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    _child(dialog, QPushButton, "musicSelectionUse").click()
    gui.processEvents()
    choice = widget.roll.choice
    assert choice is not None
    expected = (score.notes[1], score.notes[4])
    assert choice.notes == expected
    assert not calls
    assert h.ctx.music_guide.index is score
    assert vm.document is original
    assert not widget.roll.grab().isNull()
    vm.zoom_at(1.3, anchor_x_px=12)
    widget.sync()
    assert widget.roll.choice is choice
    _child(widget, QLineEdit, "musicQuestion").setText("这两个音怎么呼应")
    _child(widget, QPushButton, "musicRead").click()
    _finish(h, gui)
    assert calls == [(expected, "这两个音怎么呼应")]
    assert choice.summary in _child(widget, QPlainTextEdit, "musicResult").toPlainText()
    _child(widget, QPushButton, "musicPreview").click()
    apply = _child(widget, QPushButton, "musicApply")
    assert vm.document is original
    apply.click()
    assert [m.t for m in vm.markers] == pytest.approx([0.25, 0.62, 2.9])
    assert h.ctx.commands.undo() is not None
    assert vm.markers == original.markers
    widget.stage_phrase("全部起音")
    assert apply.isVisible()
    assert vm.tracks == original.tracks
    apply.click()
    assert [c.start_time for c in vm.tracks[0].clips] == pytest.approx([0, 0.62, 2.9])
    assert h.ctx.commands.undo() is not None
    assert vm.tracks == original.tracks
    assert not h.audio.loaded_path
    assert not h.dmx.sent_frames
    assert h.ctx.playback.telemetry().position_s == 0


def test_cancel_restore_and_empty_review_never_replace_authored_audio(lane: Lane, gui: QApplication) -> None:
    h, panel, widget = lane
    index = _install(lane, gui)
    original = panel.view_model.document
    dialog = _review(lane, gui, PhraseFilter.SUSTAIN)
    assert not _child(dialog, QPushButton, "musicSelectionUse").isEnabled()
    _child(dialog, QComboBox, "musicSelectionMode").setCurrentText(PhraseFilter.DRUMS.value)
    _exclude(dialog, 0)
    use = _child(dialog, QPushButton, "musicSelectionUse")
    assert not use.isEnabled()
    _child(dialog, QPushButton, "musicRestoreChecks").click()
    use.click()
    gui.processEvents()
    chosen = widget.roll.choice
    assert chosen is not None
    assert chosen.notes == (index.notes[2],)
    _child(widget, QPushButton, "musicPreview").click()
    gui.processEvents()
    apply = _child(widget, QPushButton, "musicApply")
    assert apply.isVisible()
    dialog = _review(lane, gui, PhraseFilter.TOP)
    _child(dialog, QPushButton, "musicSelectionCancel").click()
    assert widget.roll.choice is chosen
    assert apply.isVisible()
    _child(widget, QPushButton, "musicRestoreNotes").click()
    assert widget.roll.choice is None
    assert apply.isHidden()
    assert panel.view_model.document is original
    assert not h.dmx.sent_frames


def test_review_rejects_a_replaced_score(lane: Lane, gui: QApplication) -> None:
    h, panel, widget = lane
    _install(lane, gui)
    original = panel.view_model.document
    dialog = _review(lane, gui, PhraseFilter.TOP)
    _install(lane, gui)
    _child(dialog, QPushButton, "musicSelectionUse").click()
    gui.processEvents()
    assert widget.roll.choice is None
    assert "未选用" in _child(widget, QPlainTextEdit, "musicResult").toPlainText()
    assert panel.view_model.document is original
    assert not h.dmx.sent_frames


def test_cancel_local_read_keeps_the_review(lane: Lane, gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    h, _, widget = lane
    index = _install(lane, gui)
    dialog = _review(lane, gui, PhraseFilter.TOP)
    _child(dialog, QPushButton, "musicSelectionUse").click()
    gui.processEvents()
    chosen = widget.roll.choice
    assert chosen is not None
    started = Event()

    def read(notes: tuple[TranscribedNote, ...], *, question: str, cancel: Event) -> str:
        started.set()
        cancel.wait(timeout=3)
        return "取消后不应显示"

    monkeypatch.setattr(music, "read_music_locally", read)
    _child(widget, QPushButton, "musicRead").click()
    assert started.wait(3)
    widget.cancel()
    _finish(h, gui)
    assert h.ctx.music_guide.index is index
    assert widget.roll.choice is chosen
    assert _child(widget, QPlainTextEdit, "musicResult").isHidden()
    assert not h.dmx.sent_frames


def test_old_answer_does_not_replace_new_range(lane: Lane, gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    h, panel, widget = lane
    _install(lane, gui)
    before = widget.roll.interval()
    started, release = Event(), Event()

    def read(notes: tuple[TranscribedNote, ...], *, question: str, cancel: Event) -> str:
        started.set()
        release.wait(timeout=3)
        return "过期回答"

    monkeypatch.setattr(music, "read_music_locally", read)
    _child(widget, QPushButton, "musicRead").click()
    try:
        assert started.wait(3)
        panel.view_model.zoom_at(2, anchor_x_px=0)
        widget.sync()
        assert before != widget.roll.interval()
    finally:
        release.set()
        _finish(h, gui)
    text = _child(widget, QPlainTextEdit, "musicResult").toPlainText()
    assert "选区已变化" in text
    assert "过期回答" not in text
    assert not h.dmx.sent_frames


def test_reviewed_voice_drives_lights_from_arrange_menu_and_unpins(lane: Lane, gui: QApplication) -> None:
    h, panel, widget = lane
    _install(lane, gui)
    before = widget.roll.interval()
    dialog = _review(lane, gui, PhraseFilter.DRUMS)
    _child(dialog, QPushButton, "musicSelectionUse").click()
    gui.processEvents()
    panel.view_model.zoom_at(2, anchor_x_px=0)
    widget.sync()
    assert widget.roll.interval() == before
    menu = _child(widget, QToolButton, "musicArrange").menu()
    assert menu is not None
    next(a for a in menu.actions() if "起音布光" in a.text()).trigger()
    gui.processEvents()
    lights = _child(widget, music.OnsetLightsDialog)
    table = _child(lights, QTableWidget, "lightPreview")
    assert table.rowCount() == 1
    start = table.item(0, 1)
    assert start is not None
    assert start.text() == "1.250"
    lights.reject()
    _child(widget, QPushButton, "musicRestoreNotes").click()
    assert widget.roll.choice is None
    assert widget.roll.interval() != before
    assert not h.dmx.sent_frames
