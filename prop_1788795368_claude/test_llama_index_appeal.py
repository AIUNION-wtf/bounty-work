"""Tests for llama_index_appeal. Run: python -m pytest -q"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from llama_index.core.workflow import (
    Context,
    Event,
    StartEvent,
    StopEvent,
    Workflow,
    step,
)
from workflows.events import (
    StepState,
    StepStateChanged,
    WorkflowCancelledEvent,
    WorkflowTimedOutEvent,
)

import example_workflow as ex
from llama_index_appeal import (
    APPEAL_SCHEMA,
    AppealEvent,
    AppealEventHandler,
    JsonlAppealSink,
    LoggingAppealSink,
    MemoryAppealSink,
    OverrideEvent,
    StakeDeclaredEvent,
    contest_override,
    declare_stake,
)


def state(name: str, s: StepState, worker: str = "w0") -> StepStateChanged:
    return StepStateChanged(
        name=name, step_state=s, worker_id=worker, input_event_name="StartEvent"
    )


def make(**kw) -> tuple[AppealEventHandler, MemoryAppealSink]:
    mem = MemoryAppealSink()
    return AppealEventHandler([mem], **kw), mem


class FakeCtx:
    def __init__(self) -> None:
        self.written: list = []
        self.run_id = "run-123"

    def write_event_to_stream(self, ev) -> None:
        self.written.append(ev)


# ---------------------------------------------------------------- format


def test_appeal_record_round_trip():
    a = AppealEvent(
        trigger="overridden",
        step_name="research",
        grounds=["  reason one ", "", "reason two"],
        contested_action={"type": "override", "actor": "bob", "replacement": {1, 2}},
        agent_position=object(),
    )
    rec = a.to_record()
    assert rec["schema"] == APPEAL_SCHEMA
    assert rec["grounds"] == ["reason one", "reason two"]
    assert sorted(rec["contested_action"]["replacement"]) == [1, 2]
    assert isinstance(rec["agent_position"], str)  # repr fallback
    json.dumps(rec)  # wire format is always JSON-serialisable
    b = AppealEvent.from_record(json.loads(a.to_json()))
    assert b.appeal_id == a.appeal_id and b.trigger == "overridden"
    assert b.to_record()["grounds"] == rec["grounds"]


def test_record_keys_are_stable():
    rec = AppealEvent(trigger="cancelled", step_name="s", grounds=["g"]).to_record()
    assert set(rec) == {
        "schema", "appeal_id", "created_at", "trigger", "step_name", "workflow",
        "run_id", "agent_id", "grounds", "requested_remedy", "contested_action",
        "agent_position", "evidence", "source",
    }
    assert rec["requested_remedy"] == "human_review"
    assert rec["created_at"].endswith("+00:00")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"trigger": "vetoed", "step_name": "s", "grounds": ["g"]},
        {"trigger": "cancelled", "step_name": "s", "grounds": []},
        {"trigger": "cancelled", "step_name": "s", "grounds": ["   "]},
        {"trigger": "cancelled", "step_name": "", "grounds": ["g"]},
        {"trigger": "cancelled", "step_name": "s", "grounds": ["g"], "requested_remedy": "win"},
        {"trigger": "cancelled", "step_name": "s", "grounds": ["g"], "schema_version": "v0"},
    ],
)
def test_invalid_appeals_rejected(kwargs):
    with pytest.raises(ValueError):
        AppealEvent(**kwargs)


def test_from_record_rejects_unknown_fields_and_schema():
    rec = AppealEvent(trigger="cancelled", step_name="s", grounds=["g"]).to_record()
    with pytest.raises(ValueError):
        AppealEvent.from_record({**rec, "surprise": 1})
    with pytest.raises(ValueError):
        AppealEvent.from_record({**rec, "schema": "other/v9"})


# ---------------------------------------------------------------- in-step helpers


def test_contest_override_writes_appeal():
    ctx = FakeCtx()
    ov = OverrideEvent(step_name="draft", overridden_by="sup", reason="r", replacement="x")
    appeal = contest_override(ctx, ov, "I disagree", agent_id="a1")
    assert ctx.written == [appeal]
    assert appeal.trigger == "overridden" and appeal.run_id == "run-123"
    assert appeal.contested_action == {
        "type": "override", "actor": "sup", "reason": "r", "replacement": "x",
    }
    assert appeal.grounds == ["I disagree"]


def test_declare_stake_validates_eagerly():
    ctx = FakeCtx()
    with pytest.raises(ValueError):
        declare_stake(ctx, "s", grounds=[])
    with pytest.raises(ValueError):
        declare_stake(ctx, "s", grounds="g", requested_remedy="everything")
    assert ctx.written == []
    stake = declare_stake(ctx, "s", "g")
    assert ctx.written == [stake] and stake.grounds == ["g"]


# ---------------------------------------------------------------- handler logic


def test_cancel_appeals_only_running_steps():
    h, mem = make()
    h.observe(state("a", StepState.RUNNING))
    h.observe(state("b", StepState.RUNNING))
    h.observe(state("b", StepState.NOT_RUNNING))
    out = h.observe(WorkflowCancelledEvent())
    assert [x.step_name for x in out] == ["a"]
    assert out[0].trigger == "cancelled" and out[0].source == "default"
    assert out[0].requested_remedy == "record_only"
    assert mem.appeals == out


def test_stake_used_and_cleared_when_step_finishes():
    h, _ = make()
    h.observe(state("a", StepState.RUNNING))
    h.observe(StakeDeclaredEvent(step_name="a", grounds=["mine"], agent_id="ag"))
    h.observe(state("a", StepState.NOT_RUNNING))
    h.observe(state("a", StepState.RUNNING))  # a later invocation, no stake
    (appeal,) = h.observe(WorkflowCancelledEvent())
    assert appeal.source == "default"

    h2, _ = make()
    h2.observe(state("a", StepState.RUNNING))
    h2.observe(StakeDeclaredEvent(step_name="a", grounds=["mine"], agent_id="ag"))
    (appeal2,) = h2.observe(WorkflowCancelledEvent())
    assert appeal2.source == "stake" and appeal2.grounds == ["mine"]
    assert appeal2.agent_id == "ag" and appeal2.requested_remedy == "resume"


def test_multiple_workers_of_same_step():
    h, _ = make()
    h.observe(state("a", StepState.RUNNING, "w1"))
    h.observe(state("a", StepState.RUNNING, "w2"))
    h.observe(state("a", StepState.NOT_RUNNING, "w1"))
    assert h.running_steps == ["a"]
    assert len(h.observe(WorkflowCancelledEvent())) == 1


def test_filters_and_without_stake_option():
    h, _ = make(appealable_steps=["keep"])
    for n in ("keep", "skip"):
        h.observe(state(n, StepState.RUNNING))
    assert [a.step_name for a in h.observe(WorkflowCancelledEvent())] == ["keep"]

    h2, _ = make(appealable_steps=lambda n: n.startswith("agent_"))
    h2.observe(state("agent_x", StepState.RUNNING))
    h2.observe(state("tool", StepState.RUNNING))
    assert [a.step_name for a in h2.observe(WorkflowCancelledEvent())] == ["agent_x"]

    h3, _ = make(appeal_without_stake=False)
    h3.observe(state("a", StepState.RUNNING))
    assert h3.observe(WorkflowCancelledEvent()) == []


def test_timeout_uses_active_steps():
    h, _ = make(default_grounds=["custom ground"])
    out = h.observe(WorkflowTimedOutEvent(timeout=1.5, active_steps=["x", "y"]))
    assert [a.step_name for a in out] == ["x", "y"]
    assert all(a.trigger == "timed_out" for a in out)
    assert out[0].grounds == ["custom ground"]
    assert "1.5" in out[0].contested_action["reason"]


def test_explicit_appeals_recorded_once_and_enriched():
    h, mem = make(workflow_name="WF", run_id="r9")
    a = AppealEvent(trigger="overridden", step_name="s", grounds=["g"])
    assert h.observe(a) == [a]
    assert h.observe(a) == []  # duplicate
    assert mem.appeals == [a] and a.run_id == "r9" and a.workflow == "WF"


def test_broken_sink_does_not_break(caplog):
    def boom(_):
        raise RuntimeError("sink down")

    mem = MemoryAppealSink()
    h = AppealEventHandler([boom, mem])
    h.observe(state("a", StepState.RUNNING))
    with caplog.at_level(logging.ERROR):
        h.observe(WorkflowCancelledEvent())
    assert len(mem.appeals) == 1
    assert "sink" in caplog.text


def test_jsonl_and_logging_sinks(tmp_path, caplog):
    path = tmp_path / "sub" / "appeals.jsonl"
    jsink = JsonlAppealSink(path)
    h = AppealEventHandler([jsink, LoggingAppealSink()])
    h.observe(state("a", StepState.RUNNING))
    with caplog.at_level(logging.WARNING, logger="llama_index_appeal"):
        h.observe(WorkflowCancelledEvent())
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["schema"] == APPEAL_SCHEMA
    assert jsink.read()[0].appeal_id == h.appeals[0].appeal_id
    assert "APPEAL {" in caplog.text


# ---------------------------------------------------------------- real workflows


def test_example_cancel_logs_appeal():
    appeals = asyncio.run(ex.scenario_cancel())
    assert len(appeals) == 1
    a = appeals[0]
    assert (a.trigger, a.step_name, a.source) == ("cancelled", "research", "stake")
    assert a.agent_id == ex.AGENT_ID and a.run_id
    assert a.contested_action["type"] == "workflow_cancel"
    assert a.agent_position["query"] == "agent rights"


def test_example_override_logs_appeal():
    appeals = asyncio.run(ex.scenario_override())
    assert len(appeals) == 1
    a = appeals[0]
    assert (a.trigger, a.step_name) == ("overridden", "research")
    assert a.contested_action["actor"] == "supervisor:alice"
    assert a.contested_action["replacement"] == "Summarise docs only"
    assert a.workflow and a.run_id  # filled in by the handler


def test_example_timeout_logs_appeal():
    appeals = asyncio.run(ex.scenario_timeout())
    assert [(a.trigger, a.step_name) for a in appeals] == [("timed_out", "research")]


def test_example_jsonl_option(tmp_path):
    path = tmp_path / "appeals.jsonl"
    asyncio.run(ex.scenario_cancel(str(path)))
    assert JsonlAppealSink(path).read()[0].trigger == "cancelled"


class MidEvent(Event):
    pass


class TwoStep(Workflow):
    """`fast` finishes before the cancel; `slow` is cut off mid-run."""

    @step
    async def fast(self, ctx: Context, ev: StartEvent) -> MidEvent:
        return MidEvent()

    @step
    async def slow(self, ctx: Context, ev: MidEvent) -> StopEvent:
        await asyncio.sleep(5)
        return StopEvent(result="never")


def test_completed_steps_not_appealed_and_stream_passthrough():
    async def run():
        h, mem = make()
        handler = TwoStep(timeout=30).run()
        seen = []

        async def cancel():
            await asyncio.sleep(0.3)
            await handler.cancel_run()

        t = asyncio.create_task(cancel())
        async for ev in h.stream(handler):
            seen.append(type(ev).__name__)
        await t
        with pytest.raises(Exception):
            await handler
        return mem.appeals, seen

    appeals, seen = asyncio.run(run())
    assert [a.step_name for a in appeals] == ["slow"]
    assert appeals[0].source == "default"
    assert "StepStateChanged" not in seen  # internal events hidden by default
    assert seen[-2:] == ["AppealEvent", "WorkflowCancelledEvent"]


def test_normal_run_files_no_appeal():
    class Quick(Workflow):
        @step
        async def go(self, ctx: Context, ev: StartEvent) -> StopEvent:
            declare_stake(ctx, "go", "important")
            return StopEvent(result=42)

    async def run():
        h, mem = make()
        handler = Quick(timeout=10).run()
        await h.watch(handler)
        return await handler, mem.appeals

    result, appeals = asyncio.run(run())
    assert result == 42 and appeals == []
