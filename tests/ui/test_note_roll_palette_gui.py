"""Check rendered pitch bands independently of project and fixture colours."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication
from tests.ui.test_music_selection_gui import Lane
from tests.ui.test_timeline_music_gui import lane as lane

from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.music_phrase_selection import select_phrase
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.ui.theme.tokens import RHINE_PALETTE

pytestmark = pytest.mark.gui


def test_pitch_split_and_percussion_keep_distinct_warm_colours(lane: Lane, gui: QApplication) -> None:
    harness, panel, assistant = lane
    original = harness.ctx.session.document
    low = TranscribedNote(0.1, 0.6, 59, 95, 0, 0, 1.0)
    high = TranscribedNote(0.1, 0.6, 60, 95, 0, 0, 1.0)
    drum = TranscribedNote(0.1, 0.6, 64, 95, 9, 0, 1.0)
    score = NoteIndex(NoteTranscript((low, high, drum), "synthetic"))
    guide = harness.ctx.music_guide
    ticket = guide.begin()
    assert ticket is not None
    assert guide.finish(ticket, score)
    panel.view_model.notify_layout_changed()
    gui.processEvents()
    roll = assistant.roll
    image = roll.grab().toImage()
    x = round(panel.view_model.time_to_px(0.35 + roll.offset) * image.devicePixelRatio())
    column = [image.pixelColor(x, y) for y in range(image.height())]
    colours = [QColor(RHINE_PALETTE[key]) for key in ("rhine_amber", "accent", "muted")]
    assert all(colour.red() > colour.green() > colour.blue() for colour in colours)
    drum_y, high_y, low_y = (column.index(colour) for colour in colours)
    assert drum_y < high_y < low_y
    choice = select_phrase(score, roll.interval()).without(frozenset({high}))
    roll.set_choice(choice)
    muted = roll.grab().toImage()
    assert muted.pixelColor(x, high_y).lightness() > column[high_y].lightness()
    roll.set_choice(None)
    assert roll.grab().toImage().pixelColor(x, high_y) == column[high_y]
    assert harness.ctx.session.document is original
    assert not harness.dmx.sent_frames
