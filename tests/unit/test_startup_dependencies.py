"""Cold-start contracts for the desktop's offline composition root."""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from wubaiji.application.context import ApplicationContext, create_application_context
from wubaiji.infrastructure.ai import mcp_server
from wubaiji.infrastructure.ai.providers import AIProviderError, OpenAICompatibleProvider, ProviderConfig
from wubaiji.ports.fakes import FakeAudioEngine, FakeDmxTransport, FakeRender3DHost, FakeSettingsStore
from wubaiji.ports.registries import AICompletionRequest

pytestmark = pytest.mark.unit


def _offline_context(path: Path) -> ApplicationContext:
    return create_application_context(
        use_native_adapters=False,
        settings_store=FakeSettingsStore(),
        autosave_dir=path,
        render_host=FakeRender3DHost(),
        audio_engine=FakeAudioEngine(),
        dmx_transport=FakeDmxTransport(),
    )


def test_cold_registration_does_not_load_sdk_or_scientific_backends(tmp_path: Path) -> None:
    # pytest discovery can preload these packages. Use a clean interpreter without a wall-clock threshold.
    script = Path(__file__).resolve()
    subprocess.run(
        [sys.executable, "-B", str(script), str(tmp_path)],
        env={**os.environ, "PYTHONPATH": str(script.parents[2] / "src"), "NO_PROXY": "::/0"},
        check=True,
        timeout=45,
    )


def test_mcp_server_is_shared_on_concurrent_first_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = Mock(wraps=mcp_server.create_mcp_server)
    monkeypatch.setattr(mcp_server, "create_mcp_server", factory)
    ctx = _offline_context(tmp_path)
    try:
        factory.assert_not_called()
        runtime = ctx.mcp_runtime
        with ThreadPoolExecutor(max_workers=4) as pool:
            servers = list(pool.map(lambda _: runtime.server, range(8)))
        assert all(server is servers[0] for server in servers)
        factory.assert_called_once()
        assert set(runtime.list_tool_names()) == set(mcp_server.EXPECTED_MCP_TOOL_NAMES)
        assert mcp_server.run_mcp_server(ctx, check_boot=True) == 0
    finally:
        ctx.close()


def test_unavailable_proxy_only_affects_requested_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    client = Mock(side_effect=httpx.InvalidURL("Invalid proxy port"))
    monkeypatch.setattr(httpx.Client, "__init__", client)
    provider = OpenAICompatibleProvider(ProviderConfig("test", "https://example.invalid/v1", "test-model"))
    client.assert_not_called()
    with pytest.raises(AIProviderError, match="proxy"):
        provider.complete(AICompletionRequest(messages=()))
    assert client.call_args.kwargs["trust_env"] is True
    provider.close()
    with pytest.raises(AIProviderError, match="closed"):
        provider.complete(AICompletionRequest(messages=()))
    client.assert_called_once()


def test_unused_provider_closes_owned_transport_only_once() -> None:
    transport = Mock(spec=httpx.BaseTransport)
    provider = OpenAICompatibleProvider(
        ProviderConfig("test", "https://example.invalid/v1", "test"), transport=transport
    )
    provider.close()
    provider.close()
    transport.close.assert_called_once()


def test_provider_leaves_supplied_http_client_open() -> None:
    client = Mock(spec=httpx.Client)
    provider = OpenAICompatibleProvider(
        ProviderConfig("test", "https://example.invalid/v1", "test"), http_client=client
    )
    provider.close()
    client.close.assert_not_called()


def test_first_offline_music_analysis_loads_dsp_without_a_device() -> None:
    import numpy as np

    from wubaiji.infrastructure.audio.mir_analyzer import analyze_pcm

    rate = 22050
    pcm = np.zeros(12 * rate, dtype=np.float32)
    pcm[:: rate // 2] = 1.0
    analysis = analyze_pcm(pcm, rate, use_neural=False)
    assert analysis.duration == pytest.approx(12)
    assert analysis.bpm == pytest.approx(120, abs=5)
    assert len(analysis.beat_times) >= 18


if __name__ == "__main__":
    context = _offline_context(Path(sys.argv[1]))
    try:
        assert context.mcp_runtime is not None
        assert context.mir_analyzer is not None
        assert context.ai_registry.get_provider("openai_compatible") is not None
        assert context.codecs.list_all()
        loaded = {"scipy", "openai", "mcp", "jsonschema"}.intersection(sys.modules)
        assert not loaded, loaded
    finally:
        context.close()
