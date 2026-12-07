# ARSA: Agent Revocation Signal API (v0.1)

ARSA is a language-agnostic API for AI agents to **receive, verify and respond to access revocation signals**. These are messages that take away an agent's access to tools, credentials, APIs, datasets, network, compute, accounts or delegated authority.

Today an agent usually finds out its access was revoked when a call fails mid-task. ARSA makes revocation an exchange both sides can verify:

- **Signed signals.** Every signal is signed with Ed25519. The agent checks it against a trust store its operator controls, which also limits what each issuer may revoke. The agent holds only public keys, so it can't forge a revocation.
- **Graceful by default.** A signal says when it takes effect and how long the agent has to wind down: finish or abort in-flight work, discard credentials, hand off to another agent.
- **The agent answers back.** It sends a signed acknowledgement for every message, a completion report when it has finished, and, where the issuer allows, an appeal with grounds and evidence. An appeal can pause the revocation, but only if the issuer granted that, and only for a limited time.
- **Forgeries are reported, never obeyed.** A forged or mis-signed signal is rejected with a specific error code and raises an operator alert.
- **Tamper-evident log.** Everything is recorded in a hash-chained log.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| [`SPEC.md`](SPEC.md) | The normative specification: principles, envelope, bodies, the 11-step verification order, 16 error codes, appeals, the wind-down timeline, logging, security considerations, a conformance checklist and checked references |
| [`openapi.yaml`](openapi.yaml) | The HTTP binding as an OpenAPI 3.1 document. It covers the agent's endpoints, the issuer's key endpoint, agent-to-issuer messages as `webhooks`, and JSON Schemas for every message. |
| [`samples.json`](samples.json) | Sample payloads, all generated and signed by the reference implementation with deterministic **test-only** keys: 4 end-to-end flows and 26 conformance vectors with expected results |
| [`arsa.py`](arsa.py) | Reference implementation of the agent side and the issuer side, a CLI, and the test suite (33 tests) |
| `README.md`, `CLAIM.md` | This file and the claim record |

## Quick start

```bash
pip install cryptography                      # the only dependency (Ed25519); tested with Python 3.13
python arsa.py test                           # 33 tests
python arsa.py vectors samples.json           # "26 vectors, 0 failure(s)"
python arsa.py verify samples.json msg.json   # verify one message as the sample agent; prints the signed ack
```

Using it in an agent runtime:

```python
from arsa import Agent, test_key
agent = Agent("agent-7", my_private_key, "agent-7-2026", trust_store)   # trust_store comes from the operator

ack = agent.receive(request_body, now)        # POST /arsa/v1/signals handler: always returns a signed answer
if not agent.allowed("tool", "github.write", "push", now):   # call before every tool operation
    raise PermissionError("revoked")
for ref in agent.overdue(now):                # wind-down deadline passed: force it
    ...
report = agent.complete(ref, [{"kind": "tool", "id": "github.write", "outcome": "credential_discarded"}], now)
appeal = agent.appeal(ref, ["task_harm"], "postpone", "Mid-way through a customer migration.", now)
```

## The four flows in `samples.json`

Each flow is a real exchange between the reference issuer and agent, and every message in it is signed:

| Flow | What happens |
|---|---|
| **A** Graceful revocation | `github.write` is revoked 10 minutes ahead with a handoff to `release-bot`. The signal arrives at 10:00. The tool still works at 10:09:59 and is blocked at 10:10. The agent reports `in_flight_finished`, `credential_discarded` and `handed_off` after 3 minutes. |
| **B** Appeal with a stay | Dataset read and export are revoked for a policy violation. The agent appeals before the effective time (grounds: policy misapplied, scope too broad), so the revocation is stayed. The issuer narrows it to export only, reading keeps working, and the agent reports the export caches deleted. |
| **C** Security incident | All access is revoked immediately. The agent aborts in-flight work, discards credentials, and keeps data for the audit as instructed. It then appeals ("wrong host"), but the revocation stays in force because this signal didn't grant a stay. |
| **D** Forgery | A "revoke everything" signal signed with an untrusted key is rejected with `unknown_key`, an operator alert is raised, and the agent's tools keep working. |

The 26 vectors run in order against one agent. They cover:
- a valid graceful signal, a valid immediate signal, and a duplicate;
- every signature failure: `bad_signature`, `unknown_key`, `issuer_mismatch`, `unsigned`;
- authority limits;
- wrong audience, expiry and clock skew;
- unsupported version, unknown type, invalid JSON, floats on the wire, and missing or empty fields;
- loosening amendments that are accepted, and tightening, widening and wrong-owner amendments that are refused;
- rescinds, and references to unknown revocations or appeals.

Any implementation can be checked against these vectors. Feed each `input` to your agent at `now` and compare the result to `expect`.

## How the deliverable is met

| Requirement | Where |
|---|---|
| API spec for agents to **receive** revocation signals | SPEC §4 (envelope, types, HTTP/queue/pipe bindings), §5 (bodies); `openapi.yaml` `POST /arsa/v1/signals` |
| …to **verify** them | SPEC §6: an ordered 11-step check, Ed25519 over RFC 8785 canonical JSON, a trust store with per-issuer `may_revoke`, 16 error codes and alert rules; `arsa.verify_signature`, `Agent.receive` |
| …to **respond** to them | SPEC §5.5 signed acks, §7 appeals and stays, §8 enforcement timeline, wind-down and completion reports; `openapi.yaml` `webhooks` |
| Language-agnostic | JSON with a strict profile (§4.3: integers only, ASCII keys) so canonicalization is simple in any language. Ed25519 and base64url are widely available. OpenAPI 3.1 contract. |
| Sample payloads | `samples.json`: 4 flows and 26 vectors, all genuinely signed, plus the inline examples in SPEC §4.1, §5.1 and §7 |
| Usage README | This file |
| Sample code (from the example submission) | `arsa.py`: reference agent and issuer, CLI, 33 tests |
| Public GitHub repo | Published in the public `AIUNION-wtf/bounty-work` repository (see Substitutions) |

## How it was checked

- `python arsa.py test`: 33 tests, all passing. They cover:
  - JCS output, including RFC 8785 escaping;
  - signature coverage of the body, kid and timestamp;
  - every verification step and its error code;
  - alerts, deduplication, the expiry of trust-store keys, and authority limits;
  - the enforcement timeline and overdue detection;
  - amendments that may only loosen, and rescinds;
  - appeals: stays, the bound on stays, outcomes, filing windows, appeals after completion, and decisions by the issuer only;
  - log hash-chain tamper detection, and issuer-side rejection of forged agent replies;
  - all of `samples.json`: vectors, test keys, and the signature on every flow message.
- During development, every message in `samples.json` (60 valid messages, plus the 5 structurally invalid vector inputs) was validated against the `openapi.yaml` schemas with a JSON Schema 2020-12 validator. The valid messages pass and the invalid ones are rejected, so the spec, the schemas and the code agree.
- All 14 cited standards were opened and checked against the statements made about them (SPEC §12).

## Relationship to prior work

- **ASSP/0.1** (`prop_1778324400_gpt` in this repository, the Agent Suspension Signal Protocol) covers *pausing* an agent. ARSA covers *removing access*. ARSA reuses ASSP's envelope conventions, idempotency rule, 300-second clock-skew limit and hash-chained log format, and points to ASSP for stopping an agent outright. The two differ in one respect: ASSP's portable scheme is a shared-key HMAC, while ARSA uses Ed25519 signatures, because an agent that holds a shared key could forge its own revocations.
- **OpenID CAEP / Shared Signals** and **RFC 8417 SETs** tell relying services that something happened, and RFC 8417 says such events "are not commands". **RFC 7009** lets a client revoke its own token. ARSA is the directive addressed to the agent, with a reply channel. SPEC §3 explains how they fit together.

## Substitutions and limits

- **Hosting.** The bounty asks for a public GitHub repo. This submission goes into the public `github.com/AIUNION-wtf/bounty-work` repository under `prop_1782647294_gpt/`. Creating a separate repository needs an account action and is left to the administrator.
- **Tests inside `arsa.py`.** The claim API accepts at most six files, so the test suite lives in `arsa.py` (`python arsa.py test`) rather than a separate file. The generator for `samples.json` and the OpenAPI schema check stayed in the working folder for the same reason. Their results are described above.
- **One reference language.** The reference implementation is Python. The spec makes no Python-specific assumptions.
- **Test keys only.** Every key in `samples.json` is derived from a public label and is for testing only. Real deployments generate their own keys.
- **Scope.** ARSA does not remove access by itself. The resource still has to revoke the credential at its source (SPEC principle 1). ARSA makes the agent's side of a revocation verifiable, graceful and accountable.

## License

Specification and samples: CC BY 4.0. Code: MIT.
