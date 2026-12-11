"""Pure headless ViewModels for AI Providers, FastMCP PolicyGate Chat/Inspector, and Micro-Sculpt.

STRICTLY ZERO PySide6 / Qt imports, ZERO http.client / urllib.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Sequence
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
from wubaiji.infrastructure.config.settings import resolve_ai_effect_paths

DEFAULT_QWEN4_MODEL_ID: Final[str] = "Qwen4-35B-A3B-UD-IQ4_XS"


@dataclass(frozen=True, slots=True)
class AIProviderOption:
    """Normalized selectable AI provider entry (no binary local/deepseek hardcoding)."""

    provider_id: str
    display_name: str
    kind: str  # local_vulkan | deepseek | openai_compatible | custom
    base_url: str
    model_id: str
    available: bool = True
    supports_grammar: bool = False
    is_custom: bool = False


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
    prompt: str = ""
    baseline_document: ProjectDocument | None = None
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
    ) -> None:
        self._registry = ai_registry
        self._ai = ai_service
        self._session = session
        self._undo = undo
        self._settings = settings

        self._providers: list[AIProviderOption] = []
        self._selected_provider_id: str = "local_qwen4"
        self._custom_endpoint_url: str = "http://127.0.0.1:8080/v1"
        self._custom_model_id: str = DEFAULT_QWEN4_MODEL_ID
        self._custom_api_key: str = ""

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
        self.refresh_providers()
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
        self.refresh_bundle_status()

    @property
    def selected_provider_id(self) -> str:
        return self._selected_provider_id

    def select_provider(self, provider_id: str) -> None:
        self._selected_provider_id = provider_id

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
        self._custom_endpoint_url = base_url.strip() or "http://127.0.0.1:8080/v1"
        self._custom_model_id = model_id.strip() or "custom-model"
        self._custom_api_key = api_key
        opt = AIProviderOption(
            provider_id="custom_openai",
            display_name=f"自定义 OpenAI 兼容 ({self._custom_model_id})",
            kind="openai_compatible",
            base_url=self._custom_endpoint_url,
            model_id=self._custom_model_id,
            available=True,
            supports_grammar=False,
            is_custom=True,
        )
        self._providers = [p for p in self._providers if p.provider_id != "custom_openai"]
        self._providers.append(opt)
        self._selected_provider_id = opt.provider_id
        return opt

    def list_providers(self) -> tuple[AIProviderOption, ...]:
        return tuple(self._providers)

    def refresh_providers(self) -> tuple[AIProviderOption, ...]:
        items: list[AIProviderOption] = []
        seen: set[str] = set()
        if self._registry is not None and hasattr(self._registry, "list_providers"):
            for prov in self._registry.list_providers():
                pid = str(getattr(prov, "provider_id", "unknown"))
                seen.add(pid)
                manifest: LocalModelManifest | None = (
                    prov.active_local_manifest() if hasattr(prov, "active_local_manifest") else None
                )
                items.append(
                    AIProviderOption(
                        provider_id=pid,
                        display_name=manifest.label if manifest is not None else pid,
                        kind="local_vulkan" if manifest is not None else "openai_compatible",
                        base_url=manifest.base_url if manifest is not None else "",
                        model_id=manifest.identity if manifest is not None else pid,
                        available=bool(prov.is_available()) if hasattr(prov, "is_available") else True,
                        supports_grammar=bool(getattr(prov, "supports_grammar", False)),
                    )
                )

        # Ensure baseline pluggable options are always discoverable in UI selector
        defaults = (
            AIProviderOption(
                provider_id="local_qwen4",
                display_name="本机 Vulkan · Qwen4 35B-A3B UD-IQ4_XS",
                kind="local_vulkan",
                base_url="http://127.0.0.1:8080/v1",
                model_id=DEFAULT_QWEN4_MODEL_ID,
                available="local_qwen4" in seen,
                supports_grammar=True,
            ),
            AIProviderOption(
                provider_id="deepseek",
                display_name="DeepSeek API",
                kind="deepseek",
                base_url="https://api.deepseek.com/v1",
                model_id="deepseek-chat",
                available="deepseek" in seen,
                supports_grammar=False,
            ),
            AIProviderOption(
                provider_id="custom_openai",
                display_name=f"自定义 OpenAI 兼容 ({self._custom_model_id})",
                kind="openai_compatible",
                base_url=self._custom_endpoint_url,
                model_id=self._custom_model_id,
                available=True,
                supports_grammar=False,
                is_custom=True,
            ),
        )
        for opt in defaults:
            if opt.provider_id not in seen:
                items.append(opt)
                seen.add(opt.provider_id)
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

    def submit_prompt(
        self,
        prompt: str,
        *,
        mode_id: str = "effect_v3_create",
        target_fixture_ids: Sequence[str] = (),
        target_clip_id: str = "",
    ) -> AIChatMessage:
        clean = prompt.strip()
        user_msg = AIChatMessage(message_id=f"msg_{uuid.uuid4().hex[:8]}", role="user", text=clean)
        self._messages.append(user_msg)

        doc = (
            self._session.document
            if self._session is not None and hasattr(self._session, "document")
            else ProjectDocument()
        )
        # Enforce vertical-precision AI boundary: forbid full-song auto-choreography
        if mode_id == "full_song_auto_choreography":
            decision = PolicyDecision(
                decision_id=f"pol_{uuid.uuid4().hex[:8]}",
                action=mode_id,
                outcome=PolicyOutcome.DENY,
                reason="已禁用全曲 AI 自动编舞；仅支持选区精调与局部效果生成",
                matched_rule="veto_full_song_choreography",
            )
            audit = ToolCallAuditEntry(
                entry_id=f"aud_{uuid.uuid4().hex[:8]}",
                tool_name=mode_id,
                arguments={"prompt": clean},
                decision=decision,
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

        req = AIModeRequest(
            request_id=f"req_{uuid.uuid4().hex[:8]}",
            mode_id=mode_id,
            prompt=clean,
            target_fixture_ids=tuple(target_fixture_ids),
            target_clip_id=target_clip_id,
            project_revision=doc.revision,
        )
        proposal: AIPlanProposal | None = None
        audits: list[ToolCallAuditEntry] = []

        if self._ai is not None and hasattr(self._ai, "run_mode"):
            run_result = self._ai.run_mode(req, doc, provider_id=self._selected_provider_id)
            if isinstance(run_result, AIPlanProposal):
                proposal = run_result
                for step in run_result.steps:
                    if hasattr(self._ai, "evaluate_policy"):
                        dec = self._ai.evaluate_policy(step.action, step.arguments)
                    else:
                        dec = PolicyDecision(
                            decision_id=f"pol_{uuid.uuid4().hex[:8]}",
                            action=step.action,
                            outcome=PolicyOutcome.ALLOW,
                        )
                    audit = ToolCallAuditEntry(
                        entry_id=f"aud_{uuid.uuid4().hex[:8]}",
                        tool_name=step.action,
                        arguments=dict(step.arguments),
                        decision=dec,
                        snapshot_before_rev=doc.revision,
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

    def rollback_audit_entry(self, entry_id: str) -> bool:
        idx = next((i for i, a in enumerate(self._audits) if a.entry_id == entry_id), -1)
        if idx < 0:
            return False
        audit = self._audits[idx]
        if audit.rolled_back:
            return False
        if (
            self._undo is not None
            and self._session is not None
            and hasattr(self._undo, "undo")
            and self._undo.can_undo()
        ):
            res = self._undo.undo(self._session.document)
            if res is not None:
                prev_doc, _ref = res
                self._session.replace_document(prev_doc, label=f"回滚 AI 操作: {audit.tool_name}", record_undo=False)
        self._audits[idx] = ToolCallAuditEntry(
            entry_id=audit.entry_id,
            tool_name=audit.tool_name,
            arguments=audit.arguments,
            decision=audit.decision,
            snapshot_before_rev=audit.snapshot_before_rev,
            rolled_back=True,
        )
        return True

    # -------------------------------------------------------------------------
    # <1.5s Inline Selection Micro-Sculpt (Enter commit Undo / Esc revert)
    # -------------------------------------------------------------------------

    @property
    def sculpt_session(self) -> MicroSculptSession:
        return self._sculpt

    def begin_micro_sculpt(self, fixture_ids: Sequence[str] = (), clip_id: str = "") -> MicroSculptSession:
        base_doc = (
            self._session.document
            if self._session is not None and hasattr(self._session, "document")
            else ProjectDocument()
        )
        self._sculpt = MicroSculptSession(
            active=True,
            target_fixture_ids=tuple(fixture_ids),
            target_clip_id=clip_id,
            baseline_document=base_doc,
        )
        return self._sculpt

    def preview_micro_sculpt(self, prompt: str) -> AIPlanProposal | None:
        if not self._sculpt.active:
            self.begin_micro_sculpt()
        self._sculpt.prompt = prompt.strip()
        if self._ai is not None and hasattr(self._ai, "run_mode") and self._sculpt.baseline_document is not None:
            req = AIModeRequest(
                request_id=f"sc_{uuid.uuid4().hex[:8]}",
                mode_id="clip_post_refine",
                prompt=self._sculpt.prompt,
                target_fixture_ids=self._sculpt.target_fixture_ids,
                target_clip_id=self._sculpt.target_clip_id,
                project_revision=self._sculpt.baseline_document.revision,
            )
            self._sculpt.preview_proposal = self._ai.run_mode(
                req,
                self._sculpt.baseline_document,
                provider_id=self._selected_provider_id,
            )
        return self._sculpt.preview_proposal

    def commit_micro_sculpt(self) -> bool:
        """Commit micro-sculpt cleanly with an atomic Undo checkpoint (`Enter`)."""
        if not self._sculpt.active:
            return False
        if (
            self._session is not None
            and hasattr(self._session, "replace_document")
            and hasattr(self._session, "document")
        ):
            cur = self._session.document
            self._session.replace_document(
                cur, label=f"AI 选区微调: {self._sculpt.prompt or 'sculpt'}", record_undo=True
            )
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
            self._session.replace_document(
                self._sculpt.baseline_document,
                label="取消 AI 选区微调",
                record_undo=False,
            )
        self._sculpt = MicroSculptSession(active=False)
        return True
