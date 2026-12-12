"""GUI integration for the existing timeline's opt-in note roll."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QSpinBox, QTableWidget, QToolButton, QWidget
from tests.harness import ScenarioHarness

from wubaiji.application.music_guide import NoteIndex
from wubaiji.domain.fixtures import FixtureGroup, FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import AudioClipStateDoc, ProjectSubstores
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineMarker, Track
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.ui.panels.timeline._onset_lights import OnsetLightsDialog
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


def _find[T: QWidget](parent: QWidget, kind: type[T], name: str) -> T:
    child = parent.findChild(kind, name)
    assert child is not None, name
    assert child.isVisible(), name
    return child


@pytest.fixture
def editor(gui: QApplication) -> Iterator[tuple[ScenarioHarness, TimelinePanel, OnsetLightsDialog]]:
    doc = ProjectDocument(
        markers=(TimelineMarker(0.25, "开场"),),
        tracks=(Track("keep", clips=(Clip("old", "keep", timing=ClipTiming(duration=0.4)),)),),
        substores=ProjectSubstores(audio_clip_state=AudioClipStateDoc(start_time=0.5)),
        fixtures=(FixtureInstance("lamp", "led"),),
        fixture_profiles=(FixtureProfile("led", channels=("R", "pump", "G", "B")),),
        fixture_groups=(FixtureGroup("back", "后排", fixture_ids=("lamp",)),),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        guide = h.ctx.music_guide
        ticket = guide.begin()
        assert ticket is not None
        notes = tuple(TranscribedNote(t, t + 0.32, 60, 95, 0, 0) for t in (0.25, 1.0, 1.4))
        assert guide.finish(ticket, NoteIndex(NoteTranscript(notes, "MIDI")))
        panel = TimelinePanel(h.ctx)
        try:
            panel.view_model.select_clip("old")
            apply_master_stylesheet(panel)
            panel.resize(930, 525)
            panel.show()
            gui.processEvents()
            _find(panel, QToolButton, "timelineMusicToggle").click()
            gui.processEvents()
            btn = _find(panel, QToolButton, "musicArrange")
            assert btn.isEnabled()
            assert btn.width() >= btn.fontMetrics().horizontalAdvance(btn.text())
            menu = btn.menu()
            assert menu is not None
            action = next(a for a in menu.actions() if "起音布光" in a.text())
            action.trigger()
            gui.processEvents()
            dialog = _find(panel, OnsetLightsDialog, "onsetLights")
            yield h, panel, dialog
        finally:
            panel.close()
            gui.processEvents()


def test_create_muted_track_with_checked_notes_only(
    editor: tuple[ScenarioHarness, TimelinePanel, OnsetLightsDialog],
) -> None:
    h, panel, dialog = editor
    original = h.ctx.session.document
    write = _find(dialog, QPushButton, "writeLights")
    assert not write.isEnabled()
    _find(dialog, QComboBox, "lightTarget").setCurrentIndex(1)
    assert write.isEnabled()
    table = _find(dialog, QTableWidget, "lightPreview")
    assert table.rowCount() == 3
    position = table.item(0, 1)
    assert position is not None
    assert position.text() == "0.750"
    keep = table.item(1, 0)
    assert keep is not None
    keep.setCheckState(Qt.CheckState.Unchecked)
    _find(dialog, QSpinBox, "lightLevel").setValue(50)
    changed = table.item(1, 0)
    assert changed is not None
    assert changed.checkState() == Qt.CheckState.Unchecked
    assert h.ctx.session.document is original
    write.click()
    after = h.ctx.session.document
    assert after.revision == original.revision + 1
    assert after.markers == original.markers
    track = after.tracks[-1]
    assert track.muted
    assert panel.view_model.selected_track_ids == (track.id,)
    assert panel.view_model.selected_clip_ids == tuple(c.id for c in track.clips)
    assert tuple(c.start_time for c in track.clips) == (0.75, 1.9)
    assert track.clips[0].frames[0].data[:4] == bytes((95, 0, 61, 24))
    assert h.ctx.playback.telemetry().position_s == 0
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.tracks == original.tracks
    assert not h.dmx.sent_frames


@pytest.mark.parametrize("reason", ["source", "playback", "recording", "cancel", "busy", "selection", "drag"])
def test_block_stale_or_busy_write(
    editor: tuple[ScenarioHarness, TimelinePanel, OnsetLightsDialog], reason: str
) -> None:
    h, panel, dialog = editor
    original = h.ctx.session.document
    _find(dialog, QComboBox, "lightTarget").setCurrentIndex(1)
    write = _find(dialog, QPushButton, "writeLights")
    if reason == "source":
        h.ctx.music_guide.clear()
    elif reason == "playback":
        h.ctx.playback.play()
    elif reason == "recording":
        h.ctx.recorder.start()
    elif reason == "busy":
        assert h.ctx.music_guide.begin() is not None
    elif reason == "selection":
        panel.view_model.set_scroll(scroll_x_px=12)
    elif reason == "drag":
        assert panel.view_model.begin_drag("old", origin_time_s=0.0)
    else:
        dialog.reject()
    if reason != "cancel":
        write.click()
    assert h.ctx.session.document is original
    assert panel.view_model.selected_clip_ids == ("old",)
    assert not h.dmx.sent_frames
