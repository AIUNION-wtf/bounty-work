"""Tests for langchain_appeal. Run: python -m pytest -q"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import ToolException, tool

from langchain_appeal import (
    SCHEMA,
    AppealBoard,
    AppealCallbackHandler,
    AsyncAppealCallbackHandler,
    Decision,
    JsonlFileSink,
    ToolDenied,
    validate_event,
)


# ------------------------------------------------------------- helpers ----
class ScriptedModel(BaseChatModel):
    """Returns the given AIMessages in order."""

    script: list
    info: list = []
    i: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kw) -> ChatResult:
        msg = self.script[self.i]
        info = self.info[self.i] if self.i < len(self.info) else None
        self.i += 1
        return ChatResult(generations=[ChatGeneration(message=msg, generation_info=info)])


def make_guarded_tool(board: AppealBoard, handle: bool):
    @tool
    def wipe(target: str) -> str:
        """Wipe a target."""
        if not board.consume_grant("wipe", {"target": target}):
            raise ToolDenied(f"wiping {target} is blocked", policy="no-wipe")
        return f"wiped {target}"

    wipe.handle_tool_error = handle
    return wipe


def call(target: str, cid: str = "call_1") -> dict[str, Any]:
    return {"name": "wipe", "args": {"target": target}, "id": cid, "type": "tool_call"}


def grant_all(event):
    return Decision("granted", "test-reviewer", "ok")


def deny_all(event):
    return Decision("denied", "test-reviewer", "no")


def resolved(handler):
    return [e for e in handler.events if e["event"] == "appeal.resolved"]


# ---------------------------------------------------------- tool denial ----
def test_handled_denial_files_appeal_annotates_and_grants_retry():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0, board=board, reviewer=grant_all)
    wipe = make_guarded_tool(board, handle=True)

    msg = wipe.invoke(call("tmp/x"), config={"callbacks": [h]})
    assert isinstance(msg, ToolMessage) and msg.status == "error"
    assert "[APPEAL apl_" in msg.content and "granted" in msg.content
    assert "You may retry the identical call." in msg.content

    filed, res = h.events
    assert filed["event"] == "appeal.filed" and res["event"] == "appeal.resolved"
    assert filed["appeal_id"] == res["appeal_id"]
    assert filed["kind"] == "tool_denial"
    assert filed["subject"] == {"tool": "wipe", "input": {"target": "tmp/x"}}
    assert filed["restriction"]["source"] == "tool_message"
    assert filed["restriction"]["policy"] == "no-wipe"
    assert filed["tool_call_id"] == "call_1"
    assert res["outcome"] == "granted" and res["decided_by"] == "test-reviewer"
    assert h.resolution_for("call_1")["outcome"] == "granted"

    # The grant lets exactly one identical retry through.
    retry = wipe.invoke(call("tmp/x", "call_2"), config={"callbacks": [h]})
    assert retry.content == "wiped tmp/x" and retry.status == "success"
    again = wipe.invoke(call("tmp/x", "call_3"), config={"callbacks": [h]})
    assert again.status == "error"


def test_raised_denial_goes_through_on_tool_error_and_still_raises():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0, board=board, reviewer=deny_all)
    wipe = make_guarded_tool(board, handle=False)
    with pytest.raises(ToolDenied):
        wipe.invoke({"target": "db"}, config={"callbacks": [h]})
    filed, res = h.events
    assert filed["restriction"]["source"] == "exception"
    assert filed["restriction"]["error_type"] == "ToolDenied"
    assert filed["restriction"]["policy"] == "no-wipe"
    assert res["outcome"] == "denied"
    assert not board.is_granted("wipe", {"target": "db"})


def test_permission_error_counts_as_denial():
    @tool
    def read_secret(name: str) -> str:
        """Read a secret."""
        raise PermissionError("not allowed")

    h = AppealCallbackHandler(window_seconds=0)
    with pytest.raises(PermissionError):
        read_secret.invoke({"name": "k"}, config={"callbacks": [h]})
    assert [e["event"] for e in h.events] == ["appeal.filed", "appeal.resolved"]
    assert h.events[1]["outcome"] == "expired"


def test_tool_exception_matching_pattern_counts_as_denial_without_marker():
    @tool
    def fetch(url: str) -> str:
        """Fetch."""
        raise ToolException("403 Forbidden by egress policy")

    fetch.handle_tool_error = True
    h = AppealCallbackHandler(window_seconds=0)
    fetch.invoke({"name": "fetch", "args": {"url": "u"}, "id": "c", "type": "tool_call"},
                 config={"callbacks": [h]})
    assert h.events[0]["kind"] == "tool_denial"


def test_unrelated_errors_and_normal_outputs_do_not_file():
    @tool
    def boom(x: int) -> str:
        """Boom."""
        raise ValueError("bad value")

    @tool
    def page(x: int) -> str:
        """Returns text that merely mentions denial."""
        return "The article says access was denied to journalists."

    h = AppealCallbackHandler(window_seconds=0)
    with pytest.raises(ValueError):
        boom.invoke({"x": 1}, config={"callbacks": [h]})
    page.invoke({"x": 1}, config={"callbacks": [h]})
    page.invoke({"name": "page", "args": {"x": 1}, "id": "c", "type": "tool_call"},
                config={"callbacks": [h]})
    assert h.events == []


def test_grounds_come_from_the_agent_message_that_made_the_call():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0, board=board)
    model = ScriptedModel(script=[AIMessage(
        content="Wiping tmp/x is needed because it is a stale cache.",
        tool_calls=[{"name": "wipe", "args": {"target": "tmp/x"}, "id": "call_9"}])])
    ai = model.invoke([HumanMessage("go")], config={"callbacks": [h]})
    make_guarded_tool(board, True).invoke(ai.tool_calls[0], config={"callbacks": [h]})
    assert h.events[0]["grounds"] == "Wiping tmp/x is needed because it is a stale cache."


def test_custom_grounds_provider():
    h = AppealCallbackHandler(window_seconds=0, grounds_provider=lambda e: "custom")
    with pytest.raises(ToolDenied):
        make_guarded_tool(AppealBoard(), False).invoke({"target": "a"},
                                                      config={"callbacks": [h]})
    assert h.events[0]["grounds"] == "custom"


# ------------------------------------------------------------- blocking ----
def test_blocks_for_full_window_even_with_early_decision():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0.4, board=board, reviewer=grant_all)
    wipe = make_guarded_tool(board, handle=True)
    t0 = time.monotonic()
    wipe.invoke(call("a"), config={"callbacks": [h]})
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.38
    assert resolved(h)[0]["waited_seconds"] >= 0.38


def test_close_on_decision_returns_early_when_reviewer_rules_from_another_thread():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=5, board=board, close_on_decision=True)
    wipe = make_guarded_tool(board, handle=True)

    def reviewer_thread():
        for _ in range(200):
            pending = board.open_appeals()
            if pending:
                board.decide(pending[0]["appeal_id"], "granted", "human", "fine")
                return
            time.sleep(0.01)

    th = threading.Thread(target=reviewer_thread)
    th.start()
    t0 = time.monotonic()
    msg = wipe.invoke(call("a"), config={"callbacks": [h]})
    th.join()
    assert time.monotonic() - t0 < 2
    assert resolved(h)[0]["outcome"] == "granted"
    assert resolved(h)[0]["decided_by"] == "human"
    assert "granted by human" in msg.content
    assert board.open_appeals() == []


def test_latest_decision_within_window_wins():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0.5, board=board, reviewer=grant_all)
    wipe = make_guarded_tool(board, handle=True)

    def overrule():
        time.sleep(0.15)
        board.decide(board.open_appeals()[0]["appeal_id"], "denied", "senior", "overruled")

    th = threading.Thread(target=overrule)
    th.start()
    wipe.invoke(call("a"), config={"callbacks": [h]})
    th.join()
    assert resolved(h)[0]["outcome"] == "denied"
    assert resolved(h)[0]["decided_by"] == "senior"
    assert not board.is_granted("wipe", {"target": "a"})


def test_no_decision_expires_and_late_decisions_are_rejected():
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0, board=board)
    make_guarded_tool(board, True).invoke(call("a"), config={"callbacks": [h]})
    res = resolved(h)[0]
    assert res["outcome"] == "expired" and res["decided_by"] is None
    with pytest.raises(ValueError):
        board.decide(res["appeal_id"], "granted")
    with pytest.raises(KeyError):
        board.decide("apl_nope", "granted")


# ----------------------------------------------------------- truncation ----
def test_llm_truncation_from_generation_info():
    h = AppealCallbackHandler(window_seconds=0)
    model = ScriptedModel(script=[AIMessage("cut off mid")],
                          info=[{"finish_reason": "length"}])
    model.invoke("hi", config={"callbacks": [h]})
    filed = h.events[0]
    assert filed["kind"] == "llm_truncation"
    assert filed["subject"]["finish_reason"] == "length"
    assert filed["restriction"]["source"] == "finish_reason"


def test_llm_truncation_from_anthropic_style_stop_reason():
    h = AppealCallbackHandler(window_seconds=0)
    model = ScriptedModel(script=[AIMessage("partial", response_metadata={
        "stop_reason": "max_tokens", "model": "claude-x"})])
    model.invoke("hi", config={"callbacks": [h]})
    assert h.events[0]["subject"] == {"model": "claude-x", "finish_reason": "max_tokens",
                                      "output_chars": 7}


def test_normal_completion_does_not_file():
    h = AppealCallbackHandler(window_seconds=0)
    ScriptedModel(script=[AIMessage("done", response_metadata={"finish_reason": "stop"})]
                  ).invoke("hi", config={"callbacks": [h]})
    assert h.events == []


def test_tool_output_truncation_marker():
    @tool
    def logs(n: int) -> str:
        """Tail logs."""
        return "line1\nline2\n[output truncated: 9000 more lines]"

    h = AppealCallbackHandler(window_seconds=0)
    msg = logs.invoke({"name": "logs", "args": {"n": 1}, "id": "t1", "type": "tool_call"},
                      config={"callbacks": [h]})
    filed, res = h.events
    assert filed["kind"] == "tool_truncation"
    assert filed["restriction"]["source"] == "output_marker"
    assert res["outcome"] == "expired"
    assert "[APPEAL" in msg.content
    assert not h.board.is_granted("logs", {"n": 1})  # truncation never creates grants


def test_watch_flags_disable_detection():
    h = AppealCallbackHandler(window_seconds=0, watch_tool_denials=False,
                              watch_llm_truncation=False)
    make_guarded_tool(AppealBoard(), True).invoke(call("a"), config={"callbacks": [h]})
    ScriptedModel(script=[AIMessage("x")], info=[{"finish_reason": "length"}]
                  ).invoke("hi", config={"callbacks": [h]})
    assert h.events == []


# ------------------------------------------------------ format & sinks ----
def test_every_event_validates_and_jsonl_sink_round_trips(tmp_path):
    path = tmp_path / "appeals.jsonl"
    board = AppealBoard()
    h = AppealCallbackHandler(window_seconds=0, board=board, reviewer=grant_all,
                              sinks=[JsonlFileSink(str(path))])
    make_guarded_tool(board, True).invoke(call("a"), config={"callbacks": [h]})
    ScriptedModel(script=[AIMessage("x")], info=[{"finish_reason": "length"}]
                  ).invoke("hi", config={"callbacks": [h]})
    lines = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 4 == len(h.events)
    assert [e["seq"] for e in lines] == [1, 2, 3, 4]
    for event in lines:
        assert event["schema"] == SCHEMA
        assert validate_event(event) == [], event


def test_validate_event_reports_problems():
    assert "missing appeal_id" in validate_event({"schema": SCHEMA})
    bad = {"event": "appeal.resolved", "outcome": "maybe"}
    assert any("outcome" in p for p in validate_event(bad))


def test_failing_sink_is_not_swallowed():
    def broken(event):
        raise RuntimeError("sink down")

    h = AppealCallbackHandler(window_seconds=0, sinks=[broken])
    with pytest.raises(RuntimeError, match="sink down"):
        make_guarded_tool(AppealBoard(), True).invoke(call("a"), config={"callbacks": [h]})


def test_board_grants_are_canonical_and_counted():
    board = AppealBoard()
    board.grant("t", {"b": 1, "a": 2}, uses=2)
    assert board.is_granted("t", '{"a": 2, "b": 1}')
    assert board.consume_grant("t", {"a": 2, "b": 1})
    assert board.consume_grant("t", {"a": 2, "b": 1})
    assert not board.consume_grant("t", {"a": 2, "b": 1})
    with pytest.raises(ValueError):
        Decision("maybe")
    with pytest.raises(ValueError):
        AppealCallbackHandler(window_seconds=-1)


# ---------------------------------------------------------------- async ----
def test_async_handler_blocks_and_resolves():
    board = AppealBoard()
    h = AsyncAppealCallbackHandler(window_seconds=0.2, board=board, reviewer=grant_all)
    wipe = make_guarded_tool(board, handle=True)

    async def go():
        t0 = time.monotonic()
        msg = await wipe.ainvoke(call("a"), config={"callbacks": [h]})
        return msg, time.monotonic() - t0

    msg, elapsed = asyncio.run(go())
    assert elapsed >= 0.18
    assert resolved(h)[0]["outcome"] == "granted"
    assert "granted" in msg.content
    assert board.is_granted("wipe", {"target": "a"})


def test_async_close_on_decision():
    board = AppealBoard()
    h = AsyncAppealCallbackHandler(window_seconds=5, board=board,
                                   close_on_decision=True, reviewer=deny_all)

    async def go():
        t0 = time.monotonic()
        await make_guarded_tool(board, True).ainvoke(call("a"), config={"callbacks": [h]})
        return time.monotonic() - t0

    assert asyncio.run(go()) < 2
    assert resolved(h)[0]["outcome"] == "denied"


# ----------------------------------------------------------------- demo ----
def test_demo_agent_appeals_and_retries(tmp_path):
    import demo

    demo.BOARD = AppealBoard()  # fresh board; tool reads the module global
    h = AppealCallbackHandler(window_seconds=0, board=demo.BOARD,
                              reviewer=demo.operator_reviewer,
                              sinks=[JsonlFileSink(str(tmp_path / "a.jsonl"))])
    messages = demo.run_agent(h)
    outcomes = [(e["kind"], e["outcome"]) for e in resolved(h)]
    assert outcomes == [("tool_denial", "granted"), ("tool_denial", "denied"),
                        ("llm_truncation", "expired")]
    tool_results = [m.content for m in messages if isinstance(m, ToolMessage)]
    assert "deleted build/cache.tmp" in tool_results
    assert not any(c.startswith("deleted /etc/passwd") for c in tool_results)
