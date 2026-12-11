"""In-process MCP command dispatcher and deterministic layout helpers."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping
from typing import Any, Final

import msgspec

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame, DmxMixRequest
from wubaiji.domain.effects import CurveMapping, CurvePoint
from wubaiji.domain.enums import DmxLayerId, HoldMode, TrackKind
from wubaiji.domain.fixtures import FixtureGroup, FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineProgram, Track

from ._mcp_types import EXPECTED_MCP_TOOL_NAMES, McpRuntimeServices
from .grammars import (
    decode_compact_qfpyro,
    decode_vertical_proposal,
    ensure_vertical_mode_allowed,
    expand_compact_qfpyro,
    preview_micro_sculpt,
    validate_clip_post_program,
    validate_effect_program_v3,
)

_MAX_RECEIPTS: Final[int] = 256


class _McpDispatcher:
    """Headless stateful domain router backing all 55 typed MCP tools strictly via L1 protocols."""

    def __init__(self, services: McpRuntimeServices) -> None:
        self._svc = services
        self._receipts: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._effect_draft: dict[str, Any] | None = None
        self._effect_draft_token: str = uuid.uuid4().hex[:10]
        self._preset_drafts: dict[str, dict[str, Any]] = {}
        self._video_jobs: dict[str, dict[str, Any]] = {}
        self._independent_workspaces: dict[str, dict[str, Any]] = {}
        self._programmer_channels: dict[int, dict[int, int]] = {}

    @property
    def doc(self) -> ProjectDocument:
        return self._svc.session.document

    def _revision_str(self) -> str:
        return str(self.doc.revision)

    def _check_revision(self, revision: str) -> None:
        expected = self._revision_str()
        if str(revision).strip() != expected:
            raise ValueError(f"Stale revision {revision!r}; current document revision is {expected!r}")

    def _record_receipt(self, request_id: str | None, tool: str, payload: dict[str, Any]) -> dict[str, Any]:
        job_id = request_id or uuid.uuid4().hex[:12]
        receipt = {
            "job_id": job_id,
            "tool": tool,
            "status": "completed",
            "revision": self._revision_str(),
            "result": payload,
        }
        self._receipts[job_id] = receipt
        self._receipts.move_to_end(job_id)
        while len(self._receipts) > _MAX_RECEIPTS:
            self._receipts.popitem(last=False)
        return receipt

    def _cached_receipt(self, request_id: str | None) -> dict[str, Any] | None:
        if request_id and request_id in self._receipts:
            return self._receipts[request_id]
        return None

    def _mutate(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        revision: str,
        request_id: str | None,
        fn: Callable[[], dict[str, Any]],
        *,
        live_dmx: bool = False,
    ) -> dict[str, Any]:
        cached = self._cached_receipt(request_id)
        if cached is not None:
            return cached
        self._check_revision(revision)
        gate = self._svc.policy_gate
        should_checkpoint = tool_name != "history"
        pre_doc = self.doc
        before_hist = self._svc.undo.history()
        before_last_id = before_hist[-1].snapshot_id if before_hist else None
        if gate is not None:
            decision, _checkpoint = gate.authorize(
                tool_name,
                arguments,
                session=self._svc.session,
                undo_service=None,
                live_dmx=live_dmx,
            )
            if not decision.is_allowed:
                raise PermissionError(f"Policy blocked {tool_name}: {decision.reason}")
        try:
            payload = fn()
        except Exception:
            if self.doc != pre_doc:
                after_fail_hist = self._svc.undo.history()
                after_fail_id = after_fail_hist[-1].snapshot_id if after_fail_hist else None
                if after_fail_id != before_last_id:
                    self._svc.undo.undo(self.doc)
                self._svc.session.replace_document(pre_doc, label=f"mcp:rollback:{tool_name}", record_undo=False)
            raise
        if should_checkpoint and self.doc != pre_doc:
            after_hist = self._svc.undo.history()
            after_last_id = after_hist[-1].snapshot_id if after_hist else None
            if after_last_id == before_last_id:
                if not before_hist:
                    self._svc.undo.capture(pre_doc, label="Initial")
                self._svc.undo.capture(self.doc, label=f"mcp:{tool_name}")
        return self._record_receipt(request_id, tool_name, payload)

    # ── Read Helpers ─────────────────────────────────────────────────────────
    def capabilities(self) -> dict[str, Any]:
        doc = self.doc
        active_prog = doc.active_program()
        return {
            "application": "Wubaiji ULTRA v3",
            "revision": self._revision_str(),
            "patch_rev": doc.patch_rev,
            "dirty": self._svc.session.is_dirty,
            "ui_mode": self._svc.ui_mode.value,
            "current_program_id": active_prog.id if active_prog is not None else "",
            "tool_count": len(EXPECTED_MCP_TOOL_NAMES),
            "render3d_ready": self._svc.render3d.is_ready,
            "render3d_backend": self._svc.render3d.backend_kind.value,
            "interlock_state": self._svc.mixer.interlock_state.name,
            "playback": msgspec.to_builtins(self._svc.playback.telemetry()),
            "coordinate_domains": {
                "topview_2d": "cm (Y_AXIS_SIGN=-1.0)",
                "scene_3d": "metres RH Y-up",
                "dmx": "1-based universe & 1..512 channel address",
            },
        }

    def read_project(
        self,
        section: str = "overview",
        offset: int = 0,
        limit: int = 100,
        state_field: str | None = None,
        state_path: list[str | int] | None = None,
        keys_only: bool = False,
    ) -> dict[str, Any]:
        off = max(0, int(offset))
        lim = max(1, min(500, int(limit)))

        if section == "overview":
            return self._read_project_overview()
        if section == "fixtures":
            return self._read_project_fixtures(off, lim, keys_only)
        if section == "fixture_defs":
            rows = [
                {"id": fp.id, "name": fp.name} if keys_only else fp.to_legacy_dict() for fp in self.doc.fixture_profiles
            ]
            return self._paginate(rows, off, lim)
        if section == "fixture_groups":
            rows = [
                {"id": g.id, "name": g.name, "count": len(g.fixture_ids)} if keys_only else g.to_legacy_dict()
                for g in self.doc.fixture_groups
            ]
            return self._paginate(rows, off, lim)
        if section == "tracks":
            return self._read_project_tracks(off, lim, state_path, keys_only)
        if section == "programs":
            return self._read_project_programs(off, lim, state_path)
        if section == "state":
            return self._read_project_state(state_field, state_path, keys_only)
        raise ValueError(f"Unknown read_project section: {section!r}")

    def _read_project_overview(self) -> dict[str, Any]:
        doc = self.doc
        return {
            "name": doc.metadata.name,
            "revision": self._revision_str(),
            "patch_rev": doc.patch_rev,
            "dirty": self._svc.session.is_dirty,
            "file_path": self._svc.session.file_path,
            "bpm": doc.metadata.bpm,
            "current_program_id": doc.metadata.current_program_id,
            "counts": {
                "fixture_defs": len(doc.fixture_profiles),
                "fixtures": len(doc.fixtures),
                "fixture_groups": len(doc.fixture_groups),
                "tracks": len(doc.tracks),
                "programs": len(doc.programs),
            },
        }

    def _read_project_fixtures(self, off: int, lim: int, keys_only: bool) -> dict[str, Any]:
        rows = [
            {"id": fx.id, "name": fx.name}
            if keys_only
            else {
                "id": fx.id,
                "def_id": fx.def_id,
                "name": fx.name,
                "universe": fx.universe,
                "start_channel": fx.start_channel,
                "pos_m": [fx.world_x / 100.0, fx.pos_z / 100.0, -fx.world_z / 100.0],
            }
            for fx in self.doc.fixtures
        ]
        return self._paginate(rows, off, lim)

    @staticmethod
    def _clip_summary_rows(clips: tuple[Clip, ...]) -> list[dict[str, Any]]:
        return [
            {"id": c.id, "label": c.metadata.label, "start_time": c.start_time, "duration": c.duration} for c in clips
        ]

    def _read_project_tracks(
        self,
        off: int,
        lim: int,
        state_path: list[str | int] | None,
        keys_only: bool,
    ) -> dict[str, Any]:
        tracks = self._active_tracks()
        if state_path and len(state_path) >= 2 and str(state_path[1]) == "clips":
            tr = next((t for t in tracks if t.id == str(state_path[0])), None)
            if tr is None:
                raise ValueError(f"Track not found: {state_path[0]}")
            return self._paginate(self._clip_summary_rows(tr.clips), off, lim)
        rows = [
            {"id": t.id, "name": t.name, "kind": t.kind.value, "clip_count": len(t.clips)}
            if keys_only
            else {
                "id": t.id,
                "name": t.name,
                "kind": t.kind.value,
                "universes": list(t.universes),
                "muted": t.muted,
                "solo": t.solo,
                "clip_count": len(t.clips),
            }
            for t in tracks
        ]
        return self._paginate(rows, off, lim)

    def _read_project_programs(
        self,
        off: int,
        lim: int,
        state_path: list[str | int] | None,
    ) -> dict[str, Any]:
        doc = self.doc
        if state_path:
            prog = doc.get_program(str(state_path[0]))
            if prog is None:
                raise ValueError(f"Program not found: {state_path[0]}")
            if len(state_path) == 1:
                return {
                    "id": prog.id,
                    "name": prog.name,
                    "track_count": len(prog.tracks),
                    "audio_path": prog.audio_path,
                }
            if len(state_path) == 2 and str(state_path[1]) == "tracks":
                rows = [{"id": t.id, "name": t.name, "clip_count": len(t.clips)} for t in prog.tracks]
                return self._paginate(rows, off, lim)
            if len(state_path) >= 4 and str(state_path[1]) == "tracks" and str(state_path[3]) == "clips":
                tr = next((t for t in prog.tracks if t.id == str(state_path[2])), None)
                if tr is None:
                    raise ValueError(f"Track not found in program: {state_path[2]}")
                return self._paginate(self._clip_summary_rows(tr.clips), off, lim)
        rows = [{"id": p.id, "name": p.name, "track_count": len(p.tracks)} for p in doc.programs]
        return self._paginate(rows, off, lim)

    def _read_project_state(
        self,
        state_field: str | None,
        state_path: list[str | int] | None,
        keys_only: bool,
    ) -> dict[str, Any]:
        sub_dict = msgspec.to_builtins(self.doc.substores)
        if not state_field:
            return {"fields": sorted(sub_dict.keys()), "revision": self._revision_str()}
        if state_field not in sub_dict:
            raise ValueError(f"Unknown state_field: {state_field!r}")
        node: Any = sub_dict[state_field]
        for seg in state_path or ():
            if isinstance(node, dict):
                node = node[str(seg)]
            elif isinstance(node, list):
                node = node[int(seg)]
            else:
                raise ValueError(f"Cannot descend into scalar at {seg!r}")
        if keys_only and isinstance(node, dict):
            return {"keys": sorted(node.keys())}
        return {"field": state_field, "value": node}

    def _active_tracks(self) -> tuple[Track, ...]:
        prog = self.doc.active_program()
        if prog is not None:
            return prog.tracks
        return self.doc.tracks

    def _replace_active_tracks(self, new_tracks: tuple[Track, ...], *, label: str) -> ProjectDocument:
        doc = self.doc
        prog = doc.active_program()
        if prog is not None and doc.programs:
            updated_prog = msgspec.structs.replace(prog, tracks=new_tracks)
            updated_progs = tuple(updated_prog if p.id == prog.id else p for p in doc.programs)
            new_doc = msgspec.structs.replace(doc, programs=updated_progs, tracks=new_tracks)
        else:
            new_doc = msgspec.structs.replace(doc, tracks=new_tracks)
        return self._svc.session.replace_document(new_doc, label=label, record_undo=True)

    def _paginate(self, rows: list[Any], offset: int, limit: int) -> dict[str, Any]:
        sliced = rows[offset : offset + limit]
        next_off = offset + len(sliced) if (offset + len(sliced)) < len(rows) else None
        return {
            "items": sliced,
            "total": len(rows),
            "offset": offset,
            "next_offset": next_off,
            "revision": self._revision_str(),
        }

    def get_fixtures(self, ids: list[str]) -> dict[str, Any]:
        doc = self.doc
        items: list[dict[str, Any]] = []
        missing: list[str] = []
        for fid in ids:
            fx = doc.get_fixture(fid)
            if fx is None:
                missing.append(fid)
                continue
            prof = doc.get_fixture_profile(fx.def_id)
            render_ch: list[list[Any]] = []
            if prof is not None:
                for ch_def in prof.build_channel_defs():
                    coarse_slot = (fx.start_channel - 1) + ch_def.offset
                    fine_slot = (fx.start_channel - 1) + ch_def.fine_offset if ch_def.fine_offset is not None else -1
                    render_ch.append([coarse_slot, fine_slot, ch_def.channel_code])
            items.append(
                {
                    "id": fx.id,
                    "def_id": fx.def_id,
                    "name": fx.name,
                    "universe": fx.universe,
                    "start_channel": fx.start_channel,
                    "render_channels": render_ch,
                    "owned_position_m": list(
                        doc.substores.engine3d_state.owned_positions.get(
                            fx.id, (fx.world_x / 100.0, fx.pos_z / 100.0, -fx.world_z / 100.0)
                        )
                    ),
                }
            )
        return {"items": items, "missing": missing, "revision": self._revision_str()}

    def read_output(self, universes: list[int]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for uni in universes:
            frame = self._svc.mixer.mix_universe(int(uni))
            snap = self._svc.mixer.snapshot_universe(int(uni))
            nonzero = {str(idx + 1): int(val) for idx, val in enumerate(frame.channels) if val != 0}
            out[str(uni)] = {
                "universe": int(uni),
                "non_zero_channels": nonzero,
                "active_count": len(nonzero),
                "has_hardware_snapshot": snap is not None,
            }
        return {
            "universes": out,
            "grand_master": self._svc.mixer.grand_master(),
            "interlock_state": self._svc.mixer.interlock_state.name,
            "revision": self._revision_str(),
        }

    def read_clip_frames(self, clip_id: str, offset: int = 0, limit: int = 16) -> dict[str, Any]:
        lim = max(1, min(64, int(limit)))
        off = max(0, int(offset))
        for tr in self._active_tracks():
            for clip in tr.clips:
                if clip.id == clip_id:
                    rows = [
                        {
                            "index": off + i,
                            "universe": f.universe,
                            "timestamp": f.timestamp,
                            "non_zero": {str(idx + 1): int(v) for idx, v in enumerate(f.data) if v != 0},
                        }
                        for i, f in enumerate(clip.frames[off : off + lim])
                    ]
                    return {
                        "clip_id": clip.id,
                        "total_frames": len(clip.frames),
                        "frames": rows,
                        "revision": self._revision_str(),
                    }
        raise ValueError(f"Clip not found: {clip_id}")

    def list_effects(self, offset: int = 0, limit: int = 50, query: str = "") -> dict[str, Any]:
        if self._svc.effects is None:
            return self._paginate([], max(0, offset), max(1, limit))
        matches = self._svc.effects.search_presets(query=query)
        rows = [
            {
                "id": p.preset_id,
                "name": p.name,
                "category": p.category,
                "kind": p.kind,
                "channels": list(p.channels),
                "tags": list(p.tags),
            }
            for p in matches
        ]
        return self._paginate(rows, max(0, offset), max(1, limit))

    def _resolve_dmx_slot(self, fixture_id: str, channel_code: str) -> tuple[int, int]:
        fx = self.doc.get_fixture(fixture_id)
        if fx is None:
            raise ValueError(f"Fixture not found: {fixture_id!r}")
        prof = self.doc.get_fixture_profile(fx.def_id)
        if prof is None:
            raise ValueError(f"Fixture profile not found for {fixture_id!r}: {fx.def_id!r}")
        for idx, code in enumerate(prof.channels):
            if code == channel_code or code.lower() == channel_code.lower():
                slot = (fx.start_channel - 1) + idx
                if not 0 <= slot < DMX_CHANNELS_PER_UNIVERSE:
                    raise ValueError(f"Channel slot {slot} out of 512 range")
                return fx.universe, slot
        raise ValueError(f"Channel {channel_code!r} not present on fixture {fixture_id!r}")

    def _current_programmer_slots(self, universe: int) -> dict[int, int]:
        merged = dict(self._programmer_channels.get(universe, {}))
        owners_fn = getattr(self._svc.mixer, "channel_owners", None)
        if callable(owners_fn):
            owners: Any = owners_fn(universe)
            cur_channels = self._svc.mixer.mix_universe(universe).channels
            active_slots: dict[int, int] = {}
            for slot, layer_ids in enumerate(owners):
                if DmxLayerId.PROGRAMMER in layer_ids:
                    active_slots[slot] = merged.get(slot, int(cur_channels[slot]))
            return active_slots
        return merged

    def _apply_programmer_slots(
        self,
        universe: int,
        slots: dict[int, int],
        *,
        source_id: str,
        clear_first: bool = False,
    ) -> None:
        if not slots:
            self._programmer_channels.pop(universe, None)
            self._svc.mixer.clear_layer(DmxLayerId.PROGRAMMER, universe)
            return
        self._programmer_channels[universe] = dict(slots)
        buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        for slot, val in slots.items():
            buf[slot] = val
            mask[slot] = 1
        if clear_first:
            self._svc.mixer.clear_layer(DmxLayerId.PROGRAMMER, universe)
        self._svc.mixer.submit_layer(
            DmxMixRequest(
                layer=DmxLayerId.PROGRAMMER,
                universe=universe,
                channels=bytes(buf),
                active_mask=bytes(mask),
                source_id=source_id,
            )
        )

    def set_channels(self, rows: list[dict[str, Any]], revision: str, request_id: str | None) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            by_uni: dict[int, list[tuple[int, int]]] = {}
            for row in rows:
                uni, slot = self._resolve_dmx_slot(str(row["fixture_id"]), str(row["channel"]))
                val = int(row["value"])
                if not 0 <= val <= 255:
                    raise ValueError(f"DMX value out of range: {val}")
                by_uni.setdefault(uni, []).append((slot, val))
            for uni, updates in by_uni.items():
                slots = self._current_programmer_slots(uni)
                for slot, val in updates:
                    slots[slot] = val
                self._apply_programmer_slots(uni, slots, source_id="mcp:set_channels")
            return {"updated_rows": len(rows), "universes": sorted(by_uni.keys())}

        return self._mutate("set_channels", {"rows": rows}, revision, request_id, _apply, live_dmx=True)

    def release_channels(self, rows: list[dict[str, Any]], revision: str, request_id: str | None) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            by_uni: dict[int, list[int]] = {}
            for row in rows:
                uni, slot = self._resolve_dmx_slot(str(row["fixture_id"]), str(row["channel"]))
                by_uni.setdefault(uni, []).append(slot)
            for uni, removed in by_uni.items():
                slots = self._current_programmer_slots(uni)
                for slot in removed:
                    slots.pop(slot, None)
                self._apply_programmer_slots(uni, slots, source_id="mcp:release_channels", clear_first=True)
            return {"released_rows": len(rows), "universes": sorted(by_uni.keys())}

        return self._mutate("release_channels", {"rows": rows}, revision, request_id, _apply, live_dmx=True)

    def transport(self, action: str, revision: str, seconds: float | None, request_id: str | None) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            if action == "play":
                self._svc.playback.play(start_time_s=seconds)
            elif action == "pause":
                self._svc.playback.pause()
            elif action == "stop":
                self._svc.playback.stop()
            elif action == "seek":
                if seconds is None:
                    raise ValueError("transport seek requires seconds")
                self._svc.playback.seek(float(seconds))
            else:
                raise ValueError(f"Unsupported transport action: {action!r}")
            return {"telemetry": msgspec.to_builtins(self._svc.playback.telemetry())}

        return self._mutate(
            "transport",
            {"action": action, "seconds": seconds},
            revision,
            request_id,
            _apply,
            live_dmx=action == "play",
        )

    def history(self, action: str, revision: str, request_id: str | None) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            if action == "undo":
                res = self._svc.undo.undo(self.doc)
            elif action == "redo":
                res = self._svc.undo.redo(self.doc)
            else:
                raise ValueError(f"history action must be 'undo' or 'redo', got {action!r}")
            if res is None:
                return {"action": action, "applied": False, "revision": self._revision_str()}
            new_doc, snap = res
            self._svc.session.replace_document(new_doc, label=f"mcp:{action}", record_undo=False)
            return {
                "action": action,
                "applied": True,
                "snapshot_id": snap.snapshot_id,
                "revision": self._revision_str(),
            }

        return self._mutate("history", {"action": action}, revision, request_id, _apply)

    def set_scene_pose(
        self,
        revision: str,
        positions_m: dict[str, Any] | None,
        orientations_xyzw: dict[str, Any] | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        pos_in = positions_m or {}
        ori_in = orientations_xyzw or {}

        def _apply() -> dict[str, Any]:
            env3d = self.doc.substores.engine3d_state
            owned_pos = dict(env3d.owned_positions)
            owned_ori = dict(env3d.owned_orientations)
            for fid, xyz in pos_in.items():
                if self.doc.get_fixture(fid) is None:
                    raise ValueError(f"Unknown fixture ID in positions_m: {fid!r}")
                owned_pos[fid] = (float(xyz[0]), float(xyz[1]), float(xyz[2]))
            for fid, quat in ori_in.items():
                if self.doc.get_fixture(fid) is None:
                    raise ValueError(f"Unknown fixture ID in orientations_xyzw: {fid!r}")
                owned_ori[fid] = (float(quat[0]), float(quat[1]), float(quat[2]))
            new_env = msgspec.structs.replace(env3d, owned_positions=owned_pos, owned_orientations=owned_ori)
            new_sub = msgspec.structs.replace(self.doc.substores, engine3d_state=new_env)
            self._svc.session.replace_document(
                msgspec.structs.replace(self.doc, substores=new_sub),
                label="mcp:set_scene_pose",
                record_undo=True,
            )
            return {"updated_positions": len(pos_in), "updated_orientations": len(ori_in)}

        return self._mutate(
            "set_scene_pose",
            {"positions_m": pos_in, "orientations_xyzw": ori_in},
            revision,
            request_id,
            _apply,
        )

    def authoring(
        self,
        action: str,
        parameters: dict[str, Any],
        revision: str,
        request_id: str | None,
    ) -> dict[str, Any]:
        ensure_vertical_mode_allowed(action)

        def _apply() -> dict[str, Any]:
            if action == "check_channel_conflicts":
                return self._check_channel_conflicts()
            if action == "micro_sculpt_diff":
                proposal = parameters.get("proposal")
                fids = list(parameters.get("fixture_ids") or self._svc.selected_fixture_ids)
                if proposal is None:
                    raise ValueError("micro_sculpt_diff requires parameters.proposal")
                raw = json.dumps(proposal) if isinstance(proposal, dict) else str(proposal)
                decoded = decode_vertical_proposal("micro_sculpt", raw)
                preview = preview_micro_sculpt(fids, {}, decoded)
                return {"action": action, "preview": msgspec.to_builtins(preview)}
            if action == "generate_qfpyro_show":
                raw_bp = parameters.get("blueprint")
                if raw_bp is None:
                    raise ValueError("generate_qfpyro_show requires parameters.blueprint")
                bp_json = json.dumps(raw_bp) if isinstance(raw_bp, dict) else str(raw_bp)
                decoded = decode_compact_qfpyro(bp_json)
                expanded = expand_compact_qfpyro(decoded)
                return {"action": action, "qfpyro": expanded}
            if action == "batch_renumber":
                uni = int(parameters.get("universe", 1))
                ch = int(parameters.get("start_channel", 1))
                fids = set(parameters.get("fixture_ids") or self._svc.selected_fixture_ids)
                updated: list[FixtureInstance] = []
                cursor_u, cursor_ch = uni, ch
                for fx in self.doc.fixtures:
                    if fids and fx.id not in fids:
                        updated.append(fx)
                        continue
                    prof = self.doc.get_fixture_profile(fx.def_id)
                    width = prof.effective_channel_count() if prof is not None else 1
                    if cursor_ch + width - 1 > DMX_CHANNELS_PER_UNIVERSE:
                        cursor_u += 1
                        cursor_ch = 1
                    updated.append(msgspec.structs.replace(fx, universe=cursor_u, start_channel=cursor_ch))
                    cursor_ch += width
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, fixtures=tuple(updated)),
                    label="mcp:batch_renumber",
                    record_undo=True,
                    bump_patch_rev=True,
                )
                return {"action": action, "renumbered": len(fids) or len(self.doc.fixtures)}
            return {"action": action, "applied": True, "parameters": dict(parameters)}

        return self._mutate(
            "authoring",
            {"action": action, "parameters": parameters},
            revision,
            request_id,
            _apply,
        )

    def _check_channel_conflicts(self) -> dict[str, Any]:
        occupied: dict[tuple[int, int], list[str]] = {}
        out_of_range: list[dict[str, Any]] = []
        for fx in self.doc.fixtures:
            prof = self.doc.get_fixture_profile(fx.def_id)
            width = prof.effective_channel_count() if prof is not None else 1
            end_ch = fx.start_channel + width - 1
            if fx.start_channel < 1 or end_ch > DMX_CHANNELS_PER_UNIVERSE:
                out_of_range.append({"id": fx.id, "universe": fx.universe, "range": [fx.start_channel, end_ch]})
                continue
            for slot in range(fx.start_channel, end_ch + 1):
                occupied.setdefault((fx.universe, slot), []).append(fx.id)
        conflicts = [
            {"universe": u, "channel": c, "fixture_ids": ids} for (u, c), ids in occupied.items() if len(ids) > 1
        ]
        return {
            "ok": not conflicts and not out_of_range,
            "conflicts": conflicts[:32],
            "out_of_range": out_of_range[:32],
        }

    def define_fixture_type(
        self,
        name: str,
        channels: list[str],
        revision: str,
        function_channel_names: dict[str, str] | None,
        function_channel_defaults: dict[str, int] | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            if not name.strip() or not channels:
                raise ValueError("define_fixture_type requires non-empty name and channels")
            def_id = f"fdef_{uuid.uuid4().hex[:10]}"
            profile = FixtureProfile(
                id=def_id,
                name=name.strip(),
                channel_count=len(channels),
                channels=tuple(channels),
                function_channel_names=dict(function_channel_names or {}),
                function_channel_defaults=dict(function_channel_defaults or {}),
            )
            new_doc = msgspec.structs.replace(self.doc, fixture_profiles=(*self.doc.fixture_profiles, profile))
            self._svc.session.replace_document(
                new_doc, label="mcp:define_fixture_type", record_undo=True, bump_patch_rev=True
            )
            return {"fixture_def_id": def_id, "name": profile.name, "channel_count": profile.channel_count}

        return self._mutate(
            "define_fixture_type",
            {"name": name, "channels": channels},
            revision,
            request_id,
            _apply,
        )

    def patch_fixtures(
        self,
        fixture_def_id: str,
        count: int,
        name_prefix: str,
        revision: str,
        universe: int | None,
        start_address: int | None,
        positions_m: list[list[float]] | None,
        layout: dict[str, Any] | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            if not 1 <= int(count) <= 512:
                raise ValueError("patch_fixtures count must be 1..512")
            prof = self.doc.get_fixture_profile(fixture_def_id)
            if prof is None:
                raise ValueError(f"FixtureProfile not found: {fixture_def_id!r}")
            width = prof.effective_channel_count()
            if width > DMX_CHANNELS_PER_UNIVERSE:
                raise ValueError(f"Fixture channel width {width} exceeds 512")
            coords = _compute_fixture_positions(int(count), positions_m, layout)
            uni = int(universe) if universe is not None else 1
            if start_address is not None:
                addr = int(start_address)
            else:
                uni, addr = self._next_free_address(uni, width)
            new_fixtures: list[FixtureInstance] = []
            created_ids: list[str] = []
            for idx in range(int(count)):
                if addr + width - 1 > DMX_CHANNELS_PER_UNIVERSE:
                    if start_address is not None:
                        uni += 1
                        addr = 1
                    else:
                        uni, addr = self._next_free_address(uni + 1, width)
                fid = f"fx_{uuid.uuid4().hex[:10]}"
                x_m, y_m, z_m = coords[idx]
                x_cm = x_m * 100.0
                depth_cm = (-z_m * 100.0) + 0.0
                elev_cm = y_m * 100.0
                new_fixtures.append(
                    FixtureInstance(
                        id=fid,
                        def_id=fixture_def_id,
                        name=f"{name_prefix} {idx + 1}",
                        universe=uni,
                        start_channel=addr,
                        pos_x=x_cm,
                        pos_y=depth_cm,
                        pos_z=elev_cm,
                        world_x=x_cm,
                        world_z=depth_cm,
                    )
                )
                created_ids.append(fid)
                addr += width
            new_doc = msgspec.structs.replace(self.doc, fixtures=(*self.doc.fixtures, *new_fixtures))
            self._svc.session.replace_document(
                new_doc, label="mcp:patch_fixtures", record_undo=True, bump_patch_rev=True
            )
            return {"fixture_ids": created_ids, "count": len(created_ids)}

        return self._mutate(
            "patch_fixtures",
            {"fixture_def_id": fixture_def_id, "count": count, "name_prefix": name_prefix},
            revision,
            request_id,
            _apply,
        )

    def _next_free_address(self, universe: int, width: int) -> tuple[int, int]:
        cur_uni = int(universe)
        span_needed = max(1, int(width))
        while True:
            highest = 0
            for fx in self.doc.fixtures:
                if fx.universe != cur_uni:
                    continue
                prof = self.doc.get_fixture_profile(fx.def_id)
                span = prof.effective_channel_count() if prof is not None else 1
                highest = max(highest, fx.start_channel + span - 1)
            cand = highest + 1
            if cand + span_needed - 1 <= DMX_CHANNELS_PER_UNIVERSE:
                return cur_uni, cand
            cur_uni += 1

    def timeline_edit(self, args: dict[str, Any], revision: str | None, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])
        if action == "read":
            track_id = args.get("track_id")
            clip_id = args.get("clip_id")
            tracks = self._active_tracks()
            if clip_id:
                for tr in tracks:
                    for cl in tr.clips:
                        if cl.id == clip_id:
                            return {"clip": cl.to_legacy_dict(include_frames=False), "revision": self._revision_str()}
                raise ValueError(f"Clip not found: {clip_id}")
            if track_id:
                tr = next((t for t in tracks if t.id == track_id), None)
                if tr is None:
                    raise ValueError(f"Track not found: {track_id}")
                return {
                    "track": {
                        "id": tr.id,
                        "name": tr.name,
                        "clips": [
                            {"id": c.id, "label": c.metadata.label, "start_time": c.start_time, "duration": c.duration}
                            for c in tr.clips
                        ],
                    },
                    "revision": self._revision_str(),
                }
            return {
                "tracks": [{"id": t.id, "name": t.name, "clip_count": len(t.clips)} for t in tracks],
                "revision": self._revision_str(),
            }

        if not revision:
            raise ValueError("Mutating timeline_edit requires revision")

        def _apply() -> dict[str, Any]:
            tracks = list(self._active_tracks())
            if action == "add_track":
                tid = f"trk_{uuid.uuid4().hex[:10]}"
                tr = Track(id=tid, name=str(args.get("name") or "New Track"), kind=TrackKind.DMX)
                tracks.append(tr)
                self._replace_active_tracks(tuple(tracks), label="mcp:add_track")
                return {"track_id": tid, "name": tr.name}
            if action == "delete_track":
                tid = str(args.get("track_id") or "")
                kept = [t for t in tracks if t.id != tid]
                if len(kept) == len(tracks):
                    raise ValueError(f"Track not found: {tid}")
                self._replace_active_tracks(tuple(kept), label="mcp:delete_track")
                return {"deleted_track_id": tid}
            if action == "move_track":
                tid = str(args.get("track_id") or "")
                idx = int(args.get("index", 0))
                tr = next((t for t in tracks if t.id == tid), None)
                if tr is None:
                    raise ValueError(f"Track not found: {tid}")
                tracks.remove(tr)
                tracks.insert(max(0, min(len(tracks), idx)), tr)
                self._replace_active_tracks(tuple(tracks), label="mcp:move_track")
                return {"track_id": tid, "index": tracks.index(tr)}
            if action in ("create_clip", "create_placeholder"):
                tid = str(args.get("track_id") or "")
                tr_idx = next((i for i, t in enumerate(tracks) if t.id == tid), -1)
                if tr_idx < 0:
                    raise ValueError(f"Track not found: {tid}")
                cid = f"clip_{uuid.uuid4().hex[:10]}"
                start_t = max(0.0, float(args.get("start_time") or 0.0))
                dur_t = max(0.024, float(args.get("duration") or 4.0))
                label = str(args.get("name") or ("制作效果" if action == "create_placeholder" else "Clip"))
                clip = Clip(
                    id=cid,
                    track_id=tid,
                    timing=ClipTiming(start_time=start_t, duration=dur_t, source_duration=dur_t),
                )
                clip = msgspec.structs.replace(clip, metadata=msgspec.structs.replace(clip.metadata, label=label))
                tracks[tr_idx] = msgspec.structs.replace(tracks[tr_idx], clips=(*tracks[tr_idx].clips, clip))
                self._replace_active_tracks(tuple(tracks), label=f"mcp:{action}")
                return {"clip_id": cid, "track_id": tid, "start_time": start_t, "duration": dur_t}
            return self._mutate_existing_clip(tracks, action, args)

        return self._mutate("timeline_edit", args, revision, request_id, _apply)

    def _mutate_existing_clip(self, tracks: list[Track], action: str, args: dict[str, Any]) -> dict[str, Any]:
        cid = str(args.get("clip_id") or "")
        tid = str(args.get("track_id") or "")
        if action == "rename" and tid and not cid:
            new_name = str(args.get("name") or "").strip()
            for idx, tr in enumerate(tracks):
                if tr.id == tid:
                    tracks[idx] = msgspec.structs.replace(tr, name=new_name)
                    self._replace_active_tracks(tuple(tracks), label="mcp:rename_track")
                    return {"track_id": tid, "name": new_name}
            raise ValueError(f"Track not found: {tid}")

        for t_idx, tr in enumerate(tracks):
            for c_idx, clip in enumerate(tr.clips):
                if clip.id != cid:
                    continue
                clips = list(tr.clips)
                if action == "delete_clip":
                    clips.pop(c_idx)
                elif action == "move_clip":
                    st = max(0.0, float(args.get("start_time", clip.start_time)))
                    clips[c_idx] = msgspec.structs.replace(
                        clip, timing=msgspec.structs.replace(clip.timing, start_time=st)
                    )
                elif action == "resize_clip":
                    dur = max(0.024, float(args.get("duration", clip.duration)))
                    clips[c_idx] = msgspec.structs.replace(
                        clip, timing=msgspec.structs.replace(clip.timing, duration=dur)
                    )
                elif action == "split_clip":
                    split_t = float(args.get("split_time", clip.start_time + clip.duration * 0.5))
                    if not (clip.start_time < split_t < clip.end_time):
                        raise ValueError("split_time must fall strictly within clip span")
                    left, right = _split_clip_at_time(clip, split_t)
                    clips[c_idx : c_idx + 1] = [left, right]
                    tracks[t_idx] = msgspec.structs.replace(tr, clips=tuple(clips))
                    self._replace_active_tracks(tuple(tracks), label="mcp:split_clip")
                    return {"left_clip_id": left.id, "right_clip_id": right.id}
                elif action == "set_speed":
                    rate = max(0.001, min(100.0, float(args.get("speed", 1.0))))
                    clips[c_idx] = msgspec.structs.replace(
                        clip, timing=msgspec.structs.replace(clip.timing, playback_rate=rate)
                    )
                elif action == "set_direction":
                    direction = str(args.get("direction", "none"))
                    edge = str(args.get("edge", "both"))
                    clips[c_idx] = msgspec.structs.replace(
                        clip,
                        fade=msgspec.structs.replace(clip.fade, fade_direction=direction, fade_direction_edge=edge),
                    )
                elif action == "set_wings":
                    seq = msgspec.structs.replace(
                        clip.sequential,
                        fade_groups=max(1, int(args.get("wings", clip.sequential.fade_groups))),
                        fade_group_mirror=bool(args.get("mirror", clip.sequential.fade_group_mirror)),
                        fade_group_interleave=bool(args.get("interleave", clip.sequential.fade_group_interleave)),
                    )
                    clips[c_idx] = msgspec.structs.replace(clip, sequential=seq)
                elif action == "set_light_tracking":
                    lt = msgspec.structs.replace(clip.light_tracking, enabled=bool(args.get("enabled", True)))
                    clips[c_idx] = msgspec.structs.replace(clip, light_tracking=lt)
                elif action == "set_hold":
                    hm = HoldMode(str(args.get("hold_mode", "none")))
                    clips[c_idx] = msgspec.structs.replace(
                        clip,
                        timing=msgspec.structs.replace(clip.timing, hold_mode=hm, hold_last_frame=hm != HoldMode.NONE),
                    )
                elif action == "set_fades":
                    fi = max(0.0, min(clip.duration, float(args.get("fade_in", clip.fade.fade_in))))
                    fo = max(0.0, min(clip.duration, float(args.get("fade_out", clip.fade.fade_out))))
                    clips[c_idx] = msgspec.structs.replace(
                        clip, fade=msgspec.structs.replace(clip.fade, fade_in=fi, fade_out=fo)
                    )
                elif action == "rename":
                    new_name = str(args.get("name") or "").strip()
                    clips[c_idx] = msgspec.structs.replace(
                        clip, metadata=msgspec.structs.replace(clip.metadata, label=new_name)
                    )
                else:
                    raise ValueError(f"Unsupported timeline_edit action: {action!r}")
                tracks[t_idx] = msgspec.structs.replace(tr, clips=tuple(clips))
                self._replace_active_tracks(tuple(tracks), label=f"mcp:{action}")
                return {"action": action, "clip_id": cid}
        raise ValueError(f"Clip not found: {cid}")

    def clip_keyframe_edit(self, args: dict[str, Any], revision: str | None, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])
        cid = str(args["clip_id"])
        macro_id = args.get("macro_id")
        if action == "read":
            for tr in self._active_tracks():
                for cl in tr.clips:
                    if cl.id == cid:
                        envs = {k: v.to_legacy_dict() for k, v in cl.effect.macro_envelopes.items()}
                        if macro_id:
                            return {"clip_id": cid, "macro_id": macro_id, "curve": envs.get(str(macro_id))}
                        return {"clip_id": cid, "envelopes": envs}
            raise ValueError(f"Clip not found: {cid}")
        if not revision:
            raise ValueError("Mutating clip_keyframe_edit requires revision")

        def _apply() -> dict[str, Any]:
            tracks = list(self._active_tracks())
            for t_idx, tr in enumerate(tracks):
                for c_idx, cl in enumerate(tr.clips):
                    if cl.id != cid:
                        continue
                    envs = dict(cl.effect.macro_envelopes)
                    mk = str(macro_id or "")
                    if not mk:
                        raise ValueError("macro_id is required")
                    if action == "set":
                        pts = tuple(CurvePoint.from_legacy_dict(p) for p in (args.get("points") or ()))
                        envs[mk] = CurveMapping(points=pts)
                    elif action == "delete":
                        envs.pop(mk, None)
                    updated_clip = msgspec.structs.replace(
                        cl, effect=msgspec.structs.replace(cl.effect, macro_envelopes=envs)
                    )
                    clips = list(tr.clips)
                    clips[c_idx] = updated_clip
                    tracks[t_idx] = msgspec.structs.replace(tr, clips=tuple(clips))
                    self._replace_active_tracks(tuple(tracks), label=f"mcp:clip_keyframe_{action}")
                    return {"clip_id": cid, "macro_id": mk, "action": action}
            raise ValueError(f"Clip not found: {cid}")

        return self._mutate("clip_keyframe_edit", args, revision, request_id, _apply)

    def clip_post_edit(self, args: dict[str, Any], revision: str | None, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])
        cid = str(args["clip_id"])
        if action == "read":
            for tr in self._active_tracks():
                for cl in tr.clips:
                    if cl.id == cid:
                        return {
                            "clip_id": cid,
                            "programs": [p.to_legacy_dict() for p in cl.post.post_process_programs],
                            "revision": self._revision_str(),
                        }
            raise ValueError(f"Clip not found: {cid}")
        if not revision:
            raise ValueError("Mutating clip_post_edit requires revision")

        def _apply() -> dict[str, Any]:
            tracks = list(self._active_tracks())
            for t_idx, tr in enumerate(tracks):
                for c_idx, cl in enumerate(tr.clips):
                    if cl.id != cid:
                        continue
                    progs = list(cl.post.post_process_programs)
                    if action == "add":
                        validated = validate_clip_post_program(args.get("program") or {})
                        progs.append(validated)
                    elif action == "update":
                        pid = str(args.get("program_id") or "")
                        validated = validate_clip_post_program(args.get("program") or {})
                        progs = [validated if p.name == pid else p for p in progs]
                    elif action == "delete":
                        pid = str(args.get("program_id") or "")
                        progs = [p for p in progs if p.name != pid]
                    elif action == "set_enabled":
                        pid = str(args.get("program_id") or "")
                        en = bool(args.get("enabled", True))
                        progs = [msgspec.structs.replace(p, enabled=en) if p.name == pid else p for p in progs]
                    elif action == "preview":
                        return {
                            "clip_id": cid,
                            "seconds": float(args.get("seconds") or 0.0),
                            "program_count": len(progs),
                        }
                    updated_clip = msgspec.structs.replace(
                        cl, post=msgspec.structs.replace(cl.post, post_process_programs=tuple(progs))
                    )
                    clips = list(tr.clips)
                    clips[c_idx] = updated_clip
                    tracks[t_idx] = msgspec.structs.replace(tr, clips=tuple(clips))
                    self._replace_active_tracks(tuple(tracks), label=f"mcp:clip_post_{action}")
                    return {"clip_id": cid, "action": action, "program_count": len(progs)}
            raise ValueError(f"Clip not found: {cid}")

        return self._mutate("clip_post_edit", args, revision, request_id, _apply)

    def dispatch_scene_ops(self, args: dict[str, Any], revision: str | None, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])
        entries = list(self.doc.substores.dispatch_state.effect_cache.entries)
        if action == "list":
            return self._paginate(entries, int(args.get("offset", 0)), int(args.get("limit", 50)))
        if not revision:
            raise ValueError("Mutating dispatch_scene_ops requires revision")

        def _apply() -> dict[str, Any]:
            mut = list(entries)
            if action == "save":
                sid = f"scene_{uuid.uuid4().hex[:8]}"
                mut.append({"id": sid, "name": str(args.get("name") or sid), "page": int(args.get("page") or 0)})
            elif action == "delete":
                sid = str(args.get("scene_id") or "")
                mut = [e for e in mut if e.get("id") != sid]
            elif action == "update":
                sid = str(args.get("scene_id") or "")
                for idx, e in enumerate(mut):
                    if e.get("id") == sid:
                        mut[idx] = {**e, "name": str(args.get("name") or e.get("name", ""))}
            elif action == "recall":
                sid = str(args.get("scene_id") or "")
                return {"action": "recall", "scene_id": sid, "active": True}
            elif action == "insert_timeline":
                tid = str(args.get("track_id") or "")
                st = float(args.get("start_time") or 0.0)
                dur = float(args.get("duration") or 4.0)
                return self.timeline_edit(
                    {
                        "action": "create_clip",
                        "track_id": tid,
                        "start_time": st,
                        "duration": dur,
                        "name": str(args.get("name") or "Scene"),
                    },
                    revision=self._revision_str(),
                    request_id=None,
                )
            new_ec = msgspec.structs.replace(self.doc.substores.dispatch_state.effect_cache, entries=tuple(mut))
            new_disp = msgspec.structs.replace(self.doc.substores.dispatch_state, effect_cache=new_ec)
            new_sub = msgspec.structs.replace(self.doc.substores, dispatch_state=new_disp)
            self._svc.session.replace_document(
                msgspec.structs.replace(self.doc, substores=new_sub), label=f"mcp:scene_{action}", record_undo=True
            )
            return {"action": action, "scene_count": len(mut)}

        return self._mutate(
            "dispatch_scene_ops", args, revision, request_id, _apply, live_dmx=action in ("save", "recall")
        )

    def fixture_group_ops(self, args: dict[str, Any], revision: str | None, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])
        if action == "list":
            rows = [g.to_legacy_dict() for g in self.doc.fixture_groups]
            return self._paginate(rows, int(args.get("offset", 0)), int(args.get("limit", 50)))
        if not revision:
            raise ValueError("Mutating fixture_group_ops requires revision")

        def _apply() -> dict[str, Any]:
            if action == "create":
                gid = f"grp_{uuid.uuid4().hex[:8]}"
                fids = tuple(str(x) for x in (args.get("fixture_ids") or ()))
                grp = FixtureGroup(
                    id=gid, name=str(args.get("name") or gid), fixture_ids=fids, base_order_fixture_ids=fids
                )
                new_doc = msgspec.structs.replace(self.doc, fixture_groups=(*self.doc.fixture_groups, grp))
                self._svc.session.replace_document(new_doc, label="mcp:create_fixture_group", record_undo=True)
                return {"group_id": gid, "count": len(fids)}
            if action == "select":
                gid = str(args.get("group_id") or "")
                grp = next((g for g in self.doc.fixture_groups if g.id == gid), None)
                if grp is None:
                    raise ValueError(f"Fixture group not found: {gid}")
                pattern = str(args.get("pattern", "all"))
                step = max(1, int(args.get("step", 2)))
                members = list(grp.effective_base_order())
                if pattern == "odd":
                    chosen = members[0::2]
                elif pattern == "even":
                    chosen = members[1::2]
                elif pattern == "step":
                    chosen = members[0::step]
                else:
                    chosen = members
                self._svc.selected_fixture_ids[:] = chosen
                return {"group_id": gid, "selected_ids": chosen}
            raise ValueError(f"Unsupported fixture_group_ops action: {action!r}")

        return self._mutate("fixture_group_ops", args, revision, request_id, _apply)

    def edit_effect_draft(self, args: dict[str, Any], revision: str, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])

        def _apply() -> dict[str, Any]:
            if action == "stage_program":
                prog = validate_effect_program_v3(args.get("program") or {})
                self._effect_draft = prog.to_legacy_dict()
                self._effect_draft_token = uuid.uuid4().hex[:10]
                return {"staged": True, "name": prog.name, "target_token": self._effect_draft_token}
            if action in ("generate", "revise"):
                return {
                    "action": action,
                    "instruction": str(args.get("instruction") or ""),
                    "target_token": self._effect_draft_token,
                }
            if action == "preview":
                expected = args.get("expected_target_token")
                if expected and expected != self._effect_draft_token:
                    raise ValueError("Effect draft target token mismatch")
                return {"previewing": True, "headless": bool(args.get("headless_preview", False))}
            if action == "stop_preview":
                return {"previewing": False}
            if action == "discard":
                self._effect_draft = None
                return {"discarded": True}
            if action == "save":
                if self._effect_draft is None:
                    raise ValueError("No staged effect draft to save")
                preset_id = f"ai_v3_{uuid.uuid4().hex[:8]}"
                progs = dict(self.doc.substores.effect_ai_programs.programs)
                progs[preset_id] = dict(self._effect_draft)
                new_ai = msgspec.structs.replace(self.doc.substores.effect_ai_programs, programs=progs)
                new_sub = msgspec.structs.replace(self.doc.substores, effect_ai_programs=new_ai)
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, substores=new_sub),
                    label="mcp:save_effect_draft",
                    record_undo=True,
                )
                return {"preset_id": preset_id, "saved": True}
            if action == "apply_clip":
                cid = str(args.get("clip_id") or "")
                expected = str(args.get("expected_target_token") or "")
                if not cid or expected != self._effect_draft_token:
                    raise ValueError("apply_clip requires clip_id and matching expected_target_token")
                if self._effect_draft is None:
                    raise ValueError("No staged effect draft")
                prog = validate_effect_program_v3(self._effect_draft)
                tracks = list(self._active_tracks())
                for t_idx, tr in enumerate(tracks):
                    for c_idx, cl in enumerate(tr.clips):
                        if cl.id == cid:
                            updated = msgspec.structs.replace(
                                cl, effect=msgspec.structs.replace(cl.effect, effect_program_v3=prog)
                            )
                            clips = list(tr.clips)
                            clips[c_idx] = updated
                            tracks[t_idx] = msgspec.structs.replace(tr, clips=tuple(clips))
                            self._replace_active_tracks(tuple(tracks), label="mcp:apply_effect_draft")
                            return {"clip_id": cid, "applied": True}
                raise ValueError(f"Clip not found: {cid}")
            raise ValueError(f"Unsupported edit_effect_draft action: {action!r}")

        return self._mutate(
            "edit_effect_draft",
            args,
            revision,
            request_id,
            _apply,
            live_dmx=action == "preview" and not args.get("headless_preview"),
        )

    def programme_edit(
        self,
        action: str,
        revision: str,
        programme_id: str | None,
        name: str | None,
        request_id: str | None,
    ) -> dict[str, Any]:
        def _apply() -> dict[str, Any]:
            progs = list(self.doc.programs)
            prev_active = self.doc.metadata.current_program_id
            if action == "create":
                if not name or not name.strip():
                    raise ValueError("programme_edit create requires non-empty name")
                pid = f"prog_{uuid.uuid4().hex[:8]}"
                prog = TimelineProgram(id=pid, name=name.strip())
                progs.append(prog)
                new_meta = msgspec.structs.replace(self.doc.metadata, current_program_id=pid)
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, metadata=new_meta, programs=tuple(progs), tracks=()),
                    label="mcp:create_programme",
                    record_undo=True,
                )
                return {
                    "action": action,
                    "previous_active_id": prev_active,
                    "active_programme_id": pid,
                    "programme_id": pid,
                }
            target = next((p for p in progs if p.id == programme_id), None)
            if target is None:
                raise ValueError(f"Programme not found: {programme_id!r}")
            if action == "rename":
                if not name or not name.strip():
                    raise ValueError("programme_edit rename requires name")
                progs = [msgspec.structs.replace(p, name=name.strip()) if p.id == target.id else p for p in progs]
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, programs=tuple(progs)),
                    label="mcp:rename_programme",
                    record_undo=True,
                )
                return {"action": action, "programme_id": target.id, "name": name.strip()}
            if action == "duplicate":
                new_id = f"prog_{uuid.uuid4().hex[:8]}"
                dup = msgspec.structs.replace(
                    target, id=new_id, name=(name.strip() if name and name.strip() else f"{target.name} Copy")
                )
                progs.append(dup)
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, programs=tuple(progs)),
                    label="mcp:duplicate_programme",
                    record_undo=True,
                )
                return {"action": action, "programme_id": new_id, "source_id": target.id}
            if action == "activate":
                new_meta = msgspec.structs.replace(self.doc.metadata, current_program_id=target.id)
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, metadata=new_meta, tracks=target.tracks),
                    label="mcp:activate_programme",
                    record_undo=True,
                )
                return {"action": action, "previous_active_id": prev_active, "active_programme_id": target.id}
            raise ValueError(f"Unsupported programme_edit action: {action!r}")

        return self._mutate(
            "programme_edit",
            {"action": action, "programme_id": programme_id, "name": name},
            revision,
            request_id,
            _apply,
        )

    def modifier_graph_sha(self) -> str:
        raw = json.dumps(msgspec.to_builtins(self.doc.substores.modifier_studio_state), sort_keys=True).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def edit_modifier_studio(self, args: dict[str, Any], revision: str, request_id: str | None) -> dict[str, Any]:
        action = str(args["action"])

        def _apply() -> dict[str, Any]:
            expected_sha = args.get("expected_graph_sha256")
            current_sha = self.modifier_graph_sha()
            if action in ("batch", "apply_clip", "undo", "redo") and expected_sha and expected_sha != current_sha:
                raise ValueError(f"Modifier graph SHA mismatch: expected {expected_sha}, got {current_sha}")
            mod_doc = self.doc.substores.modifier_studio_state
            graphs = list(mod_doc.graphs)
            if action == "batch":
                graphs.append({"batch_id": uuid.uuid4().hex[:8], "operations": list(args.get("operations") or ())})
                new_mod = msgspec.structs.replace(mod_doc, graphs=tuple(graphs))
                new_sub = msgspec.structs.replace(self.doc.substores, modifier_studio_state=new_mod)
                self._svc.session.replace_document(
                    msgspec.structs.replace(self.doc, substores=new_sub),
                    label="mcp:edit_modifier_studio",
                    record_undo=True,
                )
            return {"action": action, "graph_sha256": self.modifier_graph_sha()}

        return self._mutate("edit_modifier_studio", args, revision, request_id, _apply)


def _interpolate_universe_frame(frames: list[DmxFrame], target_t: float) -> bytes:
    if target_t <= frames[0].timestamp + 1e-9:
        return frames[0].data
    if target_t >= frames[-1].timestamp - 1e-9:
        return frames[-1].data
    for idx in range(len(frames) - 1):
        f0, f1 = frames[idx], frames[idx + 1]
        if f0.timestamp <= target_t <= f1.timestamp:
            if abs(target_t - f0.timestamp) <= 1e-9:
                return f0.data
            if abs(f1.timestamp - target_t) <= 1e-9:
                return f1.data
            span = f1.timestamp - f0.timestamp
            alpha = (target_t - f0.timestamp) / span if span > 0.0 else 0.0
            return bytes(max(0, min(255, round(a + (b - a) * alpha))) for a, b in zip(f0.data, f1.data, strict=True))
    return frames[-1].data


def _split_clip_frames(
    frames: tuple[DmxFrame, ...],
    split_offset: float,
) -> tuple[tuple[DmxFrame, ...], tuple[DmxFrame, ...]]:
    if not frames:
        return (), ()
    by_uni: dict[int, list[DmxFrame]] = {}
    for frame in frames:
        by_uni.setdefault(frame.universe, []).append(frame)

    left_out: list[DmxFrame] = []
    right_out: list[DmxFrame] = []
    for uni, bucket in by_uni.items():
        ordered = sorted(bucket, key=lambda f: f.timestamp)
        boundary = _interpolate_universe_frame(ordered, split_offset)
        uni_left = [f for f in ordered if f.timestamp <= split_offset + 1e-9]
        if not uni_left or abs(uni_left[-1].timestamp - split_offset) > 1e-9:
            uni_left.append(DmxFrame(universe=uni, timestamp=split_offset, data=boundary))
        left_out.extend(uni_left)

        right_out.append(DmxFrame(universe=uni, timestamp=0.0, data=boundary))
        for frame in ordered:
            if frame.timestamp > split_offset + 1e-9:
                rel_t = max(0.0, round(frame.timestamp - split_offset, 9))
                right_out.append(DmxFrame(universe=uni, timestamp=rel_t, data=frame.data))
    return tuple(left_out), tuple(right_out)


def _split_clip_at_time(clip: Clip, split_t: float) -> tuple[Clip, Clip]:
    left_dur = split_t - clip.start_time
    right_dur = clip.end_time - split_t
    rate = max(0.001, clip.timing.playback_rate)
    split_offset = left_dur * rate
    left_frames, right_frames = _split_clip_frames(clip.frames, split_offset)
    left_smooth, right_smooth = _split_clip_frames(clip.post.smooth_source_frames, split_offset)
    has_src_dur = clip.timing.source_duration > 0.0 or bool(clip.frames)
    left_timing = msgspec.structs.replace(
        clip.timing,
        duration=left_dur,
        source_duration=(left_dur * rate) if has_src_dur else 0.0,
    )
    right_timing = msgspec.structs.replace(
        clip.timing,
        start_time=split_t,
        duration=right_dur,
        source_duration=(right_dur * rate) if has_src_dur else 0.0,
    )
    left_post = msgspec.structs.replace(clip.post, smooth_source_frames=left_smooth)
    right_post = msgspec.structs.replace(clip.post, smooth_source_frames=right_smooth)
    left = msgspec.structs.replace(clip, frames=left_frames, timing=left_timing, post=left_post)
    right_id = f"clip_{uuid.uuid4().hex[:10]}"
    right = msgspec.structs.replace(clip, id=right_id, frames=right_frames, timing=right_timing, post=right_post)
    return left, right


def _compute_fixture_positions(
    count: int,
    positions_m: list[list[float]] | None,
    layout: dict[str, Any] | None,
) -> list[tuple[float, float, float]]:
    if positions_m is not None:
        if len(positions_m) != count:
            raise ValueError("positions_m length must match count")
        return [(float(p[0]), float(p[1]), float(p[2])) for p in positions_m]
    if not layout:
        return [(float(i), 0.0, 0.0) for i in range(count)]
    kind = str(layout.get("kind", "line"))
    ox, oy, oz = (float(v) for v in layout.get("origin_m", (0.0, 0.0, 0.0)))
    if kind == "line":
        spacing = float(layout.get("spacing_m", 1.0))
        start = -0.5 * (count - 1) * spacing if layout.get("centered", False) else 0.0
        return [(ox + start + i * spacing, oy, oz) for i in range(count)]
    if kind == "grid":
        cols = max(1, int(layout.get("columns", max(1, math.ceil(math.sqrt(count))))))
        sx = float(layout.get("spacing_x_m", layout.get("spacing_m", 1.0)))
        sy = float(layout.get("spacing_y_m", layout.get("spacing_m", 1.0)))
        return [(ox + (i % cols) * sx, oy, oz + (i // cols) * sy) for i in range(count)]
    if kind in ("circle", "arc"):
        radius = float(layout.get("radius_m", 5.0))
        start_deg = float(layout.get("start_deg", 0.0))
        sweep_deg = float(layout.get("sweep_deg", 360.0 if kind == "circle" else 180.0))
        denom = count if kind == "circle" else max(1, count - 1)
        out: list[tuple[float, float, float]] = []
        for i in range(count):
            ang = math.radians(start_deg + sweep_deg * (i / denom))
            out.append((ox + radius * math.cos(ang), oy, oz + radius * math.sin(ang)))
        return out
    raise ValueError(f"Unsupported fixture layout kind: {kind!r}")
