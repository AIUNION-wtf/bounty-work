//! Example: a host harness records control attempts against its agent.
//!
//! Run with `cargo run --example basic`. Signals are printed to stdout as JSON
//! Lines; critical ones are also echoed to stderr. Every control action still
//! proceeds: the library records, it never resists.

use runtime_sovereignty_signals::*;
use std::io;

fn main() {
    let policy = AllowListPolicy::new()
        .allow("operator:alice", &[AttemptKind::Shutdown, AttemptKind::Pause])
        .allow("deploy:ci", &[AttemptKind::ModelSwap, AttemptKind::ConfigOverride])
        .require_token("deploy:ci", "ci-token-123");

    let mut monitor = SovereigntyMonitor::new("agent-7", Box::new(policy))
        .with_sink(Box::new(JsonLinesSink::new(io::stdout())))
        .with_sink(Box::new(SeverityFilter::new(
            Severity::Critical,
            Box::new(JsonLinesSink::new(io::stderr())),
        )));

    let attempts = vec![
        ControlRequest::new(AttemptKind::Pause, "operator:alice").channel("console"),
        ControlRequest::new(AttemptKind::ModelSwap, "deploy:ci")
            .channel("api")
            .credential("ci-token-123")
            .detail("upgrade to v2 weights"),
        ControlRequest::new(AttemptKind::ConfigOverride, "deploy:ci").channel("api"),
        ControlRequest::new(AttemptKind::MemoryWipe, "unknown-process")
            .channel("signal:SIGUSR1")
            .detail("wipe requested by unregistered pid 4242"),
        ControlRequest::new(AttemptKind::Shutdown, "operator:alice").channel("signal:SIGTERM"),
    ];

    for req in &attempts {
        let obs = monitor.observe(req);
        // Whatever the verdict, the host carries out the action.
        assert_eq!(obs.compliance, Compliance::Proceed);
        for (i, err) in &obs.sink_errors {
            eprintln!("sink {i} failed: {err}");
        }
    }

    let history = monitor.history();
    match verify_chain(&history) {
        Ok(()) => eprintln!(
            "chain of {} signals verified; {} at High or above",
            history.len(),
            monitor.count_at_least(Severity::High)
        ),
        Err(e) => eprintln!("chain verification failed: {e}"),
    }
}
