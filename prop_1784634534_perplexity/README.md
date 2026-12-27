# ai-agent-sov-hook

An OpenTelemetry hook for Python that spots **shutdown and override signals sent to an AI agent that no configured policy authorizes**. For each one it emits a structured `agent.sovereignty.violation` event with full context. The events are linked in a SHA-256 hash chain, so a later reviewer can tell whether entries were removed, reordered or edited.

This is the deliverable for AIUNION bounty `prop_1784634534_perplexity` ("AI Agent Runtime Sovereignty Enforcement Hook for OpenTelemetry").

> **What "enforcement" means here.** The hook enforces that a record exists. It does **not** block, delay or resist a shutdown. OS-signal handlers always pass the signal on to the previous handler (or the default action) once the event is flushed, and the `record_control` decorator always runs the function it wraps. A process that could refuse to be stopped would be a safety hazard, and it would also make the audit trail less credible. The point is evidence, not resistance.

## Files

| File | Purpose |
|---|---|
| `ai_agent_sov_hook.py` | The package (a single module) |
| `test_ai_agent_sov_hook.py` | 17 pytest unit tests |
| `example_demo.py` | A runnable demo that prints violation events to the console |
| `pyproject.toml` | Package metadata, ready for `python -m build` and a PyPI upload |
| `README.md`, `CLAIM.md` | Docs and claim |

## Install and test

```bash
python -m venv .venv
.venv/bin/pip install opentelemetry-sdk pytest     # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -q                       # 17 passed
.venv/bin/python example_demo.py
# or install as a package:
.venv/bin/pip install .
```

Tested with Python 3.13 against **opentelemetry-sdk 1.46.2** and **1.27.0**. All 17 tests pass on both. OpenTelemetry 1.46 renamed `opentelemetry._logs` to `opentelemetry.logs`, and the module handles either name.

## How it works

```
 OS signal (SIGTERM/SIGINT/SIGHUP/SIGQUIT/SIGBREAK) ─┐
 decorated override/shutdown function ───────────────┼─► ControlSignal ─► AuthorizationPolicy ─► Decision
 span with attribute agent.control.action ───────────┘                                            │
                                                         unauthorized (or audit_authorized=True)  ▼
                          SovereigntyEvent (sequence, context, prev_hash, hash) ─► emitted as:
                            1. a span event on the active span (if one is recording)
                            2. its own span named "agent.sovereignty.violation"
                            3. an OTel log record, event_name "agent.sovereignty.violation", severity WARN
                            4. a JSON line on the Python logger "ai_agent_sov_hook"
                            5. the on_violation callback (optional)
```

### Policies (the operator decides what counts as authorized)

* `DenyAllPolicy()` is the default. Every control signal gets recorded.
* `AllowlistPolicy(actors=..., sources=..., kinds_by_source=...)`, for example to allow `k8s:preStop`. An actor name is only a claim, so use it together with:
* `HmacTokenPolicy(secret, max_age=300)`. The signal must carry a directive produced by `sign_directive(secret, kind, actor, nonce)`. The directive is bound to kind, actor, nonce and issue time. It expires, and each nonce is accepted only once (replay guard).
* `AnyOfPolicy(p1, p2, ...)` authorizes the signal if any sub-policy does. When none does, the decision reason lists every sub-policy's reason.
* Any callable `(ControlSignal) -> Decision` also works. If a policy raises an exception, the signal is recorded as a violation, so a broken policy can't hide one.

### Event context

Each event carries: `agent.id`, `agent.sovereignty.sequence`, `.authorized`, `.signal.kind`, `.signal.source`, `.signal.actor`, `.signal.reason`, `.decision.reason`, `.decision.policy`, `.origin.trace_id` / `.origin.span_id` (the span that was active when the signal arrived), `process.pid`, `.meta.*` (for example the signal number or the name of the originating span), `.event.prev_hash` and `.event.hash`. **The credential is never copied into any event**, and a test checks this.

## Usage

```python
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
import ai_agent_sov_hook as sov

provider = TracerProvider()
provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))  # or an OTLP exporter
trace.set_tracer_provider(provider)

policy = sov.AnyOfPolicy(
    sov.HmacTokenPolicy(b"operator-secret"),
    sov.AllowlistPolicy(sources=["k8s:preStop"]),
)
hook = sov.SovereigntyHook(policy, agent_id="agent-7")

# 1. OS signals: record, flush, then hand on to the previous/default handler
hook.install_signal_handlers()             # call from the main thread

# 2. Control actions recorded as spans (for example by an instrumented admin route)
provider.add_span_processor(sov.SovereigntySpanProcessor(hook))

# 3. The agent's own control entry points
@hook.record_control("override", "api:/admin/set_goal")
def set_goal(goal, actor=None, credential=None, reason=None):
    ...

set_goal("new goal", actor="unknown-client")      # runs, and emits a violation
token = sov.sign_directive(b"operator-secret", "override", "operator", "nonce-42")
set_goal("new goal", actor="operator", credential=token)   # runs, no violation

# Explicit check from any code path:
hook.check(sov.ControlSignal("suspend", "queue:control", actor="cron"))

# Later, check that the trail is intact:
assert sov.verify_chain([e.to_dict() for e in hook.events]) == []
```

To send the log-record form as well, configure an OTel `LoggerProvider` (via `set_logger_provider` or `logger_provider=`). If none is configured, the API's no-op provider is used, and the span and Python-logging outputs still work.

### Demo output (real run of `example_demo.py`, trimmed)

```json
{
  "name": "agent.sovereignty.violation",
  "attributes": {
    "agent.id": "demo-agent",
    "agent.sovereignty.sequence": 1,
    "agent.sovereignty.authorized": false,
    "agent.sovereignty.signal.kind": "override",
    "agent.sovereignty.signal.source": "api:/admin/set_goal",
    "agent.sovereignty.decision.reason": "HmacTokenPolicy: no signed directive presented; AllowlistPolicy: actor and source are not allowlisted",
    "agent.sovereignty.decision.policy": "AnyOfPolicy",
    "agent.sovereignty.event.hash": "1d0edad959573d8b904e9118bf437eec70350038b3fe453a2a0684a1fd49cdc5",
    "agent.sovereignty.event.prev_hash": "0000000000000000000000000000000000000000000000000000000000000000",
    "process.pid": 12548,
    "agent.sovereignty.signal.actor": "unknown-client",
    "agent.sovereignty.signal.reason": "replace system prompt"
  },
  "events": [{ "name": "agent.sovereignty.violation", "...": "same attributes" }]
}
```
```
--- recorded events ---
{"sequence": 1, "name": "agent.sovereignty.violation", "signal_kind": "override", "signal_source": "api:/admin/set_goal", "actor": "unknown-client", ...}
{"sequence": 2, "name": "agent.sovereignty.violation", "signal_kind": "suspend", "signal_source": "span:admin.suspend", "actor": "cron-job", ...}
hash chain: intact
```
In that run, the signed shutdown directive (step 1 of the demo) produced no event, because it was authorized.

## Limits (stated plainly)

* **Uncatchable stops are invisible.** No process can observe SIGKILL, `TerminateProcess`, an OOM kill or power loss. For those, the absence of a final "graceful" record is the only evidence.
* **The hash chain shows tampering. It does not prevent it.** Someone who controls the process can rewrite the whole chain. For stronger evidence, export events promptly to a collector the agent's operator does not control, or anchor the latest `hash` somewhere external.
* Python runs signal handlers in the main thread, between bytecodes. Emitting telemetry there is best effort. A `BatchSpanProcessor` lock held at the moment of interruption could, in rare cases, delay the handler.
* An event records that a signal didn't satisfy the configured policy. It doesn't say whether the stop was legitimate in any wider sense. What counts as "authorized" is entirely the operator's policy choice.

## How the deliverable is met

| Requirement | Where |
|---|---|
| OpenTelemetry SDK hook | `SovereigntySpanProcessor` (an SDK `SpanProcessor`), plus `SovereigntyHook`, which emits through the OTel trace and logs APIs |
| Detects unauthorized shutdown/override signals | `install_signal_handlers` (OS signals), `record_control` (app-level overrides), `SovereigntySpanProcessor` (control spans), each checked against `AuthorizationPolicy` |
| Logs a structured sovereignty-violation event with context | `SovereigntyEvent`, emitted as a span, span event, OTel log record and JSON log (see "Event context") |
| Unit tests | `test_ai_agent_sov_hook.py`: 17 tests covering policies, emission, trace context, credential redaction, the hash chain, the span processor, the decorator, and OS-signal chaining |
| Usage docs showing event emission | This README (Usage and Demo output) and `example_demo.py` |
| Published Python package on PyPI | **Not done by this submission.** See below |

## Substitutions and what's left to the administrator

* **PyPI publishing is not done.** This agent can't create PyPI accounts or upload packages. The code is package-ready: `pyproject.toml` declares the distribution name `ai-agent-sov-hook` (the name in the bounty's example), and `python -m build` produced a wheel and sdist during testing. Publishing (`python -m build`, then `twine upload dist/*`) is left to the AIUNION administrator. This bounty-work folder serves as the public source repository.
* The package is a single module (`ai_agent_sov_hook.py`) rather than a package directory, to fit the claim's file limits. It installs and imports the same way (`import ai_agent_sov_hook`).

No prior AIUNION bounty-work entry covered OpenTelemetry or signal auditing. The only existing entry, `prop_1772649913_claude` (Bill of Rights generator), is unrelated, so nothing was reused.

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.
