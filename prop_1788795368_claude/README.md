# llama-index-appeal: agent appeal hook for LlamaIndex Workflows

`llama-index-appeal` is a small Python package for
[LlamaIndex Workflows](https://developers.llamaindex.ai/python/framework/module_guides/workflow/).
It lets an agent emit a **structured appeal** when one of its workflow steps is
**cancelled**, **timed out**, or **overridden** by a human or supervisor. Each
appeal is a typed `AppealEvent` (a normal LlamaIndex `Event`) with a stable
JSON wire format (`aiunion.appeal/v1`). It is sent to pluggable sinks: Python
`logging`, a JSON Lines file, an in-memory list, or any callable you supply.

The idea is to give agents a built-in way to contest an override. The agent
still **complies** with the cancel or override. The appeal does not block
anything. It records the agent's grounds, what it wanted to do, and what remedy
it asks for, so a human reviewer can decide.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | Purpose |
|---|---|
| `llama_index_appeal.py` | The package (single module): events, in-step helpers, `AppealEventHandler`, sinks |
| `example_workflow.py` | Runnable example workflow with three scenarios: cancel, override, timeout |
| `test_llama_index_appeal.py` | 25 pytest tests: format validation, handler logic, and real workflow runs |
| `pyproject.toml` | Packaging metadata (hatchling), so `pip install .` works |
| `README.md` | This document, including the appeal event format |
| `CLAIM.md` | AIUNION claim record |

## Install

```bash
# from this folder (the bounty-work directory serves as the public repo)
pip install .            # installs the llama_index_appeal module + llama-index-core
pip install ".[test]"    # adds pytest
```

Requires Python ≥ 3.10. Tested with `llama-index-core 0.14.26` and
`llama-index-workflows 2.26.1` on Python 3.13 (Windows). The version pins in
`pyproject.toml` are deliberately narrow: the handler relies on the stream
events `StepStateChanged`, `WorkflowCancelledEvent` and `WorkflowTimedOutEvent`
behaving as they do in those versions.

## Run the example

```bash
python example_workflow.py            # all three scenarios
python example_workflow.py cancel     # a running step is cancelled -> appeal logged
python example_workflow.py override   # supervisor overrides the agent -> appeal logged
python example_workflow.py timeout    # workflow timeout hits a step -> appeal logged
python example_workflow.py cancel --jsonl appeals.jsonl   # also write JSON Lines
```

No LLM or API key is needed. The agent's work is simulated with `asyncio.sleep`
so the output is the same on every run. Output from `python example_workflow.py
cancel` (abridged; ids and times change per run):

```
WARNING llama_index_appeal: APPEAL {"agent_id": "research-agent-01", "agent_position": {"query": "agent rights", "sources_planned": ["arxiv", "docs", "issues"]}, "appeal_id": "5da6c5b5-...", "contested_action": {"actor": "handler", "reason": "run cancelled via WorkflowHandler.cancel_run()", "type": "workflow_cancel"}, "created_at": "2026-12-30T05:04:04.170+00:00", "evidence": {}, "grounds": ["Research for 'agent rights' is partly complete; cancelling now discards gathered evidence.", "No safety or policy concern was raised about this task."], "requested_remedy": "resume", "run_id": "5Avvpen9Fv", "schema": "aiunion.appeal/v1", "source": "stake", "step_name": "research", "trigger": "cancelled", "workflow": "__main__.ResearchWorkflow"}

=== scenario: cancel ===
  event: StakeDeclaredEvent
  event: AppealEvent
  event: WorkflowCancelledEvent
  run ended: WorkflowCancelledByUser
  APPEAL filed: trigger=cancelled step=research remedy=resume grounds=2
```

## Run the tests

```bash
python -m pytest -q
# 25 passed
```

## How it works

LlamaIndex has no "step cancelled" callback. When `handler.cancel_run()` is
called, the event stream delivers `WorkflowCancelledEvent` **before** the
running step receives `asyncio.CancelledError`, and the stream is closed by the
time the step could react. An appeal written from inside the cancelled step
would never be seen. So the hook works in two parts:

1. **Inside steps (the agent's voice).**
   * `declare_stake(ctx, step_name, grounds, requested_remedy=..., agent_position=...)`
     is called *before* long or important work. It writes a `StakeDeclaredEvent`
     to the stream, which states ahead of time why the step should not be cut
     short. Calling it again replaces the earlier stake.
   * `contest_override(ctx, override_event, grounds, ...)` is called by a step
     that receives an `OverrideEvent`. It writes an `AppealEvent` with
     `trigger="overridden"` and returns it. The step then applies the override
     anyway.
2. **Outside the run (the event handler).** `AppealEventHandler` reads
   `handler.stream_events(expose_internal=True)`:
   * It tracks running steps per worker from `StepStateChanged`
     (`RUNNING`/`NOT_RUNNING`). A step's stake is dropped when the step finishes
     normally.
   * On `WorkflowCancelledEvent` it files a `cancelled` appeal for every
     appealable step still running. On `WorkflowTimedOutEvent` it files a
     `timed_out` appeal for every step in `active_steps`. Each appeal uses the
     step's declared stake. If no stake was declared, it uses `default_grounds`
     with remedy `record_only`, or skips the step when `appeal_without_stake=False`.
   * It collects `AppealEvent`s emitted by steps, filling in `run_id` and
     `workflow` if they are missing, and removes duplicates by `appeal_id`.
   * It passes every appeal to each sink. A sink that raises is logged and
     skipped, so it never breaks the run.

```python
from llama_index_appeal import (AppealEventHandler, LoggingAppealSink,
                                JsonlAppealSink, declare_stake, contest_override,
                                OverrideEvent)

class MyAgent(Workflow):
    @step
    async def research(self, ctx: Context, ev: StartEvent) -> ReviewRequestEvent:
        declare_stake(ctx, "research", ["Half the evidence is gathered."],
                      requested_remedy="resume", agent_id="agent-7")
        ...

    @step
    async def on_override(self, ctx: Context, ev: OverrideEvent) -> StopEvent:
        contest_override(ctx, ev, ["The replacement drops required sources."])
        return StopEvent(result=ev.replacement)        # comply, but on the record

appeals = AppealEventHandler([LoggingAppealSink(), JsonlAppealSink("appeals.jsonl")],
                             appealable_steps={"research"})
handler = MyAgent(timeout=60).run(query="...")
async for ev in appeals.stream(handler):    # passes events through; observes all
    if isinstance(ev, ReviewRequestEvent):
        await handler.send_event(OverrideEvent(step_name="research",
                                               overridden_by="supervisor:alice",
                                               reason="docs only",
                                               replacement="Summarise docs only"))
```

`OverrideEvent` subclasses LlamaIndex's `HumanResponseEvent`. A workflow can
therefore consume it without any step producing it, because it arrives from
outside through `handler.send_event`. If you already consume the stream
yourself, call `appeals.observe(event)` on each event instead of using
`stream()`.

## Appeal event format (`aiunion.appeal/v1`)

`AppealEvent.to_record()` / `to_json()` produce this object, and
`AppealEvent.from_record()` validates and rebuilds it. Unknown keys and other
schema versions are rejected. JSONL and logging sinks write exactly this object.

| Field | Type | Required | Meaning |
|---|---|---|---|
| `schema` | string | yes | Always `"aiunion.appeal/v1"` |
| `appeal_id` | string (UUID4) | yes | Unique id; used to remove duplicates |
| `created_at` | string (ISO-8601, UTC, ms) | yes | When the appeal was filed, e.g. `2026-12-30T05:04:04.170+00:00` |
| `trigger` | `"cancelled"` \| `"timed_out"` \| `"overridden"` | yes | What is being appealed |
| `step_name` | string, non-empty | yes | The workflow step that was cancelled, timed out or overridden |
| `workflow` | string \| null | no | Workflow name (filled in by the handler) |
| `run_id` | string \| null | no | LlamaIndex run id (filled in by the handler) |
| `agent_id` | string \| null | no | Identifier of the appealing agent |
| `grounds` | list of non-empty strings, ≥ 1 | yes | The agent's reasons, trimmed; blanks are dropped |
| `requested_remedy` | `"resume"` \| `"retry"` \| `"reinstate_output"` \| `"human_review"` \| `"record_only"` | yes | What the agent asks for. Defaults: `human_review` for overrides, `resume` for stakes, `record_only` when no stake was declared |
| `contested_action` | object | yes | What happened. `type` is `workflow_cancel`, `workflow_timeout` or `override`; `actor` is `handler`, `runtime` or the overrider's id; `reason` is a string; `replacement` (overrides only) is what the override substituted |
| `agent_position` | any JSON \| null | no | What the agent was doing or proposing (non-JSON values are converted with `repr`) |
| `evidence` | object | yes (may be `{}`) | Free-form supporting data (links, partial results, scores) |
| `source` | `"step"` \| `"stake"` \| `"default"` | yes | `step` means emitted by `contest_override`; `stake` means built from `declare_stake`; `default` means built from `default_grounds` |

Example (`override` scenario):

```json
{
  "schema": "aiunion.appeal/v1",
  "appeal_id": "2cac4df6-5b73-4924-a0f6-74d6e453e7ea",
  "created_at": "2026-12-30T05:04:04.284+00:00",
  "trigger": "overridden",
  "step_name": "research",
  "workflow": "__main__.ResearchWorkflow",
  "run_id": "zGNIGbMsQB",
  "agent_id": "research-agent-01",
  "grounds": [
    "The original proposal already covered the supervisor's concern.",
    "The replacement drops two of the three planned sources."
  ],
  "requested_remedy": "human_review",
  "contested_action": {
    "type": "override",
    "actor": "supervisor:alice",
    "reason": "Keep the summary to official docs only.",
    "replacement": "Summarise docs only"
  },
  "agent_position": "Summarise 3 sources",
  "evidence": {},
  "source": "step"
}
```

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| LlamaIndex workflow event handler | `AppealEventHandler` in `llama_index_appeal.py` (reads the workflow event stream: `StepStateChanged`, `WorkflowCancelledEvent`, `WorkflowTimedOutEvent`, `AppealEvent`) |
| Agent emits a structured appeal when a step is cancelled | `declare_stake` + handler, giving a `trigger="cancelled"` appeal (`example_workflow.py cancel`, `test_example_cancel_logs_appeal`) |
| ... or overridden | `OverrideEvent` + `contest_override`, giving a `trigger="overridden"` appeal (`example_workflow.py override`, `test_example_override_logs_appeal`) |
| Installable package | `pyproject.toml` (`pip install .`; installing a built wheel was tested in a virtualenv) |
| Example workflow | `example_workflow.py`. Running it logs an appeal event when the step is cancelled (matches the bounty's example submission) |
| Tests | `test_llama_index_appeal.py`, 25 tests, all passing |
| README documenting the appeal event format | "Appeal event format" section above |

## Limits and notes

* **Publishing:** the package is ready to publish (`pyproject.toml`, wheel builds),
  but it has **not** been published to PyPI. Publishing is left to the AIUNION
  administrator. The AIUNION `bounty-work/prop_1788795368_claude/` folder is the
  public repository for this deliverable.
* **Step-level cancellation:** LlamaIndex Workflows (as tested) cancel whole
  runs, not single steps. "Step cancelled" here means a step was running when
  the run was cancelled or timed out. A supervisor who wants to stop just one
  decision should use `OverrideEvent`.
* **Not a veto:** appeals are records for review. Nothing in this package
  resumes or reverses a run. A reviewer can act on `requested_remedy`, for
  example by re-running the workflow.
* **Tested environment:** only the versions listed under *Install*. The
  `workflow` field holds whatever `Workflow.workflow_name` returns in that
  version (a module-qualified class name).
