"""Pure headless ViewModels for AI Providers, FastMCP PolicyGate Chat/Inspector, and Micro-Sculpt.

STRICTLY ZERO PySide6 / Qt imports, ZERO http.client / urllib.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from wubaiji.domain.ai import (
    AIModeRequest,
    AIPlanProposal,
    LocalModelManifest,
    PolicyDecision,
)
from wubaiji.domain.enums import PolicyOutcome
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.ai.providers import OpenAICompatibleProvider
from wubaiji.infrastructure.config.settings import resolve_ai_effect_paths
from wubaiji.ui.panels.ai._sculpt_apply import (
    AIProviderOption,
    apply_proposal_to_document,
    build_custom_openai_provider,
    collect_provider_options,
)

DEFAULT_QWEN4_MODEL_ID: Final[str] = "Qwen4-35B-A3B-UD-IQ4_XS"
_CUSTOM_ENDPOINT_SETTINGS_KEY: Final[str] = "ai_custom_endpoint"


@dataclass(frozen=True, slots=True)
class LocalBundleStatus:
    """Externalized local AI bundle locator & SHA-256 verification state."""

    resolved_home: str = ""
    source: str = "none"
    manifest_present: bool = False
    weight_sha256_ok: bool = False
    server_sha256_ok: bool = False
    context_tokens: int = 8192
    kv_cache_type: str = "q8_0"
    flash_attn: bool = True
    mtp_enabled: bool = True
    summary: str = "未检测到外部模型包 (按需外部部署)"


@dataclass(frozen=True, slots=True)
class ToolCallAuditEntry:
    """Inspector row showing FastMCP tool call, PolicyGate decision, and rollback state."""

    entry_id: str
    tool_name: str
    arguments: dict[str, Any]
    decision: PolicyDecision
    snapshot_before_rev: int | None = None
    committed_rev: int | None = None
    committed_snapshot_id: str | None = None
    mutated_document: bool = False
    rolled_back: bool = False


@dataclass(frozen=True, slots=True)
class AIChatMessage:
    """Chat turn entry in AIAssistantPanel."""

    message_id: str
    role: str  # user | assistant | system
    text: str
    proposal: AIPlanProposal | None = None
    tool_audits: tuple[ToolCallAuditEntry, ...] = ()


@dataclass
class MicroSculptSession:
    """State for <1.5s inline selection micro-sculpt (Enter commit Undo / Esc instant revert)."""

    active: bool = False
    target_fixture_ids: tuple[str, ...] = ()
    target_clip_id: str = ""
    target_track_id: str = ""
    prompt: str = ""
    baseline_document: ProjectDocument | None = None
    preview_document: ProjectDocument | None = None
    preview_proposal: AIPlanProposal | None = None
    committed: bool = False


def verify_file_sha256(path: str, expected_hex: str) -> bool:
    """Verify SHA-256 hex digest of an externalized binary or GGUF weight file."""
    if not path or not expected_hex:
        return False
    p = Path(path)
    if not p.is_file():
        return False
    h = hashlib.sha256()
    with p.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest().lower() == expected_hex.strip().lower()


class AIViewModel:
    """Pure headless ViewModel bound to `ctx.ai_registry`, `ctx.ai`, `ctx.session`, and `ctx.undo`."""

    def __init__(
        self,
        ai_registry: Any = None,
        ai_service: Any = None,
        session: Any = None,
        undo: Any = None,
        settings: Any = None,
        selection: Any = None,
        mixer: Any = None,
    ) -> None:
        self._registry = ai_registry
        self._ai = ai_service
        self._session = session
        self._undo = undo
        self._settings = settings
        self._selection = selection
        self._mixer = mixer

        self._providers: list[AIProviderOption] = []
        self._selected_provider_id: str = "local_qwen4"
        self._custom_endpoint_url: str = "http://127.0.0.1:8080/v1"
        self._custom_model_id: str = DEFAULT_QWEN4_MODEL_ID
        self._custom_api_key: str = ""
        self._owned_custom_provider: OpenAICompatibleProvider | None = None

        self._context_tokens: int = 8192  # 8192 | 16384
        self._kv_cache_type: str = "q8_0"
        self._flash_attn: bool = True
        self._mtp_enabled: bool = True
        self._bundle_status = LocalBundleStatus()

        self._messages: list[AIChatMessage] = []
        self._audits: list[ToolCallAuditEntry] = []
        self._sculpt = MicroSculptSession()
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._in_self_commit: bool = False
        self._hydrate_custom_endpoint()
        self.refresh_providers()
        if self._session is not None and hasattr(self._session, "subscribe_changes"):
            unsub = self._session.subscribe_changes(self._on_session_changed)
            if callable(unsub):
                self._unsubs.append(unsub)

    def _hydrate_custom_endpoint(self) -> None:
        if self._settings is None or not hasattr(self._settings, "get"):
            return
        saved = self._settings.get(_CUSTOM_ENDPOINT_SETTINGS_KEY)
        if isinstance(saved, Mapping):
            url = str(saved.get("base_url") or "").strip()
            model = str(saved.get("model_id") or "").strip()
            if url:
                self._custom_endpoint_url = url
            if model:
                self._custom_model_id = model

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for fn in list(self._listeners):
            fn()

    def _on_session_changed(self, _doc: ProjectDocument) -> None:
        if self._in_self_commit:
            return
        self._sculpt = MicroSculptSession()
        self._notify()

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._listeners.clear()
        if self._owned_custom_provider is not None:
            self._owned_custom_provider.close()
            self._owned_custom_provider = None

    @property
    def selected_provider_id(self) -> str:
        return self._selected_provider_id

    def select_provider(self, provider_id: str) -> None:
        self._selected_provider_id = provider_id
        if self._ai is not None and hasattr(self._ai, "set_default_provider"):
            self._ai.set_default_provider(provider_id)

    @property
    def context_tokens(self) -> int:
        return self._context_tokens

    def set_context_tokens(self, tokens: int) -> None:
        self._context_tokens = 16384 if int(tokens) >= 16384 else 8192
        self.refresh_bundle_status()

    @property
    def flash_attn(self) -> bool:
        return self._flash_attn

    def set_flash_attn(self, enabled: bool) -> None:
        self._flash_attn = bool(enabled)
        self.refresh_bundle_status()

    @property
    def mtp_enabled(self) -> bool:
        return self._mtp_enabled

    def set_mtp_enabled(self, enabled: bool) -> None:
        self._mtp_enabled = bool(enabled)
        self.refresh_bundle_status()

    @property
    def custom_endpoint(self) -> tuple[str, str]:
        return self._custom_endpoint_url, self._custom_model_id

    def configure_custom_endpoint(self, base_url: str, model_id: str, api_key: str = "") -> AIProviderOption:
        provider, opt = build_custom_openai_provider(base_url, model_id, api_key)
        if self._registry is not None and hasattr(self._registry, "register_provider"):
            if hasattr(self._registry, "get_provider"):
                prev = self._registry.get_provider("custom_openai")
                prev_close = getattr(prev, "close", None) if prev is not None else None
                if callable(prev_close):
                    prev_close()
            self._registry.register_provider(provider)
            if self._owned_custom_provider is not None:
                self._owned_custom_provider.close()
                self._owned_custom_provider = None
        else:
            if self._owned_custom_provider is not None:
                self._owned_custom_provider.close()
            self._owned_custom_provider = provider

        self._custom_endpoint_url = opt.base_url
        self._custom_model_id = opt.model_id
        self._custom_api_key = api_key.strip()
        if self._settings is not None and hasattr(self._settings, "set"):
            self._settings.set(
                _CUSTOM_ENDPOINT_SETTINGS_KEY,
                {"base_url": opt.base_url, "model_id": opt.model_id},
            )

        self._providers = [p for p in self._providers if p.provider_id != "custom_openai"]
        self._providers.append(opt)
        self.select_provider(opt.provider_id)
        return opt

    def list_providers(self) -> tuple[AIProviderOption, ...]:
        return tuple(self._providers)

    def refresh_providers(self) -> tuple[AIProviderOption, ...]:
        items = collect_provider_options(
            self._registry,
            default_qwen_model_id=DEFAULT_QWEN4_MODEL_ID,
            custom_endpoint_url=self._custom_endpoint_url,
            custom_model_id=self._custom_model_id,
        )
        self._providers = items
        if not any(p.provider_id == self._selected_provider_id for p in items) and items:
            self._selected_provider_id = items[0].provider_id
        return tuple(self._providers)

    @property
    def bundle_status(self) -> LocalBundleStatus:
        return self._bundle_status

    def refresh_bundle_status(self, *, custom_home: str | None = None) -> LocalBundleStatus:
        env = {"WUBAIJI_AI_EFFECT_HOME": custom_home} if custom_home else None
        res = resolve_ai_effect_paths(environ=env, require_existing=True)
        manifest_ok = bool(res.resolved_home) and (Path(res.resolved_home) / "manifest.json").is_file()
        w_ok = False
        s_ok = False
        if self._ai is not None and hasattr(self._ai, "active_local_model"):
            m: LocalModelManifest | None = self._ai.active_local_model()
            if m is not None:
                w_ok = verify_file_sha256(m.weight_path, m.weight_sha256) if m.weight_sha256 else bool(m.weight_path)
                s_ok = verify_file_sha256(m.server_path, m.server_sha256) if m.server_sha256 else bool(m.server_path)

        ctx_k = "16K" if self._context_tokens >= 16384 else "8K"
        fa_lbl = "FlashAttn=ON" if self._flash_attn else "FlashAttn=OFF"
        mtp_lbl = "MTP=ON" if self._mtp_enabled else "MTP=OFF"
        loc_lbl = f"{res.source}: {res.resolved_home}" if res.resolved_home else "未部署外部模型包"
        sha_lbl = "SHA-256 已校验" if (w_ok and s_ok) else "SHA-256 待校验/未加载"
        self._bundle_status = LocalBundleStatus(
            resolved_home=res.resolved_home,
            source=res.source,
            manifest_present=manifest_ok,
            weight_sha256_ok=w_ok,
            server_sha256_ok=s_ok,
            context_tokens=self._context_tokens,
            kv_cache_type=self._kv_cache_type,
            flash_attn=self._flash_attn,
            mtp_enabled=self._mtp_enabled,
            summary=f"{loc_lbl} · {ctx_k} · {self._kv_cache_type} · {fa_lbl} · {mtp_lbl} · {sha_lbl}",
        )
        return self._bundle_status

    @property
    def messages(self) -> tuple[AIChatMessage, ...]:
        return tuple(self._messages)

    @property
    def audits(self) -> tuple[ToolCallAuditEntry, ...]:
        return tuple(self._audits)

    def _current_undo_snapshot_id(self) -> str | None:
        if self._undo is None or not hasattr(self._undo, "history"):
            return None
        hist = self._undo.history()
        return hist[-1].snapshot_id if hist else None

    def live_selection(self) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        """Read current live `(fixture_ids, clip_ids, track_ids)` from bound SelectionStore."""
        if self._selection is None:
            return (), (), ()
        fids = tuple(str(x) for x in (getattr(self._selection, "fixture_ids", None) or ()))
        cids = tuple(str(x) for x in (getattr(self._selection, "clip_ids", None) or ()))
        tids = tuple(str(x) for x in (getattr(self._selection, "track_ids", None) or ()))
        return fids, cids, tids

    def _build_mode_request(
        self,
        prompt: str,
        *,
        mode_id: str,
        doc: ProjectDocument,
        target_fixture_ids: Sequence[str] = (),
        target_clip_id: str = "",
        target_track_id: str = "",
    ) -> AIModeRequest:
        sel_fids, sel_cids, sel_tids = self.live_selection()
        eff_fids = tuple(str(x) for x in target_fixture_ids) if target_fixture_ids else sel_fids
        eff_cid = target_clip_id or (sel_cids[0] if sel_cids else "")
        eff_tid = target_track_id or (sel_tids[0] if sel_tids else "")
        return AIModeRequest(
            request_id=f"req_{uuid.uuid4().hex[:8]}",
            mode_id=mode_id,
            prompt=prompt,
            target_fixture_ids=eff_fids,
            target_track_id=eff_tid,
            target_clip_id=eff_cid,
            project_revision=doc.revision,
            context={
                "selected_fixture_ids": list(eff_fids),
                "selected_clip_ids": list(sel_cids) if sel_cids else ([eff_cid] if eff_cid else []),
                "selected_track_ids": list(sel_tids) if sel_tids else ([eff_tid] if eff_tid else []),
            },
        )

    def _evaluate_step_policy(self, action: str, arguments: Mapping[str, Any]) -> PolicyDecision:
        if self._ai is not None and hasattr(self._ai, "evaluate_policy"):
            return self._ai.evaluate_policy(action, arguments)
        return PolicyDecision(
            decision_id=f"pol_{uuid.uuid4().hex[:8]}",
            action=action,
            outcome=PolicyOutcome.ALLOW,
        )

    def _commit_proposal_if_allowed(
        self,
        before_doc: ProjectDocument,
        proposal: AIPlanProposal,
        req: AIModeRequest,
        step_decisions: Sequence[PolicyDecision],
    ) -> tuple[int | None, str | None, bool]:
        if self._session is None or not hasattr(self._session, "document"):
            return None, None, False
        if self._session.document != before_doc:
            return self._session.document.revision, self._current_undo_snapshot_id(), True
        if step_decisions and any(d.outcome != PolicyOutcome.ALLOW for d in step_decisions):
            return None, None, False
        updated_doc, mutated = apply_proposal_to_document(
            before_doc,
            proposal,
            prompt=req.prompt,
            target_fixture_ids=req.target_fixture_ids,
            target_clip_id=req.target_clip_id,
            target_track_id=req.target_track_id,
        )
        if not mutated or not hasattr(self._session, "replace_document"):
            return None, None, False
        self._in_self_commit = True
        try:
            committed = self._session.replace_document(
                updated_doc,
                label=f"AI 操作: {req.mode_id}",
                record_undo=True,
            )
        finally:
            self._in_self_commit = False
        return committed.revision, self._current_undo_snapshot_id(), True

    def submit_prompt(
        self,
        prompt: str,
        *,
        mode_id: str = "effect_v3_create",
        target_fixture_ids: Sequence[str] = (),
        target_clip_id: str = "",
        target_track_id: str = "",
    ) -> AIChatMessage:
        clean = prompt.strip()
        user_msg = AIChatMessage(message_id=f"msg_{uuid.uuid4().hex[:8]}", role="user", text=clean)
        self._messages.append(user_msg)

        doc = (
            self._session.document
            if self._session is not None and hasattr(self._session, "document")
            else ProjectDocument()
        )
        if mode_id == "full_song_auto_choreography":
            return self._record_denied_turn(
                mode_id=mode_id,
                prompt=clean,
                reason="已禁用全曲 AI 自动编舞；仅支持选区精调与局部效果生成",
                matched_rule="veto_full_song_choreography",
                before_rev=doc.revision,
            )

        req = self._build_mode_request(
            clean,
            mode_id=mode_id,
            doc=doc,
            target_fixture_ids=target_fixture_ids,
            target_clip_id=target_clip_id,
            target_track_id=target_track_id,
        )
        proposal: AIPlanProposal | None = None
        audits: list[ToolCallAuditEntry] = []

        if self._ai is not None and hasattr(self._ai, "run_mode"):
            try:
                run_result = self._ai.run_mode(req, doc, provider_id=self._selected_provider_id)
            except (LookupError, RuntimeError, PermissionError, ValueError) as exc:
                return self._record_denied_turn(
                    mode_id=mode_id,
                    prompt=clean,
                    reason=str(exc),
                    matched_rule="ai_mode_runtime_error",
                    before_rev=doc.revision,
                )
            if isinstance(run_result, AIPlanProposal):
                proposal = run_result
                decisions = [self._evaluate_step_policy(s.action, s.arguments) for s in run_result.steps]
                committed_rev, committed_snap_id, mutated = self._commit_proposal_if_allowed(
                    doc, run_result, req, decisions
                )
                for step, dec in zip(run_result.steps, decisions, strict=True):
                    audit = ToolCallAuditEntry(
                        entry_id=f"aud_{uuid.uuid4().hex[:8]}",
                        tool_name=step.action,
                        arguments=dict(step.arguments),
                        decision=dec,
                        snapshot_before_rev=doc.revision,
                        committed_rev=committed_rev,
                        committed_snapshot_id=committed_snap_id,
                        mutated_document=mutated,
                    )
                    audits.append(audit)
                    self._audits.append(audit)
                reply_text = run_result.summary
            else:
                reply_text = str(run_result)
        else:
            dec = PolicyDecision(
                decision_id=f"pol_{uuid.uuid4().hex[:8]}",
                action=mode_id,
                outcome=PolicyOutcome.ALLOW,
                reason="Dry preview (no AI service bound)",
            )
            audit = ToolCallAuditEntry(
                entry_id=f"aud_{uuid.uuid4().hex[:8]}",
                tool_name=mode_id,
                arguments={"prompt": clean},
                decision=dec,
                snapshot_before_rev=doc.revision,
                committed_rev=None,
                committed_snapshot_id=None,
                mutated_document=False,
            )
            audits.append(audit)
            self._audits.append(audit)
            reply_text = f"[{self._selected_provider_id}] 已受理局部指令: {clean}"

        assistant_msg = AIChatMessage(
            message_id=f"msg_{uuid.uuid4().hex[:8]}",
            role="assistant",
            text=reply_text,
            proposal=proposal,
            tool_audits=tuple(audits),
        )
        self._messages.append(assistant_msg)
        return assistant_msg

    def _record_denied_turn(
        self,
        *,
        mode_id: str,
        prompt: str,
        reason: str,
        matched_rule: str,
        before_rev: int,
    ) -> AIChatMessage:
        decision = PolicyDecision(
            decision_id=f"pol_{uuid.uuid4().hex[:8]}",
            action=mode_id,
            outcome=PolicyOutcome.DENY,
            reason=reason,
            matched_rule=matched_rule,
        )
        audit = ToolCallAuditEntry(
            entry_id=f"aud_{uuid.uuid4().hex[:8]}",
            tool_name=mode_id,
            arguments={"prompt": prompt},
            decision=decision,
            snapshot_before_rev=before_rev,
            committed_rev=None,
            committed_snapshot_id=None,
            mutated_document=False,
        )
        self._audits.append(audit)
        reply = AIChatMessage(
            message_id=f"msg_{uuid.uuid4().hex[:8]}",
            role="assistant",
            text=decision.reason,
            tool_audits=(audit,),
        )
        self._messages.append(reply)
        return reply

    def _matches_current_undo_state(self, audit: ToolCallAuditEntry) -> bool:
        if not audit.mutated_document or audit.committed_rev is None:
            return False
        if self._undo is None or self._session is None or not hasattr(self._undo, "undo"):
            return False
        if not self._undo.can_undo():
            return False
        if self._session.document.revision != audit.committed_rev:
            return False
        if audit.committed_snapshot_id is not None and hasattr(self._undo, "history"):
            if hasattr(self._undo, "can_redo") and self._undo.can_redo():
                return False
            hist = self._undo.history()
            if not hist or hist[-1].snapshot_id != audit.committed_snapshot_id:
                return False
        return True

    def rollback_audit_entry(self, entry_id: str) -> bool:
        idx = next((i for i, a in enumerate(self._audits) if a.entry_id == entry_id), -1)
        if idx < 0:
            return False
        audit = self._audits[idx]
        if audit.rolled_back or not self._matches_current_undo_state(audit):
            return False
        res = self._undo.undo(self._session.document)
        if res is None:
            return False
        prev_doc, _ref = res
        self._in_self_commit = True
        try:
            self._session.replace_document(prev_doc, label=f"回滚 AI 操作: {audit.tool_name}", record_undo=False)
        finally:
            self._in_self_commit = False
        for i, entry in enumerate(self._audits):
            same_commit = entry.entry_id == audit.entry_id or (
                entry.mutated_document
                and entry.committed_rev == audit.committed_rev
                and entry.committed_snapshot_id == audit.committed_snapshot_id
            )
            if same_commit and not entry.rolled_back:
                self._audits[i] = ToolCallAuditEntry(
                    entry_id=entry.entry_id,
                    tool_name=entry.tool_name,
                    arguments=entry.arguments,
                    decision=entry.decision,
                    snapshot_before_rev=entry.snapshot_before_rev,
                    committed_rev=entry.committed_rev,
                    committed_snapshot_id=entry.committed_snapshot_id,
                    mutated_document=entry.mutated_document,
                    rolled_back=True,
                )
        return True

    # -------------------------------------------------------------------------
    # <1.5s Inline Selection Micro-Sculpt (Enter commit Undo / Esc revert)
    # -------------------------------------------------------------------------

    @property
    def sculpt_session(self) -> MicroSculptSession:
        return self._sculpt

    def begin_micro_sculpt(
        self,
        fixture_ids: Sequence[str] = (),
        clip_id: str = "",
        track_id: str = "",
    ) -> MicroSculptSession:
        sel_fids, sel_cids, sel_tids = self.live_selection()
        eff_fids = tuple(str(x) for x in fixture_ids) if fixture_ids else sel_fids
        eff_cid = clip_id or (sel_cids[0] if sel_cids else "")
        eff_tid = track_id or (sel_tids[0] if sel_tids else "")
        base_doc = (
            self._session.document
            if self._session is not None and hasattr(self._session, "document")
            else ProjectDocument()
        )
        self._sculpt = MicroSculptSession(
            active=True,
            target_fixture_ids=eff_fids,
            target_clip_id=eff_cid,
            target_track_id=eff_tid,
            baseline_document=base_doc,
        )
        return self._sculpt

    def compute_micro_sculpt_proposal(
        self,
        prompt: str,
        *,
        baseline_document: ProjectDocument | None = None,
        target_fixture_ids: Sequence[str] = (),
        target_clip_id: str = "",
        target_track_id: str = "",
        provider_id: str | None = None,
    ) -> AIPlanProposal | None:
        """Pure worker-thread-safe proposal computation without mutating session or Qt state."""
        clean = prompt.strip()
        if not clean or self._ai is None or not hasattr(self._ai, "run_mode"):
            return None
        base_doc = baseline_document if baseline_document is not None else self._sculpt.baseline_document
        if base_doc is None:
            return None
        req = AIModeRequest(
            request_id=f"sc_{uuid.uuid4().hex[:8]}",
            mode_id="clip_post_refine",
            prompt=clean,
            target_fixture_ids=tuple(target_fixture_ids),
            target_track_id=target_track_id,
            target_clip_id=target_clip_id,
            project_revision=base_doc.revision,
        )
        result = self._ai.run_mode(
            req,
            base_doc,
            provider_id=provider_id if provider_id is not None else self._selected_provider_id,
        )
        return result if isinstance(result, AIPlanProposal) else None

    def apply_micro_sculpt_proposal(
        self,
        prompt: str,
        proposal: AIPlanProposal | None,
    ) -> ProjectDocument | None:
        """Apply a computed micro-sculpt proposal as a non-destructive live preview (GUI thread)."""
        if not self._sculpt.active or self._sculpt.baseline_document is None:
            return None
        self._sculpt.prompt = prompt.strip()
        self._sculpt.preview_proposal = proposal
        if proposal is None:
            self._sculpt.preview_document = None
            return None

        preview_doc, mutated = apply_proposal_to_document(
            self._sculpt.baseline_document,
            proposal,
            prompt=self._sculpt.prompt,
            target_fixture_ids=self._sculpt.target_fixture_ids,
            target_clip_id=self._sculpt.target_clip_id,
            target_track_id=self._sculpt.target_track_id,
        )
        self._sculpt.preview_document = preview_doc if mutated else None
        if (
            mutated
            and self._session is not None
            and hasattr(self._session, "replace_document")
            and self._session.document != preview_doc
        ):
            self._in_self_commit = True
            try:
                self._session.replace_document(
                    preview_doc,
                    label=f"预览 AI 选区微调: {self._sculpt.prompt or 'sculpt'}",
                    record_undo=False,
                )
            finally:
                self._in_self_commit = False
        return self._sculpt.preview_document

    def preview_micro_sculpt(self, prompt: str) -> AIPlanProposal | None:
        if not self._sculpt.active:
            self.begin_micro_sculpt()
        proposal = self.compute_micro_sculpt_proposal(
            prompt,
            baseline_document=self._sculpt.baseline_document,
            target_fixture_ids=self._sculpt.target_fixture_ids,
            target_clip_id=self._sculpt.target_clip_id,
            target_track_id=self._sculpt.target_track_id,
            provider_id=self._selected_provider_id,
        )
        self.apply_micro_sculpt_proposal(prompt, proposal)
        return self._sculpt.preview_proposal

    def commit_micro_sculpt(self) -> bool:
        """Commit sculpted preview document cleanly with an atomic Undo checkpoint (`Enter`)."""
        if not self._sculpt.active:
            return False
        base_doc = self._sculpt.baseline_document
        target_doc = self._sculpt.preview_document
        if target_doc is None or (base_doc is not None and target_doc == base_doc):
            return False
        if (
            self._session is not None
            and hasattr(self._session, "replace_document")
            and hasattr(self._session, "document")
        ):
            self._in_self_commit = True
            try:
                if base_doc is not None and self._session.document != base_doc:
                    self._session.replace_document(
                        base_doc,
                        label="恢复微调基线",
                        record_undo=False,
                    )
                self._session.replace_document(
                    target_doc,
                    label=f"AI 选区微调: {self._sculpt.prompt or 'sculpt'}",
                    record_undo=True,
                )
            finally:
                self._in_self_commit = False
        self._sculpt.committed = True
        self._sculpt.active = False
        return True

    def cancel_micro_sculpt(self) -> bool:
        """Instant revert back to baseline snapshot without polluting Undo (`Esc`)."""
        if not self._sculpt.active:
            return False
        if (
            self._sculpt.baseline_document is not None
            and self._session is not None
            and hasattr(self._session, "replace_document")
        ):
            self._in_self_commit = True
            try:
                self._session.replace_document(
                    self._sculpt.baseline_document,
                    label="取消 AI 选区微调",
                    record_undo=False,
                )
            finally:
                self._in_self_commit = False
        self._sculpt = MicroSculptSession(active=False)
        return True
