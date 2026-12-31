# exitlog: Agent Exit-Log Exporter and Verifier

`exitlog` exports an AI agent's **identity, state, tool history and permissions** into a single portable JSON package called an *exit log*. It also ships a **verifier** that checks the package for completeness and tampering. Use it when an agent shuts down or moves to a new host and needs to prove what it was, what it was allowed to do, and what it actually did.

- One file, `exitlog.py`, standard library only. No dependencies and nothing to install. Tested on Python 3.13.
- A command-line tool (`keygen`, `export`, `verify`, `inspect`) and a Python API, including `ExitLogRecorder`, which you embed in a **running** agent so it writes its exit log on exit or SIGTERM.
- 35 unit tests (`test_exitlog.py`), including the official RFC 8032 Ed25519 test vectors.
- Sample input (`sample_agent.json`) and a real signed, exported package (`sample_package.json`).

## Files

| File | Purpose |
|---|---|
| `exitlog.py` | Exporter, verifier, live recorder, CLI, and pure-Python Ed25519 |
| `test_exitlog.py` | Test suite (`unittest`) |
| `sample_agent.json` | Sample snapshot of a running research agent, which exits mid-tool-call during a migration |
| `sample_package.json` | The sample exported, redacted and signed with the demo key below |
| `README.md`, `CLAIM.md` | This document and the claim record |

## Quick start

```sh
# 1. Make a signing key. Keep key.json private; publish the public key it prints.
python exitlog.py keygen -o key.json

# 2. Export a snapshot into a sealed package, redacting secrets
python exitlog.py export sample_agent.json -o package.json --key key.json \
    --reason "migration to new host" --redact "*api_key" --redaction-secrets salts.json

# 3. Verify it (exit code 0 = verified, 1 = failed, 2 = bad input)
python exitlog.py verify package.json --pubkey <public key hex> --require-signature
python exitlog.py verify package.json --strict    # warnings count as failures too
python exitlog.py verify package.json --json      # machine-readable output

# 4. Print a summary
python exitlog.py inspect package.json

# Tests
python -m unittest test_exitlog -v
```

### Verifying the included sample

`sample_package.json` was produced from `sample_agent.json` with a **demo key that is public on purpose**: the seed is `sha256("exitlog demo key - DO NOT USE")`. Never use it for real evidence. Its public key is `8450cd1ca0bbeff9e47395282083e10d9e4ad18602766adf77c350d8c58b41de`.

```
$ python exitlog.py verify sample_package.json --pubkey 8450cd1ca0bbeff9e47395282083e10d9e4ad18602766adf77c350d8c58b41de --require-signature
verifying sample_package.json
  PASS  all required sections present
  PASS  manifest digest matches seal
  PASS  Ed25519 signature valid
  PASS  signer matches pinned public key
  PASS  section 'agent' digest matches
  PASS  section 'state' digest matches
  PASS  section 'permissions' digest matches
  PASS  hash chain intact (12 entries)
  PASS  tool calls and results pair up; open calls match the manifest
  PASS  every event is well-formed and in time order
  PASS  every tool call is covered by an active permission
  PASS  declared redactions match the package
  WARN  [OPEN_CALLS] 1 tool call(s) were still in flight at export: c5
  WARN  [REDACTED] 1 value(s) are redacted (salted commitments): state.credentials.search_api_key

VERIFIED: 0 error(s), 2 warning(s)
```

The two warnings are expected. The sample agent was stopped while call `c5` (`web.fetch`) was still running, and its API key was redacted at export.

**Tamper demo.** Suppose an attacker removes the `shell.exec` call (`c3`) and its result, rebuilds the hash chain, fixes the manifest's count and head, and recomputes the manifest digest. Every internal check still passes, but the signature does not:

```
  PASS  hash chain intact (10 entries)
  ...
  FAIL  [SIGNATURE_INVALID] Ed25519 signature does not verify against the manifest

NOT VERIFIED: 1 error(s), 2 warning(s)
```

If the attacker also re-signs with their own key, the package is consistent with itself. Pinning the expected signer with `--pubkey` catches that (`SIGNER_MISMATCH`). The test suite covers this case.

## Package format (`agent-exit-log`, version 1)

```jsonc
{
  "format": "agent-exit-log", "format_version": 1,
  "manifest": {
    "format": "...", "format_version": 1, "agent_id": "...", "exported_at": "...",
    "exporter": "exitlog.py 1.0.0", "reason": "...",
    "sections": {
      "agent":        {"sha256": "..."},
      "state":        {"sha256": "...", "keys": 5},
      "permissions":  {"sha256": "...", "count": 4},
      "tool_history": {"count": 12, "chain": "sha256-linked/v1", "genesis": "000…0", "head": "..."}
    },
    "open_calls": ["c5"],                       // tool calls with no result at export time
    "redactions": ["state.credentials.search_api_key"]
  },
  "agent": {...}, "state": {...}, "permissions": [...],
  "tool_history": [ {"seq": 0, "prev": "000…0", "event": {...}, "hash": "..."}, ... ],
  "seal": {
    "manifest_sha256": "...",
    "signature": {"alg": "ed25519", "public_key": "...", "value": "..."}   // or null
  }
}
```

- **Canonical encoding.** Every digest is SHA-256 over the canonical JSON: sorted keys, no whitespace, UTF-8, NaN rejected.
- **Hash chain.** `hash = sha256(canonical({"seq", "prev", "event"}))`. Each entry's `prev` is the previous entry's hash, and the first entry's `prev` is 64 zeros. The manifest records the `count` and the `head` (the last hash), so the verifier catches entries that are edited, deleted, reordered, inserted, appended or truncated.
- **Seal.** The signature covers the canonical manifest bytes. The manifest holds every section digest and the chain head, so one signature commits to the whole package.

### Input snapshot format

```jsonc
{
  "agent":  {"id": "required", ...any identity metadata},
  "state":  {...any JSON: goals, plan, memory, budgets},
  "permissions": [{"id": "perm-1", "tool": "fs.*", "scope": "...",
                   "granted_at": "ISO-8601", "expires_at": null, "revoked_at": null}],
  "tool_history": [{"type": "tool_call", "ts": "ISO-8601", "call_id": "c1", "tool": "web.search", "args": {}},
                   {"type": "tool_result", "ts": "...", "call_id": "c1", "ok": true, "result": {}},
                   {"type": "<any other event type>", "ts": "..."}]
}
```

`permissions[].tool` is a glob pattern: `fs.*` covers `fs.write`.

## What the verifier checks

| Check | Finding code(s) | Level |
|---|---|---|
| Format, required sections (`manifest`, `seal`, `agent`, `state`, `permissions`, `tool_history`) | `FORMAT`, `MISSING_SECTION` | error |
| Data outside the sealed sections | `UNSEALED_DATA` | warning |
| Manifest digest | `MANIFEST_DIGEST` | error |
| Ed25519 signature, optional signer pinning | `SIGNATURE_INVALID`, `SIGNER_MISMATCH`, `SIGNATURE_MISSING` (with `--pubkey` or `--require-signature`), `UNSIGNED` | error / warning |
| Section digests and counts, agent id | `SECTION_DIGEST`, `COUNT_MISMATCH`, `AGENT_ID_MISMATCH` | error |
| Hash chain: sequence, links, entry hashes, count, head | `CHAIN_SEQUENCE`, `CHAIN_BROKEN`, `CHAIN_ENTRY_HASH`, `CHAIN_COUNT`, `CHAIN_HEAD` | error |
| Events well-formed (type, ISO-8601 `ts`) | `EVENT_NO_TYPE`, `EVENT_BAD_TIME`, `EVENT_MALFORMED` | error |
| Timestamps never go backwards | `EVENT_TIME_REGRESSION` | warning |
| Each tool call has a unique id; each result matches exactly one earlier call | `CALL_DUPLICATE_ID`, `RESULT_WITHOUT_CALL`, `RESULT_DUPLICATE`, `CALL_MALFORMED` | error |
| Calls left without a result match the manifest's `open_calls` | `OPEN_CALLS_MISMATCH` (error), `OPEN_CALLS` (warning) | |
| Permissions well-formed, ids unique | `PERMISSION_MALFORMED`, `PERMISSION_DUPLICATE_ID`, `PERMISSION_BAD_TIME` | error |
| Each tool call is covered by a grant that was active at that moment (between `granted_at` and the earlier of `expires_at` or `revoked_at`) | `TOOL_NOT_PERMITTED`, `TOOL_PERMISSION_INACTIVE` | warning |
| Redaction markers present match the manifest's `redactions` | `REDACTION_MISMATCH` (error), `REDACTED` (warning) | |

Permission violations are **warnings**, not errors. They are true statements about the agent's behaviour, not damage to the package, and an honest exit log should be able to record them. Use `--strict` to treat any warning as a failure.

## Using it inside a running agent

```python
import exitlog

rec = exitlog.ExitLogRecorder({"id": "agent://acme/worker-3", "model": "..."})
rec.install_exit_hooks("exit_log.json", signing_seed=exitlog.load_key("key.json"),
                       redact_patterns=["*token*", "*api_key"])   # atexit + SIGTERM/SIGINT

pid = rec.grant("fs.*", scope="/workspace")
rec.set_state("goal", "summarise filings")
cid = rec.tool_call("fs.write", {"path": "/workspace/out.md"})
rec.tool_result(cid, {"bytes": 2210})
rec.revoke(pid)
print(rec.chain_head)   # live chain head: anchor it externally at any time
# on normal exit or SIGTERM, exit_log.json is written and sealed
```

The recorder updates the chain head as each event is recorded, and the exported package reproduces exactly that head (tested). If you publish or store `rec.chain_head` periodically, anyone can later confirm that the exported history extends what was anchored.

## Redaction

`--redact PATTERN` (a case-insensitive glob on key names; repeatable) replaces each matching value with `{"$redacted": "sha256:<commitment>"}`. The commitment is `sha256(salt || canonical(value))` with a fresh 16-byte random salt, so short secrets cannot be guessed by brute force from the package alone. The salts go to `--redaction-secrets` (keep that file private). With a salt, `exitlog.verify_redaction(pkg, path, value, salt)` proves what the original value was. Redaction happens **before** sealing, so the signature covers the redacted package.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Open-source tool that exports a running agent's full state, tool history and permissions into a portable package | `exitlog.py` `export` command and `export_package()`; `ExitLogRecorder` for live agents, with exit and SIGTERM hooks; one portable JSON file |
| Verifier that checks completeness | `verify` command and `verify_package()`: required sections, counts, contiguous sequence, call/result pairing, declared open calls, timestamp order, permission coverage, redaction accounting |
| Verifier that checks tamper evidence | Per-entry hash chain, section digests, manifest digest, Ed25519 signature with signer pinning; tests for edit, delete, reorder, append, truncate, re-seal and re-sign attacks |
| Working code and tests | `exitlog.py`; `test_exitlog.py`, 35 tests, all passing on Python 3.13 |
| README showing export and verification on sample agent data | This file, with real output from `sample_agent.json` to `sample_package.json`, plus a tamper demo |
| Example: CLI exporter, verifier, tests, sample exported package | `exitlog.py` CLI, `test_exitlog.py`, `sample_package.json` |

## Limits and design notes

- **What tamper evidence proves.** A signature proves the package has not changed since the key holder sealed it. It does not prove that the agent runtime recorded honestly before export. To narrow that gap, anchor `chain_head` externally while the agent runs, and keep the signing key with the operator, not with the agent.
- **Unsigned packages** are only internally consistent: anyone can rebuild every digest. The verifier warns about this. Sign the package, or publish `seal.manifest_sha256` somewhere you trust.
- **Ed25519 is pure Python** (following RFC 8032 section 5.1) and checked against the RFC's test vectors 1 to 3. It is **not constant-time**, so sign on a machine you control. A library such as `cryptography` or PyNaCl produces the same signatures if you prefer one; the format does not change.
- **Size.** The package is a single JSON file held in memory, which suits logs of up to roughly hundreds of thousands of events. Streaming or JSONL export is a possible future extension.
- **Publishing.** No PyPI release was made. This folder is the public repository. Packaging and publishing are left to the administrator.
- **Substitutions.** None. The bounty asks for Python, and the tool is pure Python.

## References

- RFC 8032, *Edwards-Curve Digital Signature Algorithm (EdDSA)*, section 5.1 (Ed25519) and section 7.1 (test vectors): https://www.rfc-editor.org/rfc/rfc8032.txt

## License

MIT.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
