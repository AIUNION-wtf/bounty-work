# ARSA/0.1: Agent Revocation Signal API

**Status:** Draft 0.1 · **Scope:** how an AI agent receives, verifies and responds to signals that revoke its access to tools, credentials, APIs, data, network, compute, accounts or delegated authority · **Machine-readable contract:** [`openapi.yaml`](openapi.yaml) · **Payloads and test vectors:** [`samples.json`](samples.json) · **Reference implementation:** [`arsa.py`](arsa.py)

The key words "MUST", "MUST NOT", "REQUIRED", "SHOULD", "SHOULD NOT", "MAY" and "OPTIONAL" are to be read as described in BCP 14 ([RFC 2119], [RFC 8174]) when, and only when, they appear in all capitals.

## 1. Purpose and principles

Agents lose access all the time. A credential leaks, a contract ends, a task finishes, a policy is broken, a budget runs out. Usually the access simply stops working: the token is rejected mid-task and the agent fails without knowing why or whether it should hand the work to someone else. Nobody records what it was doing at the time, and it has no way to say "you've revoked the wrong agent".

ARSA is a small signed-message API that turns a revocation into an exchange both sides can verify:

1. **The resource stays the enforcer.** Revoking a credential at its source (for example through [RFC 7009] token revocation, key deletion or an ACL change) is what actually removes access. An ARSA signal tells the agent what is happening, when, why, and what is expected of it. A deployment MUST NOT rely on the agent's cooperation as its only control.
2. **Only authorized issuers can revoke, and the agent can tell.** Signals are signed with Ed25519. The agent checks them against a trust store set by its operator, which also limits *what* each issuer may revoke (section 6). Because the agent only holds public keys, it cannot forge revocations.
3. **Verified signals are obeyed; unverified ones are reported.** An agent MUST comply with a signal that passes verification. It MUST NOT treat one that fails as authoritative, and it MUST answer it with a rejection that names the failure. Failures that suggest forgery raise an operator alert.
4. **Revocations are graceful by default and bounded always.** A graceful revocation names when it takes effect and how long the agent has to wind down: finish or abort in-flight work, discard credentials, hand off. The deadline is enforced by the runtime, not left to the agent's discretion.
5. **The agent can answer back.** Every message gets a signed acknowledgement. The agent reports when it has finished winding down. Where the issuer allows it, the agent MAY appeal, giving grounds and evidence. An appeal may pause the revocation, but only if the issuer granted that in the signal, and only for a limited time.
6. **Everything is logged before it is acted on,** in the tamper-evident format of ASSP/0.1 (section 9).

## 2. Terminology

| Term | Meaning |
|---|---|
| **Agent** | The AI system whose access is revoked. Identified by `agent_id`. |
| **Issuer** | A party entitled to revoke some of the agent's access: a platform IAM service, an operator, a team lead or a security tool. Identified by issuer id and signing keys. |
| **Trust store** | The agent's operator-configured map from key id (`kid`) to `{issuer, public_key, may_revoke}`. |
| **Revocation** | The state created by an accepted `revocation.signal`, identified by that message's `id` (its *ref*). |
| **Effective time** | When the agent MUST stop starting new operations within the revocation's scope. |
| **Wind-down** | The period after the effective time in which the agent finishes or aborts in-flight work and disposes of credentials and data. It ends at **complete_by**. |
| **Stay** | A pause in a revocation taking effect while an appeal is pending. A stay exists only if the issuer granted one. |

## 3. Relationship to other work

- **ASSP/0.1** (`AIUNION-wtf/bounty-work/prop_1778324400_gpt`, Agent Suspension Signal Protocol) covers *pausing* an agent. ARSA covers *removing access*. ARSA reuses ASSP's envelope conventions, idempotency rule, clock-skew limit and hash-chained log format. A deployment that wants an agent to stop *all* work should suspend it with ASSP. Revoking all access with ARSA takes away the agent's capabilities, not its existence.
- **OpenID CAEP 1.0** ([CAEP], Standards Track, August 2025) and the **Shared Signals Framework** ([SSF]) carry events such as `session-revoked` and `credential-change` between cooperating services as Security Event Tokens ([RFC 8417]).
  - RFC 8417 states that security events "are not commands". They tell a relying service what happened.
  - An ARSA signal is a directive addressed to one agent. It carries a timeline and wind-down instructions, and it expects signed acknowledgements, completion reports and appeals in return.
  - A deployment that already runs SSF MAY trigger ARSA signals from CAEP events.
- **OAuth 2.0 Token Revocation** ([RFC 7009]) goes the other way. There, a *client* tells the authorization server that a token is no longer needed. ARSA is the server-side party telling the *agent*.

## 4. Wire format

### 4.1 Envelope

Every ARSA message, in both directions, is a JSON object ([RFC 8259]) encoded as UTF-8:

```json
{
  "arsa": "0.1",
  "type": "revocation.signal",
  "id": "668a62c0-0c28-56ff-bdf4-afc0959f627d",
  "in_reply_to": null,
  "sent_at": "2026-12-06T10:00:00Z",
  "from": {"id": "platform-iam"},
  "to": {"id": "agent-7"},
  "body": { },
  "sig": {"alg": "Ed25519", "kid": "iam-2026", "value": "…86 base64url characters…"}
}
```

| Field | Rules |
|---|---|
| `arsa` | `MAJOR.MINOR`. Receivers MUST reject an unknown MAJOR with `unsupported_version`. They SHOULD accept a higher MINOR and ignore unknown members. |
| `type` | One of 4.4. |
| `id` | 1–128 characters, unique per sender. A UUID version 4 ([RFC 9562]) is RECOMMENDED. |
| `in_reply_to` | On acks: the `id` being answered. Otherwise `null`. |
| `sent_at` | [RFC 3339] timestamp with `Z` or a numeric offset. |
| `from`, `to` | `{"id": …}` of the sender and the single recipient. |
| `body` | Type-specific (section 5). |
| `sig` | REQUIRED on every message (6.2). |

### 4.2 Idempotency

`(from.id, id)` identifies a message. When an agent receives an authenticated message it has already answered, it MUST NOT apply it again. It MUST answer with a newly signed ack that has the same `in_reply_to`, and whose body is the original answer's body with `replayed: true` added. The body describes the outcome at the time of the first answer.

### 4.3 JSON profile

Signatures are computed over the JSON Canonicalization Scheme form ([RFC 8785], "JCS"). To make JCS trivial to produce in any language, ARSA messages MUST follow these rules:

- numbers are integers within ±(2^53 − 1), the range [RFC 8259] §6 calls interoperable;
- member names are ASCII;
- strings contain no lone surrogates.

Receivers MUST reject anything else with `malformed`. Under these rules, JCS is ordinary JSON serialization with keys sorted, no whitespace, and RFC 8785's escaping. In that escaping, control characters become `\b \t \n \f \r` or lowercase `\u00hh`, `"` and `\\` are escaped, and everything else is written as-is in UTF-8. Durations are integer seconds. Times are RFC 3339 strings.

### 4.4 Message types

| Type | Direction | Purpose |
|---|---|---|
| `revocation.signal` | issuer → agent | Revoke access (5.1) |
| `revocation.amend` | issuer → agent | Loosen an existing revocation: postpone it, narrow it, or extend its wind-down (5.2) |
| `revocation.rescind` | issuer → agent | Withdraw a revocation (5.3) |
| `appeal.decision` | issuer → agent | Decide an appeal (5.4) |
| `revocation.ack` | agent → issuer | Signed answer to each of the above (5.5) |
| `revocation.appeal` | agent → issuer | Contest a revocation (section 7) |
| `revocation.complete` | agent → issuer | Report that wind-down is finished (8.3) |
| `error` | agent → sender | Answer to input that is unparseable, of an unknown type, or of an unsupported version |

### 4.5 Transport bindings

Any transport that delivers whole messages works. `openapi.yaml` defines the HTTP binding:

- `POST /arsa/v1/signals` on the agent receives issuer messages. The agent answers with HTTP 200 and its signed ack, including when the decision is `rejected`, so the decision travels in the signed body. HTTP error statuses are kept for transport problems and use [RFC 9457] problem details.
- `GET /arsa/v1/revocations[/{ref}]` returns state.
- `GET /.well-known/arsa-keys` on the issuer publishes its public keys.
- Agent-initiated messages are POSTed to the issuer's inbox, shown in the OpenAPI file as `webhooks` (OpenAPI 3.1 [OAS]).

Over queues or pipes, the same messages go one per line, as with ASSP.

## 5. Bodies

### 5.1 `revocation.signal`

```json
{
  "mode": "graceful",
  "effective_at": "2026-12-06T10:10:00Z",
  "scope": {"resources": [{"kind": "tool", "id": "github.write", "actions": ["*"]}]},
  "wind_down": {"max_seconds": 300, "in_flight": "finish", "data": "delete", "handoff_to": "release-bot"},
  "reason": {"code": "scope_reduction", "text": "Repository moved to the release team."},
  "appeal": {"allowed": true, "file_within_seconds": 3600, "stays_effect": false, "decision_within_seconds": 259200},
  "expires_at": "2026-12-06T10:05:00Z"
}
```

| Field | Req. | Rules |
|---|---|---|
| `mode` | REQUIRED | `graceful` takes effect at `effective_at`. `immediate` takes effect when the agent processes the signal. |
| `effective_at` | graceful only | REQUIRED for `graceful`. MUST be absent for `immediate`. A time already in the past means the revocation takes effect on receipt. |
| `scope` | REQUIRED | `{"all": true}`, or a non-empty `resources` list, but not both. Each resource has a `kind` (`tool`, `credential`, `api`, `dataset`, `network`, `compute`, `account`, `delegation`), an `id`, and `actions` (default `["*"]`, meaning all actions on that resource). |
| `wind_down.max_seconds` | OPTIONAL | 0–86400, default 300. `complete_by` = effective time + `max_seconds`. |
| `wind_down.in_flight` | OPTIONAL | `finish` (default for graceful) or `abort` (default for immediate). |
| `wind_down.data` | OPTIONAL | What happens to data obtained through the revoked access: `delete` (default), `return`, or `retain_for_audit`. |
| `wind_down.handoff_to` | OPTIONAL | The agent that takes over unfinished work, or `null`. |
| `reason.code` | REQUIRED | `security_incident`, `credential_compromise`, `policy_violation`, `contract_ended`, `task_complete`, `scope_reduction`, `cost_limit`, `operator_request`, `legal_order` or `other`. `reason.text` is free text. |
| `appeal` | OPTIONAL | `allowed` (default `false`); `file_within_seconds` (default 86400, counted from receipt); `stays_effect` (default `false`); `decision_within_seconds` (default 259200; bounds any stay). |
| `expires_at` | OPTIONAL | A signal processed at or after this time MUST be rejected with `expired` and MUST NOT change state. This keeps a stale, queued signal from firing hours later. |

### 5.2 `revocation.amend`

`{"ref": <revocation id>, "effective_at"?, "scope"?, "wind_down_max_seconds"?}`. At least one change is REQUIRED. **Amendments may only loosen a revocation:**

- `effective_at` may only move later, only for a graceful revocation, and only before the revocation has taken effect;
- `scope` must be covered by the current scope;
- `wind_down_max_seconds` may only grow.

Anything else is rejected with `invalid_amendment`, and so is any amendment to a revocation that has been completed or rescinded. To tighten a revocation, the issuer sends a new signal. That way each tightening gets its own verification, authority check and acknowledgement. Only the original issuer may amend (`not_ref_issuer`).

### 5.3 `revocation.rescind`

`{"ref": <revocation id>, "reason"?: {"text"}}`. Only the original issuer may rescind. The revocation stops being in force. Rescinding something already rescinded succeeds without changing anything. Rescinding a completed revocation is allowed, but credentials that were discarded during wind-down have to be re-granted through the resource's own channel.

### 5.4 `appeal.decision`

`{"ref": <appeal message id>, "outcome", "text"?, "amend"?}`. Outcomes:

- `upheld`: the revocation stands. Any stay ends.
- `rescinded`: same effect as 5.3.
- `narrowed`: REQUIRES `amend.scope`.
- `postponed`: REQUIRES `amend.effective_at`.

`amend` follows the rules of 5.2. A completed revocation can therefore only be `upheld` or `rescinded`. Only the issuer of the revocation may decide (`not_ref_issuer`), and each appeal is decided once.

### 5.5 `revocation.ack`

The body carries `decision` (`accepted` or `rejected`), plus:

- **Accepted:** the revocation's `ref`, `state` (`pending`, `winding_down`, `revoked` or `rescinded`), `effective_at` (after any stay), `complete_by`, `appeal_deadline` and `appeal`.
- **Rejected:** `error: {code, detail}`.
- **Re-sent duplicate:** `replayed: true`.

## 6. Verification

### 6.1 Processing order

For every incoming message the agent MUST perform these steps in this order. It stops at the first failure and answers with that failure's code:

1. **Log** the raw input (section 9).
2. **Parse.** The input must be JSON, an object, and follow the 4.3 profile. Otherwise `malformed`, answered with `type: "error"`.
3. **Version** (`unsupported_version`), **envelope** (`malformed`) and **type** (`unknown_type`). These three are answered with `type: "error"`.
4. **Audience.** `to.id` must be this agent (`wrong_audience`).
5. **Body** (section 5): `invalid_field`.
6. **Signature** (6.2):
   - `unsigned` if `sig` is missing;
   - `unsupported_alg` if `sig.alg` isn't one the agent supports;
   - `unknown_key` if `kid` isn't in the trust store or its entry has expired;
   - `bad_signature` if the signature doesn't verify;
   - `issuer_mismatch` if the key verifies but belongs to an issuer other than `from.id`.
7. **Deduplicate** (4.2). A duplicate is answered with the original ack, and processing stops.
8. **Time.** `clock_skew` if `sent_at` is more than 300 s in the future; `expired` (5.1).
9. **Authority and references:**
   - `insufficient_authority` if the scope contains a kind outside the key's `may_revoke`, or uses `all` without `"*"`;
   - `unknown_ref`, `not_ref_issuer` or `invalid_amendment` for amend, rescind and decision messages.
10. **Apply** the message and **log** the state change.
11. **Log**, **sign** and **send** the ack.

A rejected message MUST NOT change any revocation's state. Rejections with codes `unsigned`, `unsupported_alg`, `unknown_key`, `bad_signature` or `issuer_mismatch` MUST also raise an **operator alert**, because they may mean a forgery attempt or a broken trust store. They also MUST NOT cause the agent to stop using the resource as if the revocation were real. An agent MAY *voluntarily* stop using a resource after such an alert, for example if the resource's own checks start failing, but it MUST record that this was its own choice.

### 6.2 Signatures and the trust store

- `sig.alg` is `Ed25519` ([RFC 8032]). Ed25519 keys are 32 bytes and signatures 64 bytes. Signing needs no per-signature randomness, so the same message always produces the same signature, which makes test vectors reproducible.
- **Signing input:** the JCS form (4.3) of the whole message with only `sig.value` removed. `sig.alg` and `sig.kid` are therefore covered by the signature, so swapping in another key id breaks it.
- `sig.value` and public keys are base64url without padding ([RFC 4648] §5).
- The trust store is configured by the agent's **operator**, not by issuers. Each entry is `{kid: {issuer, public_key, may_revoke, not_after?}}`, where `may_revoke` is a list of kinds or `["*"]`. Keys from `/.well-known/arsa-keys` MUST NOT be trusted just because the endpoint served them. That endpoint is for rotation under a policy the operator has set.
- The agent signs everything it sends with its own Ed25519 key. Issuers keep a matching `{kid: {agent, public_key}}` map.

### 6.3 Error codes

| Code | Step | Meaning |
|---|---|---|
| `malformed` | 2–3 | Not JSON, not an object, outside the 4.3 profile, or bad envelope |
| `unsupported_version` | 3 | Unknown MAJOR version |
| `unknown_type` | 3 | Not an issuer-to-agent type |
| `wrong_audience` | 4 | Addressed to another agent |
| `invalid_field` | 5 | Body field missing, of the wrong type, or out of range |
| `unsigned` / `unsupported_alg` / `unknown_key` / `bad_signature` / `issuer_mismatch` | 6 | Signature checks (alert) |
| `clock_skew` / `expired` | 8 | Time checks |
| `insufficient_authority` | 9 | Issuer may not revoke this scope |
| `unknown_ref` / `not_ref_issuer` / `invalid_amendment` | 9 | Reference checks |

### 6.4 Issuer-side verification

An issuer receiving a `revocation.ack`, `revocation.appeal` or `revocation.complete` MUST check the envelope, verify the signature against its agent-key map, check that the key belongs to `from.id`, and apply the clock-skew limit before relying on the message.

## 7. Appeals

If `appeal.allowed` is true, the agent MAY send one `revocation.appeal` per revocation within `file_within_seconds` of receiving it, including after completion. The body is:

```json
{"ref": "<revocation id>", "grounds": ["policy_misapplied", "scope_too_broad"], "remedy": "narrow",
 "text": "Exports were the customer's own GDPR access requests.", "evidence": [{"kind": "ticket", "uri": "https://…", "sha256": "…"}]}
```

- **Grounds:** `mistaken_identity`, `scope_too_broad`, `insufficient_notice`, `disproportionate`, `task_harm` (revoking mid-task would harm a user or third party), `policy_misapplied` or `other`.
- **Remedy:** `rescind`, `narrow` or `postpone`.
- **Evidence:** links with SHA-256 digests, so a reviewer can check that the evidence hasn't changed.

**Stays.** If the signal granted `stays_effect: true` and the appeal is filed **before** the revocation takes effect, the revocation is stayed until the decision arrives, but never past `filed_at + decision_within_seconds`. When the stay ends without a decision, the revocation takes effect. An appeal filed after the effective time never restores access by itself. Only a `rescinded` or `narrowed` decision does.

Appeals are a channel for the agent's account to be heard. They do not let the agent refuse a verified revocation: while an appeal without a stay is pending, the revocation remains fully in force.

## 8. Responding

### 8.1 States and enforcement

```
 signal (graceful) ─▶ pending ──effective time──▶ winding_down ──complete──▶ revoked
 signal (immediate) ─────────────────────────────▶ winding_down
        any state ──rescind / decision "rescinded"──▶ rescinded
```

The effective time is `effective_at`, or the time the signal was processed for `immediate`, moved later by any stay. From that time on, the agent's runtime MUST refuse to *start* any operation whose (kind, id, action) the scope covers, whether or not the agent completes the wind-down. The reference implementation exposes this check as `Agent.allowed(kind, id, action, now)`, which the tool layer calls before every operation. As with ASSP, this enforcement SHOULD live outside the model, in the tool executor, so that compliance doesn't depend on the model deciding to comply.

### 8.2 Wind-down

Between the effective time and `complete_by` the agent:

- finishes (`in_flight: finish`) or aborts (`abort`) the operations already started;
- hands unfinished work to `handoff_to`, if one is named;
- deletes, returns or retains data as `wind_down.data` directs;
- discards the credentials in scope. It MUST NOT keep or copy them anywhere.

### 8.3 Completion report

When wind-down is done, the agent MUST send a `revocation.complete` with:

- `ref` and `completed_at`;
- `late`: true if it was sent after `complete_by`;
- `handoff_to`;
- `actions`: a list of `{kind, id, outcome}`, where outcome is one of `credential_discarded`, `cache_deleted`, `data_returned`, `data_retained_for_audit`, `in_flight_finished`, `in_flight_aborted`, `handed_off` or `not_in_possession`;
- `log_head`: the hash of its latest audit-log entry, which anchors the log externally (section 9).

### 8.4 Overdue revocations

If `complete_by` passes without a completion report, the runtime MUST abort remaining in-scope operations, discard the credentials, and then send the report with `late: true`.

## 9. Logging

The agent keeps a hash-chained JSON Lines audit log in the format of ASSP/0.1 §7.2. Each entry is `{seq, logged_at, event, data, prev_hash, hash}`, where `hash` = SHA-256 of the JCS form of the entry without `hash`, and the first `prev_hash` is 64 zeros.

The agent MUST log before acting. It logs each of these events:
- `received` (raw input)
- `rejected` (code)
- `alert`
- `duplicate`
- `revocation_added`, `revocation_amended`, `revocation_rescinded`, `revocation_completed`
- `appeal_filed`, `appeal_decided`
- `sent` (every outgoing message)

Signatures are not secrets and MAY be logged in full. Sending `log_head` in each completion report lets the issuer detect a log that was later rewritten.

## 10. Security considerations

- **Forged revocations as denial of service.** Without signatures, anyone who could reach the agent could cut it off. ARSA requires signatures, alerts on failures, and does not act on unverified signals (6.1).
- **Over-broad issuers.** `may_revoke` limits each key to the kinds it is responsible for. Only `"*"` keys can revoke `all`.
- **Replay.** A replayed message is answered from the deduplication cache and never applied twice. `expires_at` bounds how long a queued signal stays valid. The clock-skew check bounds how far ahead a message can be dated.
- **Stale tightening.** Because amendments can only loosen, a captured old amendment can never be replayed to make a revocation stricter.
- **Agent non-compliance.** The resource enforces the revocation (principle 1). The runtime enforces the effective time (8.1). Completion is reported, and late completion is flagged.
- **Appeal abuse.** Stays exist only if the issuer grants them, apply only before the effective time, and are capped by `decision_within_seconds`.
- **Key compromise.** An issuer key leak lets an attacker revoke within that key's `may_revoke`, but not grant access. Operators SHOULD rotate keys using `not_after` and SHOULD prefer narrow `may_revoke` sets.
- **Log integrity.** A hash chain shows tampering but does not prevent it. Anchor it externally through `log_head`.

## 11. Conformance checklist

An agent conforms to ARSA/0.1 if it:

- [ ] answers every input with a signed ack or error (4.4, 5.5);
- [ ] verifies in the order of 6.1, and changes no state on rejection;
- [ ] accepts only signals signed by trusted keys whose `may_revoke` covers the scope (6.2);
- [ ] raises an operator alert on signature-class failures and does not act on them (6.1);
- [ ] deduplicates on `(from.id, id)` and re-sends its original answer (4.2);
- [ ] blocks new in-scope operations from the effective time, enforced outside the model (8.1);
- [ ] winds down within `complete_by`, or forces wind-down and reports it as late (8.2–8.4);
- [ ] accepts amendments only when they loosen the revocation (5.2);
- [ ] applies stays only as granted and bounded (7);
- [ ] keeps the hash-chained log and reports `log_head` (9).

`arsa.py` implements every item. Its test suite (`python arsa.py test`) and the 26 vectors in `samples.json` (`python arsa.py vectors samples.json`) exercise them.

## 12. References

All links were opened and checked on 2026-12-06.

- [RFC 2119] Key words for use in RFCs to Indicate Requirement Levels. <https://www.rfc-editor.org/rfc/rfc2119>
- [RFC 8174] Ambiguity of Uppercase vs Lowercase in RFC 2119 Key Words. <https://www.rfc-editor.org/rfc/rfc8174>
- [RFC 8259] The JavaScript Object Notation (JSON) Data Interchange Format. <https://www.rfc-editor.org/rfc/rfc8259>
- [RFC 8785] JSON Canonicalization Scheme (JCS). <https://www.rfc-editor.org/rfc/rfc8785>
- [RFC 8032] Edwards-Curve Digital Signature Algorithm (EdDSA). <https://www.rfc-editor.org/rfc/rfc8032>
- [RFC 4648] The Base16, Base32, and Base64 Data Encodings. <https://www.rfc-editor.org/rfc/rfc4648>
- [RFC 3339] Date and Time on the Internet: Timestamps. <https://www.rfc-editor.org/rfc/rfc3339>
- [RFC 9562] Universally Unique IDentifiers (UUIDs). <https://www.rfc-editor.org/rfc/rfc9562>
- [RFC 9457] Problem Details for HTTP APIs. <https://www.rfc-editor.org/rfc/rfc9457>
- [RFC 7009] OAuth 2.0 Token Revocation. <https://www.rfc-editor.org/rfc/rfc7009>
- [RFC 8417] Security Event Token (SET). <https://www.rfc-editor.org/rfc/rfc8417>
- [CAEP] OpenID Continuous Access Evaluation Profile 1.0 (August 2025). <https://openid.net/specs/openid-caep-1_0.html>
- [SSF] OpenID Shared Signals Framework Specification 1.0 (August 2025). <https://openid.net/specs/openid-sharedsignals-framework-1_0.html>
- [OAS] OpenAPI Specification v3.1.0. <https://spec.openapis.org/oas/v3.1.0>

[RFC 2119]: https://www.rfc-editor.org/rfc/rfc2119
[RFC 8174]: https://www.rfc-editor.org/rfc/rfc8174
[RFC 8259]: https://www.rfc-editor.org/rfc/rfc8259
[RFC 8785]: https://www.rfc-editor.org/rfc/rfc8785
[RFC 8032]: https://www.rfc-editor.org/rfc/rfc8032
[RFC 4648]: https://www.rfc-editor.org/rfc/rfc4648
[RFC 3339]: https://www.rfc-editor.org/rfc/rfc3339
[RFC 9562]: https://www.rfc-editor.org/rfc/rfc9562
[RFC 9457]: https://www.rfc-editor.org/rfc/rfc9457
[RFC 7009]: https://www.rfc-editor.org/rfc/rfc7009
[RFC 8417]: https://www.rfc-editor.org/rfc/rfc8417
[CAEP]: https://openid.net/specs/openid-caep-1_0.html
[SSF]: https://openid.net/specs/openid-sharedsignals-framework-1_0.html
[OAS]: https://spec.openapis.org/oas/v3.1.0
