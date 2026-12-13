"""Render a synthetic show through the production timeline, without any output service."""

from __future__ import annotations

from math import cos, pi
from pathlib import Path
from typing import Any, override
from unittest.mock import patch

import pytest
from msgspec.structs import replace
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QKeyEvent, QPainter
from PySide6.QtWidgets import QApplication
from tests.harness import ScenarioHarness

from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.effects import ClipPostProgram, CurveMapping, CurvePoint, EffectMacroSpec, EffectProgramV3
from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import (
    Clip,
    ClipEffectRef,
    ClipFadeConfig,
    ClipLightTrackingConfig,
    ClipMetadata,
    ClipPostConfig,
    ClipTiming,
    Track,
)
from wubaiji.ui.panels.timeline import canvas
from wubaiji.ui.panels.timeline._vm_types import DocumentMutationCommand
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


def _recording(duration: float, cycles: int) -> tuple[DmxFrame, ...]:
    amplitudes = (round(120 + 105 * cos(2 * pi * i * cycles / 96)) for i in range(97))
    return tuple(DmxFrame(1, i * duration / 96, bytes([value]) + bytes(511)) for i, value in enumerate(amplitudes))


def _show() -> ProjectDocument:
    curve = CurveMapping(points=tuple(CurvePoint(i / 5, v) for i, v in enumerate((0.1, 0.95, 0.35, 0.7, 0.85, 0.1))))
    waves = Track(
        id="water",
        name="水型",
        height=84,
        clips=(
            Clip(
                id="cascade",
                track_id="water",
                metadata=ClipMetadata(label="层叠水幕"),
                timing=ClipTiming(1, 6, hold_mode=HoldMode.LAST_FRAME),
                frames=_recording(6, 3),
                fade=ClipFadeConfig(fade_in=1.2, fade_out=0.8),
                post=ClipPostConfig(
                    precharge_enabled=True,
                    precharge_lead_ms=550,
                    post_process_programs=(ClipPostProgram(name="柔光", outputs={"dimmer": "dimmer * 0.8"}),),
                ),
                light_tracking=ClipLightTrackingConfig(enabled=True),
            ),
            Clip(
                id="swell",
                track_id="water",
                metadata=ClipMetadata(label="弧形追浪"),
                timing=ClipTiming(8, 6.5),
                frames=_recording(6.5, 5),
            ),
        ),
    )
    program = EffectProgramV3(
        name="潮汐",
        macros=tuple(EffectMacroSpec(f"macro_{i}") for i in range(1, 4)),
        outputs={"dimmer": "macro_1 * macro_2 + macro_3"},
    )
    envelopes = {
        "macro_1": curve,
        "macro_2": CurveMapping(points=(CurvePoint(0, 0.9), CurvePoint(1, 0.1))),
        "macro_3": CurveMapping(points=(CurvePoint(0, 0.1), CurvePoint(0.5, 0.85), CurvePoint(1, 0.1))),
    }
    effect = Track(
        id="light",
        name="灯光",
        height=74,
        clips=(
            Clip(
                id="pulse",
                track_id="light",
                timing=ClipTiming(0.5, 8),
                effect=ClipEffectRef(preset_name="潮汐", effect_program_v3=program, macro_envelopes=envelopes),
            ),
            Clip(
                id="glow",
                track_id="light",
                timing=ClipTiming(9, 5.5),
                metadata=ClipMetadata(label="余辉"),
                frames=_recording(5.5, 1),
                fade=ClipFadeConfig(fade_out=2),
            ),
        ),
    )
    beats = Track(
        id="beats",
        name="节拍",
        height=46,
        clips=tuple(
            Clip(
                id=f"cue-{i}",
                track_id="beats",
                metadata=ClipMetadata(label="重拍闪烁"),
                timing=ClipTiming(1 + i * 1.15, duration),
                frames=_recording(duration, 1),
            )
            for i, duration in enumerate((0.18, 0.6, 1.0) * 4)
        ),
    )
    camera = Track(
        id="camera",
        name="镜头",
        kind=TrackKind.CAMERA,
        clips=(
            Clip(
                id="pan",
                track_id="camera",
                timing=ClipTiming(2, 10),
                metadata=ClipMetadata(label="环绕全景", trajectories={"yaw": ((0.5, 0.1), (4, 0.8), (9, 0.3))}),
            ),
        ),
    )
    video = Track(
        id="video",
        name="背景",
        kind=TrackKind.VIDEO,
        clips=(Clip(id="sky", track_id="video", timing=ClipTiming(0.5, 14), metadata=ClipMetadata(label="天光渐变")),),
    )
    return ProjectDocument(tracks=(waves, effect, beats, camera, video))


def _check_clip_geometry(panel: TimelinePanel) -> None:
    vm = panel.view_model
    rows = vm.track_rows()
    assert rows[1].sublanes
    assert rows[-1].y_bottom <= panel.canvas.height()
    assert vm.hit_test_clip(vm.time_to_px(4), rows[1].y_bottom - 12) is None
    for row in rows:
        y = row.y_top + row.base_height / 2
        for clip in row.track.clips:
            for fraction, zone in ((0.0, "left"), (0.5, "body"), (1.0, "right")):
                x = vm.time_to_px(clip.start_time + fraction * clip.duration)
                hit = vm.hit_test_clip(x, y)
                assert hit == (row.track, clip, zone)


def _check_cross_track_preview(panel: TimelinePanel, gui: QApplication, tmp_path: Path) -> None:
    vm = panel.view_model
    before = panel.canvas.grab().toImage()
    source, target = vm.track_rows()[:2]
    assert vm.begin_drag("cascade", origin_time_s=4)
    drag = vm.update_drag(5.25, target_track_id=target.track.id, alt_bypass=True)
    assert drag is not None
    assert drag.initial_clips["cascade"] == ("water", 1, 6)
    assert drag.preview_clips["cascade"] == ("light", 2.25, 6)
    gui.processEvents()
    # Observe a single paint pass while retaining the real painters and HiDPI layout.
    painter = canvas.CompactClipPainter
    with (
        patch.object(canvas, "paint_drag_origin", wraps=canvas.paint_drag_origin) as origin,
        patch.object(canvas, "paint_drag_time", wraps=canvas.paint_drag_time) as timing,
        patch.object(painter, "paint", autospec=True, side_effect=painter.paint) as draw,
    ):
        preview = panel.canvas.grab().toImage()
    origin.assert_called_once()
    timing.assert_called_once()
    ghost = origin.call_args.args[1]
    assert ghost.left() == pytest.approx(vm.time_to_px(1))
    assert ghost.right() == pytest.approx(vm.time_to_px(7))
    assert source.y_top < ghost.center().y() < source.y_bottom
    moved = [call for call in draw.call_args_list if call.args[2].id == "cascade"]
    assert len(moved) == 1
    assert moved[0].kwargs["selected"]
    rect, row = moved[0].args[3:5]
    assert row.track.id == "light"
    assert rect.left() == pytest.approx(vm.time_to_px(2.25))
    assert rect.right() == pytest.approx(vm.time_to_px(8.25))
    assert target.y_top < rect.center().y() < target.y_top + target.base_height
    assert timing.call_args.args[1:3] == (rect, drag)
    assert preview != before
    assert panel.grab().save(str(tmp_path / "drag.png"))
    escape = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    escape.ignore()
    panel.canvas.keyPressEvent(escape)
    gui.processEvents()
    assert escape.isAccepted()
    assert vm.drag_session is None
    assert panel.canvas.grab().toImage() == before


def _check_live_trim(panel: TimelinePanel, gui: QApplication) -> None:
    """Record text as Qt draws it, so stale duration labels fail even if geometry is correct."""
    labels: list[str] = []

    class RecordingPainter(QPainter):
        @override
        def drawText(self, *args: Any, **kwargs: Any) -> Any:
            labels.extend(arg for arg in args if isinstance(arg, str))
            return super().drawText(*args, **kwargs)

    vm = panel.view_model
    original = vm.document
    before = panel.canvas.grab().toImage()
    for mode, origin, intervals in (
        ("trim_left", 1, ((2.0, 7.0), (2.5, 7.0))),
        ("trim_right", 7, ((1.0, 6.0), (1.0, 5.25))),
    ):
        assert vm.begin_drag("cascade", mode=mode, origin_time_s=origin)
        previous = before
        for start, end in intervals:
            drag = vm.update_drag(start if mode == "trim_left" else end, alt_bypass=True)
            assert drag is not None
            duration = end - start
            assert drag.preview_clips["cascade"] == ("water", start, duration)
            labels.clear()
            with patch.object(canvas, "QPainter", RecordingPainter):
                preview = panel.canvas.grab().toImage()
            assert preview != previous
            assert f"{duration:.2f}s" in labels
            assert "6.00s" not in labels
            assert any(f"{start:.3f}" in s and f"{end:.3f}" in s and f"{duration:.3f}" in s for s in labels)
            assert vm.document is original
            previous = preview
        vm.cancel_drag()
        gui.processEvents()
        assert vm.drag_session is None
        assert vm.document is original
        assert panel.canvas.grab().toImage() == before


def _check_curve_undo(panel: TimelinePanel, gui: QApplication) -> None:
    """An envelope edit keeps the clip ID but invalidates its plotted curve."""
    vm = panel.view_model
    row = vm.track_rows()[1]
    pulse, glow = row.track.clips

    def apply_effect(effect: ClipEffectRef, label: str) -> Track:
        updated = replace(row.track, clips=(replace(pulse, effect=effect), glow))
        document = replace(vm.document, tracks=tuple(updated if t.id == updated.id else t for t in vm.tracks))
        vm.ctx.commands.execute(DocumentMutationCommand(label=label, document=document))
        gui.processEvents()
        return updated

    first, second, _ = row.sublanes
    x = round(vm.time_to_px(pulse.start_time))
    w = round(vm.time_to_px(pulse.end_time)) - x
    top = row.y_top + row.base_height
    edited = QRect(x, top, w, first.height_px)
    sibling = QRect(x, top + first.height_px, w, second.height_px)
    original = panel.canvas.grab(edited).toImage()
    other = panel.canvas.grab(sibling).toImage()
    program = pulse.effect.effect_program_v3
    assert program is not None
    macros = (replace(program.macros[0], label="亮度"), *program.macros[1:])
    named = replace(pulse.effect, effect_program_v3=replace(program, macros=macros))
    named_track = apply_effect(named, "命名亮度曲线")
    assert vm.track_rows()[1].sublanes[0].label == "亮度"
    assert panel.canvas.grab(edited).toImage() == original
    body = QRect(x, row.y_top, w, row.base_height)
    named_preview = panel.canvas.grab(body).toImage()
    curves = pulse.effect.macro_envelopes
    effect = replace(named, macro_envelopes={**curves, "macro_1": curves["macro_2"]})
    apply_effect(effect, "编辑灯光曲线")
    assert panel.canvas.grab(body).toImage() != named_preview
    assert panel.canvas.grab(edited).toImage() != original
    assert panel.canvas.grab(sibling).toImage() == other
    assert vm.ctx.commands.undo() is not None
    gui.processEvents()
    assert panel.canvas.grab(body).toImage() == named_preview
    assert panel.canvas.grab(edited).toImage() == original
    assert vm.tracks[1] == named_track
    assert vm.ctx.commands.undo() is not None
    assert vm.tracks[1] == row.track


def _check_static_macros(panel: TimelinePanel, gui: QApplication, tmp_path: Path) -> None:
    """An unrecorded effect with no envelopes still shows its authored macro values."""
    vm = panel.view_model
    program = EffectProgramV3(
        name="水幕阵列",
        macros=tuple(EffectMacroSpec(f"macro_{i}", label=name) for i, name in enumerate(("速度", "高度", "间距"), 1)),
        outputs={"dimmer": "macro_1 * macro_2 * macro_3"},
    )
    values = {"macro_1": 0.35, "macro_2": 0.0, "macro_3": 0.65}
    effect = ClipEffectRef(effect_program_v3=program, macro_values=values)
    clip = Clip(id="array", track_id="water", timing=ClipTiming(16, 12), effect=effect)
    assert vm.add_clip("water", clip) is not None
    gui.processEvents()
    row = vm.track_rows()[0]
    x = round(vm.time_to_px(clip.start_time))
    area = QRect(x, row.y_top, round(vm.time_to_px(clip.end_time)) - x, row.base_height)
    assert panel.canvas.rect().contains(area)
    before = panel.canvas.grab(area).toImage()
    assert before.save(str(tmp_path / "macro_before.png"))
    raised = replace(clip, effect=replace(effect, macro_values={**values, "macro_2": 0.95}))
    water = replace(row.track, clips=tuple(raised if c.id == clip.id else c for c in row.track.clips))
    document = replace(vm.document, tracks=(water, *vm.tracks[1:]))
    vm.ctx.commands.execute(DocumentMutationCommand(label="调整水幕高度", document=document))
    gui.processEvents()
    after = panel.canvas.grab(area).toImage()
    assert after.save(str(tmp_path / "macro_after.png"))
    assert after != before
    assert vm.ctx.commands.undo() is not None
    gui.processEvents()
    assert panel.canvas.grab(area).toImage() == before


def test_clip_detail_at_two_scales(gui: QApplication, tmp_path: Path) -> None:
    with ScenarioHarness(initial_document=_show(), load_builtins=False) as h:
        panel = TimelinePanel(h.ctx)
        try:
            apply_master_stylesheet(panel)
            panel.resize(1440, 580)
            panel.show()
            gui.processEvents()
            vm = panel.view_model
            initial = vm.document
            assert vm.toggle_sublane_expand("light")
            vm.zoom_at(panel.canvas.width() / 15 / vm.viewport.px_per_sec, anchor_x_px=0)
            gui.processEvents()
            _check_clip_geometry(panel)
            focus = QRect(round(vm.time_to_px(4)) - 40, 5, 80, vm.track_rows()[0].base_height - 10)
            plain = panel.canvas.grab(focus).toImage()
            vm.select_clip("cascade")
            gui.processEvents()
            assert panel.canvas.grab(focus).toImage() != plain
            assert panel.grab().save(str(tmp_path / "clips.png"))
            _check_cross_track_preview(panel, gui, tmp_path)
            _check_live_trim(panel, gui)
            vm.zoom_at(0.5, anchor_x_px=0)
            gui.processEvents()
            _check_clip_geometry(panel)
            assert panel.grab().save(str(tmp_path / "compact.png"))
            assert vm.document is initial
            _check_curve_undo(panel, gui)
            _check_static_macros(panel, gui, tmp_path)
        finally:
            panel.close()


def test_video_conflict_preview_matches_drop_and_allows_touching_edges(gui: QApplication, tmp_path: Path) -> None:
    clips = tuple(
        Clip(id=label, track_id="video", timing=ClipTiming(t, 3), metadata=ClipMetadata(label=label))
        for label, t in (("开场", 0), ("转场", 5))
    )
    project = ProjectDocument(tracks=(Track(id="video", kind=TrackKind.VIDEO, clips=clips),))
    with ScenarioHarness(initial_document=project, load_builtins=False) as harness:
        panel = TimelinePanel(harness.ctx)
        try:
            apply_master_stylesheet(panel)
            panel.resize(1100, 300)
            panel.show()
            gui.processEvents()
            vm = panel.view_model
            original = vm.document
            for start, rejected in ((2.5, True), (3.0, False)):
                assert vm.begin_drag("转场", origin_time_s=5)
                assert vm.update_drag(start, alt_bypass=True)
                with patch.object(canvas, "paint_drag_time", wraps=canvas.paint_drag_time) as feedback:
                    image = panel.canvas.grab()
                assert feedback.call_args.kwargs["video_overlap"] is rejected
                if rejected:
                    assert image.save(str(tmp_path / "video_overlap.png"))
                assert vm.commit_drag() is not rejected
                if rejected:
                    assert vm.document is original
                else:
                    assert vm.tracks[0].clips[1].start_time == 3.0
                    assert vm.ctx.commands.undo() is not None
                    assert vm.tracks[0].clips == clips
        finally:
            panel.close()


def test_waveform_is_source_based_visible_only_and_shared_with_expanded_lane(gui: QApplication, tmp_path: Path) -> None:
    song = Clip("take", track_id="song", timing=ClipTiming(0, 180), metadata=ClipMetadata(label="潮声"))
    track = Track("song", kind=TrackKind.AUDIO, name="音频", clips=(song,), height=78)
    project = ProjectDocument(tracks=(track,))
    with ScenarioHarness(initial_document=project, load_builtins=False) as harness:
        panel = TimelinePanel(harness.ctx)
        try:
            apply_master_stylesheet(panel)
            panel.resize(1100, 300)
            panel.show()
            gui.processEvents()
            vm = panel.view_model
            assert vm.toggle_sublane_expand("song")
            vm.set_scroll(scroll_x_px=60 * vm.viewport.px_per_sec)
            gui.processEvents()
            row = vm.track_rows()[0]
            body = QRect(0, row.y_top, panel.canvas.width(), row.base_height)
            detail = QRect(0, row.y_top + row.base_height, panel.canvas.width(), row.sublanes[0].height_px)
            empty = panel.canvas.grab(body).toImage(), panel.canvas.grab(detail).toImage()
            # Loud material lies entirely before the visible interval.
            vm.set_waveform_peaks("song", (1.0,) * 400 + (0.0,) * 1400)
            assert panel.canvas.grab(body).toImage() == empty[0]
            assert panel.canvas.grab(detail).toImage() == empty[1]
            peaks = tuple(0.12 + 0.85 * abs(cos(i * 0.05)) for i in range(1800))
            vm.set_waveform_peaks("song", peaks)
            assert panel.canvas.grab(body).toImage() != empty[0]
            assert panel.canvas.grab(detail).toImage() != empty[1]
            assert panel.grab().save(str(tmp_path / "waveform.png"))
            vm.set_waveform_peaks("song", ())
            assert panel.canvas.grab(body).toImage() == empty[0]
            assert panel.canvas.grab(detail).toImage() == empty[1]
        finally:
            panel.close()
