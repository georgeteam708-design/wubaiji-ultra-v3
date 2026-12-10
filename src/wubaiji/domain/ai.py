"""L0 Pure Domain AI orchestration, safety policy, MCP tool invocation, and local model manifests.

Zero Qt imports, zero HTTP/socket IO, zero OpenAI/MCP runtime SDK dependencies.
"""

from __future__ import annotations

import re
from typing import Any, Final

import msgspec

from .effects import ClipPostProgram, EffectProgramV3
from .enums import PolicyOutcome

_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")


class AIModeRequest(msgspec.Struct, frozen=True):
    """Normalized request entering an IAIModePlugin."""

    request_id: str
    mode_id: str  # e.g. "effect_v3_create" | "clip_post_refine" | "choreography" | "layout_refine"
    prompt: str
    target_fixture_ids: tuple[str, ...] = ()
    target_track_id: str = ""
    target_clip_id: str = ""
    project_revision: int = 0
    grammar_id: str = ""
    max_tokens: int = 2048
    temperature: float = 0.0
    context: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class AIPlanStep(msgspec.Struct, frozen=True):
    """Single atomic authoring step inside an AIPlanProposal."""

    step_id: str
    action: str
    target_id: str = ""
    summary: str = ""
    arguments: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    requires_confirmation: bool = False


class AIPlanProposal(msgspec.Struct, frozen=True):
    """Validated structured proposal emitted by an AI mode before mutation commit."""

    proposal_id: str
    request_id: str
    mode_id: str
    summary: str
    steps: tuple[AIPlanStep, ...] = ()
    effect_program: EffectProgramV3 | None = None
    post_program: ClipPostProgram | None = None
    confidence: float = 1.0
    diagnostics: tuple[str, ...] = ()
    estimated_dmx_channels: int = 0


class PolicyDecision(msgspec.Struct, frozen=True):
    """Auditable safety & capability policy verdict for an AI or MCP operation."""

    decision_id: str
    action: str
    outcome: PolicyOutcome
    reason: str = ""
    matched_rule: str = ""
    requires_live_arm_check: bool = False
    metadata: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])

    @property
    def is_allowed(self) -> bool:
        return self.outcome == PolicyOutcome.ALLOW


class McpToolInvocation(msgspec.Struct, frozen=True):
    """Typed record of an inbound or outbound FastMCP tool call."""

    invocation_id: str
    tool_name: str
    arguments: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    caller_id: str = "local"
    project_revision: int = 0
    dry_run: bool = False
    policy: PolicyDecision | None = None


class LocalModelManifest(msgspec.Struct, frozen=True):
    """Cryptographically verified local LLM deployment descriptor (exact parity with LocalCandidate)."""

    identity: str
    label: str
    backend: str = "llama.cpp"
    port: int = 8080
    context_tokens: int = 8192
    quantization: str = ""
    total_parameters: int = 0
    server_path: str = ""
    server_sha256: str = ""
    weight_path: str = ""
    weight_sha256: str = ""
    device: str = "auto"
    gpu_layers: str = "auto"
    threads: int = 8
    microbatch: int = 512
    reasoning_budget: int = 0
    reasoning_effort: str = "none"
    disable_thinking: bool = True
    workstation: bool = False
    mtp_enabled: bool = False
    reasoning_mode: str = "fast"

    def __post_init__(self) -> None:
        if not 1 <= self.port <= 65535:
            raise ValueError(f"LocalModelManifest.port out of 1..65535: {self.port}")
        if self.server_sha256 and not _SHA256_RE.fullmatch(self.server_sha256):
            raise ValueError("LocalModelManifest.server_sha256 must be 64 lowercase hex chars")
        if self.weight_sha256 and not _SHA256_RE.fullmatch(self.weight_sha256):
            raise ValueError("LocalModelManifest.weight_sha256 must be 64 lowercase hex chars")

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


__all__ = [
    "AIModeRequest",
    "AIPlanProposal",
    "AIPlanStep",
    "LocalModelManifest",
    "McpToolInvocation",
    "PolicyDecision",
]
