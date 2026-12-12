"""Round 3B UI Regressions for NetworkPanel (BUG-UI-13) and AI Panel / MicroSculpt (BUG-UI-14).

Runs on real `create_application_context()` with visible Windows platform (`QT_QPA_PLATFORM=windows`).
Covers all 7 verified sub-defects deterministically and offline.
"""

from __future__ import annotations

import socket
import struct
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import msgspec
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from wubaiji.application.commands import SetProjectMetadataCommand, get_document_tracks
from wubaiji.application.context import create_application_context
from wubaiji.domain.ai import AIModeRequest, AIPlanProposal, AIPlanStep
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxMixRequest
from wubaiji.domain.effects import ClipPostProgram
from wubaiji.domain.enums import DmxLayerId, MixMode, PolicyOutcome, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import Clip, ClipFadeConfig, ClipMetadata, ClipTiming, Track
from wubaiji.infrastructure.ai.providers import OpenAICompatibleProvider
from wubaiji.ports.fakes import FakeAIProvider, FakeClock, FakeDmxTransport, FakeRender3DHost
from wubaiji.ports.registries import IAIProvider
from wubaiji.ui.panels.ai.assistant_panel import AIAssistantPanel
from wubaiji.ui.panels.ai.micro_sculpt_popup import MicroSculptPopup
from wubaiji.ui.panels.ai.viewmodel import AIViewModel
from wubaiji.ui.panels.network._artpoll import (
    ARTNET_HEADER,
    ARTNET_OPCODE_POLL_REPLY,
    ArtPollNodeInfo,
    encode_artpoll_packet,
)
from wubaiji.ui.panels.network.network_panel import NetworkPanel


def _make_ctx(tmp_path: Path, *, clock: FakeClock | None = None) -> Any:
    return create_application_context(
        load_builtins=True,
        use_native_adapters=False,
        clock=clock,
        render_host=FakeRender3DHost(),
        dmx_transport=FakeDmxTransport(),
        settings_path=tmp_path / "settings.json",
    )


def _build_artpoll_reply(
    *,
    ip: str = "127.0.0.1",
    short_name: str = "Node-Alpha",
    long_name: str = "Wubaiji Stage Node Alpha",
    universes_0based: Sequence[int] = (0, 1),
    fw_hi: int = 4,
    fw_lo: int = 12,
) -> bytes:
    """Build a spec-compliant 239-byte Art-Net 4 OpPollReply (`0x2100`) datagram."""
    buf = bytearray(239)
    buf[0:8] = ARTNET_HEADER
    struct.pack_into("<H", buf, 8, ARTNET_OPCODE_POLL_REPLY)
    buf[10:14] = bytes(int(o) for o in ip.split("."))
    struct.pack_into("<H", buf, 14, 6454)
    buf[16] = fw_hi
    buf[17] = fw_lo
    buf[18] = 0  # NetSwitch
    buf[19] = 0  # SubSwitch
    sn = short_name.encode("utf-8")[:17]
    buf[26 : 26 + len(sn)] = sn
    ln = long_name.encode("utf-8")[:63]
    buf[44 : 44 + len(ln)] = ln
    count = min(4, len(universes_0based))
    struct.pack_into(">H", buf, 172, count)
    for i in range(count):
        buf[174 + i] = 0x80  # Art-Net -> DMX output port
        buf[190 + i] = universes_0based[i] & 0x0F
    return bytes(buf)


def _wait_until(gui: Any, predicate: Callable[[], bool], *, timeout_ms: int = 2500) -> bool:
    steps = max(1, timeout_ms // 20)
    for _ in range(steps):
        gui.processEvents()
        if predicate():
            return True
        QTest.qWait(20)
    gui.processEvents()
    return predicate()


def _seed_show_document(ctx: Any) -> None:
    prof = FixtureProfile(id="p_jet", name="Jet4", channel_count=4, channels=("dimmer", "R", "G", "B"))
    fx1 = FixtureInstance(id="fx_1", def_id="p_jet", name="Jet-1", universe=1, start_channel=1)
    fx2 = FixtureInstance(id="fx_2", def_id="p_jet", name="Jet-2", universe=1, start_channel=5)
    clip1 = Clip(
        id="clip_1",
        track_id="trk_1",
        timing=ClipTiming(start_time=2.0, duration=4.0),
        fade=ClipFadeConfig(fade_in=0.1, fade_out=0.1),
        metadata=ClipMetadata(label="Main Fountain"),
    )
    trk1 = Track(id="trk_1", name="Track 1", kind=TrackKind.DMX, clips=(clip1,))
    ctx.session.replace_document(
        msgspec.structs.replace(
            ctx.session.document,
            fixture_profiles=(prof,),
            fixtures=(fx1, fx2),
            tracks=(trk1,),
        ),
        label="seed show",
        record_undo=False,
    )
    ctx.undo.clear()
    ctx.undo.capture(ctx.session.document, label="Initial")


class _RecordingAIMode:
    """Deterministic `IAIModePlugin` recording requests and worker threads."""

    def __init__(
        self,
        mode_id: str,
        *,
        proposal_factory: Callable[[AIModeRequest], AIPlanProposal],
    ) -> None:
        self._mode_id = mode_id
        self._proposal_factory = proposal_factory
        self.requests: list[AIModeRequest] = []
        self.threads: list[threading.Thread] = []

    @property
    def mode_id(self) -> str:
        return self._mode_id

    @property
    def display_name(self) -> str:
        return self._mode_id

    @property
    def requires_grammar(self) -> bool:
        return False

    def plan(
        self,
        request: AIModeRequest,
        project: ProjectDocument,
        provider: IAIProvider,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal:
        _ = (project, provider, is_cancelled)
        self.requests.append(request)
        self.threads.append(threading.current_thread())
        return self._proposal_factory(request)


# =============================================================================
# BUG-UI-13: NetworkPanel ArtPoll UDP, SNTC/MVR Persistence & Live Pacing HUD
# =============================================================================


@pytest.mark.gui
def test_bug_ui_13_artpoll_real_udp_discovery_and_nonblocking_qthreadpool(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    received_packets: list[bytes] = []
    responder_ready = threading.Event()
    responder_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    responder_sock.bind(("127.0.0.1", 0))
    responder_port = responder_sock.getsockname()[1]
    responder_sock.settimeout(2.0)

    def _responder() -> None:
        responder_ready.set()
        try:
            data, addr = responder_sock.recvfrom(1024)
            received_packets.append(data)
            if data == encode_artpoll_packet():
                reply = _build_artpoll_reply(
                    ip="127.0.0.1",
                    short_name="Node-Alpha",
                    long_name="Wubaiji Stage Node Alpha",
                    universes_0based=(0, 1),
                )
                responder_sock.sendto(reply, addr)
        except OSError:
            return
        finally:
            responder_sock.close()

    worker = threading.Thread(target=_responder, daemon=True)
    worker.start()
    assert responder_ready.wait(timeout=1.0)

    panel = NetworkPanel(ctx, artpoll_port=responder_port, artpoll_timeout_s=0.25)
    try:
        panel.show()
        gui.processEvents()

        # 1. Real UDP ArtPoll probe over loopback discovers real responder node (not mock Wubaiji-Local)
        panel._poll_btn.click()
        assert _wait_until(gui, lambda: panel._node_table.rowCount() == 1 and panel._poll_btn.isEnabled())
        assert received_packets == [encode_artpoll_packet()]
        assert len(panel.view_model.artpoll_nodes) == 1
        node = panel.view_model.artpoll_nodes[0]
        assert node.short_name == "Node-Alpha"
        assert node.long_name == "Wubaiji Stage Node Alpha"
        assert node.universes == (1, 2)
        item_short = panel._node_table.item(0, 1)
        assert item_short is not None
        assert item_short.text() == "Node-Alpha"
        assert item_short.text() != "Wubaiji-Local"
    finally:
        worker.join(timeout=2.0)
        panel.close()
        panel.deleteLater()
        gui.processEvents()

    # 2. Injectable discoverer verifies off-GUI-thread execution & empty result (zero fake rows)
    discovery_threads: list[threading.Thread] = []

    def _empty_discoverer(**_kwargs: Any) -> tuple[ArtPollNodeInfo, ...]:
        discovery_threads.append(threading.current_thread())
        return ()

    panel2 = NetworkPanel(ctx, artpoll_discoverer=_empty_discoverer)
    try:
        panel2.show()
        gui.processEvents()
        panel2._poll_btn.click()
        assert _wait_until(gui, lambda: len(discovery_threads) == 1 and panel2._poll_btn.isEnabled())
        assert discovery_threads[0] is not threading.main_thread()
        assert panel2._node_table.rowCount() == 0
        assert panel2.view_model.artpoll_nodes == ()
    finally:
        panel2.close()
        panel2.deleteLater()
        ctx.close()
        gui.processEvents()


@pytest.mark.gui
def test_bug_ui_13_sntc_and_mvr_xchange_wired_and_persisted(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    panel = NetworkPanel(ctx)
    try:
        panel.show()
        gui.processEvents()

        # Enable SNTC 8405 with custom FPS -> updates ctx.playback & persists to doc + settings
        panel._sntc_ip.setText("127.0.0.1")
        panel._sntc_fps.setValue(60)
        panel._sntc_chk.setChecked(True)
        gui.processEvents()

        assert ctx.playback.sntc_enabled is True
        ctx.playback.play(start_time_s=1.0)
        pkt = ctx.playback.last_sntc_packet
        assert pkt is not None
        assert len(pkt) == 16
        assert pkt[:4] == b"SNTC"
        assert pkt[4] == 60
        ctx.playback.stop()

        sntc_doc = ctx.session.document.unknown_fields.get("sntc_preview_clock")
        assert isinstance(sntc_doc, dict)
        assert sntc_doc["enabled"] is True
        assert sntc_doc["fps"] == 60
        assert ctx.session.document.metadata.timecode_fps == pytest.approx(60.0)
        assert ctx.settings.get("network_sntc")["enabled"] is True

        # Enable MVR-xchange with custom station name -> joins runtime hub & persists
        panel._mvr_station_edit.setText("Stage-North")
        panel._mvr_chk.setChecked(True)
        gui.processEvents()

        assert panel.view_model.mvr_xchange_enabled is True
        assert panel.view_model.mvr_station_name == "Stage-North"
        assert any(s.station_name == "Stage-North" for s in panel.view_model.mvr_hub.discover_stations())
        assert any(p.station_name == "Stage-North" for p in panel.view_model.mvr_peers)
        mvr_doc = ctx.session.document.unknown_fields.get("mvr_xchange")
        assert isinstance(mvr_doc, dict)
        assert mvr_doc["enabled"] is True
        assert mvr_doc["station_name"] == "Stage-North"
        assert ctx.settings.get("network_mvr_xchange")["station_name"] == "Stage-North"
    finally:
        panel.close()
        panel.deleteLater()
        gui.processEvents()

    # Re-open fresh NetworkPanel -> persisted SNTC & MVR settings hydrate automatically
    panel2 = NetworkPanel(ctx)
    try:
        panel2.show()
        gui.processEvents()
        assert panel2._sntc_chk.isChecked() is True
        assert panel2._sntc_fps.value() == 60
        assert panel2._mvr_chk.isChecked() is True
        assert panel2._mvr_station_edit.text() == "Stage-North"

        # Unchecking SNTC disables runtime playback SNTC output cleanly
        panel2._sntc_chk.setChecked(False)
        gui.processEvents()
        assert ctx.playback.sntc_enabled is False
    finally:
        panel2.close()
        panel2.deleteLater()
        ctx.close()
        gui.processEvents()


@pytest.mark.gui
def test_bug_ui_13_pacing_hud_visible_only_timer_and_live_hz(gui: Any, tmp_path: Path) -> None:
    clock = FakeClock(initial_monotonic_s=10.0)
    ctx = _make_ctx(tmp_path, clock=clock)
    panel = NetworkPanel(ctx, pacing_interval_ms=30)
    try:
        timers = panel.findChildren(QTimer)
        assert timers
        # Before show(): visible-only timer MUST NOT run
        assert not any(t.isActive() for t in timers)

        panel.show()
        gui.processEvents()
        assert any(t.isActive() for t in timers)

        # Flush 20 DMX frames over 0.5s simulated time -> 40.0 Hz live output pacing
        chans = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        mask[0] = 1
        for i in range(20):
            chans[0] = (i * 11 + 10) % 256
            ctx.mixer.submit_layer(
                DmxMixRequest(
                    layer=DmxLayerId.PROGRAMMER,
                    universe=1,
                    channels=bytes(chans),
                    active_mask=bytes(mask),
                    mix_mode=MixMode.DIRECT,
                    source_id="pacing_test",
                )
            )
            ctx.mixer.flush_to_hardware((1,))
        clock.advance(0.5)

        assert _wait_until(gui, lambda: panel.view_model.pacing_stats.actual_hz > 0.0)
        stats = panel.view_model.pacing_stats
        assert stats.actual_hz == pytest.approx(40.0, rel=0.05)
        assert stats.packets_sent >= 20
        assert "40.0/40 Hz" in panel._pacing_lbl.text()

        # hideEvent pauses timer; showEvent resumes; closeEvent stops cleanly
        panel.hide()
        gui.processEvents()
        assert not any(t.isActive() for t in timers)

        panel.show()
        gui.processEvents()
        assert any(t.isActive() for t in timers)

        panel.close()
        gui.processEvents()
        assert not any(t.isActive() for t in timers)
    finally:
        panel.deleteLater()
        ctx.close()
        gui.processEvents()


# =============================================================================
# BUG-UI-14: MicroSculpt Async/Commit, Selection Context, Safe Rollback & Custom Endpoint
# =============================================================================


@pytest.mark.gui
def test_bug_ui_14_micro_sculpt_debounce_worker_stale_guard_and_real_commit(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    _seed_show_document(ctx)
    ctx.ai_registry.register_provider(FakeAIProvider(provider_id="local_qwen4"))

    def _make_proposal(req: AIModeRequest) -> AIPlanProposal:
        return AIPlanProposal(
            proposal_id=f"prop_{req.request_id}",
            request_id=req.request_id,
            mode_id=req.mode_id,
            summary=f"微雕: {req.prompt}",
            post_program=ClipPostProgram(name="sculpt_smooth", outputs={"dimmer": "dimmer * 0.8"}),
            steps=(
                AIPlanStep(
                    step_id="st_1",
                    action="clip_post_refine",
                    target_id=req.target_clip_id,
                    arguments={
                        "shift_ms": 500,
                        "fade_in_ms": 400,
                        "fade_out_ms": 500,
                        "edits": [{"c": "dimmer", "set": 180}],
                    },
                ),
            ),
        )

    mode = _RecordingAIMode("clip_post_refine", proposal_factory=_make_proposal)
    ctx.ai_registry.register_mode(mode)

    vm = AIViewModel(
        ai_registry=ctx.ai_registry,
        ai_service=ctx.ai,
        session=ctx.session,
        undo=ctx.undo,
        settings=ctx.settings,
        selection=ctx.selection,
        mixer=ctx.mixer,
    )
    vm.select_provider("local_qwen4")
    popup = MicroSculptPopup(vm, debounce_ms=60)
    try:
        undo_before = len(ctx.undo.history())
        popup.open_for_selection(["fx_1"], clip_id="clip_1")
        gui.processEvents()

        # Rapid keystrokes must NOT run synchronous blocking AI calls on GUI thread
        for partial in ("压", "压低", "压低峰", "压低峰值并平滑 0.4s"):
            popup._input.setText(partial)
        assert len(mode.requests) == 0

        # After debounce, exactly ONE call executes on a QThreadPool worker thread
        assert _wait_until(gui, lambda: len(mode.requests) == 1 and vm.sculpt_session.preview_document is not None)
        assert mode.requests[0].prompt == "压低峰值并平滑 0.4s"
        assert mode.threads[0] is not threading.main_thread()

        # Preview applied sculpted clip & channel diff non-destructively (ZERO Undo entries yet)
        assert len(ctx.undo.history()) == undo_before
        preview_clip = get_document_tracks(ctx.session.document)[0].clips[0]
        assert preview_clip.start_time == pytest.approx(2.5)
        assert preview_clip.fade.fade_in == pytest.approx(0.4)
        assert preview_clip.fade.fade_out == pytest.approx(0.5)
        assert ctx.session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 180

        # Request-generation guard: stale reply with older generation MUST be ignored
        stale_gen = popup.request_generation - 1
        stale_prop = AIPlanProposal(
            proposal_id="stale",
            request_id="stale",
            mode_id="clip_post_refine",
            summary="STALE",
            steps=(
                AIPlanStep(
                    step_id="st_stale",
                    action="clip_post_refine",
                    target_id="clip_1",
                    arguments={"fade_in_ms": 999, "edits": [{"c": "dimmer", "set": 12}]},
                ),
            ),
        )
        popup._on_preview_ready(stale_gen, "stale", stale_prop)
        assert get_document_tracks(ctx.session.document)[0].clips[0].fade.fade_in == pytest.approx(0.4)
        assert ctx.session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 180

        # Esc cancels and restores exact baseline with ZERO Undo pollution
        popup.cancel_and_close()
        gui.processEvents()
        reverted_clip = get_document_tracks(ctx.session.document)[0].clips[0]
        assert reverted_clip.start_time == pytest.approx(2.0)
        assert reverted_clip.fade.fade_in == pytest.approx(0.1)
        assert "sculpted_cells" not in ctx.session.document.substores.programmer_state.extra
        assert len(ctx.undo.history()) == undo_before

        # Re-open, preview, and Enter commit -> atomic Undo checkpoint & real document mutation
        popup.open_for_selection(["fx_1"], clip_id="clip_1")
        popup._input.setText("最终微雕 0.4s")
        assert _wait_until(gui, lambda: len(mode.requests) == 2 and vm.sculpt_session.preview_document is not None)
        popup.commit_and_close()
        gui.processEvents()

        committed_clip = get_document_tracks(ctx.session.document)[0].clips[0]
        assert committed_clip.start_time == pytest.approx(2.5)
        assert committed_clip.fade.fade_in == pytest.approx(0.4)
        assert any(p.name == "sculpt_smooth" for p in committed_clip.post.post_process_programs)
        assert ctx.session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 180
        assert len(ctx.undo.history()) == undo_before + 1

        # Undo restores exact pre-sculpt clip & programmer state
        assert ctx.commands.undo() is not None
        undone_clip = get_document_tracks(ctx.session.document)[0].clips[0]
        assert undone_clip.start_time == pytest.approx(2.0)
        assert undone_clip.fade.fade_in == pytest.approx(0.1)
        assert "sculpted_cells" not in ctx.session.document.substores.programmer_state.extra
    finally:
        popup.close()
        popup.deleteLater()
        vm.dispose()
        ctx.close()
        gui.processEvents()


@pytest.mark.gui
def test_bug_ui_14_assistant_panel_selection_context_and_starter_chips(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    _seed_show_document(ctx)
    ctx.ai_registry.register_provider(FakeAIProvider(provider_id="local_qwen4"))

    layout_mode = _RecordingAIMode(
        "layout_refine",
        proposal_factory=lambda req: AIPlanProposal(
            proposal_id="p_layout",
            request_id=req.request_id,
            mode_id=req.mode_id,
            summary="已核对选中设备",
            steps=(AIPlanStep(step_id="s1", action="get_fixtures", arguments={}),),
        ),
    )
    refine_mode = _RecordingAIMode(
        "clip_post_refine",
        proposal_factory=lambda req: AIPlanProposal(
            proposal_id="p_ref",
            request_id=req.request_id,
            mode_id=req.mode_id,
            summary="已平滑淡入淡出",
            steps=(
                AIPlanStep(
                    step_id="s2",
                    action="clip_post_refine",
                    target_id=req.target_clip_id,
                    arguments={"fade_in_ms": 400, "fade_out_ms": 400},
                ),
            ),
        ),
    )
    ctx.ai_registry.register_mode(layout_mode)
    ctx.ai_registry.register_mode(refine_mode)

    ctx.selection.set_fixtures(("fx_1", "fx_2"))
    ctx.selection.set_tracks(("trk_1",))
    ctx.selection.set_clips(("clip_1",))

    panel = AIAssistantPanel(ctx)
    try:
        panel.view_model.select_provider("local_qwen4")
        panel.show()
        gui.processEvents()

        # Click selection starter chip ("核对选中设备")
        check_chip = next((b for b in panel.findChildren(QPushButton) if b.text() == "核对选中设备"), None)
        assert check_chip is not None
        check_chip.click()
        gui.processEvents()

        assert len(layout_mode.requests) == 1
        req1 = layout_mode.requests[0]
        assert req1.target_fixture_ids == ("fx_1", "fx_2")
        assert req1.target_clip_id == "clip_1"
        assert req1.target_track_id == "trk_1"
        assert req1.context["selected_fixture_ids"] == ["fx_1", "fx_2"]
        assert req1.context["selected_clip_ids"] == ["clip_1"]
        assert req1.context["selected_track_ids"] == ["trk_1"]

        # Click clip starter chip ("优化淡入淡出") -> also passes live selection & mutates clip
        fade_chip = next((b for b in panel.findChildren(QPushButton) if b.text() == "优化淡入淡出"), None)
        assert fade_chip is not None
        fade_chip.click()
        gui.processEvents()

        assert len(refine_mode.requests) == 1
        req2 = refine_mode.requests[0]
        assert req2.target_fixture_ids == ("fx_1", "fx_2")
        assert req2.target_clip_id == "clip_1"
        assert req2.target_track_id == "trk_1"
        assert get_document_tracks(ctx.session.document)[0].clips[0].fade.fade_in == pytest.approx(0.4)
    finally:
        panel.close()
        panel.deleteLater()
        ctx.close()
        gui.processEvents()


@pytest.mark.gui
def test_bug_ui_14_safe_audit_rollback_never_undoes_unrelated_user_edits(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    _seed_show_document(ctx)
    ctx.ai_registry.register_provider(FakeAIProvider(provider_id="local_qwen4"))

    readonly_mode = _RecordingAIMode(
        "layout_refine",
        proposal_factory=lambda req: AIPlanProposal(
            proposal_id="p_ro",
            request_id=req.request_id,
            mode_id=req.mode_id,
            summary="只读检查",
            steps=(AIPlanStep(step_id="s_ro", action="get_fixtures", arguments={}),),
        ),
    )
    mutate_mode = _RecordingAIMode(
        "clip_post_refine",
        proposal_factory=lambda req: AIPlanProposal(
            proposal_id=f"p_mut_{req.request_id}",
            request_id=req.request_id,
            mode_id=req.mode_id,
            summary="调整淡入",
            steps=(
                AIPlanStep(
                    step_id="s_mut",
                    action="clip_post_refine",
                    target_id="clip_1",
                    arguments={"fade_in_ms": 600},
                ),
            ),
        ),
    )
    ctx.ai_registry.register_mode(readonly_mode)
    ctx.ai_registry.register_mode(mutate_mode)

    panel = AIAssistantPanel(ctx)
    try:
        vm = panel.view_model
        vm.select_provider("local_qwen4")

        # User makes an unrelated edit A
        ctx.commands.execute(SetProjectMetadataCommand(metadata=ProjectMetadata(name="User Show A")))
        assert ctx.session.document.metadata.name == "User Show A"
        assert ctx.undo.can_undo() is True

        # 1. Read-only & denied AI entries did NOT mutate doc -> rollback MUST return False & preserve User Show A
        ro_msg = vm.submit_prompt("检查设备", mode_id="layout_refine")
        ro_audit = ro_msg.tool_audits[0]
        assert ro_audit.mutated_document is False
        assert ro_audit.committed_rev is None
        assert vm.rollback_audit_entry(ro_audit.entry_id) is False
        assert ctx.session.document.metadata.name == "User Show A"

        deny_msg = vm.submit_prompt("全曲自动编舞", mode_id="full_song_auto_choreography")
        deny_audit = deny_msg.tool_audits[0]
        assert deny_audit.decision.outcome == PolicyOutcome.DENY
        assert deny_audit.mutated_document is False
        assert vm.rollback_audit_entry(deny_audit.entry_id) is False
        assert ctx.session.document.metadata.name == "User Show A"

        # 2. Mutating AI entry followed by an unrelated user edit B -> rollback MUST NOT undo edit B
        mut_msg_1 = vm.submit_prompt("淡入 0.6s", mode_id="clip_post_refine", target_clip_id="clip_1")
        mut_audit_1 = mut_msg_1.tool_audits[0]
        assert mut_audit_1.mutated_document is True
        assert mut_audit_1.committed_rev == ctx.session.document.revision

        ctx.commands.execute(SetProjectMetadataCommand(metadata=ProjectMetadata(name="User Show B")))
        assert ctx.session.document.metadata.name == "User Show B"
        assert vm.rollback_audit_entry(mut_audit_1.entry_id) is False
        assert ctx.session.document.metadata.name == "User Show B"

        # 3. Mutating AI entry that IS the latest undoable commit -> rollback succeeds ONCE cleanly
        ctx.session.replace_document(
            msgspec.structs.replace(
                ctx.session.document,
                tracks=(
                    msgspec.structs.replace(
                        get_document_tracks(ctx.session.document)[0],
                        clips=(
                            msgspec.structs.replace(
                                get_document_tracks(ctx.session.document)[0].clips[0],
                                fade=ClipFadeConfig(fade_in=0.2, fade_out=0.2),
                            ),
                        ),
                    ),
                ),
            ),
            label="prep fade",
            record_undo=True,
        )
        mut_msg_2 = vm.submit_prompt("再次淡入 0.6s", mode_id="clip_post_refine", target_clip_id="clip_1")
        mut_audit_2 = mut_msg_2.tool_audits[0]
        assert mut_audit_2.mutated_document is True
        assert get_document_tracks(ctx.session.document)[0].clips[0].fade.fade_in == pytest.approx(0.6)

        assert vm.rollback_audit_entry(mut_audit_2.entry_id) is True
        assert get_document_tracks(ctx.session.document)[0].clips[0].fade.fade_in == pytest.approx(0.2)
        assert ctx.session.document.metadata.name == "User Show B"
        # Calling rollback a second time must be a safe no-op
        assert vm.rollback_audit_entry(mut_audit_2.entry_id) is False
        assert ctx.session.document.metadata.name == "User Show B"
    finally:
        panel.close()
        panel.deleteLater()
        ctx.close()
        gui.processEvents()


@pytest.mark.gui
def test_bug_ui_14_custom_endpoint_registers_real_provider_in_ai_registry(gui: Any, tmp_path: Path) -> None:
    ctx = _make_ctx(tmp_path)
    panel = AIAssistantPanel(ctx)
    try:
        panel.show()
        gui.processEvents()
        conn = panel._connection

        # 1. Configure remote HTTPS OpenAI-compatible endpoint with API key
        conn._endpoint_edit.setText("https://llm.example.com/v1")
        conn._model_edit.setText("qwen-custom-72b")
        conn._key_edit.setText("sk-test-token")
        apply_btn = next((b for b in conn.findChildren(QPushButton) if "应用自定义" in b.text()), None)
        assert apply_btn is not None
        apply_btn.click()
        gui.processEvents()

        registered = ctx.ai_registry.get_provider("custom_openai")
        assert isinstance(registered, OpenAICompatibleProvider)
        assert registered.config.base_url == "https://llm.example.com/v1"
        assert registered.config.default_model == "qwen-custom-72b"
        assert registered.config.api_key == "sk-test-token"
        assert registered.is_available() is True
        assert ctx.ai.resolve_provider(provider_id="custom_openai") is registered

        # 2. Configure local loopback endpoint with blank API key -> still available & registered
        conn._endpoint_edit.setText("http://127.0.0.1:11434/v1")
        conn._model_edit.setText("local-ollama")
        conn._key_edit.setText("")
        apply_btn.click()
        gui.processEvents()

        local_prov = ctx.ai_registry.get_provider("custom_openai")
        assert isinstance(local_prov, OpenAICompatibleProvider)
        assert local_prov.config.base_url == "http://127.0.0.1:11434/v1"
        assert local_prov.config.default_model == "local-ollama"
        assert local_prov.is_available() is True
        assert ctx.ai.resolve_provider(provider_id="custom_openai") is local_prov

        # 3. Invalid unencrypted non-LAN URL is rejected cleanly without crashing or replacing valid provider
        conn._endpoint_edit.setText("http://public.example.com/v1")
        apply_btn.click()
        gui.processEvents()
        assert "无效" in conn._bundle_status.text()
        assert ctx.ai_registry.get_provider("custom_openai") is local_prov
    finally:
        panel.close()
        panel.deleteLater()
        ctx.close()
        gui.processEvents()
