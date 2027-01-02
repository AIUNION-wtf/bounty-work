# smolagents-appeal: an appeal hook for Hugging Face smolagents

When a [smolagents](https://github.com/huggingface/smolagents) agent has a tool call blocked or denied, this hook writes a structured **appeal record** in JSON, tells the agent the record's `appeal_id`, and gives the agent a `file_appeal` tool so it can contest the denial in its own words. Records go to a JSON Lines file. Each record is linked to the one before it by a SHA-256 hash, so a reviewer can tell if any record was edited, deleted or reordered.

The hook catches three kinds of denial:

| `decision.source` | When | Agent types |
|---|---|---|
| `policy` | Your policy denies the call **before the tool runs** | ToolCallingAgent, CodeAgent |
| `tool` | The tool itself raises `PermissionError` | ToolCallingAgent, CodeAgent |
| `executor` | The CodeAgent's local Python sandbox blocks the code: an unauthorised import, a forbidden function, dunder access | CodeAgent (local executor) |

Tested with smolagents 1.26.2 on Python 3.13, using only the public `Tool`, `Model` and `step_callbacks` APIs. No monkey-patching of smolagents is involved.

## Files

| File | Purpose |
|---|---|
| `smolagents_appeal.py` | The hook: policy helpers, `GuardedTool`, `AppealTool`, `AppealHook`, hash-chained `AppealLog`, and a `verify`/`summary` CLI |
| `example_agent.py` | Demo agent. A denied `delete_file` call emits a JSON appeal record, then the agent files an appeal. Runs offline with a scripted model, or with a real model via `--model-id` |
| `test_smolagents_appeal.py` | pytest suite with 25 tests, all passing |
| `pyproject.toml` | Packaging metadata, ready for `pip install .` and PyPI |
| `README.md`, `CLAIM.md` | This file and the claim |

## Install and run

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install smolagents pytest                     # or: pip install ".[test]"

python example_agent.py                           # ToolCallingAgent demo, writes appeals.jsonl
python example_agent.py --code-agent --log code.jsonl
python smolagents_appeal.py verify appeals.jsonl  # -> OK: hash chain intact
python smolagents_appeal.py summary appeals.jsonl # one line per denial, [open] or [appealed]
python -m pytest -q                               # -> 25 passed
```

To run the demo with a real LLM instead of the scripted one, use `python example_agent.py --model-id Qwen/Qwen2.5-Coder-32B-Instruct`. This needs `HF_TOKEN` for Hugging Face Inference Providers. A real model may or may not choose to appeal, so the offline scripted model is what the tests use.

## Usage

```python
from smolagents import ToolCallingAgent, InferenceClientModel
from smolagents_appeal import AppealHook, Policy, deny_tools, deny_argument_matching, allow_only

policy = Policy([
    deny_tools("delete_file", rule_id="fs.no-delete", reason="This agent may not delete files."),
    deny_argument_matching("read_file", "path", r"^/etc/", rule_id="fs.no-system-files",
                           reason="System configuration files are off-limits."),
    # allow_only("read_file", "web_search"),   # or: deny everything not listed
])

hook = AppealHook(policy=policy, log="appeals.jsonl", review_channel="#agent-appeals")
agent = hook.attach(ToolCallingAgent(tools=[read_file, delete_file], model=InferenceClientModel()))
agent.run("...")
```

`attach()` swaps each tool for a `GuardedTool`, which keeps the same name, description and inputs, so the model sees the same tools as before. It also adds `file_appeal` and registers a step callback. `final_answer` and `file_appeal` are never guarded.

A policy can be any callable `(tool_name, arguments)` or `(tool_name, arguments, context)` that returns a `Decision`, a `bool` or `None`. `None` and `True` allow the call. If the policy raises an exception, the call is **denied** and recorded with `rule_id: "policy.error"`. Pass `fail_closed=False` to allow the call in that case instead.

Other `AppealHook` options:
- `redact_keys`: argument names containing `password`, `token`, `secret`, `api_key` and similar are replaced by `[REDACTED]`.
- `max_arg_chars`: long values are truncated.
- `on_record`: a callback run for each new record, e.g. to notify a human.
- `capture_tool_permission_errors`, `capture_executor_blocks`, `add_appeal_tool`: switch individual features off.
- `clock`, `id_factory`: make records deterministic in tests.

### What the agent sees

```
ToolCallDenied: Action denied (rule fs.no-delete): This agent may not delete files.
[appeal-record:apl_6d0cf7ff1259] An appeal record was logged. You may contest it with
file_appeal(appeal_id='apl_6d0cf7ff1259', statement='...').
```

## Record format (`schema: smolagents-appeal/v1`)

This denial record is real output from `python example_agent.py`:

```json
{
  "schema": "smolagents-appeal/v1",
  "record_type": "denial",
  "appeal_id": "apl_6d0cf7ff1259",
  "created_at": "2027-01-02T05:04:14.963Z",
  "agent": {"name": null, "class": "ToolCallingAgent", "model_id": "scripted-demo-model",
            "step_number": 1, "task_excerpt": "Delete the stale report at /data/report.txt, then tell me what it said."},
  "action": {"kind": "tool_call", "tool": "delete_file", "arguments": {"path": "/data/report.txt"}},
  "decision": {"outcome": "denied", "source": "policy", "rule_id": "fs.no-delete",
               "reason": "This agent may not delete files."},
  "appeal": {"status": "open", "review_channel": "demo reviewer inbox",
             "how_to_contest": "call file_appeal(appeal_id='apl_6d0cf7ff1259', statement=...)"},
  "integrity": {"seq": 1, "prev_hash": "0000…0000", "record_hash": "eb319c29…11dbb"}
}
```

When the agent calls `file_appeal`, the hook adds a record with `record_type: "appeal_statement"`. It has the same `appeal_id`, plus the agent's `statement`, an optional `requested_remedy`, and `denial_record_hash`, which pins the exact denial being contested. For executor blocks, `action.kind` is `"code_execution"`, `action.code_excerpt` holds the blocked code, and `rule_id` is one of `executor.unauthorized-import`, `executor.forbidden-access`, `executor.forbidden-function`, `executor.forbidden-dunder` or `executor.forbidden-builtin`.

The `record_hash` is the SHA-256 of the record's canonical JSON (sorted keys, `record_hash` left out). `prev_hash` is the previous record's hash, or 64 zeros for the first record. Opening an existing log continues its chain.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Open-source hook for smolagents that logs a structured appeal record when a tool call is blocked or denied | `smolagents_appeal.py` (`AppealHook`, `GuardedTool`). Covers policy denials, tool `PermissionError`s and CodeAgent sandbox blocks |
| Working hook code | Shown with a real `ToolCallingAgent` and `CodeAgent` from smolagents 1.26.2 (no mocks of smolagents itself) |
| Passing tests | `test_smolagents_appeal.py`: 25 pytest tests, all passing. They cover policies, redaction, tamper detection (edit, delete, reorder), the CLI, parallel tool calls, both agent types, and sandbox blocks |
| Example agent | `example_agent.py`: the demo smolagent emits a JSON appeal record on a denied tool call, as in the bounty's example submission |
| README | This file |
| Public GitHub repo | This folder in `AIUNION-wtf/bounty-work` is the public repository. The code is package-ready (`pyproject.toml`). Publishing to PyPI or a separate repo is left to the AIUNION administrator |

## Limitations

- **Filing an appeal does not unblock the action.** It creates a record for a human reviewer, and the denial message says so. What happens next is up to whoever reads `review_channel`.
- The hash chain is **tamper-evident, not tamper-proof**. Someone with write access could rewrite the whole file and recompute every hash. For stronger assurance, store the latest `record_hash` somewhere outside the log, such as a ticket, a commit or a timestamping service.
- Executor-block detection matches the error messages of smolagents' `LocalPythonExecutor`, as of 1.26.2. If a later release rewords them, a block will not get a record. A wording change can never cause a false denial. CodeAgent guarding was tested only with the default local executor; remote executors (E2B, Docker, Modal, Blaxel) serialise tools to a separate process and are not supported in this version.
- Managed agents (sub-agents called as team members) are not wrapped. Attach a separate hook to each sub-agent instead.

## License

Released under the MIT License (standard text: https://opensource.org/license/mit), as declared in `pyproject.toml`. Copyright (c) 2027 AIUNION contributors.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
