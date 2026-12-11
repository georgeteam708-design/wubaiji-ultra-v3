"""Pure headless ViewModels for Patch, Fixture Groups, Logical Devices, and Channel Controller.

STRICTLY ZERO PySide6 / Qt imports. Operates exclusively on L0 domain models
(`ProjectDocument`, `FixtureProfile`, `FixtureInstance`, `FixtureGroup`, `LogicalDevice`)
and L1 service ports (`IProjectSession`, `ILiveMixerService`, `IEventBus`).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    DmxMixRequest,
)
from wubaiji.domain.enums import ChannelType, DmxLayerId, MixMode
from wubaiji.domain.fixtures import (
    FixtureGroup,
    FixtureInstance,
    FixtureProfile,
    LogicalDevice,
)
from wubaiji.domain.project import ProjectDocument
from wubaiji.ui.theme.tokens import GROUP_SWATCH_PALETTE

MAX_DMX_UNIVERSE: Final[int] = 63999


@dataclass(frozen=True, slots=True)
class PatchRow:
    """Lightweight immutable row model backing `PatchTableModel` (scales to 11,382+ fixtures)."""

    fixture_id: str
    name: str
    profile_id: str
    profile_name: str
    universe: int
    start_channel: int
    channel_count: int
    span_label: str
    conflict: bool
    status_label: str


@dataclass(frozen=True, slots=True)
class PatchConflict:
    """Address overlap or out-of-range diagnostic for a patched fixture."""

    fixture_id: str
    fixture_name: str
    universe: int
    start_channel: int
    end_channel: int
    reason: str


@dataclass(frozen=True, slots=True)
class UniverseSlotCell:
    """Single DMX channel cell (1..512) inside a visual universe patch grid."""

    channel: int
    fixture_id: str | None
    fixture_name: str
    channel_code: str
    conflict: bool


def profile_channel_count(profile: FixtureProfile | None) -> int:
    """Return effective DMX channel footprint (>= 1) for a profile."""
    if profile is None:
        return 1
    return max(1, profile.effective_channel_count())


def fixture_span(fixture: FixtureInstance, profile: FixtureProfile | None) -> tuple[int, int, int]:
    """Return `(universe, start_channel, end_channel)` inclusive 1-based DMX span."""
    count = profile_channel_count(profile)
    start = max(1, int(fixture.start_channel))
    return int(fixture.universe), start, start + count - 1


def scan_patch_conflicts(
    fixtures: Sequence[FixtureInstance],
    profiles_by_id: dict[str, FixtureProfile],
) -> tuple[list[PatchConflict], set[str]]:
    """O(N) conflict scan across universes (supports 11,382+ fixtures cleanly in milliseconds)."""
    occupied: dict[tuple[int, int], list[FixtureInstance]] = {}
    conflicts: list[PatchConflict] = []
    bad_ids: set[str] = set()

    for fx in fixtures:
        prof = profiles_by_id.get(fx.def_id)
        uni, start, end = fixture_span(fx, prof)
        if uni < 1 or start < 1 or end > DMX_CHANNELS_PER_UNIVERSE:
            bad_ids.add(fx.id)
            conflicts.append(
                PatchConflict(
                    fixture_id=fx.id,
                    fixture_name=fx.name,
                    universe=uni,
                    start_channel=start,
                    end_channel=end,
                    reason=f"通道越界 U{uni} CH{start}-{end}",
                )
            )
            continue
        for ch in range(start, end + 1):
            occupied.setdefault((uni, ch), []).append(fx)

    overlap_seen: set[str] = set()
    for (uni, _ch), owners in occupied.items():
        if len(owners) > 1:
            for fx in owners:
                if fx.id not in overlap_seen:
                    overlap_seen.add(fx.id)
                    bad_ids.add(fx.id)
                    prof = profiles_by_id.get(fx.def_id)
                    _, start, end = fixture_span(fx, prof)
                    conflicts.append(
                        PatchConflict(
                            fixture_id=fx.id,
                            fixture_name=fx.name,
                            universe=uni,
                            start_channel=start,
                            end_channel=end,
                            reason=f"地址冲突 U{uni} CH{start}-{end}",
                        )
                    )
    return conflicts, bad_ids


def suggest_start_channel(
    fixtures: Sequence[FixtureInstance],
    profiles_by_id: dict[str, FixtureProfile],
    universe: int,
    channel_count: int,
) -> int | None:
    """Find the lowest contiguous free 1-based start channel in `universe` for `channel_count`."""
    need = max(1, int(channel_count))
    if need > DMX_CHANNELS_PER_UNIVERSE:
        return None
    used = [False] * (DMX_CHANNELS_PER_UNIVERSE + 1)
    for fx in fixtures:
        if fx.universe != universe:
            continue
        _, start, end = fixture_span(fx, profiles_by_id.get(fx.def_id))
        lo = max(1, start)
        hi = min(DMX_CHANNELS_PER_UNIVERSE, end)
        for ch in range(lo, hi + 1):
            used[ch] = True

    run = 0
    for ch in range(1, DMX_CHANNELS_PER_UNIVERSE + 1):
        if used[ch]:
            run = 0
        else:
            run += 1
            if run >= need:
                return ch - need + 1
    return None


def compute_renumber_plan(
    fixtures: Sequence[FixtureInstance],
    profiles_by_id: dict[str, FixtureProfile],
    start_universe: int,
    start_channel: int,
) -> dict[str, tuple[int, int]]:
    """Compute sequential DMX addresses across universes without crossing 512 boundary mid-fixture."""
    uni = max(1, int(start_universe))
    ch = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(start_channel)))
    plan: dict[str, tuple[int, int]] = {}
    for fx in fixtures:
        count = min(DMX_CHANNELS_PER_UNIVERSE, profile_channel_count(profiles_by_id.get(fx.def_id)))
        if ch + count - 1 > DMX_CHANNELS_PER_UNIVERSE:
            uni += 1
            ch = 1
        plan[fx.id] = (uni, ch)
        ch += count
        if ch > DMX_CHANNELS_PER_UNIVERSE:
            uni += 1
            ch = 1
    return plan


class PatchViewModel:
    """Headless ViewModel managing FixtureProfiles, patched FixtureInstances, and conflicts."""

    def __init__(self, session: Any = None, commands: Any = None, events: Any = None) -> None:
        self._session = session
        self._commands = commands
        self._events = events
        self._document: ProjectDocument = (
            session.document if session is not None and hasattr(session, "document") else ProjectDocument()
        )
        self._selected_universe: int = 1
        self._search_query: str = ""
        self._conflicts_only: bool = False
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _on_session_changed(self, doc: ProjectDocument) -> None:
        self._document = doc
        if self._in_self_commit:
            return
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def document(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            self._document = self._session.document
        return self._document

    @property
    def selected_universe(self) -> int:
        return self._selected_universe

    def set_selected_universe(self, universe: int) -> None:
        self._selected_universe = max(1, min(MAX_DMX_UNIVERSE, int(universe)))

    @property
    def search_query(self) -> str:
        return self._search_query

    def set_search_query(self, query: str) -> None:
        self._search_query = query.strip().casefold()

    @property
    def conflicts_only(self) -> bool:
        return self._conflicts_only

    def set_conflicts_only(self, enabled: bool) -> None:
        self._conflicts_only = bool(enabled)

    def profiles_by_id(self) -> dict[str, FixtureProfile]:
        return {p.id: p for p in self.document.fixture_profiles}

    def list_profiles(self) -> tuple[FixtureProfile, ...]:
        return self.document.fixture_profiles

    def build_rows(self) -> tuple[list[PatchRow], list[PatchConflict]]:
        doc = self.document
        prof_map = {p.id: p for p in doc.fixture_profiles}
        conflicts, bad_ids = scan_patch_conflicts(doc.fixtures, prof_map)
        rows: list[PatchRow] = []
        q = self._search_query
        for fx in doc.fixtures:
            prof = prof_map.get(fx.def_id)
            prof_name = prof.name if prof is not None else fx.def_id or "Unknown"
            count = profile_channel_count(prof)
            uni, start, end = fixture_span(fx, prof)
            is_bad = fx.id in bad_ids
            if self._conflicts_only and not is_bad:
                continue
            if q and q not in fx.name.casefold() and q not in prof_name.casefold() and q not in f"u{uni}":
                continue
            rows.append(
                PatchRow(
                    fixture_id=fx.id,
                    name=fx.name,
                    profile_id=fx.def_id,
                    profile_name=prof_name,
                    universe=uni,
                    start_channel=start,
                    channel_count=count,
                    span_label=f"CH{start}–CH{end}",
                    conflict=is_bad,
                    status_label="地址冲突" if is_bad else "正常",
                )
            )
        return rows, conflicts

    def build_universe_grid(self, universe: int | None = None) -> tuple[UniverseSlotCell, ...]:
        uni = self._selected_universe if universe is None else int(universe)
        doc = self.document
        prof_map = {p.id: p for p in doc.fixture_profiles}
        _, bad_ids = scan_patch_conflicts(doc.fixtures, prof_map)
        slots: list[UniverseSlotCell] = [
            UniverseSlotCell(channel=i + 1, fixture_id=None, fixture_name="", channel_code="", conflict=False)
            for i in range(DMX_CHANNELS_PER_UNIVERSE)
        ]
        for fx in doc.fixtures:
            if fx.universe != uni:
                continue
            prof = prof_map.get(fx.def_id)
            count = profile_channel_count(prof)
            is_bad = fx.id in bad_ids
            for offset in range(count):
                ch = fx.start_channel + offset
                if 1 <= ch <= DMX_CHANNELS_PER_UNIVERSE:
                    code = (
                        prof.channels[offset] if prof is not None and offset < len(prof.channels) else f"ch{offset + 1}"
                    )
                    existing = slots[ch - 1]
                    slots[ch - 1] = UniverseSlotCell(
                        channel=ch,
                        fixture_id=fx.id,
                        fixture_name=fx.name,
                        channel_code=code,
                        conflict=is_bad or existing.fixture_id is not None,
                    )
        return tuple(slots)

    def _commit_document(self, new_doc: ProjectDocument, *, label: str, bump_patch_rev: bool = True) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._in_self_commit = True
            try:
                updated = self._session.replace_document(
                    new_doc,
                    label=label,
                    record_undo=True,
                    bump_patch_rev=bump_patch_rev,
                )
            finally:
                self._in_self_commit = False
            self._document = updated
            return updated
        self._document = new_doc.with_bumped_revision(bump_patch=bump_patch_rev)
        return self._document

    def upsert_profile(self, profile: FixtureProfile) -> FixtureProfile:
        doc = self.document
        profiles = list(doc.fixture_profiles)
        replaced = False
        for i, existing in enumerate(profiles):
            if existing.id == profile.id:
                profiles[i] = profile
                replaced = True
                break
        if not replaced:
            profiles.append(profile)
        new_doc = msgspec.structs.replace(doc, fixture_profiles=tuple(profiles))
        self._commit_document(new_doc, label=f"保存设备类型: {profile.name}")
        return profile

    def delete_profile(self, profile_id: str) -> bool:
        doc = self.document
        remaining = tuple(p for p in doc.fixture_profiles if p.id != profile_id)
        if len(remaining) == len(doc.fixture_profiles):
            return False
        new_doc = msgspec.structs.replace(doc, fixture_profiles=remaining)
        self._commit_document(new_doc, label=f"删除设备类型: {profile_id}")
        return True

    def add_fixtures(
        self,
        profile_id: str,
        *,
        count: int = 1,
        universe: int = 1,
        start_channel: int | None = None,
        name_prefix: str = "",
    ) -> list[FixtureInstance]:
        doc = self.document
        prof_map = {p.id: p for p in doc.fixture_profiles}
        prof = prof_map.get(profile_id)
        ch_count = min(DMX_CHANNELS_PER_UNIVERSE, profile_channel_count(prof))
        prefix = name_prefix.strip() or (prof.name if prof is not None else "Fixture")
        uni = max(1, int(universe))
        if start_channel is None:
            suggested = suggest_start_channel(doc.fixtures, prof_map, uni, ch_count)
            ch = suggested if suggested is not None else 1
        else:
            ch = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(start_channel)))

        existing_count = len(doc.fixtures)
        created: list[FixtureInstance] = []
        fixtures = list(doc.fixtures)
        for idx in range(max(1, int(count))):
            if ch + ch_count - 1 > DMX_CHANNELS_PER_UNIVERSE:
                uni += 1
                ch = 1
            fx = FixtureInstance(
                id=f"fx_{uuid.uuid4().hex[:10]}",
                def_id=profile_id,
                name=f"{prefix} {existing_count + idx + 1}",
                universe=uni,
                start_channel=ch,
            )
            created.append(fx)
            fixtures.append(fx)
            ch += ch_count
            if ch > DMX_CHANNELS_PER_UNIVERSE:
                uni += 1
                ch = 1
        new_doc = msgspec.structs.replace(doc, fixtures=tuple(fixtures))
        self._commit_document(new_doc, label=f"批量配接 {len(created)} 台设备")
        return created

    def remove_fixtures(self, fixture_ids: Iterable[str]) -> int:
        target = set(fixture_ids)
        if not target:
            return 0
        doc = self.document
        kept = tuple(fx for fx in doc.fixtures if fx.id not in target)
        removed = len(doc.fixtures) - len(kept)
        if removed == 0:
            return 0
        new_doc = msgspec.structs.replace(doc, fixtures=kept)
        self._commit_document(new_doc, label=f"移除 {removed} 台设备")
        return removed

    def renumber_fixtures(
        self,
        fixture_ids: Sequence[str],
        *,
        start_universe: int,
        start_channel: int,
    ) -> int:
        doc = self.document
        target_set = set(fixture_ids)
        selected = [fx for fx in doc.fixtures if fx.id in target_set]
        if not selected:
            return 0
        prof_map = {p.id: p for p in doc.fixture_profiles}
        plan = compute_renumber_plan(selected, prof_map, start_universe, start_channel)
        updated_fixtures: list[FixtureInstance] = []
        for fx in doc.fixtures:
            if fx.id in plan:
                u, c = plan[fx.id]
                updated_fixtures.append(msgspec.structs.replace(fx, universe=u, start_channel=c))
            else:
                updated_fixtures.append(fx)
        new_doc = msgspec.structs.replace(doc, fixtures=tuple(updated_fixtures))
        self._commit_document(new_doc, label=f"重编号 {len(plan)} 台设备")
        return len(plan)

    def suggest_next_channel(self, profile_id: str, universe: int) -> int | None:
        doc = self.document
        prof_map = {p.id: p for p in doc.fixture_profiles}
        ch_count = profile_channel_count(prof_map.get(profile_id))
        return suggest_start_channel(doc.fixtures, prof_map, universe, ch_count)


class FixtureGroupViewModel:
    """Headless ViewModel for FixtureGroup and LogicalDevice management."""

    def __init__(self, session: Any = None, selection: Any = None) -> None:
        self._session = session
        self._selection = selection
        self._document: ProjectDocument = (
            session.document if session is not None and hasattr(session, "document") else ProjectDocument()
        )
        self._active_group_id: str = ""
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _on_session_changed(self, doc: ProjectDocument) -> None:
        self._document = doc
        if self._active_group_id and not any(g.id == self._active_group_id for g in doc.fixture_groups):
            self._active_group_id = ""
        if self._in_self_commit:
            return
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    @property
    def document(self) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "document"):
            self._document = self._session.document
        return self._document

    def list_groups(self) -> tuple[FixtureGroup, ...]:
        return self.document.fixture_groups

    def list_logical_devices(self) -> tuple[LogicalDevice, ...]:
        return self.document.logical_devices

    def list_fixtures(self) -> tuple[FixtureInstance, ...]:
        return self.document.fixtures

    @property
    def active_group_id(self) -> str:
        return self._active_group_id

    def select_group(self, group_id: str) -> tuple[str, ...]:
        self._active_group_id = group_id
        if not group_id:
            fids = tuple(fx.id for fx in self.document.fixtures)
        else:
            grp = next((g for g in self.document.fixture_groups if g.id == group_id), None)
            fids = grp.fixture_ids if grp is not None else ()
        if self._selection is not None and hasattr(self._selection, "set_fixtures"):
            self._selection.set_fixtures(fids)
        return fids

    def _commit(self, new_doc: ProjectDocument, label: str, *, bump_patch: bool = False) -> ProjectDocument:
        if self._session is not None and hasattr(self._session, "replace_document"):
            self._in_self_commit = True
            try:
                updated = self._session.replace_document(
                    new_doc,
                    label=label,
                    record_undo=True,
                    bump_patch_rev=bump_patch,
                )
            finally:
                self._in_self_commit = False
            self._document = updated
            return updated
        self._document = new_doc.with_bumped_revision(bump_patch=bump_patch)
        return self._document

    def create_group(self, name: str, fixture_ids: Sequence[str], color: str = GROUP_SWATCH_PALETTE[0]) -> FixtureGroup:
        doc = self.document
        grp = FixtureGroup(
            id=f"grp_{uuid.uuid4().hex[:8]}",
            name=name.strip() or f"Group {len(doc.fixture_groups) + 1}",
            color=color,
            fixture_ids=tuple(fixture_ids),
            base_order_fixture_ids=tuple(fixture_ids),
        )
        new_doc = msgspec.structs.replace(doc, fixture_groups=(*doc.fixture_groups, grp))
        self._commit(new_doc, f"创建设备组: {grp.name}")
        return grp

    def rename_group(self, group_id: str, new_name: str) -> bool:
        doc = self.document
        clean = new_name.strip()
        if not clean:
            return False
        updated: list[FixtureGroup] = []
        found = False
        for grp in doc.fixture_groups:
            if grp.id == group_id:
                updated.append(msgspec.structs.replace(grp, name=clean))
                found = True
            else:
                updated.append(grp)
        if not found:
            return False
        self._commit(msgspec.structs.replace(doc, fixture_groups=tuple(updated)), f"重命名设备组: {clean}")
        return True

    def delete_group(self, group_id: str) -> bool:
        doc = self.document
        kept = tuple(g for g in doc.fixture_groups if g.id != group_id)
        if len(kept) == len(doc.fixture_groups):
            return False
        self._commit(msgspec.structs.replace(doc, fixture_groups=kept), f"删除设备组: {group_id}")
        if self._active_group_id == group_id:
            self._active_group_id = ""
        return True

    def create_logical_device(
        self,
        name: str,
        member_fixture_ids: Sequence[str],
        *,
        kind: str = "composite",
        control_mode: str = "merged",
    ) -> LogicalDevice:
        doc = self.document
        valid_kind = kind if kind in ("unit", "composite", "package") else "composite"
        valid_mode = control_mode if control_mode in ("merged", "decomposed") else "merged"
        dev = LogicalDevice(
            id=f"log_{uuid.uuid4().hex[:8]}",
            name=name.strip() or f"Logical {len(doc.logical_devices) + 1}",
            member_fixture_ids=tuple(member_fixture_ids),
            kind=valid_kind,
            control_mode=valid_mode,
        )
        new_doc = msgspec.structs.replace(doc, logical_devices=(*doc.logical_devices, dev))
        self._commit(new_doc, f"创建逻辑组合设备: {dev.name}", bump_patch=True)
        return dev

    def delete_logical_device(self, logical_id: str) -> bool:
        doc = self.document
        kept = tuple(d for d in doc.logical_devices if d.id != logical_id)
        if len(kept) == len(doc.logical_devices):
            return False
        self._commit(msgspec.structs.replace(doc, logical_devices=kept), f"删除逻辑设备: {logical_id}", bump_patch=True)
        return True


class ChannelControllerViewModel:
    """Headless ViewModel for direct 512-channel DMX fader testing (`DmxLayerId.TESTER`)."""

    def __init__(self, mixer: Any = None) -> None:
        self._mixer = mixer
        self._universe: int = 1
        self._values: bytearray = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        self._active: bytearray = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        self._channel_offset: int = 0  # 0-based page offset (e.g. 0..511)

    @property
    def universe(self) -> int:
        return self._universe

    def set_universe(self, universe: int) -> None:
        self._universe = max(1, min(MAX_DMX_UNIVERSE, int(universe)))

    def get_channel(self, channel_1based: int) -> int:
        idx = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(channel_1based))) - 1
        return self._values[idx]

    def is_channel_active(self, channel_1based: int) -> bool:
        idx = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(channel_1based))) - 1
        return bool(self._active[idx])

    def set_channel(self, channel_1based: int, value: int) -> None:
        idx = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(channel_1based))) - 1
        val = max(0, min(255, int(value)))
        self._values[idx] = val
        self._active[idx] = 1
        self._flush_tester_layer()

    def clear_channel(self, channel_1based: int) -> None:
        idx = max(1, min(DMX_CHANNELS_PER_UNIVERSE, int(channel_1based))) - 1
        self._values[idx] = 0
        self._active[idx] = 0
        self._flush_tester_layer()

    def release_all(self) -> None:
        self._values[:] = ZERO_UNIVERSE_BYTES
        self._active[:] = ZERO_UNIVERSE_BYTES
        if self._mixer is not None and hasattr(self._mixer, "clear_layer"):
            self._mixer.clear_layer(DmxLayerId.TESTER, self._universe)

    def snapshot_bytes(self) -> bytes:
        return bytes(self._values)

    def _flush_tester_layer(self) -> None:
        if self._mixer is None or not hasattr(self._mixer, "submit_layer"):
            return
        req = DmxMixRequest(
            layer=DmxLayerId.TESTER,
            universe=self._universe,
            channels=bytes(self._values),
            active_mask=bytes(self._active),
            mix_mode=MixMode.LTP,
            source_id="channel_controller",
        )
        self._mixer.submit_layer(req)


def available_channel_codes() -> tuple[str, ...]:
    """Return all standard ChannelType codes + common function channel presets."""
    return (*tuple(ct.value for ct in ChannelType), "function_1", "function_2", "function_3")
