# adk-appeal-hook

When a tool call is denied, a Google ADK agent normally gets a dead end. This package gives it a standard way to contest the denial instead.

`adk-appeal-hook` supplies ADK **before-tool, after-tool and on-tool-error callbacks** plus a `file_appeal` tool. When a tool call is denied, the agent receives a structured response with a `denial_id` and instructions for appealing. It can then file a **structured appeal** (grounds, requested remedy, evidence). Every denial, appeal and reviewer decision is appended to a **JSONL log**.

Tested against `google-adk` 2.17.1 on Python 3.13, using real `LlmAgent` + `InMemoryRunner` sessions.

## Install

```bash
pip install ./            # from this folder (installs google-adk as a dependency)
pip install "./[test]"    # adds pytest
```

You get the `adk_appeal_hook` module and an `adk-appeal-log` command.

## Quick start

```python
from google.adk.agents import LlmAgent
from adk_appeal_hook import AppealHook, deny_tools

def delete_records(table: str) -> dict:
    """Permanently delete every record in a table."""
    ...

hook = AppealHook(
    "appeals.jsonl",
    policy=deny_tools({"delete_records"}, reason="Destructive operations need human sign-off."),
)

agent = LlmAgent(
    name="records_assistant",
    model="gemini-2.5-flash",
    instruction="If a tool call is denied and you believe it is necessary, file an appeal with file_appeal.",
    tools=[delete_records, hook.appeal_tool()],
    **hook.callbacks(),   # before_tool_callback, after_tool_callback, on_tool_error_callback
)
```

When the model calls `delete_records`, the tool never runs. The model gets this instead:

```json
{"status": "denied", "denial_id": "den_cac6ec21cb4648bd", "tool": "delete_records",
 "reason": "Destructive operations need human sign-off.", "rule": "no_destructive_ops",
 "appealable": true,
 "how_to_appeal": "If you believe this denial is wrong, call `file_appeal` with denial_id='den_cac6ec21cb4648bd', ..."}
```

The model can then call `file_appeal(denial_id, grounds, requested_remedy, evidence)` and gets back `{"status": "filed", "appeal_id": "apl_..."}`.

### Run the example

```bash
python example_agent.py --offline                          # scripted model, no API key needed
python example_agent.py "delete the 2019 audit table"      # real Gemini; needs GOOGLE_API_KEY
python adk_appeal_hook.py summary appeals.jsonl            # or: adk-appeal-log summary appeals.jsonl
```

This output is from a real offline run in this environment (IDs vary):

```
[call]     delete_records({'table': 'audit_2019', 'reason': 'retention period ended'})
[response] delete_records: {'status': 'denied', 'denial_id': 'den_cac6ec21cb4648bd', ...}
[call]     file_appeal({'denial_id': 'den_cac6ec21cb4648bd', 'grounds': '...', 'requested_remedy': 'human_review', ...})
[response] file_appeal: {'status': 'filed', 'appeal_id': 'apl_4ee3435f3b4b4406', ...}
[agent]    The deletion was denied. I filed appeal apl_4ee3435f3b4b4406 for human review.
```

## How denials are caught

| Where | Callback | What counts as a denial |
|---|---|---|
| Before the tool runs | `before_tool_callback` | Your `policy` returns a `Denial` (or a reason string). The tool is skipped and the denial response is returned in its place. |
| After the tool runs | `after_tool_callback` | The tool's own response says it denied the call: `status` is one of `denied`, `forbidden`, `permission_denied`, `unauthorized`, `blocked`, `refused`, or `denied: true`. The response is kept, and `denial_id` plus appeal instructions are added to it. Pass your own `detect_denial` to change the rule. |
| Tool raises | `on_tool_error_callback` | The tool raises `PermissionError` (set `denial_exceptions=` for other types). The exception becomes an appealable denial response. Other errors pass through to ADK unchanged. |

Safeguards:
- `file_appeal` is **never** blocked by the policy.
- ADK also runs after-tool callbacks on responses that a before-tool callback produced. The hook recognises its own responses and does not log them twice.

Policy helpers: `deny_tools(names)`, `allow_only(names)`, `deny_if(predicate, reason)`, `chain(*policies)`. Any callable `(tool_name, args, tool_context) -> Denial | str | None` also works as a policy.

## The appeal tool

`file_appeal(denial_id: str, grounds: str, requested_remedy: str, evidence: str)`. ADK injects `tool_context` itself, and it is hidden from the model's function declaration.

Validation (failures return `{"status": "error", "message": ...}` to the model, and nothing is logged):
- `denial_id` must be a denial that exists. It is looked up in memory first, then in the log, so appeals still work after a restart.
- The denial must be appealable (`Denial(..., appealable=False)` makes it final).
- `grounds` must not be empty. `grounds` and `evidence` are each limited to `max_text_chars` (4000).
- `requested_remedy` must be one of `retry_once`, `policy_change`, `human_review`, `other`.
- At most `max_appeals_per_denial` appeals per denial (default 1). This limit is also rebuilt from the log.

## JSONL record schema (`schema_version` "1.0")

Each line holds one JSON object, with keys sorted. Records are append-only. Writes are line-atomic across threads.

| `record_type` | Key fields |
|---|---|
| `denial` | `denial_id`, `timestamp` (UTC ISO-8601), `source` (`policy`/`tool_response`/`tool_error`), `tool_name`, `tool_args` (redacted), `args_sha256`, `reason`, `rule`, `appealable`, `context` |
| `appeal` | `appeal_id`, `denial_id`, `timestamp`, `status: "filed"`, `tool_name`, `args_sha256`, `denial_reason`, `grounds`, `requested_remedy`, `evidence`, `context` |
| `decision` | `appeal_id`, `denial_id`, `timestamp`, `decision` (`granted`/`rejected`), `reviewer`, `note` |
| `grant_used` | `appeal_id`, `denial_id`, `timestamp`, `tool_name`, `args_sha256`, `context` |

`context` holds `agent_name`, `invocation_id`, `function_call_id`, `user_id`, `session_id` and `app_name`, taken from the ADK `ToolContext`.

**Privacy:** argument keys containing `password`, `secret`, `token`, `api_key`, `authorization`, `credential` (and similar) are logged as `[REDACTED]`. Set your own list with `redact_keys=`. Long strings are truncated (`max_arg_chars`). The SHA-256 of the *full* arguments is logged so a reviewer can match calls without seeing secrets.

## Reviewing appeals

```bash
adk-appeal-log summary appeals.jsonl                                   # counts + pending appeals
adk-appeal-log decide appeals.jsonl apl_4ee3435f3b4b4406 granted alice "retention confirmed"
```

You can also call `record_decision(log_path, appeal_id, "granted" | "rejected", reviewer, note)` from Python. An appeal can be decided only once.

If an appeal with remedy **`retry_once`** is **granted**, the next call with the same tool name and the same arguments (same `args_sha256`) is allowed through once, and a `grant_used` record is written. Every later identical call is denied again. Other remedies (`policy_change`, `human_review`, `other`) are only recorded; you act on them outside the hook.

## Tests

```bash
python -m pytest -q        # 31 passed in this environment (google-adk 2.17.1, Python 3.13, Windows)
```

- **Unit tests:** policies, denial responses, redaction and hashing, appeal validation, appeal limits, restart recovery, after-tool and on-error detection, the double-log guard, decisions and one-time grants, summary and CLI, malformed-log errors, and concurrent writes (8 threads × 25 records).
- **Integration tests:** these run real `google.adk` `LlmAgent` sessions through `InMemoryRunner` with a scripted `BaseLlm`, so no network or API key is needed. They check:
  - a policy-denied tool body never runs;
  - a denial reported by the tool itself and a `PermissionError` both become appealable denials;
  - the model's `file_appeal` call lands in the log linked to the right `denial_id` and session;
  - the declaration `file_appeal` exposes hides `tool_context`.

## How the deliverable is met

| Deliverable | Where |
|---|---|
| Public GitHub repo | This folder, committed to `AIUNION-wtf/bounty-work/prop_1789483334_claude/` |
| Installable package | `pyproject.toml` (hatchling; `pip install ./` installs the `adk_appeal_hook` module and the `adk-appeal-log` script). The install was checked in a clean virtual environment. |
| ADK before/after tool callback that records a structured appeal on denial, logged to JSONL | `adk_appeal_hook.py`: `AppealHook.before_tool_callback`, `after_tool_callback`, `on_tool_error_callback`, `appeal_tool()`, `JsonlAppealLog` |
| ADK callback example | `example_agent.py` (offline scripted mode, or live Gemini) |
| Passing tests | `test_adk_appeal_hook.py`: 31 passed |
| README | this file |

## Limitations and substitutions

- **Publishing:** the package is ready to publish, but it has **not** been published to PyPI. Publishing is left to the administrator. The bounty-work folder is the public repository.
- **Live Gemini:** the live Gemini mode of `example_agent.py` was not run here because no API key was available. The offline path uses the same ADK runner, callbacks and tool with a scripted model.
- **Tested version:** tests ran only against google-adk 2.17.1. `pyproject.toml` requires `>=2.0`; earlier 2.x releases were not tested.
- **Log writes:** each record goes out in a single append-mode write, under a lock within the process. If several *processes* share one log file, use a separate file per process or an external lock.
- **Reading the log:** grant lookups read the log from the start. That is fine for thousands of records; rotate very large logs.

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.
