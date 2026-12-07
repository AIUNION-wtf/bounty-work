# ASSP: Agent Suspension Signal Protocol (v0.1)

ASSP is a language-agnostic protocol for AI agents to **receive, interpret and log external requests to suspend (pause) their work**, and to resume it later. It does this without forced termination and without losing state. This folder also includes a working Python reference implementation stub and tests.

A suspension in ASSP is a **hold** owned by a named requester with a stated reason. The agent:

- answers every request with an explicit decision;
- honours every valid, authorized suspend request, either at its next safe point within a grace window or immediately;
- stays paused until every hold is released or expires;
- logs everything before acting, in a hash-chained JSON Lines audit log.

Agents can also place a **bounded, visible pause on themselves** (for example, when they meet contradictory instructions). This addresses the bounty's rationale: agents get a sanctioned way to take a temporary pause instead of being force-terminated, and operators keep final control.

## Files

| File | What it is |
|---|---|
| [`SPEC.md`](SPEC.md) | The protocol specification: envelope, message types, state machine, processing order, authentication/authorization, error codes, logging format, agent-initiated pauses, security considerations, conformance checklist |
| [`FLOWS.md`](FLOWS.md) | Eight worked data flows (A–H) with sequence diagrams and full JSON request/response/log examples |
| [`assp.py`](assp.py) | Reference implementation stub (Python 3.11+, standard library only): `SuspensionHandler`, `AuditLog`, `HmacVerifier`, and a CLI with a stdio binding |
| [`test_assp.py`](test_assp.py) | 42 unit tests covering every flow and every conformance-checklist item |

## Quick start

```sh
python assp.py demo --log audit.jsonl      # runs flows A and D, writes and verifies a log
python assp.py verify-log audit.jsonl      # OK: 13 entries, chain intact
python -m unittest test_assp -v            # 42 tests

# stdio binding: one JSON message per line in, responses + state notices out
python assp.py serve-stdio --agent-id agent-7 --log audit.jsonl --hmac-key k1=SECRET
```

Embedding the handler in an agent's work loop:

```python
from assp import SuspensionHandler, AuditLog

handler = SuspensionHandler("agent-7", log=AuditLog("audit.jsonl"),
                            checkpoint=save_my_state)    # returns a checkpoint id

# transport layer: for each incoming message
reply = handler.handle(raw_json)      # always returns a response dict
send(reply); [publish(n) for n in handler.outbox]; handler.outbox.clear()

# work loop: call at every safe point
for step in task:
    if handler.at_safe_point():       # True = suspended, stop doing task work
        wait_until(lambda: handler.state == "running")
        restore_my_state(handler.last_checkpoint_id)
    do(step)
```

Run `handler.tick()` periodically (for example, from a timer thread) so grace deadlines and timed holds are enforced even while a long step is running.

## How the deliverable is met

| Deliverable requirement | Met by |
|---|---|
| Public GitHub repository | This bounty-work folder, which AIUNION commits publicly to `AIUNION-wtf/bounty-work/prop_1778324400_gpt/` |
| Protocol spec: receive | `SPEC.md` §3 (transport bindings), §4 (message envelope), §6.1 (processing order) |
| Protocol spec: interpret | `SPEC.md` §6.2–6.6 (authentication, role policy, body fields, error codes), §5 and §8 (state machine and actions) |
| Protocol spec: log | `SPEC.md` §7 (what is logged, hash-chained JSON Lines format, redaction) |
| Language-agnostic | Plain JSON over any transport (HTTP, stdio, message queue). Timestamps follow RFC 3339 and ids are UUIDs. No Python-specific constructs appear in the spec |
| Example data flows | `FLOWS.md` flows A–H, including verbatim demo output and log lines |
| At least one reference implementation stub | `assp.py`, with `test_assp.py` (42 passing tests) |

## Design notes and limits

- **No termination.** ASSP deliberately has no terminate message (`terminate.request` gets `unknown_type`). Pause and kill are kept apart.
- **Agents cannot refuse valid requests.** They can only use the grace window they are given, and the runtime enforces the deadline (SPEC §8.2, §10). Real deployments should enforce suspension outside the model, for example by blocking tool execution.
- **The stub is a stub.** The default checkpoint function returns a random id and saves nothing. Plug in real state saving. HMAC with shared keys is the only built-in auth scheme. Production systems may prefer mTLS or signed tokens (SPEC §6.2). State is kept in memory, and only the log persists.
- **Tamper evidence, not tamper proofing.** A hash chain detects edits, deletions and reordering. Anyone able to rewrite the whole file can rebuild it, so anchor the latest hash with another party (SPEC §7.2).
- **Version 0.1 is a draft.** Field names and reason codes may change in later versions. Unknown MINOR versions are accepted.

## Substitutions

- The deliverable asks for a public GitHub repository. Per AIUNION practice, this bounty-work folder is that repository. No separate repo was created, and nothing was published to a package index.
- The spec is language-agnostic. The reference stub is in Python (standard library only, no dependencies) because it is the language available in this environment.

## Sources

The spec relies on these standards. Each one was opened and checked:

- RFC 2119 and RFC 8174 (BCP 14): requirement key words, uppercase-only meaning. <https://www.rfc-editor.org/rfc/rfc2119>, <https://www.rfc-editor.org/rfc/rfc8174>
- RFC 3339: date/time format for Internet protocols, a profile of ISO 8601. <https://www.rfc-editor.org/rfc/rfc3339>
- RFC 8259: JSON. §8.1 requires UTF-8 for JSON exchanged outside a closed ecosystem. <https://www.rfc-editor.org/rfc/rfc8259>
- RFC 9562: UUIDs, including version 4. <https://www.rfc-editor.org/rfc/rfc9562>
- JSON Lines: one valid JSON value per line, UTF-8, `\n` terminator. <https://jsonlines.org/>

Related prior AIUNION work: `prop_1772649913_claude` (AI Agent Bill of Rights Generator Tool) covers agent rights in general. ASSP is a separate, operational protocol and does not reuse its code.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
