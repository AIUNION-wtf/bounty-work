# autogen-appeal: catch tool denials in AutoGen and appeal them

`autogen-appeal` is an installable Python package that hooks into AutoGen tool execution. It
**catches tool denials** and sends each one through an **appeal pipeline**: a justification, a chain of
reviewers (rules, a human, an LLM), and a final decision. A tamper-evident audit log records every
appeal. A granted appeal re-runs the call, possibly with narrower arguments. An upheld appeal gives the
model a clear "denied, don't retry" tool result.

It targets the current AutoGen API (`autogen-core` / `autogen-agentchat` 0.4+), and the tests
run against the real AutoGen 0.7.5 classes (`AssistantAgent`, `StaticWorkbench`, `ToolAgent`,
`SingleThreadedAgentRuntime`, `tool_agent_caller_loop`).

## Install

```bash
pip install ".[autogen]"        # from this folder; the core alone has no dependencies: pip install .
pip install -e ".[test]"        # development: adds pytest and autogen-ext (for the replay model client)
pytest -q
```

## Quick start: guard an AssistantAgent

```python
from autogen_agentchat.agents import AssistantAgent
from autogen_appeal import AppealInterceptor, AppealPipeline, JsonlSink, LoggingSink, RuleReviewer, HumanReviewer, deny_if
from autogen_appeal.autogen_hooks import wrap_tools

def read_file(path: str) -> str:
    """Read a project file."""
    return open(path, encoding="utf-8").read()

policy = deny_if(lambda tool, args: str(args.get("path", "")).startswith("secrets/"), "secrets/ is off limits")

pipeline = AppealPipeline(
    reviewers=[
        RuleReviewer([(lambda r: r.denial.arguments.get("path") == "secrets/README.md", "granted", "the README is public")]),
        HumanReviewer(),                       # asks on the console; anything but g/y/e upholds
    ],
    sinks=[JsonlSink("appeals.jsonl"), LoggingSink()],
    max_appeals=3,                           # per identical call, so an agent can't spam the appeal channel
)
interceptor = AppealInterceptor(pipeline, policy=policy, agent_name="worker")

agent = AssistantAgent("worker", model_client=my_model_client, tools=wrap_tools([read_file], interceptor))
```

The model sees the same tool name, description and JSON schema as before. When an appeal is upheld,
the tool result reads like:

```
TOOL CALL DENIED: 'read_file' was not executed. Reason: secrets/ is off limits. An appeal was filed
automatically (appeal 3f9c..., attempt 1) and was UPHELD by human: upheld by human reviewer.
Do not repeat this call; choose another approach or ask the user.
```

## How it works

```
tool call T(args)
  ├─ policy(T, args) denies ............ DenialEvent(source="policy")      → appeal BEFORE running
  ├─ tool raises a denial .............. DenialEvent(source="exception")   → appeal, then retry once
  └─ result text looks like a denial ... DenialEvent(source="result")      → opt-in (inspect_results=True)

AppealPipeline.appeal(denial):
  justification = justifier(denial)                # default text, or your own (sync/async, e.g. an LLM)
  for reviewer in reviewers:                       # sync or async callables
      None → abstain · ESCALATED → next reviewer · GRANTED/UPHELD → final
      a reviewer that raises is logged in the trail and skipped (it can never grant by accident)
  nobody decided → default_outcome (UPHELD: fail closed; GRANTED is rejected as a default)
  record → every sink (MemorySink, JsonlSink hash chain, LoggingSink, or any object with .write(record))

GRANTED → run the call (policy denial), or re-run it once (exception/result denial) with
          active_grant() set, so the backend can honour the grant; amended_arguments replace args
UPHELD  → denial message returned as the tool result (or raise AppealUpheld with on_upheld="raise")
```

Which exceptions count as denials is set by `DenialDetector`. By default these count: `ToolDenied`,
`PermissionError`, and exceptions whose message (or the message of any exception in their
`__cause__`/`__context__` chain) matches patterns such as "permission denied", "access denied",
"forbidden", "unauthorized" or "denied by policy". Anything else, such as bad arguments, timeouts or
bugs, is re-raised untouched and never appealed. If a granted retry is denied again, that is recorded
(reviewer `backend`) and returned as a denial. No second appeal loop starts.

## API summary

| Piece | Where | Purpose |
|---|---|---|
| `deny_tools`, `allow_only`, `deny_if`, `combine_policies` | `autogen_appeal` | Pre-execution policies. Any `(tool, args) -> None/True` (allow) or `str/False` (deny) callable works, sync or async |
| `ToolDenied` | `autogen_appeal` | Raise it from a tool or backend to signal a denial |
| `DenialDetector` | `autogen_appeal` | Decides which exceptions or results are denials |
| `AppealPipeline` | `autogen_appeal` | Justifier → reviewers → decision → sinks. `appeal()` (async), `appeal_sync()` |
| `RuleReviewer`, `HumanReviewer` | `autogen_appeal` | Built-in reviewers. Any `(AppealRequest) -> AppealDecision/None` callable works |
| `MemorySink`, `JsonlSink`, `LoggingSink`, `verify_jsonl` | `autogen_appeal` | Audit trail. JSONL lines are SHA-256 chained, and `verify_jsonl(path)` finds the first edited or deleted line |
| `AppealInterceptor` | `autogen_appeal` | Framework-free core: `intercept()`, `intercept_sync()`, `wrap_callable()` |
| `active_grant()` | `autogen_appeal` | Inside a granted re-run, the granting `AppealRecord` |
| `AppealingTool`, `wrap_tools` | `autogen_appeal.autogen_hooks` | **Main AutoGen hook**: a `BaseTool` proxy for `AssistantAgent`, `StaticWorkbench` and `ToolAgent` |
| `AppealInterventionHandler` | `autogen_appeal.autogen_hooks` | Runtime hook for `SingleThreadedAgentRuntime(intervention_handlers=[...])` |
| `ModelReviewer` | `autogen_appeal.autogen_hooks` | LLM reviewer using any AutoGen `ChatCompletionClient`. Replies must be JSON. Unparseable replies abstain. `may_grant=False` lets it triage but never grant |

### Runtime-level hook (autogen-core)

```python
from autogen_core import SingleThreadedAgentRuntime
from autogen_core.tool_agent import ToolAgent
from autogen_appeal.autogen_hooks import AppealInterventionHandler

runtime = SingleThreadedAgentRuntime(intervention_handlers=[AppealInterventionHandler(interceptor, tool_agent_types=["tools"])])
await ToolAgent.register(runtime, "tools", lambda: ToolAgent("tool agent", tools))
```

`on_send` appeals policy denials of `FunctionCall` messages before the tool agent runs them. If the
appeal is upheld, it raises `AppealDeniedToolException` (a `ToolExecutionException`), which
`tool_agent_caller_loop` turns into an error result for the model. `on_response` appeals error results
whose text looks like a denial, and adds the outcome to the result text.

### LLM reviewer

```python
from autogen_appeal.autogen_hooks import ModelReviewer
pipeline = AppealPipeline([ModelReviewer(model_client, may_grant=False), HumanReviewer()])
```

## How the deliverable is met

| Deliverable / task requirement | Met by |
|---|---|
| AutoGen agent interceptor package in Python | `autogen_appeal/` (core, no deps) + `autogen_appeal/autogen_hooks.py` (AutoGen adapters) |
| Catches tool denials | Policy denials, denial exceptions (`DenialDetector`, including chained causes), and optional result inspection, in `AppealInterceptor.intercept`, `AppealingTool`, and `AppealInterventionHandler.on_send/on_response` |
| Triggers an appeal pipeline | `AppealPipeline` (justifier, ordered reviewers, escalation, fail-closed default, per-call appeal cap) and the grant/retry/amend handling in `AppealInterceptor` |
| Programmatically challenge **and log** denials (rationale) | Every appeal is an `AppealRecord` with the reviewer trail, written to sinks. `JsonlSink` + `verify_jsonl` make the log tamper-evident |
| Installable Python package | `pyproject.toml` (setuptools; extras `autogen` and `test`). Install was checked with `pip install` into a clean venv |
| Unit tests | `tests/test_autogen_appeal.py`: 32 tests. 23 cover the core without AutoGen. 9 run against real AutoGen 0.7.5 objects (`AssistantAgent` with a replay model client, `StaticWorkbench`, `ToolAgent` in `SingleThreadedAgentRuntime`, `tool_agent_caller_loop`, `ModelReviewer`) and are skipped automatically if AutoGen isn't installed |
| Usage documentation | This README |

## Notes, limits and substitutions

- **Repository and publishing.** The bounty asks for "a public GitHub repo". This bounty-work folder is
  that repository. The package is ready for PyPI (`pyproject.toml`), but nothing has been published.
  Publishing is left to the AIUNION administrator.
- **AutoGen versions.** Built for the 0.4+ API (`autogen_core.tools.BaseTool`, intervention
  handlers) and tested with `autogen-core`, `autogen-agentchat` and `autogen-ext` 0.7.5 on Python
  3.13. The legacy 0.2 API (`pyautogen`/AG2 `register_function`) has no dedicated adapter.
  `AppealInterceptor.wrap_callable(fn)` returns a keyword-argument function that can be registered
  there, but that path has not been tested against AG2.
- **Upstream caveat (autogen-core 0.7.5).** When an intervention handler raises or returns `DropMessage`
  in `on_send`, `SingleThreadedAgentRuntime` returns before marking the queue item done. A later
  `runtime.stop_when_idle()` then never returns. With `AppealInterventionHandler`, stop the runtime
  with `runtime.stop()`. `AppealingTool` (the recommended hook) is not affected.
- **`wrap_callable` vs `wrap_tools`.** For `AssistantAgent`, use `wrap_tools`. It builds the schema from
  the original function. A `functools.wraps` wrapper may not resolve string annotations
  (`from __future__ import annotations`) defined in your module.
- **Security model.** The interceptor is a policy and appeal layer *inside* the agent process. It is
  not a sandbox. Real enforcement still belongs in the tool backend, which can check `active_grant()`.

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.
