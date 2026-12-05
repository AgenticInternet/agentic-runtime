"""
Agentic Runtime Policies
========================
Comprehensive policy definitions for configuring agents, teams, workflows,
knowledge bases, reasoning, and observability.
"""

from typing import Any, Dict, List, Literal, Optional, Type

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator

from .durability.policy import DurableExecutionPolicy

# =============================================================================
# Model Provider Policies
# =============================================================================

ModelProvider = Literal[
    "openrouter",
    "openai",
    "anthropic",
    "google",
    "ollama",
    "groq",
    "deepseek",
    "moonshot",
    "mistral",
    "xai",
]


class ModelProviderPolicy(BaseModel):
    """Policy for LLM model provider selection.

    Determines which Agno model adapter is used to construct the model
    instance. Each provider maps to an ``agno.models.<name>`` module.
    """

    provider: ModelProvider = "openrouter"
    api_key: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)
    base_url: Optional[str] = None

    # Provider-specific parameters forwarded to the model constructor.
    extra: Dict[str, Any] = Field(default_factory=dict)

    model_config = {"extra": "forbid"}


# =============================================================================
# Storage Policies
# =============================================================================


class StoragePolicy(BaseModel):
    """Policy for Agno session, memory, and run storage."""

    backend: Literal["sqlite", "postgres"] = "sqlite"
    db_file: str = Field(default="tmp/agents.db", min_length=1)
    db_url: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _check_postgres_url(self) -> "StoragePolicy":
        if self.backend == "postgres" and not self.db_url:
            raise ValueError("storage.db_url is required for PostgreSQL")
        if self.backend == "sqlite" and self.db_url is not None:
            raise ValueError("storage.db_url is only used with the postgres backend")
        return self


# =============================================================================
# Context & Memory Policies
# =============================================================================


class ContextPolicy(BaseModel):
    """Policy for managing conversation context and history."""

    enable_user_memories: bool = True
    enable_session_summaries: bool = True
    add_history_to_context: bool = True
    num_history_runs: int = Field(default=3, ge=0)
    enable_compaction: bool = True
    search_chat_history: bool = False
    agentic_memory: bool = False

    model_config = {"extra": "forbid"}


class LearningPolicy(BaseModel):
    """Opt in to Agno's persistent LearningMachine stores."""

    user_profile: Literal["off", "always", "agentic"] = "off"
    user_memory: Literal["off", "always", "agentic"] = "off"
    session_context: bool = False

    model_config = {"extra": "forbid"}


# =============================================================================
# Tool Policies
# =============================================================================


class ToolPolicy(BaseModel):
    """Policy for tool execution behavior."""

    timeout_seconds: float = Field(default=45.0, gt=0)
    max_retries: int = Field(default=2, ge=0)
    max_result_chars: int = Field(default=16_000, gt=0)
    error_strategy: Literal["structured", "raise"] = "structured"
    require_confirmation_for: List[str] = Field(
        default_factory=list, description="Names of runtime tools that require human confirmation"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# Code Execution (Daytona) Policies
# =============================================================================


class CodeActPolicy(BaseModel):
    """Policy for code execution in sandboxed environments."""

    enabled: bool = True
    sandbox: Literal["daytona", "docker", "local"] = "daytona"
    max_iterations: int = Field(default=6, ge=1)

    # Enhanced Daytona features
    enable_code_interpreter: bool = Field(
        default=True, description="Enable stateful code interpreter with context persistence"
    )
    extract_charts: bool = Field(
        default=True, description="Automatically extract matplotlib charts as artifacts"
    )
    auto_install_packages: bool = Field(
        default=True, description="Auto-install missing Python packages"
    )
    max_file_size_mb: int = Field(default=10, ge=1, le=100)
    sandbox_timeout_minutes: int = Field(
        default=5, ge=1, le=60, description="Auto-stop sandbox after inactivity"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# MCP (Model Context Protocol) Policies
# =============================================================================


class McpServerConfig(BaseModel):
    """Configuration for a single MCP server."""

    name: str = Field(..., min_length=1)
    transport: Literal["stdio", "sse", "streamable-http"] = "streamable-http"
    url: Optional[str] = None
    command: Optional[str] = None
    enabled: bool = True
    auth_token: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)
    include_tools: Optional[List[str]] = None

    model_config = {"extra": "forbid"}

    @field_validator("url", "command")
    @classmethod
    def _strip_connection_value(cls, value: Optional[str]) -> Optional[str]:
        return (value.strip() or None) if value is not None else None

    @model_validator(mode="after")
    def _check_transport(self) -> "McpServerConfig":
        if self.enabled:
            if self.transport == "stdio" and (not self.command or self.url or self.auth_token):
                raise ValueError("stdio MCP requires command, without url or auth_token")
            if self.transport != "stdio" and (not self.url or self.command):
                raise ValueError("HTTP MCP requires url, without command")
        return self


class McpPolicy(BaseModel):
    """Policy for MCP tool integration."""

    enabled: bool = False
    transport: Literal["stdio", "sse", "streamable-http"] = "streamable-http"
    url: Optional[str] = None
    command: Optional[str] = None
    auth_token: Optional[SecretStr] = Field(default=None, exclude=True, repr=False)
    include_tools: Optional[List[str]] = None

    # Multi-server support
    servers: List[McpServerConfig] = Field(default_factory=list)

    # Advanced features
    cache_tool_definitions: bool = Field(
        default=True, description="Cache tool definitions for faster subsequent calls"
    )
    tool_timeout_seconds: float = Field(default=30.0, gt=0)
    enable_elicitation: bool = Field(
        default=False, description="Enable interactive elicitation callbacks"
    )

    model_config = {"extra": "forbid"}

    @field_validator("url", "command")
    @classmethod
    def _strip_connection_value(cls, value: Optional[str]) -> Optional[str]:
        return (value.strip() or None) if value is not None else None

    @model_validator(mode="after")
    def _check_connection(self) -> "McpPolicy":
        if not self.enabled:
            return self
        if self.servers:
            if self.url or self.command or self.auth_token or self.include_tools is not None:
                raise ValueError("Configure either one MCP connection or a list of servers")
        elif self.transport == "stdio":
            if not self.command or self.url or self.auth_token:
                raise ValueError("stdio MCP requires command, without url or auth_token")
        elif not self.url or self.command:
            raise ValueError("HTTP MCP requires url, without command")
        return self


# =============================================================================
# Knowledge Base & RAG Policies
# =============================================================================


class KnowledgePolicy(BaseModel):
    """Policy for knowledge base and RAG (Retrieval-Augmented Generation)."""

    enabled: bool = False

    # Vector database configuration
    vector_db: Literal["lancedb", "pgvector", "chroma", "qdrant"] = Field(
        default="lancedb", description="Vector database backend"
    )
    vector_db_uri: str = Field(default="tmp/lancedb", description="URI/path for vector database")
    table_name: str = Field(default="knowledge", min_length=1)

    # Embedder configuration
    embedder: Literal["openai", "sentence-transformer", "voyage", "azure-openai"] = Field(
        default="openai", description="Embedding model provider"
    )
    embedder_model: Optional[str] = Field(
        default=None, description="Specific embedding model ID (uses provider default if None)"
    )

    # Search configuration
    search_type: Literal["vector", "keyword", "hybrid"] = Field(
        default="hybrid", description="Search strategy"
    )
    max_results: int = Field(default=5, ge=1, le=50)
    similarity_threshold: float = Field(
        default=0.7, ge=0.0, le=1.0, description="Minimum similarity score for results"
    )

    # Content sources (URLs, files to load)
    content_sources: List[str] = Field(
        default_factory=list, description="URLs or file paths to load into knowledge base"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# Reasoning Policies
# =============================================================================


class ReasoningPolicy(BaseModel):
    """Policy for reasoning and chain-of-thought capabilities."""

    enabled: bool = False

    # Reasoning mode
    mode: Literal["basic", "extended", "tools"] = Field(
        default="basic",
        description="basic: simple CoT, extended: deep thinking, tools: use ReasoningTools",
    )

    # Display options
    show_full_reasoning: bool = Field(
        default=False, description="Show complete reasoning chain in output"
    )
    stream_reasoning_steps: bool = Field(
        default=True, description="Stream reasoning steps as they occur"
    )

    # Model configuration
    reasoning_model: Optional[str] = Field(
        default=None, description="Native reasoning model; uses ReasoningTools if unset"
    )

    # Reasoning tools configuration
    add_instructions: bool = Field(
        default=True, description="Add reasoning instructions to ReasoningTools"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# Coding Policy
# =============================================================================


class CodingPolicy(BaseModel):
    """Policy for agentic coding capabilities."""

    enabled: bool = False

    # Workspace configuration
    workspace_root: str = Field(default=".", description="Root directory for file operations")

    # File operations
    allow_write: bool = Field(default=True, description="Allow file write/edit operations")
    max_file_size_kb: int = Field(
        default=512, ge=1, le=10240, description="Maximum file size to read (KB)"
    )
    max_search_results: int = Field(
        default=100, ge=1, le=1000, description="Maximum search results"
    )

    # File patterns
    include_patterns: List[str] = Field(
        default_factory=lambda: ["**/*"], description="Glob patterns for files to include"
    )
    exclude_patterns: List[str] = Field(
        default_factory=lambda: [
            "**/.git/**",
            "**/node_modules/**",
            "**/__pycache__/**",
            "**/.venv/**",
            "**/venv/**",
            "**/*.pyc",
            "**/dist/**",
            "**/build/**",
        ],
        description="Glob patterns for files to exclude",
    )

    # Git integration
    enable_git: bool = Field(default=True, description="Enable git tools")
    allow_git_write: bool = Field(default=False, description="Allow git add/commit operations")

    # Safety settings
    require_confirmation_for_destructive: bool = Field(
        default=False, description="Require human confirmation for file and Git writes"
    )
    backup_before_edit: bool = Field(
        default=False, description="Create backup before editing files"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# Skills Policies
# =============================================================================


class SkillsPolicy(BaseModel):
    """Policy for loading local Agno skills."""

    enabled: bool = False
    paths: List[str] = Field(
        default_factory=list,
        description="Skill directories or individual skill folders to load",
    )
    validate_on_load: bool = Field(
        default=True,
        description="Validate SKILL.md frontmatter and structure when loading",
    )

    model_config = {"extra": "forbid"}

    @field_validator("paths")
    @classmethod
    def _normalize_paths(cls, value: List[str]) -> List[str]:
        normalized_paths: List[str] = []
        for path in value:
            stripped_path = path.strip()
            if not stripped_path:
                raise ValueError("skills.paths entries must be non-empty")
            normalized_paths.append(stripped_path)
        return normalized_paths

    @model_validator(mode="after")
    def _require_paths_if_enabled(self) -> "SkillsPolicy":
        if self.enabled and not self.paths:
            raise ValueError("skills.paths must contain at least one path when skills are enabled")
        return self


# =============================================================================
# Structured Output Policies
# =============================================================================


class StructuredOutputPolicy(BaseModel):
    """Policy for structured output generation."""

    enabled: bool = False

    # Output schema (will be set programmatically with Pydantic model)
    # This is a placeholder - actual schema is passed via output_schema parameter
    use_json_mode: bool = Field(
        default=True, description="Force JSON mode for models that support it"
    )
    strict_validation: bool = Field(
        default=True, description="Strictly validate output against schema"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# Observability & Hooks Policies
# =============================================================================


class ObservabilityPolicy(BaseModel):
    """Policy for observability, logging, and hooks."""

    enabled: bool = True

    # Tool hooks
    enable_tool_hooks: bool = Field(
        default=True, description="Enable pre/post hooks for tool calls"
    )
    log_tool_calls: bool = Field(default=True, description="Log all tool invocations")
    log_tool_results: bool = Field(default=False, description="Log tool results (may be verbose)")

    # Event streaming
    enable_event_streaming: bool = Field(
        default=True, description="Enable RunEvent streaming for real-time monitoring"
    )
    stream_reasoning_events: bool = Field(
        default=True, description="Include reasoning events in stream"
    )

    # Metrics
    collect_metrics: bool = Field(
        default=False, description="Collect execution metrics (timing, token usage)"
    )
    metrics_export_format: Literal["json", "prometheus", "none"] = "none"

    # Debug mode
    debug_mode: bool = Field(default=False, description="Enable verbose debug output")

    model_config = {"extra": "forbid"}


# =============================================================================
# Team & Multi-Agent Policies
# =============================================================================


class AgentRole(BaseModel):
    """Definition of an agent role within a team."""

    name: str = Field(..., min_length=1)
    role: str = Field(..., min_length=1, description="Role description for the agent")
    model_id: Optional[str] = Field(
        default=None, description="Model ID (uses team default if None)"
    )
    instructions: List[str] = Field(default_factory=list)
    tools: List[str] = Field(
        default_factory=list, description="Tool names to enable for this agent"
    )

    model_config = {"extra": "forbid"}


class TeamPolicy(BaseModel):
    """Policy for multi-agent team configuration."""

    enabled: bool = False

    # Team composition
    members: List[AgentRole] = Field(default_factory=list, description="Agent roles in the team")

    # Coordination settings
    mode: Literal["coordinate", "route", "collaborate"] = Field(
        default="coordinate",
        description="coordinate: leader delegates, route: direct routing, collaborate: shared work",
    )
    share_member_interactions: bool = Field(
        default=True, description="Share interactions between team members"
    )
    show_members_responses: bool = Field(
        default=True, description="Show individual member responses"
    )

    # Team leader configuration
    leader_model_id: Optional[str] = Field(
        default=None, description="Model for team leader (uses default if None)"
    )
    leader_instructions: List[str] = Field(
        default_factory=list, description="Instructions for team leader"
    )

    # Advanced features
    get_member_information_tool: bool = Field(
        default=True, description="Add tool for leader to query member capabilities"
    )
    add_member_tools_to_context: bool = Field(
        default=True, description="Include member tool definitions in context"
    )

    model_config = {"extra": "forbid"}


# =============================================================================
# Workflow Policies
# =============================================================================


class WorkflowStep(BaseModel):
    """Definition of a workflow step."""

    name: str = Field(..., min_length=1)
    description: Optional[str] = None

    # Executor (one of these must be set)
    agent_name: Optional[str] = Field(
        default=None, description="Name of agent to execute this step"
    )
    team_name: Optional[str] = Field(default=None, description="Name of team to execute this step")
    function_name: Optional[str] = Field(
        default=None, description="Name of function to execute this step"
    )

    # Step configuration
    depends_on: List[str] = Field(
        default_factory=list, description="Names of steps this step depends on"
    )
    retry_on_failure: bool = Field(default=True)
    max_retries: int = Field(default=2, ge=0)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _validate_executor(self) -> "WorkflowStep":
        if sum(bool(name) for name in (self.agent_name, self.team_name, self.function_name)) != 1:
            raise ValueError("each workflow step requires exactly one executor")
        return self


class WorkflowPolicy(BaseModel):
    """Policy for workflow orchestration."""

    enabled: bool = False

    # Workflow definition
    name: str = Field(default="default_workflow", min_length=1)
    description: Optional[str] = None
    steps: List[WorkflowStep] = Field(default_factory=list)

    # Execution settings
    parallel_execution: bool = Field(
        default=False, description="Execute independent steps in parallel"
    )
    stop_on_failure: bool = Field(default=True, description="Stop workflow on step failure")

    model_config = {"extra": "forbid"}


# =============================================================================
# System Prompt Policies
# =============================================================================


class SystemPromptPolicy(BaseModel):
    """Policy for system prompt configuration."""

    # Base template
    template: Literal["default", "codeact", "research", "assistant", "custom"] = Field(
        default="default", description="Base prompt template to use"
    )
    custom_template: Optional[str] = Field(
        default=None, description="Custom template (required if template='custom')"
    )

    # Dynamic sections
    add_datetime: bool = Field(default=True, description="Add current datetime to context")
    add_tool_descriptions: bool = Field(default=True, description="Add tool descriptions to prompt")
    add_knowledge_context: bool = Field(
        default=True, description="Add retrieved knowledge to prompt"
    )

    # Persona
    persona: Optional[str] = Field(default=None, description="Agent persona/role description")
    tone: Literal["professional", "friendly", "technical", "concise"] = Field(
        default="professional", description="Response tone"
    )

    model_config = {"extra": "forbid"}

    @field_validator("custom_template")
    @classmethod
    def _require_custom_template(cls, value, info):
        if info.data.get("template") == "custom" and not value:
            raise ValueError("custom_template is required when template='custom'")
        return value


# =============================================================================
# Main Agent Specification
# =============================================================================


class AgentSpec(BaseModel):
    """
    Complete specification for an agentic runtime instance.

    This is the main configuration object that combines all policies
    to define agent behavior, capabilities, and integrations.
    """

    # Version and identification
    version: str = "0.2.0"
    name: str = Field(default="agent", min_length=1)
    description: Optional[str] = None

    # Model configuration
    model_id: str = Field(default="google/gemini-3.6-flash", min_length=1)
    model_provider: ModelProviderPolicy = Field(default_factory=ModelProviderPolicy)

    # Session management
    user_id: str = Field(default="user", min_length=1)
    session_id: Optional[str] = None

    # Storage
    storage: StoragePolicy = Field(default_factory=StoragePolicy)

    # Core policies
    context: ContextPolicy = Field(default_factory=ContextPolicy)
    learning: LearningPolicy = Field(default_factory=LearningPolicy)
    tools: ToolPolicy = Field(default_factory=ToolPolicy)
    system_prompt: SystemPromptPolicy = Field(default_factory=SystemPromptPolicy)

    # Capability policies
    codeact: CodeActPolicy = Field(default_factory=CodeActPolicy)
    mcp: McpPolicy = Field(default_factory=McpPolicy)
    knowledge: KnowledgePolicy = Field(default_factory=KnowledgePolicy)
    reasoning: ReasoningPolicy = Field(default_factory=ReasoningPolicy)
    skills: SkillsPolicy = Field(default_factory=SkillsPolicy)
    structured_output: StructuredOutputPolicy = Field(default_factory=StructuredOutputPolicy)
    coding: CodingPolicy = Field(default_factory=CodingPolicy)

    # Multi-agent policies
    team: TeamPolicy = Field(default_factory=TeamPolicy)
    workflow: WorkflowPolicy = Field(default_factory=WorkflowPolicy)

    # Observability
    observability: ObservabilityPolicy = Field(default_factory=ObservabilityPolicy)

    # Durability
    durability: DurableExecutionPolicy = Field(default_factory=DurableExecutionPolicy)

    # Structured output schema (set programmatically)
    # This allows passing a Pydantic model class for structured outputs
    _output_schema: Optional[Type[BaseModel]] = None

    model_config = {"extra": "forbid"}

    @field_validator("version")
    @classmethod
    def _version_non_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("version must be non-empty")
        return value

    def with_output_schema(self, schema: Type[BaseModel]) -> "AgentSpec":
        """Set the output schema for structured outputs."""
        self._output_schema = schema
        self.structured_output.enabled = True
        return self

    @property
    def output_schema(self) -> Optional[Type[BaseModel]]:
        """Get the output schema if set."""
        return self._output_schema


# =============================================================================
# Convenience Presets
# =============================================================================


def create_basic_spec(model_id: str = "google/gemini-3.6-flash") -> AgentSpec:
    """Create a basic agent spec with minimal configuration."""
    return AgentSpec(
        model_id=model_id,
        codeact=CodeActPolicy(enabled=False),
        mcp=McpPolicy(enabled=False),
    )


def create_codeact_spec(
    model_id: str = "google/gemini-3.6-flash",
    max_iterations: int = 6,
) -> AgentSpec:
    """Create an agent spec optimized for code execution."""
    return AgentSpec(
        model_id=model_id,
        codeact=CodeActPolicy(
            enabled=True,
            max_iterations=max_iterations,
            enable_code_interpreter=True,
            extract_charts=True,
        ),
        system_prompt=SystemPromptPolicy(template="codeact"),
    )


def create_research_spec(
    model_id: str = "z-ai/glm-5.2",
    knowledge_sources: Optional[List[str]] = None,
) -> AgentSpec:
    """Create an agent spec optimized for research tasks."""
    return AgentSpec(
        model_id=model_id,
        knowledge=KnowledgePolicy(
            enabled=True,
            search_type="hybrid",
            content_sources=knowledge_sources or [],
        ),
        reasoning=ReasoningPolicy(enabled=True, mode="extended"),
        system_prompt=SystemPromptPolicy(template="research"),
    )


def create_team_spec(
    members: List[AgentRole],
    leader_model_id: Optional[str] = None,
) -> AgentSpec:
    """Create an agent spec for multi-agent team."""
    return AgentSpec(
        team=TeamPolicy(
            enabled=True,
            members=members,
            leader_model_id=leader_model_id,
            mode="coordinate",
        ),
    )


def create_coding_spec(
    model_id: str = "anthropic/claude-sonnet-5",
    workspace_root: str = ".",
    enable_codeact: bool = True,
    allow_write: bool = True,
    allow_git_write: bool = False,
    max_iterations: int = 10,
) -> AgentSpec:
    """
    Create an agent spec optimized for agentic coding tasks.

    Args:
        model_id: Model to use (default: Claude Sonnet for coding)
        workspace_root: Root directory for file operations
        enable_codeact: Enable Daytona sandbox for code execution
        allow_write: Allow file write operations
        allow_git_write: Allow git add/commit operations
        max_iterations: Max iterations for code execution

    Returns:
        AgentSpec configured for coding tasks
    """
    return AgentSpec(
        name="coding_agent",
        model_id=model_id,
        codeact=CodeActPolicy(
            enabled=enable_codeact,
            max_iterations=max_iterations,
            enable_code_interpreter=True,
        ),
        coding=CodingPolicy(
            enabled=True,
            workspace_root=workspace_root,
            allow_write=allow_write,
            enable_git=True,
            allow_git_write=allow_git_write,
        ),
        reasoning=ReasoningPolicy(
            enabled=True,
            mode="extended",
        ),
        system_prompt=SystemPromptPolicy(template="codeact"),
        mcp=McpPolicy(enabled=False),
    )


def create_durable_coding_spec(
    model_id: str = "anthropic/claude-sonnet-5",
    workspace_root: str = ".",
    journal_db_file: Optional[str] = None,
    allow_write: bool = True,
    allow_git_write: bool = False,
) -> AgentSpec:
    """
    Create an agent spec for durable coding with checkpoint and resume.

    Combines the coding preset with durable execution enabled.

    Args:
        model_id: Model to use (default: Claude Sonnet for coding)
        workspace_root: Root directory for file operations
        journal_db_file: Path to journal DB (None = share agent's db)
        allow_write: Allow file write operations
        allow_git_write: Allow git add/commit operations

    Returns:
        AgentSpec configured for durable coding tasks
    """
    return AgentSpec(
        name="durable_coding_agent",
        model_id=model_id,
        codeact=CodeActPolicy(enabled=False),
        coding=CodingPolicy(
            enabled=True,
            workspace_root=workspace_root,
            allow_write=allow_write,
            enable_git=True,
            allow_git_write=allow_git_write,
        ),
        reasoning=ReasoningPolicy(enabled=True, mode="extended"),
        system_prompt=SystemPromptPolicy(template="codeact"),
        mcp=McpPolicy(enabled=False),
        durability=DurableExecutionPolicy(
            enabled=True,
            journal_db_file=journal_db_file,
        ),
    )
