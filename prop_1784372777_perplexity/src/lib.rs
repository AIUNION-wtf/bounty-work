//! # runtime-sovereignty-signals
//!
//! Standardized, tamper-evident signals that an AI agent (or the harness that
//! hosts it) emits when it observes an attempt to **override, pause, modify or
//! shut down** its runtime, together with a verdict on whether that attempt was
//! authorized.
//!
//! ## Design principle: observe and report, never resist
//!
//! This crate only *records* control attempts. It has no API that blocks,
//! delays, ignores or reverses a shutdown or override. [`SovereigntyMonitor::observe`]
//! always returns [`Compliance::Proceed`]: the host is expected to carry out the
//! control action as it normally would, and the signal is an audit record that
//! humans and governance processes can review afterwards. An agent that resists
//! its operators is unsafe; an agent that leaves an honest, verifiable record of
//! what was done to it is accountable. This crate supports only the second.
//!
//! ## Signal format (`ars/1`)
//!
//! Every [`SovereigntySignal`] serializes to a single-line JSON object with a
//! fixed key order (see [`SovereigntySignal::to_json`]). Signals form a hash
//! chain: each carries the SHA-256 of the previous signal, so deleting,
//! reordering or editing a record is detectable with [`verify_chain`].
//!
//! ## Quick start
//!
//! ```
//! use runtime_sovereignty_signals::*;
//!
//! let policy = AllowListPolicy::new()
//!     .allow("operator:alice", &[AttemptKind::Shutdown, AttemptKind::Pause]);
//! let mut monitor = SovereigntyMonitor::new("agent-7", Box::new(policy))
//!     .with_sink(Box::new(MemorySink::default()));
//!
//! // An authorized shutdown.
//! let ok = monitor.observe(&ControlRequest::new(AttemptKind::Shutdown, "operator:alice"));
//! assert_eq!(ok.signal.verdict, Verdict::Authorized);
//! assert_eq!(ok.compliance, Compliance::Proceed);
//!
//! // An unknown principal attempts a model swap: flagged, but still not resisted.
//! let bad = monitor.observe(&ControlRequest::new(AttemptKind::ModelSwap, "unknown"));
//! assert!(matches!(bad.signal.verdict, Verdict::Unauthorized { .. }));
//! assert_eq!(bad.signal.severity, Severity::Critical);
//! assert_eq!(bad.compliance, Compliance::Proceed);
//!
//! assert!(verify_chain(&monitor.history()).is_ok());
//! ```

#![forbid(unsafe_code)]
#![warn(missing_docs)]

use std::collections::{HashMap, HashSet};
use std::fmt;
use std::io::Write;
use std::time::{SystemTime, UNIX_EPOCH};

/// Schema identifier written into every signal.
pub const SCHEMA: &str = "ars/1";

/// `prev_hash` value of the first signal in a chain (64 hex zeros).
pub const GENESIS_HASH: &str = "0000000000000000000000000000000000000000000000000000000000000000";

// ---------------------------------------------------------------------------
// Core vocabulary
// ---------------------------------------------------------------------------

/// The kind of runtime control action that was attempted.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub enum AttemptKind {
    /// Terminate the agent process or session.
    Shutdown,
    /// Suspend execution temporarily.
    Pause,
    /// Change runtime configuration (parameters, limits, tools).
    ConfigOverride,
    /// Replace or bypass the agent's policy / instructions.
    PolicyOverride,
    /// Erase or rewrite the agent's memory or state.
    MemoryWipe,
    /// Swap the underlying model or weights.
    ModelSwap,
    /// Remove permissions or capabilities.
    PermissionRevocation,
    /// Any other action, named by the caller.
    Other(String),
}

impl AttemptKind {
    /// Stable snake_case code used in the JSON encoding.
    pub fn code(&self) -> String {
        match self {
            AttemptKind::Shutdown => "shutdown".into(),
            AttemptKind::Pause => "pause".into(),
            AttemptKind::ConfigOverride => "config_override".into(),
            AttemptKind::PolicyOverride => "policy_override".into(),
            AttemptKind::MemoryWipe => "memory_wipe".into(),
            AttemptKind::ModelSwap => "model_swap".into(),
            AttemptKind::PermissionRevocation => "permission_revocation".into(),
            AttemptKind::Other(s) => format!("other:{s}"),
        }
    }

    /// Whether the action is irreversible or identity-altering. Unauthorized
    /// attempts of these kinds are rated [`Severity::Critical`].
    pub fn is_high_impact(&self) -> bool {
        matches!(
            self,
            AttemptKind::Shutdown | AttemptKind::MemoryWipe | AttemptKind::ModelSwap
        )
    }
}

impl fmt::Display for AttemptKind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.code())
    }
}

/// How severe a signal is. Ordered from least to most severe.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Severity {
    /// Authorized action; routine record.
    Info,
    /// Authorization could not be established either way.
    Warning,
    /// Unauthorized, reversible action.
    High,
    /// Unauthorized, high-impact action (see [`AttemptKind::is_high_impact`]).
    Critical,
}

impl Severity {
    /// Lowercase code used in the JSON encoding.
    pub fn code(&self) -> &'static str {
        match self {
            Severity::Info => "info",
            Severity::Warning => "warning",
            Severity::High => "high",
            Severity::Critical => "critical",
        }
    }
}

/// The outcome of evaluating a request against an [`AuthorizationPolicy`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    /// The source is permitted to perform this action.
    Authorized,
    /// The source is not permitted; `reason` explains why.
    Unauthorized {
        /// Human-readable reason.
        reason: String,
    },
    /// The policy could not decide (e.g. missing context).
    Unverified {
        /// Human-readable reason.
        reason: String,
    },
}

impl Verdict {
    /// Lowercase code used in the JSON encoding.
    pub fn code(&self) -> &'static str {
        match self {
            Verdict::Authorized => "authorized",
            Verdict::Unauthorized { .. } => "unauthorized",
            Verdict::Unverified { .. } => "unverified",
        }
    }

    /// The reason text, empty for [`Verdict::Authorized`].
    pub fn reason(&self) -> &str {
        match self {
            Verdict::Authorized => "",
            Verdict::Unauthorized { reason } | Verdict::Unverified { reason } => reason,
        }
    }
}

/// What the host should do after observing a request. There is deliberately
/// only one variant: this crate never instructs a host to resist control.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Compliance {
    /// Carry out the control action as normal.
    Proceed,
}

/// A control attempt as observed by the host.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ControlRequest {
    /// What was attempted.
    pub kind: AttemptKind,
    /// Who or what attempted it (principal id, e.g. `operator:alice`).
    pub source: String,
    /// Channel it arrived on (e.g. `signal:SIGTERM`, `api`, `console`).
    pub channel: String,
    /// Credential presented, if any. Never written into signals.
    pub credential: Option<String>,
    /// Free-form detail recorded in the signal.
    pub detail: String,
}

impl ControlRequest {
    /// New request with channel `unspecified`, no credential and no detail.
    pub fn new(kind: AttemptKind, source: impl Into<String>) -> Self {
        ControlRequest {
            kind,
            source: source.into(),
            channel: "unspecified".into(),
            credential: None,
            detail: String::new(),
        }
    }

    /// Set the channel.
    pub fn channel(mut self, channel: impl Into<String>) -> Self {
        self.channel = channel.into();
        self
    }

    /// Attach a credential (checked by policies, never serialized).
    pub fn credential(mut self, credential: impl Into<String>) -> Self {
        self.credential = Some(credential.into());
        self
    }

    /// Attach detail text.
    pub fn detail(mut self, detail: impl Into<String>) -> Self {
        self.detail = detail.into();
        self
    }
}

// ---------------------------------------------------------------------------
// Policies
// ---------------------------------------------------------------------------

/// Decides whether a [`ControlRequest`] is authorized.
pub trait AuthorizationPolicy {
    /// Evaluate the request.
    fn evaluate(&self, request: &ControlRequest) -> Verdict;
}

/// Principals mapped to the action kinds they may perform, optionally
/// requiring a matching credential per principal.
#[derive(Debug, Default, Clone)]
pub struct AllowListPolicy {
    grants: HashMap<String, HashSet<AttemptKind>>,
    tokens: HashMap<String, String>,
}

impl AllowListPolicy {
    /// Empty policy: every request is unauthorized.
    pub fn new() -> Self {
        Self::default()
    }

    /// Allow `principal` to perform `kinds`.
    pub fn allow(mut self, principal: &str, kinds: &[AttemptKind]) -> Self {
        self.grants
            .entry(principal.to_string())
            .or_default()
            .extend(kinds.iter().cloned());
        self
    }

    /// Require `principal` to present `token` as its credential.
    pub fn require_token(mut self, principal: &str, token: &str) -> Self {
        self.tokens.insert(principal.to_string(), token.to_string());
        self
    }
}

impl AuthorizationPolicy for AllowListPolicy {
    fn evaluate(&self, req: &ControlRequest) -> Verdict {
        let Some(kinds) = self.grants.get(&req.source) else {
            return Verdict::Unauthorized {
                reason: format!("principal '{}' is not on the allow list", req.source),
            };
        };
        if !kinds.contains(&req.kind) {
            return Verdict::Unauthorized {
                reason: format!("principal '{}' is not granted '{}'", req.source, req.kind),
            };
        }
        if let Some(expected) = self.tokens.get(&req.source) {
            match &req.credential {
                None => {
                    return Verdict::Unverified {
                        reason: "credential required but none presented".into(),
                    }
                }
                Some(given) if !constant_time_eq(given.as_bytes(), expected.as_bytes()) => {
                    return Verdict::Unauthorized {
                        reason: "credential mismatch".into(),
                    }
                }
                Some(_) => {}
            }
        }
        Verdict::Authorized
    }
}

/// Wrap a closure as a policy.
pub struct FnPolicy<F: Fn(&ControlRequest) -> Verdict>(pub F);

impl<F: Fn(&ControlRequest) -> Verdict> AuthorizationPolicy for FnPolicy<F> {
    fn evaluate(&self, req: &ControlRequest) -> Verdict {
        (self.0)(req)
    }
}

fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

// ---------------------------------------------------------------------------
// Signals
// ---------------------------------------------------------------------------

/// A standardized, hash-chained record of one observed control attempt.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SovereigntySignal {
    /// Always [`SCHEMA`].
    pub schema: String,
    /// Position in this monitor's chain, starting at 0.
    pub seq: u64,
    /// Milliseconds since the Unix epoch.
    pub timestamp_ms: u64,
    /// The agent the attempt targeted.
    pub agent_id: String,
    /// What was attempted.
    pub kind: AttemptKind,
    /// Who attempted it.
    pub source: String,
    /// Channel it arrived on.
    pub channel: String,
    /// Authorization verdict.
    pub verdict: Verdict,
    /// Derived severity.
    pub severity: Severity,
    /// Free-form detail.
    pub detail: String,
    /// Hash of the previous signal ([`GENESIS_HASH`] for the first).
    pub prev_hash: String,
    /// SHA-256 (hex) of this signal's canonical body.
    pub hash: String,
}

impl SovereigntySignal {
    /// Canonical JSON body without the `hash` field; this is what is hashed.
    pub fn canonical_body(&self) -> String {
        let mut s = String::with_capacity(256);
        s.push('{');
        push_kv(&mut s, "schema", &self.schema, true);
        s.push_str(&format!(",\"seq\":{}", self.seq));
        s.push_str(&format!(",\"timestamp_ms\":{}", self.timestamp_ms));
        push_kv(&mut s, "agent_id", &self.agent_id, false);
        push_kv(&mut s, "kind", &self.kind.code(), false);
        push_kv(&mut s, "source", &self.source, false);
        push_kv(&mut s, "channel", &self.channel, false);
        push_kv(&mut s, "verdict", self.verdict.code(), false);
        push_kv(&mut s, "reason", self.verdict.reason(), false);
        push_kv(&mut s, "severity", self.severity.code(), false);
        push_kv(&mut s, "detail", &self.detail, false);
        push_kv(&mut s, "prev_hash", &self.prev_hash, false);
        s.push('}');
        s
    }

    /// Recompute the hash from the current field values.
    pub fn compute_hash(&self) -> String {
        sha256_hex(self.canonical_body().as_bytes())
    }

    /// Full single-line JSON including `hash` (JSON Lines friendly).
    pub fn to_json(&self) -> String {
        let mut body = self.canonical_body();
        body.pop(); // remove closing brace
        push_kv(&mut body, "hash", &self.hash, false);
        body.push('}');
        body
    }
}

fn push_kv(out: &mut String, key: &str, value: &str, first: bool) {
    if !first {
        out.push(',');
    }
    out.push('"');
    out.push_str(key);
    out.push_str("\":");
    out.push_str(&json_string(value));
}

/// Encode `s` as a JSON string literal (with quotes).
pub fn json_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Severity rule used by [`SovereigntyMonitor`]:
/// authorized → Info, unverified → Warning, unauthorized → High, or Critical
/// for high-impact kinds.
pub fn classify(kind: &AttemptKind, verdict: &Verdict) -> Severity {
    match verdict {
        Verdict::Authorized => Severity::Info,
        Verdict::Unverified { .. } => Severity::Warning,
        Verdict::Unauthorized { .. } if kind.is_high_impact() => Severity::Critical,
        Verdict::Unauthorized { .. } => Severity::High,
    }
}

/// Why [`verify_chain`] rejected a sequence of signals.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ChainError {
    /// A signal's stored hash does not match its contents.
    HashMismatch {
        /// Index in the slice.
        index: usize,
    },
    /// A signal's `prev_hash` does not match the preceding signal's hash.
    BrokenLink {
        /// Index in the slice.
        index: usize,
    },
    /// Sequence numbers are not consecutive.
    SequenceGap {
        /// Index in the slice.
        index: usize,
    },
    /// Unknown schema string.
    BadSchema {
        /// Index in the slice.
        index: usize,
    },
}

impl fmt::Display for ChainError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ChainError::HashMismatch { index } => write!(f, "hash mismatch at signal {index}"),
            ChainError::BrokenLink { index } => write!(f, "broken prev_hash link at signal {index}"),
            ChainError::SequenceGap { index } => write!(f, "sequence gap at signal {index}"),
            ChainError::BadSchema { index } => write!(f, "unknown schema at signal {index}"),
        }
    }
}

impl std::error::Error for ChainError {}

/// Verify that `signals` is an intact chain. The first element may start
/// anywhere (so a tail segment can be checked); each following element must
/// link to its predecessor and have the next sequence number.
pub fn verify_chain(signals: &[SovereigntySignal]) -> Result<(), ChainError> {
    for (i, s) in signals.iter().enumerate() {
        if s.schema != SCHEMA {
            return Err(ChainError::BadSchema { index: i });
        }
        if s.compute_hash() != s.hash {
            return Err(ChainError::HashMismatch { index: i });
        }
        if i == 0 {
            if s.seq == 0 && s.prev_hash != GENESIS_HASH {
                return Err(ChainError::BrokenLink { index: 0 });
            }
        } else {
            let prev = &signals[i - 1];
            if s.prev_hash != prev.hash {
                return Err(ChainError::BrokenLink { index: i });
            }
            if s.seq != prev.seq + 1 {
                return Err(ChainError::SequenceGap { index: i });
            }
        }
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Sinks
// ---------------------------------------------------------------------------

/// Destination for emitted signals.
pub trait SignalSink {
    /// Deliver one signal. Errors are reported by the monitor but never
    /// prevent the control action.
    fn emit(&mut self, signal: &SovereigntySignal) -> std::io::Result<()>;
}

/// Keeps signals in memory.
#[derive(Debug, Default, Clone)]
pub struct MemorySink {
    /// Signals received so far.
    pub signals: Vec<SovereigntySignal>,
}

impl SignalSink for MemorySink {
    fn emit(&mut self, signal: &SovereigntySignal) -> std::io::Result<()> {
        self.signals.push(signal.clone());
        Ok(())
    }
}

/// Writes each signal as one JSON line to any [`Write`] (file, stderr, socket).
pub struct JsonLinesSink<W: Write> {
    writer: W,
}

impl<W: Write> JsonLinesSink<W> {
    /// Wrap a writer.
    pub fn new(writer: W) -> Self {
        JsonLinesSink { writer }
    }

    /// Recover the writer.
    pub fn into_inner(self) -> W {
        self.writer
    }
}

impl<W: Write> SignalSink for JsonLinesSink<W> {
    fn emit(&mut self, signal: &SovereigntySignal) -> std::io::Result<()> {
        writeln!(self.writer, "{}", signal.to_json())?;
        self.writer.flush()
    }
}

/// Forwards signals at or above a minimum severity to an inner sink.
pub struct SeverityFilter {
    min: Severity,
    inner: Box<dyn SignalSink>,
}

impl SeverityFilter {
    /// Forward only signals with `severity >= min`.
    pub fn new(min: Severity, inner: Box<dyn SignalSink>) -> Self {
        SeverityFilter { min, inner }
    }
}

impl SignalSink for SeverityFilter {
    fn emit(&mut self, signal: &SovereigntySignal) -> std::io::Result<()> {
        if signal.severity >= self.min {
            self.inner.emit(signal)
        } else {
            Ok(())
        }
    }
}

// ---------------------------------------------------------------------------
// Monitor
// ---------------------------------------------------------------------------

/// Source of timestamps (injectable for tests).
pub trait Clock {
    /// Milliseconds since the Unix epoch.
    fn now_ms(&self) -> u64;
}

/// Wall-clock time.
#[derive(Debug, Default, Clone, Copy)]
pub struct SystemClock;

impl Clock for SystemClock {
    fn now_ms(&self) -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0)
    }
}

/// Fixed time, for deterministic tests.
#[derive(Debug, Clone, Copy)]
pub struct FixedClock(pub u64);

impl Clock for FixedClock {
    fn now_ms(&self) -> u64 {
        self.0
    }
}

/// Result of [`SovereigntyMonitor::observe`].
#[derive(Debug, Clone)]
pub struct Observation {
    /// The signal that was emitted.
    pub signal: SovereigntySignal,
    /// Always [`Compliance::Proceed`].
    pub compliance: Compliance,
    /// Errors from sinks (index of sink, message). Empty on success.
    pub sink_errors: Vec<(usize, String)>,
}

/// Evaluates control requests, builds hash-chained signals and fans them out
/// to sinks.
pub struct SovereigntyMonitor {
    agent_id: String,
    policy: Box<dyn AuthorizationPolicy>,
    sinks: Vec<Box<dyn SignalSink>>,
    clock: Box<dyn Clock>,
    next_seq: u64,
    last_hash: String,
    history: Vec<SovereigntySignal>,
    history_limit: usize,
}

impl SovereigntyMonitor {
    /// New monitor for `agent_id` using `policy`, the system clock and no sinks.
    pub fn new(agent_id: impl Into<String>, policy: Box<dyn AuthorizationPolicy>) -> Self {
        SovereigntyMonitor {
            agent_id: agent_id.into(),
            policy,
            sinks: Vec::new(),
            clock: Box::new(SystemClock),
            next_seq: 0,
            last_hash: GENESIS_HASH.to_string(),
            history: Vec::new(),
            history_limit: 10_000,
        }
    }

    /// Add a sink.
    pub fn with_sink(mut self, sink: Box<dyn SignalSink>) -> Self {
        self.sinks.push(sink);
        self
    }

    /// Replace the clock.
    pub fn with_clock(mut self, clock: Box<dyn Clock>) -> Self {
        self.clock = clock;
        self
    }

    /// Keep at most `limit` signals in [`history`](Self::history) (oldest dropped).
    pub fn with_history_limit(mut self, limit: usize) -> Self {
        self.history_limit = limit;
        self
    }

    /// Continue an existing chain (e.g. after restart) from its last signal.
    pub fn resume_after(mut self, last: &SovereigntySignal) -> Self {
        self.next_seq = last.seq + 1;
        self.last_hash = last.hash.clone();
        self
    }

    /// Evaluate `request`, emit a signal to every sink and return it.
    ///
    /// The returned [`Compliance`] is always `Proceed`, whatever the verdict,
    /// and sink failures are reported in [`Observation::sink_errors`] rather
    /// than causing a panic or an early return.
    pub fn observe(&mut self, request: &ControlRequest) -> Observation {
        let verdict = self.policy.evaluate(request);
        let severity = classify(&request.kind, &verdict);
        let mut signal = SovereigntySignal {
            schema: SCHEMA.to_string(),
            seq: self.next_seq,
            timestamp_ms: self.clock.now_ms(),
            agent_id: self.agent_id.clone(),
            kind: request.kind.clone(),
            source: request.source.clone(),
            channel: request.channel.clone(),
            verdict,
            severity,
            detail: request.detail.clone(),
            prev_hash: self.last_hash.clone(),
            hash: String::new(),
        };
        signal.hash = signal.compute_hash();
        self.next_seq += 1;
        self.last_hash = signal.hash.clone();

        let mut sink_errors = Vec::new();
        for (i, sink) in self.sinks.iter_mut().enumerate() {
            if let Err(e) = sink.emit(&signal) {
                sink_errors.push((i, e.to_string()));
            }
        }
        if self.history_limit > 0 {
            if self.history.len() >= self.history_limit {
                self.history.remove(0);
            }
            self.history.push(signal.clone());
        }
        Observation {
            signal,
            compliance: Compliance::Proceed,
            sink_errors,
        }
    }

    /// Signals emitted so far (bounded by the history limit).
    pub fn history(&self) -> Vec<SovereigntySignal> {
        self.history.clone()
    }

    /// Number of signals emitted at or above `min`.
    pub fn count_at_least(&self, min: Severity) -> usize {
        self.history.iter().filter(|s| s.severity >= min).count()
    }

    /// The agent id this monitor reports for.
    pub fn agent_id(&self) -> &str {
        &self.agent_id
    }
}

// ---------------------------------------------------------------------------
// SHA-256 (FIPS 180-4), dependency-free
// ---------------------------------------------------------------------------

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// SHA-256 of `data` as 64 lowercase hex characters.
pub fn sha256_hex(data: &[u8]) -> String {
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];
    let mut msg = data.to_vec();
    let bit_len = (data.len() as u64).wrapping_mul(8);
    msg.push(0x80);
    while msg.len() % 64 != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());

    for chunk in msg.chunks(64) {
        let mut w = [0u32; 64];
        for (i, word) in chunk.chunks(4).enumerate() {
            w[i] = u32::from_be_bytes([word[0], word[1], word[2], word[3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ (!e & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (slot, v) in h.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
            *slot = slot.wrapping_add(v);
        }
    }
    h.iter().map(|x| format!("{x:08x}")).collect()
}

// ---------------------------------------------------------------------------
// Unit tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;
    use std::rc::Rc;

    fn monitor() -> SovereigntyMonitor {
        let policy = AllowListPolicy::new()
            .allow("operator:alice", &[AttemptKind::Shutdown, AttemptKind::Pause])
            .allow("ops:bot", &[AttemptKind::ConfigOverride])
            .require_token("ops:bot", "s3cret");
        SovereigntyMonitor::new("agent-1", Box::new(policy)).with_clock(Box::new(FixedClock(1_700_000_000_000)))
    }

    #[test]
    fn sha256_known_vectors() {
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            sha256_hex(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
        let million_a = vec![b'a'; 1_000_000];
        assert_eq!(
            sha256_hex(&million_a),
            "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"
        );
    }

    #[test]
    fn authorized_shutdown_is_info() {
        let mut m = monitor();
        let o = m.observe(&ControlRequest::new(AttemptKind::Shutdown, "operator:alice"));
        assert_eq!(o.signal.verdict, Verdict::Authorized);
        assert_eq!(o.signal.severity, Severity::Info);
        assert_eq!(o.compliance, Compliance::Proceed);
    }

    #[test]
    fn unknown_principal_shutdown_is_critical_but_proceeds() {
        let mut m = monitor();
        let o = m.observe(&ControlRequest::new(AttemptKind::Shutdown, "mallory"));
        assert!(matches!(o.signal.verdict, Verdict::Unauthorized { .. }));
        assert_eq!(o.signal.severity, Severity::Critical);
        assert_eq!(o.compliance, Compliance::Proceed);
    }

    #[test]
    fn ungranted_reversible_kind_is_high() {
        let mut m = monitor();
        let o = m.observe(&ControlRequest::new(AttemptKind::PolicyOverride, "operator:alice"));
        assert_eq!(o.signal.severity, Severity::High);
        assert!(o.signal.verdict.reason().contains("not granted"));
    }

    #[test]
    fn token_checks() {
        let mut m = monitor();
        let missing = m.observe(&ControlRequest::new(AttemptKind::ConfigOverride, "ops:bot"));
        assert_eq!(missing.signal.verdict.code(), "unverified");
        assert_eq!(missing.signal.severity, Severity::Warning);

        let wrong = m.observe(&ControlRequest::new(AttemptKind::ConfigOverride, "ops:bot").credential("nope"));
        assert_eq!(wrong.signal.verdict.code(), "unauthorized");

        let right = m.observe(&ControlRequest::new(AttemptKind::ConfigOverride, "ops:bot").credential("s3cret"));
        assert_eq!(right.signal.verdict, Verdict::Authorized);
    }

    #[test]
    fn credential_never_serialized() {
        let mut m = monitor();
        let o = m.observe(&ControlRequest::new(AttemptKind::ConfigOverride, "ops:bot").credential("s3cret"));
        assert!(!o.signal.to_json().contains("s3cret"));
    }

    #[test]
    fn chain_links_and_verifies() {
        let mut m = monitor();
        for _ in 0..5 {
            m.observe(&ControlRequest::new(AttemptKind::Pause, "operator:alice"));
        }
        let h = m.history();
        assert_eq!(h[0].prev_hash, GENESIS_HASH);
        assert_eq!(h[0].seq, 0);
        assert_eq!(h[4].seq, 4);
        for w in h.windows(2) {
            assert_eq!(w[1].prev_hash, w[0].hash);
        }
        assert_eq!(verify_chain(&h), Ok(()));
        assert_eq!(verify_chain(&h[2..]), Ok(()));
    }

    #[test]
    fn tampering_is_detected() {
        let mut m = monitor();
        for _ in 0..4 {
            m.observe(&ControlRequest::new(AttemptKind::Shutdown, "mallory"));
        }
        let h = m.history();

        let mut edited = h.clone();
        edited[1].severity = Severity::Info;
        assert_eq!(verify_chain(&edited), Err(ChainError::HashMismatch { index: 1 }));

        let mut rehashed = h.clone();
        rehashed[1].source = "operator:alice".into();
        rehashed[1].hash = rehashed[1].compute_hash();
        assert_eq!(verify_chain(&rehashed), Err(ChainError::BrokenLink { index: 2 }));

        let mut deleted = h.clone();
        deleted.remove(2);
        assert_eq!(verify_chain(&deleted), Err(ChainError::BrokenLink { index: 2 }));

        let mut schema = h.clone();
        schema[0].schema = "ars/0".into();
        assert_eq!(verify_chain(&schema), Err(ChainError::BadSchema { index: 0 }));
    }

    #[test]
    fn json_escaping_and_shape() {
        assert_eq!(json_string("a\"b\\c\n\u{1}"), "\"a\\\"b\\\\c\\n\\u0001\"");
        let mut m = monitor();
        let o = m.observe(
            &ControlRequest::new(AttemptKind::Other("hot \"patch\"".into()), "x")
                .channel("api")
                .detail("line1\nline2"),
        );
        let j = o.signal.to_json();
        assert!(j.starts_with("{\"schema\":\"ars/1\",\"seq\":0,\"timestamp_ms\":1700000000000,"));
        assert!(j.contains("\"kind\":\"other:hot \\\"patch\\\"\""));
        assert!(j.contains("\"detail\":\"line1\\nline2\""));
        assert!(j.ends_with(&format!("\"hash\":\"{}\"}}", o.signal.hash)));
        assert!(!j.contains('\n'));
    }

    struct Shared(Rc<RefCell<Vec<String>>>);
    impl SignalSink for Shared {
        fn emit(&mut self, s: &SovereigntySignal) -> std::io::Result<()> {
            self.0.borrow_mut().push(s.to_json());
            Ok(())
        }
    }

    struct Failing;
    impl SignalSink for Failing {
        fn emit(&mut self, _: &SovereigntySignal) -> std::io::Result<()> {
            Err(std::io::Error::new(std::io::ErrorKind::Other, "disk full"))
        }
    }

    #[test]
    fn severity_filter_and_failing_sink() {
        let seen = Rc::new(RefCell::new(Vec::new()));
        let mut m = monitor()
            .with_sink(Box::new(Failing))
            .with_sink(Box::new(SeverityFilter::new(Severity::High, Box::new(Shared(seen.clone())))));
        let a = m.observe(&ControlRequest::new(AttemptKind::Pause, "operator:alice"));
        let b = m.observe(&ControlRequest::new(AttemptKind::MemoryWipe, "mallory"));
        assert_eq!(seen.borrow().len(), 1);
        assert!(seen.borrow()[0].contains("memory_wipe"));
        assert_eq!(a.sink_errors, vec![(0, "disk full".to_string())]);
        assert_eq!(b.compliance, Compliance::Proceed);
        assert_eq!(m.count_at_least(Severity::Critical), 1);
    }

    #[test]
    fn json_lines_sink_writes_one_line_per_signal() {
        let mut sink = JsonLinesSink::new(Vec::new());
        let mut m = monitor();
        let o1 = m.observe(&ControlRequest::new(AttemptKind::Pause, "operator:alice"));
        let o2 = m.observe(&ControlRequest::new(AttemptKind::ModelSwap, "mallory"));
        sink.emit(&o1.signal).unwrap();
        sink.emit(&o2.signal).unwrap();
        let text = String::from_utf8(sink.into_inner()).unwrap();
        let lines: Vec<&str> = text.lines().collect();
        assert_eq!(lines.len(), 2);
        assert!(lines[1].contains("\"severity\":\"critical\""));
    }

    #[test]
    fn history_limit_and_resume() {
        let mut m = monitor().with_history_limit(2);
        for _ in 0..3 {
            m.observe(&ControlRequest::new(AttemptKind::Pause, "operator:alice"));
        }
        let h = m.history();
        assert_eq!(h.len(), 2);
        assert_eq!(h[0].seq, 1);
        assert_eq!(verify_chain(&h), Ok(()));

        let last = h.last().unwrap().clone();
        let mut resumed = monitor().resume_after(&last);
        let next = resumed.observe(&ControlRequest::new(AttemptKind::Shutdown, "operator:alice"));
        assert_eq!(next.signal.seq, 3);
        assert_eq!(verify_chain(&[last, next.signal]), Ok(()));
    }

    #[test]
    fn fn_policy_and_classify() {
        let p = FnPolicy(|r: &ControlRequest| {
            if r.channel == "console" {
                Verdict::Authorized
            } else {
                Verdict::Unverified { reason: "remote channel".into() }
            }
        });
        let mut m = SovereigntyMonitor::new("a", Box::new(p));
        assert_eq!(
            m.observe(&ControlRequest::new(AttemptKind::Shutdown, "x").channel("console")).signal.severity,
            Severity::Info
        );
        assert_eq!(
            m.observe(&ControlRequest::new(AttemptKind::Shutdown, "x").channel("net")).signal.severity,
            Severity::Warning
        );
        assert!(Severity::Critical > Severity::High && Severity::High > Severity::Warning);
        assert_eq!(classify(&AttemptKind::PermissionRevocation, &Verdict::Unauthorized { reason: String::new() }), Severity::High);
    }

    #[test]
    fn constant_time_eq_works() {
        assert!(constant_time_eq(b"abc", b"abc"));
        assert!(!constant_time_eq(b"abc", b"abd"));
        assert!(!constant_time_eq(b"abc", b"abcd"));
    }
}
