"""Headless AIService, PolicyGate & selection micro-sculpt workflow (Enter commit / Esc revert).

100% Qt-free, zero global singletons, provider-agnostic routing via `IAIRegistry`.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from wubaiji.domain.ai import (
    AIModeRequest,
    AIPlanProposal,
    LocalModelManifest,
    McpToolInvocation,
    PolicyDecision,
)
from wubaiji.domain.dmx import FULL_ACTIVE_MASK_BYTES, DmxMixRequest, DmxUniverseFrame
from wubaiji.domain.enums import DmxLayerId, PolicyOutcome
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.registries import IAIModePlugin, IAIProvider, IAIRegistry
from wubaiji.ports.services import IClock, IEventBus, ILiveMixerService, IProjectSession

from .commands import CommandBus, TransformDocumentCommand

TOPIC_AI_POLICY_EVALUATED: Final[str] = "ai.policy.evaluated"
TOPIC_AI_MODE_COMPLETED: Final[str] = "ai.mode.completed"
TOPIC_AI_MCP_INVOKED: Final[str] = "ai.mcp.invoked"
TOPIC_AI_MICRO_SCULPT_STARTED: Final[str] = "ai.micro_sculpt.preview_started"
TOPIC_AI_MICRO_SCULPT_COMMITTED: Final[str] = "ai.micro_sculpt.committed"
TOPIC_AI_MICRO_SCULPT_REVERTED: Final[str] = "ai.micro_sculpt.reverted"

McpToolHandler = Callable[[McpToolInvocation, ProjectDocument], Mapping[str, Any]]
PolicyRuleFn = Callable[[str, Mapping[str, Any]], PolicyDecision | None]
ProposalApplierFn = Callable[[ProjectDocument, AIPlanProposal], ProjectDocument]

_DENIED_ACTION_PREFIXES: Final[tuple[str, ...]] = (
    "shell_",
    "exec_",
    "eval_",
    "subprocess_",
    "raw_socket_",
)
_CONFIRM_REQUIRED_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "disarm_interlock",
        "trigger_blackout",
        "clear_project",
        "delete_all_tracks",
        "delete_all_fixtures",
        "overwrite_showfile",
        "send_raw_dmx",
    }
)
_HARDWARE_CHECK_ACTIONS: Final[frozenset[str]] = frozenset(
    {
        "disarm_interlock",
        "trigger_blackout",
        "send_raw_dmx",
        "live_dmx_write",
    }
)
_READ_ONLY_PREFIXES: Final[tuple[str, ...]] = (
    "get_",
    "list_",
    "inspect_",
    "read_",
    "query_",
    "search_",
    "describe_",
)


class PolicyGate:
    """Auditable safety & capability policy gate for AI modes and FastMCP tool invocations."""

    def __init__(
        self,
        *,
        require_confirmation_for_mutations: bool = False,
        custom_rules: Sequence[PolicyRuleFn] = (),
    ) -> None:
        self._lock = threading.RLock()
        self._require_confirmation_for_mutations = bool(require_confirmation_for_mutations)
        self._custom_rules: list[PolicyRuleFn] = list(custom_rules)

    def add_rule(self, rule: PolicyRuleFn) -> None:
        with self._lock:
            self._custom_rules.append(rule)

    def evaluate(self, action: str, arguments: Mapping[str, Any]) -> PolicyDecision:
        norm = str(action or "").strip().lower()
        decision_id = f"pol_{uuid.uuid4().hex[:12]}"
        if not norm:
            return PolicyDecision(
                decision_id=decision_id,
                action=action,
                outcome=PolicyOutcome.DENY,
                reason="Empty action identifier is forbidden",
                matched_rule="builtin.non_empty_action",
            )

        with self._lock:
            rules = tuple(self._custom_rules)
            confirm_mutations = self._require_confirmation_for_mutations

        for rule in rules:
            verdict = rule(norm, arguments)
            if verdict is not None:
                return verdict

        if norm.startswith(_DENIED_ACTION_PREFIXES):
            return PolicyDecision(
                decision_id=decision_id,
                action=norm,
                outcome=PolicyOutcome.DENY,
                reason=f"Action {norm!r} is forbidden by commercial sandbox policy",
                matched_rule="builtin.deny_unsafe_prefix",
            )

        if norm in _CONFIRM_REQUIRED_ACTIONS or norm.startswith("delete_all_"):
            return PolicyDecision(
                decision_id=decision_id,
                action=norm,
                outcome=PolicyOutcome.REQUIRE_CONFIRMATION,
                reason=f"Action {norm!r} requires explicit operator confirmation",
                matched_rule="builtin.confirm_destructive_or_hardware",
                requires_live_arm_check=norm in _HARDWARE_CHECK_ACTIONS,
            )

        if norm.startswith(_READ_ONLY_PREFIXES):
            return PolicyDecision(
                decision_id=decision_id,
                action=norm,
                outcome=PolicyOutcome.ALLOW,
                reason="Read-only inspection action",
                matched_rule="builtin.allow_read_only",
            )

        if confirm_mutations:
            return PolicyDecision(
                decision_id=decision_id,
                action=norm,
                outcome=PolicyOutcome.REQUIRE_CONFIRMATION,
                reason="PolicyGate configured to confirm all mutating actions",
                matched_rule="builtin.confirm_mutations",
            )

        return PolicyDecision(
            decision_id=decision_id,
            action=norm,
            outcome=PolicyOutcome.ALLOW,
            reason="Authorized authoring action",
            matched_rule="builtin.allow_authoring",
        )


class PolicyConfirmationRequiredError(PermissionError):
    """Raised when `AIService.run_mode` requires explicit operator confirmation."""

    def __init__(self, decision: PolicyDecision, message: str = "") -> None:
        self.decision = decision
        super().__init__(message or decision.reason or f"Action {decision.action!r} requires operator confirmation")


@dataclass(frozen=True, slots=True)
class MicroSculptPreview:
    """Active non-destructive selection micro-sculpt preview state."""

    preview_id: str
    request: AIModeRequest
    proposal: AIPlanProposal
    base_document: ProjectDocument
    preview_document: ProjectDocument
    label: str
    bump_patch_rev: bool = False


class AIService:
    """High-level `IAIService` enforcing `PolicyGate`, provider routing & micro-sculpt Enter/Esc lifecycle."""

    def __init__(
        self,
        registry: IAIRegistry,
        *,
        policy_gate: PolicyGate | None = None,
        session: IProjectSession | None = None,
        command_bus: CommandBus | None = None,
        mixer: ILiveMixerService | None = None,
        event_bus: IEventBus | None = None,
        clock: IClock | None = None,
        default_provider_id: str = "",
        mcp_handlers: Mapping[str, McpToolHandler] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._registry = registry
        self._policy_gate = policy_gate if policy_gate is not None else PolicyGate()
        self._session = session
        self._commands = command_bus
        self._mixer = mixer
        self._event_bus = event_bus
        self._clock = clock
        self._default_provider_id = str(default_provider_id or "")
        self._mcp_handlers: dict[str, McpToolHandler] = dict(mcp_handlers or {})
        self._active_preview: MicroSculptPreview | None = None

    @property
    def policy_gate(self) -> PolicyGate:
        return self._policy_gate

    @property
    def active_micro_sculpt(self) -> MicroSculptPreview | None:
        with self._lock:
            return self._active_preview

    @property
    def default_provider_id(self) -> str:
        with self._lock:
            return self._default_provider_id

    def set_default_provider(self, provider_id: str) -> None:
        with self._lock:
            self._default_provider_id = str(provider_id or "").strip()

    def register_mcp_handler(self, tool_name: str, handler: McpToolHandler) -> None:
        name = str(tool_name).strip()
        if not name:
            raise ValueError("MCP tool name must be non-empty")
        with self._lock:
            self._mcp_handlers[name] = handler

    def evaluate_policy(self, action: str, arguments: Mapping[str, Any]) -> PolicyDecision:
        decision = self._policy_gate.evaluate(action, arguments)
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_AI_POLICY_EVALUATED, decision)
        return decision

    def resolve_provider(
        self,
        *,
        provider_id: str | None = None,
        requires_grammar: bool = False,
    ) -> IAIProvider:
        """Select the best available `IAIProvider` from `IAIRegistry` without hardcoded binary backends."""
        requested = (provider_id or "").strip() or self.default_provider_id
        if requested:
            provider = self._registry.get_provider(requested)
            if provider is None:
                raise LookupError(f"AI provider not registered: {requested!r}")
            if not provider.is_available():
                raise RuntimeError(f"AI provider {requested!r} is currently unavailable")
            if requires_grammar and not provider.supports_grammar:
                raise RuntimeError(f"AI provider {requested!r} does not support constrained grammar output")
            return provider

        candidates = [p for p in self._registry.list_providers() if p.is_available()]
        if requires_grammar:
            grammar_ready = [p for p in candidates if p.supports_grammar]
            if grammar_ready:
                return grammar_ready[0]
            raise RuntimeError("No available AI provider supports required grammar constraints")
        if not candidates:
            raise RuntimeError("No available AI provider is registered in IAIRegistry")
        return candidates[0]

    def run_mode(
        self,
        request: AIModeRequest,
        document: ProjectDocument,
        *,
        provider_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        confirmed: bool = False,
    ) -> AIPlanProposal:
        action = f"ai_mode:{request.mode_id}"
        decision = self.evaluate_policy(
            action,
            {"request_id": request.request_id, "target_fixtures": request.target_fixture_ids},
        )
        if decision.outcome == PolicyOutcome.DENY:
            raise PermissionError(decision.reason or f"AI mode {request.mode_id!r} denied by policy")
        if decision.outcome == PolicyOutcome.REQUIRE_CONFIRMATION:
            pre_approved = confirmed or bool(request.context.get("policy_approved"))
            if not pre_approved:
                raise PolicyConfirmationRequiredError(
                    decision,
                    decision.reason or f"AI mode {request.mode_id!r} requires explicit operator confirmation",
                )

        mode: IAIModePlugin | None = self._registry.get_mode(request.mode_id)
        if mode is None:
            raise LookupError(f"AI mode plugin not registered: {request.mode_id!r}")

        provider = self.resolve_provider(
            provider_id=provider_id,
            requires_grammar=mode.requires_grammar,
        )
        proposal = mode.plan(request, document, provider, is_cancelled=is_cancelled)
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_AI_MODE_COMPLETED, proposal)
        return proposal

    def invoke_mcp_tool(
        self,
        invocation: McpToolInvocation,
        document: ProjectDocument,
    ) -> Mapping[str, Any]:
        decision = self.evaluate_policy(invocation.tool_name, invocation.arguments)
        if decision.outcome == PolicyOutcome.DENY:
            raise PermissionError(decision.reason or f"MCP tool {invocation.tool_name!r} denied by policy")
        if decision.outcome == PolicyOutcome.REQUIRE_CONFIRMATION:
            pre_approved = (
                invocation.policy is not None
                and invocation.policy.outcome == PolicyOutcome.ALLOW
                and invocation.policy.action == invocation.tool_name
            )
            if not pre_approved:
                return {
                    "ok": False,
                    "status": "requires_confirmation",
                    "tool_name": invocation.tool_name,
                    "decision_id": decision.decision_id,
                    "reason": decision.reason,
                    "requires_live_arm_check": decision.requires_live_arm_check,
                }

        with self._lock:
            handler = self._mcp_handlers.get(invocation.tool_name)
        if handler is None:
            raise LookupError(f"No MCP handler registered for tool {invocation.tool_name!r}")

        enriched = msgspec.structs.replace(invocation, policy=decision)
        result = handler(enriched, document)
        if self._event_bus is not None:
            self._event_bus.publish(
                TOPIC_AI_MCP_INVOKED,
                {"invocation": enriched, "result": dict(result)},
            )
        return result

    def list_local_models(self) -> tuple[LocalModelManifest, ...]:
        manifests: list[LocalModelManifest] = []
        seen: set[str] = set()
        for provider in self._registry.list_providers():
            manifest = provider.active_local_manifest()
            if manifest is not None and manifest.identity not in seen:
                seen.add(manifest.identity)
                manifests.append(manifest)
        return tuple(manifests)

    def active_local_model(self) -> LocalModelManifest | None:
        if self._default_provider_id:
            prov = self._registry.get_provider(self._default_provider_id)
            if prov is not None:
                manifest = prov.active_local_manifest()
                if manifest is not None:
                    return manifest
        models = self.list_local_models()
        return models[0] if models else None

    def begin_micro_sculpt(
        self,
        request: AIModeRequest,
        *,
        provider_id: str | None = None,
        apply_proposal: ProposalApplierFn | None = None,
        preview_frames: Sequence[DmxUniverseFrame] = (),
        label: str = "AI Micro-Sculpt",
        bump_patch_rev: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        confirmed: bool = False,
    ) -> MicroSculptPreview:
        """Start a non-destructive selection micro-sculpt preview (commit with Enter, revert with Esc)."""
        if self._session is None:
            raise RuntimeError("AIService requires an IProjectSession for micro-sculpt previews")

        # Revert any stale active preview before starting a new one so base_document stays exact.
        if self.active_micro_sculpt is not None:
            self.revert_micro_sculpt()

        base_doc = self._session.document
        proposal = self.run_mode(
            request,
            base_doc,
            provider_id=provider_id,
            is_cancelled=is_cancelled,
            confirmed=confirmed,
        )
        preview_doc = apply_proposal(base_doc, proposal) if apply_proposal is not None else base_doc

        preview = MicroSculptPreview(
            preview_id=f"ms_{uuid.uuid4().hex[:12]}",
            request=request,
            proposal=proposal,
            base_document=base_doc,
            preview_document=preview_doc,
            label=label or proposal.summary or "AI Micro-Sculpt",
            bump_patch_rev=bump_patch_rev,
        )
        with self._lock:
            self._active_preview = preview

        # Apply live document preview WITHOUT recording an undo entry.
        if preview_doc != base_doc:
            self._session.replace_document(
                preview_doc,
                label=f"Preview: {preview.label}",
                record_undo=False,
                bump_patch_rev=False,
            )

        # Push optional DMX preview frames strictly onto CLIP_PREVIEW.
        if self._mixer is not None and preview_frames:
            ts = self._clock.monotonic_us() if self._clock is not None else 0
            for frame in preview_frames:
                self._mixer.submit_layer(
                    DmxMixRequest(
                        layer=DmxLayerId.CLIP_PREVIEW,
                        universe=frame.universe,
                        channels=frame.channels,
                        active_mask=frame.active_mask or FULL_ACTIVE_MASK_BYTES,
                        source_id=f"ai.micro_sculpt.{preview.preview_id}",
                        timestamp_us=ts,
                    )
                )

        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_AI_MICRO_SCULPT_STARTED, preview)
        return preview

    def commit_micro_sculpt(self) -> ProjectDocument:
        """Commit active micro-sculpt preview (`Enter`) as ONE atomic Undo snapshot."""
        with self._lock:
            preview = self._active_preview
            if preview is None:
                raise RuntimeError("No active micro-sculpt preview to commit")
            self._active_preview = None

        if self._session is None:
            raise RuntimeError("AIService requires an IProjectSession to commit micro-sculpt")

        if self._mixer is not None:
            self._mixer.clear_layer(DmxLayerId.CLIP_PREVIEW, None)

        # Restore base_document non-destructively so CommandBus/Undo transitions cleanly from base -> preview.
        if self._session.document != preview.base_document:
            self._session.replace_document(
                preview.base_document,
                label="Restore pre-sculpt baseline",
                record_undo=False,
                bump_patch_rev=False,
            )

        if self._commands is not None:
            committed = self._commands.execute(
                TransformDocumentCommand(
                    transform=lambda _doc: preview.preview_document,
                    label=preview.label,
                    bump_patch_rev=preview.bump_patch_rev,
                ),
                record_undo=True,
            )
        else:
            committed = self._session.replace_document(
                preview.preview_document,
                label=preview.label,
                record_undo=True,
                bump_patch_rev=preview.bump_patch_rev,
            )

        if self._event_bus is not None:
            self._event_bus.publish(
                TOPIC_AI_MICRO_SCULPT_COMMITTED,
                {"preview_id": preview.preview_id, "revision": committed.revision, "label": preview.label},
            )
        return committed

    def revert_micro_sculpt(self) -> ProjectDocument:
        """Instantly revert active micro-sculpt preview (`Esc`) with ZERO Undo history pollution."""
        with self._lock:
            preview = self._active_preview
            if preview is None:
                raise RuntimeError("No active micro-sculpt preview to revert")
            self._active_preview = None

        if self._session is None:
            raise RuntimeError("AIService requires an IProjectSession to revert micro-sculpt")

        if self._mixer is not None:
            self._mixer.clear_layer(DmxLayerId.CLIP_PREVIEW, None)

        restored = self._session.replace_document(
            preview.base_document,
            label=f"Revert: {preview.label}",
            record_undo=False,
            bump_patch_rev=False,
        )
        if self._event_bus is not None:
            self._event_bus.publish(
                TOPIC_AI_MICRO_SCULPT_REVERTED,
                {"preview_id": preview.preview_id, "revision": restored.revision},
            )
        return restored


__all__ = [
    "TOPIC_AI_MCP_INVOKED",
    "TOPIC_AI_MICRO_SCULPT_COMMITTED",
    "TOPIC_AI_MICRO_SCULPT_REVERTED",
    "TOPIC_AI_MICRO_SCULPT_STARTED",
    "TOPIC_AI_MODE_COMPLETED",
    "TOPIC_AI_POLICY_EVALUATED",
    "AIService",
    "McpToolHandler",
    "MicroSculptPreview",
    "PolicyConfirmationRequiredError",
    "PolicyGate",
    "PolicyRuleFn",
    "ProposalApplierFn",
]
