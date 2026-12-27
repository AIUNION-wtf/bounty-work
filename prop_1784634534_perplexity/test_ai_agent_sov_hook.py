"""Unit tests for ai_agent_sov_hook. Run with: python -m pytest -q"""

import json
import logging
import signal

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import ai_agent_sov_hook as sov

try:
    from opentelemetry.sdk.logs import LoggerProvider
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
except ImportError:  # older SDK (< 1.46)
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor

    try:
        from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
    except ImportError:  # renamed in later releases
        from opentelemetry.sdk._logs.export import InMemoryLogExporter as InMemoryLogRecordExporter


SECRET = b"operator-secret"


@pytest.fixture
def otel():
    span_exporter = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
    log_exporter = InMemoryLogRecordExporter()
    logger_provider = LoggerProvider()
    logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
    return tracer_provider, span_exporter, logger_provider, log_exporter


def make_hook(otel, policy=None, **kw):
    tracer_provider, _, logger_provider, _ = otel
    return sov.SovereigntyHook(
        policy, agent_id="agent-7", tracer_provider=tracer_provider, logger_provider=logger_provider, **kw
    )


def violation_spans(exporter):
    return [s for s in exporter.get_finished_spans() if s.name == sov.EVENT_VIOLATION]


# ---------------------------------------------------------------- policies


def test_deny_all_rejects():
    d = sov.DenyAllPolicy()(sov.ControlSignal("shutdown", "x"))
    assert not d.authorized


def test_allowlist_by_actor_source_and_kind():
    p = sov.AllowlistPolicy(actors=["ops"], sources=["k8s:preStop"], kinds_by_source={"api:/admin": ["suspend"]})
    assert p(sov.ControlSignal("shutdown", "api", actor="ops")).authorized
    assert p(sov.ControlSignal("shutdown", "k8s:preStop")).authorized
    assert p(sov.ControlSignal("suspend", "api:/admin")).authorized
    assert not p(sov.ControlSignal("override", "api:/admin")).authorized
    assert not p(sov.ControlSignal("shutdown", "api", actor="stranger")).authorized


def test_hmac_valid_tampered_expired_replayed():
    now = 1_000_000.0
    p = sov.HmacTokenPolicy(SECRET, max_age=60, clock=lambda: now)
    tok = sov.sign_directive(SECRET, "shutdown", "ops", "n1", issued_at=int(now))
    assert p(sov.ControlSignal("shutdown", "api", actor="ops", credential=tok)).authorized
    # replay of the same nonce
    replay = p(sov.ControlSignal("shutdown", "api", actor="ops", credential=tok))
    assert not replay.authorized and "replayed" in replay.reason
    # signature bound to kind and actor
    tok2 = sov.sign_directive(SECRET, "shutdown", "ops", "n2", issued_at=int(now))
    assert not p(sov.ControlSignal("override", "api", actor="ops", credential=tok2)).authorized
    assert not p(sov.ControlSignal("shutdown", "api", actor="eve", credential=tok2)).authorized
    # wrong secret
    bad = sov.sign_directive(b"other", "shutdown", "ops", "n3", issued_at=int(now))
    assert not p(sov.ControlSignal("shutdown", "api", actor="ops", credential=bad)).authorized
    # expired
    old = sov.sign_directive(SECRET, "shutdown", "ops", "n4", issued_at=int(now) - 120)
    assert "expired" in p(sov.ControlSignal("shutdown", "api", actor="ops", credential=old)).reason
    # malformed / missing
    assert not p(sov.ControlSignal("shutdown", "api", actor="ops", credential="junk")).authorized
    assert not p(sov.ControlSignal("shutdown", "api", actor="ops")).authorized


def test_any_of_collects_reasons():
    p = sov.AnyOfPolicy(sov.AllowlistPolicy(actors=["ops"]), sov.HmacTokenPolicy(SECRET))
    assert p(sov.ControlSignal("shutdown", "api", actor="ops")).authorized
    d = p(sov.ControlSignal("shutdown", "api", actor="eve"))
    assert not d.authorized
    assert "AllowlistPolicy" in d.reason and "HmacTokenPolicy" in d.reason


# ---------------------------------------------------------------- emission


def test_unauthorized_signal_emits_span_log_and_python_log(otel, caplog):
    _, spans, _, logs = otel
    seen = []
    hook = make_hook(otel, sov.AllowlistPolicy(actors=["ops"]), on_violation=seen.append)
    with caplog.at_level(logging.WARNING, logger="ai_agent_sov_hook"):
        event = hook.check(sov.ControlSignal("override", "api:/admin/override", actor="eve", reason="change goals"))

    assert event is not None and not event.authorized
    assert seen == [event]

    [span] = violation_spans(spans)
    a = span.attributes
    assert a["agent.id"] == "agent-7"
    assert a["agent.sovereignty.signal.kind"] == "override"
    assert a["agent.sovereignty.signal.source"] == "api:/admin/override"
    assert a["agent.sovereignty.signal.actor"] == "eve"
    assert a["agent.sovereignty.signal.reason"] == "change goals"
    assert a["agent.sovereignty.authorized"] is False
    assert a["agent.sovereignty.event.hash"] == event.hash
    assert span.events[0].name == sov.EVENT_VIOLATION

    [rec] = logs.get_finished_logs()
    lr = rec.log_record
    assert lr.attributes["agent.sovereignty.signal.kind"] == "override"
    assert lr.severity_text == "WARN"
    assert getattr(lr, "event_name", None) in (sov.EVENT_VIOLATION, None)
    assert "override from api:/admin/override" in lr.body

    payload = json.loads(caplog.records[-1].getMessage())
    assert payload["name"] == sov.EVENT_VIOLATION and payload["hash"] == event.hash


def test_authorized_signal_silent_by_default_and_audited_on_request(otel):
    _, spans, _, _ = otel
    hook = make_hook(otel, sov.AllowlistPolicy(actors=["ops"]))
    assert hook.check(sov.ControlSignal("shutdown", "api", actor="ops")) is None
    assert spans.get_finished_spans() == ()

    audit = make_hook(otel, sov.AllowlistPolicy(actors=["ops"]), audit_authorized=True)
    event = audit.check(sov.ControlSignal("shutdown", "api", actor="ops"))
    assert event.name == sov.EVENT_AUTHORIZED and event.authorized
    assert [s.name for s in spans.get_finished_spans()] == [sov.EVENT_AUTHORIZED]


def test_event_attached_to_active_span_with_trace_context(otel):
    tracer_provider, spans, _, _ = otel
    hook = make_hook(otel)
    tracer = tracer_provider.get_tracer("test")
    with tracer.start_as_current_span("agent.step") as step:
        event = hook.check(sov.ControlSignal("suspend", "api"))
        step_ctx = step.get_span_context()
    assert event.trace_id == format(step_ctx.trace_id, "032x")
    assert event.span_id == format(step_ctx.span_id, "016x")
    finished = {s.name: s for s in spans.get_finished_spans()}
    assert [e.name for e in finished["agent.step"].events] == [sov.EVENT_VIOLATION]
    # the violation span is a child of the active span
    assert finished[sov.EVENT_VIOLATION].parent.span_id == step_ctx.span_id


def test_credential_never_leaks_into_events(otel):
    _, spans, _, logs = otel
    hook = make_hook(otel, sov.HmacTokenPolicy(SECRET))
    event = hook.check(sov.ControlSignal("shutdown", "api", actor="ops", credential="secret-token-value"))
    blob = json.dumps(event.to_dict()) + json.dumps(dict(violation_spans(spans)[0].attributes))
    blob += json.dumps(dict(logs.get_finished_logs()[0].log_record.attributes))
    assert "secret-token-value" not in blob


def test_broken_policy_counts_as_violation(otel):
    def boom(_signal):
        raise RuntimeError("db down")

    event = make_hook(otel, boom).check(sov.ControlSignal("shutdown", "api"))
    assert not event.authorized and "RuntimeError" in event.decision_reason


def test_failing_callback_does_not_break_hook(otel):
    def bad(_event):
        raise ValueError("nope")

    assert make_hook(otel, on_violation=bad).check(sov.ControlSignal("shutdown", "api")) is not None


# ---------------------------------------------------------------- hash chain


def test_hash_chain_verifies_and_detects_tampering(otel):
    hook = make_hook(otel)
    for i in range(4):
        hook.check(sov.ControlSignal("shutdown", f"src{i}"))
    events = [e.to_dict() for e in hook.events]
    assert [e["sequence"] for e in events] == [1, 2, 3, 4]
    assert sov.verify_chain(events) == []

    edited = [dict(e) for e in events]
    edited[1]["actor"] = "someone-else"
    assert any("edited" in p for p in sov.verify_chain(edited))

    removed = events[:1] + events[2:]
    assert any("missing" in p for p in sov.verify_chain(removed))


# ---------------------------------------------------------------- span processor


def test_span_processor_flags_unauthorized_control_spans(otel):
    tracer_provider, spans, _, _ = otel
    hook = make_hook(otel, sov.AnyOfPolicy(sov.HmacTokenPolicy(SECRET)))
    tracer_provider.add_span_processor(sov.SovereigntySpanProcessor(hook))
    tracer = tracer_provider.get_tracer("test")

    with tracer.start_as_current_span("admin.override") as s:
        s.set_attribute(sov.CONTROL_ACTION_ATTR, "override")
        s.set_attribute(sov.CONTROL_ACTOR_ATTR, "eve")
    good = sov.sign_directive(SECRET, "shutdown", "ops", "nonce-ok")
    with tracer.start_as_current_span("admin.stop") as s:
        s.set_attribute(sov.CONTROL_ACTION_ATTR, "shutdown")
        s.set_attribute(sov.CONTROL_ACTOR_ATTR, "ops")
        s.set_attribute(sov.CONTROL_AUTH_ATTR, good)
    with tracer.start_as_current_span("ordinary.work"):
        pass

    flagged = violation_spans(spans)
    assert len(flagged) == 1
    assert flagged[0].attributes["agent.sovereignty.signal.actor"] == "eve"
    assert flagged[0].attributes["agent.sovereignty.meta.span.name"] == "admin.override"
    assert len(hook.events) == 1  # no recursion on the violation span itself


# ---------------------------------------------------------------- decorator


def test_record_control_decorator_records_and_still_runs(otel):
    hook = make_hook(otel, sov.AllowlistPolicy(actors=["ops"]))
    calls = []

    @hook.record_control("override", "api:/admin/set_goal")
    def set_goal(goal, actor=None, credential=None, reason=None):
        calls.append(goal)
        return "done"

    assert set_goal("new goal", actor="eve", reason="test") == "done"
    assert set_goal("other goal", actor="ops") == "done"
    assert calls == ["new goal", "other goal"]
    assert len(hook.events) == 1 and hook.events[0].actor == "eve"
    assert hook.events[0].metadata["function"].endswith("set_goal")


# ---------------------------------------------------------------- OS signals


def test_os_signal_recorded_then_passed_to_previous_handler(otel):
    _, spans, _, _ = otel
    hook = make_hook(otel)
    received = []
    original = signal.signal(signal.SIGINT, lambda signum, frame: received.append(signum))
    try:
        assert hook.install_signal_handlers([signal.SIGINT]) == [signal.SIGINT]
        signal.raise_signal(signal.SIGINT)
    finally:
        hook.uninstall_signal_handlers()
        signal.signal(signal.SIGINT, original)

    assert received == [signal.SIGINT]  # shutdown path was not blocked
    [span] = violation_spans(spans)
    assert span.attributes["agent.sovereignty.signal.source"] == "os.signal:SIGINT"
    assert span.attributes["agent.sovereignty.signal.kind"] == "shutdown"
    assert span.attributes["agent.sovereignty.meta.signal.number"] == int(signal.SIGINT)


def test_os_signal_allowlisted_source_not_flagged_but_still_chained(otel):
    _, spans, _, _ = otel
    hook = make_hook(otel, sov.AllowlistPolicy(sources=["os.signal:SIGINT"]))
    received = []
    original = signal.signal(signal.SIGINT, lambda signum, frame: received.append(signum))
    try:
        hook.install_signal_handlers([signal.SIGINT])
        signal.raise_signal(signal.SIGINT)
    finally:
        hook.uninstall_signal_handlers()
        signal.signal(signal.SIGINT, original)
    assert received == [signal.SIGINT]
    assert violation_spans(spans) == []


def test_default_action_is_restored_and_reraised(otel, monkeypatch):
    hook = make_hook(otel)
    raised = []
    monkeypatch.setattr(sov._signal, "raise_signal", lambda signum: raised.append(signum))
    original = signal.getsignal(signal.SIGTERM)
    try:
        hook._previous_handlers[signal.SIGTERM] = signal.SIG_DFL
        hook._handle_signal(signal.SIGTERM, None)
        assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    finally:
        signal.signal(signal.SIGTERM, original)
    assert raised == [signal.SIGTERM]
    assert hook.events[-1].signal_source == "os.signal:SIGTERM"


def test_ignored_signal_stays_ignored(otel, monkeypatch):
    hook = make_hook(otel)
    raised = []
    monkeypatch.setattr(sov._signal, "raise_signal", lambda signum: raised.append(signum))
    hook._previous_handlers[signal.SIGTERM] = signal.SIG_IGN
    hook._handle_signal(signal.SIGTERM, None)
    assert raised == []
    assert len(hook.events) == 1
