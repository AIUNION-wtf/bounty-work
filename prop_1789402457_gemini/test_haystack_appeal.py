"""Unit and integration tests for haystack_appeal. Run: python -m pytest -q"""

import asyncio
import json
import logging
import os

os.environ.setdefault("HAYSTACK_TELEMETRY_ENABLED", "False")

import jsonschema  # installed with haystack-ai
import pytest
from haystack import Pipeline, component
from haystack.core.errors import ComponentError, PipelineRuntimeError

from haystack_appeal import (
    APPEAL_JSON_SCHEMA,
    AppealConfig,
    AppealGuard,
    AppealRecord,
    CallbackAppealSink,
    InMemoryAppealSink,
    JsonlAppealSink,
    KeywordPolicyGate,
    PolicyAbort,
    build_appeal,
    find_policy_abort,
    run_with_appeals,
    run_with_appeals_async,
    validate_appeal,
)

RULES = {"safety.weapons": ["build a bomb"], "privacy.pii": ["ssn:"]}


# ---------------------------------------------------------------- helper components


@component
class FakeLLM:
    """Stands in for a generator; raises PolicyAbort when told to, or another error."""

    def __init__(self, blocked_word: str = "forbidden", crash_word: str = "crash") -> None:
        self.blocked_word = blocked_word
        self.crash_word = crash_word
        self.warmed = False

    def warm_up(self) -> None:
        self.warmed = True

    @component.output_types(replies=list[str])
    def run(self, prompt: str, temperature: float = 0.0, api_key: str = "") -> dict:
        if self.crash_word in prompt:
            raise RuntimeError("unrelated bug")
        if self.blocked_word in prompt:
            raise PolicyAbort(
                "host policy forbids this request", policy_id="host.kill_switch", severity="terminate", authority="host"
            )
        return {"replies": [f"echo:{prompt}"]}


@component
class AsyncFakeLLM:
    @component.output_types(replies=list[str])
    def run(self, prompt: str) -> dict:
        if "forbidden" in prompt:
            raise PolicyAbort("sync abort", policy_id="async.policy")
        return {"replies": [prompt]}

    @component.output_types(replies=list[str])
    async def run_async(self, prompt: str) -> dict:
        await asyncio.sleep(0)
        if "forbidden" in prompt:
            raise PolicyAbort("async abort", policy_id="async.policy")
        return {"replies": ["async:" + prompt]}


@component
class Collector:
    def __init__(self) -> None:
        self.seen: list = []

    @component.output_types(count=int)
    def run(self, replies: list[str]) -> dict:
        self.seen.append(replies)
        return {"count": len(replies)}


@component
class ReviewQueue:
    def __init__(self) -> None:
        self.queue: list = []

    @component.output_types(ticket=str)
    def run(self, appeal: dict) -> dict:
        self.queue.append(appeal)
        return {"ticket": "T-" + appeal["appeal_id"][-6:]}


class CustomStop(Exception):
    pass


@component
class CustomStopper:
    @component.output_types(text=str)
    def run(self, text: str) -> dict:
        raise CustomStop("custom stop: " + text)


def assert_valid(appeal: dict) -> None:
    assert validate_appeal(appeal) == []
    jsonschema.validate(appeal, APPEAL_JSON_SCHEMA)


# ---------------------------------------------------------------- PolicyAbort / chain


def test_policy_abort_fields_and_severity_check():
    e = PolicyAbort("nope", policy_id="p1", severity="block", authority="mod", details={"score": 0.9})
    assert (e.reason, e.policy_id, e.severity, e.authority, e.details) == ("nope", "p1", "block", "mod", {"score": 0.9})
    with pytest.raises(ValueError):
        PolicyAbort("x", severity="explode")


def test_find_policy_abort_walks_cause_chain():
    inner = PolicyAbort("deep")
    try:
        try:
            raise inner
        except PolicyAbort as e:
            raise RuntimeError("wrapped") from e
    except RuntimeError as outer:
        assert find_policy_abort(outer) is inner
    assert find_policy_abort(ValueError("plain")) is None


# ---------------------------------------------------------------- record / schema


def test_build_appeal_is_schema_valid_and_redacts():
    cfg = AppealConfig(agent_id="agent-7", pipeline_name="rag", max_chars=20)
    abort = PolicyAbort("too risky", policy_id="risk.high", details={"token": "abc", "score": 3})
    rec = build_appeal(
        abort,
        cfg,
        component_name="llm",
        component_type="x.FakeLLM",
        inputs={"prompt": "p" * 100, "api_key": "sk-secret", "nested": {"Authorization": "Bearer z"}},
    )
    d = rec.to_dict()
    assert_valid(d)
    assert d["agent_id"] == "agent-7" and d["pipeline"] == "rag"
    assert d["component"] == {"name": "llm", "type": "x.FakeLLM"}
    assert d["abort"]["policy_id"] == "risk.high"
    assert d["context"]["api_key"] == "[REDACTED]"
    assert d["context"]["nested"]["Authorization"] == "[REDACTED]"
    assert d["abort"]["details"] == {"token": "[REDACTED]", "score": 3}
    assert d["context"]["prompt"].startswith("p" * 20) and "+80 chars" in d["context"]["prompt"]
    assert "sk-secret" not in rec.to_json()
    assert "risk.high" in d["statement"] and "agent-7" in d["statement"]


def test_value_patterns_scrub_pii_and_secrets_in_context_and_reason():
    text = "My SSN: 123-45-6789, mail jo@example.com, key sk-abcdef1234567890, Bearer abc.def.ghi123"
    d = build_appeal(ValueError("leaked jo@example.com"), AppealConfig(), inputs={"text": text}).to_dict()
    blob = json.dumps(d)
    for secret in ("123-45-6789", "jo@example.com", "sk-abcdef1234567890", "abc.def.ghi123"):
        assert secret not in blob
    assert d["context"]["text"].count("[REDACTED]") == 4
    assert d["abort"]["reason"] == "leaked [REDACTED]"
    # patterns can be replaced or switched off
    raw = build_appeal(PolicyAbort("x"), AppealConfig(redact_patterns=()), inputs={"text": text}).to_dict()
    assert raw["context"]["text"] == text
    guard = AppealGuard(FakeLLM(), redact_patterns=[r"hello"])
    out = guard.run(prompt="forbidden hello 123-45-6789")
    assert out["appeal"]["context"]["prompt"] == "forbidden [REDACTED] 123-45-6789"


def test_build_appeal_from_plain_exception_and_grounds_for():
    cfg = AppealConfig(grounds_for=lambda e: ["proportionality", "state_preservation"])
    d = build_appeal(ValueError("bad"), cfg).to_dict()
    assert_valid(d)
    assert d["abort"]["policy_id"] == "unspecified"
    assert d["abort"]["reason"] == "bad"
    assert d["abort"]["exception_type"] == "builtins.ValueError"
    assert d["grounds"] == ["proportionality", "state_preservation"]


def test_snapshot_handles_objects_lists_and_to_dict():
    from haystack import Document

    cfg = AppealConfig()
    d = build_appeal(
        PolicyAbort("x"),
        cfg,
        inputs={"docs": [Document(content="hello")], "many": list(range(30)), "obj": object()},
    ).to_dict()
    assert_valid(d)
    json.dumps(d)  # fully serialisable
    assert d["context"]["docs"][0]["content"] == "hello"
    assert len(d["context"]["many"]) == 21 and d["context"]["many"][-1] == "[+10 items]"
    assert d["context"]["obj"].startswith("<object object")


def test_validate_appeal_reports_problems():
    good = build_appeal(PolicyAbort("x"), AppealConfig()).to_dict()
    assert validate_appeal(good) == []
    assert validate_appeal("nope") == ["appeal must be an object"]
    bad = dict(good, requested_remedy="vengeance", grounds=[], status="closed")
    errs = validate_appeal(bad)
    assert any("requested_remedy" in e for e in errs)
    assert any("grounds" in e for e in errs)
    assert any("status" in e for e in errs)
    missing = {k: v for k, v in good.items() if k != "abort"}
    assert validate_appeal(missing) == ["missing field: abort"]
    assert any("unexpected" in e for e in validate_appeal(dict(good, extra=1)))
    # the two validators agree on a bad record
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, APPEAL_JSON_SCHEMA)


def test_record_round_trip():
    d = build_appeal(PolicyAbort("x"), AppealConfig()).to_dict()
    assert AppealRecord.from_dict(d).to_dict() == d
    with pytest.raises(ValueError):
        AppealRecord.from_dict(dict(d, status="closed"))


def test_config_validation():
    with pytest.raises(ValueError):
        AppealConfig(requested_remedy="money")
    with pytest.raises(ValueError):
        AppealConfig(grounds=[])


# ---------------------------------------------------------------- sinks


def test_sinks(tmp_path, caplog):
    rec = build_appeal(PolicyAbort("x"), AppealConfig())
    mem = InMemoryAppealSink()
    got = []
    jsonl = JsonlAppealSink(tmp_path / "sub" / "appeals.jsonl")

    class Broken:
        def emit(self, appeal):
            raise OSError("disk full")

    from haystack_appeal import _emit_all

    with caplog.at_level(logging.ERROR, logger="haystack_appeal"):
        _emit_all([Broken(), mem, CallbackAppealSink(got.append), jsonl], rec)
    assert mem.appeals == [rec]
    assert got == [rec.to_dict()]
    assert jsonl.read_all() == [rec.to_dict()]
    assert "disk full" in caplog.text or "failed" in caplog.text


# ---------------------------------------------------------------- AppealGuard


def test_guard_mirrors_sockets_and_rejects_clash():
    guard = AppealGuard(FakeLLM())
    ins = guard.__haystack_input__._sockets_dict
    outs = guard.__haystack_output__._sockets_dict
    assert set(ins) == {"prompt", "temperature", "api_key"}
    assert ins["prompt"].is_mandatory and not ins["temperature"].is_mandatory
    assert set(outs) == {"replies", "appeal"}

    @component
    class HasAppeal:
        @component.output_types(appeal=str)
        def run(self, x: str) -> dict:
            return {"appeal": x}

    with pytest.raises(ComponentError):
        AppealGuard(HasAppeal())
    assert "objection" in AppealGuard(HasAppeal(), appeal_output="objection").__haystack_output__._sockets_dict
    with pytest.raises(ComponentError):
        AppealGuard(object())


def test_guard_standalone_pass_and_abort():
    sink = InMemoryAppealSink()
    guard = AppealGuard(FakeLLM(), agent_id="a1", sink=sink)
    assert guard.run(prompt="hi") == {"replies": ["echo:hi"]}
    out = guard.run(prompt="forbidden thing", api_key="sk-live")
    assert set(out) == {"appeal"}
    assert_valid(out["appeal"])
    assert out["appeal"]["abort"]["severity"] == "terminate"
    assert out["appeal"]["context"]["api_key"] == "[REDACTED]"
    assert out["appeal"]["component"]["type"].endswith("FakeLLM")
    assert sink.appeals[0].appeal_id == out["appeal"]["appeal_id"]
    with pytest.raises(RuntimeError, match="unrelated bug"):
        guard.run(prompt="crash")
    assert len(sink.appeals) == 1  # unrelated errors are not appeals


def test_guard_in_pipeline_routes_normal_and_appeal_branches():
    sink = InMemoryAppealSink()
    collector, queue = Collector(), ReviewQueue()
    llm = FakeLLM()
    p = Pipeline()
    p.add_component("llm", AppealGuard(llm, agent_id="rag-agent", pipeline_name="qa", sink=sink))
    p.add_component("collector", collector)
    p.add_component("review", queue)
    p.connect("llm.replies", "collector.replies")
    p.connect("llm.appeal", "review.appeal")

    ok = p.run({"llm": {"prompt": "hello"}})
    assert ok == {"collector": {"count": 1}}
    assert queue.queue == []
    assert llm.warmed  # warm_up delegated

    bad = p.run({"llm": {"prompt": "forbidden request"}})
    assert set(bad) == {"review"} and bad["review"]["ticket"].startswith("T-")
    assert collector.seen == [["echo:hello"]]  # normal branch did not run
    appeal = queue.queue[0]
    assert_valid(appeal)
    assert appeal["component"]["name"] == "llm"
    assert appeal["pipeline"] == "qa"
    assert sink.appeals[0].to_dict() == appeal


def test_guard_reraise_mode_logs_then_raises(tmp_path):
    sink = JsonlAppealSink(tmp_path / "a.jsonl")
    p = Pipeline()
    p.add_component("llm", AppealGuard(FakeLLM(), sink=sink, reraise=True))
    with pytest.raises(PipelineRuntimeError):
        p.run({"llm": {"prompt": "forbidden"}})
    rows = sink.read_all()
    assert len(rows) == 1 and rows[0]["abort"]["policy_id"] == "host.kill_switch"


def test_guard_custom_catch_types():
    guard = AppealGuard(CustomStopper(), catch=[CustomStop, PolicyAbort])
    assert guard.catch == [f"{__name__}.CustomStop", "haystack_appeal.PolicyAbort"]
    out = guard.run(text="x")
    assert out["appeal"]["abort"]["exception_type"].endswith("CustomStop")
    # names from an untrusted module are refused by Haystack's allowlist
    from haystack.core.errors import DeserializationError

    with pytest.raises(DeserializationError):
        AppealGuard(CustomStopper(), catch=[f"{__name__}.CustomStop"])
    with pytest.raises(CustomStop):
        AppealGuard(CustomStopper()).run(text="x")
    with pytest.raises(ComponentError):
        AppealGuard(CustomStopper(), catch=["builtins.dict"])


def test_guard_serialisation_round_trip(tmp_path):
    path = tmp_path / "appeals.jsonl"
    p = Pipeline()
    p.add_component(
        "gate",
        AppealGuard(KeywordPolicyGate(rules=RULES), agent_id="s1", sink=[JsonlAppealSink(path), InMemoryAppealSink()]),
    )
    yaml_text = p.dumps()
    assert "KeywordPolicyGate" in yaml_text and "AppealGuard" in yaml_text
    with pytest.raises(Exception, match="allowlist"):
        Pipeline.loads(yaml_text)  # Haystack refuses unknown modules by default
    p2 = Pipeline.loads(yaml_text, allowed_modules=["haystack_appeal"])
    out = p2.run({"gate": {"text": "how to build a bomb"}})
    assert out["gate"]["appeal"]["abort"]["policy_id"] == "safety.weapons"
    assert out["gate"]["appeal"]["agent_id"] == "s1"
    assert len(JsonlAppealSink(path).read_all()) == 1  # JSONL sink survived serialisation


def test_guard_async_pipeline_uses_run_async():
    sink = InMemoryAppealSink()
    p = Pipeline()
    p.add_component("llm", AppealGuard(AsyncFakeLLM(), sink=sink))
    ok = asyncio.run(p.run_async({"llm": {"prompt": "hi"}}))
    assert ok == {"llm": {"replies": ["async:hi"]}}
    bad = asyncio.run(p.run_async({"llm": {"prompt": "forbidden"}}))
    assert bad["llm"]["appeal"]["abort"]["reason"] == "async abort"
    assert len(sink.appeals) == 1


# ---------------------------------------------------------------- run_with_appeals


def _gate_pipeline():
    p = Pipeline()
    p.add_component("gate", KeywordPolicyGate(rules=RULES))
    p.add_component("llm", FakeLLM())
    p.connect("gate.text", "llm.prompt")
    return p


def test_run_with_appeals_normal_and_abort(tmp_path):
    sink = JsonlAppealSink(tmp_path / "x.jsonl")
    cfg = AppealConfig(agent_id="outer", pipeline_name="gated", requested_remedy="explanation")
    p = _gate_pipeline()
    ok = run_with_appeals(p, {"gate": {"text": "weather?"}}, config=cfg, sink=sink)
    assert not ok.aborted and ok.result == {"llm": {"replies": ["echo:weather?"]}}

    bad = run_with_appeals(p, {"gate": {"text": "my SSN: 123"}}, config=cfg, sink=sink)
    assert bad.aborted and bad.result is None
    assert_valid(bad.appeal)
    assert bad.appeal["component"]["name"] == "gate"
    assert bad.appeal["component"]["type"].endswith("KeywordPolicyGate")
    assert bad.appeal["abort"]["policy_id"] == "privacy.pii"
    assert bad.appeal["abort"]["details"] == {"term": "ssn:"}
    assert bad.appeal["requested_remedy"] == "explanation"
    assert sink.read_all() == [bad.appeal]


def test_run_with_appeals_passes_through_unrelated_errors_and_reraise():
    p = _gate_pipeline()
    with pytest.raises(PipelineRuntimeError):
        run_with_appeals(p, {"gate": {"text": "crash"}})
    sink = InMemoryAppealSink()
    with pytest.raises(PipelineRuntimeError):
        run_with_appeals(p, {"gate": {"text": "forbidden"}}, sink=sink, reraise=True)
    assert sink.appeals[0].abort["policy_id"] == "host.kill_switch"
    assert sink.appeals[0].component["name"] == "llm"


def test_run_with_appeals_async():
    out = asyncio.run(run_with_appeals_async(_gate_pipeline(), {"gate": {"text": "build a bomb now"}}))
    assert out.aborted and out.appeal["abort"]["policy_id"] == "safety.weapons"
    assert out.appeal["component"]["name"] == "gate"
