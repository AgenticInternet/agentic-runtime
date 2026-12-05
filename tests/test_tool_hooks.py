"""Verify observability middleware against Agno's real tool dispatch."""

from unittest.mock import Mock

import pytest
from agno.tools.function import Function, FunctionCall

from core.policies import AgentSpec, ObservabilityPolicy
from core.tools.hooks import build_tool_hooks, create_delegation_hook


@pytest.mark.parametrize("path", ["sync", "async-with-sync-tool", "async-with-async-tool"])
@pytest.mark.parametrize("fails", [False, True], ids=["success", "failure"])
async def test_tool_logging_observes_completed_execution(monkeypatch, path, fails):
    events = []

    def record_log(message, *args, **kwargs):
        if isinstance(message, str) and message.startswith("[TOOL]"):
            events.append(message)

    logger = Mock(debug=record_log, info=record_log, error=record_log)
    monkeypatch.setattr("agno.utils.log.logger", logger)

    def double(value: int) -> str:
        events.append("tool ran")
        if fails:
            raise ValueError("test failure")
        return str(value * 2)

    async def async_double(value: int) -> str:
        return double(value)

    function = Function.from_callable(
        async_double if path == "async-with-async-tool" else double, name="double"
    )
    spec = AgentSpec(
        observability=ObservabilityPolicy(
            debug_mode=True, log_tool_results=True, collect_metrics=True
        )
    )
    function.tool_hooks = build_tool_hooks(spec)
    call = FunctionCall(function=function, arguments={"value": 4})
    result = call.execute() if path == "sync" else await call.aexecute()

    assert events[:3] == ["[TOOL] Starting: double", "[TOOL] Arguments: {'value': 4}", "tool ran"]
    if fails:
        assert result.status == "failure"
        assert result.error == "test failure"
        assert len(events) == 4
        assert events[3].startswith("[TOOL] double failed after ")
    else:
        assert result.status == "success"
        assert result.result == "8"
        assert len(events) == 5
        assert events[3].startswith("[TOOL] double completed in ")
        assert events[4] == "[TOOL] Result: 8"


async def test_delegation_completion_logged_after_await(monkeypatch):
    events = []
    monkeypatch.setattr("agno.utils.log.logger", Mock(info=events.append))

    async def delegate_task_to_member(member_id: str, task: str) -> str:
        events.append("member ran")
        return task

    function = Function.from_callable(delegate_task_to_member)
    function.tool_hooks = [create_delegation_hook()]
    call = FunctionCall(function=function, arguments={"member_id": "test", "task": "hello"})

    result = await call.aexecute()

    assert result.result == "hello"
    assert events == [
        "[TEAM] Delegating to test: hello...",
        "member ran",
        "[TEAM] Delegation to test completed",
    ]
