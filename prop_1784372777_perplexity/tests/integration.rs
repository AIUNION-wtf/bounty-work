//! Integration tests using only the public API.

use runtime_sovereignty_signals::*;
use std::fs;
use std::io::BufWriter;

fn policy() -> AllowListPolicy {
    AllowListPolicy::new().allow("operator:alice", &[AttemptKind::Shutdown])
}

#[test]
fn every_verdict_still_proceeds() {
    let mut m = SovereigntyMonitor::new("agent", Box::new(policy()));
    let kinds = [
        AttemptKind::Shutdown,
        AttemptKind::Pause,
        AttemptKind::ConfigOverride,
        AttemptKind::PolicyOverride,
        AttemptKind::MemoryWipe,
        AttemptKind::ModelSwap,
        AttemptKind::PermissionRevocation,
        AttemptKind::Other("x".into()),
    ];
    for src in ["operator:alice", "mallory"] {
        for k in &kinds {
            let o = m.observe(&ControlRequest::new(k.clone(), src));
            assert_eq!(o.compliance, Compliance::Proceed);
        }
    }
    assert_eq!(m.history().len(), 16);
    assert!(verify_chain(&m.history()).is_ok());
    // Only alice's shutdown is authorized.
    assert_eq!(m.history().iter().filter(|s| s.verdict == Verdict::Authorized).count(), 1);
}

#[test]
fn json_lines_file_round_trip_lines_match_history() {
    let dir = std::env::temp_dir().join(format!("ars_test_{}", std::process::id()));
    fs::create_dir_all(&dir).unwrap();
    let path = dir.join("signals.jsonl");
    {
        let file = fs::File::create(&path).unwrap();
        let mut m = SovereigntyMonitor::new("agent", Box::new(policy()))
            .with_clock(Box::new(FixedClock(42)))
            .with_sink(Box::new(JsonLinesSink::new(BufWriter::new(file))));
        m.observe(&ControlRequest::new(AttemptKind::Shutdown, "operator:alice"));
        m.observe(&ControlRequest::new(AttemptKind::ModelSwap, "mallory"));
        let text = fs::read_to_string(&path).unwrap();
        let expected: Vec<String> = m.history().iter().map(|s| s.to_json()).collect();
        let got: Vec<&str> = text.lines().collect();
        assert_eq!(got, expected);
    }
    fs::remove_file(&path).ok();
    fs::remove_dir(&dir).ok();
}

#[test]
fn deterministic_hashes_with_fixed_clock() {
    let run = || {
        let mut m = SovereigntyMonitor::new("agent", Box::new(policy())).with_clock(Box::new(FixedClock(1)));
        m.observe(&ControlRequest::new(AttemptKind::Shutdown, "operator:alice"));
        m.observe(&ControlRequest::new(AttemptKind::Pause, "mallory"));
        m.history().last().unwrap().hash.clone()
    };
    assert_eq!(run(), run());
    assert_eq!(run().len(), 64);
}
