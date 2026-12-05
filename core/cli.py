"""Terminal output for the interactive agent examples."""

import logging
import sys

from agno.agent import Agent
from agno.run.agent import (
    RunCancelledEvent,
    RunCompletedEvent,
    RunContentEvent,
    RunErrorEvent,
    RunPausedEvent,
)


def configure_cli_logging() -> None:
    """Keep Agno's logs out of the answer stream in CLI processes."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    logging.getLogger("agno").handlers[:] = [handler]


def stream_response(agent: Agent, prompt: str) -> bool:
    """Print answer deltas once and return whether the run finished without an interruption."""
    last_chunk = ""
    notice = None
    try:
        for event in agent.run(prompt, stream=True, stream_events=True):
            if isinstance(event, RunErrorEvent):
                notice = f"Run failed: {event.content or 'Unknown error'}"
            elif isinstance(event, RunPausedEvent):
                notice = f"Run {event.run_id} paused for input or approval."
            elif isinstance(event, RunCancelledEvent):
                notice = "Run cancelled."
            elif isinstance(event, RunContentEvent) or (
                isinstance(event, RunCompletedEvent) and not last_chunk and notice is None
            ):
                if isinstance(event.content, str) and event.content:
                    last_chunk = event.content
                    print(last_chunk, end="", flush=True)
    finally:
        if last_chunk and not last_chunk.endswith("\n"):
            print(flush=True)

    if notice is not None:
        print(notice, file=sys.stderr)
    return notice is None
