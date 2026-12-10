"""L0 Pure Domain audio features, beat grids, music structure events, and audio modulation rules.

Zero Qt imports, zero IO, zero librosa/soundfile runtime dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final, cast

import msgspec

AUDIO_FEATURE_VERSION: Final[int] = 2

AUDIO_INSTRUMENTS: Final[tuple[str, ...]] = ("kick", "snare", "hihat", "bass", "melody", "pad")
AUDIO_MOD_SOURCE_KEYS: Final[tuple[str, ...]] = (
    "energy",
    "beat_strength",
    "band_low",
    "band_mid",
    "band_high",
    "onset_flux",
)
MUSIC_SECTION_LABELS: Final[tuple[str, ...]] = (
    "intro",
    "verse",
    "build",
    "chorus",
    "drop",
    "breakdown",
    "outro",
    "unknown",
)


class BeatGrid(msgspec.Struct, frozen=True):
    """Deterministic beat / downbeat lattice extracted from an audio file."""

    bpm: float = 120.0
    beats_per_bar: int = 4
    beat_times: tuple[float, ...] = ()
    downbeat_times: tuple[float, ...] = ()
    beat_strength: tuple[float, ...] = ()


class AudioFeatures(msgspec.Struct, frozen=True):
    """Offline deterministic per-beat & continuous audio feature curves (v2 schema parity)."""

    version: int = AUDIO_FEATURE_VERSION
    bpm: float = 120.0
    beats_per_bar: int = 4
    beat_times: tuple[float, ...] = ()
    beat_strength: tuple[float, ...] = ()
    band_energy: tuple[tuple[float, float, float], ...] = ()
    onset_flux: tuple[float, ...] = ()
    section_boundaries: tuple[float, ...] = ()
    duration: float = 0.0
    curve_times: tuple[float, ...] = ()
    energy_curve: tuple[float, ...] = ()
    rms_curve: tuple[float, ...] = ()
    band_curve: tuple[tuple[float, float, float], ...] = ()
    onset_curve: tuple[float, ...] = ()
    source_sha256: str = ""

    def beat_grid(self) -> BeatGrid:
        downbeats = tuple(
            t for idx, t in enumerate(self.beat_times) if self.beats_per_bar > 0 and idx % self.beats_per_bar == 0
        )
        return BeatGrid(
            bpm=self.bpm,
            beats_per_bar=self.beats_per_bar,
            beat_times=self.beat_times,
            downbeat_times=downbeats,
            beat_strength=self.beat_strength,
        )

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "bpm": self.bpm,
            "beats_per_bar": self.beats_per_bar,
            "beat_times": list(self.beat_times),
            "beat_strength": list(self.beat_strength),
            "band_energy": [list(row) for row in self.band_energy],
            "onset_flux": list(self.onset_flux),
            "section_boundaries": list(self.section_boundaries),
            "duration": self.duration,
            "curve_times": list(self.curve_times),
            "energy_curve": list(self.energy_curve),
            "rms_curve": list(self.rms_curve),
            "band_curve": [list(row) for row in self.band_curve],
            "onset_curve": list(self.onset_curve),
        }

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any] | None) -> AudioFeatures | None:
        if not isinstance(raw, dict) or int(raw.get("version", 0) or 0) != AUDIO_FEATURE_VERSION:
            return None

        def _triples(key: str) -> tuple[tuple[float, float, float], ...]:
            out: list[tuple[float, float, float]] = []
            rows: Any = raw.get(key) or ()
            for row in rows:
                if isinstance(row, (list, tuple)):
                    seq = cast("Sequence[Any]", row)
                    if len(seq) >= 3:
                        out.append((float(seq[0]), float(seq[1]), float(seq[2])))
            return tuple(out)

        return cls(
            version=AUDIO_FEATURE_VERSION,
            bpm=float(raw.get("bpm", 120.0)),
            beats_per_bar=int(raw.get("beats_per_bar", 4)),
            beat_times=tuple(float(v) for v in (raw.get("beat_times") or ())),
            beat_strength=tuple(float(v) for v in (raw.get("beat_strength") or ())),
            band_energy=_triples("band_energy"),
            onset_flux=tuple(float(v) for v in (raw.get("onset_flux") or ())),
            section_boundaries=tuple(float(v) for v in (raw.get("section_boundaries") or ())),
            duration=float(raw.get("duration", 0.0)),
            curve_times=tuple(float(v) for v in (raw.get("curve_times") or ())),
            energy_curve=tuple(float(v) for v in (raw.get("energy_curve") or ())),
            rms_curve=tuple(float(v) for v in (raw.get("rms_curve") or ())),
            band_curve=_triples("band_curve"),
            onset_curve=tuple(float(v) for v in (raw.get("onset_curve") or ())),
        )


class MusicStructureEvent(msgspec.Struct, frozen=True):
    """Real-time or offline music structure & instrument onset frame."""

    t: float = 0.0
    event_type: str = "tick"
    rms: float = 0.0
    peak: float = 0.0
    bands: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    bpm: float = 120.0
    beat_phase: float = 0.0
    is_beat: bool = False
    instruments: dict[str, float] = msgspec.field(default_factory=lambda: dict.fromkeys(AUDIO_INSTRUMENTS, 0.0))
    section_label: str = "unknown"
    section_age: float = 0.0
    energy_short: float = 0.0
    energy_long: float = 0.0
    spectral_centroid: float = 0.0
    novelty: float = 0.0
    prev_section: str = ""
    onset_instrument: str = ""
    bar_number: int = 0
    beat_in_bar: int = 0
    beats_per_bar: int = 4
    tempo_delta: float = 0.0
    bar_energy: float = 0.0
    has_audio: bool = False
    extras: dict[str, float] = msgspec.field(default_factory=dict[str, float])


class AudioModulationRule(msgspec.Struct, frozen=True):
    """Shared AM21 audio modulation processor row (slice / accent / motion / color)."""

    id: str
    kind: str  # "slice" | "accent" | "motion" | "color"
    enabled: bool = True
    wet: float = 1.0
    source: str = "energy"
    targets: tuple[str, ...] = ()
    params: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])

    def __post_init__(self) -> None:
        if self.source not in AUDIO_MOD_SOURCE_KEYS:
            raise ValueError(f"Unsupported audio modulation source: {self.source!r}")
        if not 0.0 <= self.wet <= 1.0:
            raise ValueError(f"AudioModulationRule.wet must be in [0, 1], got {self.wet}")


__all__ = [
    "AUDIO_FEATURE_VERSION",
    "AUDIO_INSTRUMENTS",
    "AUDIO_MOD_SOURCE_KEYS",
    "MUSIC_SECTION_LABELS",
    "AudioFeatures",
    "AudioModulationRule",
    "BeatGrid",
    "MusicStructureEvent",
]
