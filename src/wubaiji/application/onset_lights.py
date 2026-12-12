"""Compile selected note onsets into an ordinary, initially muted DMX track."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from typing import Final
from uuid import uuid4

from wubaiji.application.commands import TransformDocumentCommand, UpsertTrackCommand
from wubaiji.application.music_guide import NoteIndex
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, ChannelFilterRule, DmxFrame
from wubaiji.domain.fixtures import FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import PROJECT_END_US, Clip, ClipFadeConfig, ClipMetadata, ClipTiming, Track
from wubaiji.domain.transcription import TranscribedNote, pitch_name


@dataclass(frozen=True, slots=True)
class RgbRig:
    count: int
    # (universe, 1-based DMX address, component index in RGB)
    addresses: tuple[tuple[int, int, int], ...]

    def frames(self, rgb: tuple[int, int, int]) -> tuple[DmxFrame, ...]:
        buffers: dict[int, bytearray] = {}
        for universe, address, component in self.addresses:
            if universe not in buffers:
                buffers[universe] = bytearray(DMX_CHANNELS_PER_UNIVERSE)
            buffers[universe][address - 1] = rgb[component]
        return tuple(DmxFrame(u, 0.0, bytes(buf)) for u, buf in sorted(buffers.items()))

    def channels(self) -> dict[int, tuple[int, ...]]:
        result: dict[int, list[int]] = {}
        for universe, address, _ in self.addresses:
            result.setdefault(universe, []).append(address)
        return {u: tuple(channels) for u, channels in result.items()}


_RGB: Final = (("r", "red"), ("g", "green"), ("b", "blue"))


def _rgb_offsets(profile: FixtureProfile) -> tuple[tuple[int, int], ...]:
    """Accept complete RGB banks in any order, including repeated RGBW pixels."""
    defs = profile.build_channel_defs()
    banks = tuple(tuple(cd.offset for cd in defs if cd.channel_code.strip().lower() in aliases) for aliases in _RGB)
    if not banks[0] or len({len(bank) for bank in banks}) != 1:
        return ()
    return tuple((offset, idx) for idx, bank in enumerate(banks) for offset in bank)


def resolve_rig(document: ProjectDocument, fixture_ids: tuple[str, ...]) -> RgbRig:
    """Resolve only explicit IDs. Reject ambiguous patch footprints, even from unselected fixtures."""
    wanted = frozenset(fixture_ids)
    if not wanted:
        return RgbRig(0, ())
    profiles = {profile.id: profile for profile in document.fixture_profiles}
    profile_counts = Counter(profile.id for profile in document.fixture_profiles)
    offsets = {key: _rgb_offsets(profile) for key, profile in profiles.items() if profile_counts[key] == 1}
    duplicates = Counter(f.id for f in document.fixtures)
    occupied: Counter[tuple[int, int]] = Counter()
    candidates: list[tuple[tuple[int, int, int], ...]] = []
    for fx in document.fixtures:
        profile = profiles.get(fx.def_id)
        universe, start = fx.universe, fx.start_channel
        end = start + (max(1, profile.effective_channel_count()) if profile else 1)
        occupied.update((universe, ch) for ch in range(max(start, 1), min(end, DMX_CHANNELS_PER_UNIVERSE + 1)))
        if fx.id not in wanted or duplicates[fx.id] != 1 or not 1 <= universe <= 65535:
            continue
        if start < 1 or end > DMX_CHANNELS_PER_UNIVERSE + 1 or not offsets.get(fx.def_id):
            continue
        candidates.append(tuple((universe, start + off, idx) for off, idx in offsets[fx.def_id]))

    valid = [bank for bank in candidates if all(occupied[u, ch] == 1 for u, ch, _ in bank)]
    return RgbRig(len(valid), tuple(sorted(item for bank in valid for item in bank)))


MAX_PULSES: Final = 64
Rgb = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class LightSettings:
    rgb: Rgb = (255, 164, 64)
    level_pct: int = 65
    follow_velocity: bool = True
    length_ms: int = 400
    gap_ms: int = 150

    def __post_init__(self) -> None:
        if len(self.rgb) != 3 or not all(0 <= ch <= 255 for ch in self.rgb) or not 0 <= self.level_pct <= 100:
            raise ValueError("RGB 或亮度超出范围")
        if not (50 <= self.length_ms <= 5000 and 50 <= self.gap_ms <= 2000):
            raise ValueError("请检查片长和起音间隔")


@dataclass(frozen=True, slots=True)
class LightPulse:
    note: TranscribedNote
    start: float
    duration: float
    rgb: Rgb


def _lead(index: NoteIndex, onset: float) -> TranscribedNote:
    # accents() already chose a reliable onset. Resolve its chord without rescanning overlapping tails.
    i = bisect_left(index.starts, onset)
    lead: TranscribedNote | None = None
    while i < len(index.notes) and index.starts[i] == onset:
        note = index.notes[i]
        if (note.confidence is None or note.confidence >= 0.5) and (lead is None or note.velocity > lead.velocity):
            lead = note
        i += 1
    if lead is None:
        raise ValueError("起音已失效")
    return lead


def preview_lights(
    index: NoteIndex, interval: tuple[float, float], offset: float, settings: LightSettings
) -> tuple[LightPulse, ...]:
    """The interval and source notes are in audio time. Only preview rows use programme time."""
    start, end = interval
    if not all(map(math.isfinite, (start, end, offset, end + offset))) or end <= start:
        raise ValueError("选区时间无效")
    end = min(end, PROJECT_END_US / 1e6 - offset)
    times = index.accents(max(start, -offset), end, gap=settings.gap_ms / 1000, limit=MAX_PULSES + 1)
    if len(times) > MAX_PULSES:
        raise ValueError(f"超过 {MAX_PULSES} 处起音，请缩小选区或加大间隔")
    result: list[LightPulse] = []
    for i, t in enumerate(times):
        note = _lead(index, t)
        stop = times[i + 1] if i + 1 < len(times) else end
        duration = min(max(0.05, note.end_s - t), settings.length_ms / 1000, stop - t)
        if duration < 0.05 - 1e-9:
            continue
        # The audio transcription adapter uses 0 to denote missing velocity.
        gain = settings.level_pct / 100
        if settings.follow_velocity and note.velocity > 0:
            gain *= note.velocity / 127
        r, g, b = settings.rgb
        rgb = round(r * gain), round(g * gain), round(b * gain)
        result.append(LightPulse(note, t + offset, duration, rgb))
    return tuple(result)


def build_light_track(rig: RgbRig, pulses: tuple[LightPulse, ...], *, name: str, source: str) -> Track:
    """Materialize only accepted rows. Share identical immutable frames and sparse masks."""
    if not rig.count or not rig.addresses or not 0 < len(pulses) <= MAX_PULSES:
        raise ValueError("需要有效 RGB 设备和至少一个起音")
    track_id = f"onset_{uuid4().hex}"
    channels = rig.channels()
    universes = tuple(channels)
    frames: dict[Rgb, tuple[DmxFrame, ...]] = {}
    clips: list[Clip] = []
    for i, pulse in enumerate(pulses):
        note, duration = pulse.note, pulse.duration
        if not (0 <= pulse.start < pulse.start + duration <= PROJECT_END_US / 1e6):
            raise ValueError("片段时间无效")
        if clips and clips[-1].end_time > pulse.start + 1e-9:
            raise ValueError("起音片段重叠")
        if pulse.rgb not in frames:
            frames[pulse.rgb] = rig.frames(pulse.rgb)
        clips.append(
            Clip(
                id=f"{track_id}_{i:02d}",
                track_id=track_id,
                timing=ClipTiming(start_time=pulse.start, duration=duration, source_duration=duration),
                fade=ClipFadeConfig(fade_in=min(0.025, duration * 0.15), fade_out=duration * 0.45),
                frames=frames[pulse.rgb],
                clip_universes=universes,
                active_channels_by_universe=channels,
                metadata=ClipMetadata(
                    label=f"{pitch_name(note.pitch)} · 起音",
                    score_meta={
                        "onset_light": {
                            "source": source,
                            "start_s": note.start_s,
                            "end_s": note.end_s,
                            "pitch": note.pitch,
                            "velocity": note.velocity,
                            "channel": note.channel,
                            "program": note.program,
                            "confidence": note.confidence,
                            "offset_s": pulse.start - note.start_s,
                        }
                    },
                ),
            )
        )
    return Track(
        id=track_id,
        name=f"起音布光 · {name}",
        muted=True,
        clips=tuple(clips),
        universes=universes,
        universe_filters={u: ChannelFilterRule(u, mask) for u, mask in channels.items()},
    )


def append_lights(source: ProjectDocument, track: Track) -> TransformDocumentCommand:
    """Make stale previews harmless even if another command runs before dispatch."""

    def insert(current: ProjectDocument) -> ProjectDocument:
        if current is not source or (current.programs and current.active_program() is None):
            return current
        return UpsertTrackCommand(track).apply(current)

    return TransformDocumentCommand(insert, label="选区起音布光")
