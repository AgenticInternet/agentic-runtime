# Examples

Progressive examples from basic to advanced usage of the Agentic Runtime.

## Prerequisites

```bash
# Install dependencies
uv sync

# Set up environment variables
cp .env.example .env
# Edit .env with your API keys
```

## Models

| Tier | Model ID | Use Case |
|------|----------|----------|
| Default | `google/gemini-3.6-flash` | Fast, basic tasks |
| Useful | `z-ai/glm-5.2` | Data analysis, research |
| Advanced | `x-ai/grok-4.5` | Complex workflows, teams |
| Coding | `anthropic/claude-sonnet-5` | Agentic coding |
| Alt | `minimax/minimax-m3` | Code execution, conversations |

## Examples

| # | File | Features | Description |
|---|------|----------|-------------|
| 01 | `01_basic_agent.py` | Basic | Simple Q&A, no sandbox |
| 02 | `02_code_execution_agent.py` | CodeAct | Run Python code in Daytona |
| 03 | `03_data_analysis_agent.py` | CodeAct | Data analysis & charts |
| 04 | `04_mcp_agent.py` | MCP | External MCP tools |
| 05 | `05_full_featured_agent.py` | All | Complex workflows |
| 06 | `06_conversational_session.py` | Session | Interactive chat |
| 07 | `07_structured_output.py` | Structured | Validated Pydantic responses |
| 08 | `08_multi_agent_team.py` | Teams | Multi-agent coordination |
| 09 | `09_agentic_coding_agent.py` | Coding | Agentic coding in Daytona |
| 10 | `10_xlsx_skill_agent.py` | Skills | Validate a workbook with the xlsx skill |
| 12 | [`12_compaction_and_approval.py`](12_compaction_and_approval.py) | Compaction, approval | Compact a live conversation and review a proposed file write |

## Running Examples

```bash
# From project root
uv run python examples/01_basic_agent.py
uv run python examples/02_code_execution_agent.py
uv run python examples/07_structured_output.py
uv run python examples/08_multi_agent_team.py
uv run python examples/10_xlsx_skill_agent.py --prepare-only
uv run python examples/10_xlsx_skill_agent.py
# etc.
```

Set `XLSX_SKILL_PATH` or pass `--skill-path` if your xlsx skill is not installed at `~/.agents/skills/xlsx`. For LibreOffice, the example checks `soffice` on `PATH`, `SOFFICE_BIN`, or `--soffice-path`.

### Live compaction and approval

Set `OPENROUTER_API_KEY` in the environment or in `.env`, then run from the project root:

```bash
uv run python examples/12_compaction_and_approval.py
uv run python examples/12_compaction_and_approval.py --team
```

The example seeds a synthetic release conversation and asks the live model to compact it without forcing a context overflow. In agent mode, it reloads the paused run from SQLite, shows the proposed file write, and waits for your decision. Enter `y` to approve; Enter alone declines. `--team` shows how the team leader answers from compacted history instead. Use `--model` to select a different OpenRouter model that supports tool calls. The demo deletes its temporary workspace on exit and does not require Daytona.

## New Features (v0.2.0)

### Structured Output
```python
from pydantic import BaseModel
from core import build_agent, AgentSpec

class MySchema(BaseModel):
    name: str
    value: int

spec = AgentSpec().with_output_schema(MySchema)
agent = build_agent(spec)
response = agent.run("Extract data...")
# response.content is now a validated MySchema instance
```

### Multi-Agent Teams
```python
from core import build_team, AgentSpec, AgentRole, TeamPolicy

members = [
    AgentRole(name="researcher", role="Research topics"),
    AgentRole(name="writer", role="Write content"),
]

spec = AgentSpec(
    team=TeamPolicy(enabled=True, members=members)
)
team = build_team(spec)
team.print_response("Research and write about AI...")
```

### Reasoning
```python
from core import build_agent, AgentSpec, ReasoningPolicy

spec = AgentSpec(
    reasoning=ReasoningPolicy(enabled=True, mode="extended")
)
agent = build_agent(spec)
# Agent now uses chain-of-thought reasoning
```

### Knowledge Base (RAG)
```python
from core import build_agent, AgentSpec, KnowledgePolicy

spec = AgentSpec(
    knowledge=KnowledgePolicy(
        enabled=True,
        vector_db="lancedb",
        content_sources=["https://docs.example.com"],
    )
)
agent = build_agent(spec)
# Agent can now search the knowledge base
```

## Sandbox Lifecycle

- Sandbox auto-stops after **5 minutes** of inactivity
- Sandbox persists across calls within a session
- No manual cleanup needed

## Policy Reference

See `core/policies.py` for all available configuration options:

- `ContextPolicy` - Memory and history settings
- `ToolPolicy` - Tool execution behavior
- `CodeActPolicy` - Daytona sandbox settings
- `McpPolicy` - MCP integration
- `KnowledgePolicy` - RAG/vector database
- `ReasoningPolicy` - Chain-of-thought
- `StructuredOutputPolicy` - Pydantic schemas
- `TeamPolicy` - Multi-agent teams
- `WorkflowPolicy` - Workflow orchestration
- `ObservabilityPolicy` - Logging and metrics
- `SystemPromptPolicy` - Prompt templates
