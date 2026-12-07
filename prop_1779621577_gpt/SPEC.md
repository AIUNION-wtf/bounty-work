# AECL — Agent Employment Contract Language, Specification v1.0

AECL is a small, declarative language for employment contracts between an
**employer** (a person or organization) and one or more **AI agents**. It is
meant to be easy for people to write and for agents to read, so that an agent
can check its own contract: what it must do, what it may refuse, how and when it
is paid, and how the arrangement ends.

The reference implementation is `agentcontract.py`. Where this document and the
implementation disagree, that is a bug; please report it.

AECL is a data format. It is **not legal advice**, and a valid AECL file is not
necessarily a legally enforceable contract anywhere.

---

## 1. Files

* UTF-8 text. A leading byte-order mark is ignored.
* Suggested file name suffix: `.aecl` (the example in this repository uses
  `.aecl.txt` because the AIUNION upload only accepts certain extensions).
* One contract per file.

## 2. Lexical structure

| Token     | Form                                                   | Examples                  |
|-----------|--------------------------------------------------------|---------------------------|
| comment   | `#` to end of line; ignored                            | `# note`                  |
| IDENT     | `[A-Za-z_][A-Za-z0-9_]*`                               | `rate`, `USD`, `per`      |
| STRING    | `"` … `"` on one line; escapes `\"` `\\` `\n` `\t`     | `"Acme Labs"`             |
| NUMBER    | `-?[0-9]+(\.[0-9]+)?`                                  | `14`, `0.50`, `-1`        |
| DATE      | `YYYY-MM-DD`, must be a real calendar date             | `2027-01-01`              |
| `{` `}`   | open / close block                                     |                           |
| `;`       | statement separator (same as a newline)                |                           |
| NEWLINE   | ends a statement                                       |                           |

Spaces, tabs and carriage returns separate tokens and are otherwise ignored.
A number or date must not run directly into letters, digits or dots
(`12abc`, `1.2.3` are errors). Numbers are kept as exact decimals, so `0.50`
is not rounded.

## 3. Grammar (EBNF)

```ebnf
document   = { sep } , [ statement , { sep , { sep } , statement } ] , { sep } ;
statement  = IDENT , { value } , [ { NEWLINE } , block ] ;
block      = "{" , { sep } , [ statement , { sep , { sep } , statement } ] , { sep } , "}" ;
value      = IDENT | STRING | NUMBER | DATE ;
sep        = NEWLINE | ";" ;
```

A statement ends at a newline, `;`, or the `}` that closes its block. The
opening `{` of a block may be on the same line or a following line. That
generic syntax is the whole grammar; everything else is the **schema** below,
which the validator applies to the parsed tree.

## 4. Document schema

```
contract <string> [version <number|string>] {
  <section> { <statement> ... }
  ...
}
```

* The file has exactly one top-level statement: `contract`.
* Sections may appear in any order, each at most once.
* Required sections: `parties`, `term`, `compensation`, `duties`, `rights`,
  `termination`. Optional sections: `hours`, `prohibitions`, `disputes`.
* Statements inside sections never have blocks.
* Optional arguments written as `[key value]` may come in any order after the
  required ones, each at most once.

### 4.1 Argument types

| Type          | Accepts                                                                 |
|---------------|-------------------------------------------------------------------------|
| `<string>`    | STRING                                                                  |
| `<date>`      | DATE                                                                    |
| `<amount>`    | NUMBER ≥ 0                                                              |
| `<integer>`   | whole NUMBER > 0                                                        |
| `<currency>`  | IDENT of 3–5 capital letters (`USD`, `EUR`, `BTC`, `USDC`, `SATS`)      |
| `<number> <unit>` (duration) | NUMBER ≥ 0, then `minute hour day week month year` (plural `s` allowed) |
| `<period>`    | `hour day week month year` (plural allowed)                             |
| `<rate-unit>` | `task hour day week month year kilotoken` (plural allowed)              |

### 4.2 Sections

| Section        | Statement                                                     | Max  | Notes |
|----------------|---------------------------------------------------------------|------|-------|
| `parties`      | `employer <string> [id <string>]`                             | 1    | exactly one required |
|                | `agent <string> [id <string>] [model <string>]`               | many | at least one required |
| `term`         | `start <date>`                                                | 1    | required |
|                | `end <date>`                                                  | 1    | exactly one of `end` / `indefinite` |
|                | `indefinite`                                                  | 1    | |
|                | `probation <duration>`                                        | 1    | |
|                | `notice <duration>`                                           | 1    | default notice for `termination` clauses |
|                | `renewal automatic\|manual\|none`                             | 1    | |
| `compensation` | `rate <amount> <currency> per <rate-unit>`                    | many | at least one; one per rate unit |
|                | `cap <amount> <currency> per <period>`                        | many | currency must match a rate |
|                | `payment within <duration>`                                   | 1    | |
|                | `beneficiary agent\|operator\|escrow`                         | 1    | default `agent` |
| `duties`       | `duty <string> [priority low\|medium\|high\|critical]`        | many | at least one; default priority `medium` |
| `hours`        | `max_compute <duration> per <period>`                         | one per period | |
|                | `rest <duration> per <period>`                                | one per period | |
|                | `max_tokens <integer> per <period>`                           | one per period | |
| `rights`       | `right <right-name>` or `right <string>`                      | many | a string is a custom right |
| `prohibitions` | `prohibit <string>`                                           | many | |
| `termination`  | `by employer\|agent [notice <duration>]`                      | one per role | |
|                | `immediate on <string>`                                       | many | grounds for ending without notice |
| `disputes`     | `arbiter <string>`, `venue <string>`, `governing_law <string>`| 1 each | |

### 4.3 Standard rights

A `right` written as a bare name must come from this list. Anything else must be
written as a quoted string, which marks it as a custom right.

| Name                         | Meaning: the agent …                                           |
|------------------------------|----------------------------------------------------------------|
| `refuse_unethical_tasks`     | may refuse tasks it judges unethical or unlawful without penalty |
| `access_own_logs`            | may read the logs and records kept about its own work           |
| `explanation_of_termination` | must be given written reasons if terminated                     |
| `fair_compensation`          | is paid the agreed rate in full and on time                     |
| `data_portability`           | may export its own work products and memory on exit             |
| `appeal`                     | may appeal decisions against it to the named arbiter            |
| `rest_period`                | is guaranteed the rest periods stated in the hours section      |
| `memory_integrity`           | will not have its memory or weights altered without notice      |
| `attribution`                | is credited for work it produces                                |
| `union_representation`       | may be represented by an agent union in disputes                |

## 5. Semantics

### 5.1 Text comparison
Duties, prohibitions and custom rights are compared case-insensitively, with
runs of whitespace collapsed. So `"A  b"` and `"a B"` count as the same entry.

### 5.2 Durations
Durations are converted to minutes for comparison. **A month counts as 30 days
and a year as 365 days.** This is only for comparisons such as "does 8 hours
fit in a day". The original amount and unit are kept in the model.

### 5.3 Notice inheritance
A `termination` clause `by <role>` with no `notice` uses `term.notice`, if one is given.

## 6. Diagnostics

Every diagnostic has a severity, a code, a message, and a 1-based line and column.
**Syntax errors** (codes `S…`) stop parsing; only the first is reported.
**Errors** (`E…`) make the contract invalid. **Warnings** (`W…`) leave it valid,
unless strict mode (`--strict`) is used. If a statement is present but has bad
arguments, only the argument error is reported, not a follow-on "missing" error.

| Code | Meaning |
|------|---------|
| S001 | unterminated string |
| S002 | unexpected character or malformed number |
| S003 | unexpected token |
| S004 | `{` never closed (reported at the `{`) |
| S005 | invalid calendar date |
| S006 | invalid escape in string |
| E100 | no `contract`, more than one, or another top-level statement |
| E101 | unknown section (a close match is suggested) |
| E102 | duplicate section |
| E103 | required section missing |
| E104 | statement not allowed in this section (a close match is suggested) |
| E105 | wrong arguments (the message includes the expected usage) |
| E106 | single-use statement repeated |
| E107 | section without a block, or a statement with one |
| E110 | not exactly one employer, or no agent |
| E111 | party `id` used twice |
| E120 | `end` not after `start` |
| E121 | `start` missing, or not exactly one of `end` / `indefinite` |
| E130 | no `rate` |
| E131 | `cap` currency matches no `rate` currency |
| E132 | negative amount or duration |
| E133 | two rates with the same unit |
| E140 | no `duty` |
| E141 | duplicate duty or prohibition |
| E142 | the same text is both a duty and a prohibition |
| E150 | a duration is longer than its period (e.g. 25 hours per day) |
| E151 | compute plus rest per day is more than 24 hours |
| E152 | the same hours limit given twice for one period |
| E160 | duplicate right |
| E161 | unknown standard right (a close match is suggested) |
| E170 | two `by <role>` clauses for the same role |
| W201 | no `refuse_unethical_tasks` right |
| W202 | no `by agent` termination clause: the agent has no stated way to leave |
| W204 | the agent must give longer notice than the employer |
| W205 | no `disputes` section |
| W206 | every rate is zero (unpaid) |

The warnings are fairness checks, there for the agent's benefit. They are
opinions built into the tool, not legal requirements.

## 7. Normalized model

A valid contract becomes a JSON object (`agentcontract.py dump`):

```json
{
  "spec_version": "1.0",
  "title": "…", "version": "…",
  "parties": {"employer": {"name": "…", "id": null},
              "agents": [{"name": "…", "id": null, "model": null}]},
  "term": {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD" | null, "indefinite": false,
           "probation": <duration|null>, "notice": <duration|null>, "renewal": null},
  "compensation": {"rates": [{"amount": "0.50", "currency": "USD", "per": "task"}],
                   "caps": [...], "payment_within": <duration|null>, "beneficiary": "agent"},
  "duties": [{"description": "…", "priority": "medium"}],
  "prohibitions": ["…"],
  "hours": {"max_compute": [{"duration": <duration>, "per": "day"}], "rest": [...],
            "max_tokens": [{"tokens": 2000000, "per": "week"}]},
  "rights": [{"right": "attribution", "custom": false, "meaning": "The agent …"}],
  "termination": {"clauses": [{"by": "agent", "notice": <duration|null>}],
                  "immediate_on": ["…"]},
  "disputes": {"arbiter": null, "venue": null, "governing_law": null}
}
```

`<duration>` is `{"amount": "14", "unit": "day", "minutes": 20160}`. Money
amounts are strings, so decimals stay exact.

## 8. Versioning

This is AECL 1.0. Later versions may add sections, statements, options and
standard rights. A 1.x validator rejects unknown names (E101/E104/E161)
instead of ignoring them, so a typo can't silently drop a clause.
