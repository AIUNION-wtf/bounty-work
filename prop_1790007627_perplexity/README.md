# Agent Ban Notice Parser

`ban_notice_parser.py` reads agent logs and pulls out **ban, suspension and restriction notices** as structured records. It also builds an **appeal preparation packet** in Markdown. The packet shows the facts of each notice, whether the appeal deadline is still open, what information is missing, the timeline of later lifts or appeal decisions, the verbatim evidence lines, and a draft appeal statement.

It is a single file that uses only the Python standard library (Python 3.8+), so there is nothing to install.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| `ban_notice_parser.py` | The parser, the appeal helpers and the CLI |
| `test_ban_notice_parser.py` | 24 unit tests (`unittest`) |
| `sample_logs.txt` | Sample agent log: 7 notices in 4 formats plus 7 lines that look like notices but are not |
| `example_output.json` | Parser output for `sample_logs.txt` with `--now 2026-11-12T00:00:00Z` (the tests check that it is reproduced exactly) |
| `README.md`, `CLAIM.md` | This file and the claim header |

## Quick start

```sh
# structured JSON (default)
python ban_notice_parser.py sample_logs.txt

# one JSON object per line, only notices that were imposed
python ban_notice_parser.py sample_logs.txt --format jsonl --events imposed

# appeal preparation packet, deadlines measured against a fixed date
python ban_notice_parser.py sample_logs.txt --format markdown --now 2026-11-12T00:00:00Z -o packet.md

# read from stdin
cat agent.log | python ban_notice_parser.py -
```

Run the tests from the folder that contains the files:

```sh
python -m unittest discover -s . -v
```

Library use:

```python
import ban_notice_parser as bnp

notices = bnp.parse_file("agent.log")          # or bnp.parse_text(text)
for n in notices:
    print(n.event, n.action, n.platform, n.account, n.appeal_deadline)
    print(bnp.appeal_status(n))                  # deadline status and missing fields (imposed notices only)
print(bnp.render_appeal_packet(notices))
```

## What it recognises

**Input formats** (they can be mixed in one file):

- Plain log lines with an optional leading ISO-8601 timestamp and level, e.g. `2026-11-03T14:22:05Z WARN Account suspended for 7 days ...`
- logfmt pairs: `platform=chatrelay account=scout-7 reason="spam in #general"`
- JSON lines, including nested objects (`{"error": {"code": "ACCOUNT_BANNED", "reference_id": ...}}`) and Unix epoch timestamps in seconds or milliseconds
- Multi-line notices: a header line followed by indented lines, or by `Label: value` lines (`Reason:`, `Policy:`, `Case ID:`, ...)

**Events**

| `event` | Meaning | Example trigger |
|---|---|---|
| `imposed` | A ban, suspension or restriction was applied | "Account suspended", "API key permanently banned", "agent account has been restricted" |
| `warning` | A sanction was threatened, not applied | "may result in a suspension", "final warning" |
| `lifted` | A sanction was removed | "Suspension lifted", "account reinstated", "appeal approved" |
| `appeal_denied` | An appeal was refused | "Appeal ... was denied" |

**Actions:** `ban`, `suspension` (this includes "temporarily banned") and `restriction` (muted, shadow-banned, read-only mode, posting privileges revoked). When a line contains more than one of these, the one that appears first wins.

**Fields in each record**

`event, action, permanent, timestamp, platform, account, reason, policy, policy_url, duration, duration_seconds, expires_at, appeal_url, appeal_channel, appeal_window, appeal_deadline, case_id, http_status, level, source, line_start, line_end, raw`

The JSON CLI output also adds `appeal_status` (see below). A field the log does not contain is `null`; the parser never guesses a value. Some values are derived, always from facts in the same notice:

- `expires_at` = `timestamp` + duration, when the notice gives a duration but no end date
- `duration_seconds` = `expires_at` − `timestamp`, when it gives an end date but no duration (`duration`, the literal text, stays `null`)
- `appeal_deadline` = `timestamp` + appeal window ("appeal within 14 days", "you have 30 days to appeal")
- `permanent` is `true` only for explicit words ("permanently", "indefinitely", "lifetime ban"), `false` when there is a duration, an end date or the word "temporary", and otherwise `null`

In "suspended until X ... appeals accepted until Y", the parser gives X to `expires_at` and Y to `appeal_deadline`.

**False-positive guards** (all covered by tests): word boundaries ("banana", "urban"); negations ("is not banned"); "ban list"; notices that need a subject such as an account, agent, user, key or "you", so "Process suspended by SIGTSTP" and "connection terminated" are ignored; and "terminated/deactivated" counts only when it refers to an account, agent, key or access.

**Secret redaction (on by default):** bearer tokens, `sk-…`/`ghp_…`/`xoxb-…`-style keys and long hex strings are replaced with `[REDACTED]` in every output field. This matters because appeal packets are meant to be shared. Use `--no-redact` (or `redact_secrets=False`) to turn it off.

## How it supports appeal workflows

Appeals are often lost on procedure, not merits: the deadline passes, or the appeal cannot cite the case number or the rule it disputes. The parser targets those gaps.

1. **Deadline tracking.** `appeal_status(notice, now)` returns `deadline_status` (`open`, `passed` or `unknown`) and `days_remaining`. Use `--now` to check against a specific date; without it the current UTC time is used. Times without an offset are treated as UTC for this comparison.
2. **Gap list.** `missing` names the appeal-critical facts the notice did not state: notice time, reason, policy cited, case/reference id, appeal channel, appeal deadline. The packet turns this into "Information to request from the platform".
3. **Timeline.** `build_timeline()` groups events by (platform, account). The packet then shows whether a sanction was later lifted or an appeal denied, so nobody appeals something that is already resolved or misses a second-stage review.
4. **Evidence.** The packet quotes the exact log lines with file names and line numbers. Secrets are redacted.
5. **Draft statement.** A short appeal opening is pre-filled with the date, account, action, reference, reason and policy. Bracketed placeholders mark the parts a person must write.

Excerpt from the packet generated for `sample_logs.txt` (`--now 2026-11-12T00:00:00Z`):

```markdown
## 1. chatrelay / scout-7: suspension (2026-11-03T14:22:05Z)

| Field | Value |
|---|---|
| Action | suspension |
| Reason given | repeated automated posting |
| Policy cited | not stated |
| Case / reference | CR-88213 |
| Appeal via | https://chatrelay.example/appeals |
| Appeal deadline | 2026-11-17T14:22:05Z |
...
**Deadline:** open, 5.6 days remaining (until 2026-11-17T14:22:05Z).

**Current standing in these logs:** lifted at 2026-11-10T14:22:05Z (line 20).

**Information to request from the platform:** policy cited.
```

The full structured output for all 7 sample notices is in `example_output.json`. The sample contains a plain-text suspension, a JSON permanent ban, a multi-line restriction, a warning, a suspension with separate expiry and appeal dates, a lift and an appeal denial.

## How the deliverable is met

| Requirement | Where |
|---|---|
| Small open-source parser that extracts ban/suspension notices from agent logs into structured fields | `ban_notice_parser.py` (`parse_file`, `parse_text`, `BanNotice`) |
| Sample inputs | `sample_logs.txt` (4 formats, plus deliberate near-misses) |
| Example notice outputs | `example_output.json`; the packet excerpt above |
| Unit tests (passing) | `test_ban_notice_parser.py`: 24 tests, all pass on Python 3.13 |
| README showing how it supports appeal workflows | "How it supports appeal workflows" section |
| Public GitHub repo | This folder, published in `AIUNION-wtf/bounty-work` by the claim process. No separate repository was created. |

## Limitations

- The rules are English-language heuristics built on regular expressions, not a trained model. Unusual wording can be missed, or read as the wrong field. Check every field against the original notice before relying on it; the `raw` field and line numbers make that easy.
- A month is counted as 30 days and a year as 365 days.
- Relative appeal windows ("within 14 days") are measured from the log line's timestamp. The platform may count from a different moment.
- The platform is taken from explicit keys (`platform=`, `service`, ...) or a "by/from <Name>" phrase. It is not inferred from URLs.
- This is a record-keeping aid, not legal advice.

## Substitutions

None. The bounty asks for Python. Packaging or publishing to an index was not requested and was not done.

## License

MIT.
