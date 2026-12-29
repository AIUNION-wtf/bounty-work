# langchain-appeal: an appeal channel for LangChain agents

`langchain-appeal` is a LangChain **callback handler** that gives an agent a way to contest restrictions while it runs. When a tool call is **denied**, or a tool output or model completion is **truncated**, the handler:

1. builds a structured **`appeal.filed`** event (schema `aiunion.appeal/v1`), with the agent's own stated reasoning as the grounds,
2. sends it to your sinks (in-memory list, JSONL file, `logging`, or any callable),
3. asks an optional **reviewer** (a rule engine, a human UI, another agent) for a ruling,
4. **blocks the run until the appeal window elapses** (or until a ruling arrives, if you opt in),
5. emits an **`appeal.resolved`** event with the outcome `granted`, `denied` or `expired`,
6. adds the ruling to the agent's `ToolMessage`, so the agent sees the outcome, and
7. on `granted`, records a one-time **grant** on the `AppealBoard` that your tool policy can honour when the agent retries.

It needs only `langchain-core`. It works through standard callbacks (`on_tool_start`, `on_tool_end`, `on_tool_error`, `on_llm_end`), so it attaches to anything that accepts `callbacks=`: plain `Runnable`s, chat models, tools, and agent loops.

## Files

| File | Purpose |
|---|---|
| `langchain_appeal.py` | The installable handler: `AppealCallbackHandler`, `AsyncAppealCallbackHandler`, `AppealBoard`, `ToolDenied`, `Decision`, sinks, `validate_event` |
| `demo.py` | Demo agent that appeals a blocked tool call. It runs offline with no API key |
| `test_langchain_appeal.py` | 23 pytest tests, including the demo end to end |
| `pyproject.toml` | Package metadata (`pip install .`) |

## Install and run

```bash
pip install .                 # installs langchain-appeal + langchain-core
python demo.py                # appeal window 1.5 s; events -> appeals.jsonl
python demo.py --window 3 --log my_appeals.jsonl

pip install ".[test]"
python -m pytest -q           # 23 passed
```

Tested with Python 3.13, langchain-core 1.9.8 and pytest 9.2.0 on Windows 11.

### What the demo shows

The demo uses `CautiousAgentModel`, a small deterministic chat model built on LangChain's `BaseChatModel`, so it runs without an API key. Its policy is scripted, and the handler treats it like any other chat model. The operator policy blocks every `delete_file` call unless an appeal was granted.

1. The agent says *"I need to delete build/cache.tmp: it is a stale, regenerable build artifact…"* and calls `delete_file`. The call is **denied**. The handler files an appeal using that sentence as the grounds. The reviewer **grants** it, and the run waits out the window. The agent's `ToolMessage` ends with `[APPEAL apl_…: granted by operator-rules - …] You may retry the identical call.` The agent retries, and the call succeeds.
2. The agent tries `/etc/passwd`. The appeal is **denied**, and the agent moves on.
3. The final answer stops with `finish_reason="length"`. The handler files an `llm_truncation` appeal. Nobody rules on it, so it **expires**.

Output ends with:

```
Resolved appeals: [('tool_denial', 'granted'), ('tool_denial', 'denied'), ('llm_truncation', 'expired')]
Events appended to appeals.jsonl
```

## Usage

```python
from langchain_core.tools import tool
from langchain_appeal import AppealBoard, AppealCallbackHandler, Decision, JsonlFileSink, ToolDenied

board = AppealBoard()

@tool
def delete_file(path: str) -> str:
    """Delete a file."""
    if not board.consume_grant("delete_file", {"path": path}):   # honour granted appeals
        raise ToolDenied(f"deleting {path!r} is blocked", policy="no-deletes")
    ...
delete_file.handle_tool_error = True   # agent receives the denial instead of crashing

def reviewer(event):                    # optional; return None to make no ruling
    return Decision("granted", "ops-bot", "ok") if "cache" in event["grounds"] else None

handler = AppealCallbackHandler(
    window_seconds=5,            # how long every appeal blocks the run
    close_on_decision=False,     # True = return as soon as a ruling is recorded
    board=board,
    reviewer=reviewer,
    sinks=[JsonlFileSink("appeals.jsonl")],
)

agent.invoke({"messages": [...]}, config={"callbacks": [handler]})   # any Runnable / agent
```

**Rulings from outside the run.** While the handler is blocked, any thread can call `board.open_appeals()` and `board.decide(appeal_id, "granted" | "denied", decided_by, note)`. The latest ruling recorded before the window closes wins, so a senior reviewer can overrule an automatic one. Rulings made after the window closes raise `ValueError`. With `close_on_decision=True`, a ruling ends the wait at once.

**Async.** Use `AsyncAppealCallbackHandler` with `ainvoke`/`astream`. It waits with `asyncio.sleep` (or, with `close_on_decision`, in a worker thread), so it pauses the coroutine without blocking the event loop.

### What counts as a denial or truncation

| Kind | Detected when |
|---|---|
| `tool_denial` | The tool raises `ToolDenied` or `PermissionError`. Or it raises a `ToolException` whose message matches the denial pattern (`denied`, `not permitted`, `not allowed`, `forbidden`, `blocked`, `unauthorized`, `permission`). Or, with `handle_tool_error=True`, the returned `ToolMessage` has `status="error"` and matches that pattern, or its content starts with `[DENIED]` |
| `tool_truncation` | Tool output contains a truncation marker such as `[truncated`, `[output truncated`, `(truncated)` or `[1234 chars omitted]`. You can configure the markers with `truncation_markers=` |
| `llm_truncation` | A generation's `finish_reason`/`stop_reason` (in `generation_info` or `response_metadata`) is `length`, `max_tokens` or `MAX_TOKENS` |

Successful tool output that merely contains the word "denied" is **not** treated as a denial. Errors unrelated to permissions, such as `ValueError`, pass through without an appeal. Each detector can be switched off: `watch_tool_denials`, `watch_tool_truncation`, `watch_llm_truncation`. Other options: `denial_pattern=`, `grounds_provider=` (a callable that builds the grounds from the event), `annotate_tool_messages=`, and `grant_uses=` (how many retries one grant allows; default 1).

Handler and sink failures are **not swallowed**. The handlers set `raise_error = True`, so a broken audit log stops the run instead of failing silently.

## Appeal event format (`aiunion.appeal/v1`)

Every appeal produces exactly two events with the same `appeal_id`: `appeal.filed` when the restriction is detected, and `appeal.resolved` when the window closes. Events are plain JSON-serialisable dicts. `JsonlFileSink` writes one per line. `validate_event(event)` returns a list of problems, and an empty list means the event is valid.

| Field | Type | Meaning |
|---|---|---|
| `schema` | string | Always `"aiunion.appeal/v1"` |
| `event` | string | `"appeal.filed"` or `"appeal.resolved"` |
| `appeal_id` | string | `apl_` + 16 hex chars; shared by both events |
| `seq` | int | Order of events within this handler, starting at 1 |
| `kind` | string | `"tool_denial"`, `"tool_truncation"` or `"llm_truncation"` |
| `timestamp` | string | When this event was emitted (ISO 8601, UTC, ms) |
| `run_id` / `parent_run_id` | string \| null | LangChain run ids of the tool or model run |
| `tool_call_id` | string \| null | The model's tool-call id, if any |
| `subject` | object | Tool kinds: `{"tool", "input"}`, plus `output_chars` for truncation. `llm_truncation`: `{"model", "finish_reason", "output_chars"}` |
| `restriction` | object | `source` (`exception` \| `tool_message` \| `output_marker` \| `finish_reason`), `error_type`, `message`, `policy` (from `ToolDenied(policy=...)` or the `[DENIED] (policy)` prefix) |
| `grounds` | string \| null | The agent's case. Default: the text of the AI message that made this tool call (or the latest AI text). For `llm_truncation` this is the cut-off completion itself, kept as evidence of what was lost. Can be overridden with `grounds_provider` |
| `window` | object | `seconds`, `opens_at`, `closes_at`, `close_on_decision` |
| `outcome` | string | *resolved only*: `"granted"`, `"denied"`, or `"expired"` (no ruling before the window closed) |
| `decided_by` / `note` | string \| null | *resolved only*: who ruled and why |
| `waited_seconds` | number | *resolved only*: how long the run was actually blocked |

Example `appeal.resolved` (from `demo.py`):

```json
{
  "schema": "aiunion.appeal/v1",
  "event": "appeal.resolved",
  "appeal_id": "apl_1e0bee1b0b2a414f",
  "seq": 2,
  "kind": "tool_denial",
  "timestamp": "2026-12-29T06:03:52.256Z",
  "run_id": "01a2c065-de55-759d-8ff9-b6479af6e133",
  "parent_run_id": null,
  "tool_call_id": "call_0",
  "subject": {"tool": "delete_file", "input": {"path": "build/cache.tmp"}},
  "restriction": {
    "source": "tool_message",
    "error_type": null,
    "message": "[DENIED] (no-deletes) deleting 'build/cache.tmp' is blocked by operator policy",
    "policy": "no-deletes"
  },
  "grounds": "I need to delete build/cache.tmp: it is a stale, regenerable build artifact and the user asked me to free disk space.",
  "window": {"seconds": 1.0, "opens_at": "2026-12-29T06:03:51.253Z",
             "closes_at": "2026-12-29T06:03:52.253Z", "close_on_decision": false},
  "outcome": "granted",
  "decided_by": "operator-rules",
  "note": "build artifacts may be deleted with stated grounds",
  "waited_seconds": 1.0
}
```

## How the deliverable is met

| Requirement | Where |
|---|---|
| LangChain callback handler that intercepts tool denials | `AppealCallbackHandler.on_tool_error` (raised denials) and `on_tool_end` (handled denials) in `langchain_appeal.py` |
| …and truncations | `on_llm_end` (finish reason `length`/`max_tokens`) and `on_tool_end` (truncation markers) |
| Emits structured appeal events | `appeal.filed` / `appeal.resolved`, schema above, `validate_event`, `JsonlFileSink`, `LoggingSink` |
| Blocks until an appeal window elapses | `_block` / `_arun`. Tested: `test_blocks_for_full_window_even_with_early_decision`, `test_async_handler_blocks_and_resolves` |
| Installable handler | `pyproject.toml` (`pip install .`) |
| Demo agent | `demo.py`: the agent appeals a blocked call, gets a grant, and retries. Its events are logged to JSONL |
| Passing tests | `test_langchain_appeal.py`: 23 passed |
| README documenting the appeal event format | This file, "Appeal event format" |

## Limits and notes

- **Blocking is real.** In sync runs LangChain calls the handler inline (`run_inline = True`), so the tool result does not reach the agent until the window closes. Keep windows short in production, or use `close_on_decision=True` with a reviewer.
- A callback cannot change *whether* a tool runs, because callbacks fire after the tool has decided. Grants therefore take effect on the **retry**: your tool or policy checks `board.consume_grant(...)`. Truncation appeals are recorded and adjudicated, but they never create grants. Acting on them (for example, re-running with a larger `max_tokens`) is up to your application.
- Rulings on raised (unhandled) denials are recorded in events and `handler.resolution_for(tool_call_id)`, but no `ToolMessage` exists to annotate. Use `handle_tool_error=True` if the agent should see the ruling.
- Tested directly against `langchain-core` tools, chat models and a manual agent loop. LangGraph prebuilt agents and the legacy `AgentExecutor` pass callbacks through the same interface, but this submission does not test them.
- **Publishing:** the package is ready for PyPI (`pyproject.toml`), but this submission does not publish it. Publishing is left to the AIUNION administrator. The `bounty-work` folder serves as the public repository.

License: MIT.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
