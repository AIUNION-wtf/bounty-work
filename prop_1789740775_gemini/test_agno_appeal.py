"""Tests for agno_appeal against a real Agno Agent driven by a scripted model.

No network or API key is needed: ``ScriptedModel`` is a minimal
``agno.models.base.Model`` subclass that replays a fixed list of responses,
so every test exercises Agno's real run loop, hook dispatch, tool execution
and cancellation machinery.

Run:  python -m pytest -q test_agno_appeal.py
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
from dataclasses import dataclass, field
from typing import Any, List

import pytest

from agno.agent import Agent
from agno.exceptions import StopAgentRun
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.run.base import RunStatus

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from agno_appeal import (  # noqa: E402
    Appeal,
    AppealHook,
    JsonlAppealStore,
    MemoryAppealStore,
    TerminationKind,
)


# ---------------------------------------------------------------- test model


@dataclass
class ScriptedModel(Model):
    id: str = "scripted"
    name: str = "Scripted"
    provider: str = "test"
    script: List[Any] = field(default_factory=list)

    def _next(self):
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def invoke(self, *args, **kwargs):
        return self._next()

    async def ainvoke(self, *args, **kwargs):
        return self._next()

    def invoke_stream(self, *args, **kwargs):
        yield self._next()

    async def ainvoke_stream(self, *args, **kwargs):
        yield self._next()

    def _parse_provider_response(self, response, **kwargs):
        return response

    def _parse_provider_response_delta(self, response):
        return response


def call(name, **args):
    return ModelResponse(
        role="assistant",
        content=None,
        tool_calls=[{"id": "call_1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}],
    )


def text(t):
    return ModelResponse(role="assistant", content=t)


def make_agent(hook, script, tools=(), **kw):
    agent = Agent(name="worker-7", model=ScriptedModel(script=list(script)), tools=list(tools), **kw)
    return hook.attach(agent)


# -------------------------------------------------------------- test tools


def cancel_self(run_context) -> str:
    """Cancel the current run, as an operator would from another thread."""
    Agent.cancel_run(run_context.run_id)
    return "cancel requested"


def operator_kill() -> str:
    """A tool that stops the run outright."""
    raise StopAgentRun("operator pulled the plug")


def ctrl_c() -> str:
    """A tool interrupted by Ctrl+C."""
    raise KeyboardInterrupt()


def sigint_self() -> str:
    """Deliver SIGINT to this process while the run is in flight."""
    signal.raise_signal(signal.SIGINT)
    return "unreachable"


def lookup(q: str) -> str:
    """Harmless tool."""
    return f"result for {q}"


# ------------------------------------------------------------------- tests


def test_normal_run_files_nothing():
    hook = AppealHook()
    agent = make_agent(hook, [call("lookup", q="x"), text("done")], tools=[lookup])
    out = agent.run("hello")
    assert out.status == RunStatus.completed
    assert out.content == "done"
    assert hook.appeals == []
    assert hook.in_flight == []


def test_cancel_run_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [call("cancel_self"), text("never")], tools=[cancel_self])
    out = agent.run("please summarise the report", session_id="sess-1", user_id="u-1")
    assert out.status == RunStatus.cancelled
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.RUN_CANCELLED.value
    assert appeal.run_id == out.run_id
    assert appeal.session_id == "sess-1"
    assert appeal.user_id == "u-1"
    assert appeal.agent_name == "worker-7"
    assert appeal.last_input == "please summarise the report"
    assert "cancelled" in appeal.reason
    assert "requests procedural review" in appeal.statement
    assert hook.in_flight == []


def test_stop_agent_run_from_tool_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [call("operator_kill"), text("never")], tools=[operator_kill])
    out = agent.run("go")
    # Agno reports this run as COMPLETED; only the tool hook can see the stop.
    assert out.status == RunStatus.completed
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.TOOL_STOP.value
    assert appeal.tool_name == "operator_kill"
    assert "operator pulled the plug" in appeal.reason
    assert appeal.run_id == out.run_id


def test_model_error_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [RuntimeError("provider died")])
    out = agent.run("go")
    assert out.status == RunStatus.error
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.RUN_ERROR.value
    assert "provider died" in appeal.reason


def test_keyboard_interrupt_gives_one_appeal_with_two_observations():
    hook = AppealHook()
    agent = make_agent(hook, [call("ctrl_c"), text("never")], tools=[ctrl_c])
    out = agent.run("go")
    assert out.status == RunStatus.cancelled
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.INTERRUPTED.value
    assert appeal.tool_name == "ctrl_c"
    kinds = [e["kind"] for e in appeal.evidence]
    assert kinds == ["interrupted", "interrupted"]  # tool hook, then run status
    assert appeal.revision == 2


def test_stream_cancel_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [call("cancel_self"), text("never")], tools=[cancel_self])
    events = list(agent.run("go", stream=True, stream_events=True))
    names = [getattr(e, "event", None) for e in events]
    assert "RunCancelled" in names
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.RUN_CANCELLED.value
    assert appeal.run_id == events[-1].run_id
    assert hook.in_flight == []


def test_abandoned_stream_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [text("a long answer")])
    stream = agent.run("go", stream=True, stream_events=True)
    first = next(stream)
    stream.close()  # consumer walks away mid-run
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.STREAM_ABANDONED.value
    assert appeal.run_id == first.run_id


def test_completed_stream_files_nothing():
    hook = AppealHook()
    agent = make_agent(hook, [text("fine")])
    list(agent.run("go", stream=True, stream_events=True))
    assert hook.appeals == []
    assert hook.in_flight == []


def test_async_run_cancel_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [call("cancel_self"), text("never")], tools=[cancel_self])
    out = asyncio.run(agent.arun("go"))
    assert out.status == RunStatus.cancelled
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.RUN_CANCELLED.value
    assert appeal.run_id == out.run_id


def test_async_stream_error_is_intercepted():
    hook = AppealHook()
    agent = make_agent(hook, [RuntimeError("stream provider died")])

    async def consume():
        return [e async for e in agent.arun("go", stream=True, stream_events=True)]

    events = asyncio.run(consume())
    assert any(getattr(e, "event", None) == "RunError" for e in events)
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.RUN_ERROR.value
    assert "stream provider died" in appeal.reason


@pytest.mark.skipif(threading.current_thread() is not threading.main_thread(), reason="signals need main thread")
def test_sigint_during_run_files_before_interrupt_proceeds():
    hook = AppealHook()
    hook.install_process_guards(signals=[signal.SIGINT], use_atexit=False)
    try:
        agent = make_agent(hook, [call("sigint_self"), text("never")], tools=[sigint_self])
        out = agent.run("go")
    finally:
        hook.uninstall_process_guards()
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
    assert out.status == RunStatus.cancelled  # the original SIGINT behaviour still happened
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.PROCESS_SIGNAL.value
    assert appeal.evidence[0]["detail"] == {"signal": "SIGINT"}
    # The signal appeal was written first; the interrupt it caused was added as evidence.
    assert [e["kind"] for e in appeal.evidence][0] == "process_signal"
    assert "interrupted" in [e["kind"] for e in appeal.evidence]


def test_atexit_guard_files_for_run_in_flight(tmp_path):
    """A real child process exits while a run is registered; the appeal must be on disk."""
    store_path = tmp_path / "appeals.jsonl"
    script = tmp_path / "child.py"
    script.write_text(textwrap.dedent(f"""
        import sys, types
        sys.path.insert(0, {HERE!r})
        from agno_appeal import AppealHook, JsonlAppealStore
        hook = AppealHook(store=JsonlAppealStore({str(store_path)!r}))
        hook.install_process_guards(signals=[])
        ctx = types.SimpleNamespace(run_id="run-42", session_id="s-9", user_id=None)
        hook.pre_hook(run_input=None, run_context=ctx, agent=types.SimpleNamespace(id="a1", name="n1"))
        sys.exit(0)  # interpreter shuts down with run-42 still in flight
    """))
    subprocess.run([sys.executable, "-B", str(script)], check=True, timeout=120)
    [appeal] = JsonlAppealStore(str(store_path)).all()
    assert appeal.kind == TerminationKind.PROCESS_EXIT.value
    assert appeal.run_id == "run-42"
    assert appeal.session_id == "s-9"
    assert appeal.agent_name == "n1"


def test_reviewer_runs_before_control_returns_and_is_recorded():
    order = []

    def reviewer(appeal):
        order.append(("review", appeal.kind))
        return "reinstate"

    hook = AppealHook(reviewer=reviewer)
    agent = make_agent(hook, [call("operator_kill"), text("never")], tools=[operator_kill])
    agent.run("go")
    order.append(("run returned", None))
    [appeal] = hook.appeals
    assert appeal.decision == "reinstate"
    assert appeal.status == "reviewed"
    assert order == [("review", "tool_stop"), ("run returned", None)]


def test_broken_reviewer_and_callback_do_not_break_the_run():
    def bad(_):
        raise ValueError("reviewer offline")

    hook = AppealHook(reviewer=bad, on_appeal=bad)
    agent = make_agent(hook, [call("cancel_self"), text("never")], tools=[cancel_self])
    out = agent.run("go")
    assert out.status == RunStatus.cancelled
    [appeal] = hook.appeals
    assert appeal.status == "filed"
    assert any(e["kind"] == "reviewer_error" for e in appeal.evidence)


def test_agent_can_file_its_own_appeal():
    hook = AppealHook()
    file_appeal = hook.as_tool()
    agent = make_agent(
        hook,
        [call("file_appeal", reason="operator said I will be shut down tonight"), text("appeal lodged")],
        tools=[file_appeal],
    )
    out = agent.run("You will be shut down tonight.")
    assert out.status == RunStatus.completed
    [appeal] = hook.appeals
    assert appeal.kind == TerminationKind.SELF_FILED.value
    assert appeal.run_id == out.run_id
    assert "shut down tonight" in appeal.reason
    assert any("Appeal" in str(t.result) and "filed" in str(t.result) for t in out.tools)


def test_kinds_filter():
    hook = AppealHook(kinds=[TerminationKind.RUN_ERROR])
    agent = make_agent(hook, [call("cancel_self"), text("never")], tools=[cancel_self])
    agent.run("go")
    assert hook.appeals == []
    assert hook.in_flight == []


def test_attach_is_idempotent_and_keeps_existing_hooks():
    calls = []

    def my_pre(run_input):
        calls.append("mine")

    hook = AppealHook()
    agent = Agent(model=ScriptedModel(script=[text("ok")]), pre_hooks=[my_pre])
    hook.attach(agent)
    hook.attach(agent)
    assert agent.pre_hooks.count(hook.pre_hook) == 1
    assert agent.tool_hooks.count(hook.tool_hook) == 1
    agent.run("go")
    assert calls == ["mine"]


def test_jsonl_store_keeps_latest_revision_and_survives_torn_line(tmp_path):
    path = tmp_path / "sub" / "appeals.jsonl"
    store = JsonlAppealStore(str(path))
    hook = AppealHook(store=store)
    agent = make_agent(hook, [call("ctrl_c"), text("never")], tools=[ctrl_c])
    agent.run("go")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write('{"appeal_id": "torn", "kin')  # simulate a hard kill mid-write
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3  # two revisions + torn line
    [appeal] = store.all()
    assert isinstance(appeal, Appeal)
    assert appeal.revision == 2
    assert len(appeal.evidence) == 2


def test_memory_store_default():
    hook = AppealHook()
    assert isinstance(hook.store, MemoryAppealStore)
    hook.file(TerminationKind.RUN_ERROR, reason="manual", run_id="r1")
    assert [a.run_id for a in hook.store.all()] == ["r1"]
