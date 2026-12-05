"""
MCP Tools Agent Example
-----------------------
Agent with Model Context Protocol (MCP) tools.
Good for: External integrations, custom tool servers.

Requirements:
- Set MCP_SERVER_URL to a Streamable HTTP MCP endpoint.
- Set MCP_AUTH_TOKEN if the server requires a bearer token.
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv()

from core import build_agent
from core.policies import AgentSpec, CodeActPolicy, McpPolicy
from core.tools import mcp_tools_lifespan


async def main():
    spec = AgentSpec(
        model_id="z-ai/glm-5.2",
        codeact=CodeActPolicy(enabled=False),
        mcp=McpPolicy(
            enabled=True,
            transport="streamable-http",
            url=os.environ["MCP_SERVER_URL"],
            auth_token=os.environ.get("MCP_AUTH_TOKEN"),
        ),
    )

    agent = build_agent(spec)
    async with mcp_tools_lifespan(agent.tools or []):
        await agent.aprint_response(
            "What can you do with the tools on this MCP server?", stream=True
        )


if __name__ == "__main__":
    asyncio.run(main())
