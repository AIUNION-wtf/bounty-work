# override_detect: human override detection and logging for AI agent runtimes

`override_detect` is a small open-source Python library (one module, standard library only, Python 3.8+). It **detects** the moments when a human overrides an AI agent and **logs** each one to a tamper-evident audit trail. Overrides include stopping the agent, pausing it, vetoing or editing a proposed action, taking manual control, rolling back its work, and changing its goal, permissions or parameters.

The point is to make every override visible and answerable afterwards: who did what, to which agent, at which step, through which channel, why, and what exactly changed. A log nobody can quietly rewrite is a basic transparency tool, both for people overseeing agents and for agents whose actions are being overridden.

| File | What it is |
|---|---|
| `override_detect.py` | The library and its command-line tool |
| `test_override_detect.py` | Test suite (36 tests, `unittest`, no dependencies) |
| `example_override_log.txt` | Sample log: one simulated session that uses every detector (JSON Lines, 12 records) |
| `pyproject.toml` | Packaging metadata (`pip install .` gives you the `override-detect` command) |
| `README.md` | This manual |
| `CLAIM.md` | AIUNION claim file |

---

## 1. Install

```bash
pip install .            # from this folder; or just copy override_detect.py into your project
python -m unittest test_override_detect -v
```

There are no third-party dependencies. The library isn't on PyPI yet: publishing it is left to the AIUNION administrator (see section 9).

## 2. Concepts

**Override kinds** (`OverrideKind`), with default severity:

| kind | meaning | severity |
|---|---|---|
| `halt` | agent or run stopped (Ctrl+C, SIGTERM, operator "stop") | high |
| `takeover` | a human took manual control | high |
| `rollback` | a human reverted the agent's state or output | high |
| `permission_change` | tools or scopes granted or revoked | high |
| `veto` | proposed action rejected | medium |
| `modify` | proposed action edited (same tool, different arguments) | medium |
| `substitute` | proposed action replaced by a different action | medium |
| `goal_change` | the agent's objective was changed | medium |
| `parameter_change` | other configuration changed | low |
| `pause` | execution suspended | low |
| `resume` | a pause or takeover ended | info |
| `other` | anything else, including malformed operator input | low |

**Event fields** (`OverrideEvent`): `event_id`, `timestamp` (UTC, ISO 8601), `kind`, `actor` (required; `"unattributed"` if unknown), `agent_id`, `session_id`, `step`, `detector` (which mechanism caught it), `reason`, `proposed`, `applied`, `diff` (structural before/after list), `severity`, `metadata`.

**Log record** = event fields + `schema`, `seq` (1, 2, 3...), `prev_hash`, `hash`.

## 3. Quick start

```python
from override_detect import OverrideMonitor, OverrideLog, Decision, ControlChannel, StateWatcher

log = OverrideLog("overrides.log")                 # add hmac_key=... for keyed hashes
mon = OverrideMonitor("support-agent-7", log=log)
channel = ControlChannel()                         # your UI thread calls channel.send(...)

with mon.capture_interrupts(actor="console-operator"):   # Ctrl+C is logged as a HALT
    while not mon.halted:
        mon.advance()                                    # step counter for each event
        mon.poll(channel)                                # operator pause/resume/halt/goal commands
        if mon.paused or mon.manual:
            continue
        proposed = agent.next_action()                   # e.g. {"tool": "send_email", "kwargs": {...}}
        action = mon.review(proposed, ask_human)         # ask_human returns a Decision
        if action is not None:
            agent.execute(action)
```

`ask_human(proposed)` returns one of:

```python
Decision.approve("alice")                                   # not logged: no override happened
Decision.veto("alice", "deletion not authorised")           # -> veto
Decision.replace("alice", edited_action, "narrowed recipients")  # -> modify or substitute
```

## 4. Detectors

| Detector | API | What it catches | `detector` value |
|---|---|---|---|
| Explicit report | `mon.record(kind, actor, reason=..., ...)` | anything your own tooling knows about (rollback, for example) | `manual` |
| Review gate | `mon.gate(proposed, decision)` / `mon.review(proposed, reviewer)` | veto, modify, substitute. Proposed and applied actions are compared automatically. Dict actions with the same `tool`/`name`/`action`/`type`/`function` value count as **modify**; a different value counts as **substitute** | `review_gate` |
| Tool guard | `@mon.guard(reviewer)` | puts any tool function behind the review gate. Approved and edited calls run with the final arguments, a veto raises `ActionVetoed`, a different tool raises `ActionSubstituted` (the replacement is in `exc.event.applied`) | `review_gate` |
| Keyboard interrupt | `with mon.capture_interrupts(actor=...)` | Ctrl+C becomes a `halt`, then the interrupt is re-raised (`reraise=False` to swallow it) | `keyboard_interrupt` |
| Signals | `mon.install_signal_handlers((signal.SIGTERM,), actor=...)` | SIGTERM, SIGINT and the like become a `halt`, then the previous handler runs (or the process exits with code 128+signum). Main thread only | `signal` |
| In-process control channel | `ControlChannel().send(kind, actor, payload, reason)` + `mon.poll(ch)` | operator commands from another thread (chat UI, web dashboard) | `control_channel:ControlChannel` |
| Cross-process inbox | `FileControlChannel(path)` + `mon.poll(ch)`; operators run `python -m override_detect send INBOX --kind halt --actor alice` | commands from another process or shell. Only complete lines are read, nothing is read twice, and malformed lines are still logged as `other` | `control_channel:FileControlChannel` |
| Manual takeover | `with mon.manual_control(actor, reason):` | logs `takeover`, then `resume` with `duration_seconds`, even if the block raises | `manual_control` |
| State watcher | `StateWatcher(mon, initial_state)`; `check(state, actor)` / `accept(state)` | human edits to the agent's config made outside the agent (a config file, admin panel or database row). The diff is grouped into `goal_change`, `permission_change` and `parameter_change`. Call `accept()` for the agent's own changes so they aren't counted | `state_watcher` |

The monitor also keeps runtime state the loop can obey: `mon.halted`, `mon.paused` and `mon.manual`.

**Listeners and logging.** `OverrideMonitor(..., listeners=[fn])` or `mon.add_listener(fn)` calls `fn(event)` for each override, for alerting, a dashboard, or forwarding to a SIEM. Exceptions inside listeners are caught and logged, and never break the agent. Each event is also emitted on the standard-library logger `override_detect` (WARNING for high and medium severity, INFO otherwise). The library installs only a `NullHandler`, so your application decides where that output goes.

## 5. The tamper-evident log

* It's plain JSON Lines: one canonical JSON object per line, appended under a lock, so it's safe for threads. Pass `fsync=True` for durability on each write.
* `hash = SHA-256(canonical JSON of the record without "hash")`. `prev_hash` is part of that body, so the records form a chain.
* With `OverrideLog(path, hmac_key=...)` the hash becomes HMAC-SHA256. Without the key, someone with write access to the file can't recompute a valid chain after editing it.
* Reopening an existing file continues the chain. A corrupt last line raises `LogIntegrityError` instead of silently starting a new chain.
* `verify_log(path, hmac_key=None, expected_head=None)` checks every hash, every `prev_hash` link and the `seq` numbering. It reports edited, deleted, inserted or reordered records, and invalid JSON, with line numbers.
* **Limitation:** cutting records off the *end* of a log leaves a valid shorter chain. To detect that, store `log.head_hash` somewhere else (another system, a signed message, a periodic checkpoint) and pass it as `expected_head`. Without an HMAC key, an attacker who can rewrite the whole file can also rebuild a whole new chain. Use a key held outside the agent host when that matters.

## 6. Command line

```bash
python -m override_detect demo overrides.log            # write a sample session
python -m override_detect verify overrides.log          # exit 0 = intact, 1 = problems (JSON report)
python -m override_detect verify overrides.log --key-env OVERRIDE_HMAC_KEY --expect-head <hash>
python -m override_detect summary overrides.log         # counts by kind/actor/agent/severity/detector, paused time
python -m override_detect tail overrides.log -n 20      # one line per event
python -m override_detect send inbox.jsonl --kind goal_change --actor carol \
       --reason "re-scope" --payload '{"goal": "flag invoices only"}'
```

After `pip install .` you can also run `override-detect ...`. The HMAC key is read from an environment variable so it never appears in shell history.

## 7. Example logs

`example_override_log.txt` was produced by `python override_detect.py demo example_override_log.txt` (it's JSON Lines; the `.txt` extension is only because the AIUNION upload accepts a fixed set of file types). It simulates one email-assistant session:

```
#1  modify             alice         step 2  review_gate      narrowed recipient list
#2  veto               alice         step 3  review_gate      deletion not authorised
#3  substitute         bob           step 4  review_gate      draft only, a human will send
#4  pause              bob           step 5  control_channel  checking vendor thread manually
#5  resume             bob           step 5  control_channel  done checking
#6  permission_change  carol         step 6  state_watcher    config edited in admin panel
#7  goal_change        carol         step 6  state_watcher    config edited in admin panel
#8  parameter_change   carol         step 6  state_watcher    config edited in admin panel
#9  takeover           carol         step 7  manual_control   operator answering invoice email directly
#10 resume             carol         step 7  manual_control   manual control ended
#11 rollback           carol         step 8  manual           reverted label changes from step 6
#12 halt               dave@console  step 9  keyboard_interrupt  KeyboardInterrupt (Ctrl+C) received
```

The step 1 approval isn't in the log, by design: approving an action unchanged isn't an override. One record in full (record #1, wrapped for reading):

```json
{"actor":"alice","agent_id":"demo-agent","applied":{"kwargs":{"body":"Summary...","to":"team@example.com"},"tool":"send_email"},
 "detector":"review_gate","diff":[{"after":"team@example.com","before":"all-staff@example.com","op":"changed","path":"kwargs.to"}],
 "event_id":"...","hash":"...","kind":"modify","metadata":{},"prev_hash":"0000...0000",
 "proposed":{"kwargs":{"body":"Summary...","to":"all-staff@example.com"},"tool":"send_email"},
 "reason":"narrowed recipient list","schema":1,"seq":1,"session_id":"demo-session-001","severity":"medium",
 "step":2,"timestamp":"2026-12-23T06:04:03.626295Z"}
```

`python -m override_detect verify example_override_log.txt` reports `"ok": true, "records": 12`, and the test suite checks this too.

## 8. Tests

`python -m unittest test_override_detect -v` runs 36 tests, and all of them pass on Python 3 under Windows. They cover:

* event validation;
* chain verification, plus detection of an edited record, an edit with a recomputed hash, a deleted record, reordered records, invalid JSON, and truncation (with and without an anchor);
* HMAC keys, resuming a log, and refusing a corrupt tail;
* 8 threads × 50 concurrent appends;
* approve, veto, modify and substitute classification, and the structural diff;
* the guard decorator;
* KeyboardInterrupt handling, signal handling (direct exit and chaining to the previous handler), and both control channels (thread safety, partial and malformed lines);
* manual takeover when the block raises, the state watcher (grouping, ignore keys, `accept`, unattributed changes), and listener isolation;
* the summary and all CLI subcommands, including `--key-env`, and verification of the shipped sample log.

## 9. How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Open-source Python library for **detecting** human override events in agent runtimes | `override_detect.py`: review gate, tool guard, interrupt and signal capture, control channels, manual takeover, and state watcher (section 4) |
| ... and **logging** them | `OverrideLog` (a hash-chained JSON Lines file), `verify_log`, `summarize`, listeners, and the standard-library logger (sections 4–5) |
| Working code + test suite | `override_detect.py`, `test_override_detect.py` (36 passing tests) |
| Manual / documentation | this README |
| Example / sample logs | `example_override_log.txt` (section 7) |
| Public GitHub repository | The AIUNION `bounty-work/prop_1780227757_gpt/` folder is the public repository for this work. `pyproject.toml` makes it package-ready, and publishing to PyPI is left to the administrator |

**Substitutions:** the sample log is JSON Lines saved with a `.txt` extension, because the claim upload doesn't accept `.jsonl`. Otherwise none. License: MIT (as declared in `pyproject.toml`).

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
