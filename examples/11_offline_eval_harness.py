"""Run a native Agno eval suite with a local scripted model and a real tool.

    uv run python examples/11_offline_eval_harness.py
    uv run python examples/11_offline_eval_harness.py --list
    HARNESS_DEMO_FAILURE=1 uv run python examples/11_offline_eval_harness.py

The last command intentionally exits 1. Use --json-output PATH for CI results.
To opt in to process-wide tracing, set HARNESS_TRACE_DB to a local SQLite path:

    HARNESS_TRACE_DB=./traces.db uv run python examples/11_offline_eval_harness.py

Tracing requires opentelemetry-sdk and openinference-instrumentation-agno.
Only enable it for runs whose messages and tool data may be stored in that file.
"""

import json
import os
from collections.abc import AsyncIterator, Iterator

from agno.db.sqlite import SqliteDb
from agno.eval import Case, cli
from agno.models.base import Model
from agno.models.message import Message
from agno.models.response import ModelResponse
from agno.scorer import AnyRunOutput, CodeScorer, Score

from core import AgentSpec, CodeActPolicy, ContextPolicy, build_agent


def multiply(left: int, right: int) -> str:
    """Multiply two integers."""
    return str(left * right)


class ScriptedModel(Model):
    """Request the tool on the first turn and echo its result on the second."""

    def invoke(self, messages: list[Message], **kwargs) -> ModelResponse:
        last = messages[-1]
        if last.role == "tool":
            return ModelResponse(role="assistant", content=last.get_content_string())

        command, left, right = last.get_content_string().split()
        if command != "multiply":
            raise ValueError("Expected input of the form 'multiply LEFT RIGHT'")
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": "call_multiply",
                    "type": "function",
                    "function": {
                        "name": "multiply",
                        "arguments": json.dumps({"left": int(left), "right": int(right)}),
                    },
                }
            ],
        )

    async def ainvoke(self, **kwargs) -> ModelResponse:
        return self.invoke(**kwargs)

    def invoke_stream(self, **kwargs) -> Iterator[ModelResponse]:
        yield self.invoke(**kwargs)

    async def ainvoke_stream(self, **kwargs) -> AsyncIterator[ModelResponse]:
        yield self.invoke(**kwargs)

    def _parse_provider_response(self, response: ModelResponse, **kwargs) -> ModelResponse:
        return response

    def _parse_provider_response_delta(self, response: ModelResponse) -> ModelResponse:
        return response


def score_product(run: AnyRunOutput, expected: str) -> Score:
    passed = run.content == expected
    return Score(float(passed), passed, reason=f"Expected {expected!r}; got {run.content!r}")


def main() -> int:
    # Agno's environment setting can override Agent(telemetry=False) at initialization.
    os.environ["AGNO_TELEMETRY"] = "false"

    # This is application startup, not a side effect of creating an Agent.
    if trace_db := os.environ.get("HARNESS_TRACE_DB"):
        try:
            from agno.tracing import setup_tracing

            setup_tracing(db=SqliteDb(db_file=trace_db))
        except ImportError as exc:
            raise SystemExit(
                "Tracing requires opentelemetry-sdk and openinference-instrumentation-agno."
            ) from exc

    agent = build_agent(
        AgentSpec(
            name="Offline multiplication",
            codeact=CodeActPolicy(enabled=False),
            context=ContextPolicy(enable_user_memories=False, enable_session_summaries=False),
        ),
        db=SqliteDb(db_url="sqlite://"),
    )
    agent.model = ScriptedModel(id="scripted")
    agent.add_tool(multiply)
    scorer = CodeScorer(score_product)
    examples = [("negative-product", "multiply -6 7", "-42"), ("zero-product", "multiply 0 9", "0")]
    if os.environ.get("HARNESS_DEMO_FAILURE") == "1":
        # The tool still runs successfully; the deliberately wrong golden answer fails scoring.
        examples.append(("wrong-expectation", "multiply 3 4", "13"))

    cases = [
        Case(
            name=name,
            input=prompt,
            agent=agent,
            expected_tool_calls=("multiply",),
            allow_additional_tool_calls=False,
            scorer=scorer,
            expected=expected,
        )
        for name, prompt, expected in examples
    ]
    return cli(cases)


if __name__ == "__main__":
    raise SystemExit(main())
