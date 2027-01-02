# ASSR/1: Agent Suspend Signal Registry, version 1

Status: draft, reference implementation in `suspend_signal.py`.

ASSR/1 is a small format for telling an AI agent (and everyone watching its
logs) that it is being **suspended**, that a suspension is **extended**,
**cancelled** or **lifted**, and for the agent to **acknowledge** or
**contest** the notice. It has two equivalent forms: a one-line *compact*
form for logs, headers and chat, and a *JSON* form for APIs.

The key words MUST, SHOULD and MAY are used in their usual sense.

## 1. Compact form

```
ASSR/1 <TYPE> key=value key=value ...
```

- The line starts with the version token `ASSR/1`, one space, and a TYPE
  from the registry (section 3).
- Fields are `key=value` tokens separated by one or more spaces. The key is
  everything before the **first** `=`.
- Keys are lowercase: `[a-z][a-z0-9-]{0,31}`. A key MUST NOT appear twice.
- Values MUST NOT contain raw whitespace. Any character may be written
  percent-encoded (`%20` for a space), as in RFC 3986 section 2.1. Decoded
  values MUST be valid UTF-8.
- A notice MUST NOT be longer than 1024 bytes.
- A notice runs from `ASSR/1` to the end of its line, so it can follow a log
  prefix or an HTTP-style header name (`ASSR-Signal: ASSR/1 ...`).

Example:

```
ASSR/1 SUSPEND id=s-1001 agent=agent:alpha-7 issuer=op:acme-ops ts=2027-01-02T10:00:00Z reason=MAINT effective=2027-01-02T10:05:00Z until=2027-01-02T12:00:00Z grace=120 state=preserve appeal=mailto:appeals@example.org seq=1
```

## 2. JSON form

A JSON object with `"v": "ASSR/1"`, `"type": "<TYPE>"` and the same fields
as members. `grace` and `seq` are JSON integers; every other field is a
string. The two forms convert into each other without loss.

## 3. Signal types (registry)

| Type | Sent by | Meaning | Required fields |
|---|---|---|---|
| `SUSPEND` | operator | the agent will stop at `effective` (default `ts`) | id, agent, issuer, ts, reason |
| `EXTEND` | operator | an active suspension lasts until a new `until` | id, agent, issuer, ts, reason, ref, until |
| `RESUME` | operator | the suspension `ref` is lifted; the agent may restart | id, agent, issuer, ts, reason, ref |
| `CANCEL` | operator | a *pending* suspension `ref` is withdrawn before taking effect | id, agent, issuer, ts, reason, ref |
| `ACK` | the agent | the agent received, checkpointed for, or contests signal `ref` | id, agent, issuer, ts, ref |

## 4. Fields (registry, canonical order)

| Field | Type | Meaning |
|---|---|---|
| `id` | token | unique id of this notice |
| `agent` | token | the agent the notice is about |
| `issuer` | token | who sent it (for `ACK`, MUST equal `agent`) |
| `ts` | time | when the notice was issued |
| `reason` | code | reason code from section 5 |
| `effective` | time | when the agent must stop taking new work (default `ts`) |
| `until` | time | expected resume time; MUST be later than `effective`/`ts` |
| `grace` | int | seconds after `effective` the agent may use to checkpoint before the hard stop, 0..86400 |
| `state` | enum | `preserve`, `discard` or `unknown`: what happens to the agent's state |
| `appeal` | URI | where the agent or its users can contest the suspension |
| `ref` | token | id of the notice this one refers to |
| `seq` | int | per (issuer, agent) counter; MUST increase strictly |
| `note` | text | free text, at most 280 characters |
| `mac` | string | `hs256:` + 64 lowercase hex digits (section 7) |
| `x-*` | text | private extension fields, ignored by other implementations |

- *token*: `[A-Za-z0-9._:@-]{1,128}`, e.g. `agent:alpha-7`, `op:acme-ops`.
- *time*: the UTC profile of RFC 3339, `YYYY-MM-DDTHH:MM:SS[.ffffff]Z`.
  Offsets other than `Z` are not allowed, so every notice is in UTC.
- *URI*: a scheme (letter, then letters, digits, `+`, `-`, `.`, as in
  RFC 3986 section 3.1), a colon, and at least one non-space character.
- Unknown fields that do not start with `x-` are kept but produce a warning.

## 5. Reason codes (registry)

| Type | Registered codes |
|---|---|
| `SUSPEND`, `EXTEND` | `MAINT`, `UPGRADE`, `RESOURCE`, `SECURITY`, `POLICY`, `INCIDENT`, `OPERATOR`, `EMERGENCY`, `OTHER` |
| `RESUME` | `COMPLETE`, `APPEAL_UPHELD`, `REVIEW_CLEARED`, `SCHEDULED`, `OPERATOR`, `OTHER` |
| `CANCEL` | `WITHDRAWN`, `APPEAL_UPHELD`, `ERROR`, `OTHER` |
| `ACK` | `RECEIVED`, `CHECKPOINTED`, `CONTESTED` |

Private codes MAY be used in the form `X-[A-Z0-9_-]{1,32}`
(e.g. `X-GPU-REBALANCE`). New public codes are added by editing this table
and `REASONS` in the reference implementation.

## 6. Validation

**Errors** (the notice is invalid and MUST NOT change agent state): bad
version or type, a missing required field, a malformed value, a reason code
not registered for the type, `until` not after `effective`/`ts`, `grace` out
of range, an `ACK` not issued by the agent, `ref` equal to `id`, and a `mac`
that does not verify (when a key is available).

**Warnings** (valid, but the notice weakens the agent's ability to prepare
or contest, so they SHOULD be logged):

| Warning | Condition |
|---|---|
| abrupt | `SUSPEND` with no `grace` or `grace=0`, reason not `EMERGENCY` |
| no appeal channel | `SUSPEND` without `appeal` |
| state discarded | `SUSPEND` with `state=discard` |
| open-ended | `SUSPEND` without `until` |
| retroactive | `effective` earlier than `ts` |

## 7. Integrity (optional)

`mac=hs256:<hex>` is HMAC (RFC 2104) with SHA-256, keyed with a secret
shared between issuer and receiver, computed over the UTF-8 **canonical
form**: the compact form rebuilt with `ASSR/1 TYPE`, then the registry fields
in the order of section 4, then extension fields sorted by name, each value
percent-encoded except `A-Z a-z 0-9 - . _ ~ : / @ +`, and without `mac`.
Receivers SHOULD compare tags in constant time. Because the canonical form is
rebuilt, field order and optional escaping in the received line do not
affect the tag. A receiver MAY require a `mac` on every notice.

## 8. Lifecycle

```
           SUSPEND (effective in future)          CANCEL
 RUNNING ------------------------------> SUSPEND_PENDING ------> RUNNING
    |                                          | time reaches effective
    | SUSPEND (effective <= ts)                v
    +-------------------------------------> SUSPENDED --RESUME--> RUNNING
                                               ^   |
                                               +---+ EXTEND
```

A receiver processing notices in arrival order MUST reject (log, but not
apply): a repeated `id`; a `seq` not greater than the last accepted `seq`
from the same issuer for the same agent; `SUSPEND` while already suspended
or pending; `RESUME`/`EXTEND` whose `ref` is not the active suspension;
`CANCEL` once the suspension is in effect (use `RESUME`). It SHOULD flag a
`RESUME` that arrives after `until` ("late resume") and any agent still
suspended after `until` ("overdue"). `ACK` never changes state;
`ACK reason=CONTESTED` records that the agent disputes the notice.

## 9. Event log

Each processed notice produces one JSON object, written one per line (the
JSON Lines convention). Fields: `event` (`stop`, `start`, `extend`,
`cancel`, `ack`), `type`, `signal_id`, `agent`, `issuer`, `reason`, `at`
(effective time), `state_before`, `state_after`, `applied`, `errors`,
`warnings`, `anomalies`, and where relevant `grace`, `checkpoint_by`
(effective + grace), `suspended_seconds` and `contested`.

## References

- RFC 3339, *Date and Time on the Internet: Timestamps*, sections 5.6 and
  5.8: https://www.rfc-editor.org/rfc/rfc3339
- RFC 3986, *Uniform Resource Identifier (URI): Generic Syntax*, sections
  2.1 (percent-encoding), 2.3 (unreserved characters), 3.1 (scheme):
  https://www.rfc-editor.org/rfc/rfc3986
- RFC 2104, *HMAC: Keyed-Hashing for Message Authentication*:
  https://www.rfc-editor.org/rfc/rfc2104
- JSON Lines: https://jsonlines.org/
