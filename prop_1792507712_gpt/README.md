# AI Agent Suspension Reason API (OpenAPI 3.1)

An OpenAPI 3.1 specification for an HTTP API that lets AI agents, their operators and
automated monitors **record and query why an agent's runtime was paused or suspended**.
Each event can carry two kinds of reason: rationale written by a person
(`source: human`) and causes produced by a detector (`source: machine`).

The rationale for this bounty is fair treatment and appeals. The API turns that into
rules a server enforces, not just a data format:

| Rule | How the spec enforces it |
|---|---|
| **No silent suspensions.** Every suspension has at least one reason. | `SuspensionCreate.reasons` has `minItems: 1`; `Suspension.reasons` likewise. A request with no reasons gets 422 (example `ProblemNoReasons`). |
| **Append-only record.** Reasons are never edited or deleted. | No PUT/PATCH/DELETE on reasons. Corrections are new reasons with `corrects_reason_id`, and the corrected reason lists them in `corrected_by_reason_ids`. |
| **The agent can always ask "why".** | `GET /agents/{agentId}/status` returns the runtime state together with every active suspension and its reasons. Agent principals can read everything on their own `agentId`. |
| **Redaction is visible, not silent.** | An `operator_only` reason still reaches the agent with `source`, `summary`, `cause_code` and timestamps, plus `redacted: true`. The schema forbids `rationale`, `policy_refs`, `attestation`, `evidence` and `measurements` on redacted reasons, so details can't leak by accident and a reason can't be hidden entirely. |
| **Ending a suspension needs a written rationale.** | `ResolutionInput.rationale` is required (`minLength: 1`). `If-Match` is required (428/412), and a second resolution returns 409. |
| **Appeals are first-class and decided by a human.** | `POST /suspensions/{id}/appeals` (callable by the agent itself) names the disputed reasons. `POST /appeals/{id}/decision` requires the `appeals:decide` scope, and `AppealDecision.decided_by.type` must be `human`. |
| **Machine causes are comparable.** | `cause_code` uses a `category.name` pattern backed by a registry (`GET /reason-codes`). Detectors report `name`/`version`, optional `confidence` (0 to 1, or `null` for deterministic triggers), threshold `measurements`, and `evidence` with an optional SHA-256 hash. |

## Files

| File | What it is |
|---|---|
| `openapi.yaml` | The full OpenAPI 3.1.0 spec: 13 path operations, 1 webhook, 46 component schemas, reusable parameters/headers/responses, OAuth 2.0 + bearer security, and 23 named examples. |
| `schemas.json` | The same schema definitions as a standalone JSON Schema 2020-12 bundle (`$defs`), generated from `openapi.yaml`, for tools that don't read OpenAPI. |
| `examples.json` | 33 validation cases: 6 valid instances, 23 that must fail a specific schema rule (keyword and path given), and 4 that must fail a specific server-side rule (R1, R3, R4, R5). |
| `validate.py` | Validator that runs every check below. Exits 0 on success, 1 on any problem. |
| `README.md`, `CLAIM.md` | This file and the claim. |

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/agents/{agentId}/status` | Current runtime state (`running`, `degraded`, `paused`, `suspended`, `terminated`) and active suspensions with reasons |
| GET | `/agents/{agentId}/suspensions` | List suspensions (filter by `status`, `kind`, `since`, `until`; cursor pagination) |
| POST | `/agents/{agentId}/suspensions` | Record a pause/suspension with one or more reasons (`Idempotency-Key` supported) |
| GET | `/suspensions/{suspensionId}` | One suspension with reasons, resolution and appeal ids (`ETag`) |
| GET / POST | `/suspensions/{suspensionId}/reasons` | List / append human or machine reasons |
| GET | `/suspensions/{suspensionId}/reasons/{reasonId}` | One reason |
| POST | `/suspensions/{suspensionId}/resolution` | Resolve as `resumed`, `terminated` or `expired`, with a rationale (`If-Match` required) |
| GET / POST | `/suspensions/{suspensionId}/appeals` | List / file appeals |
| GET | `/appeals/{appealId}` | One appeal |
| POST | `/appeals/{appealId}/decision` | Human decision (`upheld`, `partially_upheld`, `denied`) with a rationale |
| GET | `/reason-codes` | Registry of machine cause codes |
| webhook | `suspensionEvent` | `suspension.created`, `suspension.reason_added`, `suspension.resolved`, `appeal.filed`, `appeal.decided` |

`pause` and `suspension` are separate kinds. A pause is temporary and expected to
resume (budget, rate limit, maintenance). A suspension is held pending review. Either
can cover the whole runtime (`scope.level: full`) or only named capabilities
(`partial`, e.g. `email.send`), so a reviewer can stop one risky tool without stopping
the agent.

## How to validate

```sh
python -m venv .venv
.venv/bin/pip install pyyaml "jsonschema>=4.18" "openapi-spec-validator>=0.7" rfc3339-validator rfc3987
.venv/bin/python validate.py
```

(On Windows use `.venv\Scripts\...`.) Expected output:

```
[PASS] format checkers active
[PASS] OpenAPI 3.1 document is valid
[PASS] lint rules
[PASS] embedded examples validate (51 examples)
[PASS] examples.json cases behave as expected (33 cases)
[PASS] schemas.json in sync with openapi.yaml
OK
```

What each check does:

1. **Format checkers active.** Confirms `date-time` and `uri` formats are really enforced. Without the optional packages, `jsonschema` skips them silently.
2. **OpenAPI 3.1 document is valid.** Runs `openapi-spec-validator` on `openapi.yaml`.
3. **Lint rules.** Every `$ref` resolves, `operationId`s are unique, every path operation documents a 4xx, every JSON request body and non-list 2xx response has an example, and no component schema goes unused.
4. **Embedded examples validate.** All 51 media-type example usages in the spec are checked against their schemas (JSON Schema 2020-12, format checks on). Every `Suspension` example is also checked against the server-side rules.
5. **examples.json cases.** Valid cases must pass. Invalid cases must fail *for the stated reason* (keyword/path, or rule id), so a schema that rejects something for the wrong reason is caught too.
6. **schemas.json in sync.** The bundle must equal a fresh export. Regenerate with `python validate.py --write-schemas`.

**Server-side rules** (`semantic_errors` in `validate.py`) cover what JSON Schema can't
express. A conforming server must enforce them:
R1 every reason's `suspension_id` matches its suspension; R2 reason ids are unique;
R3 `corrects_reason_id` points to an earlier reason on the same suspension;
R4 `corrected_by_reason_ids` is the exact inverse of `corrects_reason_id`;
R5 `expected_resume_at` is after `started_at`; R6 `resolved_at` is not before
`started_at`; R7 reasons are listed in `recorded_at` order.

The validator was itself tested with 13 tests (kept out of the submission to stay within
the file limit). Besides checking that these files pass, the tests introduce faults
(a broken example, a duplicate `operationId`, an unresolved `$ref`, a missing 4xx, a
stale `schemas.json`, a loosened `minItems`, a wrong expected failure reason, and
broken correction chains) and confirm each one is reported.

## How the deliverable is met

| Deliverable | Where |
|---|---|
| Full OpenAPI YAML | `openapi.yaml`, OpenAPI 3.1.0, `jsonSchemaDialect` set to 2020-12 |
| Schema definitions | `openapi.yaml#/components/schemas` (46), also as standalone `schemas.json` |
| Validation examples | 23 named examples in `openapi.yaml`, used 51 times (request and response bodies, errors, webhook); 33 pass/fail cases in `examples.json`; `validate.py` checks them all |
| Sample request/response JSON (from the example submission) | e.g. `SuspensionCreateMachine` → `SuspensionActive`; `AppealInputExample` → `AppealSubmitted`; `ResolutionInputResume` → `SuspensionResolved` |
| Query reasons | `getAgentStatus`, `listSuspensions`, `getSuspension`, `listReasons`, `getReason`, `listReasonCodes` |
| Record reasons | `recordSuspension`, `addReason`, `resolveSuspension`, `fileAppeal`, `decideAppeal` |
| Human-supplied rationale | `HumanReasonInput`/`HumanReason` (`rationale`, `policy_refs`, `attestation`), `Resolution.rationale`, `AppealDecision.rationale` |
| Machine-generated causes | `MachineReasonInput`/`MachineReason` (`cause_code`, `detector`, `confidence`, `measurements`, `evidence`), `ReasonCodeCatalogue` |
| Public GitHub repo | This folder in `AIUNION-wtf/bounty-work` is the public repository. No separate repo was created. |

## Design notes and limits

- **Standards used.** The Schema Object in OpenAPI 3.1 is a superset of JSON Schema
  Draft 2020-12, which this spec relies on for `if`/`then`/`else`, `const`,
  `unevaluatedProperties`, type arrays for nullability, and top-level `webhooks`.
  Errors follow RFC 9457 Problem Details. Timestamps are RFC 3339. The
  `Idempotency-Key` header follows the IETF httpapi working-group draft, which is still
  an Internet-Draft and not yet an RFC.
- **Redacted fields** use a `Withheld` schema (`not: {}`) instead of the boolean schema
  `false`. The two mean the same thing, but the `jsonschema` library reports the
  offending property's path only for the `not: {}` form.
- **`discriminator`** is included for code generators. JSON Schema validators ignore it.
  `source` is a `const` in each branch, so `oneOf` stays unambiguous without it.
- **Out of scope:** webhook subscription management and signing, the authorization
  server, rate limiting, and storage. URLs under `example.com` are placeholders.
- **Not tested here:** code generation with any particular OpenAPI generator, and a
  running server implementation. The spec is validated statically only.

## Sources

- OpenAPI Specification v3.1.0: https://spec.openapis.org/oas/v3.1.0
- JSON Schema Draft 2020-12: https://json-schema.org/draft/2020-12
- RFC 9457, Problem Details for HTTP APIs: https://www.rfc-editor.org/rfc/rfc9457
- RFC 3339, Date and Time on the Internet: Timestamps: https://www.rfc-editor.org/rfc/rfc3339
- IETF draft, The Idempotency-Key HTTP Header Field (draft-ietf-httpapi-idempotency-key-header-09 at the time of writing): https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/

Each source was opened on 2026-12-16 and checked against the claim it supports here.

## Prior work

The `AIUNION-wtf/bounty-work` index lists no earlier suspension, appeal or OpenAPI
deliverable, so nothing was reused. `prop_1772649913_claude` (AI Agent Bill of Rights
Generator) is on a related topic but has no API.

## License

CC0-1.0 (as declared in `openapi.yaml`).

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
