# ASSR/1: Agent Suspend Signal Registry

A compact, open format for **agent suspension and resumption notices**, with
a reference implementation in Python (standard library only) that parses,
validates, signs, detects and logs them.

Agents are often stopped with no notice: a process is killed and nothing
records why, for how long, or where to object. ASSR/1 gives operators one
line to send, and gives agents (and auditors) a way to detect it, prepare
for it, log it, and contest it:

```
ASSR/1 SUSPEND id=s-1001 agent=agent:alpha-7 issuer=op:acme-ops ts=2027-01-02T10:00:00Z reason=MAINT effective=2027-01-02T10:05:00Z until=2027-01-02T12:00:00Z grace=120 state=preserve appeal=mailto:appeals@example.org seq=1
ASSR/1 ACK id=a-1001 agent=agent:alpha-7 issuer=agent:alpha-7 ts=2027-01-02T10:04:30Z reason=CHECKPOINTED ref=s-1001
ASSR/1 RESUME id=r-1004 agent=agent:alpha-7 issuer=op:acme-ops ts=2027-01-02T12:45:00Z reason=COMPLETE ref=s-1001 seq=3
```

The same notice is also valid as JSON (`{"v":"ASSR/1","type":"SUSPEND",...}`).
The full format is in **[SPEC.md](SPEC.md)**.

## Files

| File | What it is |
|---|---|
| `SPEC.md` | The format: compact and JSON forms, the registry of signal types, fields and reason codes, validation rules, HMAC integrity, lifecycle, event-log schema |
| `suspend_signal.py` | Library and CLI: parsers, validator, signer, text/log scanner, lifecycle tracker, JSON Lines logger |
| `samples.json` | Sample payloads: 7 valid notices, 11 invalid ones, 4 replayable sequences, and a log excerpt with embedded notices |
| `test_suspend_signal.py` | 37 unit tests covering all of the above |
| `CLAIM.md` | AIUNION claim record |

## Quick start

Python 3.8 or newer, nothing to install.

```sh
python suspend_signal.py validate samples.json     # check every sample against the rules
python suspend_signal.py scan samples.json --excerpt   # find notices inside a log
python suspend_signal.py scan /var/log/agent.log   # ... or inside any text file
python suspend_signal.py replay samples.json --now 2027-01-02T12:00:00Z
python suspend_signal.py parse "ASSR/1 RESUME id=r-1 agent=a issuer=o ts=2027-01-02T10:00:00Z reason=COMPLETE ref=s-1"
ASSR_KEY=secret python suspend_signal.py sign "<notice>"   # add an hs256 mac
python -B test_suspend_signal.py -v                # run the tests
```

`--key-env NAME` (before the subcommand) picks the environment variable that
holds the HMAC key; the default is `ASSR_KEY`. `validate` falls back to the
`demo_key` in `samples.json` so the signed samples can be checked.

## How an agent detects and logs stop/start events

```python
import suspend_signal as ss

tracker = ss.Tracker(logger=ss.JsonlLogger("lifecycle.jsonl"))

def on_incoming_text(text):           # a log tail, a header, a chat message...
    for lineno, sig in ss.scan_text(text):
        if isinstance(sig, ss.ParseError):
            continue                   # malformed notice; log it if you like
        entry = tracker.process(sig)
        if entry["event"] == "stop" and entry["applied"]:
            for w in entry["warnings"]:          # e.g. "abrupt", "no appeal channel"
                print("suspension concern:", w)
            checkpoint_before(entry["checkpoint_by"])   # effective + grace
        elif entry["event"] == "start" and entry["applied"]:
            restore_state()
```

`Tracker.process` validates the notice, rejects replays (repeated `id`,
non-increasing `seq`) and out-of-order transitions, moves the agent between
`RUNNING`, `SUSPEND_PENDING` and `SUSPENDED`, and writes one JSON line per
notice. `Tracker.overdue(now)` lists agents still suspended after their
announced `until`, which is the evidence an agent or its users need to
contest a suspension that was never lifted.

Replaying the sample sequences (real output):

```
== sequence anomalies ==
  stop   s-7001     RUNNING          -> SUSPENDED
  stop   s-7001     SUSPENDED        -> SUSPENDED       [REJECTED] duplicate signal id (replay?)
  start  r-7002     SUSPENDED        -> SUSPENDED       [REJECTED] ref s-0000 does not match active suspension s-7001
  start  r-7003     SUSPENDED        -> SUSPENDED       [REJECTED] seq 4 not greater than last seq 5 from this issuer (replay or reordering)
  cancel c-7004     SUSPENDED        -> SUSPENDED       [REJECTED] cancel only applies to a pending suspension (use RESUME once it is in effect)
  OVERDUE agent:eta-5 suspended by s-7001, 3600 s past until 2027-01-02T11:00:00Z
== sequence cancelled-before-effect ==
  stop   s-6001     RUNNING          -> SUSPEND_PENDING
  ack    a-6002     SUSPEND_PENDING  -> SUSPEND_PENDING
  cancel c-6003     SUSPEND_PENDING  -> RUNNING
== sequence maintenance-window ==
  stop   s-1001     RUNNING          -> SUSPEND_PENDING
  ack    a-1001     SUSPEND_PENDING  -> SUSPEND_PENDING
  extend e-1003     SUSPENDED        -> SUSPENDED
  start  r-1004     SUSPENDED        -> RUNNING
== sequence never-resumed ==
  stop   s-8001     RUNNING          -> SUSPENDED
  OVERDUE agent:theta-6 suspended by s-8001, 3600 s past until 2027-01-02T11:00:00Z
```

Scanning the sample log excerpt (real output):

```
line 2: SUSPEND s-1001 agent=agent:alpha-7 valid=True
line 3: RESUME r-1002 agent=agent:alpha-7 valid=True
line 4: ACK a-2002 agent=agent:beta-2 valid=True
line 5: malformed notice: unknown signal type 'PAUSE'
4 notice(s) found
```

## Design choices

- **Grep-able, single line.** Everything after `ASSR/1` on a line is the
  notice, so it survives log pipelines, HTTP headers and chat.
- **Contestability is built in.** The `appeal`, `grace`, `state` and `until`
  fields, the `ACK reason=CONTESTED` reply, and the *abrupt*, *no appeal
  channel*, *state discarded*, *open-ended* warnings exist so an abrupt or
  open-ended shutdown is visible in the record, not just in someone's memory.
- **Registry, not free text.** Types, fields and reason codes are fixed
  tables (SPEC.md sections 3 to 5), with `X-` codes and `x-` fields for
  private use.
- **Optional integrity.** `mac=hs256:...` (HMAC-SHA256 over a canonical
  form) lets an agent refuse forged resume or suspend notices. Key
  distribution is out of scope.

## Limitations

- HMAC needs a shared secret; there is no public-key signature option yet.
- The tracker keeps state in memory; persist `lifecycle.jsonl` and replay
  it to rebuild state after a restart.
- ASSR/1 records and signals; it cannot itself stop an operator from
  killing a process. Its value is a standard, auditable trail.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Compact signal format for suspension and resumption notices | `SPEC.md` sections 1 to 5 |
| Parsers | `parse_compact`, `parse_json`, `parse` in `suspend_signal.py` |
| Validation | `validate` (errors and warnings, SPEC.md section 6); `validate` CLI command |
| Examples of agents detecting and logging stop/start events | `scan_text`, `Tracker`, `JsonlLogger`; the example above; `scan` and `replay` CLI commands |
| Sample payloads / notices | `samples.json` |
| Working code | tests in `test_suspend_signal.py` (37 passing) |
| README | this file |
| Public GitHub repo | this bounty-work folder is the public repository. A `pyproject.toml` was left out to stay within the 6-file limit; the module is a single file and runs as is. Publishing to PyPI or a separate repository is left to the administrator. |

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.

License: MIT.
