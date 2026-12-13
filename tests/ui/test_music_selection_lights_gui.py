"""Use the reviewed chord members for both the light preview and the muted track."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QSpinBox, QTableWidget
from tests.harness import ScenarioHarness
from tests.ui.test_timeline_onset_lights_gui import _find
from tests.ui.test_timeline_onset_lights_gui import editor as editor

from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.music_phrase_selection import PhraseFilter, select_phrase
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote, pitch_name
from wubaiji.ui.panels.timeline._note_roll import NoteRoll
from wubaiji.ui.panels.timeline._onset_lights import OnsetLightsDialog
from wubaiji.ui.panels.timeline.panel import TimelinePanel

pytestmark = pytest.mark.gui


@pytest.mark.parametrize("mode", [PhraseFilter.TOP, PhraseFilter.ALL])
def test_reviewed_chord_ignores_excluded_strongest_note(
    editor: tuple[ScenarioHarness, TimelinePanel, OnsetLightsDialog], gui: QApplication, mode: PhraseFilter
) -> None:
    h, panel, earlier = editor
    earlier.reject()
    original = h.ctx.session.document
    loud = TranscribedNote(0.25, 0.62, 48, 127, 0, 0)
    quiet = TranscribedNote(0.25, 0.47, 76, 43, 0, 0)
    index = NoteIndex(NoteTranscript((loud, quiet), "MIDI"))
    guide = h.ctx.music_guide
    ticket = guide.begin()
    assert ticket is not None
    assert guide.finish(ticket, index)
    panel.view_model.notify_layout_changed()
    gui.processEvents()
    roll = _find(panel, NoteRoll, "timelineNoteRoll")
    selected = select_phrase(index, roll.interval(), mode)
    if mode is PhraseFilter.ALL:
        selected = selected.without(frozenset({loud}))
    assert selected.notes == (quiet,)
    dialog = OnsetLightsDialog(panel.view_model, roll, index, panel, selection=selected)
    dialog.open()
    gui.processEvents()
    _find(dialog, QComboBox, "lightTarget").setCurrentIndex(1)
    _find(dialog, QSpinBox, "lightLevel").setValue(50)
    table = _find(dialog, QTableWidget, "lightPreview")
    assert table.rowCount() == 1
    pitch, velocity = table.item(0, 2), table.item(0, 3)
    assert pitch is not None
    assert velocity is not None
    assert pitch.text() == pitch_name(quiet.pitch)
    assert velocity.text() == str(quiet.velocity)
    assert h.ctx.session.document is original
    _find(dialog, QPushButton, "writeLights").click()
    track = h.ctx.session.document.tracks[-1]
    assert track.muted
    assert len(track.clips) == 1
    clip = track.clips[0]
    assert clip.start_time == 0.75
    assert clip.metadata.score_meta["onset_light"]["pitch"] == quiet.pitch
    assert clip.frames[0].data[0] == round(255 * 0.5 * quiet.velocity / 127)
    assert guide.index is index
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.tracks == original.tracks
    assert not h.dmx.sent_frames


@pytest.mark.parametrize("reason", ["source", "interval", "empty"])
def test_invalid_or_empty_review_never_reverts_to_all_notes(
    editor: tuple[ScenarioHarness, TimelinePanel, OnsetLightsDialog], gui: QApplication, reason: str
) -> None:
    h, panel, earlier = editor
    earlier.reject()
    original = h.ctx.session.document
    index = h.ctx.music_guide.index
    assert index is not None
    roll = _find(panel, NoteRoll, "timelineNoteRoll")
    source = NoteIndex(NoteTranscript(index.notes, index.source)) if reason == "source" else index
    interval = (0.0, 2.0) if reason == "interval" else roll.interval()
    selected = select_phrase(source, interval)
    assert selected.notes
    if reason == "empty":
        selected = selected.without(frozenset(selected.notes))
    dialog = OnsetLightsDialog(panel.view_model, roll, index, panel, selection=selected)
    dialog.open()
    gui.processEvents()
    _find(dialog, QComboBox, "lightTarget").setCurrentIndex(1)
    assert _find(dialog, QTableWidget, "lightPreview").rowCount() == 0
    assert not _find(dialog, QPushButton, "writeLights").isEnabled()
    dialog.reject()
    assert h.ctx.session.document is original
    assert not h.dmx.sent_frames
