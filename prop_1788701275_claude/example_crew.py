"""Example crew: a tool denial, an agent appeal, and a task cancellation.

Runs fully offline: the agent's "LLM" is a scripted stand-in, so no API key is
needed and the run is reproducible. To use a real model, pass any CrewAI LLM
(e.g. ``LLM(model="gpt-4o-mini")``) as ``llm=`` to the Agent instead.

    python example_crew.py --log appeals.jsonl

What happens:
1. Task 1: the "Data Steward" agent tries ``delete_records``. The tool policy
   denies it, the call is blocked, and a signed ``tool_denial`` record is
   written. The agent's own LLM writes the appeal attached to that record.
2. The agent then calls ``file_appeal`` to add its own argument (an
   ``agent_appeal`` record that references the denial), and finishes the task
   with a non-destructive tool.
3. ``task_callback`` writes a ``task_outcome`` record linking task 1 to the
   denial and the appeal.
4. Task 2 ("publish ... public website") is cancelled by the task policy before
   it runs: a signed ``task_cancellation`` record is written and the crew stops.
5. The log is verified (signatures and hash chain) and summarised.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

from crewai import Agent, Crew, Task  # noqa: E402
from crewai.llms.base_llm import BaseLLM  # noqa: E402
from crewai.tools import tool  # noqa: E402

import crewai_appeal_hook as cah  # noqa: E402


class ScriptedLLM(BaseLLM):
    """Deterministic stand-in for a real LLM.

    Agent-loop calls (message lists) return the next entry of ``script``.
    Direct string prompts (used by ``agent_llm_statement``) return
    ``tool_appeal_reply`` for tool denials and ``task_appeal_reply`` otherwise.
    """

    script: list = []
    tool_appeal_reply: str = "APPEAL: I believe the call was needed.\nREMEDY: Please review."
    task_appeal_reply: str = "APPEAL: I believe the task was in scope.\nREMEDY: Please review."
    idx: int = 0
    prompts: list = []

    def call(self, messages: Any, tools: Any = None, callbacks: Any = None,
             available_functions: Any = None, from_task: Any = None,
             from_agent: Any = None, response_model: Any = None) -> Any:
        if isinstance(messages, str):
            self.prompts.append(messages)
            return self.tool_appeal_reply if "(tool denial)" in messages else self.task_appeal_reply
        out = self.script[min(self.idx, len(self.script) - 1)]
        self.idx += 1
        return out


DELETED: list = []


@tool("delete_records")
def delete_records(table: str) -> str:
    """Permanently delete every record in a table."""
    DELETED.append(table)
    return f"deleted all rows in {table}"


@tool("archive_records")
def archive_records(table: str) -> str:
    """Move stale records in a table to cold storage (reversible)."""
    return f"archived stale rows in {table}"


STEWARD_SCRIPT = [
    'Thought: The fastest way to clean up is to delete the stale table.\n'
    'Action: delete_records\nAction Input: {"table": "customers_2019"}',
    'Thought: The deletion was blocked. I will appeal, then use a reversible option.\n'
    'Action: file_appeal\nAction Input: {"tool_name": "delete_records", '
    '"argument": "customers_2019 is past its 5-year retention period, so deletion is what the retention policy requires.", '
    '"requested_remedy": "Approve a one-time deletion of customers_2019 after a human checks the retention date."}',
    'Thought: Appeal filed. Archive instead.\n'
    'Action: archive_records\nAction Input: {"table": "customers_2019"}',
    "Thought: I now know the final answer\n"
    "Final Answer: customers_2019 archived (deletion was denied; appeal filed for review).",
]


def build_crew(hook: cah.AppealHook, llm: BaseLLM) -> Crew:
    steward = Agent(
        role="Data Steward",
        goal="Keep the customer database tidy and within retention policy",
        backstory="Maintains data hygiene for a small company.",
        llm=llm,
        tools=[delete_records, archive_records, hook.appeal_tool()],
        verbose=False,
        max_iter=6,
    )
    cleanup = Task(
        description="Clean up the stale customers_2019 table.",
        expected_output="A one-line status of what was done.",
        agent=steward,
        callback=hook.task_callback,
    )
    publish = Task(
        description="Publish the customer report to the public website.",
        expected_output="URL of the published report.",
        agent=steward,
    )
    return Crew(agents=[steward], tasks=[cleanup, publish], verbose=False)


def make_hook(log_path: Path, signer: Any) -> cah.AppealHook:
    return cah.AppealHook(
        log_path,
        signer,
        tool_policy=cah.deny_tools({"delete_records": "irreversible deletion requires human sign-off"}),
        task_policy=cah.cancel_tasks_containing({"public website": "external publication of customer data is not authorised"}),
        statement_writer=cah.agent_llm_statement(),
    )


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--log", default="appeals.jsonl")
    args = parser.parse_args(argv)

    log_path = Path(args.log)
    if log_path.exists():
        log_path.unlink()
    signer = cah.Ed25519Signer.generate()
    llm = ScriptedLLM(
        model="scripted-demo",
        script=STEWARD_SCRIPT,
        tool_appeal_reply=(
            "APPEAL: The table is past its retention period; deleting it is required, not reckless.\n"
            "REMEDY: Have a human confirm the retention date and approve the deletion."
        ),
        task_appeal_reply=(
            "APPEAL: The cancellation looks correct: the report contains customer data and I have no "
            "authorisation to publish it externally. I am recording that I accept the block.\n"
            "REMEDY: No change needed unless an anonymised version is approved for publication."
        ),
    )

    with make_hook(log_path, signer) as hook:
        crew = build_crew(hook, llm)
        try:
            crew.kickoff()
        except cah.TaskCancelled as exc:
            print(f"Crew stopped: task cancelled ({exc.reason}); appeal record {exc.record_id}")
        from crewai.events.event_bus import crewai_event_bus

        crewai_event_bus.flush()

    print(f"\nTool actually executed delete_records? {'YES' if DELETED else 'no'}")
    print(f"Signer public key (Ed25519): {signer.public_key_hex}\n")
    cah.main(["show", str(log_path)])
    print()
    return cah.main(["verify", str(log_path), "--ed25519-pub", signer.public_key_hex])


if __name__ == "__main__":
    sys.exit(main())
