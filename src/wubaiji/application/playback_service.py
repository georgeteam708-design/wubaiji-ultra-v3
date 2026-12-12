"""Headless PlaybackService & BakeService implementing IPlaybackService & IBakeService.

Strictly Qt-free, zero global singletons.
Enforces exact #44 parity invariants:
  - `render_at(pos)` writes to `DmxLayerId.CLIP_PREVIEW`
  - `render_playback_at(pos)` writes to `DmxLayerId.CLIP_PLAYBACK` without refreshing
    the clip LTP takeover timestamp on every tick (only on play-start / seek)
  - Proportional compression of parallel wing spans exceeding `clip.duration`
  - Loop region wrapping, timeline markers, throttled UI snapshots, SNTC 16B UDP 8405
    preview clock sync, and programme visual clock push to `IRender3DHost`.
"""

from __future__ import annotations

import hashlib
import math
import struct
import threading
from collections.abc import Callable, Sequence
from typing import Final, Protocol, runtime_checkable

import msgspec

from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    FULL_ACTIVE_MASK_BYTES,
    ZERO_UNIVERSE_BYTES,
    ChannelFilterRule,
    DmxMixRequest,
    DmxUniverseFrame,
    SafetyInterlockRule,
    TimecodeFrame,
)
from wubaiji.domain.enums import (
    ClipRunMode,
    DmxLayerId,
    HoldMode,
    PlaybackState,
    TimecodeRate,
    TrackKind,
)
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, LoopRegion, TimelineMarker, Track
from wubaiji.ports.services import (
    BakeRequest,
    BakeResult,
    IAudioEngine,
    IClock,
    IEventBus,
    IRender3DHost,
    PlaybackTelemetry,
)

from .live_mixer_service import (
    LiveMixerService,
    SafetyInterlockProcessor,
    build_grand_master_lut,
)

SNTC_MAGIC: Final[bytes] = b"SNTC"
SNTC_STATE_STOP: Final[int] = 0
SNTC_STATE_PLAY: Final[int] = 1
SNTC_STATE_JUMP: Final[int] = 2
SNTC_DEFAULT_SENDER_ID: Final[bytes] = b"WBJU"

TOPIC_PLAYBACK_STATE: Final[str] = "playback.state_changed"
TOPIC_PLAYBACK_TELEMETRY: Final[str] = "playback.telemetry"
TOPIC_PLAYBACK_UI_SNAPSHOT: Final[str] = "playback.ui_snapshot"
TOPIC_PLAYBACK_MARKER_REACHED: Final[str] = "playback.marker_reached"
TOPIC_PLAYBACK_SNTC_PACKET: Final[str] = "playback.sntc_packet"


def encode_sntc_packet(
    seconds: float,
    fps: float = 25.0,
    *,
    state: int = SNTC_STATE_PLAY,
    sender_id: bytes = SNTC_DEFAULT_SENDER_ID,
) -> bytes:
    """Encode exact 16-byte Pangolin BEYOND SNTC UDP 8405 datagram (#44 wire parity).

    Layout: `b"SNTC"(4) + fps(1) + h(1) + m(1) + s(1) + f(1) + state(1) + sender_id(4) + sum16_be(2)`.
    """
    if not math.isfinite(seconds) or seconds < 0.0:
        raise ValueError(f"SNTC seconds must be finite and non-negative, got {seconds}")
    fps_int = round(fps)
    if not 1 <= fps_int <= 255 or abs(float(fps_int) - fps) > 1e-6:
        raise ValueError(f"SNTC fps must be an integer in 1..255, got {fps}")
    if state not in (SNTC_STATE_STOP, SNTC_STATE_PLAY, SNTC_STATE_JUMP):
        raise ValueError(f"Invalid SNTC state: {state}")
    if len(sender_id) != 4:
        raise ValueError("SNTC sender_id must be exactly 4 bytes")

    max_frames = 24 * 3600 * fps_int
    frame_number = math.floor(seconds * fps_int + 1e-9)
    if frame_number >= max_frames:
        raise ValueError(f"SNTC timestamp {seconds}s exceeds 24-hour range at {fps_int} fps")

    whole_seconds, frame = divmod(frame_number, fps_int)
    hours, rem = divmod(whole_seconds, 3600)
    minutes, sec = divmod(rem, 60)

    header = struct.pack(
        "!4sBBBBBB4s",
        SNTC_MAGIC,
        fps_int,
        hours,
        minutes,
        sec,
        frame,
        state,
        sender_id,
    )
    checksum = sum(header) & 0xFFFF
    return header + struct.pack("!H", checksum)


def seconds_to_timecode(seconds: float, fps: float = 25.0) -> TimecodeFrame:
    """Convert non-negative seconds into a valid `TimecodeFrame`."""
    pos = max(0.0, float(seconds))
    fps_int = round(fps)
    if fps_int == 24:
        rate = TimecodeRate.FPS_24
        nominal = 24
    elif fps_int == 30:
        rate = TimecodeRate.FPS_30
        nominal = 30
    else:
        rate = TimecodeRate.FPS_25
        nominal = 25
    total_frames = math.floor(pos * nominal + 1e-9)
    whole_s, frm = divmod(total_frames, nominal)
    hours, rem = divmod(whole_s, 3600)
    minutes, sec = divmod(rem, 60)
    return TimecodeFrame(
        hours=hours % 24,
        minutes=minutes,
        seconds=sec,
        frames=frm,
        rate=rate,
    )


def compress_wing_spans(
    clip_duration: float,
    delay_in: float,
    fade_in: float,
    delay_out: float,
    fade_out: float,
) -> tuple[float, float, float, float]:
    """Proportional wing-span compression when fade/delay wings exceed `clip_duration` (#44 parity)."""
    dur = max(0.0, float(clip_duration))
    di = max(0.0, float(delay_in))
    fi = max(0.0, float(fade_in))
    do = max(0.0, float(delay_out))
    fo = max(0.0, float(fade_out))
    if dur <= 0.0:
        return (0.0, 0.0, 0.0, 0.0)

    in_span = di + fi
    out_span = do + fo
    if in_span > dur:
        scale_in = dur / in_span
        di *= scale_in
        fi *= scale_in
        in_span = dur
    if out_span > dur:
        scale_out = dur / out_span
        do *= scale_out
        fo *= scale_out
        out_span = dur
    total = in_span + out_span
    if total > dur:
        scale = dur / total
        di *= scale
        fi *= scale
        do *= scale
        fo *= scale
    return (di, fi, do, fo)


@runtime_checkable
class ITimelineEvalBackend(Protocol):
    """Pluggable deterministic timeline evaluation backend (pure Python or `_wubaiji_core.timeline`)."""

    def load_document(self, document: ProjectDocument) -> None: ...

    def reset_consumption(self) -> None: ...

    def evaluate_at(self, position_s: float) -> dict[int, tuple[bytes, bytes]]:
        """Return `{universe: (channels_512b, active_mask_512b)}`."""
        ...

    def bake_range(
        self,
        start_s: float,
        end_s: float,
        sample_rate_hz: float,
        universes: Sequence[int] | None = None,
    ) -> tuple[dict[int, tuple[bytes, ...]], str]: ...


class PurePythonTimelineBackend:
    """Deterministic pure-Python timeline evaluator with hold_mode, fades, wing compression & curve parity."""

    def __init__(self) -> None:
        self._document: ProjectDocument = ProjectDocument()
        self._consumed_holds: dict[tuple[str, int], set[int]] = {}
        self._last_eval_pos: float | None = None

    def load_document(self, document: ProjectDocument) -> None:
        self._document = document
        self.reset_consumption()

    def reset_consumption(self) -> None:
        self._consumed_holds.clear()
        self._last_eval_pos = None

    def _active_dmx_tracks(self) -> tuple[Track, ...]:
        active_prog = self._document.active_program()
        tracks = active_prog.tracks if active_prog is not None else self._document.tracks
        dmx_tracks = [tr for tr in tracks if tr.kind == TrackKind.DMX and not tr.is_folder and not tr.is_audio_mod]
        any_solo = any(tr.solo for tr in dmx_tracks)
        out: list[Track] = []
        for tr in dmx_tracks:
            if tr.muted:
                continue
            if any_solo and not tr.solo:
                continue
            out.append(tr)
        return tuple(out)

    @staticmethod
    def _sample_clip_frames(clip: Clip, universe: int, local_t: float) -> bytes | None:
        uni_frames = [f for f in clip.frames if f.universe == universe]
        if not uni_frames:
            return None
        if len(uni_frames) == 1:
            return uni_frames[0].data

        # Map local_t by playback_rate & run_mode
        src_dur = clip.timing.source_duration if clip.timing.source_duration > 0.0 else uni_frames[-1].timestamp
        if src_dur <= 0.0:
            return uni_frames[-1].data

        scaled = max(0.0, local_t) * clip.timing.playback_rate
        run_mode = clip.timing.run_mode
        if run_mode == ClipRunMode.REVERSE:
            t_src = max(0.0, src_dur - min(scaled, src_dur))
        elif run_mode == ClipRunMode.PINGPONG:
            cycle = scaled % (2.0 * src_dur)
            t_src = cycle if cycle <= src_dur else (2.0 * src_dur - cycle)
        elif run_mode == ClipRunMode.LOOP:
            t_src = scaled % src_dur
        else:
            t_src = min(scaled, src_dur)

        if t_src <= uni_frames[0].timestamp:
            return uni_frames[0].data
        if t_src >= uni_frames[-1].timestamp:
            return uni_frames[-1].data

        lo = 0
        hi = len(uni_frames) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if uni_frames[mid].timestamp <= t_src:
                lo = mid
            else:
                hi = mid
        f0 = uni_frames[lo]
        f1 = uni_frames[hi]
        dt = f1.timestamp - f0.timestamp
        if dt <= 1e-12:
            return f1.data
        alpha = max(0.0, min(1.0, (t_src - f0.timestamp) / dt))
        out = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        d0 = f0.data
        d1 = f1.data
        for i in range(DMX_CHANNELS_PER_UNIVERSE):
            out[i] = max(0, min(255, round(d0[i] + (d1[i] - d0[i]) * alpha)))
        return bytes(out)

    @staticmethod
    def _clip_envelope_gain(clip: Clip, local_t: float) -> float:
        dur = clip.duration
        if dur <= 0.0:
            return 1.0
        _di, fi, _do, fo = compress_wing_spans(
            dur,
            clip.sequential.seq_delay_in,
            clip.fade.fade_in,
            clip.sequential.seq_delay_out,
            clip.fade.fade_out,
        )
        gain = 1.0
        if fi > 0.0 and local_t < fi:
            gain = min(gain, max(0.0, local_t / fi))
        if fo > 0.0 and (dur - local_t) < fo:
            gain = min(gain, max(0.0, (dur - local_t) / fo))
        return gain

    @staticmethod
    def _clip_active_channels(clip: Clip, track: Track, universe: int) -> tuple[int, ...]:
        explicit = clip.active_channels_by_universe.get(universe)
        filt: ChannelFilterRule = track.filter_for_universe(universe)
        if explicit is not None:
            if not filt.is_empty():
                allowed = set(filt.channels)
                return tuple(ch for ch in explicit if ch in allowed)
            return explicit
        if not filt.is_empty():
            return filt.channels
        return tuple(range(1, DMX_CHANNELS_PER_UNIVERSE + 1))

    def evaluate_at(self, position_s: float) -> dict[int, tuple[bytes, bytes]]:
        pos = max(0.0, float(position_s))
        if self._last_eval_pos is not None and pos + 1e-9 < self._last_eval_pos:
            self._consumed_holds.clear()
        self._last_eval_pos = pos

        tracks = self._active_dmx_tracks()
        buf_by_uni: dict[int, bytearray] = {}
        mask_by_uni: dict[int, bytearray] = {}

        for track in tracks:
            ordered_clips = sorted(track.clips, key=lambda c: (c.start_time, c.id))
            # Determine active or held clips at `pos`
            for clip_idx, clip in enumerate(ordered_clips):
                start = clip.start_time
                end = clip.end_time
                is_inside = start <= pos <= end if clip.duration > 0.0 else abs(pos - start) <= 1e-9
                is_held = not is_inside and pos > end and clip.timing.hold_mode != HoldMode.NONE
                if not is_inside and not is_held:
                    continue

                local_t = clip.duration if is_held else max(0.0, pos - start)

                gain = 1.0 if is_held else self._clip_envelope_gain(clip, local_t)
                curve = clip.post.curve
                universes = clip.clip_universes or track.universes or (1,)

                for uni in universes:
                    raw = self._sample_clip_frames(clip, uni, local_t)
                    if raw is None:
                        continue
                    channels = self._clip_active_channels(clip, track, uni)
                    if not channels:
                        continue

                    consumed_key = (clip.id, uni)
                    if is_inside:
                        # Mark channels as taken over from earlier held clips on the same track/universe.
                        for prev_clip in ordered_clips[:clip_idx]:
                            if prev_clip.timing.hold_mode != HoldMode.NONE:
                                self._consumed_holds.setdefault((prev_clip.id, uni), set()).update(channels)
                    else:
                        consumed = self._consumed_holds.get(consumed_key)
                        if consumed:
                            channels = tuple(ch for ch in channels if ch not in consumed)
                            if not channels:
                                continue

                    dst = buf_by_uni.setdefault(uni, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                    msk = mask_by_uni.setdefault(uni, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                    for ch1 in channels:
                        idx = ch1 - 1
                        val = float(raw[idx])
                        if curve is not None:
                            val = curve.evaluate(val)
                        if gain < 1.0:
                            val *= gain
                        dst[idx] = max(0, min(255, round(val)))
                        msk[idx] = 1

        return {uni: (bytes(buf_by_uni[uni]), bytes(mask_by_uni[uni])) for uni in sorted(buf_by_uni)}

    def bake_range(
        self,
        start_s: float,
        end_s: float,
        sample_rate_hz: float,
        universes: Sequence[int] | None = None,
    ) -> tuple[dict[int, tuple[bytes, ...]], str]:
        if sample_rate_hz <= 0.0 or not math.isfinite(sample_rate_hz):
            raise ValueError(f"sample_rate_hz must be positive finite, got {sample_rate_hz}")
        start = max(0.0, float(start_s))
        end = max(start, float(end_s))
        total_steps = max(1, math.floor((end - start) * sample_rate_hz + 1e-9) + 1)
        requested_unis = tuple(sorted({int(u) for u in universes})) if universes else ()

        self.reset_consumption()
        raw_frames: list[dict[int, bytes]] = []
        seen_unis: set[int] = set(requested_unis)
        for step in range(total_steps):
            t = start + (step / sample_rate_hz)
            if t > end:
                t = end
            evaluated = self.evaluate_at(t)
            step_map: dict[int, bytes] = {}
            for uni, (data, _mask) in evaluated.items():
                if requested_unis and uni not in requested_unis:
                    continue
                seen_unis.add(uni)
                step_map[uni] = data
            raw_frames.append(step_map)

        ordered_unis = tuple(sorted(seen_unis))
        by_uni: dict[int, tuple[bytes, ...]] = {}
        hasher = hashlib.sha256()
        for uni in ordered_unis:
            seq = tuple(frame_map.get(uni, ZERO_UNIVERSE_BYTES) for frame_map in raw_frames)
            by_uni[uni] = seq
            hasher.update(struct.pack("<II", uni, len(seq)))
            for blob in seq:
                hasher.update(blob)
        return by_uni, hasher.hexdigest()


class PlaybackUiSnapshot(msgspec.Struct, frozen=True):
    """Throttled read-only snapshot published to UI views (never drives DMX)."""

    telemetry: PlaybackTelemetry
    active_universes: tuple[int, ...] = ()
    active_programme_id: str = ""
    current_marker: TimelineMarker | None = None


def _valid_loop(loop: LoopRegion | None) -> LoopRegion | None:
    if loop is None or not 0.0 <= loop.start < loop.end < math.inf:
        return None
    return loop


class PlaybackService:
    """Headless `IPlaybackService` coordinating timeline evaluation, mixer layers, SNTC & 3D clocks."""

    def __init__(
        self,
        *,
        mixer: LiveMixerService | None = None,
        render_host: IRender3DHost | None = None,
        audio_engine: IAudioEngine | None = None,
        event_bus: IEventBus | None = None,
        clock: IClock | None = None,
        backend: ITimelineEvalBackend | None = None,
        sntc_sink: Callable[[bytes], None] | None = None,
        scene_token: str = "main",
        ui_snapshot_interval_s: float = 1.0 / 30.0,
    ) -> None:
        self._lock = threading.RLock()
        self._mixer = mixer
        self._render_host = render_host
        self._audio = audio_engine
        self._event_bus = event_bus
        self._clock = clock
        self._backend: ITimelineEvalBackend = backend if backend is not None else PurePythonTimelineBackend()
        self._sntc_sink = sntc_sink
        self._scene_token = scene_token
        self._ui_snapshot_interval_s = max(0.0, float(ui_snapshot_interval_s))

        self._document: ProjectDocument = ProjectDocument()
        self._state: PlaybackState = PlaybackState.IDLE
        self._position_s: float = 0.0
        self._duration_s: float = 0.0
        self._project_loop: LoopRegion | None = None
        self._tick_index: int = 0
        self._sequence: int = 0
        self._pending_takeover: bool = False
        self._pending_is_cut: bool = False
        self._last_ui_publish_mono_s: float = -1e9
        self._sntc_enabled: bool = False
        self._sntc_sender_id: bytes = SNTC_DEFAULT_SENDER_ID
        self._last_sntc_packet: bytes | None = None
        self._active_preview_unis: set[int] = set()
        self._active_playback_unis: set[int] = set()

    @property
    def sntc_enabled(self) -> bool:
        with self._lock:
            return self._sntc_enabled

    @property
    def last_sntc_packet(self) -> bytes | None:
        with self._lock:
            return self._last_sntc_packet

    def set_sntc_enabled(self, enabled: bool, *, sender_id: bytes | None = None) -> None:
        with self._lock:
            self._sntc_enabled = bool(enabled)
            if sender_id is not None:
                if len(sender_id) != 4:
                    raise ValueError("SNTC sender_id must be 4 bytes")
                self._sntc_sender_id = sender_id

    def set_sntc_sink(self, sink: Callable[[bytes], None] | None) -> None:
        with self._lock:
            self._sntc_sink = sink

    @staticmethod
    def compute_duration(document: ProjectDocument) -> float:
        active_prog = document.active_program()
        tracks = active_prog.tracks if active_prog is not None else document.tracks
        max_end = 0.0
        for tr in tracks:
            for cl in tr.clips:
                end = cl.end_time
                if max_end < end < math.inf:
                    max_end = end
        for mk in document.markers:
            if max_end < mk.t < math.inf:
                max_end = mk.t
        loop = _valid_loop(document.loop)
        if loop is not None and max_end < loop.end:
            max_end = loop.end
        return max_end

    def load_project(self, document: ProjectDocument) -> None:
        with self._lock:
            self._document = document
            loop = _valid_loop(document.loop)
            self._project_loop = loop if loop is not None and loop.enabled else None
            self._duration_s = self.compute_duration(document)
            self._backend.load_document(document)

    def markers(self) -> tuple[TimelineMarker, ...]:
        with self._lock:
            return tuple(sorted(self._document.markers, key=lambda m: (m.t, m.text)))

    def next_marker(self, from_s: float | None = None) -> TimelineMarker | None:
        pos = self._position_s if from_s is None else float(from_s)
        for mk in self.markers():
            if mk.t > pos + 1e-6:
                return mk
        return None

    def previous_marker(self, from_s: float | None = None) -> TimelineMarker | None:
        pos = self._position_s if from_s is None else float(from_s)
        prev: TimelineMarker | None = None
        for mk in self.markers():
            if mk.t < pos - 1e-6:
                prev = mk
            else:
                break
        return prev

    def jump_to_marker(self, marker_index: int) -> TimelineMarker:
        all_markers = self.markers()
        if not 0 <= marker_index < len(all_markers):
            raise IndexError(f"Marker index {marker_index} out of range (0..{len(all_markers)})")
        target = all_markers[marker_index]
        self.seek(target.t)
        return target

    def _current_marker(self, pos_s: float) -> TimelineMarker | None:
        active: TimelineMarker | None = None
        for mk in self._document.markers:
            if mk.t <= pos_s + 1e-6:
                active = mk
        return active

    def _now_mono_s(self) -> float:
        return self._clock.monotonic_s() if self._clock is not None else (self._tick_index / 40.0)

    def _now_us(self) -> int:
        return self._clock.monotonic_us() if self._clock is not None else round(self._position_s * 1_000_000.0)

    def _build_telemetry_locked(self) -> PlaybackTelemetry:
        return PlaybackTelemetry(
            state=self._state,
            position_s=self._position_s,
            authored_s=self._position_s,
            duration_s=self._duration_s,
            tick_index=self._tick_index,
            sequence=self._sequence,
            timecode=seconds_to_timecode(self._position_s, self._document.metadata.timecode_fps),
            loop_enabled=self._project_loop is not None,
        )

    def telemetry(self) -> PlaybackTelemetry:
        with self._lock:
            return self._build_telemetry_locked()

    def evaluate_at(self, position_s: float) -> dict[int, DmxUniverseFrame]:
        """Pure deterministic evaluation returning `{universe: DmxUniverseFrame}` without side effects."""
        with self._lock:
            raw = self._backend.evaluate_at(position_s)
            ts = self._now_us()
        return {
            uni: DmxUniverseFrame(
                universe=uni,
                channels=channels,
                active_mask=mask,
                revision=0,
                timestamp_us=ts,
            )
            for uni, (channels, mask) in raw.items()
        }

    def render_at(self, position_s: float, *, flush: bool = False) -> dict[int, DmxUniverseFrame]:
        """Scrub / preview render writing strictly to `DmxLayerId.CLIP_PREVIEW` (#44 parity)."""
        pos = max(0.0, float(position_s))
        with self._lock:
            raw = self._backend.evaluate_at(pos)
            self._sequence += 1
            seq = self._sequence
            ts = self._now_us()
            mixer = self._mixer
            playing = self._state == PlaybackState.PLAYING
            cur_unis = set(raw.keys())
            stale_preview_unis = sorted(self._active_preview_unis - cur_unis)
            self._active_preview_unis = cur_unis
            if not playing:
                self._active_playback_unis.clear()

        frames: dict[int, DmxUniverseFrame] = {}
        if mixer is not None:
            if not playing:
                mixer.clear_layer(DmxLayerId.CLIP_PLAYBACK, None)
            if not raw:
                mixer.clear_layer(DmxLayerId.CLIP_PREVIEW, None)
            else:
                for stale_uni in stale_preview_unis:
                    mixer.clear_layer(DmxLayerId.CLIP_PREVIEW, stale_uni)
            for uni, (channels, mask) in raw.items():
                mixer.notify_clip_takeover(uni, mask)
                mixer.submit_layer(
                    DmxMixRequest(
                        layer=DmxLayerId.CLIP_PREVIEW,
                        universe=uni,
                        channels=channels,
                        active_mask=mask,
                        source_id="playback.preview",
                        timestamp_us=ts,
                    )
                )
            if flush:
                mixer.flush_to_hardware()

        for uni, (channels, mask) in raw.items():
            frames[uni] = DmxUniverseFrame(
                universe=uni,
                channels=channels,
                active_mask=mask,
                revision=seq,
                timestamp_us=ts,
            )
        return frames

    def render_playback_at(
        self,
        position_s: float,
        *,
        take_over: bool = False,
        flush: bool = False,
    ) -> dict[int, DmxUniverseFrame]:
        """Playback render writing strictly to `DmxLayerId.CLIP_PLAYBACK` (#44 parity).

        CRITICAL INVARIANT: `notify_clip_takeover` is invoked ONLY when `take_over=True`
        (initial play start or seek), NEVER refreshed on normal sequential playback ticks!
        """
        pos = max(0.0, float(position_s))
        with self._lock:
            raw = self._backend.evaluate_at(pos)
            self._sequence += 1
            seq = self._sequence
            ts = self._now_us()
            mixer = self._mixer
            cur_unis = set(raw.keys())
            stale_playback_unis = sorted(self._active_playback_unis - cur_unis)
            self._active_playback_unis = cur_unis
            self._active_preview_unis.clear()

        frames: dict[int, DmxUniverseFrame] = {}
        if mixer is not None:
            mixer.clear_layer(DmxLayerId.CLIP_PREVIEW, None)
            if not raw:
                mixer.clear_layer(DmxLayerId.CLIP_PLAYBACK, None)
            else:
                for stale_uni in stale_playback_unis:
                    mixer.clear_layer(DmxLayerId.CLIP_PLAYBACK, stale_uni)
            for uni, (channels, mask) in raw.items():
                if take_over:
                    mixer.notify_clip_takeover(uni, mask)
                mixer.submit_layer(
                    DmxMixRequest(
                        layer=DmxLayerId.CLIP_PLAYBACK,
                        universe=uni,
                        channels=channels,
                        active_mask=mask,
                        source_id="playback.live",
                        timestamp_us=ts,
                    )
                )
            if flush:
                mixer.flush_to_hardware()

        for uni, (channels, mask) in raw.items():
            frames[uni] = DmxUniverseFrame(
                universe=uni,
                channels=channels,
                active_mask=mask,
                revision=seq,
                timestamp_us=ts,
            )
        return frames

    def _emit_sntc(self, position_s: float, state: int) -> bytes | None:
        with self._lock:
            if not self._sntc_enabled:
                return None
            fps = self._document.metadata.timecode_fps or 25.0
            sender = self._sntc_sender_id
            sink = self._sntc_sink
            bus = self._event_bus
        pkt = encode_sntc_packet(position_s, fps, state=state, sender_id=sender)
        with self._lock:
            self._last_sntc_packet = pkt
        if sink is not None:
            sink(pkt)
        if bus is not None:
            bus.publish(TOPIC_PLAYBACK_SNTC_PACKET, pkt)
        return pkt

    def _push_to_render3d(
        self,
        frames: dict[int, DmxUniverseFrame],
        *,
        is_cut: bool,
    ) -> None:
        with self._lock:
            host = self._render_host
            if host is None or not host.is_ready:
                return
            token = self._scene_token
            pos_s = self._position_s
            playing = self._state == PlaybackState.PLAYING
            tick = self._tick_index
            seq = self._sequence
            prog = self._document.active_program()
            prog_id = prog.id if prog is not None else self._document.metadata.current_program_id
            doc_rev = self._document.revision

        if frames:
            host.push_dmx_universes(
                token,
                tuple(frames.values()),
                tick=tick,
                sequence=seq,
                seconds=pos_s,
                authored_seconds=pos_s,
                playing=playing,
                is_cut=is_cut,
            )
        host.publish_programme_clock(
            token,
            prog_id,
            doc_rev,
            round(pos_s * 1_000_000.0),
            playing=playing,
        )

    def _publish_ui_snapshot(
        self,
        active_universes: tuple[int, ...],
        *,
        force: bool = False,
    ) -> None:
        with self._lock:
            bus = self._event_bus
            if bus is None:
                return
            now = self._now_mono_s()
            if not force and (now - self._last_ui_publish_mono_s) < self._ui_snapshot_interval_s:
                return
            self._last_ui_publish_mono_s = now
            telem = self._build_telemetry_locked()
            prog = self._document.active_program()
            prog_id = prog.id if prog is not None else self._document.metadata.current_program_id
            marker = self._current_marker(self._position_s)

        bus.publish(TOPIC_PLAYBACK_TELEMETRY, telem)
        bus.publish(
            TOPIC_PLAYBACK_UI_SNAPSHOT,
            PlaybackUiSnapshot(
                telemetry=telem,
                active_universes=active_universes,
                active_programme_id=prog_id,
                current_marker=marker,
            ),
        )

    def play(self, *, start_time_s: float | None = None) -> None:
        with self._lock:
            if start_time_s is not None:
                self._position_s = max(0.0, float(start_time_s))
                self._backend.reset_consumption()
            self._state = PlaybackState.PLAYING
            self._pending_takeover = True
            self._pending_is_cut = start_time_s is not None
            pos = self._position_s
            audio = self._audio
            bus = self._event_bus

        if audio is not None:
            audio.play(pos)
        frames = self.render_playback_at(pos, take_over=True)
        with self._lock:
            self._pending_takeover = False
            is_cut = self._pending_is_cut
            self._pending_is_cut = False
        self._push_to_render3d(frames, is_cut=is_cut)
        self._emit_sntc(pos, SNTC_STATE_PLAY)
        if bus is not None:
            bus.publish(TOPIC_PLAYBACK_STATE, PlaybackState.PLAYING)
        self._publish_ui_snapshot(tuple(sorted(frames.keys())), force=True)

    def pause(self) -> None:
        with self._lock:
            self._state = PlaybackState.PAUSED
            pos = self._position_s
            audio = self._audio
            bus = self._event_bus

        if audio is not None:
            audio.pause()
        self._push_to_render3d({}, is_cut=False)
        self._emit_sntc(pos, SNTC_STATE_STOP)
        if bus is not None:
            bus.publish(TOPIC_PLAYBACK_STATE, PlaybackState.PAUSED)
        self._publish_ui_snapshot((), force=True)

    def stop(self) -> None:
        with self._lock:
            self._state = PlaybackState.IDLE
            self._position_s = 0.0
            self._pending_takeover = False
            self._pending_is_cut = True
            self._backend.reset_consumption()
            self._active_preview_unis.clear()
            self._active_playback_unis.clear()
            mixer = self._mixer
            audio = self._audio
            bus = self._event_bus

        if audio is not None:
            audio.stop()
        if mixer is not None:
            mixer.clear_layer(DmxLayerId.CLIP_PLAYBACK, None)
            mixer.clear_layer(DmxLayerId.CLIP_PREVIEW, None)
        self._push_to_render3d({}, is_cut=True)
        self._emit_sntc(0.0, SNTC_STATE_STOP)
        if bus is not None:
            bus.publish(TOPIC_PLAYBACK_STATE, PlaybackState.IDLE)
        self._publish_ui_snapshot((), force=True)

    def seek(self, position_s: float) -> None:
        pos = max(0.0, float(position_s))
        with self._lock:
            self._position_s = pos
            self._backend.reset_consumption()
            self._pending_takeover = True
            self._pending_is_cut = True
            playing = self._state == PlaybackState.PLAYING
            audio = self._audio

        if audio is not None:
            audio.seek(pos)
        if playing:
            frames = self.render_playback_at(pos, take_over=True)
            with self._lock:
                self._pending_takeover = False
                self._pending_is_cut = False
        else:
            frames = self.render_at(pos)
            with self._lock:
                self._pending_is_cut = False

        self._push_to_render3d(frames, is_cut=True)
        self._emit_sntc(pos, SNTC_STATE_JUMP)
        self._publish_ui_snapshot(tuple(sorted(frames.keys())), force=True)

    def step_tick(self, dt_s: float) -> dict[int, DmxUniverseFrame]:
        """Advance playback by `dt_s`, honoring LoopRegion, markers, SNTC & 3D clocks."""
        if dt_s < 0.0 or not math.isfinite(dt_s):
            raise ValueError(f"dt_s must be finite and non-negative, got {dt_s}")

        with self._lock:
            if self._state != PlaybackState.PLAYING:
                return {}
            prev_pos = self._position_s
            next_pos = prev_pos + float(dt_s)
            wrapped = False
            loop = self._project_loop
            if loop is not None and next_pos >= loop.end:
                span = loop.end - loop.start
                next_pos = loop.start + ((next_pos - loop.start) % span)
                self._backend.reset_consumption()
                wrapped = True
            self._position_s = next_pos
            self._tick_index += 1
            take_over = self._pending_takeover or wrapped
            is_cut = self._pending_is_cut or wrapped
            self._pending_takeover = False
            self._pending_is_cut = False
            crossed_markers = [] if wrapped else [mk for mk in self._document.markers if prev_pos < mk.t <= next_pos]
            audio = self._audio
            bus = self._event_bus

        if wrapped and audio is not None:
            audio.seek(next_pos)
        # Playback ticks do NOT refresh takeover timestamp unless play-start/seek/loop-wrap.
        frames = self.render_playback_at(next_pos, take_over=take_over)
        self._push_to_render3d(frames, is_cut=is_cut)
        self._emit_sntc(next_pos, SNTC_STATE_JUMP if wrapped else SNTC_STATE_PLAY)

        if bus is not None:
            for mk in crossed_markers:
                bus.publish(TOPIC_PLAYBACK_MARKER_REACHED, mk)
        self._publish_ui_snapshot(tuple(sorted(frames.keys())), force=False)
        return frames


class BakeService:
    """Deterministic offline `IBakeService` producing frame batches + SHA-256 digests."""

    def __init__(
        self,
        *,
        backend_factory: Callable[[], ITimelineEvalBackend] | None = None,
        interlock_rules: Sequence[SafetyInterlockRule] = (),
    ) -> None:
        self._backend_factory = backend_factory or PurePythonTimelineBackend
        self._default_interlock_rules = tuple(interlock_rules)

    def bake(
        self,
        document: ProjectDocument,
        request: BakeRequest,
        *,
        on_progress: Callable[[float], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> BakeResult:
        if request.sample_rate_hz <= 0.0 or not math.isfinite(request.sample_rate_hz):
            raise ValueError(f"sample_rate_hz must be positive finite, got {request.sample_rate_hz}")

        doc = document
        if request.program_id and request.program_id != document.metadata.current_program_id:
            doc = msgspec.structs.replace(
                document,
                metadata=msgspec.structs.replace(document.metadata, current_program_id=request.program_id),
            )

        start = max(0.0, float(request.start_s))
        end = float(request.end_s)
        if end <= start:
            end = max(start, PlaybackService.compute_duration(doc))

        total_steps = max(1, math.floor((end - start) * request.sample_rate_hz + 1e-9) + 1)
        requested_unis = tuple(sorted({int(u) for u in request.universes if int(u) >= 1}))

        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Bake cancelled")

        evaluator = self._backend_factory()
        evaluator.load_document(doc)
        gm_gain = doc.network_config.grand_master_gain if request.apply_grand_master else 1.0
        gm_lut = build_grand_master_lut(gm_gain) if request.apply_grand_master else None
        interlock: SafetyInterlockProcessor | None = None
        if request.apply_safety_interlock and self._default_interlock_rules:
            interlock = SafetyInterlockProcessor()
            interlock.set_rules(self._default_interlock_rules)
            interlock.arm()

        raw_by_uni, _ = evaluator.bake_range(
            start,
            end,
            request.sample_rate_hz,
            requested_unis or None,
        )
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("Bake cancelled")

        if self._can_use_range_result(raw_by_uni, total_steps, requested_unis):
            result = self._finalize_range_bake(
                raw_by_uni=raw_by_uni,
                requested_unis=requested_unis,
                total_steps=total_steps,
                duration_s=max(0.0, end - start),
                sample_rate_hz=request.sample_rate_hz,
                gm_gain=gm_gain,
                gm_lut=gm_lut,
                interlock=interlock,
                is_cancelled=is_cancelled,
            )
            if on_progress is not None:
                on_progress(1.0)
            return result

        return self._bake_sequential(
            evaluator=evaluator,
            start=start,
            end=end,
            total_steps=total_steps,
            requested_unis=requested_unis,
            sample_rate_hz=request.sample_rate_hz,
            gm_gain=gm_gain,
            gm_lut=gm_lut,
            interlock=interlock,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )

    @staticmethod
    def _can_use_range_result(
        raw_by_uni: dict[int, tuple[bytes, ...]],
        total_steps: int,
        requested_unis: tuple[int, ...],
    ) -> bool:
        if not raw_by_uni:
            return not requested_unis
        return all(len(seq) == total_steps for seq in raw_by_uni.values())

    @staticmethod
    def _apply_gm_lut_seq(
        seq: tuple[bytes, ...],
        gm_gain: float,
        gm_lut: bytes | None,
        total_steps: int,
    ) -> tuple[bytes, ...]:
        if gm_lut is None:
            return seq
        if gm_gain == 0.0:
            return (ZERO_UNIVERSE_BYTES,) * total_steps
        return tuple(frame.translate(gm_lut) for frame in seq)

    @staticmethod
    def _hash_frames(ordered_unis: tuple[int, ...], frames_by_uni: dict[int, tuple[bytes, ...]]) -> str:
        hasher = hashlib.sha256()
        for uni in ordered_unis:
            seq = frames_by_uni[uni]
            hasher.update(struct.pack("<II", uni, len(seq)))
            for blob in seq:
                hasher.update(blob)
        return hasher.hexdigest()

    def _finalize_range_bake(
        self,
        *,
        raw_by_uni: dict[int, tuple[bytes, ...]],
        requested_unis: tuple[int, ...],
        total_steps: int,
        duration_s: float,
        sample_rate_hz: float,
        gm_gain: float,
        gm_lut: bytes | None,
        interlock: SafetyInterlockProcessor | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> BakeResult:
        ordered_unis = tuple(sorted(set(requested_unis) | set(raw_by_uni)))
        frames_by_uni: dict[int, tuple[bytes, ...]] = {}
        if interlock is None:
            zero_seq = (ZERO_UNIVERSE_BYTES,) * total_steps
            for uni in ordered_unis:
                raw_seq = raw_by_uni.get(uni, zero_seq)
                frames_by_uni[uni] = self._apply_gm_lut_seq(raw_seq, gm_gain, gm_lut, total_steps)
        else:
            per_uni_lists: dict[int, list[bytes]] = {uni: [] for uni in ordered_unis}
            for step in range(total_steps):
                if is_cancelled is not None and is_cancelled():
                    raise RuntimeError("Bake cancelled")
                for uni in ordered_unis:
                    uni_seq = raw_by_uni.get(uni)
                    frame = uni_seq[step] if uni_seq is not None else ZERO_UNIVERSE_BYTES
                    if gm_lut is not None:
                        frame = ZERO_UNIVERSE_BYTES if gm_gain == 0.0 else frame.translate(gm_lut)
                    per_uni_lists[uni].append(interlock.process(uni, frame))
            for uni in ordered_unis:
                frames_by_uni[uni] = tuple(per_uni_lists[uni])

        return BakeResult(
            frame_count=total_steps,
            universes=ordered_unis,
            duration_s=duration_s,
            sample_rate_hz=sample_rate_hz,
            sha256_hex=self._hash_frames(ordered_unis, frames_by_uni),
            frames_by_universe=frames_by_uni,
        )

    def _bake_sequential(
        self,
        *,
        evaluator: ITimelineEvalBackend,
        start: float,
        end: float,
        total_steps: int,
        requested_unis: tuple[int, ...],
        sample_rate_hz: float,
        gm_gain: float,
        gm_lut: bytes | None,
        interlock: SafetyInterlockProcessor | None,
        on_progress: Callable[[float], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> BakeResult:
        step_maps: list[dict[int, bytes]] = []
        seen_unis: set[int] = set(requested_unis)
        for step in range(total_steps):
            if is_cancelled is not None and is_cancelled():
                raise RuntimeError("Bake cancelled")
            t = min(end, start + (step / sample_rate_hz))
            raw = evaluator.evaluate_at(t)
            step_data: dict[int, bytes] = {}
            for uni, (channels, _mask) in raw.items():
                if requested_unis and uni not in requested_unis:
                    continue
                seen_unis.add(uni)
                frame = (
                    (ZERO_UNIVERSE_BYTES if gm_gain == 0.0 else channels.translate(gm_lut))
                    if gm_lut is not None
                    else channels
                )
                if interlock is not None:
                    frame = interlock.process(uni, frame)
                step_data[uni] = frame
            step_maps.append(step_data)
            if on_progress is not None:
                on_progress((step + 1) / float(total_steps))

        ordered_unis = tuple(sorted(seen_unis))
        frames_by_uni = {uni: tuple(smap.get(uni, ZERO_UNIVERSE_BYTES) for smap in step_maps) for uni in ordered_unis}
        return BakeResult(
            frame_count=len(step_maps),
            universes=ordered_unis,
            duration_s=max(0.0, end - start),
            sample_rate_hz=sample_rate_hz,
            sha256_hex=self._hash_frames(ordered_unis, frames_by_uni),
            frames_by_universe=frames_by_uni,
        )


__all__ = [
    "FULL_ACTIVE_MASK_BYTES",
    "SNTC_DEFAULT_SENDER_ID",
    "SNTC_MAGIC",
    "SNTC_STATE_JUMP",
    "SNTC_STATE_PLAY",
    "SNTC_STATE_STOP",
    "TOPIC_PLAYBACK_MARKER_REACHED",
    "TOPIC_PLAYBACK_SNTC_PACKET",
    "TOPIC_PLAYBACK_STATE",
    "TOPIC_PLAYBACK_TELEMETRY",
    "TOPIC_PLAYBACK_UI_SNAPSHOT",
    "BakeService",
    "ITimelineEvalBackend",
    "PlaybackService",
    "PlaybackUiSnapshot",
    "PurePythonTimelineBackend",
    "compress_wing_spans",
    "encode_sntc_packet",
    "seconds_to_timecode",
]
