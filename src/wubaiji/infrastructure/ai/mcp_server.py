"""Unified in-process / on-demand MCP server (`mcp` v2 `MCPServer`, formerly FastMCP).

Eliminates the 55 MB second frozen Python executable (`WubaijiFastMcp.exe`) and all
`src.ui` / `PyQt6` internal pokes by running directly inside the shared Python runtime
and delegating strictly through L1 service protocols:
  - `IProjectSession`
  - `IPlaybackService`
  - `ILiveMixerService`
  - `IUndoService`
  - `IRender3DHost`
  - optional `IEffectRegistry`, `IWorkspaceRegistry`, `IAudioEngine`, `IEventBus`

Exposes ALL 55 live typed automation tools + resource `qascade://application` matching
`golden_baselines/feature_ui_parity_manifest.json` 100% by exact name & annotations.
Zero Qt imports, zero `http.client`/`urllib`, zero global singletons.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterable, Mapping
from threading import Lock
from typing import TYPE_CHECKING, Any, Literal

from wubaiji.domain.ai import McpToolInvocation

from ._mcp_dispatcher import _McpDispatcher
from ._mcp_types import (
    EXPECTED_MCP_TOOL_NAMES,
    IMcpUiAdapter,
    McpRuntimeServices,
)
from ._mcp_types import (
    DirectionLiteral as DirectionLiteral,
)
from ._mcp_types import (
    HoldModeLiteral as HoldModeLiteral,
)
from ._mcp_types import (
    NavigationPage as NavigationPage,
)
from ._mcp_types import (
    PresetAction as PresetAction,
)
from ._mcp_types import (
    PresetFamily as PresetFamily,
)
from ._mcp_types import (
    SpatialSection as SpatialSection,
)
from ._mcp_types import (
    TimelineAction as TimelineAction,
)
from .grammars import GrammarValidationError

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def create_mcp_server(
    services: McpRuntimeServices,
    *,
    name: str = "wubaiji-ultra",
    version: str = "3.0.0",
) -> tuple[MCPServer, _McpDispatcher]:
    """Instantiate an in-process `MCPServer` registering all 55 typed tools + `qascade://application`."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    from ._mcp_tools_read import register_read_tools
    from ._mcp_tools_write import register_write_tools

    server = MCPServer(name=name, version=version)
    dispatcher = _McpDispatcher(services)
    read_hint = ToolAnnotations(read_only_hint=True, destructive_hint=False)
    write_hint = ToolAnnotations(read_only_hint=False, destructive_hint=False)
    destructive_hint = ToolAnnotations(read_only_hint=False, destructive_hint=True)
    register_read_tools(server, dispatcher, services, read_hint)
    register_write_tools(server, dispatcher, services, read_hint, write_hint, destructive_hint)
    return server, dispatcher


class WubaijiMcpRuntime:
    """In-process / on-demand MCP runtime hosting all 55 typed tools in the shared Python process."""

    def __init__(self, services: McpRuntimeServices, *, name: str = "wubaiji-ultra", version: str = "3.0.0") -> None:
        self._services = services
        self._name = name
        self._version = version
        self._init_lock = Lock()
        self._server: MCPServer | None = None

    @property
    def server(self) -> MCPServer:
        # The desktop wires tool names at startup. Build their typed schemas only on first use.
        with self._init_lock:
            if self._server is None:
                self._server, _ = create_mcp_server(self._services, name=self._name, version=self._version)
            return self._server

    async def list_tool_names_async(self) -> tuple[str, ...]:
        tools = await self.server.list_tools()
        return tuple(tool.name for tool in tools)

    def list_tool_names(self) -> tuple[str, ...]:
        return asyncio.run(self.list_tool_names_async())

    async def call_tool_async(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Invoke a registered MCP tool in-process via `MCPServer.call_tool` and decode JSON output."""
        from mcp.server.mcpserver.exceptions import ToolError

        try:
            res = await self.server.call_tool(tool_name, dict(arguments or {}))
        except ToolError as exc:
            detail = str(exc.__cause__ or exc)
            raise RuntimeError(f"MCP tool {tool_name!r} failed: {detail}") from exc
        if getattr(res, "is_error", False):
            err_txt = "".join(getattr(c, "text", "") for c in getattr(res, "content", ()))
            raise RuntimeError(err_txt or f"MCP tool {tool_name!r} failed")
        content = getattr(res, "content", ())
        if content:
            text = getattr(content[0], "text", "")
            if text:
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        return parsed
                except ValueError:
                    return {"text": text}
        return {}

    def call_tool(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return asyncio.run(self.call_tool_async(tool_name, arguments))

    async def read_resource_async(self, uri: str = "qascade://application") -> dict[str, Any]:
        items = await self.server.read_resource(uri)
        if not isinstance(items, Iterable):
            return {}
        first = next(iter(items), None)
        if first is None:
            return {}
        raw = getattr(first, "content", "")
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw) if isinstance(raw, str) and raw else {}

    def read_resource(self, uri: str = "qascade://application") -> dict[str, Any]:
        return asyncio.run(self.read_resource_async(uri))

    def as_harness_executor(self) -> Callable[[McpToolInvocation], Mapping[str, Any]]:
        """Return a synchronous executor callback suitable for `AgentHarness(tool_executor=...)`."""

        def _execute(invocation: McpToolInvocation) -> Mapping[str, Any]:
            return self.call_tool(invocation.tool_name, invocation.arguments)

        return _execute

    def streamable_http_app(self) -> Any:
        """Return ASGI app for on-demand loopback HTTP serving via `uvicorn` (zero 2nd EXE)."""
        return self.server.streamable_http_app()


def run_mcp_server(
    ctx: Any,
    *,
    transport: Literal["stdio", "streamable-http"] = "stdio",
    host: str = "127.0.0.1",
    port: int = 8765,
    check_boot: bool = False,
) -> int:
    """Launch or probe the unified in-process FastMCP server from an `ApplicationContext`."""
    runtime = getattr(ctx, "mcp_runtime", None)
    if not isinstance(runtime, WubaijiMcpRuntime):
        services = McpRuntimeServices(
            session=ctx.session,
            playback=ctx.playback,
            mixer=ctx.mixer,
            undo=ctx.undo,
            render3d=ctx.render3d,
            effects=getattr(ctx, "effects", None),
            workspaces=getattr(ctx, "workspaces", None),
            audio=getattr(ctx, "audio", None),
            event_bus=getattr(ctx, "events", None),
        )
        runtime = WubaijiMcpRuntime(services)

    if check_boot:
        tool_names = runtime.list_tool_names()
        if len(tool_names) != len(EXPECTED_MCP_TOOL_NAMES):
            raise RuntimeError(
                f"FastMCP check-boot expected {len(EXPECTED_MCP_TOOL_NAMES)} tools, got {len(tool_names)}"
            )
        app_state = runtime.read_resource("qascade://application")
        if not isinstance(app_state, dict) or app_state.get("tool_count") != len(EXPECTED_MCP_TOOL_NAMES):
            raise RuntimeError("FastMCP check-boot failed to read qascade://application resource")
        return 0

    if transport == "streamable-http":
        import uvicorn

        uvicorn.run(runtime.streamable_http_app(), host=host, port=port, log_level="info")
        return 0

    runtime.server.run(transport="stdio")
    return 0


__all__ = [
    "EXPECTED_MCP_TOOL_NAMES",
    "GrammarValidationError",
    "IMcpUiAdapter",
    "McpRuntimeServices",
    "WubaijiMcpRuntime",
    "create_mcp_server",
    "run_mcp_server",
]
