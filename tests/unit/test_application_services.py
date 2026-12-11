"""Tier-1 headless unit tests for L2 Application services & L3 event/native adapters.

STRICTLY ZERO Qt imports, ZERO QApplication, ZERO network sockets, ZERO real DLLs.
Verifies all services against `wubaiji.ports.fakes` and every #44 Golden Twin parity invariant.
"""

from __future__ import annotations

import hashlib
import struct
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import msgspec
import pytest

from wubaiji.application import (
    CLASSIC_WORKSPACES,
    MINIMAL_WORKSPACE,
    SNTC_STATE_JUMP,
    SNTC_STATE_PLAY,
    SNTC_STATE_STOP,
    TOPIC_AI_MICRO_SCULPT_COMMITTED,
    TOPIC_AI_MICRO_SCULPT_REVERTED,
    TOPIC_MIXER_LIVE_SOURCES_STOPPED,
    TOPIC_PLAYBACK_MARKER_REACHED,
    TOPIC_PLAYBACK_UI_SNAPSHOT,
    TOPIC_UI_MODE_CHANGED,
    AIRegistry,
    AIService,
    BakeService,
    CommandBus,
    CompositeCommand,
    DeleteClipCommand,
    DeleteTrackCommand,
    FormatCodecRegistry,
    InMemoryUndoService,
    LiveMixerService,
    OutputTransportRegistry,
    PlaybackService,
    PolicyGate,
    ProjectSession,
    PurePythonTimelineBackend,
    RecordEngine,
    SelectionStore,
    SetLoopRegionCommand,
    SetMarkersCommand,
    SetProjectMetadataCommand,
    UpsertClipCommand,
    UpsertFixtureCommand,
    UpsertTrackCommand,
    apply_grand_master_bytes,
    compress_wing_spans,
    create_application_context,
    encode_sntc_packet,
)
from wubaiji.application.commands import (
    find_clip_in_tracks,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.domain.ai import (
    AIModeRequest,
    AIPlanProposal,
    AIPlanStep,
    LocalModelManifest,
    McpToolInvocation,
    PolicyDecision,
)
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ChannelFilterRule,
    DmxFrame,
    DmxMixRequest,
    DmxUniverseFrame,
    NetworkConfig,
    OutputUniverseRoute,
    SafetyInterlockRule,
)
from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.enums import (
    DmxLayerId,
    DmxProtocol,
    HoldMode,
    InterlockState,
    PlaybackState,
    PolicyOutcome,
    RecordState,
    RenderBackendKind,
    TrackKind,
    UiMode,
    Visual3DMode,
)
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import (
    Clip,
    ClipFadeConfig,
    ClipMetadata,
    ClipTiming,
    LoopRegion,
    TimelineMarker,
    TimelineProgram,
    Track,
)
from wubaiji.infrastructure.event_bus import PsygnalEventBus
from wubaiji.infrastructure.native_adapters import (
    WB3D_FILE_IDENTIFIER,
    WB3D_SCHEMA_VERSION,
    CommandPayloadKind,
    Dx12Render3DHost,
    NativeDmxTransport,
    NativeMixerBackend,
    NativeTimelineBackend,
    NativeUndoService,
    QueryPayloadKind,
    QueryReplyPayloadKind,
    Wb3dWireCodec,
    WirePayloadKind,
    create_native_runtime_adapters,
)
from wubaiji.ports import (
    BakeRequest,
    CodecDescriptor,
    CodecExportResult,
    CodecImportResult,
    EffectEvalContext,
    FakeAIProvider,
    FakeAudioEngine,
    FakeClock,
    FakeDmxTransport,
    FakeEventBus,
    FakeRender3DHost,
    FakeSettingsStore,
    IAIProvider,
    IAIService,
    IBakeService,
    IDmxTransport,
    IEventBus,
    ILiveMixerService,
    IOutputSink,
    IPlaybackService,
    IProjectSession,
    IRender3DHost,
    IUndoService,
    OfflineRenderSpec,
    PanelDescriptor,
    SpatialPoseOverride,
    hookimpl,
)


def _dmx_bytes(values: Mapping[int, int]) -> bytes:
    """Build a 512-byte DMX buffer from `{0_based_idx: byte_val}`."""
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for idx, val in values.items():
        buf[idx] = val & 0xFF
    return bytes(buf)


def _dmx_mask(indices: Sequence[int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for idx in indices:
        buf[idx] = 1
    return bytes(buf)


class _JsonProjectCodec:
    """Pure Tier-1 headless codec for testing `ProjectSession` without disk format dependencies."""

    def __init__(self, codec_id: str = "test_dmxt", extensions: tuple[str, ...] = (".dmxt",)) -> None:
        self._descriptor = CodecDescriptor(
            codec_id=codec_id,
            display_name="Test Showfile",
            extensions=extensions,
            can_import=True,
            can_export=True,
        )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._descriptor

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        return filename.lower().endswith(self._descriptor.extensions) or header_bytes.startswith(b"{")

    def decode(self, source: bytes, *, options: Mapping[str, Any] | None = None) -> CodecImportResult:
        _ = options
        doc = msgspec.json.decode(source, type=ProjectDocument)
        return CodecImportResult(
            document=doc,
            imported_fixtures=len(doc.fixtures),
            imported_tracks=len(doc.tracks),
        )

    def encode(self, document: ProjectDocument, *, options: Mapping[str, Any] | None = None) -> CodecExportResult:
        _ = options
        raw = msgspec.json.encode(document)
        return CodecExportResult(
            payload=raw,
            byte_count=len(raw),
            sha256_hex=hashlib.sha256(raw).hexdigest(),
        )


class _StubAIMode:
    """Deterministic `IAIModePlugin` for Tier-1 testing."""

    def __init__(self, mode_id: str = "micro_sculpt", *, requires_grammar: bool = True) -> None:
        self._mode_id = mode_id
        self._requires_grammar = requires_grammar

    @property
    def mode_id(self) -> str:
        return self._mode_id

    @property
    def display_name(self) -> str:
        return "Micro Sculpt"

    @property
    def requires_grammar(self) -> bool:
        return self._requires_grammar

    def plan(
        self,
        request: AIModeRequest,
        project: ProjectDocument,
        provider: IAIProvider,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal:
        from wubaiji.ports import AICompletionRequest

        resp = provider.complete(
            AICompletionRequest(
                messages=({"role": "user", "content": request.prompt},),
                grammar="root ::= object" if self._requires_grammar else "",
            ),
            is_cancelled=is_cancelled,
        )
        return AIPlanProposal(
            proposal_id=f"prop_{request.request_id}",
            request_id=request.request_id,
            mode_id=self._mode_id,
            summary=f"Sculpted for {project.metadata.name}: {resp.content}",
            steps=(
                AIPlanStep(
                    step_id="step_1",
                    action="edit_clip",
                    target_id=request.target_clip_id,
                    summary="Adjust clip intensity",
                    arguments={"delta": 20},
                ),
            ),
        )


# =============================================================================
# 0. Strict Qt-Free Boundary
# =============================================================================


@pytest.mark.unit
def test_application_and_adapters_have_zero_qt_imports() -> None:
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, wubaiji.application, "
                "wubaiji.infrastructure.event_bus, "
                "wubaiji.infrastructure.native_adapters; "
                "assert 'PySide6' not in sys.modules; "
                "assert 'PyQt6' not in sys.modules; "
                "assert 'wubaiji.ui' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


# =============================================================================
# 1. PsygnalEventBus (L3 infrastructure/event_bus.py)
# =============================================================================


@pytest.mark.unit
def test_psygnal_event_bus_pubsub_pause_error_boundary_and_thread_safety() -> None:
    bus = PsygnalEventBus()
    assert isinstance(bus, IEventBus)

    received: list[Any] = []
    unsub = bus.subscribe("demo.topic", received.append)
    assert bus.subscriber_count("demo.topic") == 1
    assert bus.topics() == ("demo.topic",)

    bus.publish("demo.topic", {"k": 1})
    assert received == [{"k": 1}]

    with bus.paused("demo.topic"):
        bus.publish("demo.topic", {"k": 2})
    assert received == [{"k": 1}]

    with bus.paused():
        bus.publish("demo.topic", {"k": 3})
    assert received == [{"k": 1}]

    bus.publish("demo.topic", {"k": 4})
    assert received == [{"k": 1}, {"k": 4}]

    # Idempotent unsubscribe
    unsub()
    unsub()
    assert bus.subscriber_count("demo.topic") == 0
    assert bus.topics() == ()

    # Multi-thread concurrent publishing
    lock = threading.Lock()
    threaded_hits: list[int] = []

    def _collect(val: int) -> None:
        with lock:
            threaded_hits.append(val)

    bus.subscribe("mt.topic", _collect)
    threads = [
        threading.Thread(target=lambda base=t * 50: [bus.publish("mt.topic", base + i) for i in range(50)])
        for t in range(4)
    ]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(threaded_hits) == 200

    # Controlled non-propagating error callback
    captured_errors: list[tuple[str, str]] = []
    safe_bus = PsygnalEventBus(
        propagate_errors=False,
        on_error=lambda topic, exc: captured_errors.append((topic, str(exc))),
    )
    ok_hits: list[str] = []

    def _boom(_payload: Any) -> None:
        raise ValueError("boom")

    safe_bus.subscribe("err.topic", _boom)
    safe_bus.subscribe("err.topic", ok_hits.append)
    safe_bus.publish("err.topic", "hello")
    assert captured_errors == [("err.topic", "boom")]
    assert ok_hits == ["hello"]
    safe_bus.clear()
    assert safe_bus.topics() == ()


# =============================================================================
# 2. SelectionStore (Classic 5 Workspaces <-> Minimal Live Sync)
# =============================================================================


@pytest.mark.unit
def test_selection_store_preserves_order_and_live_sync_across_ui_modes() -> None:
    bus = FakeEventBus()
    store = SelectionStore(event_bus=bus)

    # Ordered deduplication preserves user pick sequence
    snap = store.set_fixtures(["fx_3", "fx_1", "fx_2", "fx_1"], source="topview")
    assert snap.fixture_ids == ("fx_3", "fx_1", "fx_2")
    assert snap.revision == 1

    store.toggle_fixture("fx_1")
    assert store.fixture_ids == ("fx_3", "fx_2")
    store.toggle_fixture("fx_4")
    assert store.fixture_ids == ("fx_3", "fx_2", "fx_4")

    store.set_tracks(["tr_1"])
    store.set_clips(["cl_1"])
    store.set_active_programme("prog_a")

    # Cycle all 5 Classic workspaces, switch to Minimal, then toggle back to Classic
    for ws in CLASSIC_WORKSPACES:
        store.set_workspace(ws)
        assert store.ui_mode == UiMode.CLASSIC
        assert store.active_workspace == ws

    store.set_workspace("oarsmen")
    store.toggle_ui_mode(source="shortcut")
    assert store.ui_mode == UiMode.MINIMAL
    assert store.active_workspace == MINIMAL_WORKSPACE
    # Selection survives Classic -> Minimal transition live
    assert store.fixture_ids == ("fx_3", "fx_2", "fx_4")
    assert store.track_ids == ("tr_1",)
    assert store.clip_ids == ("cl_1",)
    assert store.active_programme_id == "prog_a"

    # Toggle back restores remembered `oarsmen` Classic workspace
    store.toggle_ui_mode(source="shortcut")
    assert store.ui_mode == UiMode.CLASSIC
    assert store.active_workspace == "oarsmen"
    assert any(topic == TOPIC_UI_MODE_CHANGED for topic, _ in bus.published)

    # Prune against a document that removed fx_2 and cl_1
    doc = ProjectDocument(
        fixtures=(FixtureInstance(id="fx_3"), FixtureInstance(id="fx_4")),
        tracks=(Track(id="tr_1", clips=(Clip(id="cl_other"),)),),
        programs=(TimelineProgram(id="prog_b"),),
    )
    pruned = store.prune_to_document(doc)
    assert pruned.fixture_ids == ("fx_3", "fx_4")
    assert pruned.track_ids == ("tr_1",)
    assert pruned.clip_ids == ()
    assert pruned.active_programme_id == "prog_b"


# =============================================================================
# 3. CommandBus (Atomic Undo/Redo, Transaction Batching, Rollback)
# =============================================================================


@pytest.mark.unit
def test_command_bus_atomic_undo_redo_transaction_batch_and_rollback() -> None:
    clock = FakeClock(initial_monotonic_s=10.0)
    bus = FakeEventBus()
    undo = InMemoryUndoService(clock=clock)
    session = ProjectSession(undo_service=undo, event_bus=bus, clock=clock)
    cmd_bus = CommandBus(session, undo, event_bus=bus, clock=clock)

    assert not cmd_bus.can_undo()
    assert not cmd_bus.can_redo()

    # Single commands + patch_rev bump on fixture mutation
    cmd_bus.execute(UpsertTrackCommand(Track(id="tr_1", name="Main Jets")))
    assert len(session.document.tracks) == 1
    assert session.document.patch_rev == 0

    cmd_bus.execute(UpsertFixtureCommand(FixtureInstance(id="fx_1", universe=1, start_channel=1)))
    assert len(session.document.fixtures) == 1
    assert session.document.patch_rev == 1

    # Transaction batching: 10 fader/drag edits collapse into ONE single Undo snapshot!
    history_before = len(cmd_bus.history())
    with cmd_bus.transaction("Drag clip smoothly"):
        for step in range(10):
            cmd_bus.execute(
                UpsertClipCommand(
                    "tr_1",
                    Clip(id="cl_1", timing=ClipTiming(start_time=float(step), duration=2.0)),
                )
            )
    assert len(cmd_bus.history()) == history_before + 1
    assert session.document.tracks[0].clips[0].start_time == 9.0

    # One undo reverts the ENTIRE 10-step transaction
    cmd_bus.undo()
    assert session.document.tracks[0].clips == ()

    # Redo restores final dragged state
    cmd_bus.redo()
    assert session.document.tracks[0].clips[0].start_time == 9.0

    # Failed transaction rolls back cleanly with ZERO undo stack pollution
    history_before_fail = len(cmd_bus.history())

    def _run_failing_tx() -> None:
        with cmd_bus.transaction("Aborted drag"):
            cmd_bus.execute(SetLoopRegionCommand(LoopRegion(start=1.0, end=5.0)))
            cmd_bus.execute(SetMarkersCommand((TimelineMarker(t=2.0, text="Cue A"),)))
            raise RuntimeError("abort drag")

    with pytest.raises(RuntimeError, match="abort drag"):
        _run_failing_tx()
    assert session.document.loop is None
    assert session.document.markers == ()
    assert len(cmd_bus.history()) == history_before_fail

    # Composite + delete commands
    cmd_bus.execute(
        CompositeCommand(
            commands=(
                DeleteClipCommand("tr_1", "cl_1"),
                DeleteTrackCommand("tr_1"),
                SetProjectMetadataCommand(ProjectMetadata(name="Cleaned")),
            ),
            label="Cleanup",
        )
    )
    assert session.document.tracks == ()
    assert session.document.metadata.name == "Cleaned"

    # Shared document track accessors (root tracks & active program tracks)
    c1 = Clip(id="cl_a", track_id="tr_a", timing=ClipTiming(start_time=0.0, duration=1.0))
    tr_a = Track(id="tr_a", name="A", clips=(c1,))
    doc_root = with_document_tracks(ProjectDocument(), (tr_a,))
    assert get_document_tracks(doc_root) == (tr_a,)
    found_tr, found_cl = find_clip_in_tracks(get_document_tracks(doc_root), "cl_a")
    assert found_tr == tr_a
    assert found_cl == c1
    prog = TimelineProgram(id="prog_1", name="P1", tracks=())
    doc_prog = ProjectDocument(
        metadata=ProjectMetadata(current_program_id="prog_1"),
        programs=(prog,),
    )
    doc_prog_updated = with_document_tracks(doc_prog, (tr_a,))
    assert get_document_tracks(doc_prog_updated) == (tr_a,)
    active_prog = doc_prog_updated.active_program()
    assert active_prog is not None
    assert active_prog.tracks == (tr_a,)


# =============================================================================
# 4. ProjectSession (Headless New/Open/Save/Export/Import/Merge/Autosave)
# =============================================================================


@pytest.mark.unit
def test_project_session_headless_file_lifecycle_and_autosave(tmp_path: Path) -> None:
    clock = FakeClock(initial_wall_s=1_700_000_000.0)
    bus = FakeEventBus()
    codecs = FormatCodecRegistry()
    codecs.register(_JsonProjectCodec())
    undo = InMemoryUndoService(clock=clock)
    session = ProjectSession(
        codec_registry=codecs,
        undo_service=undo,
        event_bus=bus,
        clock=clock,
        autosave_dir=tmp_path / "autosave",
    )
    assert isinstance(session, IProjectSession)

    session.new_project("Fountain Show")
    assert not session.is_dirty
    assert session.file_path is None

    # Mutate -> dirty
    session.replace_document(
        msgspec.structs.replace(
            session.document,
            fixtures=(FixtureInstance(id="fx_1", name="Jet 1"),),
            tracks=(Track(id="tr_1", name="Jets"),),
        ),
        label="Add jet",
    )
    assert session.is_dirty

    show_path = tmp_path / "show.dmxt"
    res = session.save_as(show_path)
    assert res.byte_count > 0
    assert show_path.is_file()
    assert session.file_path == str(show_path)
    assert not session.is_dirty

    # Second save creates pre-overwrite rotating backup
    clock.advance(2.0)
    session.replace_document(
        msgspec.structs.replace(
            session.document,
            markers=(TimelineMarker(t=5.0, text="Drop"),),
        ),
        label="Add marker",
    )
    assert session.is_dirty
    session.save()
    assert not session.is_dirty
    backups = list((tmp_path / "autosave").glob("show.*.bak.dmxt"))
    assert len(backups) == 1

    # Export to another file must NOT alter file_path or dirty status
    export_path = tmp_path / "exported.dmxt"
    session.export_to_file(export_path)
    assert export_path.is_file()
    assert session.file_path == str(show_path)
    assert not session.is_dirty

    # Merge import from another file adds incoming fixture while preserving existing
    incoming_path = tmp_path / "incoming.dmxt"
    incoming_doc = ProjectDocument(
        fixtures=(FixtureInstance(id="fx_2", name="Jet 2"),),
        markers=(TimelineMarker(t=10.0, text="Finale"),),
    )
    incoming_path.write_bytes(msgspec.json.encode(incoming_doc))
    merged_res = session.import_from_file(incoming_path, merge=True)
    assert {fx.id for fx in merged_res.document.fixtures} == {"fx_1", "fx_2"}
    assert [m.text for m in merged_res.document.markers] == ["Drop", "Finale"]
    assert session.is_dirty

    # Autosave respects dirty flag and max_backups retention pruning
    for _ in range(4):
        clock.advance(1.0)
        written = session.create_autosave_backup(max_backups=2)
        assert written is not None
    kept = list((tmp_path / "autosave").glob("show.*.bak.dmxt"))
    assert len(kept) == 2

    # Open saved file cleanly resets dirty flag
    reopened = session.open_file(show_path)
    assert not session.is_dirty
    assert len(reopened.document.fixtures) == 1


# =============================================================================
# 5. LiveMixerService (15 Layers, GM Rounding, SafetyInterlock #44, StopAll)
# =============================================================================


@pytest.mark.unit
def test_live_mixer_15_layers_gm_half_up_safety_interlock_and_stop_all() -> None:
    clock = FakeClock()
    bus = FakeEventBus()
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, event_bus=bus, clock=clock)
    assert isinstance(mixer, ILiveMixerService)

    # Exact #44 Grand Master half-up rounding: 77 * 0.5 = 38.5 -> 39 (NOT banker's 38!)
    gm_half = apply_grand_master_bytes(_dmx_bytes({0: 77, 1: 75, 2: 255}), 0.5)
    assert gm_half[0] == 39
    assert gm_half[1] == 38
    assert gm_half[2] == 128

    # Layer arbitration: BASE LTP (fader < programmer), SHAPE direct + relative, CLIP override
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.FADER,
            universe=1,
            channels=_dmx_bytes({0: 77, 1: 100, 2: 128}),
            active_mask=_dmx_mask([0, 1, 2]),
        )
    )
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({1: 160}),
            active_mask=_dmx_mask([1]),
        )
    )
    # Relative shape (joystick) offsets ch 2 by +20 from anchor 128 -> 148
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.JOYSTICK,
            universe=1,
            channels=_dmx_bytes({2: 148}),
            active_mask=_dmx_mask([2]),
            anchor=_dmx_bytes({2: 128}),
        )
    )

    # Set GM = 0.5 and output filter blocking ch 1 (1-based ch 2)
    mixer.set_grand_master(0.5)
    mixer.set_output_filter(1, ChannelFilterRule(universe=1, channels=(1, 3)))

    sent_count = mixer.flush_to_hardware()
    assert sent_count == 1

    # Virtual snapshot sees pre-GM, pre-filter programmed values!
    virt = mixer.snapshot_universe(1)
    assert virt is not None
    assert virt.channels[0] == 77
    assert virt.channels[1] == 160
    assert virt.channels[2] == 148

    # Physical hardware output sees post-GM half-up + output filter!
    phys = transport.latest_by_universe[1]
    assert phys[0] == 39  # floor(77 * 0.5 + 0.5)
    assert phys[1] == 0  # blocked by ChannelFilterRule (only 1-based ch 1 & 3 allowed)
    assert phys[2] == 74  # floor(148 * 0.5 + 0.5)

    # Exact #44 SafetyInterlock 6-state parity:
    # ARMED -> WARNING (1) -> SOFT_LIMIT (3) -> HARD_STOP at hard_stop_threshold + 3 = 9!
    # Global state stays ARMED until hard_stop_count / total >= 0.5, then latches BLACKOUT.
    mixer.release_all()
    mixer.set_grand_master(1.0)
    mixer.set_output_filter(1, None)
    rule_a = SafetyInterlockRule(
        rule_id="dev_a",
        name="Pump A",
        universe=1,
        start_channel=0,
        num_channels=1,
        min_values=(0.0,),
        max_values=(100.0,),
        max_change_rate=(255.0,),
        safe_default=(10.0,),
        warning_threshold=1,
        soft_limit_threshold=3,
        hard_stop_threshold=6,
        blackout_device_ratio=0.5,
    )
    rule_b = SafetyInterlockRule(
        rule_id="dev_b",
        name="Pump B",
        universe=1,
        start_channel=1,
        num_channels=1,
        min_values=(0.0,),
        max_values=(100.0,),
        max_change_rate=(255.0,),
        safe_default=(20.0,),
        warning_threshold=1,
        soft_limit_threshold=3,
        hard_stop_threshold=6,
        blackout_device_ratio=0.5,
    )
    rule_c = SafetyInterlockRule(
        rule_id="dev_c",
        name="Pump C",
        universe=1,
        start_channel=2,
        num_channels=1,
        min_values=(0.0,),
        max_values=(100.0,),
        max_change_rate=(255.0,),
        safe_default=(30.0,),
        warning_threshold=1,
        soft_limit_threshold=3,
        hard_stop_threshold=6,
        blackout_device_ratio=0.5,
    )
    mixer.set_interlock_rules((rule_a, rule_b, rule_c))
    mixer.arm_interlock()
    assert mixer.interlock_state == InterlockState.ARMED

    # Drive only Pump A over limit (200 > 100) for 9 frames
    for step in range(1, 10):
        mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.FADER,
                universe=1,
                channels=_dmx_bytes({0: 200, 1: 50, 2: 50}),
                active_mask=_dmx_mask([0, 1, 2]),
            )
        )
        mixer.flush_to_hardware(universes=(1,))
        phys_val = transport.latest_by_universe[1][0]
        if step < 9:
            # Steps 1..8 stay WARNING/SOFT_LIMIT clamped to max=100 (NOT HARD_STOP at step 6!)
            assert phys_val == 100, f"Unexpected early hard-stop at step {step}: {phys_val}"
        else:
            # Step 9 (= hard_stop_threshold + 3) enters HARD_STOP -> safe_default = 10
            assert phys_val == 10
    # 1 of 3 rules in HARD_STOP (0.33 < 0.5) => global state still ARMED!
    assert mixer.interlock_state == InterlockState.ARMED

    # Now violate Pump B for 9 frames -> 2 of 3 rules (0.67 >= 0.5) => latches global BLACKOUT!
    for _ in range(9):
        mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.FADER,
                universe=1,
                channels=_dmx_bytes({0: 200, 1: 200, 2: 50}),
                active_mask=_dmx_mask([0, 1, 2]),
            )
        )
        mixer.flush_to_hardware(universes=(1,))
    assert mixer.interlock_state == InterlockState.BLACKOUT
    assert transport.latest_by_universe[1] == bytes(DMX_CHANNELS_PER_UNIVERSE)

    # Latched BLACKOUT ignores disarm/arm until explicit reset
    mixer.disarm_interlock()
    assert mixer.interlock_state == InterlockState.BLACKOUT
    mixer.reset_interlock()
    assert mixer.interlock_state == InterlockState.ARMED

    # Unified stop_all_live_sources() stops every generator cleanly even if one throws
    stopped_flags: list[str] = []
    mixer.register_live_source("effects_runner", lambda: stopped_flags.append("effects"))
    mixer.register_live_source("broken_runner", lambda: (_ for _ in ()).throw(RuntimeError("ignore")))
    mixer.register_live_source("matrix_runner", lambda: stopped_flags.append("matrix"))
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.EFFECT,
            universe=1,
            channels=_dmx_bytes({10: 222}),
            active_mask=_dmx_mask([10]),
        )
    )
    stopped = mixer.stop_all_live_sources()
    assert set(stopped) == {"effects_runner", "matrix_runner"}
    assert set(stopped_flags) == {"effects", "matrix"}
    assert mixer.mix_universe(1).channels[10] == 0
    assert any(topic == TOPIC_MIXER_LIVE_SOURCES_STOPPED for topic, _ in bus.published)


# =============================================================================
# 6. Headless 40Hz RecordEngine
# =============================================================================


@pytest.mark.unit
def test_record_engine_40hz_captures_immutable_clip() -> None:
    clock = FakeClock(initial_monotonic_s=100.0)
    bus = FakeEventBus()
    mixer = LiveMixerService(event_bus=bus, clock=clock)
    recorder = RecordEngine(mixer, clock=clock, event_bus=bus)
    assert recorder.state == RecordState.IDLE

    recorder.start(universes=(1,), sample_rate_hz=40.0, track_id="tr_rec", label="Live Take")
    assert recorder.state == RecordState.RECORDING

    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 100}),
            active_mask=_dmx_mask([0]),
        )
    )
    f0 = recorder.capture_sample()
    assert len(f0) == 1
    assert f0[0].data[0] == 100

    # Pause for 1.0s — paused time must not inflate recorded timeline timestamps
    recorder.pause()
    clock.advance(1.0)
    assert recorder.capture_sample() == ()
    recorder.resume()

    clock.advance(0.025)
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 200}),
            active_mask=_dmx_mask([0]),
        )
    )
    f1 = recorder.capture_sample()
    assert len(f1) == 1
    assert f1[0].timestamp == pytest.approx(0.025, abs=1e-6)
    assert f1[0].data[0] == 200

    clip = recorder.stop(start_time_s=2.0)
    assert recorder.state == RecordState.IDLE
    assert clip.track_id == "tr_rec"
    assert clip.start_time == 2.0
    assert clip.duration == pytest.approx(0.025, abs=1e-6)
    assert clip.active_channels_by_universe[1] == (1,)
    assert len(clip.frames) == 2


# =============================================================================
# 7. PlaybackService & BakeService (#44 Layer Split, Takeover, SNTC, Loop, Bake)
# =============================================================================


@pytest.mark.unit
def test_playback_service_layer_split_takeover_loop_sntc_3d_and_bake() -> None:
    clock = FakeClock(initial_monotonic_s=0.0)
    bus = FakeEventBus()
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, event_bus=bus, clock=clock)
    render3d = FakeRender3DHost()
    audio = FakeAudioEngine()
    sntc_packets: list[bytes] = []

    clip = Clip(
        id="cl_1",
        track_id="tr_1",
        clip_universes=(1,),
        active_channels_by_universe={1: (1, 2)},
        frames=(
            DmxFrame(universe=1, timestamp=0.0, data=_dmx_bytes({0: 100, 1: 50})),
            DmxFrame(universe=1, timestamp=2.0, data=_dmx_bytes({0: 200, 1: 150})),
        ),
        timing=ClipTiming(start_time=0.0, duration=2.0, source_duration=2.0, hold_mode=HoldMode.LAST_FRAME),
        fade=ClipFadeConfig(),
        metadata=ClipMetadata(label="Main Sweep"),
    )
    tr_1 = Track(id="tr_1", name="Jets", universes=(1,), clips=(clip,))
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="Show", timecode_fps=25.0, current_program_id="prog_1"),
        network_config=NetworkConfig(grand_master_gain=0.5),
        loop=LoopRegion(start=0.0, end=2.0, enabled=True),
        markers=(TimelineMarker(t=0.5, text="Intro"), TimelineMarker(t=1.5, text="Chorus")),
        tracks=(tr_1,),
        programs=(TimelineProgram(id="prog_1", name="Song 1", tracks=(tr_1,)),),
    )

    playback = PlaybackService(
        mixer=mixer,
        render_host=render3d,
        audio_engine=audio,
        event_bus=bus,
        clock=clock,
        sntc_sink=sntc_packets.append,
        ui_snapshot_interval_s=0.1,
    )
    assert isinstance(playback, IPlaybackService)
    playback.set_sntc_enabled(True)
    playback.load_project(doc)

    # 1) Proportional wing compression (#44)
    di, fi, do, fo = compress_wing_spans(2.0, 1.0, 1.0, 1.0, 1.0)
    assert (di, fi, do, fo) == pytest.approx((0.5, 0.5, 0.5, 0.5))

    # 2) `render_at(pos)` writes to `CLIP_PREVIEW`
    playback.render_at(1.0)
    owners = mixer.channel_owners(1)
    assert DmxLayerId.CLIP_PREVIEW in owners[0]
    assert DmxLayerId.CLIP_PLAYBACK not in owners[0]
    assert mixer.mix_universe(1).channels[0] == 150

    # 3) `play()` writes to `CLIP_PLAYBACK` with one-shot takeover; subsequent ticks do NOT refresh takeover!
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 42}),
            active_mask=_dmx_mask([0]),
        )
    )
    playback.play(start_time_s=0.0)
    assert playback.telemetry().state == PlaybackState.PLAYING
    assert mixer.mix_universe(1).channels[0] == 100  # Initial play takeover won over earlier programmer 42

    # Operator tweaks Programmer ch 0 during playback -> must win LTP AND survive subsequent step_tick()!
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 233}),
            active_mask=_dmx_mask([0]),
        )
    )
    clock.advance(0.6)
    playback.step_tick(0.6)  # Crosses marker at t=0.5!
    mixed = mixer.mix_universe(1)
    assert mixed.channels[0] == 233  # Operator live tweak preserved (takeover NOT refreshed!)
    assert mixed.channels[1] == 80  # Unedited ch 1 continues playing clip (50 + 0.3 * 100)
    assert any(topic == TOPIC_PLAYBACK_MARKER_REACHED and payload.text == "Intro" for topic, payload in bus.published)

    # 4) UI snapshot throttling respects clock interval
    ui_count_before = sum(1 for topic, _ in bus.published if topic == TOPIC_PLAYBACK_UI_SNAPSHOT)
    clock.advance(0.025)
    playback.step_tick(0.025)  # < 0.1s interval => throttled
    clock.advance(0.025)
    playback.step_tick(0.025)  # < 0.1s interval => throttled
    ui_count_mid = sum(1 for topic, _ in bus.published if topic == TOPIC_PLAYBACK_UI_SNAPSHOT)
    assert ui_count_mid == ui_count_before
    clock.advance(0.06)
    playback.step_tick(0.06)  # >= 0.1s elapsed => published
    ui_count_after = sum(1 for topic, _ in bus.published if topic == TOPIC_PLAYBACK_UI_SNAPSHOT)
    assert ui_count_after == ui_count_before + 1

    # 5) Loop wrap + 3D programme clock push + SNTC 16-byte wire format (#44)
    clock.advance(1.5)
    playback.step_tick(1.5)  # 0.71 + 1.5 = 2.21 -> wraps into [0, 2.0) -> ~0.21
    assert 0.0 <= playback.telemetry().position_s < 2.0
    assert len(render3d.published_clocks) >= 3
    assert len(sntc_packets) >= 3

    pkt = encode_sntc_packet(3661.2, 25.0, state=SNTC_STATE_PLAY)
    assert len(pkt) == 16
    assert pkt[:4] == b"SNTC"
    assert pkt[4] == 25
    assert (pkt[5], pkt[6], pkt[7], pkt[8], pkt[9]) == (1, 1, 1, 5, SNTC_STATE_PLAY)
    assert struct.unpack("!H", pkt[14:16])[0] == (sum(pkt[:14]) & 0xFFFF)
    assert encode_sntc_packet(0.0, 25.0, state=SNTC_STATE_STOP)[9] == SNTC_STATE_STOP
    assert encode_sntc_packet(1.0, 25.0, state=SNTC_STATE_JUMP)[9] == SNTC_STATE_JUMP

    # Marker navigation
    playback.seek(0.0)
    nxt = playback.next_marker()
    assert nxt is not None
    assert nxt.text == "Intro"
    playback.jump_to_marker(1)
    assert playback.telemetry().position_s == pytest.approx(1.5)
    prev = playback.previous_marker()
    assert prev is not None
    assert prev.text == "Intro"

    # 6) BakeService deterministic SHA-256 + GM half-up + cancellation
    baker = BakeService()
    assert isinstance(baker, IBakeService)
    progress_vals: list[float] = []
    req = BakeRequest(start_s=0.0, end_s=1.0, sample_rate_hz=10.0, universes=(1,), apply_grand_master=True)
    res1 = baker.bake(doc, req, on_progress=progress_vals.append)
    res2 = baker.bake(doc, req)
    assert res1.sha256_hex == res2.sha256_hex
    assert res1.frame_count == 11
    assert progress_vals[-1] == pytest.approx(1.0)
    # At t=0.0, ch0=100 * 0.5 = 50; at t=1.0, ch0=150 * 0.5 = 75
    assert res1.frames_by_universe[1][0][0] == 50
    assert res1.frames_by_universe[1][-1][0] == 75
    with pytest.raises(RuntimeError, match="cancelled"):
        baker.bake(doc, req, is_cancelled=lambda: True)


# =============================================================================
# 8. AIService (PolicyGate, Provider Routing, MCP, Micro-Sculpt Enter / Esc)
# =============================================================================


@pytest.mark.unit
def test_ai_service_policy_gate_mcp_routing_and_micro_sculpt_enter_esc() -> None:
    clock = FakeClock()
    bus = FakeEventBus()
    undo = InMemoryUndoService(clock=clock)
    session = ProjectSession(
        initial_document=ProjectDocument(metadata=ProjectMetadata(name="Stage 1")),
        undo_service=undo,
        event_bus=bus,
        clock=clock,
    )
    cmd_bus = CommandBus(session, undo, event_bus=bus, clock=clock)
    mixer = LiveMixerService(event_bus=bus, clock=clock)

    ai_reg = AIRegistry()
    local_manifest = LocalModelManifest(identity="qwen4-local", label="Qwen4 35B Local")
    ai_reg.register_provider(
        FakeAIProvider(
            provider_id="local_llama",
            responses=['{"gain": 1.2}', '{"gain": 1.5}'],
            supports_grammar=True,
            manifest=local_manifest,
        )
    )
    ai_reg.register_provider(
        FakeAIProvider(
            provider_id="cloud_no_grammar",
            responses=["{}"],
            supports_grammar=False,
        )
    )
    ai_reg.register_mode(_StubAIMode("micro_sculpt", requires_grammar=True))

    ai = AIService(
        ai_reg,
        policy_gate=PolicyGate(),
        session=session,
        command_bus=cmd_bus,
        mixer=mixer,
        event_bus=bus,
        clock=clock,
    )
    assert isinstance(ai, IAIService)
    assert ai.active_local_model() == local_manifest
    assert len(ai.list_local_models()) == 1

    # PolicyGate verdicts
    assert ai.evaluate_policy("get_project_summary", {}).outcome == PolicyOutcome.ALLOW
    assert ai.evaluate_policy("shell_exec", {}).outcome == PolicyOutcome.DENY
    confirm = ai.evaluate_policy("disarm_interlock", {})
    assert confirm.outcome == PolicyOutcome.REQUIRE_CONFIRMATION
    assert confirm.requires_live_arm_check is True

    # MCP invocation respects PolicyGate
    ai.register_mcp_handler("disarm_interlock", lambda inv, _doc: {"ok": True, "tool": inv.tool_name})
    unconfirmed = ai.invoke_mcp_tool(
        McpToolInvocation(invocation_id="inv_1", tool_name="disarm_interlock"),
        session.document,
    )
    assert unconfirmed["status"] == "requires_confirmation"

    approved = ai.invoke_mcp_tool(
        McpToolInvocation(
            invocation_id="inv_2",
            tool_name="disarm_interlock",
            policy=PolicyDecision(decision_id="ok1", action="disarm_interlock", outcome=PolicyOutcome.ALLOW),
        ),
        session.document,
    )
    assert approved["ok"] is True

    with pytest.raises(PermissionError):
        ai.invoke_mcp_tool(
            McpToolInvocation(invocation_id="inv_3", tool_name="shell_run"),
            session.document,
        )

    # Selection Micro-Sculpt + Esc instant revert (ZERO Undo stack entries!)
    undo_depth_before = len(cmd_bus.history())
    req1 = AIModeRequest(request_id="r1", mode_id="micro_sculpt", prompt="boost arcs", target_fixture_ids=("fx_1",))
    ai.begin_micro_sculpt(
        req1,
        apply_proposal=lambda d, _p: msgspec.structs.replace(d, metadata=ProjectMetadata(name="Previewed A")),
        preview_frames=(DmxUniverseFrame(universe=1, channels=_dmx_bytes({5: 240})),),
    )
    assert session.document.metadata.name == "Previewed A"
    assert mixer.mix_universe(1).channels[5] == 240

    ai.revert_micro_sculpt()
    assert session.document.metadata.name == "Stage 1"
    assert mixer.mix_universe(1).channels[5] == 0
    assert len(cmd_bus.history()) == undo_depth_before
    assert any(topic == TOPIC_AI_MICRO_SCULPT_REVERTED for topic, _ in bus.published)

    # Selection Micro-Sculpt + Enter atomic Undo commit (ONE Undo snapshot!)
    req2 = AIModeRequest(request_id="r2", mode_id="micro_sculpt", prompt="smooth peaks", target_fixture_ids=("fx_1",))
    ai.begin_micro_sculpt(
        req2,
        apply_proposal=lambda d, _p: msgspec.structs.replace(d, metadata=ProjectMetadata(name="Committed B")),
    )
    ai.commit_micro_sculpt()
    assert session.document.metadata.name == "Committed B"
    assert len(cmd_bus.history()) == undo_depth_before + 1
    assert any(topic == TOPIC_AI_MICRO_SCULPT_COMMITTED for topic, _ in bus.published)

    cmd_bus.undo()
    assert session.document.metadata.name == "Stage 1"
    cmd_bus.redo()
    assert session.document.metadata.name == "Committed B"


# =============================================================================
# 9. Native Adapters (WB3D FlatBuffers, NativeDmxTransport, Dx12Host, Undo)
# =============================================================================


@pytest.mark.unit
def test_native_adapters_wb3d_wire_codec_dmx_transport_dx12_and_fallbacks() -> None:
    # 1) Pure-Python WB3D FlatBuffers command/query/reply/clock roundtrips (ZERO JS strings!)
    env_fb = Wb3dWireCodec.encode_cmd_set_environment(
        visual_mode=Visual3DMode.ANIME_GENSHIN,
        soft_kuwahara=True,
        instant=True,
        token="scene_1",
        command_id=7,
    )
    assert env_fb[4:8] == WB3D_FILE_IDENTIFIER
    assert b"window.lite" not in env_fb
    decoded_cmd = Wb3dWireCodec.decode_envelope(env_fb)
    assert decoded_cmd.schema_version == WB3D_SCHEMA_VERSION
    assert decoded_cmd.payload_kind == WirePayloadKind.ENGINE_COMMAND
    assert decoded_cmd.inner_kind == CommandPayloadKind.CMD_SET_ENVIRONMENT
    assert decoded_cmd.request_id == 7
    assert decoded_cmd.token == "scene_1"
    assert decoded_cmd.data["visual_mode"] == int(Visual3DMode.ANIME_GENSHIN)
    assert decoded_cmd.data["soft_kuwahara"] is True

    sel_fb = Wb3dWireCodec.encode_cmd_set_selection(["fx_1", "fx_2"], isolate_selected=True, command_id=8)
    decoded_sel = Wb3dWireCodec.decode_envelope(sel_fb)
    assert decoded_sel.data["fixture_ids"] == ["fx_1", "fx_2"]

    for qkind in QueryPayloadKind:
        if qkind == QueryPayloadKind.NONE:
            continue
        q_fb = Wb3dWireCodec.encode_query(qkind, query_id=int(qkind))
        dec_q = Wb3dWireCodec.decode_envelope(q_fb)
        assert dec_q.payload_kind == WirePayloadKind.ENGINE_QUERY
        assert dec_q.inner_kind == int(qkind)

    rep_fb = Wb3dWireCodec.encode_reply_generic_json('{"ok":true}', query_id=99)
    dec_rep = Wb3dWireCodec.decode_envelope(rep_fb)
    assert dec_rep.payload_kind == WirePayloadKind.ENGINE_QUERY_REPLY
    assert dec_rep.inner_kind == QueryReplyPayloadKind.REPLY_GENERIC_JSON
    assert dec_rep.ok is True
    assert dec_rep.data["json_utf8"] == '{"ok":true}'

    pc_fb = Wb3dWireCodec.encode_programme_clock_update(
        token="scene_1",
        programme_id="prog_1",
        revision=4,
        position_us=1_250_000,
        playing=True,
    )
    dec_pc = Wb3dWireCodec.decode_envelope(pc_fb)
    assert dec_pc.payload_kind == WirePayloadKind.PROGRAMME_CLOCK_UPDATE
    assert dec_pc.data["position_us"] == 1_250_000
    assert dec_pc.data["playing"] is True

    # 2) NativeDmxTransport enforces single `_send_to_hw` boundary via OutputTransportRegistry
    out_reg = OutputTransportRegistry()
    created_sinks: list[FakeDmxTransport] = []

    def _make_sink(route: OutputUniverseRoute) -> IOutputSink:
        sink = FakeDmxTransport(protocol=route.protocol, target=route.target_ip)
        created_sinks.append(sink)
        return sink

    out_reg.register_sink_factory(DmxProtocol.ARTNET, _make_sink)
    transport = NativeDmxTransport(registry=out_reg)
    assert isinstance(transport, IDmxTransport)
    transport.configure_routes((OutputUniverseRoute(protocol=DmxProtocol.ARTNET, universe=1),))
    assert transport.send_batch((DmxUniverseFrame(universe=1, channels=_dmx_bytes({0: 123})),)) == 1
    assert created_sinks[0].latest_by_universe[1][0] == 123
    assert transport.send_keepalive((1,)) == 1
    assert len(transport.get_statuses()) == 1
    transport.close()
    assert created_sinks[0].closed

    # 3) Dx12Render3DHost headless contract + WB3D command validation
    host = Dx12Render3DHost(headless=True)
    assert isinstance(host, IRender3DHost)
    assert host.backend_kind == RenderBackendKind.HEADLESS_NULL
    host.configure_viewport(1920, 1080, 1.5, visible=False)
    host.set_visual_mode(Visual3DMode.STYLIZED_2D_GRAPHIC, soft_kuwahara=False)
    assert host.visual_mode == Visual3DMode.STYLIZED_2D_GRAPHIC
    host.push_spatial_poses((SpatialPoseOverride(fixture_index=0, x=1.0, y=0.0, z=2.0),))
    q_reply = host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT, query_id=5))
    assert Wb3dWireCodec.decode_envelope(q_reply).request_id == 5
    frame = host.render_offline_frame(OfflineRenderSpec(width=64, height=36))
    assert len(frame.pixels) == 64 * 36 * 4
    with pytest.raises(ValueError, match="WB3D"):
        host.submit_command_fb(b"window.lite.setMode(1)")
    host.close()
    assert not host.is_ready

    # 4) NativeUndoService, NativeMixerBackend, NativeTimelineBackend & runtime adapter factory
    adapters = create_native_runtime_adapters(output_registry=out_reg)
    assert isinstance(adapters.undo_service, IUndoService)
    assert isinstance(adapters.mixer_backend, NativeMixerBackend)
    assert isinstance(adapters.timeline_backend, NativeTimelineBackend)
    undo_svc = NativeUndoService()
    d0 = ProjectDocument(metadata=ProjectMetadata(name="V0"))
    d1 = ProjectDocument(metadata=ProjectMetadata(name="V1"), revision=1)
    undo_svc.capture(d0, label="init")
    undo_svc.capture(d1, label="edit")
    undone = undo_svc.undo(d1)
    assert undone is not None
    assert undone[0].metadata.name == "V0"
    redone = undo_svc.redo(d0)
    assert redone is not None
    assert redone[0].metadata.name == "V1"


# =============================================================================
# 10. CompositionRoot & Pluggy Discovery across ALL 6 Typed Registries
# =============================================================================


class _FullExtensionPlugin:
    """Test Pluggy plugin contributing to ALL 8 hooks / 6 typed registries."""

    class _Panel:
        descriptor = PanelDescriptor(panel_id="demo_panel", title="Demo Panel", order=10)

        def create_view_model(self, services: Mapping[str, Any]) -> dict[str, Any]:
            return dict(services)

    class _TrackPlugin:
        track_kind = TrackKind.CUSTOM
        custom_kind_id = "demo_custom"
        display_name = "Demo Custom"
        supports_dmx_output = False
        supports_move_in_dry = False

        def create_default_track(self, track_id: str, name: str) -> Track:
            return Track(id=track_id, name=name, kind=TrackKind.CUSTOM, custom_kind_id="demo_custom")

        def validate_clip(self, track: Track, clip: Clip) -> tuple[str, ...]:
            _ = (track, clip)
            return ()

    class _EffectPlugin:
        plugin_id = "demo_effects"
        editions = ("std",)

        def list_presets(self) -> tuple[EffectPresetMeta, ...]:
            return (EffectPresetMeta(preset_id="demo.wave", name="Demo Wave", category="测试", tags=("wave",)),)

        def evaluate(
            self,
            preset_id: str,
            ctx: EffectEvalContext,
            fixtures: Sequence[FixtureInstance],
        ) -> Mapping[str, Mapping[str, int]]:
            _ = (preset_id, ctx)
            return {fx.id: {"dimmer": 128} for fx in fixtures}

    class _FixtureProvider:
        provider_id = "demo_profiles"

        def list_profiles(self) -> tuple[FixtureProfile, ...]:
            return (FixtureProfile(id="prof_jet", name="Demo Jet", channel_count=1, channels=("pump",)),)

        def get_profile(self, profile_id: str) -> FixtureProfile | None:
            return next((p for p in self.list_profiles() if p.id == profile_id), None)

    @hookimpl
    def wubaiji_register_panels(self) -> tuple[Any, ...]:
        return (self._Panel(),)

    @hookimpl
    def wubaiji_register_track_types(self) -> tuple[Any, ...]:
        return (self._TrackPlugin(),)

    @hookimpl
    def wubaiji_register_effects(self) -> tuple[Any, ...]:
        return (self._EffectPlugin(),)

    @hookimpl
    def wubaiji_register_fixture_profiles(self) -> tuple[Any, ...]:
        return (self._FixtureProvider(),)

    @hookimpl
    def wubaiji_register_ai_providers(self) -> tuple[Any, ...]:
        return (FakeAIProvider(provider_id="plug_ai"),)

    @hookimpl
    def wubaiji_register_ai_modes(self) -> tuple[Any, ...]:
        return (_StubAIMode("plug_mode"),)

    @hookimpl
    def wubaiji_register_codecs(self) -> tuple[Any, ...]:
        return (_JsonProjectCodec("plug_dmxt", (".dmxt",)),)

    @hookimpl
    def wubaiji_register_output_sinks(
        self,
    ) -> tuple[tuple[DmxProtocol, Callable[[OutputUniverseRoute], IOutputSink]], ...]:
        return ((DmxProtocol.ARTNET, lambda route: FakeDmxTransport(protocol=route.protocol, target=route.target_ip)),)


@pytest.mark.unit
def test_composition_root_discovers_all_6_registries_and_isolates_instances() -> None:
    settings = FakeSettingsStore()
    transport = FakeDmxTransport()
    render = FakeRender3DHost()
    audio = FakeAudioEngine()

    ctx1 = create_application_context(
        plugins=(_FullExtensionPlugin(),),
        event_bus=PsygnalEventBus(),
        settings_store=settings,
        dmx_transport=transport,
        render_host=render,
        audio_engine=audio,
    )
    ctx2 = create_application_context()

    # All 6 registries populated on ctx1 and completely isolated from ctx2 (zero global singletons!)
    assert ctx1.workspaces.get_panel("demo_panel") is not None
    assert ctx2.workspaces.get_panel("demo_panel") is None

    assert ctx1.track_types.get(TrackKind.CUSTOM, "demo_custom") is not None
    assert ctx2.track_types.get(TrackKind.CUSTOM, "demo_custom") is None

    assert ctx1.effects.get_preset("demo.wave") is not None
    assert ctx1.effects.get_fixture_profile("prof_jet") is not None
    assert ctx2.effects.get_preset("demo.wave") is None

    assert ctx1.ai_registry.get_provider("plug_ai") is not None
    assert ctx1.ai_registry.get_mode("plug_mode") is not None
    assert ctx2.ai_registry.get_provider("plug_ai") is None

    assert ctx1.codecs.get("plug_dmxt") is not None
    assert ctx2.codecs.get("plug_dmxt") is None

    assert DmxProtocol.ARTNET in ctx1.output_transports.supported_protocols()
    assert ctx2.output_transports.supported_protocols() == ()

    # Clean teardown flushes settings and closes all ports
    ctx1.close()
    assert settings.flush_count == 1
    assert audio.closed
    assert render.closed
    assert transport.closed


@pytest.mark.unit
def test_bake_service_native_fast_path_zero_diff_vs_pure_python() -> None:
    from wubaiji.application.live_mixer_service import build_grand_master_lut

    # Verify 256-byte LUT matches apply_grand_master_bytes bit-for-bit across all 0..255 bytes.
    probe_frame = bytes(i % 256 for i in range(DMX_CHANNELS_PER_UNIVERSE))
    for gain in (0.0, 0.25, 0.5, 0.77, 1.0, 1.5, float("nan")):
        lut = build_grand_master_lut(gain)
        res = apply_grand_master_bytes(probe_frame, gain)
        if gain == 0.0:
            assert res == bytes(DMX_CHANNELS_PER_UNIVERSE)
        elif lut is None:
            assert res == probe_frame
        else:
            assert res == probe_frame.translate(lut)
    assert apply_grand_master_bytes(bytes([77]) + bytes(511), 0.5)[0] == 39

    assert NativeTimelineBackend().uses_native_backend is True
    profile = FixtureProfile(id="p_bake", name="BakeJet", channels=("dimmer", "pump"))
    fx = FixtureInstance(id="fx_b", name="B1", def_id="p_bake", universe=1, start_channel=1)
    keyframes = tuple(
        DmxFrame(
            timestamp=step * 0.05,
            universe=1,
            data=_dmx_bytes({0: 77 + step * 8, 1: 240 + (step % 2) * 10}),
        )
        for step in range(11)
    )
    clip = Clip(
        id="c_bake",
        track_id="t_bake",
        timing=ClipTiming(start_time=0.0, duration=0.5, source_duration=0.5, hold_mode=HoldMode.NONE),
        frames=keyframes,
        clip_universes=(1,),
        active_channels_by_universe={1: (1, 2)},
    )
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="BakeParity"),
        network_config=NetworkConfig(grand_master_gain=0.5),
        fixture_profiles=(profile,),
        fixtures=(fx,),
        tracks=(Track(id="t_bake", name="T1", kind=TrackKind.DMX, universes=(1,), clips=(clip,)),),
    )
    rule = SafetyInterlockRule(
        rule_id="r_pump",
        name="PumpCap",
        universe=1,
        start_channel=1,
        num_channels=1,
        min_values=(0.0,),
        max_values=(180.0,),
        max_change_rate=(255.0,),
        safe_default=(0.0,),
    )
    py_baker = BakeService(backend_factory=PurePythonTimelineBackend, interlock_rules=(rule,))
    native_baker = BakeService(backend_factory=NativeTimelineBackend, interlock_rules=(rule,))

    class _SeqOnlyNativeBackend(NativeTimelineBackend):
        def bake_range(
            self,
            start_s: float,
            end_s: float,
            sample_rate_hz: float,
            universes: Sequence[int] | None = None,
        ) -> tuple[dict[int, tuple[bytes, ...]], str]:
            _ = (start_s, end_s, sample_rate_hz, universes)
            return {}, ""

    seq_native_baker = BakeService(backend_factory=_SeqOnlyNativeBackend, interlock_rules=(rule,))

    for gm_flag, ilock_flag in ((False, False), (True, False), (True, True)):
        req = BakeRequest(
            start_s=0.0,
            end_s=0.45,
            sample_rate_hz=20.0,
            universes=(1,),
            apply_grand_master=gm_flag,
            apply_safety_interlock=ilock_flag,
        )
        progress: list[float] = []
        res_py = py_baker.bake(doc, req)
        res_seq_nat = seq_native_baker.bake(doc, req)
        res_nat = native_baker.bake(doc, req, on_progress=progress.append)
        assert res_nat.frame_count == res_py.frame_count == res_seq_nat.frame_count == 10
        assert res_nat.universes == res_py.universes == res_seq_nat.universes == (1,)
        assert res_nat.sha256_hex == res_py.sha256_hex == res_seq_nat.sha256_hex
        assert res_nat.frames_by_universe == res_py.frames_by_universe == res_seq_nat.frames_by_universe
        assert progress[-1] == pytest.approx(1.0)

    # Hold-mode boundary seam parity: Native bake_range vs Native sequential evaluate_at
    hold_clip = msgspec.structs.replace(
        clip, timing=msgspec.structs.replace(clip.timing, hold_mode=HoldMode.LAST_FRAME)
    )
    hold_doc = msgspec.structs.replace(
        doc, tracks=(Track(id="t_bake", name="T1", kind=TrackKind.DMX, universes=(1,), clips=(hold_clip,)),)
    )
    hold_req = BakeRequest(start_s=0.0, end_s=0.8, sample_rate_hz=20.0, universes=(1,), apply_grand_master=True)
    assert native_baker.bake(hold_doc, hold_req).sha256_hex == seq_native_baker.bake(hold_doc, hold_req).sha256_hex

    with pytest.raises(RuntimeError, match="cancelled"):
        native_baker.bake(
            doc,
            BakeRequest(start_s=0.0, end_s=0.5, sample_rate_hz=20.0, universes=(1,)),
            is_cancelled=lambda: True,
        )
