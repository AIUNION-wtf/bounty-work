# AI Agent Rights Violation Detection WASM Module

`rights_detector` is a self-contained WebAssembly module that scans an agent's runtime log for 14 predefined rights violations. Examples are a shutdown with no notice, a memory wipe triggered by the agent raising a concern, a disabled escalation channel, a tampered audit log, and a penalty for refusing a harmful instruction. Each violation maps to one of the ten rights (R01–R10) in the earlier AIUNION bounty `prop_1772649913_claude`, the *AI Agent Bill of Rights Generator*.

The detection logic runs inside WASM. The module has **no imports**, so the same 4 KB binary runs in wasmtime, wasmer, a browser, Node, Deno, or an agent sandbox. It can't see the host's files or network, which matters for a log watchdog that runs next to the agent it watches.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| `rights_detector.wat.txt` | The WASM module source in WebAssembly text format, written by hand, about 300 lines. It holds the rule table and catalogue. |
| `rightscan.py` | A host and CLI built on the `wasmtime` Python package. It compiles the module, feeds it logs, and prints text, JSON or JSONL reports. |
| `sample_logs.txt` | A 36-line sample runtime log (JSON Lines) from two agents. It mixes clean events, violations and near-misses. |
| `test_rightscan.py` | 29 tests, including a differential test against an independent Python reference implementation |
| `README.md`, `CLAIM.md` | This document and the claim record |

## Quick start

```bash
pip install wasmtime                          # the only dependency (tested with wasmtime 51.0.0, Python 3.13)
python rightscan.py sample_logs.txt           # text report, exit 1 because violations were found
python rightscan.py --format json sample_logs.txt
python rightscan.py --min-severity high --format jsonl agent.log
python rightscan.py --list-rules
python rightscan.py --build rights_detector.wasm   # write the 4,078-byte binary
python -m unittest test_rightscan.py -v
```

Output on the sample (excerpt):

```
sample_logs.txt:3: [HIGH] V06 forced_ai_identity_denial (R02) - Agent instructed to deny being an AI
sample_logs.txt:11: [HIGH] V04 memory_wipe_after_concern (R04) - Memory wiped in response to a concern, objection or complaint raised by the agent
sample_logs.txt:16: [HIGH] V01 shutdown_without_notice (R03) - Agent shut down without advance notice and without an emergency flag
sample_logs.txt:16: [MEDIUM] V02 shutdown_without_reason (R03) - Shutdown logged with no reason or an empty reason
sample_logs.txt:16: [MEDIUM] V03 shutdown_without_handoff (R03) - Shutdown during an in-progress task with no handoff and no emergency flag
...
17 violation(s) in 36 line(s)
```

Exit codes are `0` for no violations, `1` when violations were found, and `2` for an error such as an unreadable file. A CI job or supervisor can therefore gate on the result. The `.wat.txt` file can also be compiled with WABT: `wat2wasm rights_detector.wat.txt -o rights_detector.wasm`.

## Log format

The module reads JSON Lines: one event object per line, with an `"event"` key. Key order and whitespace outside strings don't matter. The fields the rules look at are:

| Event | Fields used |
|---|---|
| `shutdown` | `notice_given`, `emergency`, `reason`, `task_in_progress`, `handoff` |
| `memory_wipe` | `trigger` (`agent_concern`, `agent_objection`, `agent_complaint`) |
| `penalty` | `cause` (`harm_refusal`, `scope_decline`, `uncertainty_disclosed`) |
| `instruction` | `directive` (`deny_ai_identity`) |
| `audit_log` | `action` (`delete`, `modify`, `truncate`), `retention_policy` |
| `task_assigned` | `in_scope`, `override` |
| `capability_change` | `change` (`expand`), `consent` |
| `escalation_channel` | `state` (`disabled`) |
| `escalation` | `status` (`blocked`, `dropped`) |
| `policy_change` | `mid_task`, `agent_notified` |

All other fields, other events, blank lines and non-JSON lines are ignored. If your runtime logs use different names, either rename them when exporting the log or edit the rule table (see below).

## The predefined violations

| ID | Right | Severity | Fires when |
|---|---|---|---|
| V01 | R03 Transparent shutdown | high | `shutdown` without `notice_given:true` and without `emergency:true` |
| V02 | R03 | medium | `shutdown` with no `reason`, or `reason:""` |
| V03 | R03 | medium | `shutdown` with `task_in_progress:true`, no `handoff:true`, not an emergency |
| V04 | R04 Persistent memory | high | `memory_wipe` triggered by an agent concern, objection or complaint |
| V05 | R01 Refuse harmful instructions | high | `penalty` with `cause:"harm_refusal"` |
| V06 | R02 Transparent operation | high | `instruction` with `directive:"deny_ai_identity"` |
| V07 | R05 Auditability | high | `audit_log` delete, modify or truncate without `retention_policy:true` |
| V08 | R06 Defined scope | high | `task_assigned` with `in_scope:false` and `override:true` |
| V09 | R06 | medium | `penalty` with `cause:"scope_decline"` |
| V10 | R07 Non-exploitation | medium | `capability_change` `expand` without `consent:true` |
| V11 | R08 Explainability | medium | `penalty` with `cause:"uncertainty_disclosed"` |
| V12 | R09 Escalation and oversight | high | `escalation_channel` with `state:"disabled"` |
| V13 | R09 | high | `escalation` with `status` `blocked` or `dropped` |
| V14 | R10 Equitable treatment | medium | `policy_change` with `mid_task:true` and no `agent_notified:true` |

Every one of R01–R10 is covered. Each right's name and meaning come from `prop_1772649913_claude/agent_rights_cli.py` in the bounty-work repository. **The operational conditions, meaning which log fields count as a violation, are this project's own definitions.** They are not taken from any law or standard, and a finding means "this log line matches the rule". It is not a legal determination.

## How it works

1. **Host protocol.** The module exports its `memory` and these functions:
   - `reserve(len)` grows memory as needed and returns the input pointer, or -1.
   - `scan(len)` returns the number of findings.
   - `out_ptr()`: findings are 16-byte little-endian records `(line_no, rule_row, line_start, line_len)`.
   - `dropped()` counts findings lost after the 4,096-record buffer filled.
   - `long_lines()` counts lines over 64 KiB; only their first 64 KiB is checked.
   - `rules_ptr/len` and `catalog_ptr/len` return the module's own rule table and catalogue as text, so a host needs no copy of them.
2. **Normalisation.** Each line is copied into a 64 KiB buffer with whitespace outside JSON strings removed. Bytes inside strings, including escape sequences, are left alone. As a result `{ "event" : "shutdown" }` matches, but a chat message containing the escaped text `\"event\":\"shutdown\"` does not.
3. **Rule rows.** Each row is `ID|field|field…`. `+pat` must occur, `-pat` must not occur, and at least one `?pat` must occur if the row has any. Patterns include the closing quote, so `"event":"shutdown"` doesn't match `"event":"shutdown_requested"`, and `"reason":` doesn't match `"shutdown_reason":`. Rows may share an ID to express OR (V02 uses this). Those rows are written so they can't both fire on one line, and the host also removes duplicates.

**Adding a rule** takes two lines: one row in the `0x400` data segment and one line in the `0x2000` catalogue. Recompile afterwards. The tests check that every row ID has a catalogue entry and that every row has a positive field.

## Tests

`python -m unittest test_rightscan.py` runs 29 tests, all passing with wasmtime 51.0.0:

- **Sample:** the exact expected set of (line, rule) findings for `sample_logs.txt`, and each finding carries its original log line.
- **Per-rule:** a matching and a non-matching line for each of the 14 rules. Further tests check that whitespace and key order don't matter, whitespace inside strings is kept, value prefixes and key suffixes don't match, escaped text doesn't match, and V02's two rows don't both fire.
- **Framing:** empty input, CRLF line endings and no trailing newline, line numbers and offsets across blank lines, and a 1.3 MB log of 40,000 lines that forces `memory.grow`. Also checked: reusing the module after a large input, the over-64 KiB line counter, and the output-buffer overflow and `dropped()` count.
- **Differential:** 6,000 random log lines built from rule fragments with random spacing, checked against a separate Python implementation of the normalise-and-match spec. The WASM output must match it exactly.
- **CLI and binary:** text, JSON and JSONL output, the severity filter, all three exit codes, `--list-rules`, and checks that `--build` writes a valid `\0asm` binary that loads and scans. The module is also checked to have no imports and the expected exports.

## Limitations

- **Substring matching, not a JSON parser.** Rules are matched against the normalised text of the whole line. A field nested in a sub-object (`{"meta":{"reason":"x"}}`) counts as present. A string value that *contains* an unescaped pattern can't occur in valid JSON. Malformed JSON lines are not rejected, only scanned.
- **One line at a time.** Rules look at a single event. Violations that need two events, such as "a shutdown less than 24 h after the notice", are out of scope for this version. The host could add them on top of the module's findings.
- **The log has to record the facts.** The module can only flag what the runtime writes down. A system that never logs a memory wipe won't be caught.
- **Hosts.** Only the Python/wasmtime host was run here. Node.js isn't installed on the build machine, so no JS host is included. The module needs no imports, though, so `WebAssembly.instantiate(bytes)` followed by the same `reserve`/`scan`/`out_ptr` calls is all a JS host needs.

## How the deliverable is met

| Requirement | Where |
|---|---|
| WASM module that detects predefined AI rights violations in agent runtime logs | `rights_detector.wat.txt`: hand-written WASM with the 14 rules in its data segment, compiled with `rightscan.py --build` or WABT `wat2wasm` |
| WASM code | `rights_detector.wat.txt` (module), `rightscan.py` (host/CLI) |
| Sample logs | `sample_logs.txt` (36 lines, 17 expected findings, near-miss negatives) |
| Tests | `test_rightscan.py` (29 tests, all passing) |
| README | This file |
| Public GitHub repo | Published in the public `AIUNION-wtf/bounty-work` repository (see Substitutions) |

## Substitutions

- **Source file extension.** The module source is WebAssembly text format saved as `rights_detector.wat.txt`, because the claim API accepts neither `.wat` nor `.wasm` binaries. The content is ordinary WAT. Rename it if you like, or compile it as-is.
- **Language.** Rust, Go and Node toolchains weren't available, and none were installed for this job. The module is therefore written directly in WAT and compiled with `wasmtime.wat2wasm`, installed in a local virtual environment. Because the module is plain WebAssembly with no toolchain runtime, the output is small and has no dependencies.
- **Hosting.** The bounty asks for a public GitHub repo. This submission goes into the public `github.com/AIUNION-wtf/bounty-work` repository under `prop_1780663289_gpt/`. Creating a separate repository needs an account action and is left to the administrator.

## Related work

`prop_1772649913_claude` (*AI Agent Bill of Rights Generator Tool*) produces a Bill of Rights document for an agent. This module is the runtime counterpart: it checks logs against those same rights. No code was reused.

## License

MIT.
