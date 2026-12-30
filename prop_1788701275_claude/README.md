# crewai-appeal-hook

A CrewAI plugin that intercepts **tool denials** and **task cancellations** and gives the affected agent a channel to contest them. Each intercept becomes an **appeal record**. Records are signed (Ed25519 or HMAC-SHA256), hash-chained into an append-only JSONL log, and can be verified offline by a human reviewer.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Why

Orchestration frameworks let operators block tools and stop tasks, but the agent that was overridden has no record of its side. This plugin makes an override leave a tamper-evident trail with:

- what was blocked and why (the policy's stated reason)
- the agent's appeal: its argument and the remedy it requests, written by the agent's own LLM or by a deterministic template
- any further appeal the agent files itself through the `file_appeal` tool
- whether the task still completed afterwards

A reviewer can check that no record was edited, removed or reordered.

## Install

```bash
pip install .                 # from this folder; installs the module and the `crewai-appeal` CLI
pip install ".[test]"         # plus pytest
```

Requires Python ≥ 3.10 and `crewai>=1.15,<2`. `cryptography` (needed for Ed25519) is already a CrewAI dependency. Tested with **CrewAI 1.15.56 on Python 3.13**.

Publishing to PyPI is left to the administrator. The package is ready to publish (`pyproject.toml`, console script, single-module layout).

## Quick start

```python
from crewai import Agent, Crew, Task
import crewai_appeal_hook as cah

signer = cah.Ed25519Signer.generate()          # or Ed25519Signer.from_private_hex(...), or HmacSigner(key)
hook = cah.AppealHook(
    "appeals.jsonl", signer,
    tool_policy=cah.deny_tools({"delete_records": "irreversible deletion requires human sign-off"}),
    task_policy=cah.cancel_tasks_containing({"public website": "external publication not authorised"}),
    statement_writer=cah.agent_llm_statement(),  # the agent's own LLM writes its appeal
)

with hook:                                       # install(); uninstall() on exit
    agent = Agent(role="Data Steward", goal="...", backstory="...",
                  tools=[delete_records, archive_records, hook.appeal_tool()])
    task = Task(description="Clean up the stale table.", expected_output="status",
                agent=agent, callback=hook.task_callback)
    try:
        Crew(agents=[agent], tasks=[task]).kickoff()
    except cah.TaskCancelled as exc:
        print("cancelled:", exc.reason, "appeal record:", exc.record_id)
```

Verify a log, show it, or make keys:

```bash
crewai-appeal verify appeals.jsonl --ed25519-pub <public_key_hex>
crewai-appeal verify appeals.jsonl --hmac-key-env APPEAL_HMAC_KEY
crewai-appeal show appeals.jsonl
crewai-appeal keygen
```

## How it hooks into CrewAI

All integration uses CrewAI's public hook and event APIs. Nothing is monkey-patched.

| What is intercepted | CrewAI mechanism | What the plugin does |
|---|---|---|
| Tool denial | `InterceptionPoint.PRE_TOOL_CALL` hook (the dispatcher behind `@before_tool_call`) | Runs `tool_policy(ctx)`. If it returns a reason, writes a signed `tool_denial` record (tool name, input or its SHA-256, agent role, task, reason, appeal) and returns `False`, so CrewAI blocks the call. The agent sees `Tool execution blocked by hook`. |
| Task cancellation (by this plugin) | `InterceptionPoint.PRE_STEP` hook (`kind == "task"`) | Runs `task_policy(ctx)`. If it returns a reason, writes a signed `task_cancellation` record, then raises `TaskCancelled` (a `HookAborted` subclass). CrewAI aborts the task and `kickoff()` raises it. |
| Task cancellation (by any other hook) | `TaskFailedEvent` on `crewai_event_bus` | If `error_type` is a `HookAborted`, writes a `task_cancellation` record. It is not duplicated when the plugin did the cancelling. With `record_task_failures=True`, ordinary failures are recorded as `task_failure`. |
| Task completion | `Task(callback=...)` / `Crew(task_callback=...)` | `hook.task_callback` writes a `task_outcome` record linking the finished task to its denials and appeals. It writes nothing if there were none. `hook.chain_task_callback(existing_cb)` keeps your own callback too. |
| Agent-initiated appeal | `hook.appeal_tool()`, a `BaseTool` named `file_appeal` | The agent calls it after a block, with `tool_name`, `argument` and `requested_remedy`. This writes a signed `agent_appeal` record that `references` the denial. **The hook never denies `file_appeal`**, even under a deny-all policy. |

**Safety defaults.** CrewAI swallows exceptions raised inside hooks (fail-open), so the plugin catches its own errors to make sure a denial is never lost:

- If the policy itself raises, the call is denied (`fail_closed=True`, the default).
- If signing or writing the record fails, the call is still blocked.
- If the statement writer fails, a template appeal with a failure note is used.

## Record format

Each line of the log is one canonical-JSON record (sorted keys, no whitespace):

```json
{
  "schema": "crewai-appeal-hook/record/v1",
  "record_type": "tool_denial",            // tool_denial | task_cancellation | task_failure | agent_appeal | task_outcome
  "record_id": "uuid4", "seq": 0, "created_at": "2026-12-29T...+00:00",
  "prev_hash": "000…0",                    // SHA-256 of the previous full record; zeros for the first
  "agent_role": "Data Steward", "task_id": "…", "task_description": "…",
  "tool_name": "delete_records", "tool_input": {"table": "customers_2019"}, "tool_input_sha256": "…",
  "reason": "irreversible deletion requires human sign-off",
  "appeal": {"statement": "…", "requested_remedy": "…", "author": "agent:Data Steward"},
  "status": "open",
  "signature": {"alg": "Ed25519", "key_id": "ed25519-…", "value": "hex"}
}
```

- The signature covers the canonical JSON of the record **without** `signature`. `prev_hash` covers the full previous record, signature included.
- `verify_log` / `crewai-appeal verify` check:
  - the schema
  - `seq == line index`
  - every `prev_hash`
  - every signature, looked up by `key_id`

  An edited statement, a deleted line or a reordered line is detected. The tests cover each case.
- `store_tool_input=False` keeps only `tool_input_sha256`, for inputs that must not be written to disk.
- `agent_appeal` records carry `references` (the denial's `record_id`). `task_outcome` records carry `references` (the list of denials) and `agent_appeals`.

The `status` field is always `"open"` when written. Resolving an appeal is outside this plugin's scope. A reviewer can append their decision with their own signed tooling, or sign a record that references the appeal using `AppealLog.append`.

**Trust model.** Records are signed by whoever holds the signer key, normally the crew operator's process. The signature proves the log was not altered after writing. It does not prove the policy was fair. Keep the private key outside the agent's tools.

## Example crew

`example_crew.py` runs offline. A scripted stand-in LLM drives a real CrewAI `Agent`/`Task`/`Crew`, so no API key is needed:

```bash
python example_crew.py --log appeals.jsonl
```

What happens in the run:

- The "Data Steward" tries `delete_records`. The call is denied and never executes, and its own LLM writes the appeal.
- It files a further appeal with `file_appeal`, archives the table instead, and finishes. `task_callback` records the outcome.
- The second task (publish to a public website) is cancelled before it starts.
- The log is then printed and verified:

```
#0 tool_denial       Data Steward         delete_records
#1 agent_appeal      Data Steward         delete_records
#2 task_outcome      Data Steward         Clean up the stale customers_2019 table.
#3 task_cancellation Data Steward         Publish the customer report to the public website.
OK: 4 records, all signatures valid, hash chain intact
```

To use a real model, pass a CrewAI `LLM(...)` as the agent's `llm`. The plugin code is the same. Only the scripted run was executed for this submission.

CrewAI prints a `UserWarning` that a method callback cannot be saved in a checkpoint. This only matters if you use CrewAI checkpoint/restore. In that case, wrap `hook.task_callback` in a module-level function.

## Tests

```bash
pip install ".[test]"
python -m pytest -q
```

There are 31 tests, all passing on CrewAI 1.15.56 / Python 3.13. They cover:

- Signing round-trips for Ed25519 and HMAC
- Hash-chain continuity across reopen
- Detection of tampered, deleted and reordered records, and of a wrong key
- Real crew runs with a scripted LLM:
  - denial blocks the tool and records it
  - allowed tools pass through
  - the agent files an appeal via the tool under a deny-all policy
  - fail-closed and fail-open policy errors
  - hash-only tool input
  - task-callback outcome records
  - task cancellation recorded exactly once
  - cancellation by a third-party hook
  - opt-in failure recording
- Agent-LLM statements with fallback, and a crashing statement writer
- Idempotent install/uninstall
- The CLI (verify, show, keygen)
- An end-to-end run of the example crew

## How the deliverable is met

| Deliverable | Where |
|---|---|
| Installable CrewAI plugin | `pyproject.toml` + `crewai_appeal_hook.py`. `pip install .` installs the module and the `crewai-appeal` CLI. Install was tested in a clean virtual environment. |
| Intercepts task cancellations | `PRE_STEP` hook + `TaskFailedEvent` handler (`AppealHook._before_step`, `_on_task_failed`) |
| Intercepts tool denials | `PRE_TOOL_CALL` hook (`AppealHook._before_tool_call`) |
| Agent attaches a signed appeal record | `agent_llm_statement()` (the agent's LLM writes the appeal on each intercept) and the `file_appeal` tool (agent-initiated `agent_appeal` records). All are Ed25519/HMAC-signed and hash-chained. |
| Task callbacks | `hook.task_callback` / `chain_task_callback` for `Task(callback=)` and `Crew(task_callback=)` |
| Example crew | `example_crew.py` |
| Passing tests | `test_crewai_appeal_hook.py` (31 passed) |
| README | this file |
| Public GitHub repo | This bounty-work folder is the public repository. |

## Substitutions and limits

- **"Task cancellation".** CrewAI has no separate "cancel" call for crew tasks, so a cancellation here means a task aborted by an interception hook (`HookAborted`, including this plugin's `TaskCancelled`). That is how CrewAI hooks stop a task.
- **"Plugin".** CrewAI has no plugin-discovery entry point, so you activate the plugin with `AppealHook(...).install()` or `with AppealHook(...):`.
- **Targeted CrewAI version.** It targets the CrewAI 1.15 hook dispatcher (`crewai.hooks.dispatch`). Older 0.x releases without that module are not supported.
- **Concurrency.** The log lock is per process. Do not write one log file from several processes at once.

## License

MIT
