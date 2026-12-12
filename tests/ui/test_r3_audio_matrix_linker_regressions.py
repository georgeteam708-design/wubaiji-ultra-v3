"""Round 3C UI Regressions for Audio, Matrix & Linker Panels (BUG-UI-15, BUG-UI-17).

Runs on real `create_application_context()` with desktop Windows platform (`QT_QPA_PLATFORM=windows`).
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import av
import numpy as np
import pytest
import shiboken6
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit, QPushButton

from wubaiji.application.context import create_application_context
from wubaiji.domain.audio import AudioFeatures, MusicStructureEvent
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.fakes import FakeAudioEngine, FakeDmxTransport, FakeRender3DHost
from wubaiji.ui.panels.audio.audio_bridge_panel import AudioBridgePanel
from wubaiji.ui.panels.audio.source_bar import GlobalAudioSourceBar, _BeatThisTask
from wubaiji.ui.panels.audio.viewmodel import BRIDGE_DOMAINS, AudioBridgeViewModel
from wubaiji.ui.panels.linker.panel import LinkerPanel
from wubaiji.ui.panels.linker.viewmodel import LINK_PRESET_BY_ID, LinkerViewModel
from wubaiji.ui.panels.matrix.panel import MatrixSlideshowPanel


class _ThreadTrackingAudioEngine(FakeAudioEngine):
    """FakeAudioEngine recording the thread ID where `extract_features` runs."""

    def __init__(self, features: AudioFeatures, structure_event: MusicStructureEvent | None = None) -> None:
        super().__init__(duration_s=features.duration, features=features, structure_event=structure_event)
        self.extract_thread_ids: list[int] = []

    def extract_features(self, path: str, *, use_neural: bool = True) -> AudioFeatures:
        self.extract_thread_ids.append(threading.get_ident())
        return super().extract_features(path, use_neural=use_neural)


def _make_ctx(tmp_path: Path, *, audio_engine: Any = None) -> Any:
    return create_application_context(
        load_builtins=True,
        use_native_adapters=False,
        render_host=FakeRender3DHost(),
        dmx_transport=FakeDmxTransport(),
        audio_engine=audio_engine,
        settings_path=tmp_path / "settings.json",
    )


def _make_matrix_doc() -> ProjectDocument:
    prof = FixtureProfile(id="rgb_dim", name="RGBW Dim", channel_count=4, channels=("dimmer", "R", "G", "B"))
    fixtures = (
        FixtureInstance(id="fx_1", def_id="rgb_dim", name="F1", universe=1, start_channel=1, pos_x=0.0, pos_y=0.0),
        FixtureInstance(id="fx_2", def_id="rgb_dim", name="F2", universe=1, start_channel=5, pos_x=100.0, pos_y=0.0),
        FixtureInstance(id="fx_3", def_id="rgb_dim", name="F3", universe=1, start_channel=9, pos_x=0.0, pos_y=100.0),
        FixtureInstance(id="fx_4", def_id="rgb_dim", name="F4", universe=1, start_channel=13, pos_x=100.0, pos_y=100.0),
    )
    return ProjectDocument(fixture_profiles=(prof,), fixtures=fixtures)


def _write_test_video(path: Path) -> None:
    with av.open(str(path), mode="w") as container:
        stream = container.add_stream("mpeg4", rate=10)
        stream.width = 16
        stream.height = 16
        stream.pix_fmt = "yuv420p"
        rgb = np.full((16, 16, 3), 235, dtype=np.uint8)
        for _ in range(2):
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


# =============================================================================
# BUG-UI-15 (1): _BeatThisTask worker-thread isolation & GUI-thread publish
# =============================================================================


@pytest.mark.gui
def test_bug_ui_15_1_beat_this_worker_thread_does_not_mutate_vm_or_publish_off_gui_thread(
    gui: Any,
    tmp_path: Path,
) -> None:
    expected = AudioFeatures(
        bpm=136.0,
        beat_times=(0.0, 0.441, 0.882, 1.323),
        duration=8.0,
    )
    audio = _ThreadTrackingAudioEngine(expected)
    ctx = _make_ctx(tmp_path, audio_engine=audio)
    gui_tid = threading.get_ident()
    published_on_tids: list[tuple[int, AudioFeatures]] = []
    unsub = ctx.events.subscribe(
        "audio.features_ready",
        lambda feats: published_on_tids.append((threading.get_ident(), feats)),
    )
    bar = GlobalAudioSourceBar(ctx)
    finished_msgs: list[str] = []
    bar.analysis_finished.connect(finished_msgs.append)
    try:
        bar.view_model.load_audio_file("demo_track.wav")
        assert _BeatThisTask.__init__.__code__.co_varnames[:4] == ("self", "audio_engine", "path", "signals")

        bar._analyze_btn.click()
        deadline = time.monotonic() + 5.0
        while not finished_msgs and time.monotonic() < deadline:
            QThreadPool.globalInstance().waitForDone(50)
            gui.processEvents()
        QThreadPool.globalInstance().waitForDone(2000)
        gui.processEvents()

        assert len(finished_msgs) == 1
        assert audio.extract_thread_ids
        assert any(tid != gui_tid for tid in audio.extract_thread_ids)
        assert len(published_on_tids) == 1
        assert published_on_tids[0][0] == gui_tid
        assert published_on_tids[0][1] is expected
        assert bar.view_model.bpm == pytest.approx(136.0)
        assert bar.view_model.features is expected
        assert "136.0 BPM" in bar._bpm_lbl.text()
        assert bar._analyze_btn.isEnabled() is True
    finally:
        unsub()
        bar.close()
        ctx.close()


# =============================================================================
# BUG-UI-15 (2): Live audio structure/feature events animate VU/BPM/FFT & cleanup
# =============================================================================


@pytest.mark.gui
def test_bug_ui_15_2_live_audio_events_animate_vu_bpm_fft_and_cleanup_on_close(
    gui: Any,
    tmp_path: Path,
) -> None:
    polled_ev = MusicStructureEvent(
        rms=0.42,
        peak=0.71,
        bands=(0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9),
        bpm=118.0,
        section_label="verse",
        has_audio=True,
    )
    audio = _ThreadTrackingAudioEngine(AudioFeatures(bpm=120.0, duration=4.0), structure_event=polled_ev)
    ctx = _make_ctx(tmp_path, audio_engine=audio)
    bar = GlobalAudioSourceBar(ctx)
    bridge = AudioBridgePanel(ctx)
    try:
        ev = MusicStructureEvent(
            rms=0.65,
            peak=0.92,
            bands=(0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2),
            bpm=132.0,
            beat_phase=0.25,
            section_label="drop",
            has_audio=True,
        )
        ctx.events.publish("audio.structure_event", ev)
        gui.processEvents()

        assert bar.view_model.vu_level == pytest.approx(0.65)
        assert bar.view_model.vu_peak == pytest.approx(0.92)
        assert bar._vu.level == pytest.approx(0.65)
        assert bar._vu.peak == pytest.approx(0.92)
        assert "132.0 BPM" in bar._bpm_lbl.text()
        assert "drop" in bar._bpm_lbl.text()
        assert bridge.view_model.fft_energies == pytest.approx((0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2))
        assert bridge._domain_tabs[0]._fft_strip.energies == pytest.approx((0.9, 0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2))

        # Sequence topic `audio.structure_events` also animates meters
        ev2 = MusicStructureEvent(
            rms=0.35,
            peak=0.50,
            bands=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8),
            bpm=140.0,
            section_label="chorus",
            has_audio=True,
        )
        ctx.events.publish("audio.structure_events", (ev, ev2))
        gui.processEvents()
        assert bar.view_model.vu_level == pytest.approx(0.35)
        assert bar.view_model.bpm == pytest.approx(140.0)
        assert bridge._domain_tabs[1]._fft_strip.energies == pytest.approx((0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8))

        # Playing playback telemetry polls `audio.current_structure_event()`
        audio.play(0.0)
        ctx.events.publish("playback.telemetry", object())
        gui.processEvents()
        assert bar.view_model.vu_level == pytest.approx(0.42)
        assert bar.view_model.bpm == pytest.approx(118.0)
        assert bridge._domain_tabs[0]._fft_strip.energies == pytest.approx((0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9))

        # Close cleans up all subscriptions & stops timers
        bar.close()
        bridge.close()
        assert bar._poll_timer.isActive() is False
        assert bridge._poll_timer.isActive() is False

        post_close_ev = MusicStructureEvent(
            rms=0.99,
            peak=0.99,
            bands=(1.0,) * 8,
            bpm=175.0,
            section_label="outro",
            has_audio=True,
        )
        ctx.events.publish("audio.structure_event", post_close_ev)
        gui.processEvents()
        assert bar.view_model.bpm == pytest.approx(118.0)
        assert bridge.view_model.fft_energies[0] == pytest.approx(0.2)
    finally:
        bar.close()
        bridge.close()
        ctx.close()


# =============================================================================
# BUG-UI-15 (3): AudioBridge per-mapping delete buttons & 4-domain isolation
# =============================================================================


@pytest.mark.gui
def test_bug_ui_15_3_audio_bridge_delete_buttons_and_all_four_domains_preserved(
    gui: Any,
    tmp_path: Path,
) -> None:
    ctx = _make_ctx(tmp_path)
    panel = AudioBridgePanel(ctx)
    try:
        # Enable pump (tab 1) and valve (tab 3) individually; keep lighting & motor False
        panel._domain_tabs[1]._enable_chk.setChecked(True)
        panel._domain_tabs[3]._enable_chk.setChecked(True)
        gui.processEvents()

        reloaded = AudioBridgeViewModel(session=ctx.session)
        assert tuple(BRIDGE_DOMAINS) == ("lighting", "pump", "motor", "valve")
        assert reloaded.is_domain_enabled("lighting") is False
        assert reloaded.is_domain_enabled("pump") is True
        assert reloaded.is_domain_enabled("motor") is False
        assert reloaded.is_domain_enabled("valve") is True

        # Also toggle motor True and pump False, reload again
        panel._domain_tabs[1]._enable_chk.setChecked(False)
        panel._domain_tabs[2]._enable_chk.setChecked(True)
        gui.processEvents()
        reloaded2 = AudioBridgeViewModel(session=ctx.session)
        assert reloaded2.is_domain_enabled("lighting") is False
        assert reloaded2.is_domain_enabled("pump") is False
        assert reloaded2.is_domain_enabled("motor") is True
        assert reloaded2.is_domain_enabled("valve") is True

        # Per-mapping delete button for band route
        pump_tab = panel._domain_tabs[1]
        pump_tab._add_band()
        assert pump_tab._band_list.count() == 1
        assert len(panel.view_model.list_band_routes("pump")) == 1
        band_row_w = pump_tab._band_list.itemWidget(pump_tab._band_list.item(0))
        assert band_row_w is not None
        band_del_btn = band_row_w.findChild(QPushButton)
        assert band_del_btn is not None
        band_del_btn.click()
        gui.processEvents()
        assert pump_tab._band_list.count() == 0
        assert len(panel.view_model.list_band_routes("pump")) == 0

        # Per-mapping delete button for onset trigger
        motor_tab = panel._domain_tabs[2]
        motor_tab._add_onset()
        assert motor_tab._onset_list.count() == 1
        onset_row_w = motor_tab._onset_list.itemWidget(motor_tab._onset_list.item(0))
        assert onset_row_w is not None
        onset_del_btn = onset_row_w.findChild(QPushButton)
        assert onset_del_btn is not None
        onset_del_btn.click()
        gui.processEvents()
        assert motor_tab._onset_list.count() == 0
        assert len(panel.view_model.list_onset_triggers("motor")) == 0

        # Per-mapping delete button for modulation rule
        panel._add_mod_rule()
        assert panel._mod_list.count() == 1
        mod_row_w = panel._mod_list.itemWidget(panel._mod_list.item(0))
        assert mod_row_w is not None
        mod_del_btn = mod_row_w.findChild(QPushButton)
        assert mod_del_btn is not None
        mod_del_btn.click()
        gui.processEvents()
        assert panel._mod_list.count() == 0
        assert len(panel.view_model.list_modulation_rules()) == 0
    finally:
        panel.close()
        ctx.close()


# =============================================================================
# BUG-UI-15 (4): Matrix media sampling (image/screen_capture/video) & SlideEditor
# =============================================================================


@pytest.mark.gui
def test_bug_ui_15_4_matrix_media_input_sampling_and_slide_editor_refresh_repaint(
    gui: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _make_ctx(tmp_path)
    ctx.session.replace_document(_make_matrix_doc(), label="init_matrix", record_undo=False)
    panel = MatrixSlideshowPanel(ctx)
    try:
        # 1. Image media input -> sample_media_buffer
        img = QImage(4, 4, QImage.Format.Format_RGB888)
        for y in range(4):
            col = QColor(0, 0, 0) if y < 2 else QColor(255, 255, 255)
            for x in range(4):
                img.setPixelColor(x, y, col)
        img_path = tmp_path / "split_grad.png"
        assert img.save(str(img_path))

        lvls_img = panel.pixel_params.set_media_source("image", str(img_path))
        assert panel.vm.source_mode == "media"
        assert len(lvls_img) == 4
        assert min(lvls_img) < 0.1
        assert max(lvls_img) > 0.9

        # 2. Screen capture input (real screen if present + safe headless fallback)
        idx_sc = panel.pixel_params._media_kind.findData("screen_capture")
        panel.pixel_params._media_kind.setCurrentIndex(idx_sc)
        gui.processEvents()
        assert panel.vm.source_mode == "media"
        assert len(panel.vm.current_levels) == 4

        monkeypatch.setattr(QGuiApplication, "primaryScreen", staticmethod(lambda: None))
        panel.pixel_params._sample_btn.click()
        gui.processEvents()
        assert len(panel.vm.current_levels) == 4
        assert all(0.0 <= v <= 1.0 for v in panel.vm.current_levels)

        # 3. Video media input via PyAV
        vid_path = tmp_path / "bright.mp4"
        _write_test_video(vid_path)
        lvls_vid = panel.pixel_params.set_media_source("video", str(vid_path))
        assert panel.vm.source_mode == "media"
        assert len(lvls_vid) == 4
        assert all(v > 0.7 for v in lvls_vid)

        # 4. SlideEditor._on_slide_selected refreshes timing spinboxes (with QSignalBlocker) & repaints preview
        panel.tabs.setCurrentIndex(0)
        panel.vm.generate_slides_from_preset(panel.vm.list_slide_presets()[0], step_count=4)
        panel.vm.update_slide_timing(1, hold_s=2.5, transition_s=1.25, transition_mode="wipe_lr")
        panel.vm.update_slide_timing(2, hold_s=4.0, transition_s=0.75, transition_mode="wipe_rl")

        notified = 0

        def _on_notify() -> None:
            nonlocal notified
            notified += 1

        unsub_dbg = panel.vm.add_listener(_on_notify)
        try:
            panel.slide_editor._playlist.setCurrentRow(1)
            gui.processEvents()
            assert panel.vm.active_slide_index == 1
            assert panel.slide_editor._hold_spin.value() == pytest.approx(2.5)
            assert panel.slide_editor._trans_spin.value() == pytest.approx(1.25)
            assert panel.slide_editor._trans_mode.currentData() == "wipe_lr"
            assert notified >= 1
            assert panel.vm.current_levels == pytest.approx(list(panel.vm.slides[1].levels[:4]))

            # Switching to slide 2 must not overwrite slide 1's timing via spinbox signals
            panel.slide_editor._playlist.setCurrentRow(2)
            gui.processEvents()
            assert panel.slide_editor._hold_spin.value() == pytest.approx(4.0)
            assert panel.slide_editor._trans_spin.value() == pytest.approx(0.75)
            assert panel.vm.slides[1].hold_s == pytest.approx(2.5)
            assert panel.vm.slides[1].transition_s == pytest.approx(1.25)
        finally:
            unsub_dbg()
    finally:
        panel.close()
        ctx.close()


# =============================================================================
# BUG-UI-17: TrackLinkerPanel QFormLayout row leak & group name persistence
# =============================================================================


@pytest.mark.gui
def test_bug_ui_17_track_linker_no_form_row_leak_and_group_edit_persists(
    gui: Any,
    tmp_path: Path,
) -> None:
    ctx = _make_ctx(tmp_path)
    panel = LinkerPanel(ctx)
    tl = panel.track_linker
    try:
        r0 = tl._vm.add_link_rule("vario_pump_linear", group_label="水池A")
        r1 = tl._vm.add_link_rule("motor_color_whiten", group_label="灯光B")
        tl.refresh(select_rule_id=r0.id)
        gui.processEvents()

        expected_rows_0 = len(LINK_PRESET_BY_ID["vario_pump_linear"].params_def)
        expected_rows_1 = len(LINK_PRESET_BY_ID["motor_color_whiten"].params_def)
        assert expected_rows_0 >= 2
        assert expected_rows_1 >= 2
        assert tl._params_layout.rowCount() == expected_rows_0

        # Repeatedly switch selections; rowCount must never leak and spinbox internal QLineEdits stay intact
        for _ in range(5):
            tl._rule_list.setCurrentRow(1)
            gui.processEvents()
            assert tl._params_layout.rowCount() == expected_rows_1
            for spin in tl._param_widgets.values():
                inner = spin.findChild(QLineEdit)
                assert inner is not None
                assert shiboken6.isValid(inner)

            tl._rule_list.setCurrentRow(0)
            gui.processEvents()
            assert tl._params_layout.rowCount() == expected_rows_0
            for spin in tl._param_widgets.values():
                inner = spin.findChild(QLineEdit)
                assert inner is not None
                assert shiboken6.isValid(inner)

        # Edit group name on rule 0 via editingFinished -> persists to document
        tl._group_edit.setText("主舞台喷泉组")
        tl._group_edit.editingFinished.emit()
        gui.processEvents()

        reloaded_vm = LinkerViewModel(session=ctx.session)
        rules_after_0 = {r.id: r for r in reloaded_vm.list_link_rules()}
        assert rules_after_0[r0.id].group_label == "主舞台喷泉组"
        assert rules_after_0[r1.id].group_label == "灯光B"

        # Real keyboard edit + Return on rule 1 -> persists cleanly too
        panel.show()
        tl._rule_list.setCurrentRow(1)
        gui.processEvents()
        tl._group_edit.setFocus()
        tl._group_edit.selectAll()
        QTest.keyClicks(tl._group_edit, "LaserArray")
        QTest.keyClick(tl._group_edit, Qt.Key.Key_Return)
        gui.processEvents()

        rules_after_1 = {r.id: r for r in reloaded_vm.list_link_rules()}
        assert rules_after_1[r1.id].group_label == "LaserArray"
        assert rules_after_1[r0.id].group_label == "主舞台喷泉组"
    finally:
        panel.close()
        ctx.close()
