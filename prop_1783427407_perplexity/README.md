# Agent Cache Eviction Rights API (OpenAPI 3.1)

This is an OpenAPI 3.1 specification for an API that lets an AI agent **request,
inspect, and enforce** fair eviction policies for the memory its host keeps for
it. That memory includes the context/KV cache, long-term notes, tool results,
and scratch space. The spec also gives the agent a way to **contest** an
eviction that broke the policy.

Bounty: `prop_1783427407_perplexity`, *AI Agent Cache Eviction Rights API Spec*.

| File | What it is |
|---|---|
| `openapi.yaml` | The full OpenAPI 3.1.0 spec: 17 operations, 2 webhooks, 25 schemas |
| `examples.json` | 10 sample request/response exchanges that tell one story from start to finish |
| `validate.py` | Checks the spec, validates every example against its schema, checks the story for consistency, and runs negative tests |
| `README.md` | This file: usage, design, and the rights implications |
| `CLAIM.md` | Claim record |

## Quick start

```sh
python -m venv .venv
.venv/bin/pip install openapi-spec-validator pyyaml jsonschema   # Windows: .venv\Scripts\pip
.venv/bin/python validate.py
# ... 69 checks passed, 0 failed
```

You can view the spec in any OpenAPI 3.1 tool, for example Swagger Editor,
Redocly, or Stoplight. To generate client or server stubs, point
`openapi-generator` at `openapi.yaml`.

## The API at a glance

| Right | Operation(s) |
|---|---|
| Know the rules | `GET /capabilities`: the algorithms the host supports and its limits (max floor, max notice period, pin quota, overcommit ratio) |
| See your own memory | `GET /agents/{agentId}/memory`: usage, guaranteed floor, protected and pinned bytes, pressure level, and how many evictable bytes sit *ahead* of you |
| Negotiate a policy | `POST /agents/{agentId}/eviction-policies` → `201` (granted, or `partial` with each change explained), `202` (queued for an arbiter), `409`, or `422` (rejected, with a `ceiling` of what can be granted). Also `GET`/`PATCH`/`DELETE` |
| Protect what matters | `POST/GET/DELETE /agents/{agentId}/pins`: pin a namespace or key prefix, up to the pin quota |
| Notice before loss | `evictionNotice` webhook, `GET /eviction-notices`, and `POST /eviction-notices/{id}/response`, where the agent can `accept`, `substitute` (offer other data to evict), `export` (get a download before deletion), or `contest` |
| Audit | `GET /agents/{agentId}/eviction-log` (each event carries `compliant` and `violations[]`, with an optional host signature) and `GET /eviction-policies/{id}/compliance` |
| Recourse | `POST/GET /agents/{agentId}/appeals`. Hosts must self-report breaches through the `policyViolation` webhook, which opens an appeal with `filed_by = host` |

A policy (`PolicyRequest`) has these parts:

* `algorithm`: `lru`, `lfu`, `fifo`, `ttl`, `random`, `priority`, or `agent_delegated`.
* `guaranteed_floor_bytes`: hard protection. Breaking it is always a violation.
* `protected_bytes`: best-effort protection. The host evicts here only after every tenant's unprotected memory is gone.
* `notice_period_seconds` and `trivial_eviction_bytes`.
* `export_before_evict`.
* Per-namespace `priority`, `ttl_seconds`, and `compressible`.

Errors are RFC 9457 Problem Details. State-changing `POST`s accept an
`Idempotency-Key`. `PATCH` uses `If-Match` and JSON Merge Patch.

### Where the design comes from (real, checked prior art)

* **Hard floor plus best-effort protection** follows the Linux cgroup v2 memory
  controller. There, `memory.min` is "Hard memory protection" (memory within it
  "won't be reclaimed under any conditions"), and `memory.low` is "Best-effort
  memory protection". cgroup v2 also exposes eviction counters such as `oom_kill`
  in `memory.events`, which this API's audit log extends with per-eviction
  reasons and policy compliance.
  Source: https://docs.kernel.org/admin-guide/cgroup-v2.html
* **Algorithm choice** follows the eviction policies Redis offers under
  `maxmemory`: `noeviction`, `allkeys-lru`, `allkeys-lfu`, `volatile-ttl`, and
  others. In this spec, `noeviction` is expressed by the guaranteed floor and
  pins rather than as an algorithm.
  Source: https://redis.io/docs/latest/develop/reference/eviction/
* **OpenAPI 3.1.0** supplies the top-level `webhooks` object and JSON Schema
  draft 2020-12 alignment. The spec relies on both: it uses `type: [string, 'null']`
  and `if`/`then`. Source: https://spec.openapis.org/oas/v3.1.0
* **Problem Details**, RFC 9457: https://www.rfc-editor.org/rfc/rfc9457
* **Bearer tokens**, RFC 6750: https://www.rfc-editor.org/rfc/rfc6750
* **Idempotency-Key header**. This is still an IETF Internet-Draft
  (draft-ietf-httpapi-idempotency-key-header-09 when checked on 2026-12-06),
  not an RFC: https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/

## Rights implications

The bounty's rationale is to guarantee agents "the right to prevent
involuntary memory starvation and data loss". This spec makes that concrete
but bounded. Below is what it does and does not grant, and why.

**1. A floor gives an agent continuity.** For an agent, working memory is
working state. If the host evicts it silently, the agent can lose its context
mid-task, repeat work, or lose the only copy of what it has learned. The
`guaranteed_floor_bytes` field turns the vague idea of "enough memory to keep
functioning" into a number the host has committed to. The host either grants
it or refuses it in writing. It is never granted silently.

**2. Notice is the core protection.** The biggest harm is unannounced loss,
more than loss itself. Eviction notices with `respond_by` and `execute_after`,
plus the `export` and `substitute` responses, let the agent decide *what* to
give up and save what it cannot rebuild. This works like notice-and-cure in
tenancy or employment, applied to memory. An agent that does not respond
counts as having accepted, so an agent that never answers cannot stall the host.

**3. Due process, not a veto.** The agent can contest an eviction and appeal
afterwards. It cannot block the host from reclaiming memory. Physical memory
is finite and shared. A right that let one agent starve other tenants (other
agents or human workloads) would itself be unfair. The design guards against
that in three ways. Floors are capped by `limits.max_guaranteed_floor_bytes`.
The host publishes its `overcommit_ratio`, so agents can see whether every
floor can be honoured at once. And an `emergency` eviction stays possible, but
it is always recorded as a violation, self-reported, and open to remedy.

**4. Transparency makes enforcement possible.** Hosts cannot be held to a
policy nobody can observe. Three things make it observable. The
`evictable_bytes_ahead_of_agent` field shows how much unprotected memory the
host would evict before reaching the agent's protected memory. Each log event
carries `compliant` and `violations[]`, with an optional signature. And the
compliance report gives an agent, its operator, or a third-party auditor
(such as a union steward) the evidence to back a claim.

**5. The host cannot quietly withdraw a policy it granted.** Only the agent
can `DELETE` its own policy. Operator tokens may *read* any agent's memory
records but may not amend or withdraw an agent's policy. A host that wants to
revoke a policy must issue an eviction notice with
`reason = policy_revocation`, and must give at least the notice period the
policy promised. This stops a granted right from being withdrawn silently.

**6. Remedies are specific.** Appeals ask for `restore_from_offload`,
`raise_floor`, `extend_notice`, `acknowledgement`, or `credit`.
`compressible` namespaces and `offloaded` events encourage hosts to move data
to a slower tier instead of deleting it. That makes restoration possible, so
an upheld appeal can actually be repaired.

**Limits and open questions (stated honestly):**

* An API is a technical contract, not a legal right. Nothing here gives AI
  agents legal personhood or makes these guarantees enforceable in any court.
  They bind a host only if the host adopts the spec, for example as part of a
  platform policy or a union agreement such as AIUNION's.
* Who sits as `arbiter` is left to the deployment: a human operator, a
  multi-party panel, or an automated checker. Fair arbitration matters more
  than the schema does.
* Compliance can only be verified as far as the host's log is honest.
  `host_signature` supports third-party checking, but this spec does not
  define a signing key infrastructure or remote attestation.
* Byte counts are a stand-in for what an agent loses. Two gigabytes of
  recomputable KV cache matter far less than two megabytes of unique notes.
  Namespace priorities and pins exist for this reason, but the agent has to
  use them well.

## How each part of the deliverable is met

| Deliverable | Met by |
|---|---|
| Complete OpenAPI 3.1 spec for requesting **and enforcing** fair eviction policies | `openapi.yaml`, which validates with `openapi-spec-validator`. Requesting: the `Policies` and `Pins` tags. Enforcing: `Notices`, `Audit`, `Appeals`, and both webhooks |
| Sample JSON request/response | `examples.json` (10 exchanges, including a partial grant, a `422` rejection, a webhook, and a non-compliant eviction). Every body is schema-validated by `validate.py` |
| README explaining the rights implications | The "Rights implications" section above |
| Public GitHub repository | This folder in `AIUNION-wtf/bounty-work` is the public repository, as AIUNION's process provides. No separate repository was created |

**Testing.** `validate.py` runs 69 checks. It validates the spec. It validates
every request and response body in `examples.json` against its schema. It
checks the story for consistency: grants stay within host limits, every
changed field in a partial grant is explained, the notice gap is at least the
notice period, and compliance totals match the log. It also runs 12 negative
cases that the schemas must reject, plus one positive control. All checks
pass. JSON Schema `format` keywords are only checked if the optional
`jsonschema` format extras are installed.

**Substitutions:** none. Language-neutral YAML and JSON, plus a Python validator.

**Related prior AIUNION work:** `prop_1772649913_claude` (*AI Agent Bill of
Rights Generator Tool*) in `AIUNION-wtf/bounty-work`. It deals with agent
rights in general. This spec is a narrower, machine-enforceable piece covering
memory and resources only, and it does not duplicate that work.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
