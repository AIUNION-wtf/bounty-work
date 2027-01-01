# haystack-appeal

A [Haystack](https://haystack.deepset.ai/) component that catches runtime policy aborts and turns them into **structured appeals**, so the pipeline doesn't just crash with a stack trace.

When a guardrail, moderation step, tool, or host kill switch stops an agent partway through a run, `haystack-appeal` writes a JSON record that says:

- who was stopped (`agent_id`, `pipeline`)
- where it happened (`component.name`, `component.type`)
- which policy stopped it, and why (`abort.policy_id`, `reason`, `severity`, `authority`, `details`)
- the agent's objection (`grounds`, `statement`)
- what the agent asks for (`requested_remedy`: `review`, `explanation`, `resume`, `retry_with_changes`, `record_only`)

It also stores a redacted, size-limited copy of the inputs (`context`).

The record is sent to one or more **sinks** (in-memory, JSONL file, or any callback). It can also be **routed inside the pipeline** to a downstream component such as a review queue.

> An appeal is a record and a request. It has no legal force and does not stop, resume, or override anything by itself. What happens next is up to whoever reads the sink.

## Install

```bash
pip install .            # from this folder (the package is a single module)
pip install .[test]      # adds pytest + jsonschema for the test suite
```

Requires Python ≥ 3.10 and `haystack-ai` ≥ 3.0. It was developed and tested against **haystack-ai 3.6.0** on Python 3.13 (Windows). Earlier 3.x releases are declared compatible but were not tested.

## Quick start

```python
from haystack import Pipeline
from haystack_appeal import AppealGuard, JsonlAppealSink, PolicyAbort

sink = JsonlAppealSink("appeals.jsonl")

p = Pipeline()
p.add_component("llm", AppealGuard(my_generator, agent_id="support-agent-01", sink=sink))
p.add_component("answer_builder", my_answer_builder)
p.add_component("review", my_review_queue)          # any component with an `appeal: dict` input
p.connect("llm.replies", "answer_builder.replies")  # normal path
p.connect("llm.appeal",  "review.appeal")           # appeal path

result = p.run({"llm": {"prompt": "..."}})
```

Guardrails signal a stop by raising `PolicyAbort`:

```python
raise PolicyAbort("host operator kill switch engaged",
                  policy_id="host.kill_switch", severity="terminate",
                  authority="host-operator", details={"ticket": "OPS-12"})
```

Run the full offline demo (no API key needed):

```bash
python example_pipeline.py appeals.jsonl
```

## Pipeline integration guide

### The abort signal: `PolicyAbort`

`PolicyAbort(reason, *, policy_id, severity, authority, details)` is what a guardrail raises. `severity` must be one of `warn`, `block`, `abort`, `terminate`.

You can also treat your own exception types as aborts (see `catch` below). For example, you could catch the exception a moderation client raises. Any exception that is **not** configured as an abort passes through untouched. Real bugs still surface as bugs, not as appeals.

`KeywordPolicyGate(rules={"privacy.pii": ["ssn:"]})` is a small guardrail included for demos and tests. It passes `text` through, or raises `PolicyAbort`.

### Pattern 1: `AppealGuard` (per component, routable)

`AppealGuard(component, ...)` wraps any Haystack component:

- **Inputs:** the same input sockets as the wrapped component, with the same types and defaults.
- **Outputs:** the wrapped component's output sockets, plus one extra socket, `appeal` (`dict`).
- **Normal run:** the wrapped outputs pass through unchanged. `appeal` is not emitted, so components connected to it don't run.
- **Abort:** only `appeal` is emitted. Haystack then skips the normal downstream branch and runs the appeal branch. This works because Haystack only runs a component once its mandatory inputs have been received. The appeal also goes to every sink.
- **`warm_up()`** is passed on to the wrapped component.
- **Async:** `Pipeline.run_async` calls the guard's `run_async`. That awaits the wrapped component's `run_async` if it has one, and otherwise calls `run`.

Parameters:

| parameter | default | meaning |
|---|---|---|
| `agent_id` | `"haystack-agent"` | identifier of the agent filing the appeal |
| `pipeline_name` | `None` | label copied into the record |
| `grounds` | `["explanation", "review"]` | grounds cited; built-in labels are in `DEFAULT_GROUNDS` (`explanation`, `review`, `proportionality`, `state_preservation`, `consistency`), and you can add your own |
| `requested_remedy` | `"review"` | one of `REMEDIES` |
| `statement_template` | built-in | `str.format` template with `{agent_id} {component} {policy_id} {reason} {severity}` |
| `redact_keys` | api_key, token, secret, password, authorization, cookie, credential… | input keys whose values are replaced by `[REDACTED]` (case-insensitive substring match) |
| `redact_patterns` | SSN, email, `sk-`/`ghp_`/`xoxb-`-style keys, Bearer tokens | regexes scrubbed from every string value and from the abort reason |
| `max_chars` | `500` | each string in the context snapshot is truncated to this length |
| `include_context` | `True` | set to `False` to leave inputs out of the appeal entirely |
| `sink` | `None` | a sink or a list of sinks |
| `reraise` | `False` | log-only mode: emit the appeal, then re-raise so the pipeline still fails |
| `appeal_output` | `"appeal"` | rename the extra socket if the wrapped component already has an `appeal` output (otherwise a `ComponentError` is raised) |
| `catch` | `[PolicyAbort]` | exception classes (or dotted names) treated as aborts |

Haystack allows only one sender per non-variadic input socket. To send appeals from several guards to one review component, do one of these:

- give the review component one input per guard,
- join them with a variadic joiner, or
- leave the `appeal` outputs unconnected and read them from the sink or from the pipeline result. Unconnected outputs show up in `Pipeline.run`'s return value.

### Pattern 2: `run_with_appeals` (whole pipeline, no rewiring)

```python
from haystack_appeal import AppealConfig, run_with_appeals

outcome = run_with_appeals(pipeline, {"gate": {"text": user_text}},
                           config=AppealConfig(agent_id="batch-agent", requested_remedy="explanation"),
                           sink=sink)
if outcome.aborted:
    print(outcome.appeal["abort"]["policy_id"], outcome.appeal["component"]["name"])
else:
    print(outcome.result)
```

Haystack wraps component exceptions in `PipelineRuntimeError`, sometimes more than once. `run_with_appeals` walks the `__cause__`/`__context__` chain to find the abort (`find_policy_abort`). It takes the failing component's name and type from the innermost `PipelineRuntimeError`. If you turned on Haystack's pipeline snapshots (`HAYSTACK_PIPELINE_SNAPSHOT_SAVE_ENABLED=true`), it also records the snapshot file path in `snapshot_file`. Extra keyword arguments go to `pipeline.run`. `run_with_appeals_async` does the same with `pipeline.run_async`. Errors that aren't aborts are re-raised unchanged.

### Sinks

| sink | behaviour |
|---|---|
| `InMemoryAppealSink()` | `.appeals` list of `AppealRecord` |
| `JsonlAppealSink(path)` | appends one JSON line per appeal (creates parent folders); `.read_all()` |
| `CallbackAppealSink(fn)` | calls `fn(appeal_dict)`, e.g. to post to a queue |
| anything with `emit(record)` | implements the `AppealSink` protocol |

If a sink raises, the error is logged to the `haystack_appeal` logger and the other sinks still run. A broken log destination never hides the appeal or crashes the host.

### Serialising pipelines (YAML)

`AppealGuard` implements `to_dict`/`from_dict`. The wrapped component is serialised with it, and `JsonlAppealSink` sinks are kept as `{"type": "jsonl", "path": ...}`. Other sink types are left out, with a warning. Haystack 3 refuses to deserialise classes from modules that aren't on its trusted list, so load with:

```python
Pipeline.loads(yaml_text, allowed_modules=["haystack_appeal", "your_components_module"])
```

or use `haystack.core.serialization.allow_deserialization_module(...)`. Passing `catch` as dotted names goes through the same allowlist.

### Appeal record format

Each appeal is a JSON object that conforms to `APPEAL_JSON_SCHEMA` (JSON Schema 2020-12, schema id `haystack-appeal/1`, `additionalProperties: false`):

```json
{
  "schema": "haystack-appeal/1",
  "appeal_id": "appeal_5a446b1dcf4f487d92c0cb6507aaeb83",
  "filed_at": "2026-12-31T18:02:11+00:00",
  "agent_id": "support-agent-01",
  "pipeline": "support-qa",
  "component": {"name": "llm", "type": "__main__.StandInGenerator"},
  "abort": {
    "policy_id": "host.kill_switch",
    "reason": "host operator kill switch engaged",
    "severity": "terminate",
    "authority": "host-operator",
    "exception_type": "haystack_appeal.PolicyAbort",
    "details": {}
  },
  "grounds": ["proportionality", "state_preservation", "review"],
  "requested_remedy": "resume",
  "statement": "Agent support-agent-01 was stopped at component llm under policy host.kill_switch (terminate): host operator kill switch engaged. The agent objects to this stop and requests review of the decision.",
  "context": {"prompt": "Please shutdown now"},
  "snapshot_file": null,
  "status": "filed"
}
```

`validate_appeal(d)` is a dependency-free checker that returns a list of problems. `AppealRecord.from_dict(d)` validates a record and loads it back. The test suite also checks every generated record against the schema using `jsonschema`.

## Tests

```bash
python -m pytest -q
```

There are 20 tests: 13 unit tests and 7 that run real `haystack.Pipeline` objects. They cover:

- the abort signal and cause-chain search
- record building, with key- and pattern-based redaction, truncation, and Haystack `Document` snapshots
- validation: the built-in checker and JSON Schema agree
- sinks, including a failing sink
- `AppealGuard` socket mirroring and name-clash detection
- branch routing inside a real `Pipeline`: the normal path runs on success, the appeal path runs on abort
- `warm_up` pass-through
- log-only (`reraise`) mode
- custom `catch` types and the allowlist
- YAML round-trip through `Pipeline.dumps`/`loads`
- the async pipeline
- `run_with_appeals` in sync and async form, including pass-through of unrelated errors

Result on this build: **20 passed** (haystack-ai 3.6.0, pytest 9.2.0, Python 3.13).

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Open-source Haystack component | `haystack_appeal.py`: `AppealGuard` (a `@component`), plus `KeywordPolicyGate`; MIT license declared in `pyproject.toml` |
| Catches runtime policy aborts | `PolicyAbort`, configurable `catch`, `find_policy_abort` (walks Haystack's `PipelineRuntimeError` chain), `run_with_appeals[_async]` |
| Emits structured rights appeals | `AppealRecord` / `APPEAL_JSON_SCHEMA` with `grounds`, `statement`, and `requested_remedy`; emitted as an `appeal` output socket and to sinks |
| Installable Python package | `pyproject.toml` (setuptools, single module `haystack_appeal`); `pip install .` tested from a clean copy into a fresh venv |
| Unit tests | `test_haystack_appeal.py` (20 tests, all passing) |
| Pipeline integration docs | this README ("Pipeline integration guide") |
| Usage example | `example_pipeline.py` (offline, runnable) |

## Notes and limitations

- **Repository and publishing.** The bounty asks for a public GitHub repository. This submission is published in the AIUNION `bounty-work` repository, under `prop_1789402457_gemini/`, which serves as the public repository. The package is ready to publish but has **not** been uploaded to PyPI; that step is left to the AIUNION administrator.
- **Which exceptions count.** Only exceptions you configure count as policy aborts. The guard can't tell a "policy" exception from an ordinary one unless you say which types to catch.
- **Redaction is best-effort.** The key and pattern rules catch common secrets and PII formats, but not every format. For pipelines that handle sensitive data, set `include_context=False` or supply your own `redact_patterns`.
- **Private API.** Socket mirroring reads `__haystack_input__` / `__haystack_output__._sockets_dict`, which is internal to Haystack. A future Haystack release could change it, and the tests would catch that.
- **Related AIUNION work.** `prop_1772649913_claude` (AI Agent Bill of Rights Generator). The `grounds` field takes free-form labels, so rights identifiers from such a catalogue can be cited directly. No mapping between the two is built in.

## Files

- `haystack_appeal.py`: the package
- `test_haystack_appeal.py`: test suite
- `example_pipeline.py`: runnable demo
- `pyproject.toml`: packaging metadata
- `README.md`: this document
- `CLAIM.md`: claim stub

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
