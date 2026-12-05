"""
MCP (Model Context Protocol) Tools
==================================
Enhanced MCP integration with multi-server support.
"""

from collections.abc import AsyncIterator, Iterable
from contextlib import AsyncExitStack, asynccontextmanager

from agno.tools.mcp import MCPTools

from ..policies import AgentSpec, McpServerConfig


def build_mcp_tools(spec: AgentSpec) -> list[MCPTools]:
    """Build unconnected MCP toolkits for the configured servers."""
    policy = spec.mcp
    if not policy.enabled:
        return []

    tools = []
    for server in policy.servers or [policy]:
        if not server.enabled:
            continue

        headers = None
        if server.transport != "stdio" and server.auth_token is not None:
            headers = {"Authorization": f"Bearer {server.auth_token.get_secret_value()}"}

        tools.append(
            MCPTools(
                name=server.name if isinstance(server, McpServerConfig) else None,
                transport=server.transport,
                command=server.command if server.transport == "stdio" else None,
                url=server.url if server.transport != "stdio" else None,
                headers=headers,
                timeout_seconds=policy.tool_timeout_seconds,
                include_tools=server.include_tools,
                refresh_connection=not policy.cache_tool_definitions,
                requires_confirmation_tools=spec.tools.require_confirmation_for.copy(),
            )
        )
    return tools


@asynccontextmanager
async def mcp_tools_lifespan(tools: Iterable[object]) -> AsyncIterator[None]:
    """Manage MCP connections in a standalone async scope, e.g. around an agent run.

    Non-MCP and already-connected tools are left alone. If a connection fails,
    close any toolkits opened by this scope before raising.
    """
    async with AsyncExitStack() as stack:
        for tool in tools:
            if not isinstance(tool, MCPTools) or tool.initialized:
                continue
            if not await tool.connect():
                raise RuntimeError(f"Failed to connect MCP toolkit {tool.recorded_name!r}")
            stack.push_async_callback(tool.close)
        yield
