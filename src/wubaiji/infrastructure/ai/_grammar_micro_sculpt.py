"""Vertical-precision proposal decoders and `<1.5s` in-place selection micro-sculpt session."""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final

import msgspec

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxMixRequest
from wubaiji.domain.enums import DmxLayerId
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument
from wubaiji.ports.services import ILiveMixerService, IProjectSession, IUndoService

from ._grammar_specs import (
    BATCH_ACTIONS,
    MICRO_SCULPT_LATENCY_BUDGET_MS,
    SCULPT_CHANNELS,
    SCULPT_OPS,
    VERTICAL_TOKEN_BUDGET,
    GrammarValidationError,
    _parse_json_object,
    ensure_vertical_mode_allowed,
)

# =============================================================================
# Vertical Precision Proposals & `<1.5s` In-Place Selection Micro-Sculpt
# =============================================================================


class SculptCellDiff(msgspec.Struct, frozen=True):
    """Single reversible channel diff item for in-place selection micro-sculpting."""

    fixture_id: str
    channel: str
    before: int
    after: int


class MicroSculptPreview(msgspec.Struct, frozen=True):
    """Non-destructive micro-sculpt preview payload bounded by the `<1.5s` latency budget."""

    session_id: str
    decision: str  # "review" | "reject"
    diffs: tuple[SculptCellDiff, ...] = ()
    affected_ids: tuple[str, ...] = ()
    latency_ms: float = 0.0

    @property
    def within_budget(self) -> bool:
        return self.latency_ms <= MICRO_SCULPT_LATENCY_BUDGET_MS


def estimate_diff_tokens(text: str) -> int:
    stripped = str(text or "").strip()
    return 0 if not stripped else max(1, math.ceil(len(stripped) / 3))


def _is_strict_int(val: object, lo: int, hi: int) -> bool:
    return type(val) is int and lo <= val <= hi


def _normalize_sculpt_edit(row: Any) -> Any:
    if isinstance(row, list) and len(row) == 3:
        return {"ch": row[0], "op": row[1], "v": row[2]}
    if isinstance(row, dict) and set(row) == {"c", "o", "v"}:
        return {"ch": row["c"], "op": row["o"], "v": row["v"]}
    if isinstance(row, dict) and "c" in row and len(row) == 2:
        op_key = next((k for k in row if k != "c"), None)
        if op_key in SCULPT_OPS:
            return {"ch": row["c"], "op": op_key, "v": row[op_key]}
    return row


def _validate_sculpt_payload(data: dict[str, Any]) -> dict[str, Any]:
    if set(data) == {"e"}:
        raw_edits = data["e"]
        if not isinstance(raw_edits, list) or len(raw_edits) > 6:
            raise GrammarValidationError("Invalid compact micro_sculpt edits")
        edits = [_validate_sculpt_edit(item) for item in raw_edits]
        return {"decision": "review" if edits else "reject", "edits": edits}
    if set(data) != {"decision", "edits"} or data["decision"] not in ("review", "reject"):
        raise GrammarValidationError("Invalid micro_sculpt payload keys or decision")
    raw_edits = data["edits"]
    if not isinstance(raw_edits, list) or len(raw_edits) > 6:
        raise GrammarValidationError("micro_sculpt edits must be a list of <= 6 items")
    if data["decision"] == "reject" and raw_edits:
        raise GrammarValidationError("rejected micro_sculpt must have empty edits")
    return {"decision": data["decision"], "edits": [_validate_sculpt_edit(item) for item in raw_edits]}


def _validate_sculpt_edit(row: Any) -> dict[str, Any]:
    norm = _normalize_sculpt_edit(row)
    if not isinstance(norm, dict) or set(norm) != {"ch", "op", "v"}:
        raise GrammarValidationError("Invalid micro_sculpt edit item")
    if norm["ch"] not in SCULPT_CHANNELS or norm["op"] not in SCULPT_OPS or not _is_strict_int(norm["v"], -1000, 1000):
        raise GrammarValidationError("Unsupported micro_sculpt channel, op, or value")
    return norm


def _validate_shift_payload(data: dict[str, Any]) -> dict[str, Any]:
    if set(data) == {"ms"}:
        ms = data["ms"]
        if not _is_strict_int(ms, -86_400_000, 86_400_000):
            raise GrammarValidationError("shift_ms out of range")
        return {"decision": "reject" if ms == 0 else "review", "shift_ms": ms}
    if set(data) != {"decision", "shift_ms"} or data["decision"] not in ("review", "reject"):
        raise GrammarValidationError("Invalid shift payload")
    if not _is_strict_int(data["shift_ms"], -86_400_000, 86_400_000):
        raise GrammarValidationError("shift_ms out of range")
    if data["decision"] == "reject" and data["shift_ms"] != 0:
        raise GrammarValidationError("Rejected shift must have shift_ms == 0")
    return data


def _validate_batch_payload(data: dict[str, Any]) -> dict[str, Any]:
    if "a" in data:
        act = data.get("a")
        if act == "reject" and set(data) == {"a"}:
            return {"decision": "reject", "action": "reject"}
        if (
            act == "renumber"
            and set(data) == {"a", "u", "ch"}
            and _is_strict_int(data["u"], 1, 64)
            and _is_strict_int(data["ch"], 1, 512)
        ):
            return {
                "decision": "review",
                "action": "renumber",
                "u": data["u"],
                "ch": data["ch"],
                "wings": 1,
                "step_ms": 0,
            }
        if act == "wings" and set(data) == {"a", "w"} and _is_strict_int(data["w"], 1, 8):
            return {
                "decision": "review",
                "action": "symmetric_wings",
                "u": 1,
                "ch": 1,
                "wings": data["w"],
                "step_ms": 0,
            }
        if act == "airburst" and set(data) == {"a", "ms"} and _is_strict_int(data["ms"], 0, 5000):
            return {
                "decision": "review",
                "action": "airburst_delay",
                "u": 1,
                "ch": 1,
                "wings": 1,
                "step_ms": data["ms"],
            }
        raise GrammarValidationError("Invalid compact batch proposal")
    decision, action = data.get("decision"), data.get("action")
    if decision == "reject" and action == "reject" and set(data) == {"decision", "action"}:
        return data
    if (
        decision != "review"
        or action not in BATCH_ACTIONS
        or set(data) != {"decision", "action", "u", "ch", "wings", "step_ms"}
    ):
        raise GrammarValidationError("Invalid batch proposal")
    if not (
        _is_strict_int(data["u"], 1, 64)
        and _is_strict_int(data["ch"], 1, 512)
        and _is_strict_int(data["wings"], 1, 8)
        and _is_strict_int(data["step_ms"], 0, 5000)
    ):
        raise GrammarValidationError("Batch numeric parameter out of range")
    return data


def _validate_cleaning_payload(data: dict[str, Any]) -> dict[str, Any]:
    if set(data) == {"xy", "joy", "kin"}:
        if any(not _is_strict_int(data[k], 0, 1) for k in ("xy", "joy", "kin")):
            raise GrammarValidationError("Compact cleaning flags must be 0 or 1")
        px, pj, kg = bool(data["xy"]), bool(data["joy"]), bool(data["kin"])
        return {"decision": "review" if (px or pj or kg) else "reject", "pair_xy": px, "pair_joy": pj, "kin_group": kg}
    if set(data) != {"decision", "pair_xy", "pair_joy", "kin_group"} or data["decision"] not in ("review", "reject"):
        raise GrammarValidationError("Invalid cleaning proposal")
    if any(type(data[k]) is not bool for k in ("pair_xy", "pair_joy", "kin_group")):
        raise GrammarValidationError("Cleaning flags must be strict booleans")
    return data


def _validate_timeline_sculpt_payload(data: dict[str, Any]) -> dict[str, Any]:
    expected = {"shift_ms", "stagger_ms", "alternate", "fade_in_ms", "fade_out_ms", "rate_cent", "curve"}
    if set(data) != expected:
        raise GrammarValidationError("Invalid timeline_sculpt keys")
    if not _is_strict_int(data["shift_ms"], -86_400_000, 86_400_000):
        raise GrammarValidationError("timeline_sculpt.shift_ms out of range")
    if not _is_strict_int(data["stagger_ms"], -600_000, 600_000):
        raise GrammarValidationError("timeline_sculpt.stagger_ms out of range")
    if type(data["alternate"]) is not bool:
        raise GrammarValidationError("timeline_sculpt.alternate must be boolean")
    for opt_key in ("fade_in_ms", "fade_out_ms", "rate_cent"):
        val = data[opt_key]
        if val is not None and not _is_strict_int(val, 0, 600_000):
            raise GrammarValidationError(f"timeline_sculpt.{opt_key} out of range")
    if data["curve"] not in (None, "linear", "exp"):
        raise GrammarValidationError("timeline_sculpt.curve must be null, 'linear', or 'exp'")
    changed = any(
        (
            data["shift_ms"] != 0,
            data["stagger_ms"] != 0,
            data["alternate"],
            data["fade_in_ms"] is not None,
            data["fade_out_ms"] is not None,
            data["rate_cent"] is not None,
            data["curve"] is not None,
        )
    )
    return {"decision": "review" if changed else "reject", **data}


_VERTICAL_DECODERS: Final[dict[str, Any]] = {
    "micro_sculpt": _validate_sculpt_payload,
    "shift": _validate_shift_payload,
    "batch": _validate_batch_payload,
    "cleaning": _validate_cleaning_payload,
    "timeline_sculpt": _validate_timeline_sculpt_payload,
}


def decode_vertical_proposal(
    kind: str,
    content: str,
    *,
    max_tokens: int = VERTICAL_TOKEN_BUDGET,
) -> dict[str, Any]:
    """Single-pass strict decoder for compact vertical-precision grammar outputs."""
    ensure_vertical_mode_allowed(kind)
    decoder = _VERTICAL_DECODERS.get(kind)
    if decoder is None:
        raise GrammarValidationError(f"Unsupported vertical proposal kind: {kind!r}")
    if not isinstance(content, str) or not content.strip() or len(content) > 512:
        raise GrammarValidationError("Vertical proposal text is empty or oversized")
    if estimate_diff_tokens(content) > max_tokens:
        raise GrammarValidationError(f"Vertical proposal exceeds {max_tokens}-token diff budget")
    parsed = _parse_json_object(content, max_bytes=512)
    return decoder(parsed)


def preview_micro_sculpt(
    fixture_ids: Sequence[str],
    current_values: Mapping[tuple[str, str], int],
    proposal: Mapping[str, Any] | str,
    *,
    latency_ms: float = 0.0,
) -> MicroSculptPreview:
    """Compute a non-destructive selection micro-sculpt diff preview (`<1.5s` budget)."""
    parsed = (
        decode_vertical_proposal("micro_sculpt", proposal)
        if isinstance(proposal, str)
        else _validate_sculpt_payload(dict(proposal))
    )
    session_id = uuid.uuid4().hex[:12]
    if parsed["decision"] == "reject":
        return MicroSculptPreview(session_id=session_id, decision="reject", latency_ms=latency_ms)

    diffs: list[SculptCellDiff] = []
    for fid in fixture_ids:
        for edit in parsed["edits"]:
            ch = str(edit["ch"])
            before = int(current_values.get((fid, ch), 0))
            op, val = edit["op"], int(edit["v"])
            raw_after = val if op == "set" else (before + val if op == "add" else round(before * (val / 100.0)))
            after = max(0, min(255, int(raw_after)))
            if after != before:
                diffs.append(SculptCellDiff(fixture_id=fid, channel=ch, before=before, after=after))
    affected = tuple(dict.fromkeys(d.fixture_id for d in diffs))
    return MicroSculptPreview(
        session_id=session_id,
        decision="review",
        diffs=tuple(diffs),
        affected_ids=affected,
        latency_ms=latency_ms,
    )


_SCULPT_TO_DMX_CHANNEL: Final[dict[str, str]] = {
    "dimmer": "dimmer",
    "pan": "motor_x",
    "tilt": "motor_y",
    "red": "R",
    "green": "G",
    "blue": "B",
}


class MicroSculptSession:
    """Headless transaction controller for `<1.5s` in-place selection micro-sculpting.

    - `stage()`: previews candidate DMX cell diffs on `ILiveMixerService` without polluting `IUndoService`.
    - `confirm()` (`Enter`): atomically records an `IUndoService` snapshot and commits to `IProjectSession`.
    - `revert()` (`Esc`): restores pre-sculpt DMX channel values cleanly with zero Undo entries created.
    """

    def __init__(
        self,
        *,
        session: IProjectSession,
        undo_service: IUndoService,
        mixer: ILiveMixerService | None = None,
    ) -> None:
        self._session = session
        self._undo = undo_service
        self._mixer = mixer
        self._active_preview: MicroSculptPreview | None = None
        self._baseline_doc: ProjectDocument | None = None
        self._baseline_universes: dict[int, bytes] = {}
        self._baseline_masks: dict[int, bytes] = {}
        self._staged_masks: dict[int, bytes] = {}
        self._state: str = "idle"  # idle | staged | committed | reverted

    @property
    def state(self) -> str:
        return self._state

    @property
    def active_preview(self) -> MicroSculptPreview | None:
        return self._active_preview

    def _resolve_fixture_channel(self, doc: ProjectDocument, fixture_id: str, sculpt_ch: str) -> tuple[int, int] | None:
        fx = doc.get_fixture(fixture_id)
        if fx is None:
            return None
        profile = doc.get_fixture_profile(fx.def_id)
        if profile is None:
            return None
        target_code = _SCULPT_TO_DMX_CHANNEL.get(sculpt_ch, sculpt_ch)
        for idx, code in enumerate(profile.channels):
            if code == target_code or code.lower() == target_code.lower():
                slot = (fx.start_channel - 1) + idx
                if 0 <= slot < DMX_CHANNELS_PER_UNIVERSE:
                    return fx.universe, slot
        return None

    def stage(self, preview: MicroSculptPreview) -> MicroSculptPreview:
        """Apply non-destructive live preview diffs (no Undo entry yet)."""
        if self._state == "staged":
            self.revert()
        doc = self._session.document
        self._baseline_doc = doc
        self._active_preview = preview
        self._baseline_universes.clear()
        self._baseline_masks.clear()
        self._staged_masks.clear()
        if preview.decision != "review" or not preview.diffs:
            self._state = "idle"
            return preview

        if self._mixer is not None:
            by_universe: dict[int, list[tuple[int, int]]] = {}
            for diff in preview.diffs:
                loc = self._resolve_fixture_channel(doc, diff.fixture_id, diff.channel)
                if loc is not None:
                    by_universe.setdefault(loc[0], []).append((loc[1], diff.after))
            owners_fn = getattr(self._mixer, "channel_owners", None)
            for uni, updates in by_universe.items():
                before_frame = self._mixer.mix_universe(uni)
                self._baseline_universes[uni] = before_frame.channels
                buf = bytearray(before_frame.channels)
                scoped_mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
                for slot, val in updates:
                    buf[slot] = val
                    scoped_mask[slot] = 1
                self._staged_masks[uni] = bytes(scoped_mask)
                if callable(owners_fn):
                    owners: Any = owners_fn(uni)
                    prev_mask = bytes(1 if DmxLayerId.PROGRAMMER in layer_ids else 0 for layer_ids in owners)
                    self._baseline_masks[uni] = prev_mask
                    submit_mask = bytes(a | b for a, b in zip(prev_mask, scoped_mask, strict=True))
                else:
                    self._baseline_masks[uni] = bytes(scoped_mask)
                    submit_mask = bytes(scoped_mask)
                self._mixer.submit_layer(
                    DmxMixRequest(
                        layer=DmxLayerId.PROGRAMMER,
                        universe=uni,
                        channels=bytes(buf),
                        active_mask=submit_mask,
                        source_id=f"micro_sculpt:{preview.session_id}",
                    )
                )
        self._state = "staged"
        return preview

    def confirm(self, *, label: str = "AI Micro-Sculpt") -> DocumentSnapshotRef:
        """`Enter`: atomically commit staged sculpt with one Undo checkpoint."""
        if self._state != "staged" or self._active_preview is None or self._baseline_doc is None:
            raise GrammarValidationError("No staged micro-sculpt preview to confirm")
        preview = self._active_preview
        prog_extra = dict(self._baseline_doc.substores.programmer_state.extra)
        cells = dict(prog_extra.get("sculpted_cells") or {})
        for diff in preview.diffs:
            cells[f"{diff.fixture_id}:{diff.channel}"] = diff.after
        prog_extra["sculpted_cells"] = cells
        new_prog = msgspec.structs.replace(self._baseline_doc.substores.programmer_state, extra=prog_extra)
        new_sub = msgspec.structs.replace(self._baseline_doc.substores, programmer_state=new_prog)
        updated_doc = msgspec.structs.replace(self._baseline_doc, substores=new_sub)

        before_hist = self._undo.history()
        before_last_id = before_hist[-1].snapshot_id if before_hist else None
        committed = self._session.replace_document(updated_doc, label=label, record_undo=True)
        after_hist = self._undo.history()
        after_last_id = after_hist[-1].snapshot_id if after_hist else None
        if after_hist and after_last_id != before_last_id:
            snap = after_hist[-1]
        else:
            if not before_hist:
                self._undo.capture(self._baseline_doc, label="Initial")
            snap = self._undo.capture(committed, label=label)

        self._baseline_universes.clear()
        self._baseline_masks.clear()
        self._staged_masks.clear()
        self._state = "committed"
        return snap

    def revert(self) -> None:
        """`Esc`: discard staged preview and restore pre-sculpt DMX bytes with zero Undo entries."""
        if self._state != "staged":
            return
        if self._mixer is not None:
            for uni, orig_bytes in self._baseline_universes.items():
                restore_mask = self._baseline_masks.get(uni)
                if restore_mask is None:
                    restore_mask = self._staged_masks.get(uni, bytes(DMX_CHANNELS_PER_UNIVERSE))
                if any(restore_mask):
                    self._mixer.submit_layer(
                        DmxMixRequest(
                            layer=DmxLayerId.PROGRAMMER,
                            universe=uni,
                            channels=orig_bytes,
                            active_mask=restore_mask,
                            source_id="micro_sculpt:revert",
                        )
                    )
                else:
                    self._mixer.clear_layer(DmxLayerId.PROGRAMMER, uni)
        self._baseline_universes.clear()
        self._baseline_masks.clear()
        self._staged_masks.clear()
        self._active_preview = None
        self._baseline_doc = None
        self._state = "reverted"
