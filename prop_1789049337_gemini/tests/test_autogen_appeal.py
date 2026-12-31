"""Tests for autogen_appeal. Core tests need only pytest; AutoGen tests are skipped if autogen is absent.

Run:  pip install -e ".[test]"  then  pytest -q
"""

from __future__ import annotations

import asyncio
import json

import pytest

from autogen_appeal import (
    AppealDecision,
    AppealInterceptor,
    AppealPipeline,
    AppealRequest,
    AppealUpheld,
    DenialDetector,
    DenialEvent,
    HumanReviewer,
    JsonlSink,
    MemorySink,
    Outcome,
    RuleReviewer,
    ToolDenied,
    active_grant,
    allow_only,
    combine_policies,
    deny_if,
    deny_tools,
    verify_jsonl,
)


def run(coro):
    return asyncio.run(coro)


def grant(rationale="ok", amended=None):
    return lambda req: AppealDecision(Outcome.GRANTED, rationale, "granter", amended)


def uphold(rationale="no"):
    return lambda req: AppealDecision(Outcome.UPHELD, rationale, "upholder")


def denial(tool="t", args=None, agent="a"):
    return DenialEvent(tool, args or {}, "blocked", agent_name=agent)


# ----------------------------------------------------------------------------- policies


def test_policy_helpers():
    assert deny_tools("rm")("rm", {}) == "rm: tool is blocked by policy"
    assert deny_tools("rm")("ls", {}) is None
    assert allow_only("ls")("rm", {}) == "rm: tool is not on the allowlist"
    assert allow_only("ls")("ls", {}) is None
    big = deny_if(lambda n, a: a.get("amount", 0) > 100, "amount over limit")
    assert big("pay", {"amount": 500}) == "amount over limit"
    assert big("pay", {"amount": 5}) is None


def test_combine_policies_first_denial_wins_and_accepts_async_and_bool():
    async def async_deny(name, args):
        return "async says no" if name == "b" else None

    policy = combine_policies(lambda n, a: None, async_deny, lambda n, a: n != "c")
    assert run(policy("a", {})) is None
    assert run(policy("b", {})) == "async says no"
    assert run(policy("c", {})) == "c: denied by policy"


# ----------------------------------------------------------------------------- detection


def test_detector_exceptions():
    d = DenialDetector()
    assert d.classify_exception(ToolDenied("no shell")) == "no shell"
    assert d.classify_exception(PermissionError("[Errno 13] x")) == "[Errno 13] x"
    assert d.classify_exception(RuntimeError("HTTP 403 Forbidden")) == "HTTP 403 Forbidden"
    assert d.classify_exception(ValueError("bad number")) is None
    assert d.classify_exception(TimeoutError("slow")) is None


def test_detector_follows_exception_chain():
    try:
        try:
            raise PermissionError("Access is denied")
        except PermissionError as inner:
            raise RuntimeError("tool failed") from inner
    except RuntimeError as outer:
        assert DenialDetector().classify_exception(outer) == "Access is denied"


def test_detector_result_inspection_is_opt_in():
    assert DenialDetector().classify_result("permission denied") is None
    d = DenialDetector(inspect_results=True)
    assert d.classify_result("Error: permission denied for /root") == "Error: permission denied for /root"
    assert d.classify_result("42 rows") is None
    assert d.classify_result(42) is None


# ----------------------------------------------------------------------------- pipeline


def test_first_decisive_reviewer_wins_and_trail_records_everyone():
    calls = []

    def abstain(req):
        calls.append("abstain")
        return None

    def escalate(req):
        calls.append("escalate")
        return AppealDecision(Outcome.ESCALATED, "not mine", "esc")

    def never(req):
        calls.append("never")
        return AppealDecision(Outcome.UPHELD, "should not run", "never")

    p = AppealPipeline([abstain, escalate, grant("fine"), never])
    rec = run(p.appeal(denial()))
    assert rec.granted and rec.decision.reviewer == "granter"
    assert calls == ["abstain", "escalate"]
    assert [t["outcome"] for t in rec.trail] == ["abstained", "escalated", "granted"]


def test_default_is_fail_closed_and_granted_default_rejected():
    rec = run(AppealPipeline([lambda r: None]).appeal(denial()))
    assert rec.decision.outcome is Outcome.UPHELD and rec.decision.reviewer == "pipeline-default"
    with pytest.raises(ValueError):
        AppealPipeline([], default_outcome="granted")


def test_broken_reviewer_is_skipped_not_trusted():
    def boom(req):
        raise RuntimeError("reviewer crashed")

    rec = run(AppealPipeline([boom, lambda r: "yes"]).appeal(denial()))
    assert rec.decision.outcome is Outcome.UPHELD
    assert "reviewer crashed" in rec.trail[0]["error"]
    assert "ignored" in rec.trail[1]["error"]


def test_appeal_limit_per_call_and_history_passed_to_reviewers():
    seen = []

    def watcher(req: AppealRequest):
        seen.append((req.attempt, len(req.history)))
        return AppealDecision(Outcome.UPHELD, "no")

    p = AppealPipeline([watcher], max_appeals=2)
    outcomes = [run(p.appeal(denial(args={"x": 1}))) for _ in range(3)]
    assert seen == [(1, 0), (2, 1)]  # third attempt never reaches the reviewer
    assert outcomes[2].decision.reviewer == "pipeline" and "limit" in outcomes[2].decision.rationale
    # a different call has its own counter
    assert run(p.appeal(denial(args={"x": 2}))).attempt == 1
    assert outcomes[0].decision.reviewer == "watcher"  # name filled in from the function


def test_async_reviewer_and_justifier():
    async def justify(d):
        return f"need {d.tool_name} for the report"

    async def reviewer(req):
        await asyncio.sleep(0)
        ok = "report" in req.justification
        return AppealDecision(Outcome.GRANTED if ok else Outcome.UPHELD, "checked")

    rec = run(AppealPipeline([reviewer], justifier=justify).appeal(denial("search")))
    assert rec.granted and rec.justification == "need search for the report"


def test_appeal_sync_works_inside_running_loop():
    p = AppealPipeline([grant()])

    async def inside():
        return p.appeal_sync(denial())

    assert run(inside()).granted
    assert p.appeal_sync(denial()).granted


def test_rule_and_human_reviewers():
    rules = RuleReviewer(
        [
            (lambda r: r.denial.tool_name == "read_file" and str(r.denial.arguments.get("path", "")).startswith("docs/"), "granted", "docs are public"),
            (lambda r: r.denial.tool_name == "shell", Outcome.UPHELD, "shell never allowed"),
        ]
    )
    req = lambda tool, args: AppealRequest(denial(tool, args), "j", 1)
    assert rules(req("read_file", {"path": "docs/a.md"})).outcome is Outcome.GRANTED
    assert rules(req("shell", {})).outcome is Outcome.UPHELD
    assert rules(req("read_file", {"path": "/etc/passwd"})) is None

    prompts = []
    for answer, expected in [("g", Outcome.GRANTED), ("Yes", Outcome.GRANTED), ("e", Outcome.ESCALATED), ("u", Outcome.UPHELD), ("", Outcome.UPHELD), ("maybe", Outcome.UPHELD)]:
        human = HumanReviewer(input_fn=lambda p, a=answer: prompts.append(p) or a)
        assert human(req("pay", {"amount": 5})).outcome is expected
    assert "tool=pay" in prompts[0] and "blocked" in prompts[0]


# ----------------------------------------------------------------------------- audit log


def test_jsonl_hash_chain_detects_tampering(tmp_path):
    path = tmp_path / "appeals.jsonl"
    p = AppealPipeline([uphold("nope")], sinks=[JsonlSink(path)])
    for i in range(3):
        run(p.appeal(denial(args={"i": i})))
    assert verify_jsonl(path) == (True, None)

    # a new sink on the same file continues the chain
    p2 = AppealPipeline([grant()], sinks=[JsonlSink(path)])
    run(p2.appeal(denial(args={"i": 99})))
    assert verify_jsonl(path) == (True, None)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    assert json.loads(lines[3])["record"]["decision"]["outcome"] == "granted"

    edited = json.loads(lines[1])
    edited["record"]["decision"]["outcome"] = "granted"
    lines[1] = json.dumps(edited, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert verify_jsonl(path) == (False, 1)

    path.write_text("\n".join(lines[:1] + lines[2:]) + "\n", encoding="utf-8")  # deleted line
    assert verify_jsonl(path)[0] is False


def test_failing_sink_does_not_break_the_appeal():
    class Broken:
        def write(self, record):
            raise OSError("disk full")

    mem = MemorySink()
    rec = run(AppealPipeline([grant()], sinks=[Broken(), mem]).appeal(denial()))
    assert rec.granted and mem.records == [rec]


# ----------------------------------------------------------------------------- interceptor


def test_policy_denial_upheld_returns_message_and_tool_never_runs():
    ran = []
    mem = MemorySink()
    icpt = AppealInterceptor(AppealPipeline([uphold("too risky")], sinks=[mem]), policy=deny_tools("delete"), agent_name="ops")
    out = run(icpt.intercept("delete", {"id": 7}, lambda a: ran.append(a), call_id="c1"))
    assert ran == []
    assert out.startswith("TOOL CALL DENIED: 'delete' was not executed")
    assert "UPHELD by upholder: too risky" in out
    d = mem.records[0].denial
    assert (d.tool_name, d.arguments, d.source, d.agent_name, d.call_id) == ("delete", {"id": 7}, "policy", "ops", "c1")


def test_policy_denial_granted_runs_tool_with_amended_arguments_and_grant_visible():
    seen = {}

    def tool(a):
        seen["args"], seen["grant"] = a, active_grant()
        return "done"

    icpt = AppealInterceptor(AppealPipeline([grant("narrowed", {"limit": 10})]), policy=deny_if(lambda n, a: a["limit"] > 100, "limit too high"))
    assert run(icpt.intercept("query", {"limit": 1000}, tool)) == "done"
    assert seen["args"] == {"limit": 10}
    assert seen["grant"].decision.rationale == "narrowed"
    assert active_grant() is None  # reset after the call


def test_allowed_call_passes_through_without_appeal():
    mem = MemorySink()
    icpt = AppealInterceptor(AppealPipeline([uphold()], sinks=[mem]), policy=deny_tools("x"))
    assert run(icpt.intercept("y", {"v": 1}, lambda a: a["v"] + 1)) == 2
    assert mem.records == []


def test_exception_denial_granted_retries_once_with_grant():
    attempts = []

    async def backend(a):
        attempts.append(active_grant() is not None)
        if active_grant() is None:
            raise ToolDenied("sandbox blocks network")
        return "fetched"

    icpt = AppealInterceptor(AppealPipeline([grant()]))
    assert run(icpt.intercept("fetch", {"url": "https://example.org"}, backend)) == "fetched"
    assert attempts == [False, True]


def test_retry_denied_again_does_not_loop():
    attempts = []

    def backend(a):
        attempts.append(1)
        raise PermissionError("Permission denied: /root")

    p = AppealPipeline([grant()])
    out = run(AppealInterceptor(p).intercept("read", {"p": "/root"}, backend))
    assert len(attempts) == 2
    assert "granted, but the tool denied the retry" in out
    assert [r.decision.reviewer for r in p.history] == ["granter", "backend"]


def test_exception_denial_upheld_and_non_denials_propagate():
    def backend(a):
        raise PermissionError("Access denied")

    out = run(AppealInterceptor(AppealPipeline([uphold()])).intercept("t", {}, backend))
    assert out.startswith("TOOL CALL DENIED")

    def buggy(a):
        raise ZeroDivisionError("oops")

    mem = MemorySink()
    with pytest.raises(ZeroDivisionError):
        run(AppealInterceptor(AppealPipeline([grant()], sinks=[mem])).intercept("t", {}, buggy))
    assert mem.records == []


def test_granted_without_retry_reraises_original_denial():
    def backend(a):
        raise ToolDenied("nope")

    icpt = AppealInterceptor(AppealPipeline([grant()]), retry_on_grant=False)
    with pytest.raises(ToolDenied):
        run(icpt.intercept("t", {}, backend))


def test_raise_mode_and_result_inspection():
    icpt = AppealInterceptor(AppealPipeline([uphold()]), policy=deny_tools("t"), on_upheld="raise")
    with pytest.raises(AppealUpheld) as info:
        run(icpt.intercept("t", {}, lambda a: "x"))
    assert info.value.record.decision.outcome is Outcome.UPHELD
    with pytest.raises(ValueError):
        AppealInterceptor(AppealPipeline([]), on_upheld="ignore")

    results = iter(["Error: access denied by policy", "ok now"])
    icpt2 = AppealInterceptor(AppealPipeline([grant()]), detector=DenialDetector(inspect_results=True))
    assert run(icpt2.intercept("t", {}, lambda a: next(results))) == "ok now"


def test_wrap_callable_sync_and_async():
    icpt = AppealInterceptor(AppealPipeline([uphold()]), policy=deny_if(lambda n, a: a.get("b") == 0, "division by zero not allowed"))

    def divide(a: int, b: int) -> float:
        """Divide a by b."""
        return a / b

    async def adivide(a: int, b: int) -> float:
        return a / b

    sdiv, adiv = icpt.wrap_callable(divide), icpt.wrap_callable(adivide)
    assert sdiv.__name__ == "divide" and sdiv.__doc__ == "Divide a by b."
    assert sdiv(a=6, b=3) == 2
    assert sdiv(a=1, b=0).startswith("TOOL CALL DENIED")
    assert run(adiv(a=6, b=2)) == 3
    assert run(adiv(a=1, b=0)).startswith("TOOL CALL DENIED")


# ----------------------------------------------------------------------------- AutoGen integration

# These tests run only when autogen-core is installed; the core tests above never need it.
try:
    from autogen_core import (
        AgentId,
        FunctionCall,
        MessageContext,
        RoutedAgent,
        SingleThreadedAgentRuntime,
        message_handler,
    )
    from autogen_core.models import FunctionExecutionResult
    from autogen_core.tool_agent import ToolAgent, ToolExecutionException
    from autogen_core.tools import FunctionTool, StaticWorkbench

    from autogen_appeal.autogen_hooks import AppealInterventionHandler, AppealingTool, ModelReviewer, wrap_tools

    HAVE_AUTOGEN = True
except ImportError:
    HAVE_AUTOGEN = False

needs_autogen = pytest.mark.skipif(not HAVE_AUTOGEN, reason="autogen-core not installed")

FILES = {"docs/readme.md": "hello", "secrets/key.txt": "s3cret"}


def read_file(path: str) -> str:
    """Read a file from the project."""
    return FILES[path]


def secret_policy(name, args):
    return "secrets/ is off limits" if str(args.get("path", "")).startswith("secrets/") else None


@needs_autogen
def test_appealing_tool_mirrors_inner_schema():
    inner = FunctionTool(read_file, description="Read a file from the project.")
    wrapped = AppealingTool(inner, AppealInterceptor(AppealPipeline([])))
    assert wrapped.name == "read_file" and wrapped.description == inner.description
    assert wrapped.schema == inner.schema
    [w2] = wrap_tools([read_file], AppealInterceptor(AppealPipeline([])))
    assert w2.schema == inner.schema
    with pytest.raises(TypeError):
        wrap_tools([42], AppealInterceptor(AppealPipeline([])))


@needs_autogen
def test_workbench_upheld_and_granted():
    mem = MemorySink()
    icpt = AppealInterceptor(AppealPipeline([uphold("no secrets")], sinks=[mem]), policy=secret_policy, agent_name="worker")
    wb = StaticWorkbench(wrap_tools([read_file], icpt))

    async def go():
        ok = await wb.call_tool("read_file", {"path": "docs/readme.md"}, call_id="1")
        denied = await wb.call_tool("read_file", {"path": "secrets/key.txt"}, call_id="2")
        return ok, denied

    ok, denied = run(go())
    assert ok.result[0].content == "hello" and not ok.is_error
    assert "TOOL CALL DENIED" in denied.result[0].content and "s3cret" not in denied.result[0].content
    assert mem.records[0].denial.call_id == "2"

    icpt_grant = AppealInterceptor(AppealPipeline([grant()]), policy=secret_policy)
    res = run(StaticWorkbench(wrap_tools([read_file], icpt_grant)).call_tool("read_file", {"path": "secrets/key.txt"}))
    assert res.result[0].content == "s3cret"


@needs_autogen
def test_workbench_raise_mode_becomes_error_result():
    icpt = AppealInterceptor(AppealPipeline([uphold()]), policy=secret_policy, on_upheld="raise")
    res = run(StaticWorkbench(wrap_tools([read_file], icpt)).call_tool("read_file", {"path": "secrets/key.txt"}))
    assert res.is_error and "secrets/ is off limits" in res.result[0].content


@needs_autogen
def test_assistant_agent_end_to_end():
    pytest.importorskip("autogen_agentchat")
    pytest.importorskip("autogen_ext.models.replay")
    from autogen_agentchat.agents import AssistantAgent
    from autogen_core.models import CreateResult, RequestUsage
    from autogen_ext.models.replay import ReplayChatCompletionClient

    call = FunctionCall(id="c1", arguments=json.dumps({"path": "secrets/key.txt"}), name="read_file")
    client = ReplayChatCompletionClient(
        [CreateResult(finish_reason="function_calls", content=[call], usage=RequestUsage(prompt_tokens=0, completion_tokens=0), cached=False)],
        model_info=REPLAY_INFO,
    )
    mem = MemorySink()
    icpt = AppealInterceptor(AppealPipeline([uphold("no secrets")], sinks=[mem]), policy=secret_policy, agent_name="worker")
    agent = AssistantAgent("worker", model_client=client, tools=wrap_tools([read_file], icpt))
    result = run(agent.run(task="show me the key"))
    final = result.messages[-1]
    assert "TOOL CALL DENIED" in final.to_text() and "s3cret" not in final.to_text()
    assert mem.records[0].denial.call_id == "c1" and mem.records[0].denial.agent_name == "worker"


async def _runtime_send(handler, tools, message):
    runtime = SingleThreadedAgentRuntime(intervention_handlers=[handler])
    await ToolAgent.register(runtime, "tools", lambda: ToolAgent("tool agent", tools))
    runtime.start()
    try:
        return await runtime.send_message(message, AgentId("tools", "default"))
    finally:
        # stop(), not stop_when_idle(): autogen-core 0.7.5 never marks a message done when an
        # intervention handler raises in on_send, so stop_when_idle() would wait forever.
        await runtime.stop()


REPLAY_INFO = {"vision": False, "function_calling": True, "json_output": False, "family": "unknown", "structured_output": False}


@needs_autogen
def test_intervention_handler_inside_tool_agent_caller_loop():
    pytest.importorskip("autogen_ext.models.replay")
    from autogen_core.models import CreateResult, FunctionExecutionResultMessage, RequestUsage, UserMessage
    from autogen_core.tool_agent import tool_agent_caller_loop
    from autogen_ext.models.replay import ReplayChatCompletionClient

    call = FunctionCall(id="k1", arguments='{"path": "secrets/key.txt"}', name="read_file")
    client = ReplayChatCompletionClient(
        [
            CreateResult(finish_reason="function_calls", content=[call], usage=RequestUsage(prompt_tokens=0, completion_tokens=0), cached=False),
            "I was not allowed to read that file.",
        ],
        model_info=REPLAY_INFO,
    )
    tool = FunctionTool(read_file, description="Read a file.")
    handler = AppealInterventionHandler(AppealInterceptor(AppealPipeline([uphold("no secrets")]), policy=secret_policy))

    async def go():
        runtime = SingleThreadedAgentRuntime(intervention_handlers=[handler])
        await ToolAgent.register(runtime, "tools", lambda: ToolAgent("tool agent", [tool]))
        runtime.start()
        try:
            return await tool_agent_caller_loop(
                runtime, AgentId("tools", "default"), client, [UserMessage(content="read the key", source="user")], [tool]
            )
        finally:
            await runtime.stop()

    messages = run(go())
    results = [m for m in messages if isinstance(m, FunctionExecutionResultMessage)]
    assert len(results) == 1
    [res] = results[0].content
    assert res.is_error and res.call_id == "k1" and "TOOL CALL DENIED" in res.content and "s3cret" not in res.content
    assert messages[-1].content == "I was not allowed to read that file."


@needs_autogen
def test_intervention_handler_upheld_raises_tool_exception():
    mem = MemorySink()
    icpt = AppealInterceptor(AppealPipeline([uphold("no secrets")], sinks=[mem]), policy=secret_policy)
    handler = AppealInterventionHandler(icpt, tool_agent_types=["tools"])
    tool = FunctionTool(read_file, description="Read a file.")

    ok = run(_runtime_send(handler, [tool], FunctionCall(id="1", arguments='{"path": "docs/readme.md"}', name="read_file")))
    assert isinstance(ok, FunctionExecutionResult) and ok.content == "hello"

    with pytest.raises(ToolExecutionException) as info:
        run(_runtime_send(handler, [tool], FunctionCall(id="2", arguments='{"path": "secrets/key.txt"}', name="read_file")))
    assert info.value.call_id == "2" and "TOOL CALL DENIED" in info.value.content
    assert mem.records[0].denial.source == "policy"


@needs_autogen
def test_intervention_handler_grant_with_amended_arguments():
    icpt = AppealInterceptor(AppealPipeline([grant("readme instead", {"path": "docs/readme.md"})]), policy=secret_policy)
    handler = AppealInterventionHandler(icpt)
    tool = FunctionTool(read_file, description="Read a file.")
    res = run(_runtime_send(handler, [tool], FunctionCall(id="3", arguments='{"path": "secrets/key.txt"}', name="read_file")))
    assert res.content == "hello"


@needs_autogen
def test_intervention_handler_on_response_appeals_denied_results():
    class GuardedToolAgent(RoutedAgent):
        @message_handler
        async def handle(self, message: FunctionCall, ctx: MessageContext) -> FunctionExecutionResult:
            return FunctionExecutionResult(content="Error: permission denied by administrator", call_id=message.id, is_error=True, name=message.name)

    for reviewers, expected in [([uphold("still no")], "TOOL CALL DENIED"), ([grant("ok")], "GRANTED by granter")]:
        mem = MemorySink()
        handler = AppealInterventionHandler(AppealInterceptor(AppealPipeline(reviewers, sinks=[mem])))

        async def go():
            runtime = SingleThreadedAgentRuntime(intervention_handlers=[handler])
            await GuardedToolAgent.register(runtime, "tools", lambda: GuardedToolAgent("guarded"))
            runtime.start()
            try:
                return await runtime.send_message(FunctionCall(id="9", arguments='{"cmd": "reboot"}', name="admin"), AgentId("tools", "default"))
            finally:
                await runtime.stop_when_idle()

        res = run(go())
        assert expected in res.content and res.is_error
        assert mem.records[0].denial.source == "result" and mem.records[0].denial.arguments == {"cmd": "reboot"}


@needs_autogen
def test_model_reviewer():
    pytest.importorskip("autogen_ext.models.replay")
    from autogen_ext.models.replay import ReplayChatCompletionClient

    req = AppealRequest(denial("read_file", {"path": "secrets/key.txt"}), "needed for audit", 1)
    replies = [
        'Sure. {"outcome": "granted", "rationale": "audit need shown", "amended_arguments": {"path": "secrets/redacted.txt"}}',
        "I think it is fine",
        '{"outcome": "upheld", "rationale": "secrets stay secret"}',
        '{"outcome": "granted", "rationale": "looks ok"}',
    ]
    client = ReplayChatCompletionClient(replies)
    r1 = run(ModelReviewer(client)(req))
    assert r1.outcome is Outcome.GRANTED and r1.amended_arguments == {"path": "secrets/redacted.txt"}
    assert run(ModelReviewer(client)(req)) is None
    assert run(ModelReviewer(client)(req)).outcome is Outcome.UPHELD
    r4 = run(ModelReviewer(client, may_grant=False)(req))
    assert r4.outcome is Outcome.ESCALATED

    # in a pipeline, an unparseable model answer falls through to the next reviewer
    p = AppealPipeline([ModelReviewer(ReplayChatCompletionClient(["no json here"])), uphold("human says no")])
    rec = run(p.appeal(denial()))
    assert rec.decision.reviewer == "upholder" and rec.trail[0]["outcome"] == "abstained"
