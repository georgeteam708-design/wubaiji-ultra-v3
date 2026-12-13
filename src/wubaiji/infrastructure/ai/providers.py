"""Pluggable LLM providers (`IAIProvider`) using `httpx` + `openai` SDK with `%llguidance` grammar support.

Zero `http.client`, zero `urllib`, zero Qt imports, zero global singletons.
Registers built-in providers (`LocalQwenProvider`, `DeepSeekProvider`,
`OpenAICompatibleProvider`) through the L1 Pluggy SPI (`wubaiji_register_ai_providers`).
"""

from __future__ import annotations

import ipaddress
import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, cast

import httpx
import msgspec
import pluggy

from wubaiji.domain.ai import LocalModelManifest
from wubaiji.ports.registries import (
    AICompletionRequest,
    AICompletionResponse,
    IAIModePlugin,
    IAIProvider,
    IAIRegistry,
    hookimpl,
)
from wubaiji.ports.services import IClock

from .llama_runtime import LlamaServerManager

if TYPE_CHECKING:
    import openai

DEEPSEEK_DEFAULT_BASE_URL: Final[str] = "https://api.deepseek.com/v1"
DEEPSEEK_DEFAULT_MODEL: Final[str] = "deepseek-chat"
_LLGUIDANCE_JSON_PREFIX: Final[str] = "%llguidance {}\nstart: %json "
_ALLOWED_EXTRA_BODY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "chat_template_kwargs",
        "reasoning_effort",
        "reasoning_budget_tokens",
        "response_format",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "stop",
        "top_p",
        "seed",
        "cache_prompt",
        "grammar",
    }
)


class AIProviderError(RuntimeError):
    """Typed error raised when an LLM provider transport or protocol call fails."""


class AIProviderCancelledError(AIProviderError):
    """Raised when an in-flight completion is cancelled via `is_cancelled`."""


def is_loopback_host(hostname: str) -> bool:
    host = hostname.strip().lower().strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_local_or_private_host(hostname: str) -> bool:
    host = hostname.strip().lower().strip("[]")
    if host == "localhost" or "." not in host or host.endswith((".local", ".lan")):
        return True
    try:
        addr = ipaddress.ip_address(host)
        return addr.is_loopback or addr.is_private
    except ValueError:
        return False


def validate_provider_base_url(
    raw_url: str,
    *,
    require_loopback: bool = False,
    allow_insecure_local_http: bool = True,
) -> str:
    """Validate and normalize an OpenAI-compatible HTTP(S) base URL using `httpx.URL`."""
    cleaned = str(raw_url or "").strip().rstrip("/")
    if not cleaned:
        raise AIProviderError("Provider base_url must not be empty")
    try:
        parsed = httpx.URL(cleaned)
    except httpx.InvalidURL as exc:
        raise AIProviderError(f"Invalid provider base_url: {raw_url!r}") from exc
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise AIProviderError(f"Provider base_url must use http:// or https:// with host: {raw_url!r}")
    if parsed.userinfo or parsed.query or parsed.fragment:
        raise AIProviderError("Provider base_url must not include credentials, query strings, or fragments")
    if "/.." in parsed.path or "/./" in f"{parsed.path}/":
        raise AIProviderError("Provider base_url path must not contain traversal segments")
    if require_loopback and not is_loopback_host(parsed.host):
        raise AIProviderError(f"Local provider requires a loopback host, got: {parsed.host!r}")
    if parsed.scheme == "http" and (not allow_insecure_local_http or not is_local_or_private_host(parsed.host)):
        raise AIProviderError("Unencrypted http:// endpoints are only permitted on loopback/LAN hosts")
    return f"{cleaned}/v1" if not parsed.path or parsed.path == "/" else cleaned


class ProviderConfig(msgspec.Struct, frozen=True):
    """Immutable configuration for an OpenAI-compatible LLM provider."""

    provider_id: str
    base_url: str
    default_model: str
    api_key: str = ""
    api_key_env: str = ""
    timeout_s: float = 45.0
    supports_grammar: bool = False
    require_loopback: bool = False
    allow_insecure_local_http: bool = True
    extra_headers: dict[str, str] = msgspec.field(default_factory=dict[str, str])

    def __post_init__(self) -> None:
        if not self.provider_id.strip():
            raise ValueError("ProviderConfig.provider_id must not be empty")
        if self.timeout_s <= 0.0:
            raise ValueError("ProviderConfig.timeout_s must be positive")
        validate_provider_base_url(
            self.base_url,
            require_loopback=self.require_loopback,
            allow_insecure_local_http=self.allow_insecure_local_http,
        )


def _extract_grammar_json_schema(grammar: str) -> dict[str, Any] | None:
    if not grammar.startswith(_LLGUIDANCE_JSON_PREFIX):
        return None
    raw = grammar.removeprefix(_LLGUIDANCE_JSON_PREFIX).strip()
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


class OpenAICompatibleProvider:
    """OpenAI SDK + `httpx` provider satisfying `IAIProvider` with optional `%llguidance` grammar support."""

    def __init__(
        self,
        config: ProviderConfig,
        *,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: IClock | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._config = config
        self._base_url = validate_provider_base_url(
            config.base_url,
            require_loopback=config.require_loopback,
            allow_insecure_local_http=config.allow_insecure_local_http,
        )
        self._clock = clock
        self._env = env
        self._owns_client = http_client is None
        self._client_lock = Lock()
        self._closed = False
        self._http_client = http_client
        self._transport = transport

    def _client(self) -> httpx.Client:
        # Register providers without parsing cloud proxies or loading CA stores at desktop startup.
        with self._client_lock:
            if self._closed:
                raise AIProviderError(f"Provider {self.provider_id!r} is closed")
            if self._http_client is None:
                try:
                    self._http_client = httpx.Client(
                        timeout=self._config.timeout_s,
                        transport=self._transport,
                        headers=dict(self._config.extra_headers) or None,
                        trust_env=not self._config.require_loopback,
                    )
                except (httpx.InvalidURL, OSError, ValueError) as exc:
                    raise AIProviderError(
                        f"Provider {self.provider_id!r} could not start HTTP client. Check proxy and TLS settings."
                    ) from exc
            return self._http_client

    @property
    def config(self) -> ProviderConfig:
        return self._config

    @property
    def provider_id(self) -> str:
        return self._config.provider_id

    @property
    def supports_grammar(self) -> bool:
        return self._config.supports_grammar

    def _now_ms(self) -> float:
        return (self._clock.monotonic_s() if self._clock is not None else time.monotonic()) * 1000.0

    def _resolve_api_key(self) -> str:
        if self._config.api_key:
            return self._config.api_key
        if self._config.api_key_env:
            source = self._env if self._env is not None else os.environ
            return str(source.get(self._config.api_key_env, "") or "").strip()
        return ""

    def is_available(self) -> bool:
        if self._config.require_loopback:
            return True
        return bool(self._resolve_api_key())

    def active_local_manifest(self) -> LocalModelManifest | None:
        return None

    def _build_extra_body(self, request: AICompletionRequest) -> dict[str, Any]:
        extra_body: dict[str, Any] = {}
        for key, value in request.extra.items():
            if key in _ALLOWED_EXTRA_BODY_KEYS:
                extra_body[key] = value
        if request.cache_prompt:
            extra_body["cache_prompt"] = True
        if request.grammar:
            if self.supports_grammar:
                extra_body["grammar"] = request.grammar
            elif "response_format" not in extra_body:
                schema = _extract_grammar_json_schema(request.grammar)
                if schema is not None:
                    extra_body["response_format"] = {"type": "json_object"}
        return extra_body

    def _make_sdk_client(self, timeout_s: float) -> openai.OpenAI:
        import openai

        key = self._resolve_api_key() or "wubaiji-local-no-key"
        return openai.OpenAI(
            api_key=key,
            base_url=self._base_url,
            timeout=timeout_s,
            max_retries=0,
            http_client=cast(Any, self._client()),
        )

    def _validate_response_model(self, expected_model: str, returned_model: str) -> None:
        _ = (expected_model, returned_model)

    def complete(
        self,
        request: AICompletionRequest,
        *,
        on_token: Callable[[str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AICompletionResponse:
        if is_cancelled is not None and is_cancelled():
            raise AIProviderCancelledError("Completion request cancelled before dispatch")
        model = request.model or self._config.default_model
        if not model:
            raise AIProviderError(f"Provider {self.provider_id!r} requires a non-empty model name")

        from openai import APIError

        extra_body = self._build_extra_body(request)
        sdk = self._make_sdk_client(timeout_s=max(0.5, float(request.timeout_s)))
        messages = cast("Any", [dict(m) for m in request.messages])
        started_ms = self._now_ms()

        try:
            if on_token is not None:
                return self._complete_streaming(
                    sdk=sdk,
                    model=model,
                    messages=messages,
                    request=request,
                    extra_body=extra_body,
                    on_token=on_token,
                    is_cancelled=is_cancelled,
                    started_ms=started_ms,
                )
            completion = sdk.chat.completions.create(
                model=model,
                messages=messages,
                max_tokens=request.max_tokens,
                temperature=request.temperature,
                stream=False,
                extra_body=extra_body or None,
            )
        except AIProviderCancelledError:
            raise
        except (APIError, httpx.HTTPError, ValueError) as exc:
            raise AIProviderError(f"Provider {self.provider_id!r} request failed: {exc}") from exc

        latency_ms = max(0.0, self._now_ms() - started_ms)
        if not completion.choices:
            raise AIProviderError(f"Provider {self.provider_id!r} returned zero choices")
        choice = completion.choices[0]
        content = str(choice.message.content or "")
        returned_model = str(completion.model or model)
        self._validate_response_model(model, returned_model)
        usage = completion.usage
        prompt_tokens = int(usage.prompt_tokens) if usage is not None and usage.prompt_tokens else 0
        completion_tokens = int(usage.completion_tokens) if usage is not None and usage.completion_tokens else 0
        return AICompletionResponse(
            content=content,
            model=returned_model,
            finish_reason=str(choice.finish_reason or "stop"),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=round(latency_ms, 2),
        )

    def _complete_streaming(
        self,
        *,
        sdk: openai.OpenAI,
        model: str,
        messages: Any,
        request: AICompletionRequest,
        extra_body: dict[str, Any],
        on_token: Callable[[str], None],
        is_cancelled: Callable[[], bool] | None,
        started_ms: float,
    ) -> AICompletionResponse:
        stream = sdk.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            stream=True,
            extra_body=extra_body or None,
        )
        chunks: list[str] = []
        finish_reason = "stop"
        returned_model = model
        prompt_tokens = 0
        completion_tokens = 0
        for event in stream:
            if is_cancelled is not None and is_cancelled():
                stream.close()
                raise AIProviderCancelledError("Streaming completion cancelled")
            if getattr(event, "model", None):
                returned_model = str(event.model)
            if getattr(event, "usage", None) is not None:
                usage = event.usage
                if usage is not None:
                    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
            if event.choices:
                delta = event.choices[0].delta
                text = getattr(delta, "content", None)
                if isinstance(text, str) and text:
                    chunks.append(text)
                    on_token(text)
                if event.choices[0].finish_reason:
                    finish_reason = str(event.choices[0].finish_reason)
        self._validate_response_model(model, returned_model)
        latency_ms = max(0.0, self._now_ms() - started_ms)
        return AICompletionResponse(
            content="".join(chunks),
            model=returned_model,
            finish_reason=finish_reason,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=round(latency_ms, 2),
        )

    def close(self) -> None:
        with self._client_lock:
            if not self._owns_client or self._closed:
                return
            self._closed = True
            resource = self._http_client if self._http_client is not None else self._transport
        if resource is not None:
            resource.close()


class LocalQwenProvider(OpenAICompatibleProvider):
    """Local loopback `llama-server` Qwen provider with `%llguidance` grammar & manifest enforcement."""

    def __init__(
        self,
        *,
        manifest: LocalModelManifest | None = None,
        manager: LlamaServerManager | None = None,
        provider_id: str = "local_qwen",
        api_key: str = "",
        timeout_s: float = 120.0,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: IClock | None = None,
    ) -> None:
        self._manifest = manifest
        self._manager = manager
        resolved = manifest or (manager.active_manifest() if manager is not None else None)
        base_url = resolved.base_url if resolved is not None else "http://127.0.0.1:18780/v1"
        model_id = resolved.identity if resolved is not None else "qwen4-ud-iq4xs-513d029c8c"
        cfg = ProviderConfig(
            provider_id=provider_id,
            base_url=base_url,
            default_model=model_id,
            api_key=api_key,
            timeout_s=timeout_s,
            supports_grammar=True,
            require_loopback=True,
            allow_insecure_local_http=True,
        )
        super().__init__(cfg, http_client=http_client, transport=transport, clock=clock)

    def active_local_manifest(self) -> LocalModelManifest | None:
        if self._manager is not None:
            live = self._manager.active_manifest()
            if live is not None:
                return live
        return self._manifest

    def _resolve_api_key(self) -> str:
        if self._manager is not None:
            mgr_key = self._manager.api_key()
            if mgr_key:
                return mgr_key
        return super()._resolve_api_key()

    def is_available(self) -> bool:
        if self._manager is not None:
            return self._manager.probe_health(self._manifest, timeout_s=1.0).ready
        return self._manifest is not None

    def _build_extra_body(self, request: AICompletionRequest) -> dict[str, Any]:
        extra_body = super()._build_extra_body(request)
        manifest = self.active_local_manifest()
        if manifest is not None:
            if manifest.disable_thinking and "chat_template_kwargs" not in extra_body:
                extra_body["chat_template_kwargs"] = {"enable_thinking": False}
            if manifest.reasoning_effort != "default" and "reasoning_effort" not in extra_body:
                extra_body["reasoning_effort"] = manifest.reasoning_effort
        return extra_body

    def _validate_response_model(self, expected_model: str, returned_model: str) -> None:
        if expected_model and returned_model and returned_model != expected_model:
            raise AIProviderError(
                f"Local loopback server returned unexpected model {returned_model!r} (expected {expected_model!r})"
            )


class DeepSeekProvider(OpenAICompatibleProvider):
    """DeepSeek cloud OpenAI-compatible provider (HTTPS enforced, structured JSON mode fallback)."""

    def __init__(
        self,
        *,
        provider_id: str = "deepseek",
        base_url: str = DEEPSEEK_DEFAULT_BASE_URL,
        default_model: str = DEEPSEEK_DEFAULT_MODEL,
        api_key: str = "",
        api_key_env: str = "DEEPSEEK_API_KEY",
        timeout_s: float = 60.0,
        http_client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        clock: IClock | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        cfg = ProviderConfig(
            provider_id=provider_id,
            base_url=base_url,
            default_model=default_model,
            api_key=api_key,
            api_key_env=api_key_env,
            timeout_s=timeout_s,
            supports_grammar=False,
            require_loopback=False,
            allow_insecure_local_http=False,
        )
        super().__init__(cfg, http_client=http_client, transport=transport, clock=clock, env=env)


# =============================================================================
# Isolated Registry & Pluggy Built-in Provider Registration
# =============================================================================


class InMemoryAIRegistry:
    """Isolated `IAIRegistry` implementation (zero global mutable state)."""

    def __init__(self) -> None:
        self._providers: dict[str, IAIProvider] = {}
        self._modes: dict[str, IAIModePlugin] = {}

    def register_provider(self, provider: IAIProvider) -> None:
        self._providers[provider.provider_id] = provider

    def register_mode(self, mode: IAIModePlugin) -> None:
        self._modes[mode.mode_id] = mode

    def get_provider(self, provider_id: str) -> IAIProvider | None:
        return self._providers.get(provider_id)

    def get_mode(self, mode_id: str) -> IAIModePlugin | None:
        return self._modes.get(mode_id)

    def list_providers(self) -> tuple[IAIProvider, ...]:
        return tuple(self._providers.values())

    def list_modes(self) -> tuple[IAIModePlugin, ...]:
        return tuple(self._modes.values())


class BuiltinAIProvidersPlugin:
    """Pluggy plugin exposing configured LLM providers via `wubaiji_register_ai_providers`."""

    def __init__(self, providers: Sequence[IAIProvider]) -> None:
        self._providers = tuple(providers)

    @hookimpl
    def wubaiji_register_ai_providers(self) -> tuple[IAIProvider, ...]:
        return self._providers


def register_builtin_ai_providers(
    plugin_manager: pluggy.PluginManager,
    *,
    providers: Sequence[IAIProvider] | None = None,
    registry: IAIRegistry | None = None,
    local_manager: LlamaServerManager | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[IAIProvider, ...]:
    """Register built-in AI providers into a `pluggy.PluginManager` and optional `IAIRegistry`."""
    chosen: tuple[IAIProvider, ...] = (
        tuple(providers)
        if providers is not None
        else (
            LocalQwenProvider(manager=local_manager),
            DeepSeekProvider(env=env),
            OpenAICompatibleProvider(
                ProviderConfig(
                    provider_id="openai_compatible",
                    base_url="https://api.openai.com/v1",
                    default_model="gpt-4o-mini",
                    api_key_env="OPENAI_API_KEY",
                    supports_grammar=False,
                    allow_insecure_local_http=False,
                ),
                env=env,
            ),
        )
    )
    plugin_manager.register(BuiltinAIProvidersPlugin(chosen), name="wubaiji_builtin_ai_providers")
    collected: list[IAIProvider] = []
    for batch in plugin_manager.hook.wubaiji_register_ai_providers():
        for provider in batch:
            collected.append(provider)
            if registry is not None:
                registry.register_provider(provider)
    return tuple(collected)


__all__ = [
    "DEEPSEEK_DEFAULT_BASE_URL",
    "DEEPSEEK_DEFAULT_MODEL",
    "AIProviderCancelledError",
    "AIProviderError",
    "BuiltinAIProvidersPlugin",
    "DeepSeekProvider",
    "InMemoryAIRegistry",
    "LocalQwenProvider",
    "OpenAICompatibleProvider",
    "ProviderConfig",
    "is_local_or_private_host",
    "is_loopback_host",
    "register_builtin_ai_providers",
    "validate_provider_base_url",
]
