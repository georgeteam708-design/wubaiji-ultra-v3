"""Headless `AgentHarness` with `PolicyGate`, atomic Undo checkpointing, context compaction, and OpenTelemetry spans.

Replaces hand-rolled JSONL trajectory logging with `opentelemetry-sdk` spans while preserving
typed safety gating, atomic pre-mutation Undo checkpoints (`IUndoService`), automatic rollback
on failed tool execution, CJK-aware context compaction, and execution budgets.

Zero Qt imports, zero `http.client`/`urllib`, zero global mutable singletons.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from typing import Any, Final, Literal

import msgspec
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from wubaiji.domain.ai import (
    AIModeRequest,
    AIPlanProposal,
    LocalModelManifest,
    McpToolInvocation,
    PolicyDecision,
)
from wubaiji.domain.enums import PolicyOutcome
from wubaiji.domain.project import DocumentSnapshotRef, ProjectDocument
from wubaiji.ports.registries import AICompletionRequest, IAIProvider, IAIRegistry
from wubaiji.ports.services import IClock, IProjectSession, IUndoService

from .grammars import VETOED_AI_MODES, ensure_vertical_mode_allowed
from .llama_runtime import LlamaServerManager

SUMMARY_HEADER: Final[str] = "[Compacted History Summary]"
_REDACT_KEYS: Final[frozenset[str]] = frozenset({"api_key", "authorization", "key", "password", "secret", "token"})
_ALLOWED_VIDEO_EXTS: Final[frozenset[str]] = frozenset({".mp4", ".mov", ".mkv", ".avi", ".webm"})

# Read sub-actions on hybrid read/write MCP tools
READ_ACTIONS: Final[dict[str, str]] = {
    "timeline_edit": "read",
    "clip_keyframe_edit": "read",
    "clip_post_edit": "read",
    "dispatch_scene_ops": "list",
    "fixture_group_ops": "list",
}

_READ_ONLY_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "describe_application",
        "read_current_screen",
        "read_project",
        "read_edit_context",
        "get_fixtures",
        "read_output",
        "read_clip_frames",
        "list_effects",
        "discover_workbench",
        "discover_ui",
        "list_ui_panels",
        "read_canvas",
        "read_control",
        "list_ui_items",
        "read_3d_view",
        "video_export_status",
        "list_workspaces",
        "workspace_task_status",
        "read_topview_canvas",
        "read_effect_draft",
        "read_preset_draft",
        "job_status",
        "read_modifier_studio",
        "preview_modifier_studio",
        "read_spatial_authoring",
        "plan_spatial_authoring",
        "write_todos",
    }
)
_LOW_MUTATION_TOOLS: Final[frozenset[str]] = frozenset({"select_fixtures", "navigate_ui", "switch_ui_mode"})
_UNDOABLE_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "timeline_edit",
        "set_scene_pose",
        "authoring",
        "set_channels",
        "release_channels",
        "define_fixture_type",
        "patch_fixtures",
        "import_project_audio",
        "edit_spatial_authoring",
    }
)
_UNDOABLE_ACTIONS: Final[dict[str, frozenset[str]]] = {
    "edit_effect_draft": frozenset({"apply_clip", "save"}),
    "apply_effect": frozenset({"to_timeline"}),
    "clip_keyframe_edit": frozenset({"set", "delete"}),
    "clip_post_edit": frozenset({"add", "update", "delete", "set_enabled"}),
    "dispatch_scene_ops": frozenset({"save", "update", "delete", "insert_timeline"}),
    "fixture_group_ops": frozenset({"create"}),
    "edit_modifier_studio": frozenset({"batch", "apply_clip"}),
    "programme_edit": frozenset({"create", "rename", "duplicate"}),
}
_DESTRUCTIVE_ACTIONS: Final[dict[str, frozenset[str]]] = {
    "timeline_edit": frozenset({"delete_track", "delete_clip"}),
    "clip_keyframe_edit": frozenset({"delete"}),
    "clip_post_edit": frozenset({"delete"}),
    "dispatch_scene_ops": frozenset({"delete"}),
    "edit_effect_draft": frozenset({"discard"}),
    "edit_preset_draft": frozenset({"discard"}),
    "edit_spatial_authoring": frozenset({"group_delete", "model_remove", "camera_remove"}),
}
_LIVE_OUTPUT_ACTIONS: Final[dict[str, frozenset[str]]] = {
    "apply_effect": frozenset({"preview"}),
    "dispatch_scene_ops": frozenset({"save", "recall", "delete"}),
    "edit_effect_draft": frozenset({"preview"}),
}
_UI_VIEW_OPS: Final[frozenset[str]] = frozenset({"focus", "show", "hover"})

PolicyMode = Literal["auto_safe", "ask_destructive", "ask_all_writes", "read_only"]


class RiskTier(StrEnum):
    """Safety classification for AI & MCP tool calls."""

    READ_ONLY = "read_only"
    LOW_MUTATION = "low_mutation"
    HIGH_MUTATION = "high_mutation"
    DESTRUCTIVE = "destructive"


class ApprovalPolicy(msgspec.Struct, frozen=True):
    """Immutable safety policy governing writes, live DMX actions, and Undo checkpoints."""

    mode: PolicyMode = "auto_safe"
    allow_live_dmx: bool = True
    auto_checkpoint: bool = True
    require_approval_for: tuple[str, ...] = ()


class InterruptRequest(msgspec.Struct, frozen=True):
    """Payload emitted when PolicyGate pauses execution for operator confirmation."""

    tool_name: str
    risk_tier: RiskTier
    reason: str
    arguments: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    live_dmx: bool = False
    checkpoint_id: str | None = None


class ApprovalDecision(msgspec.Struct, frozen=True):
    """Operator confirmation decision resuming a paused interrupt."""

    approved: bool
    reason: str = ""
    remember_for_session: bool = False


class UndoCheckpoint(msgspec.Struct, frozen=True):
    """Atomic pre-mutation snapshot recorded via `IUndoService`."""

    checkpoint_id: str
    tool_name: str
    document_revision: int
    snapshot_ref: DocumentSnapshotRef | None = None
    undoable: bool = True
    note: str = ""


class _ChannelOpArgs(BaseModel):
    model_config = ConfigDict(extra="allow")
    rows: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=4096)


class _ApplyEffectArgs(BaseModel):
    model_config = ConfigDict(extra="allow")
    operation: Literal["preview", "to_timeline"] | None = None
    ids: list[str] | None = Field(default=None, min_length=1)
    duration: float | None = Field(default=None, gt=0.0, le=60.0)
    fps: float | None = Field(default=None, ge=1.0, le=120.0)
    start_time: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    hold_mode: Literal["none", "last_frame", "last_cycle"] = "none"
    live_parametric: bool = False


class _TransportArgs(BaseModel):
    model_config = ConfigDict(extra="allow")
    action: Literal["play", "pause", "stop", "seek"] | None = None
    seconds: float | None = Field(default=None, ge=0.0)


class _AuthoringArgs(BaseModel):
    model_config = ConfigDict(extra="allow")
    action: str = Field(min_length=1, max_length=64)
    parameters: dict[str, Any] = Field(default_factory=dict)


_ARG_VALIDATORS: Final[dict[str, type[BaseModel]]] = {
    "set_channels": _ChannelOpArgs,
    "release_channels": _ChannelOpArgs,
    "apply_effect": _ApplyEffectArgs,
    "transport": _TransportArgs,
    "authoring": _AuthoringArgs,
}


def _extract_sub_action(name: str, arguments: Mapping[str, Any]) -> str | None:
    value = arguments.get("operation" if name == "apply_effect" else "action")
    if name == "edit_effect_draft" and value == "preview" and arguments.get("headless_preview") is True:
        return "stage_preview"
    return value if isinstance(value, str) else None


def classify_tool_risk(name: str, arguments: Mapping[str, Any]) -> RiskTier:
    """Classify an AI/MCP tool invocation into a deterministic safety risk tier."""
    sub_action = _extract_sub_action(name, arguments)
    if name in _READ_ONLY_TOOLS or (name in READ_ACTIONS and sub_action == READ_ACTIONS[name]):
        return RiskTier.READ_ONLY
    if (
        name in _LOW_MUTATION_TOOLS
        or (name == "operate_ui" and arguments.get("operation") in _UI_VIEW_OPS)
        or (name == "edit_modifier_studio" and sub_action in {"fit", "select"})
        or (name == "programme_edit" and sub_action == "activate")
        or (name == "fixture_group_ops" and sub_action == "select")
    ):
        return RiskTier.LOW_MUTATION
    if name == "save_project" or sub_action in _DESTRUCTIVE_ACTIONS.get(name, frozenset()):
        return RiskTier.DESTRUCTIVE
    if name == "authoring":
        params = arguments.get("parameters")
        if sub_action == "clean_patch_semantics" and isinstance(params, dict) and params.get("apply"):
            return RiskTier.DESTRUCTIVE
        if sub_action == "scene_assets" and isinstance(params, dict) and params.get("op") == "remove":
            return RiskTier.DESTRUCTIVE
    return RiskTier.HIGH_MUTATION


def _validate_channel_rows(arguments: Mapping[str, Any], *, check_value: bool) -> str | None:
    rows = arguments.get("rows")
    if not isinstance(rows, list) or not rows:
        return "rows must be a non-empty list of channel updates"
    for row in rows:
        if not isinstance(row, dict):
            return "each channel row must be an object"
        if not isinstance(row.get("fixture_id"), str) or not row["fixture_id"].strip():
            return "each channel row requires a non-empty fixture_id"
        if not isinstance(row.get("channel"), str) or not row["channel"].strip():
            return "each channel row requires a non-empty channel code"
        if check_value:
            val = row.get("value")
            if type(val) is not int or not 0 <= val <= 255:
                return "channel DMX value must be an integer in 0..255"
    return None


def _validate_video_export_args(arguments: Mapping[str, Any]) -> str | None:
    params = arguments.get("parameters")
    if not isinstance(params, dict):
        return "start_video_export.parameters must be an object"
    raw_path = str(params.get("output_path") or "").strip()
    if not raw_path or "\x00" in raw_path or raw_path.startswith(("\\\\", "//")):
        return "video output_path is invalid or uses forbidden UNC network path"
    if ".." in raw_path.replace("\\", "/").split("/"):
        return "video output_path must not contain '..' traversal segments"
    if not any(raw_path.lower().endswith(ext) for ext in _ALLOWED_VIDEO_EXTS):
        return "video output_path must use a supported video file extension"
    return None


def validate_tool_arguments(name: str, arguments: Mapping[str, Any]) -> str | None:
    """Validate structured tool arguments via Pydantic & domain safety guards."""
    model = _ARG_VALIDATORS.get(name)
    if model is not None:
        try:
            model.model_validate(dict(arguments))
        except ValidationError as exc:
            detail = exc.errors()[0]["msg"] if exc.errors() else str(exc)
            return f"argument validation failed ({name}): {detail}"
    if name == "set_channels":
        return _validate_channel_rows(arguments, check_value=True)
    if name == "release_channels":
        return _validate_channel_rows(arguments, check_value=False)
    if name == "start_video_export":
        return _validate_video_export_args(arguments)
    if name == "authoring":
        sub = _extract_sub_action(name, arguments)
        if sub and sub.lower() in VETOED_AI_MODES:
            return f"authoring action {sub!r} is permanently vetoed"
    return None


class PolicyGate:
    """Pre-mutation safety policy gate with operator interrupt hooks and atomic Undo checkpoints."""

    def __init__(
        self,
        policy: ApprovalPolicy | None = None,
        *,
        interrupt_handler: Callable[[InterruptRequest], ApprovalDecision | bool] | None = None,
    ) -> None:
        self._policy = policy or ApprovalPolicy()
        self._interrupt_handler = interrupt_handler
        self._approved_actions: set[tuple[str, str | None, RiskTier, bool]] = set()
        self._checkpoints: list[UndoCheckpoint] = []

    @property
    def policy(self) -> ApprovalPolicy:
        return self._policy

    @property
    def checkpoints(self) -> tuple[UndoCheckpoint, ...]:
        return tuple(self._checkpoints)

    def set_mode(self, mode: PolicyMode) -> None:
        self._policy = msgspec.structs.replace(self._policy, mode=mode)
        self._approved_actions.clear()

    def set_allow_live_dmx(self, allowed: bool) -> None:
        if self._policy.allow_live_dmx != bool(allowed):
            self._approved_actions.clear()
        self._policy = msgspec.structs.replace(self._policy, allow_live_dmx=bool(allowed))

    def _needs_interrupt(
        self,
        name: str,
        tier: RiskTier,
        live_dmx: bool,
        sub_action: str | None,
    ) -> tuple[bool, str, str]:
        if (name, sub_action, tier, live_dmx) in self._approved_actions:
            return False, "", ""
        if name in self._policy.require_approval_for:
            return True, f"Policy requires operator confirmation for {name}", "require_approval_for"
        writes_output = name in ("set_channels", "release_channels", "transport")
        if (
            live_dmx
            and not self._policy.allow_live_dmx
            and (writes_output or sub_action in _LIVE_OUTPUT_ACTIONS.get(name, frozenset()))
        ):
            return True, "Live DMX output is armed; operator confirmation required", "live_dmx_guard"
        if self._policy.mode == "ask_all_writes" and tier != RiskTier.READ_ONLY:
            return True, f"Approval required for mutating tool {name}", "ask_all_writes"
        if self._policy.mode == "ask_destructive" and tier == RiskTier.DESTRUCTIVE:
            return True, f"Confirmation required for destructive action {name}", "ask_destructive"
        return False, "", ""

    def evaluate(
        self,
        action: str,
        arguments: Mapping[str, Any],
        *,
        live_dmx: bool = False,
    ) -> PolicyDecision:
        """Pure side-effect-free policy evaluation returning an L0 `PolicyDecision`."""
        decision_id = uuid.uuid4().hex[:12]
        if action.strip().lower() in VETOED_AI_MODES:
            return PolicyDecision(
                decision_id=decision_id,
                action=action,
                outcome=PolicyOutcome.DENY,
                reason=f"Action {action!r} is permanently vetoed",
                matched_rule="vetoed_feature",
            )
        tier = classify_tool_risk(action, arguments)
        if tier == RiskTier.READ_ONLY:
            return PolicyDecision(
                decision_id=decision_id,
                action=action,
                outcome=PolicyOutcome.ALLOW,
                reason="read-only operation",
                matched_rule="read_only",
                metadata={"risk_tier": tier.value},
            )
        if self._policy.mode == "read_only":
            return PolicyDecision(
                decision_id=decision_id,
                action=action,
                outcome=PolicyOutcome.DENY,
                reason="Policy mode is read_only; mutating operations are blocked",
                matched_rule="mode_read_only",
                metadata={"risk_tier": tier.value},
            )
        arg_error = validate_tool_arguments(action, arguments)
        if arg_error is not None:
            return PolicyDecision(
                decision_id=decision_id,
                action=action,
                outcome=PolicyOutcome.DENY,
                reason=arg_error,
                matched_rule="argument_validation",
                metadata={"risk_tier": tier.value},
            )
        sub_action = _extract_sub_action(action, arguments)
        need, reason, rule = self._needs_interrupt(action, tier, live_dmx, sub_action)
        if need:
            return PolicyDecision(
                decision_id=decision_id,
                action=action,
                outcome=PolicyOutcome.REQUIRE_CONFIRMATION,
                reason=reason,
                matched_rule=rule,
                requires_live_arm_check=rule == "live_dmx_guard",
                metadata={"risk_tier": tier.value},
            )
        return PolicyDecision(
            decision_id=decision_id,
            action=action,
            outcome=PolicyOutcome.ALLOW,
            reason="authorized",
            matched_rule=self._policy.mode,
            metadata={"risk_tier": tier.value},
        )

    def authorize(
        self,
        action: str,
        arguments: Mapping[str, Any],
        *,
        session: IProjectSession | None = None,
        undo_service: IUndoService | None = None,
        live_dmx: bool = False,
    ) -> tuple[PolicyDecision, UndoCheckpoint | None]:
        """Evaluate policy, invoke interrupt handler if configured, and capture an Undo checkpoint."""
        decision = self.evaluate(action, arguments, live_dmx=live_dmx)
        tier = classify_tool_risk(action, arguments)
        if decision.outcome == PolicyOutcome.DENY:
            return decision, None

        sub_action = _extract_sub_action(action, arguments)
        if decision.outcome == PolicyOutcome.REQUIRE_CONFIRMATION:
            if self._interrupt_handler is None:
                return decision, None
            req = InterruptRequest(
                tool_name=action,
                risk_tier=tier,
                reason=decision.reason,
                arguments=dict(arguments),
                live_dmx=live_dmx,
            )
            raw_answer = self._interrupt_handler(req)
            parsed = (
                raw_answer if isinstance(raw_answer, ApprovalDecision) else ApprovalDecision(approved=bool(raw_answer))
            )
            if not parsed.approved:
                denied = PolicyDecision(
                    decision_id=decision.decision_id,
                    action=action,
                    outcome=PolicyOutcome.DENY,
                    reason=parsed.reason or "Rejected by operator",
                    matched_rule="operator_rejected",
                    requires_live_arm_check=decision.requires_live_arm_check,
                    metadata=dict(decision.metadata),
                )
                return denied, None
            if parsed.remember_for_session:
                self._approved_actions.add((action, sub_action, tier, live_dmx))
            decision = PolicyDecision(
                decision_id=decision.decision_id,
                action=action,
                outcome=PolicyOutcome.ALLOW,
                reason=parsed.reason or "approved by operator",
                matched_rule="operator_approved",
                requires_live_arm_check=decision.requires_live_arm_check,
                metadata=dict(decision.metadata),
            )

        checkpoint: UndoCheckpoint | None = None
        if tier != RiskTier.READ_ONLY and self._policy.auto_checkpoint:
            undoable = action in _UNDOABLE_TOOLS or sub_action in _UNDOABLE_ACTIONS.get(action, frozenset())
            snap: DocumentSnapshotRef | None = None
            doc_rev = session.document.revision if session is not None else 0
            if undoable and session is not None and undo_service is not None:
                snap = undo_service.capture(session.document, label=f"ai:{action}")
            checkpoint = UndoCheckpoint(
                checkpoint_id=uuid.uuid4().hex[:12],
                tool_name=action,
                document_revision=doc_rev,
                snapshot_ref=snap,
                undoable=undoable and snap is not None,
                note=f"pre-{action}",
            )
            self._checkpoints.append(checkpoint)
            if len(self._checkpoints) > 64:
                del self._checkpoints[:-64]
        return decision, checkpoint

    @staticmethod
    def rollback(
        checkpoint: UndoCheckpoint | None,
        *,
        session: IProjectSession | None,
        undo_service: IUndoService | None,
    ) -> bool:
        """Atomically restore the document to the pre-mutation Undo checkpoint."""
        if checkpoint is None or not checkpoint.undoable or session is None or undo_service is None:
            return False
        if not undo_service.can_undo():
            return False
        restored = undo_service.undo(session.document)
        if restored is None:
            return False
        prev_doc, _ref = restored
        session.replace_document(prev_doc, label=f"rollback:{checkpoint.tool_name}", record_undo=False)
        return True


# =============================================================================
# Context Compaction & Resource Budgets
# =============================================================================


class CompactionConfig(msgspec.Struct, frozen=True):
    """Context-window budget and compaction parameters."""

    context_tokens: int = 32768
    reserve_output_tokens: int = 2048
    auto_compact_ratio: float = 0.70
    keep_recent_messages: int = 6
    max_tool_result_chars: int = 1800
    max_summary_chars: int = 3200

    @property
    def trigger_tokens(self) -> int:
        usable = max(1024, self.context_tokens - self.reserve_output_tokens)
        return int(usable * self.auto_compact_ratio)


class CompactionResult(msgspec.Struct, frozen=True):
    """Outcome record returned by `compact_messages`."""

    messages: tuple[dict[str, Any], ...]
    summary: str
    compacted: bool
    mode: str
    before_tokens: int
    after_tokens: int
    dropped_count: int


def _text_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, (cjk * 2 + 2) // 3 + (other + 3) // 4)


def estimate_message_tokens(message: Mapping[str, Any]) -> int:
    total = 6
    content = message.get("content")
    if isinstance(content, str):
        total += _text_tokens(content)
    elif isinstance(content, list):
        total += _text_tokens(json.dumps(content, ensure_ascii=False))
    tool_calls = message.get("tool_calls")
    if tool_calls:
        total += _text_tokens(json.dumps(tool_calls, ensure_ascii=False))
    reasoning = message.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        total += _text_tokens(reasoning)
    return total


def estimate_tokens(messages: Sequence[Mapping[str, Any]]) -> int:
    return sum(estimate_message_tokens(m) for m in messages)


def bounded_readback(raw: str, max_chars: int) -> str:
    """Truncate large JSON tool readbacks while preserving status/IDs/pagination cursors."""
    if len(raw) <= max_chars:
        return raw
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw[: max(1, max_chars - 3)] + "..."
    if not isinstance(parsed, dict):
        return raw[: max(1, max_chars - 3)] + "..."
    result: dict[str, Any] = {"truncated": True}
    for key in ("status", "error", "revision", "job_id", "executed", "total", "next_offset"):
        if key in parsed:
            candidate = {**result, key: parsed[key]}
            if len(json.dumps(candidate, ensure_ascii=False)) < max_chars:
                result[key] = parsed[key]
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def _group_turns(body: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    idx = 0
    while idx < len(body):
        msg = body[idx]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            grp = [msg]
            idx += 1
            while idx < len(body) and body[idx].get("role") == "tool":
                grp.append(body[idx])
                idx += 1
            groups.append(grp)
        else:
            groups.append([msg])
            idx += 1
    return groups


def _summarize_groups_deterministic(
    groups: Sequence[Sequence[Mapping[str, Any]]],
    cfg: CompactionConfig,
    focus: str,
) -> str:
    lines = [SUMMARY_HEADER]
    if focus:
        lines.append(f"Focus: {focus}")
    for grp in groups:
        for msg in grp:
            role = str(msg.get("role") or "user")
            content = str(msg.get("content") or "").strip()
            if role == "user":
                lines.append(f"- User: {' '.join(content.split())[:220]}")
            elif role == "assistant":
                calls = msg.get("tool_calls") or ()
                names = [c.get("function", {}).get("name", "?") for c in calls if isinstance(c, dict)]
                note = f" tools={','.join(names)}" if names else ""
                snippet = " ".join(content.split())[:180]
                lines.append(f"- Assistant{note}: {snippet}" if snippet else f"- Assistant{note}")
            elif role == "tool":
                name = str(msg.get("name") or "tool")
                lines.append(f"  -> {name}: {bounded_readback(content, min(260, cfg.max_tool_result_chars))}")
    text = "\n".join(lines)
    if len(text) > cfg.max_summary_chars:
        text = text[: cfg.max_summary_chars - 3] + "..."
    return text


def compact_messages(
    messages: Sequence[Mapping[str, Any]],
    *,
    config: CompactionConfig | None = None,
    provider: IAIProvider | None = None,
    focus: str = "",
    force: bool = False,
) -> CompactionResult:
    """Compact older messages while preserving tool-call pairs and leading system prompt."""
    cfg = config or CompactionConfig()
    copied = [dict(m) for m in messages]
    before = estimate_tokens(copied)
    if not force and before < cfg.trigger_tokens:
        return CompactionResult(tuple(copied), "", False, "none", before, before, 0)

    system_msg: dict[str, Any] | None = None
    body = copied
    if copied and copied[0].get("role") == "system":
        system_msg = copied[0]
        body = copied[1:]

    groups = _group_turns(body)
    kept_msgs = 0
    split_at = len(groups)
    while split_at > 0 and kept_msgs < cfg.keep_recent_messages:
        split_at -= 1
        kept_msgs += len(groups[split_at])
    if split_at <= 0:
        return CompactionResult(tuple(copied), "", False, "none", before, before, 0)

    older_groups = groups[:split_at]
    tail = [m for g in groups[split_at:] for m in g]
    older_flat = [m for g in older_groups for m in g]

    summary = ""
    mode = "deterministic"
    if provider is not None and provider.is_available():
        transcript = _summarize_groups_deterministic(older_groups, cfg, focus)
        prompt = (
            "Summarize the earlier console session and tool results concisely in bullet points. "
            "Preserve exact fixture IDs, preset IDs, track IDs, and constraints.\n"
            f"{f'Focus: {focus}\n' if focus else ''}{transcript}"
        )
        try:
            resp = provider.complete(
                AICompletionRequest(
                    messages=(
                        {"role": "system", "content": "Produce concise factual session summaries."},
                        {"role": "user", "content": prompt},
                    ),
                    max_tokens=512,
                    temperature=0.0,
                )
            )
            if resp.content.strip():
                summary = f"{SUMMARY_HEADER}\n{resp.content.strip()[: cfg.max_summary_chars]}"
                mode = "llm"
        except (RuntimeError, ValueError, OSError):
            summary = ""
    if not summary:
        summary = _summarize_groups_deterministic(older_groups, cfg, focus)

    if system_msg is not None:
        base = str(system_msg.get("content") or "").split(f"\n\n{SUMMARY_HEADER}", 1)[0].rstrip()
        merged_sys = {**system_msg, "content": f"{base}\n\n{summary}" if base else summary}
        out_msgs = [merged_sys, *tail]
    else:
        out_msgs = [{"role": "user", "content": summary}, {"role": "assistant", "content": "Noted."}, *tail]

    after = estimate_tokens(out_msgs)
    return CompactionResult(tuple(out_msgs), summary, True, mode, before, after, len(older_flat))


class ExecutionBudget(msgspec.Struct, frozen=True):
    """Execution bounds enforced on a single harness turn."""

    max_rounds: int = 20
    max_tool_calls: int = 28
    max_prompt_tokens: int = 120_000
    max_completion_tokens: int = 24_000
    max_wall_seconds: float = 600.0


class BudgetExceededError(RuntimeError):
    """Raised when a harness turn exceeds its configured `ExecutionBudget`."""

    def __init__(self, reason: str, snapshot: dict[str, Any]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.snapshot = snapshot


class BudgetTracker:
    """Stateful execution budget monitor driven by an injectable `IClock`."""

    def __init__(self, budget: ExecutionBudget | None = None, *, clock: IClock | None = None) -> None:
        self.budget = budget or ExecutionBudget()
        self._clock = clock
        self._started_s = self._now_s()
        self.rounds = 0
        self.tool_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def _now_s(self) -> float:
        return self._clock.monotonic_s() if self._clock is not None else time.monotonic()

    def elapsed_s(self) -> float:
        return max(0.0, self._now_s() - self._started_s)

    def snapshot(self) -> dict[str, Any]:
        return {
            "rounds": self.rounds,
            "max_rounds": self.budget.max_rounds,
            "tool_calls": self.tool_calls,
            "max_tool_calls": self.budget.max_tool_calls,
            "prompt_tokens": self.prompt_tokens,
            "max_prompt_tokens": self.budget.max_prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "max_completion_tokens": self.budget.max_completion_tokens,
            "elapsed_s": round(self.elapsed_s(), 3),
            "max_wall_seconds": self.budget.max_wall_seconds,
        }

    def check_wall_time(self) -> None:
        if self.elapsed_s() > self.budget.max_wall_seconds:
            raise BudgetExceededError("Execution wall-time budget exceeded", self.snapshot())

    def enter_round(self) -> int:
        self.check_wall_time()
        self.rounds += 1
        if self.rounds > self.budget.max_rounds:
            raise BudgetExceededError("Execution round budget exceeded", self.snapshot())
        return self.rounds

    def consume_tool_call(self) -> int:
        self.check_wall_time()
        self.tool_calls += 1
        if self.tool_calls > self.budget.max_tool_calls:
            raise BudgetExceededError("Tool call budget exceeded", self.snapshot())
        return self.tool_calls

    def record_usage(self, *, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        if prompt_tokens > 0:
            self.prompt_tokens += prompt_tokens
        if completion_tokens > 0:
            self.completion_tokens += completion_tokens
        if self.prompt_tokens > self.budget.max_prompt_tokens:
            raise BudgetExceededError("Prompt token budget exceeded", self.snapshot())
        if self.completion_tokens > self.budget.max_completion_tokens:
            raise BudgetExceededError("Completion token budget exceeded", self.snapshot())


# =============================================================================
# OpenTelemetry SDK Tracing Helpers & AgentHarness (`IAIService`)
# =============================================================================


def create_in_memory_tracer(
    service_name: str = "wubaiji.ai",
) -> tuple[TracerProvider, InMemorySpanExporter, trace.Tracer]:
    """Build an isolated `opentelemetry-sdk` tracer + `InMemorySpanExporter` (no global mutation)."""
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter, provider.get_tracer(service_name)


def sanitize_span_attributes(attributes: Mapping[str, Any] | None) -> dict[str, str | int | float | bool]:
    if not attributes:
        return {}
    clean: dict[str, str | int | float | bool] = {}
    for key, val in attributes.items():
        kstr = str(key)
        if kstr.lower() in _REDACT_KEYS:
            clean[kstr] = "[REDACTED]"
        elif isinstance(val, (str, int, float, bool)):
            clean[kstr] = val
        elif val is not None:
            clean[kstr] = json.dumps(val, ensure_ascii=False, default=str)[:300]
    return clean


class AgentHarness:
    """Headless AI orchestration harness implementing `IAIService` with OTel spans & Undo rollback."""

    def __init__(
        self,
        *,
        registry: IAIRegistry,
        policy_gate: PolicyGate | None = None,
        session: IProjectSession | None = None,
        undo_service: IUndoService | None = None,
        tool_executor: Callable[[McpToolInvocation], Mapping[str, Any]] | None = None,
        tracer: trace.Tracer | None = None,
        compaction_config: CompactionConfig | None = None,
        budget: ExecutionBudget | None = None,
        local_runtime: LlamaServerManager | None = None,
        clock: IClock | None = None,
    ) -> None:
        self._registry = registry
        self._policy_gate = policy_gate or PolicyGate()
        self._session = session
        self._undo = undo_service
        self._tool_executor = tool_executor
        self._local_runtime = local_runtime
        self._compaction = compaction_config or CompactionConfig()
        self._budget = budget or ExecutionBudget()
        self._clock = clock
        self._owned_provider: TracerProvider | None = None
        self._span_exporter: InMemorySpanExporter | None = None
        if tracer is not None:
            self._tracer = tracer
        else:
            prov, exp, trc = create_in_memory_tracer("wubaiji.ai.harness")
            self._owned_provider = prov
            self._span_exporter = exp
            self._tracer = trc

    @property
    def policy_gate(self) -> PolicyGate:
        return self._policy_gate

    @property
    def span_exporter(self) -> InMemorySpanExporter | None:
        return self._span_exporter

    def evaluate_policy(self, action: str, arguments: Mapping[str, Any]) -> PolicyDecision:
        return self._policy_gate.evaluate(action, arguments)

    def list_local_models(self) -> tuple[LocalModelManifest, ...]:
        if self._local_runtime is not None:
            return self._local_runtime.list_manifests()
        manifests: list[LocalModelManifest] = []
        for provider in self._registry.list_providers():
            m = provider.active_local_manifest()
            if m is not None:
                manifests.append(m)
        return tuple(manifests)

    def active_local_model(self) -> LocalModelManifest | None:
        if self._local_runtime is not None:
            live = self._local_runtime.active_manifest()
            if live is not None:
                return live
        for provider in self._registry.list_providers():
            m = provider.active_local_manifest()
            if m is not None:
                return m
        return None

    def _select_provider(self, provider_id: str | None) -> IAIProvider:
        if provider_id is not None:
            provider = self._registry.get_provider(provider_id)
            if provider is None:
                raise LookupError(f"AI provider not registered: {provider_id!r}")
            return provider
        for provider in self._registry.list_providers():
            if provider.is_available():
                return provider
        providers = self._registry.list_providers()
        if providers:
            return providers[0]
        raise LookupError("No AI provider registered in IAIRegistry")

    def run_mode(
        self,
        request: AIModeRequest,
        document: ProjectDocument,
        *,
        provider_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal:
        """Execute a vertical-precision `IAIModePlugin` inside an OpenTelemetry span."""
        ensure_vertical_mode_allowed(request.mode_id)
        decision = self._policy_gate.evaluate(request.mode_id, {"prompt": request.prompt})
        if not decision.is_allowed:
            raise PermissionError(f"Policy blocked mode {request.mode_id!r}: {decision.reason}")
        mode = self._registry.get_mode(request.mode_id)
        if mode is None:
            raise LookupError(f"AI mode plugin not registered: {request.mode_id!r}")
        provider = self._select_provider(provider_id)

        with self._tracer.start_as_current_span(f"ai.mode.{request.mode_id}") as span:
            span.set_attributes(
                sanitize_span_attributes(
                    {
                        "wubaiji.request_id": request.request_id,
                        "wubaiji.mode_id": request.mode_id,
                        "wubaiji.provider_id": provider.provider_id,
                        "wubaiji.project_revision": document.revision,
                    }
                )
            )
            try:
                proposal = mode.plan(request, document, provider, is_cancelled=is_cancelled)
                span.set_attribute("wubaiji.proposal_id", proposal.proposal_id)
                span.set_attribute("wubaiji.step_count", len(proposal.steps))
                span.set_status(Status(StatusCode.OK))
                return proposal
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                raise

    def execute_with_undo(
        self,
        invocation: McpToolInvocation,
        executor: Callable[[McpToolInvocation], Mapping[str, Any]],
        *,
        live_dmx: bool = False,
        tracker: BudgetTracker | None = None,
    ) -> dict[str, Any]:
        """Run a tool under `PolicyGate`, atomic Undo checkpoint, OTel span, and automatic rollback."""
        if tracker is not None:
            tracker.consume_tool_call()

        with self._tracer.start_as_current_span(f"ai.mcp.{invocation.tool_name}") as span:
            span.set_attributes(
                sanitize_span_attributes(
                    {
                        "wubaiji.invocation_id": invocation.invocation_id,
                        "wubaiji.tool_name": invocation.tool_name,
                        "wubaiji.caller_id": invocation.caller_id,
                        "wubaiji.dry_run": invocation.dry_run,
                        "wubaiji.live_dmx": live_dmx,
                    }
                )
            )
            decision, checkpoint = self._policy_gate.authorize(
                invocation.tool_name,
                invocation.arguments,
                session=self._session,
                undo_service=self._undo,
                live_dmx=live_dmx,
            )
            span.set_attribute("wubaiji.policy.outcome", decision.outcome.value)
            span.set_attribute("wubaiji.policy.rule", decision.matched_rule)
            if checkpoint is not None:
                span.set_attribute("wubaiji.checkpoint_id", checkpoint.checkpoint_id)

            if not decision.is_allowed:
                span.set_status(Status(StatusCode.ERROR, decision.reason))
                return {
                    "status": "blocked",
                    "policy_outcome": decision.outcome.value,
                    "reason": decision.reason,
                    "matched_rule": decision.matched_rule,
                    "rolled_back": False,
                }

            authorized_inv = msgspec.structs.replace(invocation, policy=decision)
            try:
                raw_result = dict(executor(authorized_inv))
            except (
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                LookupError,
                OSError,
                PermissionError,
                ArithmeticError,
            ) as exc:
                rolled = self._policy_gate.rollback(checkpoint, session=self._session, undo_service=self._undo)
                span.set_attribute("wubaiji.rolled_back", rolled)
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)))
                return {
                    "status": "failed",
                    "error": str(exc),
                    "rolled_back": rolled,
                    "checkpoint_id": checkpoint.checkpoint_id if checkpoint is not None else None,
                }

            if raw_result.get("status") == "failed":
                rolled = self._policy_gate.rollback(checkpoint, session=self._session, undo_service=self._undo)
                raw_result["rolled_back"] = rolled
                span.set_attribute("wubaiji.rolled_back", rolled)
                span.set_status(Status(StatusCode.ERROR, str(raw_result.get("error") or "failed")))
                return raw_result

            span.set_status(Status(StatusCode.OK))
            if checkpoint is not None and "checkpoint_id" not in raw_result:
                raw_result["checkpoint_id"] = checkpoint.checkpoint_id
            return raw_result

    def invoke_mcp_tool(self, invocation: McpToolInvocation, document: ProjectDocument) -> Mapping[str, Any]:
        """Dispatch an `McpToolInvocation` through `PolicyGate`, Undo checkpointing, and OTel tracing."""
        _ = document
        if self._tool_executor is None:
            raise RuntimeError("AgentHarness has no configured tool_executor")
        return self.execute_with_undo(invocation, self._tool_executor)

    def compact_conversation(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        provider_id: str | None = None,
        focus: str = "",
        force: bool = False,
    ) -> CompactionResult:
        """Compact chat/tool history inside an OpenTelemetry span."""
        provider = self._registry.get_provider(provider_id) if provider_id else None
        with self._tracer.start_as_current_span("ai.compact") as span:
            res = compact_messages(
                messages,
                config=self._compaction,
                provider=provider,
                focus=focus,
                force=force,
            )
            span.set_attributes(
                {
                    "wubaiji.compacted": res.compacted,
                    "wubaiji.compaction_mode": res.mode,
                    "wubaiji.before_tokens": res.before_tokens,
                    "wubaiji.after_tokens": res.after_tokens,
                    "wubaiji.dropped_count": res.dropped_count,
                }
            )
            span.set_status(Status(StatusCode.OK))
            return res

    def close(self) -> None:
        if self._owned_provider is not None:
            self._owned_provider.shutdown()
            self._owned_provider = None


__all__ = [
    "READ_ACTIONS",
    "SUMMARY_HEADER",
    "AgentHarness",
    "ApprovalDecision",
    "ApprovalPolicy",
    "BudgetExceededError",
    "BudgetTracker",
    "CompactionConfig",
    "CompactionResult",
    "ExecutionBudget",
    "InterruptRequest",
    "PolicyGate",
    "PolicyMode",
    "RiskTier",
    "UndoCheckpoint",
    "bounded_readback",
    "classify_tool_risk",
    "compact_messages",
    "create_in_memory_tracer",
    "estimate_message_tokens",
    "estimate_tokens",
    "sanitize_span_attributes",
    "validate_tool_arguments",
]
