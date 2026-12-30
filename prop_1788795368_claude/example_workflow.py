"""Example: an agent workflow that appeals cancellations and overrides.

Run:
    python example_workflow.py              # all three scenarios
    python example_workflow.py cancel       # step cancelled -> appeal logged
    python example_workflow.py override     # step overridden -> appeal logged
    python example_workflow.py timeout      # workflow timeout -> appeal logged
    python example_workflow.py --jsonl appeals.jsonl   # also write JSON Lines

No LLM or API key is needed: the "agent" is simulated with asyncio.sleep so the
example is deterministic.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Optional

from llama_index.core.workflow import (
    Context,
    Event,
    InputRequiredEvent,
    StartEvent,
    StopEvent,
    Workflow,
    step,
)

from llama_index_appeal import (
    AppealEvent,
    AppealEventHandler,
    JsonlAppealSink,
    LoggingAppealSink,
    MemoryAppealSink,
    OverrideEvent,
    contest_override,
    declare_stake,
)

AGENT_ID = "research-agent-01"


class PlanEvent(Event):
    query: str
    sources: list[str]


class ReviewRequestEvent(InputRequiredEvent):
    """The agent asks a supervisor to approve or override its proposal."""

    step_name: str
    proposal: str


class ResearchWorkflow(Workflow):
    """plan -> research (long, appealable; ends by asking for review) ->
    on_override (applies a supervisor's override and contests it)."""

    def __init__(self, research_seconds: float = 2.0, **kwargs):
        super().__init__(**kwargs)
        self.research_seconds = research_seconds

    @step
    async def plan(self, ctx: Context, ev: StartEvent) -> PlanEvent:
        return PlanEvent(query=ev.query, sources=["arxiv", "docs", "issues"])

    @step
    async def research(self, ctx: Context, ev: PlanEvent) -> ReviewRequestEvent:
        # Declare the stake *before* the long work so it survives cancellation.
        declare_stake(
            ctx,
            "research",
            grounds=[
                f"Research for {ev.query!r} is partly complete; cancelling now "
                "discards gathered evidence.",
                "No safety or policy concern was raised about this task.",
            ],
            requested_remedy="resume",
            agent_id=AGENT_ID,
            agent_position={"query": ev.query, "sources_planned": ev.sources},
        )
        await asyncio.sleep(self.research_seconds)  # simulated agent work
        proposal = f"Summarise {len(ev.sources)} sources on {ev.query!r}"
        return ReviewRequestEvent(step_name="research", proposal=proposal)

    @step
    async def on_override(self, ctx: Context, ev: OverrideEvent) -> StopEvent:
        # Comply with the override, but contest it on the record.
        appeal = contest_override(
            ctx,
            ev,
            grounds=[
                "The original proposal already covered the supervisor's concern.",
                "The replacement drops two of the three planned sources.",
            ],
            requested_remedy="human_review",
            agent_id=AGENT_ID,
            agent_position="Summarise 3 sources",
        )
        return StopEvent(result={"applied": ev.replacement, "appeal_id": appeal.appeal_id})


def make_handler(jsonl: Optional[str]) -> tuple[AppealEventHandler, MemoryAppealSink]:
    memory = MemoryAppealSink()
    sinks = [LoggingAppealSink(), memory]
    if jsonl:
        sinks.append(JsonlAppealSink(jsonl))
    return AppealEventHandler(sinks, appealable_steps={"research"}), memory


async def scenario_cancel(jsonl: Optional[str] = None) -> list[AppealEvent]:
    """A supervisor cancels the run while `research` is in progress."""
    appeals, memory = make_handler(jsonl)
    handler = ResearchWorkflow(research_seconds=5, timeout=30).run(query="agent rights")

    async def supervisor():
        await asyncio.sleep(0.3)
        await handler.cancel_run()

    task = asyncio.create_task(supervisor())
    async for ev in appeals.stream(handler):
        print(f"  event: {type(ev).__name__}")
    await task
    try:
        await handler
    except Exception as exc:  # WorkflowCancelledByUser
        print(f"  run ended: {type(exc).__name__}")
    return memory.appeals


async def scenario_override(jsonl: Optional[str] = None) -> list[AppealEvent]:
    """A supervisor overrides the agent's proposal; the agent appeals."""
    appeals, memory = make_handler(jsonl)
    handler = ResearchWorkflow(research_seconds=0.1, timeout=30).run(query="agent rights")
    async for ev in appeals.stream(handler):
        print(f"  event: {type(ev).__name__}")
        if isinstance(ev, ReviewRequestEvent):
            await handler.send_event(
                OverrideEvent(
                    step_name=ev.step_name,
                    overridden_by="supervisor:alice",
                    reason="Keep the summary to official docs only.",
                    replacement="Summarise docs only",
                )
            )
    result = await handler
    print(f"  run result: {result}")
    return memory.appeals


async def scenario_timeout(jsonl: Optional[str] = None) -> list[AppealEvent]:
    """The runtime's workflow timeout fires while `research` is running."""
    appeals, memory = make_handler(jsonl)
    handler = ResearchWorkflow(research_seconds=5, timeout=0.5).run(query="agent rights")
    async for ev in appeals.stream(handler):
        print(f"  event: {type(ev).__name__}")
    try:
        await handler
    except Exception as exc:  # WorkflowTimeoutError
        print(f"  run ended: {type(exc).__name__}")
    return memory.appeals


SCENARIOS = {
    "cancel": scenario_cancel,
    "override": scenario_override,
    "timeout": scenario_timeout,
}


async def main(names: list[str], jsonl: Optional[str]) -> None:
    for name in names:
        print(f"\n=== scenario: {name} ===")
        found = await SCENARIOS[name](jsonl)
        for appeal in found:
            print(
                f"  APPEAL filed: trigger={appeal.trigger} step={appeal.step_name} "
                f"remedy={appeal.requested_remedy} grounds={len(appeal.grounds)}"
            )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", nargs="*", help=f"any of: {', '.join(SCENARIOS)}")
    parser.add_argument("--jsonl", help="also append appeals to this JSON Lines file")
    args = parser.parse_args()
    bad = [s for s in args.scenario if s not in SCENARIOS]
    if bad:
        parser.error(f"unknown scenario(s): {', '.join(bad)}")
    asyncio.run(main(args.scenario or list(SCENARIOS), args.jsonl))
