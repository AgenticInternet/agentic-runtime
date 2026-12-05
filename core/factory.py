"""
Agentic Runtime Factory
=======================
Factory functions for building agents, teams, and workflows.
"""

import importlib
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from uuid import uuid4

from agno.agent import Agent
from agno.db.base import BaseDb
from agno.db.sqlite import SqliteDb
from agno.learn import LearningMachine, LearningMode, UserMemoryConfig, UserProfileConfig
from agno.skills import LocalSkills, Skills
from agno.team import Team
from agno.tools import Toolkit
from agno.tools.function import Function
from agno.workflow.parallel import Parallel
from agno.workflow.step import Step
from agno.workflow.workflow import Workflow
from dotenv import load_dotenv
from pydantic import SecretStr
from sqlalchemy import create_engine

from .durability import (
    DurableAgent,
    DurableRunner,
    RunJournal,
    RunState,
    build_durable_tool_hook,
)
from .models import resolve_model_id
from .policies import AgentRole, AgentSpec, ModelProvider
from .prompts.system import build_system_prompt
from .tools.coding import build_coding_tools
from .tools.git import build_git_tools
from .tools.hooks import build_tool_hooks
from .tools.knowledge import build_knowledge_tools
from .tools.local import build_local_tools
from .tools.mcp import build_mcp_tools
from .tools.reasoning import build_reasoning_tools
from .tools.sandbox import build_sandbox_tools

load_dotenv()

# =============================================================================
# Model Provider Registry
# =============================================================================

_PROVIDER_REGISTRY: Dict[ModelProvider, tuple[str, str]] = {
    "openrouter": ("agno.models.openrouter", "OpenRouter"),
    "openai": ("agno.models.openai", "OpenAIChat"),
    "anthropic": ("agno.models.anthropic", "Claude"),
    "google": ("agno.models.google", "Gemini"),
    "ollama": ("agno.models.ollama", "Ollama"),
    "groq": ("agno.models.groq", "Groq"),
    "deepseek": ("agno.models.deepseek", "DeepSeek"),
    "moonshot": ("agno.models.moonshot", "MoonShot"),
    "mistral": ("agno.models.mistral", "MistralChat"),
    "xai": ("agno.models.xai", "xAI"),
}


def _resolve_model(model_id: str, provider: ModelProvider = "openrouter", **kwargs: Any) -> Any:
    """Resolve a model_id + provider into an Agno model instance.

    Uses lazy imports so that only the provider packages actually needed
    must be installed.
    """
    entry = _PROVIDER_REGISTRY.get(provider)
    if entry is None:
        supported = ", ".join(sorted(_PROVIDER_REGISTRY))
        raise ValueError(f"Unknown model provider '{provider}'. Supported: {supported}")

    module_path, class_name = entry
    try:
        module = importlib.import_module(module_path)
    except ImportError as exc:
        raise ImportError(
            f"Provider '{provider}' requires the '{module_path}' package. "
            f"Install it or choose a different provider. Original error: {exc}"
        ) from exc

    model_class = getattr(module, class_name, None)
    if model_class is None:
        raise AttributeError(
            f"Module '{module_path}' has no class '{class_name}' "
            f"(provider: '{provider}'). Check _PROVIDER_REGISTRY."
        )
    return model_class(id=resolve_model_id(model_id, provider), **kwargs)


# =============================================================================
# Storage Backend
# =============================================================================


def _resolve_db(spec: AgentSpec) -> BaseDb:
    """Create a database instance from the storage policy."""
    storage = spec.storage
    if storage.backend == "postgres":
        db_url = storage.db_url
        if not db_url:
            raise ValueError("storage.db_url is required for PostgreSQL")
        try:
            from agno.db.postgres import PostgresDb
            from agno.db.postgres.engine import create_postgres_engine

            engine = create_postgres_engine(db_url.get_secret_value())
        except ImportError as exc:
            raise ImportError("PostgreSQL storage requires the 'postgres' extra") from exc
        return PostgresDb(db_engine=engine)

    Path(storage.db_file).parent.mkdir(parents=True, exist_ok=True)
    return SqliteDb(db_file=storage.db_file)


# =============================================================================
# Internal Builders
# =============================================================================


def _agent_confirmation_names(spec: AgentSpec) -> List[str]:
    names = spec.tools.require_confirmation_for
    if spec.coding.enabled and spec.coding.require_confirmation_for_destructive:
        return [*names, "write_file", "edit_file", "git_add", "git_commit"]
    return names


def _require_tool_confirmation(tools: List[Any], names: List[str]) -> List[Any]:
    if not names:
        return tools
    for index, tool in enumerate(tools):
        if isinstance(tool, Toolkit):
            for function in (*tool.functions.values(), *tool.async_functions.values()):
                if function.name in names:
                    function.requires_confirmation = True
        elif isinstance(tool, Function) and tool.name in names:
            # Some functions (like healthcheck) are shared across factory calls.
            tools[index] = tool.model_copy()
            tools[index].requires_confirmation = True
    return tools


class _ConfirmationSkills(Skills):
    """Apply the policy when Agno creates the skill tools for a run."""

    def __init__(self, loaders: List[LocalSkills], names: List[str]):
        super().__init__(loaders=loaders)
        self._confirmation_names = names.copy()

    def get_tools(self) -> List[Function]:
        tools = super().get_tools()
        for function in tools:
            if function.name in self._confirmation_names:
                function.requires_confirmation = True
        return tools


def _build_tools(spec: AgentSpec) -> List[Any]:
    """Build all tools based on spec configuration."""
    tools = []

    tools.extend(build_local_tools())

    if spec.mcp.enabled:
        tools.extend(build_mcp_tools(spec))

    if spec.codeact.enabled:
        tools.extend(build_sandbox_tools(spec))

    if spec.knowledge.enabled:
        tools.extend(build_knowledge_tools(spec))

    if spec.reasoning.enabled and (spec.reasoning.mode == "tools" or not spec.reasoning.reasoning_model):
        tools.extend(build_reasoning_tools(spec))

    if spec.coding.enabled:
        tools.extend(build_coding_tools(spec))
        tools.extend(build_git_tools(spec))

    return _require_tool_confirmation(tools, _agent_confirmation_names(spec))


def _build_skills(spec: AgentSpec) -> Optional[Skills]:
    """Build Agno skills from local filesystem loaders."""
    if not spec.skills.enabled:
        return None

    base_path = Path(spec.coding.workspace_root if spec.coding.enabled else ".").expanduser()
    loaders = []

    for skill_path in spec.skills.paths:
        resolved_path = Path(skill_path).expanduser()
        if not resolved_path.is_absolute():
            resolved_path = base_path / resolved_path

        resolved_path = resolved_path.resolve()
        if not resolved_path.exists():
            raise FileNotFoundError(f"Skills path does not exist: {resolved_path}")

        loaders.append(LocalSkills(str(resolved_path), validate=spec.skills.validate_on_load))

    if spec.tools.require_confirmation_for:
        return _ConfirmationSkills(loaders, spec.tools.require_confirmation_for)
    return Skills(loaders=loaders)


def _build_learning(spec: AgentSpec) -> Optional[LearningMachine]:
    policy = spec.learning
    if policy.user_profile == policy.user_memory == "off" and not policy.session_context:
        return None
    return LearningMachine(
        user_profile=(
            UserProfileConfig(mode=LearningMode(policy.user_profile))
            if policy.user_profile != "off" else False
        ),
        user_memory=(
            UserMemoryConfig(mode=LearningMode(policy.user_memory))
            if policy.user_memory != "off" else False
        ),
        session_context=policy.session_context,
    )


def _build_tool_hooks(
    spec: AgentSpec,
    durable_hook: Optional[Callable] = None,
) -> Optional[List[Callable]]:
    """Build tool hooks, composing durability and observability hooks."""
    hooks: List[Callable] = []

    if durable_hook is not None:
        hooks.append(durable_hook)

    if spec.observability.enabled and spec.observability.enable_tool_hooks:
        hooks.extend(build_tool_hooks(spec))

    return hooks if hooks else None


def _create_journal_engine(spec: AgentSpec, db: BaseDb) -> Any:
    """Create the SQLAlchemy engine for the durability journal."""
    if spec.durability.journal_db_file:
        Path(spec.durability.journal_db_file).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(f"sqlite:///{spec.durability.journal_db_file}")
    if not isinstance(db, SqliteDb):
        raise ValueError("Non-SQLite storage requires durability.journal_db_file for the SQLite journal")
    return db.db_engine


def _model_kwargs(spec: AgentSpec) -> Dict[str, Any]:
    """Build kwargs dict for _resolve_model from spec.model_provider."""
    kwargs: Dict[str, Any] = {}
    mp = spec.model_provider
    if mp.api_key:
        kwargs["api_key"] = (
            mp.api_key.get_secret_value() if isinstance(mp.api_key, SecretStr) else mp.api_key
        )
    if mp.base_url:
        kwargs["base_url"] = mp.base_url
    conflicts = set(kwargs) & set(mp.extra)
    if conflicts:
        conflict_list = ", ".join(sorted(conflicts))
        raise ValueError(f"model_provider.extra cannot override explicit fields: {conflict_list}")
    kwargs.update(mp.extra)
    return kwargs


# =============================================================================
# Public Factory Functions
# =============================================================================


def build_agent(
    spec: AgentSpec,
    db: Optional[BaseDb] = None,
) -> Union[Agent, DurableAgent]:
    """
    Build an Agno Agent from specification.

    When spec.durability.enabled is True, returns a DurableAgent that
    wraps the Agno Agent with journal-backed checkpoint and resume.

    Args:
        spec: Agent specification with all policies
        db: Optional database instance (creates default if None)

    Returns:
        Configured Agno Agent (or DurableAgent when durability is enabled)
    """
    if spec.durability.enabled and _agent_confirmation_names(spec):
        raise ValueError("Tool confirmation is not supported by the durable runner; use Agno continue_run")

    if db is None:
        db = _resolve_db(spec)

    durable_hook = None
    journal = None
    run_state = None

    if spec.durability.enabled:
        engine = _create_journal_engine(spec, db)
        journal = RunJournal(engine, schema_version=spec.durability.schema_version)
        run_state = RunState(
            run_id=spec.session_id or str(uuid4()),
            session_id=spec.session_id,
        )
        durable_hook = build_durable_tool_hook(journal, run_state)

    tools = _build_tools(spec)
    skills = _build_skills(spec)
    tool_hooks = _build_tool_hooks(spec, durable_hook=durable_hook)
    instructions = build_system_prompt(spec)

    mk = _model_kwargs(spec)
    agent_kwargs: Dict[str, Any] = {
        "model": _resolve_model(spec.model_id, spec.model_provider.provider, **mk),
        "tools": tools,
        "db": db,
        "user_id": spec.user_id,
        "session_id": spec.session_id,
        "instructions": instructions,
        "update_memory_on_run": (
            spec.context.enable_user_memories
            and not spec.context.agentic_memory
            and spec.learning.user_memory == "off"
        ),
        "enable_agentic_memory": spec.context.agentic_memory and spec.learning.user_memory == "off",
        "learning": _build_learning(spec),
        "enable_session_summaries": spec.context.enable_session_summaries,
        "add_history_to_context": spec.context.add_history_to_context,
        "num_history_runs": spec.context.num_history_runs,
        "compaction": spec.context.enable_compaction,
        "search_chat_history": spec.context.search_chat_history,
        "markdown": True,
    }

    if skills is not None:
        agent_kwargs["skills"] = skills

    if spec.name:
        agent_kwargs["name"] = spec.name
    if spec.description:
        agent_kwargs["description"] = spec.description

    if tool_hooks:
        agent_kwargs["tool_hooks"] = tool_hooks

    if spec.reasoning.enabled and spec.reasoning.mode != "tools" and spec.reasoning.reasoning_model:
        agent_kwargs["reasoning_model"] = _resolve_model(
            spec.reasoning.reasoning_model, spec.model_provider.provider, **mk
        )

    if spec.structured_output.enabled and spec.output_schema:
        agent_kwargs["output_schema"] = spec.output_schema
        if spec.structured_output.use_json_mode:
            agent_kwargs["use_json_mode"] = True

    if spec.observability.debug_mode:
        agent_kwargs["debug_mode"] = True

    if spec.system_prompt.add_datetime:
        agent_kwargs["add_datetime_to_context"] = True

    agent = Agent(**agent_kwargs)

    if spec.durability.enabled and journal is not None and run_state is not None:
        runner = DurableRunner(agent, journal, spec.durability, run_state=run_state)
        return DurableAgent(agent, runner)

    return agent


def _build_team_member(
    role: AgentRole,
    spec: AgentSpec,
    skills: Optional[Skills] = None,
) -> Agent:
    """Build a team member agent from role definition."""
    model_id = role.model_id or spec.model_id

    member_tools = build_local_tools()

    for tool_name in role.tools:
        if tool_name in ("daytona", "sandbox") and spec.codeact.enabled:
            member_tools.extend(build_sandbox_tools(spec))
        elif tool_name == "mcp" and spec.mcp.enabled:
            member_tools.extend(build_mcp_tools(spec))
        elif tool_name == "knowledge" and spec.knowledge.enabled:
            member_tools.extend(build_knowledge_tools(spec))
        elif tool_name == "reasoning":
            member_tools.extend(build_reasoning_tools(spec))

    mk = _model_kwargs(spec)
    member_kwargs: Dict[str, Any] = {
        "name": role.name,
        "role": role.role,
        "model": _resolve_model(model_id, spec.model_provider.provider, **mk),
        "tools": _require_tool_confirmation(member_tools, spec.tools.require_confirmation_for),
        "instructions": role.instructions if role.instructions else None,
        "markdown": True,
    }

    if skills is not None:
        member_kwargs["skills"] = skills

    return Agent(**member_kwargs)


def build_team(
    spec: AgentSpec,
    db: Optional[BaseDb] = None,
) -> Team:
    """
    Build an Agno Team from specification.

    Args:
        spec: Agent specification with team policy configured
        db: Optional database instance (creates default if None)

    Returns:
        Configured Agno Team instance
    """
    if not spec.team.enabled:
        raise ValueError("Team policy must be enabled to build a team")

    if db is None:
        db = _resolve_db(spec)

    skills = _build_skills(spec)
    members = [_build_team_member(role, spec, skills=skills) for role in spec.team.members]

    if not members:
        raise ValueError("Team must have at least one member")

    leader_model_id = spec.team.leader_model_id or spec.model_id

    tool_hooks = _build_tool_hooks(spec)

    mk = _model_kwargs(spec)
    team_kwargs: Dict[str, Any] = {
        "model": _resolve_model(leader_model_id, spec.model_provider.provider, **mk),
        "members": members,
        "db": db,
        "user_id": spec.user_id,
        "session_id": spec.session_id,
        "skills": skills,
        "learning": _build_learning(spec),
        "enable_agentic_memory": spec.context.agentic_memory and spec.learning.user_memory == "off",
        "share_member_interactions": spec.team.share_member_interactions,
        "show_members_responses": spec.team.show_members_responses,
        "compaction": spec.context.enable_compaction,
        "search_chat_history": spec.context.search_chat_history,
        "markdown": True,
    }

    if spec.context.enable_compaction or spec.context.search_chat_history:
        team_kwargs["add_history_to_context"] = spec.context.add_history_to_context
        team_kwargs["num_history_runs"] = spec.context.num_history_runs

    if spec.name:
        team_kwargs["name"] = spec.name

    if spec.team.leader_instructions:
        team_kwargs["instructions"] = spec.team.leader_instructions

    if tool_hooks:
        team_kwargs["tool_hooks"] = tool_hooks

    if spec.team.get_member_information_tool:
        team_kwargs["get_member_information_tool"] = True

    if spec.team.add_member_tools_to_context:
        team_kwargs["add_member_tools_to_context"] = True

    if spec.observability.debug_mode:
        team_kwargs["debug_mode"] = True

    return Team(**team_kwargs)


def build_workflow(
    spec: AgentSpec,
    agents: Optional[Dict[str, Agent]] = None,
    teams: Optional[Dict[str, Team]] = None,
    functions: Optional[Dict[str, Callable]] = None,
    db: Optional[BaseDb] = None,
) -> Workflow:
    """
    Build an Agno Workflow from specification.

    Args:
        spec: Agent specification with workflow policy configured
        agents: Dictionary of named agents for workflow steps
        teams: Dictionary of named teams for workflow steps
        functions: Dictionary of named functions for workflow steps
        db: Optional database instance (creates default if None)

    Returns:
        Configured Agno Workflow instance
    """
    if not spec.workflow.enabled:
        raise ValueError("Workflow policy must be enabled to build a workflow")

    if db is None:
        db = _resolve_db(spec)

    agents = agents or {}
    teams = teams or {}
    functions = functions or {}

    steps: Dict[str, Step] = {}
    dependencies = {step.name: step.depends_on for step in spec.workflow.steps}
    if len(dependencies) != len(spec.workflow.steps):
        raise ValueError("Workflow step names must be unique")
    for name, required in dependencies.items():
        unknown = set(required) - dependencies.keys()
        if unknown:
            raise ValueError(f"Workflow step '{name}' has unknown dependencies: {sorted(unknown)}")

    graph = TopologicalSorter(dependencies)
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("Workflow dependencies contain a cycle") from exc

    for step_config in spec.workflow.steps:
        step_kwargs: Dict[str, Any] = {
            "name": step_config.name,
            "max_retries": step_config.max_retries if step_config.retry_on_failure else 0,
            "skip_on_failure": not spec.workflow.stop_on_failure,
        }

        if step_config.description:
            step_kwargs["description"] = step_config.description

        if step_config.agent_name:
            if step_config.agent_name not in agents:
                raise ValueError(
                    f"Agent '{step_config.agent_name}' not found for step '{step_config.name}'"
                )
            step_kwargs["agent"] = agents[step_config.agent_name]
        elif step_config.team_name:
            if step_config.team_name not in teams:
                raise ValueError(
                    f"Team '{step_config.team_name}' not found for step '{step_config.name}'"
                )
            step_kwargs["team"] = teams[step_config.team_name]
        elif step_config.function_name:
            if step_config.function_name not in functions:
                raise ValueError(
                    f"Function '{step_config.function_name}' not found for step '{step_config.name}'"
                )
            step_kwargs["executor"] = functions[step_config.function_name]
        else:
            raise ValueError(f"Step '{step_config.name}' must have an agent, team, or function")

        step = Step(**step_kwargs)
        # Preserve any @pause metadata that Agno loaded from function executors.
        if spec.workflow.stop_on_failure:
            step.human_review.on_error = "fail"
        steps[step_config.name] = step

    execution: List[Union[Step, Parallel]] = []
    while graph.is_active():
        ready = graph.get_ready()
        batch = [steps[name] for name in ready]
        if spec.workflow.parallel_execution and len(batch) > 1:
            if spec.workflow.stop_on_failure:
                raise ValueError("Agno parallel branches report failures without stopping; set stop_on_failure=False")
            name = f"parallel_{len(execution) + 1}"
            while name in steps:
                name += "_"
            execution.append(Parallel(*batch, name=name))
        else:
            execution.extend(batch)
        graph.done(*ready)

    return Workflow(
        name=spec.workflow.name,
        description=spec.workflow.description,
        db=db,
        user_id=spec.user_id,
        session_id=spec.session_id,
        debug_mode=spec.observability.enabled and spec.observability.debug_mode,
        steps=execution,
    )
