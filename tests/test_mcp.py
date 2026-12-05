import shlex
import sys

import pytest
from agno.models.openai import OpenAIChat
from agno.models.response import ModelResponse
from agno.run.base import RunStatus

from core import build_agent
from core.policies import (
    AgentSpec,
    CodeActPolicy,
    ContextPolicy,
    McpPolicy,
    McpServerConfig,
    ModelProviderPolicy,
    StoragePolicy,
    ToolPolicy,
)
from core.tools import build_mcp_tools, mcp_tools_lifespan


def test_mcp_builder_configures_enabled_servers():
    spec = AgentSpec(
        mcp=McpPolicy(
            enabled=True,
            cache_tool_definitions=False,
            tool_timeout_seconds=12.5,
            servers=[
                McpServerConfig(
                    name="search",
                    url="http://127.0.0.1:1/mcp",
                    auth_token="test-token",
                    include_tools=["search"],
                ),
                McpServerConfig(name="disabled", enabled=False),
                McpServerConfig(name="legacy", transport="sse", url="http://127.0.0.1:1/sse"),
            ],
        )
    )

    search, legacy = build_mcp_tools(spec)
    assert (search.name, search.transport, search.url) == (
        "search",
        "streamable-http",
        "http://127.0.0.1:1/mcp",
    )
    assert search._merge_http_headers() == {"Authorization": "Bearer test-token"}
    assert search.include_tools == ["search"]
    assert (legacy.name, legacy.transport) == ("legacy", "sse")
    assert legacy._merge_http_headers() == {}
    assert all(
        tool.timeout_seconds == 12.5 and tool.refresh_connection for tool in (search, legacy)
    )
    assert not any(tool.initialized for tool in (search, legacy))
    assert build_mcp_tools(AgentSpec()) == []


@pytest.fixture
def stdio_command(tmp_path):
    script = tmp_path / " MCP server.py"
    script.write_text(
        """\
from mcp.server.mcpserver import MCPServer

server = MCPServer("local-test")

@server.tool()
def echo(text: str) -> str:
    return text

@server.tool()
def excluded() -> str:
    return "not allowed"

server.run(transport="stdio")
""",
        encoding="utf-8",
    )
    return shlex.join([sys.executable, str(script)])


@pytest.mark.parametrize("body_fails", [False, True])
async def test_stdio_discovers_and_calls_tools_then_closes(stdio_command, body_fails):
    spec = AgentSpec(
        mcp=McpPolicy(
            enabled=True,
            transport="stdio",
            command=stdio_command,
            include_tools=["echo"],
        )
    )
    (tool,) = build_mcp_tools(spec)
    assert not tool.refresh_connection

    async def call_tool():
        async with mcp_tools_lifespan([object(), tool]):
            assert list(tool.functions) == ["echo"]
            result = await tool.functions["echo"].entrypoint(text="hello from stdio")
            assert result.content == "hello from stdio"
            if body_fails:
                raise ValueError("body failed")

    if body_fails:
        with pytest.raises(ValueError, match="body failed"):
            await call_tool()
    else:
        await call_tool()
    assert not tool.initialized and tool.session is None


async def test_discovered_mcp_tool_waits_for_confirmation(stdio_command, tmp_path, monkeypatch):
    async def ainvoke(self, messages, assistant_message, **kwargs):
        if messages[-1].role == "tool":
            return ModelResponse(role="assistant", content=messages[-1].get_content_string())
        return ModelResponse(role="assistant", tool_calls=[{
            "id": "mcp_echo",
            "type": "function",
            "function": {"name": "echo", "arguments": '{"text":"confirmed echo"}'},
        }])

    monkeypatch.setattr(OpenAIChat, "ainvoke", ainvoke)
    agent = build_agent(AgentSpec(
        model_provider=ModelProviderPolicy(provider="openai"),
        storage=StoragePolicy(db_file=str(tmp_path / "mcp.db")),
        codeact=CodeActPolicy(enabled=False),
        context=ContextPolicy(enable_user_memories=False, enable_session_summaries=False),
        tools=ToolPolicy(require_confirmation_for=["echo"]),
        mcp=McpPolicy(enabled=True, transport="stdio", command=stdio_command, include_tools=["echo"]),
    ))
    async with mcp_tools_lifespan(agent.tools):
        paused = await agent.arun("Call the echo tool")
        assert paused.is_paused
        (requirement,) = paused.requirements
        assert requirement.needs_confirmation
        assert requirement.tool_execution.result is None
        requirement.confirm()
        result = await agent.acontinue_run(
            run_id=paused.run_id, session_id=paused.session_id, requirements=[requirement]
        )
    assert result.status == RunStatus.completed
    assert "confirmed echo" in result.content


async def test_mcp_lifespan_cleans_up_when_later_discovery_fails(stdio_command):
    spec = AgentSpec(
        mcp=McpPolicy(
            enabled=True,
            servers=[
                McpServerConfig(name="first", transport="stdio", command=stdio_command),
                McpServerConfig(
                    name="second",
                    transport="stdio",
                    command=stdio_command,
                    include_tools=["missing"],
                ),
            ],
        )
    )
    tools = build_mcp_tools(spec)
    with pytest.raises(RuntimeError, match="Failed to connect MCP toolkit 'second'"):
        async with mcp_tools_lifespan(tools):
            pytest.fail("The context body must not run after a connection failure")
    assert all(not tool.initialized and tool.session is None for tool in tools)
