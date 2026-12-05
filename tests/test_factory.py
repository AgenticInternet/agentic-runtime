"""
Tests for Agentic Runtime Factory
=================================
Tests for agent, team, and workflow building.
"""

from threading import Barrier
from typing import Any, cast, get_args

import pytest
from agno.models.openai import OpenAIChat
from agno.models.response import ModelResponse
from agno.run.base import RunStatus
from agno.tools.daytona import DaytonaTools
from agno.tools.reasoning import ReasoningTools
from agno.workflow.types import StepInput, StepOutput
from pydantic import ValidationError

from core import (
    AgentRole,
    AgentSpec,
    CodeActPolicy,
    CodingPolicy,
    ContextPolicy,
    DurableExecutionPolicy,
    LearningPolicy,
    McpPolicy,
    ModelProviderPolicy,
    ReasoningPolicy,
    SkillsPolicy,
    StoragePolicy,
    TeamPolicy,
    ToolPolicy,
    WorkflowPolicy,
    WorkflowStep,
    build_agent,
    build_team,
    build_workflow,
)
from core.factory import _PROVIDER_REGISTRY, _resolve_db, _resolve_model
from core.policies import ModelProvider


@pytest.mark.parametrize("build", [build_agent, build_team], ids=["agent", "team"])
def test_search_finds_turn_outside_context(build, tmp_path, monkeypatch):
    marker = "Invoice identifier is violet-728."

    def invoke(self, messages, assistant_message, **kwargs):
        last = messages[-1]
        if last.role == "tool":
            return ModelResponse(role="assistant", content=last.content)
        if last.content == "Find the invoice identifier":
            assert not any(marker in str(message.content) for message in messages)
            return ModelResponse(
                role="assistant",
                tool_calls=[{
                    "id": "call_history",
                    "type": "function",
                    "function": {
                        "name": "search_chat_history",
                        "arguments": '{"pattern":"invoice identifier","context_lines":0}',
                    },
                }],
            )
        return ModelResponse(role="assistant", content="Noted.")

    monkeypatch.setattr(OpenAIChat, "invoke", invoke)
    spec = AgentSpec(
        model_provider=ModelProviderPolicy(provider="openai"),
        session_id="invoice-session",
        storage=StoragePolicy(db_file=str(tmp_path / "sessions.db")),
        codeact=CodeActPolicy(enabled=False),
        context=ContextPolicy(
            enable_user_memories=False,
            enable_session_summaries=False,
            num_history_runs=1,
            search_chat_history=True,
        ),
        team=TeamPolicy(enabled=True, members=[AgentRole(name="member", role="Helper")]),
    )
    component = build(spec)
    component.run(marker)
    for turn in range(5):
        component.run(f"Unrelated turn {turn}")
    assert component.compact().compacted

    rebuilt = build(spec)
    result = rebuilt.run("Find the invoice identifier")
    assert marker in result.content
    assert rebuilt.compaction.on_context_overflow


@pytest.mark.parametrize("build", [build_agent, build_team], ids=["agent", "team"])
def test_learned_memory_survives_new_sessions_and_is_user_scoped(build, tmp_path, monkeypatch):
    marker = "Prefers teal headings."

    def invoke(self, messages, assistant_message, **kwargs):
        content = "remembered" if any(marker in str(message.content) for message in messages) else "unknown"
        return ModelResponse(role="assistant", content=content)

    monkeypatch.setattr(OpenAIChat, "invoke", invoke)
    spec = AgentSpec(
        model_provider=ModelProviderPolicy(provider="openai"),
        codeact=CodeActPolicy(enabled=False),
        context=ContextPolicy(enable_session_summaries=False),
        learning=LearningPolicy(user_memory="agentic"),
        storage=StoragePolicy(db_file=str(tmp_path / "learning.db")),
        team=TeamPolicy(enabled=True, members=[AgentRole(name="helper", role="Helper")]),
        user_id="alice",
        session_id="original",
    )
    original = build(spec)
    assert original.learning_machine.stores["user_memory"].add_memory("alice", marker)
    same_user = build(spec.model_copy(update={"session_id": "new-session"}))
    other_user = build(spec.model_copy(update={"user_id": "bob", "session_id": "other-session"}))

    assert same_user.run("Which headings do I prefer?").content == "remembered"
    assert other_user.run("Which headings do I prefer?").content == "unknown"


@pytest.mark.parametrize("approved", [True, False], ids=["approve", "reject"])
@pytest.mark.parametrize("coding_opt_in", [False, True], ids=["selected-tool", "coding-writes"])
def test_sensitive_write_waits_for_confirmation_after_rebuild(tmp_path, monkeypatch, approved, coding_opt_in):
    def invoke(self, messages, assistant_message, **kwargs):
        if messages[-1].role == "tool":
            return ModelResponse(role="assistant", content="Finished")
        return ModelResponse(
            role="assistant",
            tool_calls=[{
                "id": "call_write",
                "type": "function",
                "function": {
                    "name": "write_file",
                    "arguments": '{"path":"notes.txt","content":"reviewed text"}',
                },
            }],
        )

    monkeypatch.setattr(OpenAIChat, "invoke", invoke)
    spec = AgentSpec(
        model_provider=ModelProviderPolicy(provider="openai"),
        storage=StoragePolicy(db_file=str(tmp_path / "runs.db")),
        session_id="write-review",
        codeact=CodeActPolicy(enabled=False),
        coding=CodingPolicy(
            enabled=True, workspace_root=str(tmp_path), allow_write=True,
            require_confirmation_for_destructive=coding_opt_in,
        ),
        context=ContextPolicy(enable_user_memories=False, enable_session_summaries=False),
        tools=ToolPolicy(require_confirmation_for=[] if coding_opt_in else ["write_file"]),
    )
    target = tmp_path / "notes.txt"
    target.write_text("original text")
    paused = build_agent(spec).run("Write the notes")
    assert paused.is_paused
    assert target.read_text() == "original text"

    agent = build_agent(spec)
    stored = agent.get_run_output(paused.run_id, session_id=paused.session_id)
    (requirement,) = stored.requirements
    assert requirement.needs_confirmation
    assert requirement.tool_execution.tool_name == "write_file"
    assert requirement.tool_execution.tool_args == {"path": "notes.txt", "content": "reviewed text"}
    if approved:
        requirement.confirm()
    else:
        requirement.reject("Keep the original")
    result = agent.continue_run(
        run_id=paused.run_id, session_id=paused.session_id, requirements=[requirement]
    )

    assert result.status == RunStatus.completed
    assert result.run_id == paused.run_id
    assert target.read_text() == ("reviewed text" if approved else "original text")


# =============================================================================
# Agent Factory Tests
# =============================================================================


class TestBuildAgent:
    def test_tool_confirmation_does_not_change_the_shared_tool(self):
        spec = AgentSpec(codeact=CodeActPolicy(enabled=False))
        protected = spec.model_copy(update={"tools": ToolPolicy(require_confirmation_for=["healthcheck"])})
        assert build_agent(protected).tools[0].requires_confirmation
        assert not build_agent(spec).tools[0].requires_confirmation

    def test_durable_runner_rejects_tool_confirmation(self):
        spec = AgentSpec(
            durability=DurableExecutionPolicy(enabled=True),
            tools=ToolPolicy(require_confirmation_for=["write_file"]),
        )
        with pytest.raises(ValueError, match="not supported by the durable runner"):
            build_agent(spec)

    def test_build_basic_agent(self):
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            mcp=McpPolicy(enabled=False),
        )
        agent = build_agent(spec)
        assert agent is not None
        assert agent.name == "agent"

    def test_build_agent_with_name(self):
        spec = AgentSpec(
            name="my_agent",
            description="A test agent",
            codeact=CodeActPolicy(enabled=False),
        )
        agent = build_agent(spec)
        assert agent.name == "my_agent"

    def test_build_agent_with_reasoning(self):
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            reasoning=ReasoningPolicy(enabled=True, mode="basic"),
        )
        agent = build_agent(spec)
        assert any(isinstance(tool, ReasoningTools) for tool in agent.tools)

    def test_build_agent_with_structured_output(self):
        from pydantic import BaseModel

        class OutputSchema(BaseModel):
            answer: str
            confidence: float

        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
        ).with_output_schema(OutputSchema)

        agent = build_agent(spec)
        assert agent is not None

    def test_build_agent_with_skills(self, tmp_path):
        skill_dir = tmp_path / "skills" / "code-review"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: code-review\n"
            "description: Review code carefully.\n"
            "---\n"
            "Use careful review.\n"
        )

        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            coding=CodingPolicy(enabled=True, workspace_root=str(tmp_path)),
            skills=SkillsPolicy(enabled=True, paths=["skills"]),
        )

        agent = build_agent(spec)
        skills = getattr(agent, "skills", None)
        assert skills is not None
        assert skills.get_skill_names() == ["code-review"]

    def test_build_agent_with_missing_skills_path(self, tmp_path):
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            coding=CodingPolicy(enabled=True, workspace_root=str(tmp_path)),
            skills=SkillsPolicy(enabled=True, paths=["skills"]),
        )

        with pytest.raises(FileNotFoundError, match="Skills path does not exist"):
            build_agent(spec)

    def test_build_agent_with_custom_storage(self, tmp_path):
        db_file = str(tmp_path / "custom.db")
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            mcp=McpPolicy(enabled=False),
            storage=StoragePolicy(db_file=db_file),
        )
        agent = build_agent(spec)
        assert agent is not None

    def test_db_url_requires_explicit_postgres_backend(self):
        with pytest.raises(ValidationError, match="storage.db_url"):
            StoragePolicy(db_url="postgresql://localhost/agents")

    def test_postgres_storage_uses_psycopg_without_exposing_credentials(self):
        pytest.importorskip("psycopg")
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            storage=StoragePolicy(backend="postgres", db_url="postgres://user:test-secret@localhost/agents"),
        )
        agent = build_agent(spec)
        assert agent.db.db_engine.url.drivername == "postgresql+psycopg"
        assert agent.db.db_engine.url.database == "agents"
        assert "test-secret" not in spec.model_dump_json()


# =============================================================================
# Team Factory Tests
# =============================================================================


class TestBuildTeam:
    def test_build_team_requires_enabled(self):
        spec = AgentSpec(team=TeamPolicy(enabled=False))
        with pytest.raises(ValueError, match="Team policy must be enabled"):
            build_team(spec)

    def test_build_team_requires_members(self):
        spec = AgentSpec(
            team=TeamPolicy(enabled=True, members=[]),
            codeact=CodeActPolicy(enabled=False),
        )
        with pytest.raises(ValueError, match="at least one member"):
            build_team(spec)

    def test_build_team_with_members(self):
        members = [
            AgentRole(name="researcher", role="Research topics"),
            AgentRole(name="writer", role="Write content"),
        ]
        spec = AgentSpec(
            name="research_team",
            team=TeamPolicy(
                enabled=True,
                members=members,
                leader_instructions=["Coordinate research and writing"],
            ),
            codeact=CodeActPolicy(enabled=False),
        )
        team = build_team(spec)
        assert team is not None
        assert len(team.members) == 2

    def test_build_team_and_members_with_skills(self, tmp_path, monkeypatch):
        skill_dir = tmp_path / "skills" / "code-review"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\n"
            "name: code-review\n"
            "description: Review code carefully.\n"
            "---\n"
            "Use careful review.\n"
        )

        def invoke(self, messages, assistant_message, **kwargs):
            if messages[-1].role == "tool":
                return ModelResponse(role="assistant", content=messages[-1].content)
            return ModelResponse(
                role="assistant",
                tool_calls=[{
                    "id": "call_skill",
                    "type": "function",
                    "function": {
                        "name": "get_skill_instructions",
                        "arguments": '{"skill_name":"code-review"}',
                    },
                }],
            )

        monkeypatch.setattr(OpenAIChat, "invoke", invoke)
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            coding=CodingPolicy(enabled=True, workspace_root=str(tmp_path)),
            model_provider=ModelProviderPolicy(provider="openai"),
            skills=SkillsPolicy(enabled=True, paths=["skills"]),
            storage=StoragePolicy(db_file=str(tmp_path / "team.db")),
            tools=ToolPolicy(require_confirmation_for=["get_skill_instructions"]),
            team=TeamPolicy(
                enabled=True,
                members=[AgentRole(name="researcher", role="Research topics")],
            ),
        )

        team = build_team(spec)
        assert team.skills.get_skill_names() == ["code-review"]
        assert team.members[0].skills.get_skill_names() == ["code-review"]
        paused = team.run("Load review guidance")
        assert paused.is_paused
        (requirement,) = paused.requirements
        assert requirement.needs_confirmation
        assert requirement.tool_execution.tool_name == "get_skill_instructions"
        requirement.confirm()
        result = team.continue_run(run_id=paused.run_id, session_id=paused.session_id, requirements=[requirement])
        assert result.status == RunStatus.completed
        assert "Use careful review." in result.content


# =============================================================================
# Workflow Factory Tests
# =============================================================================


class TestBuildWorkflow:
    def test_build_workflow_requires_enabled(self):
        spec = AgentSpec(workflow=WorkflowPolicy(enabled=False))
        with pytest.raises(ValueError, match="Workflow policy must be enabled"):
            build_workflow(spec)

    def test_build_workflow_requires_valid_agents(self):
        spec = AgentSpec(
            workflow=WorkflowPolicy(
                enabled=True,
                steps=[
                    WorkflowStep(name="step1", agent_name="nonexistent"),
                ],
            ),
        )
        with pytest.raises(ValueError, match="not found"):
            build_workflow(spec, agents={})

    def test_build_workflow_with_agents(self):
        agent_spec = AgentSpec(
            name="test_agent",
            codeact=CodeActPolicy(enabled=False),
        )
        test_agent = build_agent(agent_spec)

        workflow_spec = AgentSpec(
            workflow=WorkflowPolicy(
                enabled=True,
                name="test_workflow",
                steps=[
                    WorkflowStep(name="step1", agent_name="test_agent"),
                ],
            ),
        )
        workflow = build_workflow(
            workflow_spec,
            agents={"test_agent": test_agent},
        )
        assert workflow is not None
        assert workflow.name == "test_workflow"

    @pytest.mark.parametrize("stop_on_failure", [True, False])
    def test_function_steps_honor_dependencies_retries_and_failure(self, tmp_path, stop_on_failure):
        calls = []

        def fail_once(step_input: StepInput) -> StepOutput:
            calls.append("prepare")
            if calls.count("prepare") == 1:
                raise RuntimeError("temporary")
            return StepOutput(content="prepared")

        def fail_without_retry(step_input: StepInput) -> StepOutput:
            calls.append("check")
            assert step_input.previous_step_content == "prepared"
            raise RuntimeError("permanent")

        def finish(step_input: StepInput) -> StepOutput:
            calls.append("finish")
            return StepOutput(content="finished")

        spec = AgentSpec(
            storage=StoragePolicy(db_file=str(tmp_path / "workflow.db")),
            session_id="workflow-session",
            workflow=WorkflowPolicy(
                enabled=True,
                stop_on_failure=stop_on_failure,
                steps=[
                    WorkflowStep(name="finish", function_name="finish", depends_on=["check"]),
                    WorkflowStep(name="check", function_name="check", depends_on=["prepare"], retry_on_failure=False),
                    WorkflowStep(name="prepare", function_name="prepare", max_retries=1),
                ],
            ),
        )
        workflow = build_workflow(spec, functions={"prepare": fail_once, "check": fail_without_retry, "finish": finish})
        if stop_on_failure:
            with pytest.raises(RuntimeError, match="permanent"):
                workflow.run("start")
            assert workflow.get_session().runs[-1].status == RunStatus.error
            assert calls == ["prepare", "prepare", "check"]
        else:
            result = workflow.run("start")
            assert result.session_id == spec.session_id
            assert result.content == "finished"
            assert calls == ["prepare", "prepare", "check", "finish"]

    def test_parallel_workflow_joins_both_outputs_before_dependent_step(self, tmp_path):
        ready = Barrier(2, timeout=3)

        def left(step_input: StepInput) -> StepOutput:
            ready.wait()
            return StepOutput(content="left value")

        def right(step_input: StepInput) -> StepOutput:
            ready.wait()
            return StepOutput(content="right value")

        def join(step_input: StepInput) -> StepOutput:
            return StepOutput(content=f"{step_input.get_step_content('left')} + {step_input.get_step_content('right')}")

        spec = AgentSpec(
            storage=StoragePolicy(db_file=str(tmp_path / "workflow.db")),
            workflow=WorkflowPolicy(
                enabled=True,
                parallel_execution=True,
                stop_on_failure=False,
                steps=[
                    WorkflowStep(name="join", function_name="join", depends_on=["left", "right"]),
                    WorkflowStep(name="left", function_name="left", retry_on_failure=False),
                    WorkflowStep(name="right", function_name="right", retry_on_failure=False),
                ],
            ),
        )
        functions = {"left": left, "right": right, "join": join}
        assert build_workflow(spec, functions=functions).run("start").content == "left value + right value"

        spec.workflow.stop_on_failure = True
        with pytest.raises(ValueError, match="stop_on_failure=False"):
            build_workflow(spec, functions=functions)


# =============================================================================
# Tool Building Tests
# =============================================================================


class TestToolBuilding:
    def test_local_tools_always_included(self):
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=False),
            mcp=McpPolicy(enabled=False),
        )
        agent = build_agent(spec)
        assert len(agent.tools) >= 1

    def test_daytona_tools_when_enabled(self, monkeypatch):
        monkeypatch.setenv("DAYTONA_API_KEY", "test-key")
        monkeypatch.setattr("agno.tools.daytona.Daytona", lambda config: None)
        monkeypatch.setattr(DaytonaTools, "_disable_ssl_verification", lambda self: None)
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=True),
            mcp=McpPolicy(enabled=False),
        )
        agent = build_agent(spec)
        assert any(isinstance(tool, DaytonaTools) for tool in agent.tools)

    def test_local_sandbox_returns_no_tools(self):
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=True, sandbox="local"),
            mcp=McpPolicy(enabled=False),
        )
        agent = build_agent(spec)
        assert len(agent.tools) >= 1

    def test_docker_sandbox_not_implemented(self):
        spec = AgentSpec(
            codeact=CodeActPolicy(enabled=True, sandbox="docker"),
            mcp=McpPolicy(enabled=False),
        )
        with pytest.raises(NotImplementedError, match="Docker sandbox"):
            build_agent(spec)


# =============================================================================
# Model Provider Resolution Tests
# =============================================================================


class TestModelResolution:
    def test_default_provider_is_openrouter(self):
        spec = AgentSpec()
        assert spec.model_provider.provider == "openrouter"

    def test_resolve_model_openrouter(self):
        model = _resolve_model("google/gemini-3.6-flash", "openrouter")
        assert model is not None
        assert model.id == "google/gemini-3.6-flash"

    def test_resolve_kimi_k3_alias_for_openrouter(self):
        model = _resolve_model("kimi-k3", "openrouter")
        assert model.id == "moonshotai/kimi-k3"

    def test_resolve_deepseek_v4_flash_alias_for_openrouter(self):
        model = _resolve_model("deepseek-v4-flash", "openrouter")
        assert model.id == "deepseek/deepseek-v4-flash-0731"

    def test_resolve_kimi_k3_with_moonshot_provider(self):
        model = _resolve_model("kimi-k3", "moonshot", api_key="test-key")
        assert model.id == "kimi-k3"

    def test_resolve_deepseek_v4_flash_with_native_provider(self):
        model = _resolve_model("deepseek-v4-flash", "deepseek", api_key="test-key")
        assert model.id == "deepseek-v4-flash"

    def test_resolve_model_unknown_provider_raises(self):
        with pytest.raises(ValueError, match="Unknown model provider"):
            _resolve_model("test-model", cast(Any, "nonexistent_provider"))

    def test_resolve_model_propagates_kwargs(self):
        model = _resolve_model("openai/gpt-5.6-terra", "openrouter", api_key="test-key")
        assert model is not None

    def test_all_registry_entries_have_valid_format(self):
        for provider, (module_path, class_name) in _PROVIDER_REGISTRY.items():
            assert "." in module_path, f"Provider {provider} has invalid module path"
            assert class_name, f"Provider {provider} has empty class name"

    def test_provider_registry_matches_literal(self):
        assert set(_PROVIDER_REGISTRY) == set(get_args(ModelProvider))

    def test_build_agent_with_explicit_provider(self):
        spec = AgentSpec(
            model_id="google/gemini-3.6-flash",
            model_provider=ModelProviderPolicy(provider="openrouter"),
            codeact=CodeActPolicy(enabled=False),
            mcp=McpPolicy(enabled=False),
        )
        agent = build_agent(spec)
        assert agent is not None
        assert getattr(agent.model, "id", None) == "google/gemini-3.6-flash"

    def test_resolve_db_creates_nested_parent_directory(self, tmp_path):
        db_file = tmp_path / "nested" / "state" / "agents.db"
        spec = AgentSpec(storage=StoragePolicy(db_file=str(db_file)))
        _resolve_db(spec)
        assert db_file.parent.exists()
