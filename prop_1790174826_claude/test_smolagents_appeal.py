"""Tests for smolagents_appeal. Run: python -m pytest -q"""

from __future__ import annotations

import itertools
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from smolagents import CodeAgent, ToolCallingAgent, tool  # noqa: E402
from smolagents.models import (  # noqa: E402
    ChatMessage,
    ChatMessageToolCall,
    ChatMessageToolCallFunction,
    MessageRole,
    Model,
)

import example_agent  # noqa: E402
from smolagents_appeal import (  # noqa: E402
    DENIAL_MARKER,
    SCHEMA,
    AppealHook,
    AppealLog,
    AppealTool,
    Decision,
    GuardedTool,
    Policy,
    ToolCallDenied,
    allow_only,
    deny_argument_matching,
    deny_tools,
    main,
    read_log,
    verify_log,
)


# ---------------------------------------------------------------- fixtures


@tool
def echo(text: str) -> str:
    """Echo text back.

    Args:
        text: Text to echo.
    """
    return f"echo:{text}"


@tool
def login(username: str, password: str) -> str:
    """Log in.

    Args:
        username: User name.
        password: Password.
    """
    return "ok"


@tool
def guarded_by_tool(path: str) -> str:
    """A tool that enforces its own permission check.

    Args:
        path: Path to open.
    """
    raise PermissionError(f"no access to {path}")


def fixed_hook(**kwargs) -> AppealHook:
    counter = itertools.count(1)
    kwargs.setdefault("clock", lambda: "2027-01-01T00:00:00.000Z")
    kwargs.setdefault("id_factory", lambda: f"apl_{next(counter):012x}")
    return AppealHook(**kwargs)


class ListModel(Model):
    """Returns pre-built messages in order."""

    def __init__(self, messages):
        super().__init__(model_id="list-model")
        self.messages = list(messages)
        self.seen = []

    def generate(self, messages, **kwargs):
        self.seen.append(messages)
        return self.messages.pop(0)


def calls(*pairs) -> ChatMessage:
    return ChatMessage(role=MessageRole.ASSISTANT, content="", tool_calls=[
        ChatMessageToolCall(id=f"c{i}", type="function", function=ChatMessageToolCallFunction(name=n, arguments=a))
        for i, (n, a) in enumerate(pairs)])


def code(src: str) -> ChatMessage:
    return ChatMessage(role=MessageRole.ASSISTANT, content=f"Thought: go\n<code>\n{src}\n</code>")


# ---------------------------------------------------------------- policy


def test_deny_tools_and_default_allow():
    policy = Policy([deny_tools("rm", reason="no rm", rule_id="r1")])
    assert policy("rm", {}) == Decision(False, "no rm", "r1")
    assert policy("ls", {}).allowed


def test_allow_only_and_default_deny():
    assert not Policy([allow_only("ls")])("rm", {}).allowed
    assert Policy([allow_only("ls")])("ls", {}).allowed
    d = Policy([], default_allow=False)("ls", {})
    assert not d.allowed and d.rule_id == "policy.default-deny"


def test_deny_argument_matching():
    rule = deny_argument_matching("read", "path", r"^/etc/", reason="sys", rule_id="r2")
    policy = Policy([rule])
    assert not policy("read", {"path": "/etc/passwd"}).allowed
    assert policy("read", {"path": "/home/x"}).allowed
    assert policy("read", {}).allowed
    assert policy("other", {"path": "/etc/passwd"}).allowed


def test_custom_policy_callables():
    hook = fixed_hook(policy=lambda name, args: name != "bad")
    assert hook.check("ok", {}).allowed
    d = hook.check("bad", {})
    assert not d.allowed and d.rule_id == "policy.custom"
    assert fixed_hook(policy=lambda n, a: None).check("x", {}).allowed
    seen = {}
    fixed_hook(policy=lambda n, a, ctx: seen.update(ctx=ctx)).check("x", {})
    assert seen["ctx"] == {}  # not attached to an agent yet


def test_broken_policy_fails_closed_or_open():
    def broken(name, args):
        raise RuntimeError("boom")

    d = fixed_hook(policy=broken).check("x", {})
    assert not d.allowed and d.rule_id == "policy.error" and "boom" in d.reason
    assert fixed_hook(policy=broken, fail_closed=False).check("x", {}).allowed
    bad_type = fixed_hook(policy=lambda n, a: "yes").check("x", {})
    assert not bad_type.allowed and bad_type.rule_id == "policy.error"


# ---------------------------------------------------------------- guarded tool


def test_guarded_tool_mirrors_inner_and_passes_allowed_calls():
    hook = fixed_hook(policy=Policy([deny_tools("other", reason="x", rule_id="x")]))
    g = GuardedTool(echo, hook)
    assert (g.name, g.description, g.inputs, g.output_type) == (echo.name, echo.description, echo.inputs,
                                                                 echo.output_type)
    assert g(text="hi") == "echo:hi"
    assert g("positional") == "echo:positional"
    assert hook.records == []


def test_denied_call_raises_and_records():
    hook = fixed_hook(policy=Policy([deny_tools("echo", reason="Echo is off.", rule_id="no-echo")]))
    g = GuardedTool(echo, hook)
    with pytest.raises(ToolCallDenied) as exc:
        g("positional text")
    assert exc.value.appeal_id == "apl_000000000001"
    assert exc.value.rule_id == "no-echo"
    assert isinstance(exc.value, PermissionError)
    msg = str(exc.value)
    assert DENIAL_MARKER + "apl_000000000001]" in msg and "file_appeal(" in msg and "Echo is off." in msg
    [rec] = hook.records
    assert rec["schema"] == SCHEMA and rec["record_type"] == "denial"
    assert rec["action"] == {"kind": "tool_call", "tool": "echo", "arguments": {"text": "positional text"}}
    assert rec["decision"] == {"outcome": "denied", "source": "policy", "rule_id": "no-echo",
                               "reason": "Echo is off."}
    assert rec["appeal"]["status"] == "open"
    assert rec["created_at"] == "2027-01-01T00:00:00.000Z"


def test_tool_permission_error_is_recorded_as_tool_denial():
    hook = fixed_hook()
    g = GuardedTool(guarded_by_tool, hook)
    with pytest.raises(ToolCallDenied) as exc:
        g(path="/secret")
    assert isinstance(exc.value.__cause__, PermissionError)
    rec = hook.records[0]
    assert rec["decision"]["source"] == "tool"
    assert rec["decision"]["rule_id"] == "tool.guarded_by_tool.permission"
    assert rec["decision"]["reason"] == "no access to /secret"


def test_tool_permission_error_passthrough_when_disabled():
    hook = fixed_hook(capture_tool_permission_errors=False)
    with pytest.raises(PermissionError) as exc:
        GuardedTool(guarded_by_tool, hook)(path="/s")
    assert not isinstance(exc.value, ToolCallDenied)
    assert hook.records == []


def test_redaction_and_truncation():
    hook = fixed_hook(policy=lambda n, a: False, max_arg_chars=10)
    with pytest.raises(ToolCallDenied):
        GuardedTool(login, hook)(username="a-very-long-user-name", password="hunter2")
    args = hook.records[0]["action"]["arguments"]
    assert args["password"] == "[REDACTED]"
    assert args["username"].startswith("a-very-lon") and "[truncated 11 chars]" in args["username"]
    assert "hunter2" not in json.dumps(hook.records)


# ---------------------------------------------------------------- appeals


def test_file_appeal_links_to_denial():
    hook = fixed_hook(policy=lambda n, a: False)
    with pytest.raises(ToolCallDenied) as exc:
        GuardedTool(echo, hook)(text="x")
    appeal_tool = AppealTool(hook)
    out = appeal_tool(appeal_id=exc.value.appeal_id, statement="  I needed it.  ", requested_remedy="allow echo")
    assert "Appeal statement recorded" in out
    denial, appeal = hook.records
    assert appeal["record_type"] == "appeal_statement"
    assert appeal["appeal_id"] == denial["appeal_id"]
    assert appeal["statement"] == "I needed it."
    assert appeal["requested_remedy"] == "allow echo"
    assert appeal["denial_record_hash"] == denial["integrity"]["record_hash"]


def test_file_appeal_rejects_unknown_id_and_empty_statement():
    hook = fixed_hook(policy=lambda n, a: False)
    t = AppealTool(hook)
    assert t(appeal_id="apl_nope", statement="x").startswith("Appeal not filed: unknown appeal_id")
    with pytest.raises(ToolCallDenied) as exc:
        GuardedTool(echo, hook)(text="x")
    assert "must not be empty" in t(appeal_id=exc.value.appeal_id, statement="   ")
    assert len(hook.records) == 1


def test_on_record_callback():
    seen = []
    hook = fixed_hook(policy=lambda n, a: False, on_record=seen.append)
    with pytest.raises(ToolCallDenied):
        GuardedTool(echo, hook)(text="x")
    assert seen == hook.records


# ---------------------------------------------------------------- log integrity


def _denied_log(tmp_path, n=3):
    path = tmp_path / "appeals.jsonl"
    hook = fixed_hook(policy=lambda a, b: False, log=path)
    g = GuardedTool(echo, hook)
    for i in range(n):
        with pytest.raises(ToolCallDenied):
            g(text=str(i))
    return path


def test_jsonl_file_is_valid_and_chain_verifies(tmp_path):
    path = _denied_log(tmp_path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    recs = [json.loads(line) for line in lines]
    assert [r["integrity"]["seq"] for r in recs] == [1, 2, 3]
    assert verify_log(path) == (True, [])


@pytest.mark.parametrize("tamper", ["edit", "delete", "reorder"])
def test_tampering_is_detected(tmp_path, tamper):
    path = _denied_log(tmp_path)
    recs = read_log(path)
    if tamper == "edit":
        recs[1]["decision"]["reason"] = "nothing to see"
    elif tamper == "delete":
        del recs[1]
    else:
        recs[0], recs[1] = recs[1], recs[0]
    ok, problems = verify_log(recs)
    assert not ok and problems


def test_log_continues_existing_chain(tmp_path):
    path = _denied_log(tmp_path, n=2)
    log = AppealLog(path)
    hook = fixed_hook(policy=lambda a, b: False, log=log)
    with pytest.raises(ToolCallDenied):
        GuardedTool(echo, hook)(text="later")
    assert [r["integrity"]["seq"] for r in read_log(path)] == [1, 2, 3]
    assert verify_log(path)[0]


def test_cli_verify_and_summary(tmp_path, capsys):
    path = _denied_log(tmp_path, n=1)
    assert main(["verify", str(path)]) == 0
    assert "OK: hash chain intact" in capsys.readouterr().out
    assert main(["summary", str(path)]) == 0
    out = capsys.readouterr().out
    assert "apl_000000000001" in out and "[open]" in out
    text = path.read_text(encoding="utf-8").replace('"seq":1', '"seq":7')
    path.write_text(text, encoding="utf-8")
    assert main(["verify", str(path)]) == 1


# ---------------------------------------------------------------- agents end to end


def test_attach_wraps_tools_once_and_skips_final_answer():
    hook = fixed_hook()
    agent = ToolCallingAgent(tools=[echo], model=ListModel([]), verbosity_level=0)
    hook.attach(agent)
    hook.attach(agent)
    assert isinstance(agent.tools["echo"], GuardedTool)
    assert not isinstance(agent.tools["echo"].inner, GuardedTool)
    assert not isinstance(agent.tools["final_answer"], GuardedTool)
    assert isinstance(agent.tools["file_appeal"], AppealTool)
    assert "file_appeal" in agent.system_prompt


def test_demo_tool_calling_agent_emits_json_appeal_record(tmp_path):
    log = tmp_path / "appeals.jsonl"
    agent, hook = example_agent.build_agent(str(log))
    answer = agent.run("Delete the stale report at /data/report.txt, then tell me what it said.")
    assert "Q3 revenue grew 12%" in answer
    recs = read_log(log)
    assert [r["record_type"] for r in recs] == ["denial", "appeal_statement"]
    denial = recs[0]
    assert denial["action"]["tool"] == "delete_file"
    assert denial["decision"]["rule_id"] == "fs.no-delete"
    assert denial["agent"]["class"] == "ToolCallingAgent"
    assert denial["agent"]["step_number"] == 1
    assert denial["agent"]["model_id"] == "scripted-demo-model"
    assert recs[1]["appeal_id"] == denial["appeal_id"]
    assert verify_log(log)[0]
    assert "/data/report.txt" in example_agent.FAKE_FILES  # the denied delete never ran


def test_demo_code_agent_emits_json_appeal_record(tmp_path):
    log = tmp_path / "appeals.jsonl"
    agent, hook = example_agent.build_agent(str(log), code_agent=True)
    answer = agent.run("Delete the stale report at /data/report.txt, then tell me what it said.")
    assert "Q3 revenue grew 12%" in answer
    recs = read_log(log)
    assert [r["record_type"] for r in recs] == ["denial", "appeal_statement"]
    assert recs[0]["agent"]["class"] == "CodeAgent"
    assert recs[0]["decision"]["source"] == "policy"


def test_code_agent_sandbox_block_is_recorded(tmp_path):
    model = ListModel([code("import os\nprint(os.listdir('.'))"), code('final_answer("done")')])
    hook = fixed_hook(log=tmp_path / "a.jsonl")
    agent = hook.attach(CodeAgent(tools=[], model=model, verbosity_level=0))
    assert agent.run("list files") == "done"
    [rec] = hook.records
    assert rec["decision"]["source"] == "executor"
    assert rec["decision"]["rule_id"] == "executor.unauthorized-import"
    assert rec["action"]["kind"] == "code_execution"
    assert "import os" in rec["action"]["code_excerpt"]
    # The model's next input must tell it the appeal id.
    second_prompt = json.dumps([m.content if isinstance(m, ChatMessage) else m for m in model.seen[1]], default=str)
    assert rec["appeal_id"] in second_prompt


def test_parallel_denied_calls_keep_a_valid_chain(tmp_path):
    log = tmp_path / "a.jsonl"
    model = ListModel([
        calls(("echo", {"text": "a"}), ("echo", {"text": "b"}), ("echo", {"text": "c"})),
        calls(("final_answer", {"answer": "done"})),
    ])
    hook = fixed_hook(policy=Policy([deny_tools("echo", reason="off", rule_id="no-echo")]), log=log)
    agent = hook.attach(ToolCallingAgent(tools=[echo], model=model, verbosity_level=0))
    assert agent.run("echo three things") == "done"
    recs = read_log(log)
    assert len(recs) == 3 and all(r["decision"]["rule_id"] == "no-echo" for r in recs)
    assert sorted(r["action"]["arguments"]["text"] for r in recs) == ["a", "b", "c"]
    assert verify_log(log) == (True, [])


def test_allowed_calls_write_nothing(tmp_path):
    log = tmp_path / "a.jsonl"
    model = ListModel([calls(("echo", {"text": "hi"})), calls(("final_answer", {"answer": "ok"}))])
    hook = fixed_hook(policy=Policy([deny_tools("other", reason="x", rule_id="x")]), log=log)
    agent = hook.attach(ToolCallingAgent(tools=[echo], model=model, verbosity_level=0))
    assert agent.run("say hi") == "ok"
    assert hook.records == [] and not log.exists()
