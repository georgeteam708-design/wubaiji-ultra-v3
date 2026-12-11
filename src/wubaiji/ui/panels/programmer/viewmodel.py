"""Pure headless ViewModel for the Programmer panel (ZERO Qt imports).

Dynamically groups selected fixtures by `ChannelCapability` from each fixture's
`FixtureProfile.build_channel_defs()`, computes wing/block/mirror/reverse fan spreads,
encodes 16-bit coarse/fine motor values, submits live DMX updates to `DmxLayerId.PROGRAMMER`,
and manages cues, parameter envelopes, and instant-record joystick bindings.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import msgspec

from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    DmxMixRequest,
    DmxUniverseFrame,
)
from wubaiji.domain.effects import CurveMapping, ParameterEnvelope
from wubaiji.domain.enums import (
    ABSOLUTE_HOME_MOTOR_CHANNELS,
    ChannelCapability,
    DmxLayerId,
    MixMode,
)
from wubaiji.domain.fixtures import (
    ChannelDef,
    FixtureInstance,
    FixtureProfile,
    motor_8bit_to_16bit_pair,
)
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import (
    CueStoreDoc,
    EnvelopeStoreDoc,
    JoystickBindDoc,
    TrajectoryStoreDoc,
)
from wubaiji.ui.theme.tokens import BRAND_ORANGE_TEXT

from ._vm_types import (
    ChannelGroupState,
    CueEntry,
    EnvelopeBinding,
    FanTopology,
    JoystickAxisBinding,
    _capability_display_label,
    _clamp_dmx_byte,
    _clamp_dmx_float,
    compute_fan_phases,
    evaluate_fan_values,
)


class ProgrammerViewModel:
    """Pure Python headless ViewModel for Programmer channel groups, cues, envelopes, and joystick."""

    def __init__(self, ctx: Any = None) -> None:
        self._ctx = ctx
        self._selected_ids: tuple[str, ...] = ()
        self._topology = FanTopology()
        self._groups: dict[tuple[ChannelCapability, str], ChannelGroupState] = {}
        self._group_order: list[tuple[ChannelCapability, str]] = []
        self._cues: dict[str, CueEntry] = {}
        self._active_cue_id: str = ""
        self._envelopes: dict[str, tuple[ParameterEnvelope, float]] = {}  # id -> (env, duration_s)
        self._env_bindings: dict[str, EnvelopeBinding] = {}  # channel_code -> binding
        self._joystick_bindings: dict[str, JoystickAxisBinding] = {
            "x": JoystickAxisBinding(axis="x", channel_code="motor_x"),
            "y": JoystickAxisBinding(axis="y", channel_code="motor_y"),
        }
        self._joystick_spring_return: bool = False
        self._joystick_recording: bool = False
        self._joystick_samples: list[tuple[float, float, float]] = []
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False

        self._load_from_session()
        self._bind_session()

    def _bind_session(self) -> None:
        sess = self._session()
        if sess is not None and hasattr(sess, "subscribe_changes"):
            unsub = sess.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)
        sel_store = getattr(self._ctx, "selection", None)
        if sel_store is not None and hasattr(sel_store, "subscribe"):
            unsub = sel_store.subscribe(self._on_selection_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._load_from_session()
        self._notify()

    def _on_selection_changed(self, _snap: Any) -> None:
        sel_store = getattr(self._ctx, "selection", None)
        if sel_store is None:
            return
        raw_ids: Any = getattr(sel_store, "fixture_ids", None)
        if raw_ids is None:
            raw_ids = getattr(sel_store, "selected_fixture_ids", None)
        if isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)):
            nxt = tuple(str(x) for x in raw_ids)
            if nxt != self._selected_ids:
                self._selected_ids = nxt
                self.rebuild_capability_groups()
                self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()

    # ── Observer & Context Access ────────────────────────────────────────────

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _session(self) -> Any:
        return getattr(self._ctx, "session", None)

    def _document(self) -> ProjectDocument:
        sess = self._session()
        if sess is not None and hasattr(sess, "document"):
            return sess.document
        return ProjectDocument()

    def _commit_document(self, doc: ProjectDocument, *, label: str) -> None:
        sess = self._session()
        if sess is not None and hasattr(sess, "replace_document"):
            self._in_self_commit = True
            try:
                sess.replace_document(doc, label=label, record_undo=True)
            finally:
                self._in_self_commit = False

    def _clock_s(self) -> float:
        clk = getattr(self._ctx, "clock", None)
        if clk is not None and hasattr(clk, "monotonic_s"):
            return float(clk.monotonic_s())
        return 0.0

    def _load_from_session(self) -> None:
        doc = self._document()
        # Selection
        sel_store = getattr(self._ctx, "selection", None)
        if sel_store is not None:
            raw_ids: Any = getattr(sel_store, "fixture_ids", None)
            if raw_ids is None:
                raw_ids = getattr(sel_store, "selected_fixture_ids", None)
            if callable(raw_ids):
                raw_ids = raw_ids()
            if isinstance(raw_ids, Sequence) and not isinstance(raw_ids, (str, bytes)):
                self._selected_ids = tuple(str(x) for x in raw_ids)
        if not self._selected_ids and doc.fixtures:
            self._selected_ids = tuple(fx.id for fx in doc.fixtures)

        # Cues
        self._cues.clear()
        for raw in doc.substores.programmer_cues_data.cues:
            entry = CueEntry.from_dict(raw)
            self._cues[entry.cue_id] = entry
        self._active_cue_id = doc.substores.programmer_cues_data.active_cue_id

        # Envelopes & Bindings
        self._envelopes.clear()
        for raw in doc.substores.param_envelopes_data.envelopes:
            env = ParameterEnvelope(
                id=str(raw.get("id") or uuid.uuid4().hex[:10]),
                name=str(raw.get("name") or "Envelope"),
                target_path=str(raw.get("target_path") or ""),
                curve=CurveMapping.from_legacy_dict(raw.get("curve")),
                min_value=float(raw.get("min_value", 0.0)),
                max_value=float(raw.get("max_value", 1.0)),
                enabled=bool(raw.get("enabled", True)),
                loop=bool(raw.get("loop", True)),
            )
            dur = max(0.1, float(raw.get("duration_s", 4.0) or 4.0))
            self._envelopes[env.id] = (env, dur)
        self._env_bindings.clear()
        for raw in doc.substores.param_envelopes_data.bindings:
            b = EnvelopeBinding.from_dict(raw)
            if b.channel_code:
                self._env_bindings[b.channel_code] = b

        # Joystick bindings
        js = doc.substores.programmer_state.joystick
        for axis in ("x", "y"):
            raw_b = js.axis_bindings.get(axis)
            if isinstance(raw_b, Mapping):
                self._joystick_bindings[axis] = JoystickAxisBinding.from_dict(axis, raw_b)

        self.rebuild_capability_groups()

    # ── Selection & Dynamic ChannelCapability Grouping ───────────────────────

    def selected_fixture_ids(self) -> tuple[str, ...]:
        return self._selected_ids

    def set_selected_fixtures(self, fixture_ids: Sequence[str]) -> None:
        self._selected_ids = tuple(str(fid) for fid in fixture_ids)
        self.rebuild_capability_groups()
        self._notify()

    def _selected_fixtures_and_profiles(
        self,
    ) -> list[tuple[FixtureInstance, FixtureProfile | None]]:
        doc = self._document()
        by_id = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}
        out: list[tuple[FixtureInstance, FixtureProfile | None]] = []
        for fid in self._selected_ids:
            fx = by_id.get(fid)
            if fx is not None:
                out.append((fx, profiles.get(fx.def_id)))
        return out

    @staticmethod
    def _neutral_for_channel(ch_def: ChannelDef, profile: FixtureProfile | None) -> int:
        if (
            profile is not None
            and ch_def.channel_code in ABSOLUTE_HOME_MOTOR_CHANNELS
            and ch_def.channel_code in profile.function_channel_defaults
        ):
            return max(0, min(255, int(profile.function_channel_defaults[ch_def.channel_code])))
        if ch_def.is_bipolar:
            return 128
        return max(0, min(255, int(ch_def.default_value)))

    def rebuild_capability_groups(self) -> None:
        """Group channels of selected fixtures dynamically by `(ChannelCapability, channel_code)`."""
        prev = dict(self._groups)
        self._groups.clear()
        self._group_order.clear()

        buckets: dict[
            tuple[ChannelCapability, str],
            list[tuple[FixtureInstance, ChannelDef, FixtureProfile | None]],
        ] = {}
        for fx, prof in self._selected_fixtures_and_profiles():
            if prof is None:
                continue
            for ch_def in prof.build_channel_defs():
                # Fine channels are driven automatically by their paired coarse 16-bit channel
                if ch_def.capability == ChannelCapability.FINE_16BIT:
                    continue
                key = (ch_def.capability, ch_def.channel_code)
                buckets.setdefault(key, []).append((fx, ch_def, prof))

        ordered_keys = sorted(buckets.keys(), key=lambda k: (k[0].value, k[1]))
        for key in ordered_keys:
            cap, ch_code = key
            rows = buckets[key]
            sample_def = rows[0][1]
            sample_prof = rows[0][2]
            neutral = self._neutral_for_channel(sample_def, sample_prof)
            has_16bit = any(r[1].fine_offset is not None for r in rows)
            fids = tuple(r[0].id for r in rows)

            old = prev.get(key)
            base = old.base_value if old is not None else float(neutral)
            target = old.target_value if old is not None else float(neutral)
            mode = old.mode if old is not None else "flat"
            active = old.active if old is not None else False
            coarse, fine = motor_8bit_to_16bit_pair(target) if has_16bit else (_clamp_dmx_byte(target), 0)

            label = sample_def.name if sample_def.name and sample_def.name != ch_code else ch_code
            group = ChannelGroupState(
                capability=cap,
                channel_code=ch_code,
                display_name=f"{_capability_display_label(cap)} · {label}",
                is_bipolar=sample_def.is_bipolar,
                neutral_value=neutral,
                has_16bit=has_16bit,
                fixture_ids=fids,
                mode=mode,
                base_value=base,
                target_value=target,
                logical_value=target,
                coarse=coarse,
                fine=fine,
                active=active,
            )
            self._recompute_group_values(group)
            self._groups[key] = group
            self._group_order.append(key)

    def groups(self) -> tuple[ChannelGroupState, ...]:
        return tuple(self._groups[k] for k in self._group_order)

    def groups_by_capability(self) -> dict[ChannelCapability, tuple[ChannelGroupState, ...]]:
        grouped: dict[ChannelCapability, list[ChannelGroupState]] = {}
        for k in self._group_order:
            g = self._groups[k]
            grouped.setdefault(g.capability, []).append(g)
        return {cap: tuple(rows) for cap, rows in grouped.items()}

    def get_group(self, channel_code: str) -> ChannelGroupState | None:
        for k in self._group_order:
            if k[1] == channel_code:
                return self._groups[k]
        return None

    # ── Fan Topology & Channel Values ────────────────────────────────────────

    def topology(self) -> FanTopology:
        return self._topology

    def set_topology(
        self,
        *,
        wings: int | None = None,
        block_size: int | None = None,
        mirror: bool | None = None,
        reverse: bool | None = None,
    ) -> None:
        self._topology = FanTopology(
            wings=max(1, int(wings if wings is not None else self._topology.wings)),
            block_size=max(1, int(block_size if block_size is not None else self._topology.block_size)),
            mirror=bool(mirror if mirror is not None else self._topology.mirror),
            reverse=bool(reverse if reverse is not None else self._topology.reverse),
        )
        for g in self._groups.values():
            if g.active:
                self._recompute_group_values(g)
        self._push_programmer_dmx()
        self._notify()

    def _recompute_group_values(self, group: ChannelGroupState) -> None:
        vals = evaluate_fan_values(
            len(group.fixture_ids),
            mode=group.mode,
            base=group.base_value,
            target=group.target_value,
            topology=self._topology,
        )
        group.fixture_values = dict(zip(group.fixture_ids, vals, strict=True))
        group.logical_value = group.target_value
        if group.has_16bit:
            group.coarse, group.fine = motor_8bit_to_16bit_pair(group.target_value)
        else:
            group.coarse, group.fine = _clamp_dmx_byte(group.target_value), 0

    def set_channel_range(
        self,
        channel_code: str,
        *,
        mode: str = "flat",
        base: float | None = None,
        target: float,
    ) -> ChannelGroupState | None:
        group = self.get_group(channel_code)
        if group is None:
            return None
        group.mode = mode if mode in ("flat", "one_way", "two_way") else "flat"
        group.target_value = _clamp_dmx_float(target)
        group.base_value = _clamp_dmx_float(base if base is not None else group.target_value)
        group.active = True
        self._recompute_group_values(group)
        self._push_programmer_dmx()
        self._notify()
        return group

    def set_channel_value(self, channel_code: str, value: float) -> ChannelGroupState | None:
        return self.set_channel_range(channel_code, mode="flat", base=value, target=value)

    def set_rgbw_color(self, r: int, g: int, b: int, w: int = 0) -> None:
        """Apply RGB(W) color values across matching active color channels."""
        mapping = {"R": r, "G": g, "B": b, "W": w}
        changed = False
        for code, val in mapping.items():
            grp = self.get_group(code)
            if grp is not None:
                grp.mode = "flat"
                grp.base_value = float(val)
                grp.target_value = float(val)
                grp.active = True
                self._recompute_group_values(grp)
                changed = True
        if changed:
            self._push_programmer_dmx()
            self._notify()

    def release_channel(self, channel_code: str) -> None:
        group = self.get_group(channel_code)
        if group is None:
            return
        group.mode = "flat"
        group.base_value = float(group.neutral_value)
        group.target_value = float(group.neutral_value)
        group.active = False
        self._recompute_group_values(group)
        self._push_programmer_dmx()
        self._notify()

    def full_open(self) -> None:
        """Open all intensity/color/hydraulic channels to 255 while homing bipolar motors."""
        for g in self._groups.values():
            val = float(g.neutral_value) if g.is_bipolar else 255.0
            g.mode = "flat"
            g.base_value = val
            g.target_value = val
            g.active = True
            self._recompute_group_values(g)
        self._push_programmer_dmx()
        self._notify()

    def clear_all(self) -> None:
        for g in self._groups.values():
            g.mode = "flat"
            g.base_value = float(g.neutral_value)
            g.target_value = float(g.neutral_value)
            g.active = False
            self._recompute_group_values(g)
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "clear_layer"):
            mixer.clear_layer(DmxLayerId.PROGRAMMER)
        self._notify()

    # ── Live 15-Layer DMX Submission ─────────────────────────────────────────

    def build_dmx_requests(self) -> tuple[DmxMixRequest, ...]:
        """Encode active Programmer group values into per-universe `DmxMixRequest` packets."""
        doc = self._document()
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}

        uni_buffers: dict[int, bytearray] = {}
        uni_masks: dict[int, bytearray] = {}

        for g in self._groups.values():
            if not g.active:
                continue
            for fid, val in g.fixture_values.items():
                fx = fixtures.get(fid)
                prof = profiles.get(fx.def_id) if fx is not None else None
                if fx is None or prof is None:
                    continue
                ch_defs = {cd.channel_code: cd for cd in prof.build_channel_defs()}
                cd = ch_defs.get(g.channel_code)
                if cd is None:
                    continue
                buf = uni_buffers.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                mask = uni_masks.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                base_addr = fx.start_channel - 1
                coarse_idx = base_addr + cd.offset
                if cd.fine_offset is not None:
                    c_byte, f_byte = motor_8bit_to_16bit_pair(val)
                    fine_idx = base_addr + cd.fine_offset
                    if 0 <= coarse_idx < DMX_CHANNELS_PER_UNIVERSE:
                        buf[coarse_idx] = c_byte
                        mask[coarse_idx] = 1
                    if 0 <= fine_idx < DMX_CHANNELS_PER_UNIVERSE:
                        buf[fine_idx] = f_byte
                        mask[fine_idx] = 1
                elif 0 <= coarse_idx < DMX_CHANNELS_PER_UNIVERSE:
                    buf[coarse_idx] = _clamp_dmx_byte(val)
                    mask[coarse_idx] = 1

        return tuple(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=uni,
                channels=bytes(buf),
                active_mask=bytes(uni_masks[uni]),
                mix_mode=MixMode.LTP,
                source_id="programmer",
            )
            for uni, buf in sorted(uni_buffers.items())
        )

    def _push_programmer_dmx(self) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is None:
            return
        reqs = self.build_dmx_requests()
        if not reqs:
            if hasattr(mixer, "clear_layer"):
                mixer.clear_layer(DmxLayerId.PROGRAMMER)
            return
        for req in reqs:
            mixer.submit_layer(req)

    # ── Cue Store CRUD ───────────────────────────────────────────────────────

    def cues(self) -> tuple[CueEntry, ...]:
        return tuple(self._cues.values())

    def active_cue_id(self) -> str:
        return self._active_cue_id

    def _capture_snapshot_values(self) -> dict[str, dict[str, float]]:
        snapshot: dict[str, dict[str, float]] = {}
        for g in self._groups.values():
            if not g.active:
                continue
            for fid, val in g.fixture_values.items():
                snapshot.setdefault(fid, {})[g.channel_code] = float(val)
        return snapshot

    def _persist_cues(self, *, label: str) -> None:
        doc = self._document()
        cue_doc = CueStoreDoc(
            cues=tuple(c.to_dict() for c in self._cues.values()),
            active_cue_id=self._active_cue_id,
            extra=dict(doc.substores.programmer_cues_data.extra),
        )
        new_sub = msgspec.structs.replace(doc.substores, programmer_cues_data=cue_doc)
        self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label=label)

    def save_cue(self, name: str, *, color: str = BRAND_ORANGE_TEXT) -> CueEntry:
        cue_id = f"cue_{uuid.uuid4().hex[:8]}"
        entry = CueEntry(
            cue_id=cue_id,
            name=name.strip() or f"Cue {len(self._cues) + 1}",
            color=color,
            values=self._capture_snapshot_values(),
        )
        self._cues[cue_id] = entry
        self._active_cue_id = cue_id
        self._persist_cues(label=f"Save Cue {entry.name}")
        self._notify()
        return entry

    def update_cue(self, cue_id: str, *, name: str | None = None, color: str | None = None) -> CueEntry | None:
        existing = self._cues.get(cue_id)
        if existing is None:
            return None
        updated = CueEntry(
            cue_id=existing.cue_id,
            name=name.strip() if name is not None and name.strip() else existing.name,
            color=color if color is not None else existing.color,
            values=self._capture_snapshot_values() or existing.values,
        )
        self._cues[cue_id] = updated
        self._persist_cues(label=f"Update Cue {updated.name}")
        self._notify()
        return updated

    def recall_cue(self, cue_id: str) -> bool:
        entry = self._cues.get(cue_id)
        if entry is None:
            return False
        self._active_cue_id = cue_id
        for g in self._groups.values():
            applied = False
            for fid in g.fixture_ids:
                ch_vals = entry.values.get(fid)
                if ch_vals and g.channel_code in ch_vals:
                    g.fixture_values[fid] = _clamp_dmx_float(ch_vals[g.channel_code])
                    applied = True
            if applied:
                vals = list(g.fixture_values.values())
                g.mode = "flat"
                g.base_value = vals[0]
                g.target_value = vals[-1]
                g.logical_value = g.target_value
                g.active = True
                if g.has_16bit:
                    g.coarse, g.fine = motor_8bit_to_16bit_pair(g.target_value)
                else:
                    g.coarse, g.fine = _clamp_dmx_byte(g.target_value), 0
        self._push_programmer_dmx()
        self._persist_cues(label=f"Recall Cue {entry.name}")
        self._notify()
        return True

    def delete_cue(self, cue_id: str) -> bool:
        removed = self._cues.pop(cue_id, None)
        if removed is None:
            return False
        if self._active_cue_id == cue_id:
            self._active_cue_id = ""
        self._persist_cues(label=f"Delete Cue {removed.name}")
        self._notify()
        return True

    # ── Parameter Envelopes & Channel Bindings ───────────────────────────────

    def envelopes(self) -> tuple[tuple[ParameterEnvelope, float], ...]:
        return tuple(self._envelopes.values())

    def envelope_bindings(self) -> tuple[EnvelopeBinding, ...]:
        return tuple(self._env_bindings.values())

    def _persist_envelopes(self, *, label: str) -> None:
        doc = self._document()
        env_dicts = tuple(
            {
                "id": env.id,
                "name": env.name,
                "target_path": env.target_path,
                "curve": env.curve.to_legacy_dict(),
                "min_value": env.min_value,
                "max_value": env.max_value,
                "enabled": env.enabled,
                "loop": env.loop,
                "duration_s": dur,
            }
            for env, dur in self._envelopes.values()
        )
        env_doc = EnvelopeStoreDoc(
            envelopes=env_dicts,
            bindings=tuple(b.to_dict() for b in self._env_bindings.values()),
            extra=dict(doc.substores.param_envelopes_data.extra),
        )
        new_sub = msgspec.structs.replace(doc.substores, param_envelopes_data=env_doc)
        self._commit_document(msgspec.structs.replace(doc, substores=new_sub), label=label)

    def save_envelope(self, envelope: ParameterEnvelope, *, duration_s: float = 4.0) -> ParameterEnvelope:
        dur = max(0.1, float(duration_s))
        self._envelopes[envelope.id] = (envelope, dur)
        self._persist_envelopes(label=f"Save Envelope {envelope.name}")
        self._notify()
        return envelope

    def bind_envelope_to_channel(
        self,
        channel_code: str,
        envelope_id: str,
        *,
        min_output: float = 0.0,
        max_output: float = 255.0,
    ) -> EnvelopeBinding | None:
        pair = self._envelopes.get(envelope_id)
        if pair is None:
            return None
        binding = EnvelopeBinding(
            channel_code=channel_code,
            envelope_id=envelope_id,
            duration_s=pair[1],
            min_output=_clamp_dmx_float(min_output),
            max_output=_clamp_dmx_float(max_output),
        )
        self._env_bindings[channel_code] = binding
        self._persist_envelopes(label=f"Bind Envelope {channel_code}")
        self._notify()
        return binding

    def unbind_envelope(self, channel_code: str) -> bool:
        removed = self._env_bindings.pop(channel_code, None)
        if removed is None:
            return False
        self._persist_envelopes(label=f"Unbind Envelope {channel_code}")
        self._notify()
        return True

    def evaluate_bound_channel(self, channel_code: str, elapsed_s: float) -> float | None:
        binding = self._env_bindings.get(channel_code)
        if binding is None:
            return None
        pair = self._envelopes.get(binding.envelope_id)
        if pair is None:
            return None
        env, dur = pair
        dur_safe = max(0.01, dur)
        phase = (
            (float(elapsed_s) % dur_safe) / dur_safe if env.loop else min(1.0, max(0.0, float(elapsed_s) / dur_safe))
        )
        norm = max(0.0, min(1.0, float(env.curve.evaluate(phase))))
        return binding.min_output + (binding.max_output - binding.min_output) * norm

    def tick_envelopes(self, elapsed_s: float) -> None:
        changed = False
        for ch_code in list(self._env_bindings):
            val = self.evaluate_bound_channel(ch_code, elapsed_s)
            if val is not None:
                grp = self.get_group(ch_code)
                if grp is not None:
                    grp.mode = "flat"
                    grp.base_value = val
                    grp.target_value = val
                    grp.active = True
                    self._recompute_group_values(grp)
                    changed = True
        if changed:
            self._push_programmer_dmx()
            self._notify()

    # ── Joystick Binding & Instant R Record (NO Pre-Roll / 3-2-1) ────────────

    def joystick_bindings(self) -> dict[str, JoystickAxisBinding]:
        return dict(self._joystick_bindings)

    def assign_joystick_axis(
        self,
        axis: str,
        channel_code: str,
        *,
        scale: float = 1.0,
        invert: bool = False,
    ) -> JoystickAxisBinding:
        norm_axis = "y" if str(axis).lower() == "y" else "x"
        binding = JoystickAxisBinding(
            axis=norm_axis,
            channel_code=channel_code,
            scale=max(0.1, min(2.0, float(scale))),
            invert=bool(invert),
        )
        self._joystick_bindings[norm_axis] = binding
        doc = self._document()
        js_doc = JoystickBindDoc(
            enabled=True,
            device_name=doc.substores.programmer_state.joystick.device_name or "virtual_xy",
            axis_bindings={ax: b.to_dict() for ax, b in self._joystick_bindings.items()},
            deadzone=doc.substores.programmer_state.joystick.deadzone,
            extra=dict(doc.substores.programmer_state.joystick.extra),
        )
        prog_doc = msgspec.structs.replace(doc.substores.programmer_state, joystick=js_doc)
        sub_doc = msgspec.structs.replace(doc.substores, programmer_state=prog_doc)
        self._commit_document(msgspec.structs.replace(doc, substores=sub_doc), label=f"Bind Joystick {norm_axis}")
        self._notify()
        return binding

    def is_joystick_recording(self) -> bool:
        return self._joystick_recording

    def joystick_recorded_samples(self) -> tuple[tuple[float, float, float], ...]:
        return tuple(self._joystick_samples)

    def start_joystick_record(self) -> None:
        """Instant record start (no 2-beat Pre-Roll, no 3-2-1-REC countdown)."""
        self._joystick_recording = True
        self._joystick_samples.clear()
        self._notify()

    def stop_joystick_record(self, *, save_trajectory: bool = True) -> tuple[tuple[float, float, float], ...]:
        """Instant record stop; optionally stores trajectory into `TrajectoryStoreDoc`."""
        self._joystick_recording = False
        samples = tuple(self._joystick_samples)
        if save_trajectory and samples:
            doc = self._document()
            t0 = samples[0][0]
            traj = {
                "id": f"traj_{uuid.uuid4().hex[:8]}",
                "name": f"Joystick {len(doc.substores.trajectory_curves_data.curves) + 1}",
                "points": [[round(t - t0, 4), x, y] for t, x, y in samples],
                "x_channel": self._joystick_bindings["x"].channel_code,
                "y_channel": self._joystick_bindings["y"].channel_code,
            }
            traj_doc = TrajectoryStoreDoc(
                curves=(*doc.substores.trajectory_curves_data.curves, traj),
                extra=dict(doc.substores.trajectory_curves_data.extra),
            )
            sub_doc = msgspec.structs.replace(doc.substores, trajectory_curves_data=traj_doc)
            self._commit_document(msgspec.structs.replace(doc, substores=sub_doc), label="Record Joystick Trajectory")
        self._notify()
        return samples

    def toggle_joystick_record(self) -> bool:
        """Instant `R` record toggle."""
        if self._joystick_recording:
            self.stop_joystick_record()
        else:
            self.start_joystick_record()
        return self._joystick_recording

    def apply_joystick_position(self, x: float, y: float, *, timestamp_s: float | None = None) -> None:
        """Apply normalized `[0..1, 0..1]` joystick axes to bound channels and DMX `JOYSTICK` layer."""
        nx = max(0.0, min(1.0, float(x)))
        ny = max(0.0, min(1.0, float(y)))
        if self._joystick_recording:
            ts = float(timestamp_s) if timestamp_s is not None else self._clock_s()
            self._joystick_samples.append((ts, nx, ny))

        axis_vals = {"x": nx, "y": ny}
        for axis, binding in self._joystick_bindings.items():
            raw = axis_vals[axis]
            if binding.invert:
                raw = 1.0 - raw
            scaled = 0.5 + (raw - 0.5) * binding.scale
            dmx_val = _clamp_dmx_float(scaled * 255.0)
            grp = self.get_group(binding.channel_code)
            if grp is not None:
                grp.mode = "flat"
                grp.base_value = dmx_val
                grp.target_value = dmx_val
                grp.active = True
                self._recompute_group_values(grp)

        self._push_joystick_dmx(axis_vals)
        self._notify()

    def _push_joystick_dmx(self, axis_vals: Mapping[str, float]) -> None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is None:
            return
        doc = self._document()
        fixtures = {fx.id: fx for fx in doc.fixtures}
        profiles = {fp.id: fp for fp in doc.fixture_profiles}

        uni_buffers: dict[int, bytearray] = {}
        uni_masks: dict[int, bytearray] = {}

        for axis, binding in self._joystick_bindings.items():
            raw = axis_vals[axis]
            if binding.invert:
                raw = 1.0 - raw
            dmx_val = _clamp_dmx_float((0.5 + (raw - 0.5) * binding.scale) * 255.0)
            for fid in self._selected_ids:
                fx = fixtures.get(fid)
                prof = profiles.get(fx.def_id) if fx is not None else None
                if fx is None or prof is None:
                    continue
                cd = next((c for c in prof.build_channel_defs() if c.channel_code == binding.channel_code), None)
                if cd is None:
                    continue
                buf = uni_buffers.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                mask = uni_masks.setdefault(fx.universe, bytearray(DMX_CHANNELS_PER_UNIVERSE))
                base_addr = fx.start_channel - 1
                c_idx = base_addr + cd.offset
                if cd.fine_offset is not None:
                    cb, fb = motor_8bit_to_16bit_pair(dmx_val)
                    f_idx = base_addr + cd.fine_offset
                    if 0 <= c_idx < DMX_CHANNELS_PER_UNIVERSE:
                        buf[c_idx] = cb
                        mask[c_idx] = 1
                    if 0 <= f_idx < DMX_CHANNELS_PER_UNIVERSE:
                        buf[f_idx] = fb
                        mask[f_idx] = 1
                elif 0 <= c_idx < DMX_CHANNELS_PER_UNIVERSE:
                    buf[c_idx] = _clamp_dmx_byte(dmx_val)
                    mask[c_idx] = 1

        for uni, buf in uni_buffers.items():
            mixer.submit_layer(
                DmxMixRequest(
                    layer=DmxLayerId.JOYSTICK,
                    universe=uni,
                    channels=bytes(buf),
                    active_mask=bytes(uni_masks[uni]),
                    mix_mode=MixMode.RELATIVE,
                    source_id="programmer_joystick",
                )
            )

    def current_mix_preview(self, universe: int = 1) -> DmxUniverseFrame | None:
        mixer = getattr(self._ctx, "mixer", None)
        if mixer is not None and hasattr(mixer, "mix_universe"):
            return mixer.mix_universe(universe)
        return None


_ = (compute_fan_phases, evaluate_fan_values)

__all__ = [
    "ChannelGroupState",
    "CueEntry",
    "EnvelopeBinding",
    "FanTopology",
    "JoystickAxisBinding",
    "ProgrammerViewModel",
    "compute_fan_phases",
    "evaluate_fan_values",
]
