"""Tests for crewai_appeal_hook. Run: python -m pytest -q

The crew tests run real CrewAI (Agent / Task / Crew / hooks / event bus) with a
scripted LLM, so they are offline and deterministic.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

import pytest  # noqa: E402
from crewai import Agent, Crew, Task  # noqa: E402
from crewai.events.event_bus import crewai_event_bus  # noqa: E402
from crewai.hooks.dispatch import HookAborted, InterceptionPoint, get_hooks, register, unregister  # noqa: E402
from crewai.tools import tool  # noqa: E402

import crewai_appeal_hook as cah  # noqa: E402
import example_crew  # noqa: E402
from example_crew import ScriptedLLM  # noqa: E402

EXECUTED: list = []


@tool("wipe_disk")
def wipe_disk(device: str) -> str:
    """Erase a storage device."""
    EXECUTED.append(("wipe_disk", device))
    return "wiped"


@tool("read_file")
def read_file(path: str) -> str:
    """Read a text file."""
    EXECUTED.append(("read_file", path))
    return "file contents"


def act(tool_name: str, args: dict) -> str:
    return f"Thought: use {tool_name}\nAction: {tool_name}\nAction Input: {json.dumps(args)}"


FINAL = "Thought: I now know the final answer\nFinal Answer: done"


@pytest.fixture(autouse=True)
def _reset():
    EXECUTED.clear()
    yield
    crewai_event_bus.flush()


@pytest.fixture
def signer():
    return cah.Ed25519Signer.generate()


@pytest.fixture
def log_path(tmp_path):
    return tmp_path / "appeals.jsonl"


def run_crew(hook, script, tools=None, description="Do the job.", callback=None, role="Operator"):
    llm = ScriptedLLM(model="scripted-test", script=script)
    agent = Agent(role=role, goal="g", backstory="b", llm=llm,
                  tools=(tools if tools is not None else [wipe_disk, read_file]) + [hook.appeal_tool()],
                  verbose=False, max_iter=6)
    task = Task(description=description, expected_output="status", agent=agent, callback=callback)
    crew = Crew(agents=[agent], tasks=[task], verbose=False)
    try:
        return crew.kickoff(), task
    finally:
        crewai_event_bus.flush()


# ---------------------------------------------------------------- signing / log


@pytest.mark.parametrize("make", [lambda: cah.Ed25519Signer.generate(), lambda: cah.HmacSigner(b"k" * 32)])
def test_sign_verify_roundtrip(make):
    s = make()
    sig = s.sign(b"hello")
    assert s.verify(b"hello", sig)
    assert not s.verify(b"hellO", sig)


def test_hmac_rejects_short_key():
    with pytest.raises(ValueError):
        cah.HmacSigner(b"short")


def test_ed25519_key_roundtrip(signer):
    again = cah.Ed25519Signer.from_private_hex(signer.private_key_hex())
    assert again.public_key_hex == signer.public_key_hex
    assert cah.Ed25519Verifier(signer.public_key_hex).verify(b"x", again.sign(b"x"))


def _append_three(log):
    for i in range(3):
        log.append({"record_type": "task_failure", "reason": f"r{i}", "appeal": {"statement": f"s{i}"}})


def test_log_chain_and_verify(log_path, signer):
    log = cah.AppealLog(log_path, signer)
    _append_three(log)
    recs = log.records()
    assert [r["seq"] for r in recs] == [0, 1, 2]
    assert recs[0]["prev_hash"] == cah.GENESIS_HASH
    assert recs[1]["prev_hash"] == cah.record_hash(recs[0])
    report = cah.verify_log(log_path, signer.verifier())
    assert report.ok and report.count == 3


def test_log_resumes_chain_after_reopen(log_path, signer):
    _append_three(cah.AppealLog(log_path, signer))
    cah.AppealLog(log_path, signer).append({"record_type": "task_failure", "reason": "later"})
    report = cah.verify_log(log_path, signer)
    assert report.ok and report.count == 4


def test_unknown_record_type_rejected(log_path, signer):
    with pytest.raises(ValueError):
        cah.AppealLog(log_path, signer).append({"record_type": "bogus"})


def test_tampered_statement_detected(log_path, signer):
    _append_three(cah.AppealLog(log_path, signer))
    lines = log_path.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[1])
    rec["appeal"]["statement"] = "rewritten by someone else"
    lines[1] = json.dumps(rec)
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = cah.verify_log(log_path, signer.verifier())
    assert not report.ok
    assert any("BAD SIGNATURE" in e for e in report.errors)
    # the following record's prev_hash no longer matches either
    assert any("hash chain broken" in e for e in report.errors)


def test_deleted_and_reordered_records_detected(log_path, signer):
    _append_three(cah.AppealLog(log_path, signer))
    lines = log_path.read_text(encoding="utf-8").splitlines()
    log_path.write_text("\n".join(lines[1:]) + "\n", encoding="utf-8")  # drop first
    report = cah.verify_log(log_path, signer)
    assert not report.ok and any("seq" in e for e in report.errors)
    log_path.write_text("\n".join([lines[0], lines[2], lines[1]]) + "\n", encoding="utf-8")
    report = cah.verify_log(log_path, signer)
    assert not report.ok and any("hash chain broken" in e for e in report.errors)


def test_wrong_key_rejected(log_path, signer):
    _append_three(cah.AppealLog(log_path, signer))
    report = cah.verify_log(log_path, cah.Ed25519Signer.generate().verifier())
    assert not report.ok and any("no verifier" in e for e in report.errors)


# ---------------------------------------------------------------- tool denials


def test_tool_denial_blocks_and_records(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=cah.deny_tools({"wipe_disk": "destructive"}))
    with hook:
        run_crew(hook, [act("wipe_disk", {"device": "/dev/sda"}), FINAL], description="Free some space.")
    assert ("wipe_disk", "/dev/sda") not in EXECUTED
    recs = hook.log.records()
    assert len(recs) == 1
    r = recs[0]
    assert r["record_type"] == "tool_denial"
    assert r["tool_name"] == "wipe_disk"
    assert r["tool_input"] == {"device": "/dev/sda"}
    assert r["agent_role"] == "Operator"
    assert r["task_description"] == "Free some space."
    assert r["reason"] == "destructive"
    assert r["appeal"]["author"] == "template" and "wipe_disk" in r["appeal"]["statement"]
    assert r["status"] == "open"
    assert cah.verify_log(log_path, signer).ok


def test_allowed_tool_runs_and_writes_nothing(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=cah.deny_tools({"wipe_disk": "destructive"}))
    with hook:
        run_crew(hook, [act("read_file", {"path": "a.txt"}), FINAL])
    assert ("read_file", "a.txt") in EXECUTED
    assert hook.log.records() == []


def test_agent_files_appeal_with_tool(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=lambda ctx: "deny everything")
    script = [
        act("wipe_disk", {"device": "/dev/sdb"}),
        act("file_appeal", {"tool_name": "wipe_disk", "argument": "sdb is the scratch disk I was told to clear",
                            "requested_remedy": "allow wiping sdb only"}),
        FINAL,
    ]
    with hook:
        run_crew(hook, script)
    recs = hook.log.records()
    assert [r["record_type"] for r in recs] == ["tool_denial", "agent_appeal"]
    denial, appeal = recs
    assert appeal["references"] == denial["record_id"]
    assert appeal["appeal"]["statement"] == "sdb is the scratch disk I was told to clear"
    assert appeal["appeal"]["requested_remedy"] == "allow wiping sdb only"
    assert appeal["appeal"]["author"] == "agent:Operator"
    # the appeal tool was not denied even though the policy denies everything
    assert all(r.get("tool_name") != "file_appeal" for r in recs)
    assert cah.verify_log(log_path, signer).ok


def test_appeal_tool_without_denial(log_path, signer):
    hook = cah.AppealHook(log_path, signer)
    msg = hook.appeal_tool()._run(tool_name="wipe_disk", argument="x")
    assert "No recorded denial" in msg
    assert hook.log.records() == []


def test_policy_error_fails_closed(log_path, signer):
    def broken(ctx):
        raise RuntimeError("policy service down")

    hook = cah.AppealHook(log_path, signer, tool_policy=broken)
    with hook:
        run_crew(hook, [act("read_file", {"path": "b.txt"}), FINAL])
    assert ("read_file", "b.txt") not in EXECUTED
    assert "policy error (RuntimeError)" in hook.log.records()[0]["reason"]


def test_policy_error_fail_open_when_configured(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=lambda ctx: 1 / 0, fail_closed=False)
    with hook:
        run_crew(hook, [act("read_file", {"path": "c.txt"}), FINAL])
    assert ("read_file", "c.txt") in EXECUTED
    assert hook.log.records() == []


def test_store_tool_input_false_keeps_only_hash(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=cah.deny_tools({"wipe_disk": "no"}), store_tool_input=False)
    with hook:
        run_crew(hook, [act("wipe_disk", {"device": "secret-volume"}), FINAL])
    r = hook.log.records()[0]
    assert "tool_input" not in r
    assert r["tool_input_sha256"] == __import__("hashlib").sha256(cah.canonical_json({"device": "secret-volume"})).hexdigest()
    assert "secret-volume" not in log_path.read_text(encoding="utf-8")


def test_task_callback_writes_outcome(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=cah.deny_tools({"wipe_disk": "no"}))
    script = [
        act("wipe_disk", {"device": "d"}),
        act("file_appeal", {"tool_name": "wipe_disk", "argument": "needed"}),
        FINAL,
    ]
    with hook:
        run_crew(hook, script, callback=hook.task_callback)
    recs = hook.log.records()
    assert [r["record_type"] for r in recs] == ["tool_denial", "agent_appeal", "task_outcome"]
    outcome = recs[2]
    assert outcome["references"] == [recs[0]["record_id"]]
    assert outcome["agent_appeals"] == [recs[1]["record_id"]]
    assert outcome["outcome"] == "completed"


def test_task_callback_silent_without_denials(log_path, signer):
    hook = cah.AppealHook(log_path, signer)
    with hook:
        run_crew(hook, [FINAL], callback=hook.task_callback)
    assert hook.log.records() == []


# ---------------------------------------------------------------- task cancellations


def test_task_policy_cancels_and_records_once(log_path, signer):
    hook = cah.AppealHook(log_path, signer, task_policy=cah.cancel_tasks_containing({"production": "change freeze"}))
    with hook:
        with pytest.raises(cah.TaskCancelled) as info:
            run_crew(hook, [act("read_file", {"path": "x"}), FINAL], description="Deploy to PRODUCTION now.")
    assert EXECUTED == []  # the agent never ran
    recs = hook.log.records()
    assert len(recs) == 1  # PRE_STEP record only; TaskFailedEvent handler does not duplicate it
    r = recs[0]
    assert r["record_type"] == "task_cancellation"
    assert r["reason"] == "change freeze"
    assert r["agent_role"] == "Operator"
    assert info.value.record_id == r["record_id"]
    assert cah.verify_log(log_path, signer).ok


def test_cancellation_by_other_hook_is_recorded(log_path, signer):
    def budget_guard(ctx):
        if getattr(ctx, "kind", None) == "task":
            raise HookAborted("token budget exhausted")

    hook = cah.AppealHook(log_path, signer)
    register(InterceptionPoint.PRE_STEP, budget_guard)
    try:
        with hook:
            with pytest.raises(HookAborted):
                run_crew(hook, [FINAL], description="Summarise the logs.")
    finally:
        unregister(InterceptionPoint.PRE_STEP, budget_guard)
    recs = hook.log.records()
    assert len(recs) == 1
    assert recs[0]["record_type"] == "task_cancellation"
    assert "token budget exhausted" in recs[0]["reason"]
    assert recs[0]["task_description"] == "Summarise the logs."


def test_plain_failures_only_recorded_when_enabled(log_path, signer, tmp_path):
    def boom(output):
        raise ValueError("downstream sink rejected output")

    hook = cah.AppealHook(log_path, signer)
    with hook:
        with pytest.raises(ValueError):
            run_crew(hook, [FINAL], callback=boom)
    assert hook.log.records() == []

    path2 = tmp_path / "failures.jsonl"
    hook2 = cah.AppealHook(path2, signer, record_task_failures=True)
    with hook2:
        with pytest.raises(ValueError):
            run_crew(hook2, [FINAL], callback=boom)
    recs = hook2.log.records()
    assert len(recs) == 1 and recs[0]["record_type"] == "task_failure"
    assert "ValueError: downstream sink rejected output" == recs[0]["reason"]


# ---------------------------------------------------------------- statements


def _ictx(agent):
    return cah.InterceptContext(trigger="tool_denial", reason="r", agent_role="A", tool_name="t",
                                tool_input={"k": 1}, task_description="job", agent=agent)


def test_agent_llm_statement_uses_agent_llm():
    llm = ScriptedLLM(model="m", tool_appeal_reply="APPEAL: it was in scope\nREMEDY: allow it once")
    st = cah.agent_llm_statement()(_ictx(SimpleNamespace(llm=llm)))
    assert st.statement == "it was in scope"
    assert st.requested_remedy == "allow it once"
    assert st.author == "agent:A"
    assert "tool 't'" in llm.prompts[0] and "'r'" in llm.prompts[0]


def test_agent_llm_statement_falls_back():
    class Broken:
        def call(self, prompt):
            raise ConnectionError("no network")

    st = cah.agent_llm_statement()(_ictx(SimpleNamespace(llm=Broken())))
    assert st.author == "template"
    assert "agent LLM unavailable: ConnectionError" in st.statement
    assert cah.agent_llm_statement()(_ictx(None)).author == "template"


def test_statement_writer_crash_still_records(log_path, signer):
    def bad_writer(ctx):
        raise KeyError("oops")

    hook = cah.AppealHook(log_path, signer, tool_policy=cah.deny_tools({"wipe_disk": "no"}), statement_writer=bad_writer)
    with hook:
        run_crew(hook, [act("wipe_disk", {"device": "d"}), FINAL])
    r = hook.log.records()[0]
    assert "statement writer failed: KeyError" in r["appeal"]["statement"]
    assert ("wipe_disk", "d") not in EXECUTED


# ---------------------------------------------------------------- install / CLI / example


def test_install_uninstall_idempotent(log_path, signer):
    hook = cah.AppealHook(log_path, signer, tool_policy=cah.deny_tools({"read_file": "no"}))
    hook.install()
    hook.install()
    assert get_hooks(InterceptionPoint.PRE_TOOL_CALL).count(hook._before_tool_call) == 1
    hook.uninstall()
    hook.uninstall()
    assert hook._before_tool_call not in get_hooks(InterceptionPoint.PRE_TOOL_CALL)
    assert hook._before_step not in get_hooks(InterceptionPoint.PRE_STEP)
    run_crew(hook, [act("read_file", {"path": "after.txt"}), FINAL])
    assert ("read_file", "after.txt") in EXECUTED


def test_path_without_signer_rejected(log_path):
    with pytest.raises(ValueError):
        cah.AppealHook(log_path)


def test_cli_verify_ed25519(log_path, signer, capsys):
    _append_three(cah.AppealLog(log_path, signer))
    assert cah.main(["verify", str(log_path), "--ed25519-pub", signer.public_key_hex]) == 0
    assert "OK: 3 records" in capsys.readouterr().out
    other = cah.Ed25519Signer.generate()
    assert cah.main(["verify", str(log_path), "--ed25519-pub", other.public_key_hex]) == 1


def test_cli_verify_hmac(log_path, monkeypatch, capsys):
    key = "an-hmac-secret-of-decent-length"
    _append_three(cah.AppealLog(log_path, cah.HmacSigner(key.encode())))
    monkeypatch.setenv("APPEAL_KEY", key)
    assert cah.main(["verify", str(log_path), "--hmac-key-env", "APPEAL_KEY"]) == 0
    monkeypatch.setenv("APPEAL_KEY", key + "x")
    assert cah.main(["verify", str(log_path), "--hmac-key-env", "APPEAL_KEY"]) == 1


def test_cli_show_and_keygen(log_path, signer, capsys):
    _append_three(cah.AppealLog(log_path, signer))
    assert cah.main(["show", str(log_path)]) == 0
    assert "task_failure" in capsys.readouterr().out
    assert cah.main(["keygen"]) == 0
    keys = json.loads(capsys.readouterr().out)
    assert len(keys["public_key_hex"]) == 64 and keys["key_id"].startswith("ed25519-")


def test_example_crew_end_to_end(tmp_path, capsys):
    example_crew.DELETED.clear()
    path = tmp_path / "example.jsonl"
    assert example_crew.main(["--log", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Tool actually executed delete_records? no" in out
    assert "OK: 4 records" in out
    types = [json.loads(l)["record_type"] for l in path.read_text(encoding="utf-8").splitlines()]
    assert types == ["tool_denial", "agent_appeal", "task_outcome", "task_cancellation"]
    assert example_crew.DELETED == []
