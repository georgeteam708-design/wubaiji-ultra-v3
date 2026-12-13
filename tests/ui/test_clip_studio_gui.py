"""Exercise the clip inspector with real document edits and in-memory services."""

from __future__ import annotations

from collections.abc import Iterator

import msgspec
import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QScrollArea, QTreeWidget
from tests.harness import ScenarioHarness

from wubaiji.application.commands import with_document_tracks
from wubaiji.application.context import ApplicationContext
from wubaiji.domain import (
    Clip,
    ClipEffectRef,
    ClipFadeConfig,
    ClipLightTrackingConfig,
    ClipMetadata,
    ClipPostConfig,
    ClipPostProgram,
    ClipSequentialConfig,
    ClipTiming,
    ClipVisualMediaRef,
    EffectProgramV3,
    ProjectDocument,
    Track,
    TrackKind,
)
from wubaiji.ui.panels.clip_studio.panel import ClipStudioPanel
from wubaiji.ui.panels.clip_studio.post_chain import PostChain
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui

type Studio = tuple[ClipStudioPanel, ApplicationContext]


def _document() -> ProjectDocument:
    clip = Clip(
        "clip-a",
        track_id="t1",
        metadata=ClipMetadata(label="水幕序章 · 晨曦"),
        timing=ClipTiming(start_time=12.5, duration=8.0, playback_rate=1.25),
        fade=ClipFadeConfig(fade_in=1.5, fade_out=2.0, transition_curve="EaseInOut"),
        sequential=ClipSequentialConfig(fade_groups=4, fade_group_mirror=True),
        light_tracking=ClipLightTrackingConfig(enabled=True, max_brightness=192),
        effect=ClipEffectRef(preset_name="浪涌 · 青蓝渐变"),
        post=ClipPostConfig(
            precharge_enabled=True,
            precharge_lead_ms=125.0,
            post_process_programs=(
                ClipPostProgram("水幕柔化", {"pump": "pump"}),
                ClipPostProgram("亮度补偿", {"dimmer": "dimmer"}, enabled=False),
                ClipPostProgram("暖色修正", {"R": "R", "G": "G", "B": "B"}),
            ),
        ),
        visual_media=ClipVisualMediaRef(media_kind=TrackKind.VIDEO, asset_id="lake-reflection-02"),
    )
    other = Clip("clip-b", track_id="t1", timing=ClipTiming(start_time=24.0, duration=6.5))
    return with_document_tracks(ProjectDocument(), [Track("t1", clips=(clip, other))])


@pytest.fixture
def studio(gui: QApplication) -> Iterator[Studio]:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        ctx = harness.ctx
        panel = ClipStudioPanel(ctx)
        try:
            apply_master_stylesheet(panel)
            panel.resize(1070, 360)
            panel.show()
            gui.processEvents()
            assert not panel._tabs.isVisible()
            ctx.selection.set_clips(("clip-a",))
            gui.processEvents()
            assert panel._tabs.isVisible()
            assert not ctx.commands.can_undo()
            yield panel, ctx
        finally:
            panel.close()
            panel.deleteLater()
            gui.processEvents()


def _selected(panel: ClipStudioPanel) -> Clip:
    clip = panel.view_model.active_clip
    assert clip is not None
    return clip


@pytest.mark.parametrize(("width", "height"), [(1070, 360), (360, 510)])
def test_all_five_pages_fit_the_dock(gui: QApplication, studio: Studio, width: int, height: int) -> None:
    panel, ctx = studio
    panel.resize(width, height)
    tabs = panel._tabs
    assert tabs.count() == 5
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        # Resizing a scroll area can post a second layout request when its vertical bar appears.
        gui.processEvents()
        gui.processEvents()
        page = tabs.currentWidget()
        label = tabs.tabText(index)
        assert panel.size() == QSize(width, height), label
        assert isinstance(page, QScrollArea), label
        assert page.isVisible(), label
        content = page.widget()
        assert content is not None
        assert page.horizontalScrollBar().maximum() == 0, label
        assert content.width() <= page.viewport().width(), label
        if width == 1070:
            assert page.verticalScrollBar().maximum() == 0, label
            assert content.height() <= page.viewport().height(), label
    assert not ctx.commands.can_undo()


def test_localized_curve_keeps_its_document_key(studio: Studio) -> None:
    panel, ctx = studio
    panel._tabs.setCurrentIndex(1)
    curve = panel._curve
    assert curve.currentData() == "EaseInOut"
    assert any("\u4e00" <= char <= "\u9fff" for char in curve.currentText())
    linear = curve.findData("Linear")
    assert linear >= 0
    curve.setCurrentIndex(linear)
    assert _selected(panel).fade.transition_curve == "Linear"
    assert ctx.commands.undo() is not None
    assert curve.currentData() == "EaseInOut"


def test_effective_envelope_and_time_labels_follow_edit_and_undo(studio: Studio) -> None:
    panel, ctx = studio
    panel._tabs.setCurrentIndex(1)
    assert panel._end_value.text() == "20.500 s"
    panel._dur_spin.setValue(1.75)
    assert panel._end_value.text() == "14.250 s"
    for plot in (panel._timing_preview, panel._fade_preview):
        duration, rise, fall = plot._spans
        assert rise + fall == pytest.approx(duration)
        assert plot._compressed
    assert panel._fi_spin.value() == 1.5
    assert panel._fo_spin.value() == 2.0
    assert ctx.commands.undo() is not None
    assert panel._timing_preview._spans == panel._fade_preview._spans == (8.0, 1.5, 2.0)
    assert not panel._fade_preview._compressed


def test_long_names_do_not_widen_the_narrow_clip_editor(gui: QApplication, studio: Studio) -> None:
    panel, ctx = studio
    doc = ctx.session.document
    original = _selected(panel)
    title = "远岸与晨曦" * 15
    program = EffectProgramV3(name="long_program_" * 5)
    clip = msgspec.structs.replace(
        original,
        metadata=ClipMetadata(label=title),
        effect=ClipEffectRef(effect_program_v3=program),
        timing=ClipTiming(start_time=36450.572, duration=1320.161),
    )
    track = msgspec.structs.replace(doc.tracks[0], clips=(clip,))
    ctx.session.replace_document(with_document_tracks(doc, [track]), label="长名称")
    panel._tabs.setCurrentIndex(4)
    panel.resize(360, 510)
    gui.processEvents()
    gui.processEvents()
    page = panel._tabs.currentWidget()
    assert isinstance(page, QScrollArea)
    assert page.horizontalScrollBar().maximum() == 0
    assert panel._header.toolTip() == title
    assert panel._program.toolTip() == program.name
    assert panel._program.text() != program.name


def test_numeric_edits_preserve_zero_across_reselection(studio: Studio) -> None:
    panel, ctx = studio
    spins = panel._tabs.findChildren(QAbstractSpinBox)
    assert spins
    assert all(not spin.keyboardTracking() for spin in spins)
    panel._tabs.setCurrentIndex(2)
    assert panel._lt_max_b.value() == 192
    panel._lt_max_b.setValue(0)
    panel._tabs.setCurrentIndex(3)
    assert panel._precharge_lead.value() == 125.0
    panel._precharge_lead.setValue(0.0)
    ctx.selection.set_clips(("clip-b",))
    assert _selected(panel).id == "clip-b"
    ctx.selection.set_clips(("clip-a",))
    clip = _selected(panel)
    assert clip.light_tracking.max_brightness == panel._lt_max_b.value() == 0
    assert clip.post.precharge_lead_ms == panel._precharge_lead.value() == 0.0
    assert ctx.commands.undo() is not None
    assert panel._precharge_lead.value() == 125.0
    assert panel._lt_max_b.value() == 0
    assert ctx.commands.undo() is not None
    assert panel._lt_max_b.value() == 192
    assert not ctx.commands.can_undo()


def test_tracking_color_preview_is_local_until_edit_finishes(studio: Studio) -> None:
    panel, ctx = studio
    panel._tabs.setCurrentIndex(2)
    original = _selected(panel).light_tracking.color
    panel._lt_color.setText("teal")
    assert panel._lt_swatch.pixmap().toImage().pixelColor(0, 0).name() == QColor("teal").name()
    assert not ctx.commands.can_undo()
    panel._lt_color.editingFinished.emit()
    assert _selected(panel).light_tracking.color == "teal"
    assert ctx.commands.undo() is not None
    assert panel._lt_color.text() == original
    assert not ctx.commands.can_undo()


def test_selecting_no_media_clears_reference_and_undo_restores_it(studio: Studio) -> None:
    panel, ctx = studio
    panel._tabs.setCurrentIndex(4)
    original = _selected(panel)
    media = original.visual_media
    assert media is not None
    assert panel._vm_kind.currentData() == TrackKind.VIDEO.value
    none_index = panel._vm_kind.findData("")
    assert none_index >= 0
    panel._vm_kind.setCurrentIndex(none_index)
    assert _selected(panel) == msgspec.structs.replace(original, visual_media=None)
    assert panel._vm_asset.text() == ""
    assert not panel._vm_asset.isEnabled()
    assert not panel._vm_water_refl.isEnabled()
    assert ctx.commands.undo() is not None
    assert _selected(panel) == original
    assert panel._vm_kind.currentData() == TrackKind.VIDEO.value
    assert panel._vm_asset.text() == media.asset_id
    assert panel._vm_asset.isEnabled()
    assert not ctx.commands.can_undo()


def test_post_chain_toggles_only_the_requested_program_and_supports_undo(studio: Studio) -> None:
    panel, ctx = studio
    panel._tabs.setCurrentIndex(4)
    first, middle, last = _selected(panel).post.post_process_programs
    chain = panel.findChild(PostChain)
    assert chain is not None
    tree = chain.findChild(QTreeWidget, "clipPostChain")
    assert tree is not None
    assert tree.isVisible()
    assert tree.topLevelItemCount() == 3
    row = tree.topLevelItem(1)
    assert row is not None
    assert middle.name in row.text(0)
    assert row.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert row.checkState(0) == Qt.CheckState.Unchecked
    toggles: list[int] = []
    chain.toggled.connect(toggles.append)
    row.setCheckState(0, Qt.CheckState.Checked)
    expected = (first, msgspec.structs.replace(middle, enabled=True), last)
    assert _selected(panel).post.post_process_programs == expected
    assert row.checkState(0) == Qt.CheckState.Checked
    assert ctx.commands.undo() is not None
    assert _selected(panel).post.post_process_programs == (first, middle, last)
    assert row.checkState(0) == Qt.CheckState.Unchecked
    assert not ctx.commands.can_undo()
    assert ctx.commands.redo() is not None
    assert _selected(panel).post.post_process_programs == expected
    assert row.checkState(0) == Qt.CheckState.Checked
    assert toggles == [1]
