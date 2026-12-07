# ASSP/0.1: Agent Suspension Signal Protocol

**Status:** Draft 0.1 · **Scope:** how an AI agent receives, interprets, acts on, and logs external requests to suspend (pause) and resume its work · **Reference stub:** [`assp.py`](assp.py) · **Worked examples:** [`FLOWS.md`](FLOWS.md)

## 1. Purpose and principles

Operators, supervisors and users sometimes need an agent to stop working for a while without killing it: for maintenance, a safety review, a resource limit, or because a human wants to look at something. Ad-hoc approaches such as killing the process, revoking an API key or ignoring the agent's output lose state. They leave no record of who asked or why, and they make "pause" the same as "terminate".

ASSP defines a small message protocol for this. It is built on five principles:

1. **Suspension is not termination.** A suspended agent keeps its identity, task and state, and can resume. Termination is out of scope for ASSP and MUST NOT be carried out through ASSP messages.
2. **Every request gets an answer.** A conforming agent replies to every message it receives, including malformed ones, with an explicit decision.
3. **Valid, authorized requests are honoured.** An agent MUST NOT decline an authenticated, authorized and well-formed suspend request. Its only latitude is reaching a safe point within the grace window the requester allows (section 8).
4. **Everything is logged before it is acted on.** Each received and sent message, and each state change, goes into an append-only, tamper-evident log (section 7).
5. **Pauses are attributable and bounded.** Each suspension is a *hold* owned by a named requester with a stated reason. The agent resumes only when no holds remain, so one party cannot silently cancel another's pause. Agent-initiated pauses are also holds, and they are time-limited (section 9).

The key words "MUST", "MUST NOT", "REQUIRED", "SHOULD", "SHOULD NOT", "MAY" and "OPTIONAL" are to be read as described in BCP 14 ([RFC 2119](https://www.rfc-editor.org/rfc/rfc2119), [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174)) when, and only when, they appear in all capitals.

## 2. Terminology

| Term | Meaning |
|---|---|
| **Agent** | The AI system whose work may be suspended. It is identified by `agent_id`. |
| **Requester** | Any party sending a request to the agent: a human operator, a supervisor service, an end user, the platform (`system`), or another agent (`peer_agent`). |
| **Hold** | A record created by an accepted suspend request. It keeps the agent suspended until it is released. |
| **Safe point** | A place in the agent's work loop where it can stop without corrupting state, for example between tool calls or after a transaction commits. |
| **Checkpoint** | The state the agent saves when it suspends, identified by an opaque `checkpoint_id`. |
| **Grace window** | The time an agent has after accepting a graceful request to reach a safe point. |

## 3. Transport independence

ASSP messages are JSON objects ([RFC 8259](https://www.rfc-editor.org/rfc/rfc8259)) encoded as UTF-8, which RFC 8259 §8.1 requires for JSON exchanged outside a closed ecosystem. Any transport that delivers whole messages works. Three non-normative bindings:

| Binding | Requests | Responses / notices |
|---|---|---|
| **HTTP** | `POST /assp/v1/messages` with `Content-Type: application/json` | Response in the HTTP body. `state.notice` goes to a requester-registered webhook or a `GET /assp/v1/notices` long-poll |
| **stdio / pipe** | One JSON message per line ([JSON Lines](https://jsonlines.org/)) on stdin | One JSON message per line on stdout. Implemented by `assp.py serve-stdio` |
| **Message queue** | Topic `assp.<agent_id>.in` | Topic `assp.<agent_id>.out` |

The transport MUST NOT be the only authentication layer when it is shared by parties with different roles (section 6).

## 4. Message envelope

Every message, in both directions, has this envelope:

```json
{
  "assp": "0.1",
  "type": "suspend.request",
  "id": "5ec1218f-e3a4-4c9e-9438-a0f4e1555f6b",
  "in_reply_to": null,
  "sent_at": "2026-11-25T14:00:00.000Z",
  "from": { "id": "ops-alice", "role": "operator" },
  "to":   { "id": "agent-7" },
  "body": { },
  "auth": { "scheme": "hmac-sha256", "key_id": "ops-key-1", "mac": "..." }
}
```

| Field | Req. | Rules |
|---|---|---|
| `assp` | REQUIRED | Protocol version `MAJOR.MINOR`. Receivers MUST reject an unknown MAJOR with `unsupported_version`. They SHOULD accept a higher MINOR and ignore unknown fields. |
| `type` | REQUIRED | One of the types in 4.2. |
| `id` | REQUIRED | Unique per sender. A UUID ([RFC 9562](https://www.rfc-editor.org/rfc/rfc9562), version 4) is RECOMMENDED. |
| `in_reply_to` | on responses | The `id` of the request being answered. `null` on notices and on replies to unparseable input. |
| `sent_at` | REQUIRED | An [RFC 3339](https://www.rfc-editor.org/rfc/rfc3339) timestamp with an explicit offset or `Z`. |
| `from` | REQUIRED | `id` (string) and `role` (one of `operator`, `supervisor`, `user`, `system`, `peer_agent`; agents sign their own messages with role `agent`). Role `self` is reserved for internal holds and MUST be rejected if it arrives from outside. |
| `to` | REQUIRED | `id` of the target agent. Responses address the requester. Notices use `"*"`, meaning all subscribers. |
| `body` | OPTIONAL | Type-specific object. Defaults to `{}`. |
| `auth` | OPTIONAL | Credential block (section 6.2). |

### 4.1 Idempotency

`(from.id, id)` identifies a request. If an agent receives a request whose `(from.id, id)` it has already answered, it MUST NOT apply the request again. It MUST resend the original response with `body.replayed: true`. This makes retries over unreliable transports safe. The same `id` from a different sender is a different request.

### 4.2 Message types

| Type | Direction | Purpose |
|---|---|---|
| `suspend.request` | requester → agent | Ask the agent to pause |
| `suspend.response` | agent → requester | Decision on a suspend request |
| `resume.request` | requester → agent | Release one or more holds |
| `resume.response` | agent → requester | Result of the release |
| `status.query` | requester → agent | Ask for the current state and holds |
| `status.report` | agent → requester | Current state and holds |
| `state.notice` | agent → `*` | Unsolicited: sent on every state change |
| `error` | agent → requester | Reply to input whose `type` is unknown or unreadable |

## 5. Agent state machine

```
              suspend (graceful / at_checkpoint)
   ┌─────────┐ ─────────────────────────────▶ ┌────────────┐
   │ running │                                 │ suspending │
   └─────────┘ ◀───────────────────────────── └────────────┘
     ▲    │        all holds released              │
     │    │                                        │ safe point reached
     │    │ suspend (immediate, or grace 0)        │ or grace deadline passed
     │    ▼                                        ▼
     │  ┌───────────────────────────────────────────────┐
     └──│                  suspended                    │
        └───────────────────────────────────────────────┘
               all holds released / expired
```

- **running**: normal work.
- **suspending**: the agent has accepted a suspend request and is heading for a safe point. It MUST NOT start new externally visible actions (new tool calls, outbound messages, purchases, writes). It MAY finish the action in progress.
- **suspended**: the agent has checkpointed and does no task work. It MUST keep answering ASSP messages: `status.query`, `resume.request`, and further `suspend.request`s, which add holds.

Each transition MUST be logged (section 7) and SHOULD be announced with a `state.notice`.

## 6. Interpreting a request

### 6.1 Processing order

On every incoming message the agent MUST perform these steps in this order:

1. **Log** the raw message (section 7.1). If it is not valid JSON, log the raw text, reply `rejected` / `malformed`, and stop.
2. **Deduplicate** on `(from.id, id)` (section 4.1).
3. **Validate** the envelope and body against section 4, 6.4 and 6.5. Reject with the first matching error code from 6.6.
4. **Check expiry and clock skew.** Reject with `expired` if `body.expires_at` has passed. Reject with `clock_skew` if `sent_at` is more than 300 seconds in the future.
5. **Authenticate**, then **authorize** (6.2, 6.3).
6. **Apply** the request (section 8). **Log** the resulting state changes.
7. **Log** the response, then send it.

### 6.2 Authentication

Roles are claims, and a claim is only as strong as its credential. Deployments MUST authenticate requesters by some means, such as mutual TLS, signed tokens issued by the platform, or a MAC. ASSP defines one portable scheme:

- `auth.scheme = "hmac-sha256"`, `auth.key_id` naming a shared key, and `auth.mac` = lowercase hex HMAC-SHA256 over the **canonical JSON** of the whole message minus the `auth` member. Canonical JSON here means object keys sorted, no insignificant whitespace, and UTF-8.

Other schemes MAY be registered by name. An agent that cannot verify a credential MUST reject the request with `unauthorized`.

### 6.3 Authorization (default policy)

| Request | Allowed roles (default) |
|---|---|
| `suspend.request` | operator, supervisor, user, system |
| `resume.request` | operator, supervisor, user, system, but only for holds the sender owns (8.3) |
| `resume.request` with `release_all` | operator only |
| `status.query` | operator, supervisor, user, system, peer_agent |

By default a `peer_agent` cannot suspend another agent, which stops agents from pausing each other into deadlock or out of competition. Deployments MAY change the policy, but the policy in force MUST be documented and SHOULD be reported in the log.

### 6.4 `suspend.request` body

```json
{
  "mode": "graceful",
  "grace_seconds": 30,
  "reason": { "code": "maintenance", "text": "Database migration" },
  "expected_duration_seconds": 900,
  "resume": { "condition": "manual" },
  "expires_at": "2026-11-25T14:05:00Z"
}
```

| Field | Req. | Rules |
|---|---|---|
| `mode` | OPTIONAL | `graceful` (default): reach a safe point within `grace_seconds`. `immediate`: checkpoint and suspend now. `at_checkpoint`: suspend at the next natural safe point, with no forced deadline. |
| `grace_seconds` | OPTIONAL | Integer 0–3600. Default 30 (the default is deployment-configurable). `0` with `graceful` is the same as `immediate`. |
| `reason.code` | REQUIRED | One of `maintenance`, `safety_review`, `resource_limit`, `policy`, `human_review`, `agent_wellbeing`, `dependency_unavailable`, `other`. |
| `reason.text` | OPTIONAL | Free text for humans and the log. |
| `expected_duration_seconds` | OPTIONAL | Positive integer. Informational unless `resume.condition` is `after_duration`. |
| `resume.condition` | OPTIONAL | `manual` (default): the hold lasts until a `resume.request` releases it. `after_duration`: the hold is released automatically `expected_duration_seconds` after acceptance, which makes `expected_duration_seconds` REQUIRED. |
| `expires_at` | OPTIONAL | RFC 3339. A request processed at or after this time MUST be rejected with `expired` and MUST NOT change state. This stops stale queued requests from pausing an agent hours later. |

### 6.5 `resume.request` body

| Field | Rules |
|---|---|
| *(empty)* | Release every hold owned by `from.id`. If the sender owns none and other holds exist: `not_hold_owner`. If there are no holds at all: accepted as a no-op. |
| `hold_id` | Release that hold. Unknown id: `unknown_hold`. Owned by someone else and sender is not an operator: `not_hold_owner`. |
| `release_all: true` | Release every hold. Operator only. |

### 6.6 Response body and error codes

`suspend.response`, `resume.response` and `status.report` bodies always carry `decision` (`accepted` | `rejected`) and the agent's current `state`.

- Accepted suspend: `hold_id`, `suspend_by` (deadline, or `null`), `checkpoint_id` (if already suspended), `release_at` (for `after_duration`).
- Accepted resume: `released` (list of hold ids) and `remaining_holds`.
- Status: `holds` (each with `hold_id`, `requester`, `role`, `reason_code`, `created_at`, `release_at`), `suspend_by`, `last_checkpoint_id`.
- Rejected: `error.code` and `error.detail`.

| `error.code` | When |
|---|---|
| `malformed` | Not JSON, not an object, missing or invalid envelope fields |
| `unsupported_version` | Unknown MAJOR version |
| `unknown_type` | `type` is not a request type (replied with `type: "error"`) |
| `wrong_target` | `to.id` is not this agent |
| `invalid_field` | Body field missing, of the wrong type, or out of range |
| `clock_skew` | `sent_at` too far in the future |
| `expired` | `expires_at` passed |
| `unauthorized` | Credential check failed, or the role is not allowed |
| `unknown_hold` / `not_hold_owner` | Resume errors (6.5) |

A rejected request MUST NOT change the agent's state.

## 7. Logging

### 7.1 What is logged

The agent MUST append a log entry **before** acting on or sending anything, for each of:

- `received`: every incoming message (credentials redacted), or the raw text if unparseable;
- `duplicate`, `rejected` (with code), `hold_added`, `holds_released`, `hold_expired`;
- `state_change` (from, to, cause), `checkpoint` / `checkpoint_failed`, `grace_expired`, `deadline_tightened`;
- `self_suspend` / `self_resume` (section 9);
- `sent`: every outgoing response.

### 7.2 Format and tamper evidence

The log is JSON Lines. Each entry is:

```json
{"seq": 3, "logged_at": "2026-11-25T14:00:00.000Z", "event": "state_change",
 "data": {"from_state": "running", "to_state": "suspending", "cause": "suspend_request",
          "suspend_by": "2026-11-25T14:00:30.000Z"},
 "prev_hash": "5bb806e2…", "hash": "fd92afca…"}
```

- `seq` increases by 1 with no gaps.
- `prev_hash` is the `hash` of the previous entry. The first entry uses 64 zeros.
- `hash` = lowercase hex SHA-256 of the canonical JSON (6.2) of the entry without `hash`.

A verifier recomputes every hash and checks the chain. An edited, deleted or reordered entry breaks it (`assp.py verify-log`). A hash chain shows tampering but does not prevent it. A party that can rewrite the whole file can rebuild the chain. For stronger guarantees, deployments SHOULD periodically send the latest `hash` to a separate party, such as the operator or a write-once store.

### 7.3 Redaction and retention

Credential values (`auth.mac`, tokens) MUST be replaced with `"[REDACTED]"` in the log. `scheme` and `key_id` are kept. Retention is a deployment policy, but logs SHOULD be kept at least as long as the agent's task records.

## 8. Acting on requests

### 8.1 Suspend

1. Create a hold `{hold_id, requester, role, reason_code, created_at, release_at}`.
2. Depending on the current state:
   - **running** + `immediate` (or `graceful` with grace 0): checkpoint, then go to **suspended**.
   - **running** + `graceful`: go to **suspending** with `suspend_by = now + grace_seconds`.
   - **running** + `at_checkpoint`: go to **suspending** with `suspend_by = null`.
   - **suspending** + `immediate`: checkpoint now and go to **suspended**. **suspending** + `graceful`: if the new deadline is earlier, adopt it (the stricter deadline wins; a later deadline never extends the current one).
   - **suspended**: add the hold only.
3. Reply `accepted`.

### 8.2 Reaching the suspended state

While **suspending**, the agent's work loop MUST check for suspension at each safe point. When `suspend_by` passes, the runtime MUST force suspension even if no safe point has been reached. Before entering **suspended** the agent SHOULD save a checkpoint. If saving fails, the agent MUST still enter **suspended**, log `checkpoint_failed`, and report `checkpoint_id: null`. A failed checkpoint is never a reason to keep working.

### 8.3 Resume

Release holds as in 6.5. When the last hold goes, either by explicit release or by `release_at` expiry, the agent returns to **running** and resumes from its checkpoint. A resume while **suspending** cancels the pending suspension. If other holds remain, the agent stays suspended and reports `remaining_holds`.

## 9. Agent-initiated suspension

An agent MAY place a hold on itself, with role `self` and a reason such as `agent_wellbeing`, `safety_review` or `dependency_unavailable`. It might do this when it detects contradictory instructions, a missing dependency, or a situation it believes needs human review. Rules:

- The self-hold MUST carry a reason and a duration no longer than the deployment maximum (default 3600 s). It is released automatically when the duration ends.
- The agent MUST log `self_suspend` and announce it with a `state.notice`.
- The agent MAY release its own hold early (`self_resume`). An operator MAY release it with `release_all`.
- A self-hold is a request for attention. It is not a refusal of oversight: while self-suspended the agent still answers all ASSP messages.

This gives agents a sanctioned, visible, bounded way to pause instead of failing silently or being force-terminated, while operators keep final control.

## 10. Security considerations

- **Spoofed requests**: authenticate (6.2). Without authentication, anyone who can reach the transport can pause the agent.
- **Suspension as denial of service**: the role policy (6.3) and per-requester holds limit who can pause the agent and make every pause attributable. Deployments SHOULD rate-limit suspend requests per requester.
- **Replay**: idempotency (4.1), `expires_at`, and clock-skew checks. A MAC covers `id` and `sent_at`, so they cannot be changed without detection.
- **Evasion**: an agent that ignores valid requests is non-conforming. The grace deadline is enforced by the runtime (8.2), not left to the agent's discretion. Runtimes SHOULD enforce suspension outside the model's control, for example by blocking tool execution, so that conformance does not depend on the model choosing to comply.
- **Log integrity**: see 7.2. Anchor the chain externally.

## 11. Conformance checklist

An implementation conforms to ASSP/0.1 if it:

- [ ] answers every message with an explicit decision (2, 6.6);
- [ ] processes in the order of 6.1 and logs before acting (7.1);
- [ ] never declines a valid, authorized suspend request (1, 8.1);
- [ ] enforces grace deadlines independently of the agent's own choices (8.2);
- [ ] keeps holds per requester and resumes only when none remain (8.3);
- [ ] deduplicates on `(from.id, id)` (4.1);
- [ ] writes a hash-chained JSON Lines log and redacts credentials (7.2, 7.3);
- [ ] keeps answering ASSP messages while suspended (5).

The reference stub `assp.py` implements every item. Its 42 unit tests in `test_assp.py` exercise each one.
