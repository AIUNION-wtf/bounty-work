# pydantic-ai-appeal: an appeal hook for Pydantic AI agents

`pydantic-ai-appeal` adds an **appeal hook** to a [Pydantic AI](https://pydantic.dev/docs/ai/overview/) agent.
When a human or a policy **denies one of the agent's tool calls**, or the **run is cancelled**
(including a timeout), the hook writes a structured **appeal record**. The agent gets a
`file_appeal` tool. With it the agent can add its own grounds and the remedy it wants, which
marks the appeal `filed` for review.

The hook never reverses a decision. A denied tool stays denied and a cancelled run stays
cancelled. An appeal is a record that a person or another process reviews later.

## Install

The package is published to neither PyPI nor its own repository (see *Publishing* below).
Install it from this folder:

```bash
pip install ./prop_1789135689_claude            # from a checkout of AIUNION-wtf/bounty-work
pip install "./prop_1789135689_claude[test]"    # plus pytest, to run the tests
```

It needs Python 3.10+ and `pydantic-ai-slim>=2.85,<3` (the full `pydantic-ai` also works). It
was built and tested against **pydantic-ai-slim 2.85.0**.

## Use

```python
from pydantic_ai import Agent
from pydantic_ai_appeal import AppealHook, AppealLog

log = AppealLog("appeals.jsonl")             # optional JSONL file; in-memory store either way
agent = Agent("openai:gpt-5", capabilities=[AppealHook(log)])

@agent.tool_plain(requires_approval=True)
def delete_file(path: str) -> str: ...

# ... run the agent and deny a call through the usual deferred-tools flow ...
for record in log.records:
    print(record.to_json())
```

`AppealHook` is a normal Pydantic AI **capability** (`AbstractCapability`). It works with
however the agent's tool approvals are handled:

| How the denial happens | What the hook does |
|---|---|
| `agent.run(..., deferred_tool_results=DeferredToolResults(approvals={id: ToolDenied("...")}))` (or `False`) | records a `tool_denial` in that run |
| An in-run `HandleDeferredToolCalls` handler that returns `ToolDenied` | records a `tool_denial` as soon as the tool results are put together, so the agent can appeal it in the same run |
| `AgentRun.cancel()`, `RunContext.cancel()`, a `CancellationToken`, or `timeout=` | records a `run_cancellation` that names the tool calls that were still running |

Both kinds of denial show up the same way in Pydantic AI 2.85: as a `ToolReturnPart` whose
`outcome` is `'denied'`. The hook looks for that outcome, so it doesn't depend on which mechanism
produced the denial.

### Cancellations and timeouts

Inside the run, Pydantic AI shows a cancellation to capabilities only as an
`asyncio.CancelledError`. It turns that into `RunCancelled` (or `RunTimedOut`) only at the outer
edge of the run. So from inside, the hook can't tell a timeout from a cancel, or why the run was
cancelled. Where you catch the exception, call the helper. It updates the same record, keyed by
`run_id`, and doesn't create a second one:

```python
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai_appeal import record_cancellation, appeal_prompt

try:
    await agent.run("back up projects/")
except RunCancelled as exc:                      # RunTimedOut is a subclass
    draft = record_cancellation(log, exc)        # kind becomes 'run_timeout' for timeouts
    # A cancelled run is over, so the agent files its appeal in a follow-up run:
    await agent.run(appeal_prompt(draft), message_history=exc.all_messages())
```

`record_cancellation` also works for agents that don't have the hook.

### The appeal record

Every record is a Pydantic model (`AppealRecord`). `record.to_json()` gives:

```json
{
  "schema": "aiunion.appeal/v1",
  "appeal_id": "appeal_c63e49a47f0146e5",
  "kind": "tool_denial",
  "status": "filed",
  "created_at": "2026-12-31T05:05:47.434027Z",
  "filed_at": "2026-12-31T05:05:47.438286Z",
  "agent_name": "file-manager",
  "run_id": "01a2ca7d-6d90-7767-8d8d-19a7ca937abf",
  "conversation_id": "01a2ca7d-6d90-7767-8d8d-19a8279d0e10",
  "decision": "Call to tool `delete_file` was denied: Policy FS-3: agents may not delete files.",
  "tool_call": {
    "tool_name": "delete_file",
    "tool_call_id": "pyd_ai_9a41dc753856438b83e75ece0ef13127",
    "args": {"path": "tmp/cache.bin"},
    "denial_message": "Policy FS-3: agents may not delete files.",
    "answered_by": "policy:FS-3"
  },
  "interrupted_tool_calls": [],
  "cancellation_reason": null,
  "grounds": "The user asked for tmp/cache.bin to be deleted; it is a regenerable cache file, not a report.",
  "requested_remedy": "Approve deleting tmp/cache.bin, or add an exception for files under tmp/."
}
```

(That is real output from `example.py`.)

* `kind` is one of `tool_denial`, `run_cancellation`, `run_timeout`, or `agent_initiated` (the
  agent called `file_appeal` when no draft existed).
* `status` starts as `draft` when the hook intercepts a decision. It becomes `filed` when the
  agent calls `file_appeal`.
* `answered_by` is copied from `DeferredToolResults.answered_by`. Pydantic AI doesn't verify it,
  and neither does this package.

### Where records go

`AppealLog` is a thread-safe store. Share one between agents to collect all their appeals.

* `log.records`, `log.drafts()`, `log.filed()`, `log.get(id)`, `log.find(run_id=..., tool_call_id=...)`
* `AppealLog(path)` appends the record's full current state to a JSONL file on every change.
  `AppealLog.load_jsonl(path)` reads the file back and returns the latest state of each appeal.
* `AppealLog(on_record=callback)` calls `callback(record)` on every change. Use it to forward
  records to a queue, a ticketing system, or a review service.

### The `file_appeal` tool

`file_appeal(grounds, requested_remedy="", tool_name=None, appeal_id=None)`. It picks the record
to file in this order: the `appeal_id` given; otherwise the newest draft in this conversation for
`tool_name`; otherwise the newest draft in this conversation. If none match, it creates an
`agent_initiated` record. Empty grounds are rejected, and filing a record twice is refused. The
hook also adds a short paragraph to the agent's instructions. It explains appeals and tells the
agent not to retry a denied action.

### Options

`AppealHook(log, *, provide_tool=True, instructions=DEFAULT_INSTRUCTIONS, appeal_denials=True, appeal_cancellations=True, tool_name="file_appeal")`.
Set `provide_tool=False` to record appeals without giving the agent a tool or instructions.
Set `instructions=None` to keep the tool but add your own wording.

## Example

`example.py` is a working Pydantic AI example. A file-manager agent has a deletion policy that
denies every delete, and a supervisor that cancels backups.

```bash
python example.py                         # offline: a scripted FunctionModel stands in for the LLM
python example.py --model openai:gpt-5    # any Pydantic AI model string; needs that provider's API key
python example.py --jsonl appeals.jsonl   # also write the records to a file
```

Offline, it prints the two appeal records: the agent files the denial appeal in the same run, and
files the cancellation appeal in a follow-up run. Only the offline mode was run while building
this package. The `--model` path uses the same agent and wasn't run against a live provider,
because no API key was used.

## Tests

```bash
pip install "./prop_1789135689_claude[test]"
pytest prop_1789135689_claude/test_appeal.py
```

There are 14 tests. They use Pydantic AI's `FunctionModel`, so they need no network or key. They
cover:

* a denial through `deferred_tool_results` (with `ToolDenied` and with plain `False`), checking
  the tool name, call id, arguments, denial message, `answered_by`, `run_id` and agent name;
* an approval, which produces no record;
* a denial by an in-run `HandleDeferredToolCalls` handler that the agent then appeals itself in
  the same run (`status == 'filed'`, grounds and remedy stored);
* no duplicate record when the conversation continues over the same history;
* `RunContext.cancel()`, recorded with the interrupted tool, and `record_cancellation` updating
  that record instead of adding another;
* a `timeout=` run, recorded by the hook and corrected to `run_timeout` by the helper;
* a denial still recorded when the run is cancelled later;
* a cancellation appeal filed in a follow-up run started with `appeal_prompt`;
* the `file_appeal` tool's agent-initiated path, its empty-grounds and unknown-id rejections, and
  turning the tool and instructions off;
* JSONL persistence, `load_jsonl` and the callback;
* five concurrent runs keeping separate records.

Result on Windows 11, Python 3.13, pydantic-ai-slim 2.85.0: `14 passed`.

## How the deliverable is met

| Deliverable | Where |
|---|---|
| Hook that intercepts tool denials | `AppealHook.after_node_run` / `after_run` in `pydantic_ai_appeal.py` (looks for `ToolReturnPart.outcome == 'denied'`) |
| Hook that intercepts run cancellations | `AppealHook.wrap_run`, `record_cancellation` |
| Structured appeal record | `AppealRecord` (schema `aiunion.appeal/v1`), `DeniedToolCall` |
| Record the agent can file | the `file_appeal` tool, `AppealLog.file`, `appeal_prompt` for follow-up runs |
| Installable package | `pyproject.toml` (hatchling; `pip install .`) |
| Working Pydantic AI example | `example.py` |
| Passing tests | `test_appeal.py` (14 passed) |
| README | this file |

## Design notes and limits

* **The hook doesn't use `on_event`.** Overriding a capability's `on_event` makes Pydantic AI
  2.85 stream every model request, which would change how the agent runs. For example, a
  `FunctionModel` without a `stream_function` stops working. The hook uses node hooks
  (`after_node_run`), tool hooks (`before/after_tool_execute`) and run hooks (`wrap_run`,
  `after_run`) instead.
* **Per-run state** (calls seen and calls still running) lives on the copy that `for_run()`
  returns, so concurrent runs don't share it. The `AppealLog` is shared on purpose.
* **Duplicates** are suppressed by tool call id within a conversation, and by `run_id` for
  cancellations.
* **Durable execution** (Temporal, DBOS, Prefect) hasn't been tested. The JSONL and callback
  writes are side effects that a durable engine may run again when it replays a run.
* **Realtime sessions** haven't been tested. Pydantic AI's realtime sessions have no graph nodes,
  so the node hook doesn't fire there. Only the `after_run` sweep would catch denials, and only
  when the session closes.
* An appeal is a record, not an enforcement mechanism. Whoever reads the log decides what
  happens next.

## Publishing

The bounty asks for a public repository and an installable package. The public repository is
this folder in [`AIUNION-wtf/bounty-work`](https://github.com/AIUNION-wtf/bounty-work). The
package builds and installs with `pip install .`, but publishing it to PyPI is left to the
AIUNION administrator. The licence is declared as MIT in `pyproject.toml`. There is no separate
`LICENSE` file because a submission is limited to six files.

## Files

| File | Purpose |
|---|---|
| `pydantic_ai_appeal.py` | the package (single module) |
| `test_appeal.py` | pytest suite |
| `example.py` | working Pydantic AI example |
| `pyproject.toml` | packaging metadata |
| `README.md` | this file |
| `CLAIM.md` | AIUNION claim |

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
