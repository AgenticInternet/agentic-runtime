import json
from importlib import import_module

import pytest
from agno.models.openrouter import OpenRouter
from agno.models.response import ModelResponse
from agno.run.agent import RunErrorEvent

from core import AgentSpec, CodeActPolicy, ContextPolicy, StoragePolicy, build_agent
from core.cli import stream_response


def test_cli_prints_answer_deltas_once_as_they_arrive(tmp_path, monkeypatch, capsys):
    def invoke_stream(self, **kwargs):
        yield ModelResponse(reasoning_content="Internal detail")
        yield ModelResponse(content="**Hello**")
        assert capsys.readouterr().out == "**Hello**"
        yield ModelResponse(content=", world!\n")

    monkeypatch.setattr(OpenRouter, "invoke_stream", invoke_stream)
    agent = build_agent(AgentSpec(
        codeact=CodeActPolicy(enabled=False),
        context=ContextPolicy(enable_user_memories=False, enable_session_summaries=False),
        storage=StoragePolicy(db_file=str(tmp_path / "session.db")),
    ))

    assert stream_response(agent, "Say hello")
    assert capsys.readouterr() == (", world!\n", "")


def test_cli_reports_stream_error_on_stderr(tmp_path, monkeypatch, capsys):
    agent = build_agent(AgentSpec(
        codeact=CodeActPolicy(enabled=False),
        storage=StoragePolicy(db_file=str(tmp_path / "session.db")),
    ))
    monkeypatch.setattr(agent, "run", lambda *args, **kwargs: iter([RunErrorEvent(content="Provider offline")]))

    assert not stream_response(agent, "Say hello")
    assert capsys.readouterr() == ("", "Run failed: Provider offline\n")


def test_coding_api_requires_auth_and_serves_json_and_sse(tmp_path, monkeypatch):
    pytest.importorskip("multipart")
    from fastapi.testclient import TestClient

    example = import_module("examples.09_agentic_coding_agent")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OS_SECURITY_KEY", "test-only-token")
    monkeypatch.setenv("AGENT_OS_HOST", "0.0.0.0")
    monkeypatch.setenv("AGNO_TELEMETRY", "false")
    monkeypatch.setattr("core.factory.build_sandbox_tools", lambda spec: [])

    async def invoke(self, messages, **kwargs):
        return ModelResponse(content="Release owner recorded.")

    async def invoke_stream(self, messages, **kwargs):
        if any(message.content == "Maya owns the release." for message in messages):
            yield ModelResponse(content="Maya")
            yield ModelResponse(content=" owns the release.")
        else:
            yield ModelResponse(content="I do not know the release owner.")

    monkeypatch.setattr(OpenRouter, "ainvoke", invoke)
    monkeypatch.setattr(OpenRouter, "ainvoke_stream", invoke_stream)

    def run_app(app, *, host, port):
        assert (host, port) == ("127.0.0.1", 7878)
        route = "/agents/agentic-coding-agent/runs"
        headers = {"Authorization": "Bearer test-only-token"}
        with TestClient(app) as client:
            payload = {"message": "Maya owns the release.", "session_id": "release", "stream": "false"}
            assert client.post(route, data=payload).status_code == 401
            response = client.post(route, data=payload, headers=headers)
            assert response.status_code == 200
            assert response.json()["content"] == "Release owner recorded."
            response = client.post(
                route,
                data={"message": "Who owns it?", "session_id": "release", "stream": "true"},
                headers=headers,
            )
            assert response.headers["content-type"].startswith("text/event-stream")
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: {")]
            assert "".join(e["content"] for e in events if e.get("event") == "RunContent") == "Maya owns the release."
            assert events[-1]["event"] == "RunCompleted"

    monkeypatch.setattr("uvicorn.run", run_app)
    example.serve_api(7878)
    assert (tmp_path / "tmp" / "coding-api.db").exists()
