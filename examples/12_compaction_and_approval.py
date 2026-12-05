"""Use a live OpenRouter model to compact history and review a file write.

    uv run python examples/12_compaction_and_approval.py
    uv run python examples/12_compaction_and_approval.py --team

Set OPENROUTER_API_KEY in the environment or in .env. The example sends only
synthetic release notes and uses a temporary workspace and SQLite database.
"""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from agno.run.base import RunStatus

from core import (
    AgentRole,
    AgentSpec,
    CodeActPolicy,
    CodingPolicy,
    ContextPolicy,
    StoragePolicy,
    TeamPolicy,
    build_agent,
    build_team,
)

RELEASE_DECISION = "Release decision: back up the database before rollout, then verify the backup."
RELEASE_UPDATES = (
    RELEASE_DECISION + "\n" + "\n".join(f"Staging check {n}: passed." for n in range(1, 41)),
    "The release owner is Maya.",
    "The deployment window starts at 14:00 UTC.",
    "The release checklist is ready for review.",
    "The status page update is already drafted.",
    "The support team confirmed coverage during rollout.",
)


def run_demo(model_id: str, team: bool) -> None:
    with TemporaryDirectory(prefix="agentic-release-demo-") as directory:
        workspace = Path(directory)
        note = workspace / "release.txt"
        original = "Release note pending review.\n"
        note.write_text(original, encoding="utf-8")
        spec = AgentSpec(
            model_id=model_id,
            session_id="release-planning",
            storage=StoragePolicy(db_file=str(workspace / "session.db")),
            codeact=CodeActPolicy(enabled=False),
            context=ContextPolicy(enable_user_memories=False, enable_session_summaries=False),
            coding=CodingPolicy(
                enabled=not team,
                workspace_root=str(workspace),
                enable_git=False,
                require_confirmation_for_destructive=True,
            ),
            team=TeamPolicy(enabled=team, members=[AgentRole(name="reviewer", role="Review release notes")]),
        )
        build = build_team if team else build_agent
        conversation = build(spec)
        # The default fold keeps five runs verbatim. Seed enough turns to fold the release decision.
        print(f"Seeding {len(RELEASE_UPDATES)} turns with {model_id}…", flush=True)
        for update in RELEASE_UPDATES:
            run = conversation.run(f"{update}\n\nReply 'Noted.' without calling tools.")
            if run.status != RunStatus.completed:
                raise SystemExit(f"Could not seed the conversation: {run.content}")

        # Trigger a real summary without sending enough traffic to force a provider overflow.
        fold = conversation.compact()
        if not fold.compacted:
            raise SystemExit(f"Compaction did not run: {fold.message}")
        print(f"\nCompacted {fold.record.messages_compacted} messages. Summary:\n{fold.record.summary}")

        conversation = build(spec)  # Reload the summary and transcript from SQLite.
        if team:
            run = conversation.run("What backup step is required before rollout, and who owns the release?")
            if run.status != RunStatus.completed:
                raise SystemExit(f"Team run did not complete: {run.content}")
            print(f"\nTeam leader: {run.content}")
            return

        run = conversation.run(
            "Use write_file to save a one-line release note in release.txt. "
            "Include the backup step and the release owner from our conversation."
        )
        if not run.is_paused:
            raise SystemExit(f"Expected a paused run; got {run.status}: {run.content}")
        conversation = build_agent(spec)
        run = conversation.get_run_output(run.run_id, session_id=run.session_id)
        if run is None:
            raise SystemExit("Could not reload the paused run from SQLite.")
        requirements = run.requirements or []
        if len(requirements) != 1 or not requirements[0].needs_confirmation:
            raise SystemExit("Expected one file write awaiting approval.")
        (requirement,) = requirements
        call = requirement.tool_execution
        if call.tool_name != "write_file" or (call.tool_args or {}).get("path") != "release.txt":
            raise SystemExit(f"Unexpected tool call: {call.tool_name} {call.tool_args!r}")
        if note.read_text(encoding="utf-8") != original:
            raise SystemExit("The file changed before approval.")
        print(f"\nAwaiting approval for {call.tool_name} {json.dumps(call.tool_args)}")
        print(f"Current file: {original.strip()}")
        try:
            approved = input("Approve this write? [y/N] ").strip().lower() == "y"
        except EOFError:
            approved = False
        if approved:
            requirement.confirm()
        else:
            requirement.reject("Declined by reviewer")

        run = conversation.continue_run(run_id=run.run_id, session_id=run.session_id, requirements=requirements)
        final_note = note.read_text(encoding="utf-8")
        expected = call.tool_args["content"] if approved else original
        if final_note != expected:
            raise SystemExit("The file did not match the reviewer's decision.")
        print(f"\n{'Approved' if approved else 'Declined'}. File: {final_note.strip()}")
        if run.status != RunStatus.completed:
            raise SystemExit(f"The run did not complete after review: {run.status}: {run.content}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", default=AgentSpec().model_id, help="OpenRouter model ID (default: %(default)s)")
    parser.add_argument("--team", action="store_true", help="Demonstrate team-leader compaction instead of file approval")
    args = parser.parse_args()
    if not os.getenv("OPENROUTER_API_KEY"):
        parser.error("set OPENROUTER_API_KEY in the environment or in .env")
    os.environ["AGNO_TELEMETRY"] = "false"
    run_demo(args.model, args.team)


if __name__ == "__main__":
    main()
