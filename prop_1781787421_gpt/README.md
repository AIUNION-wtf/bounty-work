# agent-retention

A cross-platform, open-source command-line tool (and Python library) that lets an AI agent **define its own data retention rules and enforce them**. The agent writes a small JSON policy saying how long each kind of data it keeps may live: scratch files, transcripts, caches, or individual entries in a memory log. `agent-retention` shows what the policy would remove, applies it, and writes a **tamper-evident, hash-chained audit log** of every deletion, archive and pruned record.

- Single file (`agent_retention.py`), standard library only, Python ≥ 3.9.
- Runs the same on Windows, macOS and Linux: `pathlib` throughout, `os.replace` for atomic rewrites, case-sensitive globs on every OS, and no shell or OS-specific calls.
- Safe by default: dry run unless `--yes` is given, never follows symlinks, never leaves the data root, never touches its own policy, audit log or archive, and skips any file that changed after the plan was made.

## Why

An agent that controls its data lifecycle needs three things: a declarative statement of its retention choices, a mechanism that carries them out reliably, and evidence afterwards that they were carried out. This tool provides all three. The policy is identified by `agent_id` and fingerprinted by a SHA-256 `policy_sha256`. The enforcer does the work, and every audit entry records which policy version caused it.

## Install / run

There is nothing to install. Run the script directly:

```sh
python agent_retention.py --help
```

Or install it as a package, which gives you the `agent-retention` command:

```sh
pip install .            # from this folder (pyproject.toml included)
agent-retention --help
```

Publishing to PyPI is left to the AIUNION administrator. The package is ready for it, but this submission does not publish it.

## Quick start

```sh
python agent_retention.py init policy.json        # writes an example policy
python agent_retention.py validate policy.json    # checks it (exit 2 if invalid)
python agent_retention.py plan policy.json        # what WOULD be removed; changes nothing
python agent_retention.py enforce policy.json --yes   # apply it and write the audit log
python agent_retention.py verify-audit policy.json    # check the audit log's hash chain
```

Every command accepts `--json` for machine-readable output, so an agent can call it as a tool, and `--root DIR` to point a policy at a different data directory. `plan` and `enforce` accept `--now 2027-01-01T00:00:00Z` to evaluate ages as of a given time, which is useful for testing and replay. Running `enforce` without `--yes` only prints the plan.

Exit codes: `0` OK · `1` errors during enforcement or bad arguments · `2` invalid policy · `3` audit log failed verification (`enforce` refuses to append to a tampered log).

## Usage example

`example_policy.json` (included) is a full example:

```json
{
  "version": 1,
  "agent_id": "agent-example-001",
  "root": "./agent-data",
  "audit_log": ".retention/audit.jsonl",
  "archive_dir": ".retention/archive",
  "protect": ["identity/**", "**/*.keep"],
  "rules": [
    {"name": "scratch", "type": "files", "include": ["scratch/**"], "max_age": "1d", "action": "delete"},
    {"name": "transcripts", "type": "files", "include": ["transcripts/*.json"],
     "max_age": "30d", "max_count": 500, "keep_min": 10, "action": "archive"},
    {"name": "cache", "type": "files", "include": ["cache/**"], "exclude": ["cache/index.json"],
     "max_total_size": "200MB", "action": "delete"},
    {"name": "memory", "type": "records", "file": "memory/events.jsonl",
     "timestamp_field": "ts", "max_age": "90d", "max_records": 10000}
  ]
}
```

Here is a real run against a sample tree (15 transcripts, 4 days apart; a 4-line memory log; a 400-day-old identity file):

```
$ python agent_retention.py plan policy.json
agent: agent-example-001   root: .../agent-data
  delete   scratch/tmp1.txt  (100B; scratch: age 3.0d > max_age)
  archive  transcripts/10.json  (100B; transcripts: age 40.0d > max_age)
  ...
  archive  transcripts/14.json  (100B; transcripts: age 56.0d > max_age)
  prune    memory/events.jsonl  (2/4 records; memory)
total: 6 file(s), 600B, 2 record(s)

$ python agent_retention.py enforce policy.json --yes
applied 7 change(s); audit log: .../agent-data/.retention/audit.jsonl

$ python agent_retention.py plan policy.json
nothing to do: all data is within policy

$ python agent_retention.py verify-audit policy.json
ok: 7 entries verified
```

Transcripts 08 and 09 are also older than 30 days but were kept, because `keep_min: 10` always keeps the newest ten. `identity/keys.json` was never considered because it matches `protect`.

### From Python (an agent calling it in-process)

```python
import agent_retention as ar

policy = ar.load_policy("policy.json")
plan = ar.build_plan(policy)              # nothing changes yet
print(plan.to_dict()["summary"])
result = ar.enforce(policy, plan)         # applies it and appends to the audit log
assert ar.verify_audit_log(policy.audit_log)[0]
```

## Policy reference

| Key | Meaning |
|---|---|
| `version` | Must be `1`. |
| `agent_id` | **Required.** The agent that owns the policy. Written into every audit entry. |
| `root` | **Required** unless `--root` is given. The data directory, resolved relative to the policy file. A filesystem root such as `/` or `C:\` is refused. |
| `audit_log` | Default `.retention/audit.jsonl`, relative to `root`. |
| `archive_dir` | Needed by any rule with `"action": "archive"`. Relative to `root`. Files are moved here with their relative path preserved. |
| `protect` | Globs that are never touched by any rule (legal hold, identity, keys). |
| `rules` | Ordered list; see below. |

**`files` rules.** `include` (required) and `exclude` take globs relative to `root`: `**` matches any number of directories, `*` matches within one directory, `?` matches one character. Limits: `max_age` (`"45s"`, `"90m"`, `"12h"`, `"30d"`, `"2w"`, or seconds), `max_count` (keep the newest N), `max_total_size` (`"200MB"`, binary units, evicting oldest first) and `keep_min` (the newest N are always kept, whatever the limits say). Age is measured from file modification time. `action` is `delete` (default) or `archive`. **A file is governed by the first rule that matches it**, as in a firewall rule list, so put specific rules before broad ones.

**`records` rules.** These apply to a JSON Lines `file` such as an agent memory log. `max_age` with `timestamp_field` (ISO-8601 strings, or epoch seconds/milliseconds; timestamps without a zone are read as UTC) drops old entries. `max_records` then keeps only the newest N remaining lines, with file order taken as chronological order. Lines that are not JSON or have no readable timestamp are **kept**, with a warning: the tool never guesses. Blank lines are dropped. The file is rewritten atomically (temp file, then `os.replace`) and is re-read right before writing, so lines appended after planning are not lost. A records file is never deleted by a `files` rule.

## Audit log

Each line is a JSON object with `ts`, `agent_id`, `policy_sha256`, `rule`, `action`, `path`, `reasons` and either `size` plus the `sha256` of the removed file (with `archived_to` for archives) or `records_removed`, `records_total`, `sha256_before` and `sha256_after`. Each entry also carries `prev` (the previous entry's hash) and `hash` (SHA-256 of the entry itself). Editing, reordering or deleting any line breaks the chain, and `verify-audit` reports the first bad line. This is tamper-*evident*, not tamper-*proof*: someone with write access can rebuild the whole chain. For stronger guarantees, ship the latest `hash` somewhere external, such as a signed commit or a timestamping service.

## Tests

```sh
python -m unittest test_agent_retention -v
```

There are 28 tests. They cover parsing (durations, sizes, globs, timestamps); policy validation errors; each files limit and how they combine; exclude, protect and first-match ordering; the tool never touching its own policy or log; delete and archive with audit entries; empty-directory pruning; idempotence; refusing to act on a stale plan; records pruning by age and count, keeping unparseable lines and preserving `U+2028` inside records; tamper detection; and the CLI end to end, including dry run, exit codes and refusing a tampered log. Result on Windows 11 with Python 3.13: **27 passed, 1 skipped**. The skipped test checks that symlinks are not followed, and it runs only where the OS allows unprivileged symlink creation (Linux and macOS; on Windows, Developer Mode or admin rights are needed).

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Cross-platform open-source executable | `agent_retention.py`: stdlib-only Python CLI, plus the `agent-retention` entry point in `pyproject.toml`; MIT licence declared |
| AI agents define their own retention rules | JSON policy owned by `agent_id` (`example_policy.json`, `init` command, policy reference above) |
| …and enforce them | `plan` / `enforce` commands and the `build_plan` / `enforce` API; hash-chained audit log; `verify-audit` |
| Working code | Demo run shown above (real output) |
| Tests | `test_agent_retention.py` (28 tests) |
| Usage example | "Usage example" section and `example_policy.json` |
| README | This file |
| Public GitHub repo | The AIUNION bounty-work folder for this bounty serves as the public repository. Creating a separate repo or publishing to PyPI is left to the administrator. |

**Substitutions:** none in language. The bounty's "systems-programming" skill tag is met with portable Python rather than a compiled language, which keeps the executable a single, dependency-free file on every OS.

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.
