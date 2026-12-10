"""L0 Pure Domain root ProjectDocument, ProjectMetadata, UndoPatch, and DocumentSnapshotRef.

STRICTLY ZERO QObject, ZERO Qt signals, ZERO file IO!
`ProjectDocument` is an immutable pure-value tree. Persistence, dirty tracking,
and undo-stack management live in L2 Application / L3 Infrastructure via L1 Ports.
"""

from __future__ import annotations

from typing import Any, Final

import msgspec

from .dmx import ChannelFilterRule, NetworkConfig
from .enums import LightControlMode
from .fixtures import FixtureGroup, FixtureInstance, FixtureProfile, LogicalDevice
from .substores import ProjectSubstores, SplineSpec
from .timeline import LoopRegion, TimelineMarker, TimelineProgram, Track

CURRENT_PROJECT_SCHEMA_VERSION: Final[int] = 3


class ProjectMetadata(msgspec.Struct, frozen=True):
    """Root project header metadata (pure value struct)."""

    name: str = "Untitled Project"
    created_at: float = 0.0
    bpm: float = 120.0
    sample_rate: float = 40.0
    timecode_fps: float = 25.0
    light_control_mode: LightControlMode = LightControlMode.WHOLE
    current_program_id: str = ""
    audio_path: str = ""
    schema_version: int = CURRENT_PROJECT_SCHEMA_VERSION


class DocumentSnapshotRef(msgspec.Struct, frozen=True):
    """Lightweight immutable handle pointing to a structural-sharing undo snapshot."""

    snapshot_id: str
    revision: int
    parent_revision: int | None = None
    timestamp_us: int = 0
    label: str = ""
    patch_rev: int = 0


class UndoPatch(msgspec.Struct, frozen=True):
    """Structured delta patch transitioning a ProjectDocument between revisions."""

    patch_id: str
    from_revision: int
    to_revision: int
    scope: str = "project"  # project | timeline | fixtures | substore
    label: str = ""
    ops: tuple[dict[str, Any], ...] = ()
    timestamp_us: int = 0


class ProjectDocument(msgspec.Struct, frozen=True):
    """Root immutable Wubaiji ULTRA project document tree (zero QObject, zero IO).

    Preserves 100% of all 44 legacy `Project` fields and all 33 `_RESTORE_STORES` keys
    without untyped `setattr` bags, plus `unknown_fields` for forward-compatible roundtrips.
    """

    metadata: ProjectMetadata = msgspec.field(default_factory=ProjectMetadata)
    network_config: NetworkConfig = msgspec.field(default_factory=NetworkConfig)
    input_filter: ChannelFilterRule = msgspec.field(default_factory=ChannelFilterRule)
    output_filter: ChannelFilterRule = msgspec.field(default_factory=ChannelFilterRule)
    markers: tuple[TimelineMarker, ...] = ()
    loop: LoopRegion | None = None
    fixture_profiles: tuple[FixtureProfile, ...] = ()
    fixtures: tuple[FixtureInstance, ...] = ()
    fixture_groups: tuple[FixtureGroup, ...] = ()
    logical_devices: tuple[LogicalDevice, ...] = ()
    splines: tuple[SplineSpec, ...] = ()
    tracks: tuple[Track, ...] = ()
    programs: tuple[TimelineProgram, ...] = ()
    substores: ProjectSubstores = msgspec.field(default_factory=ProjectSubstores)
    unknown_fields: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    revision: int = 0
    patch_rev: int = 0  # Runtime patch geometry version (invalidates address masks)

    def get_track(self, track_id: str) -> Track | None:
        return next((t for t in self.tracks if t.id == track_id), None)

    def get_program(self, program_id: str) -> TimelineProgram | None:
        return next((p for p in self.programs if p.id == program_id), None)

    def get_fixture_profile(self, def_id: str) -> FixtureProfile | None:
        return next((fp for fp in self.fixture_profiles if fp.id == def_id), None)

    def get_fixture(self, fixture_id: str) -> FixtureInstance | None:
        return next((fx for fx in self.fixtures if fx.id == fixture_id), None)

    def active_program(self) -> TimelineProgram | None:
        if not self.metadata.current_program_id:
            return self.programs[0] if self.programs else None
        return self.get_program(self.metadata.current_program_id)

    def with_bumped_revision(self, *, bump_patch: bool = False) -> ProjectDocument:
        """Return a new ProjectDocument with incremented document (and optional patch) revision."""
        return msgspec.structs.replace(
            self,
            revision=self.revision + 1,
            patch_rev=self.patch_rev + 1 if bump_patch else self.patch_rev,
        )


__all__ = [
    "CURRENT_PROJECT_SCHEMA_VERSION",
    "DocumentSnapshotRef",
    "ProjectDocument",
    "ProjectMetadata",
    "UndoPatch",
]
