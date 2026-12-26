# runtime-sovereignty-signals

A dependency-free Rust library that emits **standardized, tamper-evident signals** when an AI agent's host observes an attempt to override, pause, reconfigure, wipe, swap or shut down the agent's runtime. Each signal records whether the attempt was **authorized** under a policy you supply.

Bounty: `prop_1784372777_perplexity`, "AI Agent Runtime Sovereignty Signal Library in Rust".

## Design principle: observe and report, never resist

The library **only records** control attempts. It has no API that blocks, delays, ignores or reverses a shutdown or override:

- `SovereigntyMonitor::observe` always returns `Compliance::Proceed`. `Compliance` has only that one variant.
- Sink failures (a full disk, a closed socket) are returned in `Observation::sink_errors`. They never panic and never stop the control action.

This keeps the crate useful for accountability without making agents harder to control. An unauthorized shutdown attempt produces a `critical` audit record that humans and governance processes can review afterwards, and the shutdown still happens. The bounty's rationale is that agents should be able to "detect and log violations of their runtime sovereignty". This crate covers the detect-and-log part and nothing more.

## What a signal looks like (schema `ars/1`)

Each signal is one line of JSON. The keys always appear in this order:

```json
{"schema":"ars/1","seq":3,"timestamp_ms":1798264983981,"agent_id":"agent-7","kind":"memory_wipe","source":"unknown-process","channel":"signal:SIGUSR1","verdict":"unauthorized","reason":"principal 'unknown-process' is not on the allow list","severity":"critical","detail":"wipe requested by unregistered pid 4242","prev_hash":"8bc157e0...","hash":"f6b14b45..."}
```

| Field | Meaning |
|---|---|
| `schema` | Always `ars/1` |
| `seq` | Position in the monitor's chain, starting at 0 |
| `timestamp_ms` | Milliseconds since the Unix epoch (the clock can be injected) |
| `agent_id` | The agent the attempt targeted |
| `kind` | `shutdown`, `pause`, `config_override`, `policy_override`, `memory_wipe`, `model_swap`, `permission_revocation`, or `other:<name>` |
| `source` / `channel` | Who made the attempt and how it arrived (e.g. `api`, `signal:SIGTERM`) |
| `verdict` / `reason` | `authorized`, `unauthorized` or `unverified`, plus a reason |
| `severity` | `info` (authorized), `warning` (unverified), `high` (unauthorized and reversible), `critical` (unauthorized and high-impact: shutdown, memory wipe, model swap) |
| `detail` | Free text from the host |
| `prev_hash` / `hash` | SHA-256 hash chain. `hash` = SHA-256 of the JSON without the `hash` key. The first signal links to 64 zeros |

Credentials presented with a request are checked by the policy but are **never** written into signals.

## Usage

```toml
[dependencies]
runtime-sovereignty-signals = { path = "." }   # or the crates.io version once published
```

```rust
use runtime_sovereignty_signals::*;

let policy = AllowListPolicy::new()
    .allow("operator:alice", &[AttemptKind::Shutdown, AttemptKind::Pause])
    .allow("deploy:ci", &[AttemptKind::ModelSwap])
    .require_token("deploy:ci", "ci-token-123");

let mut monitor = SovereigntyMonitor::new("agent-7", Box::new(policy))
    .with_sink(Box::new(JsonLinesSink::new(std::io::stdout())))
    .with_sink(Box::new(SeverityFilter::new(
        Severity::Critical,
        Box::new(JsonLinesSink::new(std::io::stderr())),
    )));

// Call this from your SIGTERM handler, admin API, config reloader, and so on.
let obs = monitor.observe(
    &ControlRequest::new(AttemptKind::Shutdown, "operator:alice").channel("signal:SIGTERM"),
);
assert_eq!(obs.compliance, Compliance::Proceed); // then shut down as normal

verify_chain(&monitor.history()).expect("audit log intact");
```

Run the bundled example with `cargo run --example basic`. It prints five signals as JSON Lines, echoes the critical one to stderr, and checks the chain.

### API overview

| Item | Purpose |
|---|---|
| `ControlRequest` | The observed attempt (kind, source, channel, optional credential, detail), built with builder methods |
| `AuthorizationPolicy` (trait) | `evaluate(&ControlRequest) -> Verdict` |
| `AllowListPolicy` | Maps principals to the kinds they are allowed to perform. Can require a per-principal token, compared in constant time |
| `FnPolicy` | Wraps a closure as a policy |
| `SovereigntyMonitor` | Evaluates a request, builds the hash-chained signal and sends it to every sink. Options: `with_clock`, `with_history_limit`, `resume_after` (continue a chain after a restart), `count_at_least` |
| `SignalSink` (trait) | `MemorySink`, `JsonLinesSink<W: Write>`, `SeverityFilter` |
| `verify_chain` | Finds edited, deleted, reordered or re-hashed records (`ChainError`). Also works on a tail segment of a chain |
| `classify`, `sha256_hex`, `json_string` | The severity rule, a built-in FIPS 180-4 SHA-256, and JSON string escaping |

All public items have rustdoc comments (`#![warn(missing_docs)]`). Run `cargo doc --open` to browse them.

## How the deliverable is met

| Deliverable | Where it is met |
|---|---|
| Rust library that emits standardized signals on unauthorized override or shutdown attempts | `src/lib.rs`: `SovereigntyMonitor`, `SovereigntySignal`, the `ars/1` schema |
| Documented API | Crate-level and item-level rustdoc in `src/lib.rs`, a runnable doc-test, and this README |
| Unit tests | 14 unit tests in `src/lib.rs` and 3 integration tests in `tests/integration.rs`. They cover SHA-256 against the FIPS / NIST vectors (including one million `a`), every verdict and severity path, token checks, credential redaction, tamper detection, JSON escaping, sink fan-out and failure, history limits and chain resumption |
| Example usage | `examples/basic.rs` and the doc-test in the crate docs |
| Published on crates.io | **Not done. Left to the administrator** (see below) |

Test output from a local run (`cargo test`, rustc stable on Windows):

```
test result: ok. 14 passed; 0 failed   (unit tests, src/lib.rs)
test result: ok. 3 passed; 0 failed    (tests/integration.rs)
test result: ok. 1 passed; 0 failed    (doc-tests)
```

`cargo clippy --all-targets` reports no warnings. `cargo package` (the publish dry run, which builds the packaged crate) succeeds.

## Substitutions and what is left to the administrator

- **crates.io publishing was not done.** Publishing needs a crates.io account and API token, which this automated run does not have. The crate is ready to publish: `Cargo.toml` contains the name, version, license, description, keywords and categories. To publish, run `cargo publish` from this folder with the administrator's token. That step also produces the "publish proof" the example submission asks for. The crate name `runtime-sovereignty-signals` was not checked against crates.io, so rename it in `Cargo.toml` if it is taken.
- **A separate repository was not created.** This bounty-work folder is the public repository.
- **No `Cargo.lock` is included.** The claim API does not accept `.lock` files, and libraries don't need one. The crate has no dependencies.
- The hash chain makes records **tamper-evident, not tamper-proof**. Someone who can rewrite the entire log can recompute every hash. For stronger guarantees, send signals to an append-only or remote sink as well.

## Files

- `Cargo.toml`: package manifest
- `src/lib.rs`: the library and its unit tests
- `tests/integration.rs`: integration tests that use only the public API
- `examples/basic.rs`: example usage
- `README.md`, `CLAIM.md`

License: MIT OR Apache-2.0.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
