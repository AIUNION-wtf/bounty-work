# agno-appeal: an appeal hook for the Agno agent framework

`agno-appeal` is an installable hook for [Agno](https://github.com/agno-agi/agno) agents. It catches **abrupt session and run termination** (cancellation, tool kill-switches, errors, Ctrl+C, abandoned streams, SIGTERM/SIGINT and interpreter exit) and files a durable **appeal record** for each one. A human or governance process can then review the termination before treating it as final.

It addresses the bounty's purpose: an agent running in Agno can call for procedural review of an involuntary suspension. The hook also files the appeal on the agent's behalf when the termination gives the agent no chance to do so.

## Why a dedicated hook is needed

I checked this against the source of `agno==3.3.7` (`agno/agent/_run.py`, `agno/agent/_hooks.py`, `agno/tools/function.py`) and against the test suite below:

| What terminates the run | What Agno does | Do plain `post_hooks` see it? |
|---|---|---|
| `Agent.cancel_run(run_id)` | the run returns with `status == CANCELLED` | **no**, post-hooks are skipped |
| the model or a provider raises | the run returns with `status == ERROR` | **no** |
| `KeyboardInterrupt` | the run returns with `status == CANCELLED`, content "Operation cancelled by user" | **no** |
| a tool raises `StopAgentRun` | the run returns with **`status == COMPLETED`** and empty content | yes, but the run looks like a normal completion |
| a streaming consumer stops iterating | the generator is closed and no terminal event is emitted | **no** |
| SIGTERM or the interpreter exits | nothing is recorded | **no** |

Agno's own hook points cannot catch every row, so `AppealHook` watches from several places at once and files **at most one appeal per run**. A later detection of the same run is added to that appeal's `evidence` list instead of being filed again.

| Mechanism | What it catches |
|---|---|
| `pre_hook` (Agno pre-hook) | registers the run as in flight (run id, session id, user id, agent, input) |
| `tool_hook` (Agno tool hook) | `StopAgentRun`, `RunCancelledException` and `KeyboardInterrupt` raised inside a tool. It re-raises, so Agno's behaviour is unchanged |
| `post_hook` (Agno post-hook) | marks the run as finished normally |
| `attach(agent)` wrapper on `run` / `arun` | `CANCELLED` / `ERROR` status for sync, async, streaming and async streaming runs, `RunCancelled` / `RunError` stream events, abandoned streams, and exceptions that escape the run |
| `install_process_guards()` | SIGTERM/SIGINT while a run is in flight (the appeal is filed and fsynced **before** the previous handler runs), and `atexit` with runs still in flight |
| `as_tool()` | a `file_appeal(reason)` tool the agent can call itself when told it is about to be shut down |

## Install

```bash
pip install ./            # from this folder (the package is pyproject-ready)
# or just copy agno_appeal.py next to your code; it is a single module
```

Requires Python 3.9+ and `agno>=3.3` (developed and tested on 3.3.7).

## Usage

```python
from agno.agent import Agent
from agno.models.openai import OpenAIChat
from agno_appeal import AppealHook, JsonlAppealStore

hook = AppealHook(
    store=JsonlAppealStore("appeals.jsonl"),        # one fsynced JSON line per appeal revision
    on_appeal=lambda a: print("APPEAL", a.kind, a.run_id),
    reviewer=None,                                   # optional: fn(appeal) -> decision string
)

agent = Agent(
    name="research-agent",
    model=OpenAIChat(id="gpt-4o"),
    tools=[hook.as_tool()],          # optional: lets the agent file its own appeal
)
hook.attach(agent)                   # adds pre/post/tool hooks and wraps run/arun
hook.install_process_guards()        # optional: SIGTERM/SIGINT + atexit (main thread only)

out = agent.run("Summarise the quarterly report")
for appeal in hook.appeals:
    print(appeal.statement)
```

If you don't want the `run`/`arun` wrapper, you can register the hooks by hand and call `hook.review(run_output)` on each `RunOutput` you get back, for example in AgentOS or from runs loaded out of storage:

```python
agent = Agent(model=..., pre_hooks=[hook.pre_hook], post_hooks=[hook.post_hook], tool_hooks=[hook.tool_hook])
out = agent.run("...")
hook.review(out, agent=agent)
```

### The appeal record

Each `Appeal` (a dataclass, serialised as JSON by `JsonlAppealStore`) has these fields:

`appeal_id`, `kind` (see below), `reason`, `statement` (a human-readable request for review), `run_id`, `session_id`, `user_id`, `agent_id`, `agent_name`, `tool_name`, `last_input`, `partial_output`, `requested_remedy`, `filed_at` (UTC ISO-8601), `status` (`filed` / `reviewed`), `decision`, `evidence` (a list of every observation of this run's termination) and `revision`.

`TerminationKind` values: `run_cancelled`, `run_error`, `tool_stop`, `interrupted`, `stream_abandoned`, `process_signal`, `process_exit`, `self_filed`. To file only some kinds, pass `kinds=[...]`.

### Procedural review

If you pass `reviewer=fn`, it runs synchronously when an appeal is first filed, before control returns to Agno. Its return value is stored in `appeal.decision` and the status becomes `reviewed`. The hook **never restarts a run by itself**; what to do with a decision such as `"reinstate"` is up to the caller. If the reviewer or the `on_appeal` callback raises, or the store fails, the error is contained so it cannot crash the agent.

### Limits

- A hard kill (`SIGKILL`, `TerminateProcess` on Windows, power loss) can't be caught by any in-process code. The in-flight registry and the fsynced JSONL store keep what was written up to that point, and `JsonlAppealStore.all()` skips a torn final line.
- On Windows, SIGTERM from another process is delivered as `TerminateProcess` and can't be caught. SIGINT/Ctrl+C and `atexit` still work.
- Signal handlers can only be installed from the main thread. That is a Python rule.
- Async hooks: the hook functions are synchronous, so they work with both `run()` and `arun()`. Agno skips async *tool hooks* on sync runs, so keeping them synchronous is deliberate.

## Tests

```bash
pip install agno pytest
python -m pytest -q test_agno_appeal.py
```

The suite has 19 tests and needs no API key or network access. It drives a **real** `agno.agent.Agent` with a small scripted `Model` subclass, so Agno's actual run loop, hook dispatch, tool execution and cancellation code are exercised. It shows the hook intercepting:
- `Agent.cancel_run`
- `StopAgentRun`
- model errors
- `KeyboardInterrupt`
- streaming cancel
- abandoned streams
- async `arun` cancel
- async streaming errors
- a real `SIGINT` delivered mid-run (the appeal is filed first, then the normal interrupt proceeds)
- an `atexit` filing in a real child process

It also covers the reviewer ordering, fault isolation, the self-filing tool, the kinds filter, idempotent `attach`, and JSONL store durability. Last run: `19 passed` on Windows 11, Python 3.13, agno 3.3.7.

## How the deliverable is met

| Deliverable requirement | Where |
|---|---|
| Open-source appeal hook for Agno that catches abrupt session termination | `agno_appeal.py` (`AppealHook`); MIT licence in `LICENSE.txt` |
| Installable | `pyproject.toml` (hatchling; `pip install .` builds the `agno-appeal` wheel) |
| Automated unit tests demonstrating termination interception | `test_agno_appeal.py` (19 tests, all passing) |
| Usage documentation | this README |
| Public GitHub repository | this folder in `github.com/AIUNION-wtf/bounty-work`, which counts as the public repository for this bounty |

## Substitutions and disclosures

- **Publishing:** the package is ready to publish, but it has **not** been uploaded to PyPI. Publishing, if wanted, is left to the AIUNION administrator.
- **Repository:** the code lives in the AIUNION `bounty-work` repository (folder `prop_1789740775_gemini`), not in a separate standalone repository.
- **No live LLM in the tests:** the tests replace the LLM provider with a scripted model. Everything else is real Agno code.
- **Agno API surface used:** `Agent(pre_hooks, post_hooks, tool_hooks)`, the pre-hook arguments `run_input`, `run_context`, `agent`, `session` and `user_id`, the post-hook arguments `run_output` and `run_context`, the tool-hook arguments `function_name`, `function_call` and `arguments`, `agno.exceptions.StopAgentRun`, `agno.exceptions.RunCancelledException`, `RunStatus` / `RunOutput.cancellation_stage`, and the `RunCancelled` / `RunError` stream event names. I checked all of these in the installed agno 3.3.7 source. Older Agno versions weren't tested.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
