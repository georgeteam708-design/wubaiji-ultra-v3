"""Round 1 regression tests for BUG-CORE-01..07, BUG-CORE-16, and BUG-DX12-08.

Exercises both pure-Python and native Rust (`_wubaiji_core`) backends deterministically
with zero Qt imports and zero private-attribute reflection.
"""

from __future__ import annotations

import inspect
import json
import logging
import socket
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import msgspec
import pytest

import _wubaiji_core as wc
from wubaiji.application.commands import (
    CommandBus,
    DeleteClipCommand,
    DeleteTrackCommand,
    InMemoryUndoService,
    UpsertClipCommand,
    UpsertTrackCommand,
    get_document_tracks,
)
from wubaiji.application.live_mixer_service import (
    IMixerBackend,
    LiveMixerService,
    PurePythonMixerBackend,
)
from wubaiji.application.playback_service import (
    ITimelineEvalBackend,
    PlaybackService,
    PurePythonTimelineBackend,
)
from wubaiji.application.project_session import ProjectSession
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ChannelFilterRule,
    DmxFrame,
    DmxMixRequest,
    SafetyInterlockRule,
)
from wubaiji.domain.enums import DmxLayerId, HoldMode, InterlockState, TrackKind, Visual3DMode
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineProgram, Track
from wubaiji.infrastructure.config.settings import AppSettingsStore
from wubaiji.infrastructure.native_adapters import (
    Dx12Render3DHost,
    NativeMixerBackend,
    NativeTimelineBackend,
    NativeUndoService,
)
from wubaiji.ports.fakes import FakeClock, FakeDmxTransport

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DX12_DLL_PATH = (
    _REPO_ROOT / "build" / "wubaiji_engine3d" / "windows-x64-relwithdebinfo" / "bin" / "wubaiji_engine3d.dll"
)


def _dmx_bytes(values: Mapping[int, int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for idx, val in values.items():
        buf[idx] = val & 0xFF
    return bytes(buf)


def _dmx_mask(indices: Sequence[int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for idx in indices:
        buf[idx] = 1
    return bytes(buf)


def _make_rule(
    rule_id: str,
    *,
    universe: int = 1,
    start_channel: int = 0,
    min_val: float = 0.0,
    max_val: float = 100.0,
    safe_default: float = 0.0,
    blackout_ratio: float = 0.5,
) -> SafetyInterlockRule:
    return SafetyInterlockRule(
        rule_id=rule_id,
        name=rule_id,
        universe=universe,
        start_channel=start_channel,
        num_channels=1,
        min_values=(min_val,),
        max_values=(max_val,),
        max_change_rate=(255.0,),
        safe_default=(safe_default,),
        warning_threshold=1,
        soft_limit_threshold=3,
        hard_stop_threshold=6,
        blackout_device_ratio=blackout_ratio,
    )


def _make_python_mixer_backend() -> IMixerBackend:
    return PurePythonMixerBackend()


def _make_native_mixer_backend() -> IMixerBackend:
    backend = NativeMixerBackend()
    assert backend.uses_native_backend is True
    return backend


def _make_python_timeline_backend() -> ITimelineEvalBackend:
    return PurePythonTimelineBackend()


def _make_native_timeline_backend() -> ITimelineEvalBackend:
    backend = NativeTimelineBackend()
    assert backend.uses_native_backend is True
    return backend


# =============================================================================
# BUG-CORE-01: Blackout, SafetyInterlock -> OutputFilter order & snapshots
# =============================================================================


@pytest.mark.unit
@pytest.mark.parametrize(
    "backend_factory",
    [_make_python_mixer_backend, _make_native_mixer_backend],
    ids=["python", "native_rust"],
)
def test_r1_bug_core_01_blackout_dirties_all_universes_and_populates_snapshots(
    backend_factory: Callable[[], IMixerBackend],
) -> None:
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, backend=backend_factory())

    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 200}),
            active_mask=_dmx_mask([0]),
        )
    )
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=2,
            channels=_dmx_bytes({3: 180}),
            active_mask=_dmx_mask([3]),
        )
    )
    assert mixer.flush_to_hardware() == 2
    assert transport.latest_by_universe[1][0] == 200
    assert transport.latest_by_universe[2][3] == 180

    # Virtual snapshot must be populated after flush_to_hardware() even without mix_universe().
    snap_u1 = mixer.snapshot_universe(1)
    snap_u2 = mixer.snapshot_universe(2)
    assert snap_u1 is not None
    assert snap_u1.channels[0] == 200
    assert snap_u2 is not None
    assert snap_u2.channels[3] == 180

    # Emergency blackout must immediately dirty and zero ALL known universes on hardware.
    mixer.trigger_blackout("e-stop")
    assert mixer.interlock_state == InterlockState.BLACKOUT
    assert transport.latest_by_universe[1] == bytes(DMX_CHANNELS_PER_UNIVERSE)
    assert transport.latest_by_universe[2] == bytes(DMX_CHANNELS_PER_UNIVERSE)
    # Virtual snapshot still preserves pre-interlock programmed state.
    snap_after = mixer.snapshot_universe(1)
    assert snap_after is not None
    assert snap_after.channels[0] == 200

    # Explicit reset must dirty known universes so next flush restores live hardware output.
    mixer.reset_interlock()
    assert mixer.interlock_state == InterlockState.ARMED
    assert mixer.flush_to_hardware() == 2
    assert transport.latest_by_universe[1][0] == 200
    assert transport.latest_by_universe[2][3] == 180


@pytest.mark.unit
@pytest.mark.parametrize(
    "backend_factory",
    [_make_python_mixer_backend, _make_native_mixer_backend],
    ids=["python", "native_rust"],
)
def test_r1_bug_core_01_strict_pipeline_order_safety_before_output_filter(
    backend_factory: Callable[[], IMixerBackend],
) -> None:
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, backend=backend_factory())

    # Rule requires ch0 in [50, 120] with safe_default=90; OutputFilter blocks ch0 (only ch2 allowed).
    rule = _make_rule("r_order", universe=1, start_channel=0, min_val=50.0, max_val=120.0, safe_default=90.0)
    mixer.set_interlock_rules((rule,))
    mixer.arm_interlock()
    mixer.set_output_filter(1, ChannelFilterRule(universe=1, channels=(2,)))

    # Submit ch0=80 (in [50, 120]) & ch1=77: Safety runs BEFORE OutputFilter so 80 is valid (no violation),
    # then OutputFilter zeros ch0 to 0 while leaving ch1=77.
    for _ in range(10):
        mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=1,
                channels=_dmx_bytes({0: 80, 1: 77}),
                active_mask=_dmx_mask([0, 1]),
            )
        )
        mixer.flush_to_hardware()
    assert mixer.interlock_state == InterlockState.ARMED
    assert transport.latest_by_universe[1][0] == 0
    assert transport.latest_by_universe[1][1] == 77

    # Even if SafetyInterlock writes a non-zero safe_default (90) on HARD_STOP, OutputFilter runs AFTER
    # SafetyInterlock and must still keep blocked ch0 at 0 (never leaking past OutputFilter).
    rule_no_bo = _make_rule("r_safe", universe=1, start_channel=0, min_val=0.0, max_val=50.0, safe_default=90.0)
    rule_dummy = _make_rule("r_other", universe=1, start_channel=10, min_val=0.0, max_val=255.0, safe_default=0.0)
    rule_dummy2 = _make_rule("r_other2", universe=1, start_channel=11, min_val=0.0, max_val=255.0, safe_default=0.0)
    mixer.set_interlock_rules((rule_no_bo, rule_dummy, rule_dummy2))
    for _ in range(9):
        mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=1,
                channels=_dmx_bytes({0: 220, 1: 77}),
                active_mask=_dmx_mask([0, 1]),
            )
        )
        mixer.flush_to_hardware()
    assert transport.latest_by_universe[1][0] == 0
    assert transport.latest_by_universe[1][1] == 77


@pytest.mark.unit
@pytest.mark.parametrize(
    "backend_factory",
    [_make_python_mixer_backend, _make_native_mixer_backend],
    ids=["python", "native_rust"],
)
def test_r1_bug_core_01_arm_and_rules_dirty_known_universes_and_mid_batch_blackout(
    backend_factory: Callable[[], IMixerBackend],
) -> None:
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, backend=backend_factory())

    # Light up U1 (violating) and U2 (clean) and flush while DISARMED.
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 220}),
            active_mask=_dmx_mask([0]),
        )
    )
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=2,
            channels=_dmx_bytes({0: 150}),
            active_mask=_dmx_mask([0]),
        )
    )
    assert mixer.flush_to_hardware() == 2
    assert transport.latest_by_universe[1][0] == 220
    assert transport.latest_by_universe[2][0] == 150

    # Set rules & arm WITHOUT resubmitting layers: flush must immediately clamp U1 to 100!
    mixer.set_interlock_rules((_make_rule("r1", universe=1, start_channel=0, max_val=100.0),))
    mixer.arm_interlock()
    assert mixer.flush_to_hardware() >= 1
    assert transport.latest_by_universe[1][0] == 100
    assert transport.latest_by_universe[2][0] == 150

    # Drive 8 more violations on U1 ONLY (U2 is NOT dirty): on violation 9, global BLACKOUT latches
    # and MUST also zero U2 in the same flush!
    for _ in range(8):
        mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=1,
                channels=_dmx_bytes({0: 220}),
                active_mask=_dmx_mask([0]),
            )
        )
        mixer.flush_to_hardware()
    assert mixer.interlock_state == InterlockState.BLACKOUT
    assert transport.latest_by_universe[1] == bytes(DMX_CHANNELS_PER_UNIVERSE)
    assert transport.latest_by_universe[2] == bytes(DMX_CHANNELS_PER_UNIVERSE)


@pytest.mark.unit
def test_r1_bug_core_01_output_pacer_blackout_zeros_live_udp_and_keepalives() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.3)
    port = sock.getsockname()[1]

    mixer = wc.dmx.DmxMixerEngine()
    safety = wc.dmx.SafetyInterlockEngine()
    mixer.submit_layer("programmer", 1, _dmx_bytes({0: 210, 1: 144}), _dmx_mask([0, 1]))
    routes = [
        {
            "protocol": "Art-Net",
            "universe": 1,
            "target_ip": "127.0.0.1",
            "port": port,
            "output_mode": "unicast",
            "enabled": True,
            "keepalive_interval_s": 0.04,
        }
    ]
    pacer = wc.dmx.OutputPacer(hz=40.0)
    try:
        pacer.start(mixer, safety, json.dumps(routes))
        got_live = False
        deadline = time.monotonic() + 1.0
        while not got_live and time.monotonic() < deadline:
            pkt, _ = sock.recvfrom(2048)
            parsed = wc.dmx.parse_artnet_dmx(pkt)
            if parsed is not None and parsed[2][0] == 210 and parsed[2][1] == 144:
                got_live = True
        assert got_live

        # Trigger blackout on SafetyInterlockEngine directly without touching mixer.
        safety.trigger_blackout()
        zero_frames = 0
        deadline = time.monotonic() + 1.0
        while zero_frames < 2 and time.monotonic() < deadline:
            pkt, _ = sock.recvfrom(2048)
            parsed = wc.dmx.parse_artnet_dmx(pkt)
            if parsed is None:
                continue
            if parsed[2] == bytes(DMX_CHANNELS_PER_UNIVERSE):
                zero_frames += 1
            elif zero_frames > 0:
                pytest.fail(f"Stale non-zero keepalive resent during blackout: ch0={parsed[2][0]}")
        assert zero_frames >= 2
    finally:
        pacer.stop()
        sock.close()


# =============================================================================
# BUG-CORE-02: Multi-universe stuck-ON DMX & sparse active masks
# =============================================================================


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tl_factory", "mixer_factory"),
    [
        (_make_python_timeline_backend, _make_python_mixer_backend),
        (_make_native_timeline_backend, _make_native_mixer_backend),
    ],
    ids=["python", "native_rust"],
)
def test_r1_bug_core_02_multi_universe_release_and_live_programmer_preservation(
    tl_factory: Callable[[], ITimelineEvalBackend],
    mixer_factory: Callable[[], IMixerBackend],
) -> None:
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, backend=mixer_factory())
    tl_backend = tl_factory()

    clip_u1 = Clip(
        id="cl_u1",
        track_id="tr_1",
        clip_universes=(1,),
        active_channels_by_universe={1: (1,)},
        frames=(DmxFrame(universe=1, timestamp=0.0, data=_dmx_bytes({0: 180})),),
        timing=ClipTiming(start_time=0.0, duration=4.0, source_duration=4.0, hold_mode=HoldMode.NONE),
    )
    clip_u2 = Clip(
        id="cl_u2",
        track_id="tr_1",
        clip_universes=(2,),
        active_channels_by_universe={2: (6,)},
        frames=(DmxFrame(universe=2, timestamp=0.0, data=_dmx_bytes({5: 210})),),
        timing=ClipTiming(start_time=0.0, duration=2.0, source_duration=2.0, hold_mode=HoldMode.NONE),
    )
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="MultiUni"),
        tracks=(Track(id="tr_1", name="Jets", kind=TrackKind.DMX, universes=(1, 2), clips=(clip_u1, clip_u2)),),
    )

    playback = PlaybackService(mixer=mixer, backend=tl_backend)
    playback.load_project(doc)

    # Set live PROGRAMMER on U1 ch2 (idx 1) and FADER on U2 ch1 (idx 0): must NEVER be crushed by clips!
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({1: 155}),
            active_mask=_dmx_mask([1]),
        )
    )
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.FADER,
            universe=2,
            channels=_dmx_bytes({0: 99}),
            active_mask=_dmx_mask([0]),
        )
    )

    # 1) Playback path (`render_playback_at`): both universes active at t=1.0, then U2 ends at t=3.0.
    playback.render_playback_at(1.0, take_over=True, flush=True)
    assert transport.latest_by_universe[1][0] == 180
    assert transport.latest_by_universe[1][1] == 155  # Live PROGRAMMER preserved!
    assert transport.latest_by_universe[2][5] == 210
    assert transport.latest_by_universe[2][0] == 99  # Live FADER preserved!

    playback.render_playback_at(3.0, flush=True)
    assert transport.latest_by_universe[1][0] == 180
    assert transport.latest_by_universe[1][1] == 155
    assert transport.latest_by_universe[2][5] == 0  # U2 clip cleared (NOT stuck ON!)
    assert transport.latest_by_universe[2][0] == 99

    # 2) Preview/scrub path (`render_at`): same non-stuck-ON + live-layer preservation invariant!
    playback.render_at(1.0, flush=True)
    assert transport.latest_by_universe[2][5] == 210
    assert transport.latest_by_universe[2][0] == 99

    playback.render_at(3.0, flush=True)
    assert transport.latest_by_universe[1][0] == 180
    assert transport.latest_by_universe[2][5] == 0  # U2 preview cleared!
    assert transport.latest_by_universe[2][0] == 99


# =============================================================================
# BUG-CORE-03: mix_universe() must NOT drop pending dirty hardware frames
# =============================================================================


@pytest.mark.unit
@pytest.mark.parametrize(
    "backend_factory",
    [_make_python_mixer_backend, _make_native_mixer_backend],
    ids=["python", "native_rust"],
)
def test_r1_bug_core_03_mix_universe_keeps_dirty_flag_and_does_not_trip_interlock(
    backend_factory: Callable[[], IMixerBackend],
) -> None:
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, backend=backend_factory())
    mixer.set_interlock_rules((_make_rule("r_inspect", universe=1, start_channel=0, max_val=100.0, safe_default=15.0),))
    mixer.arm_interlock()

    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({0: 210}),
            active_mask=_dmx_mask([0]),
        )
    )

    # Calling mix_universe() repeatedly (UI monitor / recorder inspection) must NOT drop dirty flags
    # and must NOT advance stateful interlock violation counters into HARD_STOP/BLACKOUT.
    for _ in range(15):
        virt = mixer.mix_universe(1)
        assert virt.channels[0] == 210
    assert mixer.interlock_state == InterlockState.ARMED

    # Pending hardware frame must still be emitted by flush_to_hardware()!
    sent = mixer.flush_to_hardware()
    assert sent == 1
    assert transport.latest_by_universe[1][0] == 100


# =============================================================================
# BUG-CORE-04: PyWasapiCaptureSession::read_samples accepts optional max_samples
# =============================================================================


@pytest.mark.unit
def test_r1_bug_core_04_wasapi_read_samples_accepts_max_samples_arg() -> None:
    sig = inspect.signature(wc.io.WasapiCaptureSession.read_samples)
    assert "max_samples" in sig.parameters
    assert sig.parameters["max_samples"].default is None

    bytes_sig = inspect.signature(wc.io.WasapiCaptureSession.read_samples_bytes)
    assert "max_samples" in bytes_sig.parameters
    assert bytes_sig.parameters["max_samples"].default is None

    # If a loopback/capture audio device is present on this Windows host, verify live calls don't raise TypeError.
    devices = wc.io.enumerate_wasapi_devices()
    loopback_dev = next((d for d in devices if d.get("is_loopback_capable")), None)
    if loopback_dev is not None:
        try:
            sess = wc.io.WasapiCaptureSession(device_id=loopback_dev["id"], loopback=True)
        except OSError:
            return
        try:
            bounded = sess.read_samples(64)
            assert isinstance(bounded, list)
            assert len(bounded) <= 64
            all_samples = sess.read_samples()
            assert isinstance(all_samples, list)
            raw_bytes = sess.read_samples_bytes(32)
            assert isinstance(raw_bytes, bytes)
            assert len(raw_bytes) <= 32 * 4
        finally:
            sess.stop()


# =============================================================================
# BUG-CORE-05: Track/Clip commands mutate active program on multi-program shows
# =============================================================================


@pytest.mark.unit
def test_r1_bug_core_05_commands_mutate_active_program_on_multi_program_show() -> None:
    tr_a = Track(id="tr_a", name="Prog A Track")
    tr_b = Track(id="tr_b", name="Prog B Track")
    prog_a = TimelineProgram(id="prog_a", name="Song A", tracks=(tr_a,))
    prog_b = TimelineProgram(id="prog_b", name="Song B", tracks=(tr_b,))
    initial = ProjectDocument(
        metadata=ProjectMetadata(name="MultiProg", current_program_id="prog_b"),
        tracks=(tr_a,),  # Deliberately holds prog_a tracks at root while prog_b is active!
        programs=(prog_a, prog_b),
    )

    undo_svc = InMemoryUndoService()
    session = ProjectSession(initial_document=initial, undo_service=undo_svc)
    cmd_bus = CommandBus(session, undo_svc)

    # 1) UpsertTrackCommand adds new track to active prog_b without touching prog_a.
    tr_b2 = Track(id="tr_b2", name="Prog B Extra")
    cmd_bus.execute(UpsertTrackCommand(tr_b2))
    assert [t.id for t in get_document_tracks(session.document)] == ["tr_b", "tr_b2"]
    assert [t.id for t in session.document.programs[0].tracks] == ["tr_a"]
    assert [t.id for t in session.document.programs[1].tracks] == ["tr_b", "tr_b2"]

    # 2) UpsertClipCommand adds clip to tr_b inside active prog_b.
    clip_b = Clip(id="cl_b1", track_id="tr_b", timing=ClipTiming(start_time=1.0, duration=2.0))
    cmd_bus.execute(UpsertClipCommand("tr_b", clip_b))
    assert len(session.document.programs[1].tracks[0].clips) == 1
    assert session.document.programs[1].tracks[0].clips[0].id == "cl_b1"

    # 3) DeleteClipCommand removes clip from active prog_b.
    cmd_bus.execute(DeleteClipCommand("tr_b", "cl_b1"))
    assert session.document.programs[1].tracks[0].clips == ()

    # 4) DeleteTrackCommand removes tr_b2 from active prog_b; prog_a remains intact.
    cmd_bus.execute(DeleteTrackCommand("tr_b2"))
    assert [t.id for t in session.document.programs[1].tracks] == ["tr_b"]
    assert [t.id for t in session.document.programs[0].tracks] == ["tr_a"]

    # 5) Undo/redo roundtrip restores prog_b track cleanly.
    cmd_bus.undo()
    assert [t.id for t in session.document.programs[1].tracks] == ["tr_b", "tr_b2"]
    cmd_bus.redo()
    assert [t.id for t in session.document.programs[1].tracks] == ["tr_b"]


# =============================================================================
# BUG-CORE-06: NativeUndoService cursor sync + radix diff stride past index 16
# =============================================================================


@pytest.mark.unit
def test_r1_bug_core_06_native_undo_cursor_sync_and_radix_diff_indices() -> None:
    raw_store = wc.io.PersistentUndoStore(max_depth=32)
    undo_svc = NativeUndoService(max_depth=32, clock=FakeClock(), native_store=raw_store)

    d_a = ProjectDocument(metadata=ProjectMetadata(name="A"), revision=1)
    d_b = ProjectDocument(metadata=ProjectMetadata(name="B"), revision=2)
    d_c = ProjectDocument(metadata=ProjectMetadata(name="C"), revision=3)
    d_d = ProjectDocument(metadata=ProjectMetadata(name="D"), revision=4)

    ref_a = undo_svc.capture(d_a, label="A")
    ref_b = undo_svc.capture(d_b, label="B")
    undo_svc.capture(d_c, label="C")

    # Undo hits Python _doc_cache, yet Rust store cursor MUST rewind to B in lockstep!
    step_b = undo_svc.undo(d_c)
    assert step_b is not None
    assert step_b[0].metadata.name == "B"
    assert raw_store.current_snapshot_id() == ref_b.snapshot_id

    # Capturing branch D from B must truncate C in BOTH Python and Rust!
    ref_d = undo_svc.capture(d_d, label="D")
    assert len(raw_store) == 3
    assert raw_store.can_redo() is False
    assert raw_store.current_snapshot_id() == ref_d.snapshot_id

    # Subsequent undos must walk D -> B -> A (never seeing evicted branch C!).
    back_b = undo_svc.undo(d_d)
    assert back_b is not None
    assert back_b[0].metadata.name == "B"
    assert raw_store.current_snapshot_id() == ref_b.snapshot_id

    back_a = undo_svc.undo(d_b)
    assert back_a is not None
    assert back_a[0].metadata.name == "A"
    assert raw_store.current_snapshot_id() == ref_a.snapshot_id

    fwd_b = undo_svc.redo(d_a)
    assert fwd_b is not None
    assert fwd_b[0].metadata.name == "B"
    assert raw_store.current_snapshot_id() == ref_b.snapshot_id

    # Radix diff stride past RADIX_WIDTH=16 (2-level & 3-level trees): exact indices!
    diff_store = wc.io.PersistentUndoStore(max_depth=8)
    base_items = [{"id": f"fx_{i}", "universe": 1} for i in range(300)]
    edited_items = [dict(item) for item in base_items]
    edited_items[20]["universe"] = 7
    edited_items[99]["universe"] = 8
    edited_items[275]["universe"] = 9
    s0 = diff_store.capture_msgpack(msgspec.msgpack.encode({"fixtures": base_items}), "base")
    s1 = diff_store.capture_msgpack(msgspec.msgpack.encode({"fixtures": edited_items}), "edited")
    diff = diff_store.diff_snapshots(s0, s1)
    assert set(diff["modified"]) == {
        "fixtures[20].universe",
        "fixtures[99].universe",
        "fixtures[275].universe",
    }


# =============================================================================
# BUG-CORE-07: AppSettingsStore survives invalid settings.json fields
# =============================================================================


@pytest.mark.unit
def test_r1_bug_core_07_settings_store_salvages_valid_fields_without_crashing(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "dmx_output_ip": "10.20.30.40",
                "audio_device": "StudioIO",
                "visual_3d_mode": 999,
                "dmx_fps": -50.0,
                "interface_scale_percent": 42.0,
                "ui_mode": "invalid_mode",
                "backup_policy": {
                    "autosave_enabled": True,
                    "max_backups": -5,
                },
            }
        ),
        encoding="utf-8",
    )

    with caplog.at_level(logging.WARNING, logger="wubaiji.infrastructure.config.settings"):
        store = AppSettingsStore(settings_file)

    assert any("Invalid fields in settings file" in rec.message for rec in caplog.records)
    assert store.settings.dmx_output_ip == "10.20.30.40"
    assert store.settings.audio_device == "StudioIO"
    assert store.settings.backup_policy.autosave_enabled is True
    # Invalid fields fall back cleanly to safe defaults.
    assert store.settings.visual_3d_mode == Visual3DMode.FANTASY_AAA
    assert store.settings.dmx_fps == 40.0
    assert store.settings.interface_scale_percent == 0.0
    assert store.settings.backup_policy.max_backups == 10

    # Non-dict backup_policy also falls back cleanly on reload().
    settings_file.write_text(json.dumps({"dmx_nic": "192.168.1.10", "backup_policy": "corrupt"}), encoding="utf-8")
    reloaded = store.reload()
    assert reloaded.dmx_nic == "192.168.1.10"
    assert reloaded.backup_policy.max_backups == 10


# =============================================================================
# BUG-CORE-16: SafetyInterlock.set_rules() resets blackout_device_ratio to 0.5
# =============================================================================


@pytest.mark.unit
@pytest.mark.parametrize(
    "backend_factory",
    [_make_python_mixer_backend, _make_native_mixer_backend],
    ids=["python", "native_rust"],
)
def test_r1_bug_core_16_set_rules_resets_blackout_device_ratio_to_default(
    backend_factory: Callable[[], IMixerBackend],
) -> None:
    transport = FakeDmxTransport()
    mixer = LiveMixerService(transport=transport, backend=backend_factory())

    # First set 3 rules with custom ratio=1.0 (requires 3/3 hard stops).
    custom_rules = tuple(
        _make_rule(f"c{i}", universe=1, start_channel=i, max_val=100.0, blackout_ratio=1.0) for i in range(3)
    )
    mixer.set_interlock_rules(custom_rules)

    # Replace with 3 rules using default ratio=0.5 -> must reset ratio back to 0.5!
    default_rules = tuple(
        _make_rule(f"d{i}", universe=1, start_channel=i, max_val=100.0, blackout_ratio=0.5) for i in range(3)
    )
    mixer.set_interlock_rules(default_rules)
    mixer.arm_interlock()

    # Violate 2 of 3 devices (2/3 >= 0.5, < 1.0) for 9 frames -> MUST latch BLACKOUT.
    for _ in range(9):
        mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=1,
                channels=_dmx_bytes({0: 220, 1: 220, 2: 50}),
                active_mask=_dmx_mask([0, 1, 2]),
            )
        )
        mixer.flush_to_hardware()
    assert mixer.interlock_state == InterlockState.BLACKOUT


# =============================================================================
# BUG-DX12-08: configure_viewport allows minimized 0x0 viewport
# =============================================================================


@pytest.mark.unit
def test_r1_bug_dx12_08_configure_viewport_allows_minimized_zero_size() -> None:
    host = Dx12Render3DHost(headless=True)
    host.configure_viewport(0, 0, 1.0, visible=False)
    host.close()

    if not _DX12_DLL_PATH.exists():
        return

    sess = wc.dx12.Dx12SessionBridge(
        str(_DX12_DLL_PATH),
        width=320,
        height=180,
        headless=True,
        prefer_warp=True,
    )
    try:
        sess.configure_viewport(0, 0, 1.0, False)
        sess.configure_viewport(320, 0, 1.0, False)
        sess.configure_viewport(0, 180, 1.0, False)
        with pytest.raises(ValueError, match="dpi_scale"):
            sess.configure_viewport(0, 0, 0.0, False)
    finally:
        sess.close()
