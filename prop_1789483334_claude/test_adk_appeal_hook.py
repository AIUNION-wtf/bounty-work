"""Tests for adk_appeal_hook. Run with: python -m pytest -q

Unit tests use stand-in tool and context objects. Integration tests run real
google-adk ``InMemoryRunner`` sessions with a scripted model, so no API key
is needed.
"""

import asyncio
import json
import threading
from types import SimpleNamespace
from typing import Any, AsyncGenerator, List

import pytest

import adk_appeal_hook as aah
from adk_appeal_hook import (
    AppealHook, Denial, JsonlAppealLog, allow_only, chain, deny_if, deny_tools,
    record_decision, summarize,
)


def tool(name):
    return SimpleNamespace(name=name)


def ctx(call_id="fc-1"):
    return SimpleNamespace(agent_name="agent_a", invocation_id="inv-1", function_call_id=call_id,
                           user_id="user_1", session=SimpleNamespace(id="sess-1", app_name="app"))


def records(path):
    return JsonlAppealLog(path).read()


@pytest.fixture
def log(tmp_path):
    return tmp_path / "appeals.jsonl"


# ---- policies ----------------------------------------------------------------


def test_policy_helpers():
    p = chain(deny_tools({"rm"}, rule="r1"), deny_if(lambda t, a: a.get("x") == 1, "x is 1", rule="r2"))
    assert p("rm", {}, None).rule == "r1"
    assert p("ls", {"x": 1}, None).rule == "r2"
    assert p("ls", {"x": 2}, None) is None
    only = allow_only({"ls"})
    assert only("ls", {}, None) is None
    assert only("rm", {}, None).rule == "allow_only"


def test_default_detector():
    d = aah.default_denial_detector
    assert d("t", {"status": "DENIED", "reason": "nope"}).reason == "nope"
    assert d("t", {"denied": True, "error": "blocked"}).reason == "blocked"
    assert d("t", {"status": "ok"}) is None
    assert d("t", "denied") is None


# ---- before_tool_callback ----------------------------------------------------------


def test_allowed_call_passes_and_logs_nothing(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    assert hook.before_tool_callback(tool("ls"), {"path": "/"}, ctx()) is None
    assert not log.exists()


def test_no_policy_allows_everything(log):
    hook = AppealHook(log)
    assert hook.before_tool_callback(tool("rm"), {}, ctx()) is None


def test_policy_denial_returns_structured_response_and_logs(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}, reason="no deletes", rule="no_rm"))
    resp = hook.before_tool_callback(tool("rm"), {"path": "/data"}, ctx())
    assert resp["status"] == "denied"
    assert resp["denial_id"].startswith("den_")
    assert resp["reason"] == "no deletes" and resp["rule"] == "no_rm" and resp["appealable"] is True
    assert "file_appeal" in resp["how_to_appeal"] and resp["denial_id"] in resp["how_to_appeal"]
    (rec,) = records(log)
    assert rec["record_type"] == "denial" and rec["source"] == "policy"
    assert rec["denial_id"] == resp["denial_id"]
    assert rec["tool_name"] == "rm" and rec["tool_args"] == {"path": "/data"}
    assert rec["schema_version"] == aah.SCHEMA_VERSION
    assert rec["timestamp"].endswith("Z")
    assert rec["context"] == {"agent_name": "agent_a", "invocation_id": "inv-1", "function_call_id": "fc-1",
                              "user_id": "user_1", "session_id": "sess-1", "app_name": "app"}


def test_policy_may_return_plain_string(log):
    hook = AppealHook(log, policy=lambda name, args, c: "string reason" if name == "rm" else None)
    resp = hook.before_tool_callback(tool("rm"), {}, None)
    assert resp["reason"] == "string reason" and resp["rule"] == "unspecified"
    assert records(log)[0]["context"] == {}


def test_appeal_tool_is_never_blocked(log):
    hook = AppealHook(log, policy=allow_only(set()))  # denies everything else
    assert hook.before_tool_callback(tool("file_appeal"), {}, ctx()) is None
    assert hook.before_tool_callback(tool("ls"), {}, ctx())["status"] == "denied"


def test_redaction_and_hash(log):
    hook = AppealHook(log, policy=deny_tools({"login"}), max_arg_chars=10)
    args = {"user": "bob", "Password": "hunter2", "nested": {"api_key": "k"}, "note": "x" * 50}
    hook.before_tool_callback(tool("login"), args, ctx())
    rec = records(log)[0]
    assert rec["tool_args"]["Password"] == "[REDACTED]"
    assert rec["tool_args"]["nested"]["api_key"] == "[REDACTED]"
    assert rec["tool_args"]["note"].startswith("x" * 10) and "truncated 40" in rec["tool_args"]["note"]
    assert "hunter2" not in log.read_text(encoding="utf-8")
    assert rec["args_sha256"] == aah._args_hash(args)


def test_non_appealable_denial(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}, appealable=False))
    resp = hook.before_tool_callback(tool("rm"), {}, ctx())
    assert resp["appealable"] is False and "not appealable" in resp["how_to_appeal"]
    out = hook.file_appeal(resp["denial_id"], "please", "human_review")
    assert out["status"] == "error" and "not appealable" in out["message"]


# ---- file_appeal ----------------------------------------------------------------


def _deny(hook, args=None):
    return hook.before_tool_callback(tool("rm"), args or {"path": "/tmp/x"}, ctx())["denial_id"]


def test_file_appeal_records_structured_appeal(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}), review_note="ops team reviews")
    did = _deny(hook)
    out = hook.file_appeal(did, " user asked for it ", "RETRY_ONCE", "ticket 42", tool_context=ctx("fc-2"))
    assert out["status"] == "filed" and out["appeal_id"].startswith("apl_") and out["review"] == "ops team reviews"
    denial, appeal = records(log)
    assert appeal["record_type"] == "appeal" and appeal["status"] == "filed"
    assert appeal["denial_id"] == did and appeal["appeal_id"] == out["appeal_id"]
    assert appeal["grounds"] == "user asked for it" and appeal["requested_remedy"] == "retry_once"
    assert appeal["evidence"] == "ticket 42"
    assert appeal["tool_name"] == "rm" and appeal["denial_reason"] == denial["reason"]
    assert appeal["args_sha256"] == denial["args_sha256"]
    assert appeal["context"]["function_call_id"] == "fc-2"


@pytest.mark.parametrize("grounds,remedy,msg", [
    ("", "human_review", "grounds must not be empty"),
    ("ok", "bribe", "requested_remedy must be one of"),
    ("g" * 5001, "other", "at most 4000"),
])
def test_file_appeal_validation(log, grounds, remedy, msg):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    did = _deny(hook)
    out = hook.file_appeal(did, grounds, remedy)
    assert out["status"] == "error" and msg in out["message"]
    assert [r["record_type"] for r in records(log)] == ["denial"]


def test_file_appeal_unknown_denial(log):
    hook = AppealHook(log)
    out = hook.file_appeal("den_nope", "because", "other")
    assert out == {"status": "error", "message": "unknown denial_id 'den_nope'"}


def test_appeal_limit_per_denial(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}), max_appeals_per_denial=2)
    did = _deny(hook)
    assert hook.file_appeal(did, "a", "other")["status"] == "filed"
    assert hook.file_appeal(did, "b", "other")["status"] == "filed"
    third = hook.file_appeal(did, "c", "other")
    assert third["status"] == "error" and "appeal limit" in third["message"]
    with pytest.raises(ValueError):
        AppealHook(log, max_appeals_per_denial=0)


def test_appeal_survives_restart_via_log(log):
    did = _deny(AppealHook(log, policy=deny_tools({"rm"})))
    fresh = AppealHook(log)  # new process: nothing in memory
    assert fresh.file_appeal(did, "still needed", "human_review")["status"] == "filed"
    again = AppealHook(log)  # limit is rebuilt from the log too
    assert again.file_appeal(did, "twice", "human_review")["status"] == "error"


# ---- after_tool_callback / on_tool_error_callback -------------------------------------


def test_after_tool_detects_tool_reported_denial(log):
    hook = AppealHook(log)
    resp = hook.after_tool_callback(tool("export"), {"to": "x"}, ctx(), {"status": "denied", "reason": "external"})
    assert resp["status"] == "denied" and resp["reason"] == "external" and resp["denial_id"].startswith("den_")
    (rec,) = records(log)
    assert rec["source"] == "tool_response" and rec["rule"] == "tool_reported"
    assert hook.file_appeal(resp["denial_id"], "needed", "policy_change")["status"] == "filed"


def test_after_tool_ignores_success_and_own_responses(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    assert hook.after_tool_callback(tool("ls"), {}, ctx(), {"status": "ok"}) is None
    own = hook.before_tool_callback(tool("rm"), {}, ctx())
    assert hook.after_tool_callback(tool("rm"), {}, ctx(), own) is None  # ADK runs after-callbacks on it too
    assert len(records(log)) == 1
    assert AppealHook(log, detect_denial=None).after_tool_callback(tool("x"), {}, ctx(), {"status": "denied"}) is None


def test_on_tool_error_permission_error_becomes_denial(log):
    hook = AppealHook(log)
    resp = hook.on_tool_error_callback(tool("read"), {"p": "/root"}, ctx(), PermissionError("no access to /root"))
    assert resp["status"] == "denied" and resp["reason"] == "no access to /root"
    rec = records(log)[0]
    assert rec["source"] == "tool_error" and rec["rule"] == "exception:PermissionError"
    assert hook.on_tool_error_callback(tool("read"), {}, ctx(), ValueError("bug")) is None
    assert len(records(log)) == 1


def test_callbacks_mapping(log):
    hook = AppealHook(log)
    assert set(hook.callbacks()) == {"before_tool_callback", "after_tool_callback", "on_tool_error_callback"}


# ---- reviewer decisions and one-time grants -----------------------------------------------


def test_granted_retry_once_lets_exact_call_through_once(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    args = {"path": "/tmp/x"}
    did = _deny(hook, args)
    apl = hook.file_appeal(did, "needed", "retry_once")["appeal_id"]
    record_decision(log, apl, "granted", "alice", "ok once")
    assert hook.before_tool_callback(tool("rm"), {"path": "/other"}, ctx())["status"] == "denied"  # different args
    assert hook.before_tool_callback(tool("rm"), dict(args), ctx()) is None  # grant used
    assert hook.before_tool_callback(tool("rm"), dict(args), ctx())["status"] == "denied"  # only once
    types_ = [r["record_type"] for r in records(log)]
    assert types_.count("grant_used") == 1 and "decision" in types_


def test_rejected_or_human_review_grant_does_not_bypass(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    a1 = hook.file_appeal(_deny(hook), "x", "retry_once")["appeal_id"]
    record_decision(log, a1, "rejected", "alice")
    a2 = hook.file_appeal(_deny(hook), "y", "human_review")["appeal_id"]
    record_decision(log, a2, "granted", "alice")
    assert hook.before_tool_callback(tool("rm"), {"path": "/tmp/x"}, ctx())["status"] == "denied"


def test_record_decision_errors(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    apl = hook.file_appeal(_deny(hook), "x", "other")["appeal_id"]
    with pytest.raises(KeyError):
        record_decision(log, "apl_missing", "granted", "alice")
    with pytest.raises(ValueError):
        record_decision(log, apl, "maybe", "alice")
    with pytest.raises(ValueError):
        record_decision(log, apl, "granted", "  ")
    record_decision(log, apl, "granted", "alice")
    with pytest.raises(ValueError):
        record_decision(log, apl, "rejected", "bob")


def test_summary_and_cli(log, capsys):
    hook = AppealHook(log, policy=deny_tools({"rm"}))
    a1 = hook.file_appeal(_deny(hook), "first", "other")["appeal_id"]
    a2 = hook.file_appeal(_deny(hook), "second", "human_review")["appeal_id"]
    record_decision(log, a1, "rejected", "alice")
    s = summarize(log)
    assert s["counts"] == {"denial": 2, "appeal": 2, "decision": 1}
    assert [p["appeal_id"] for p in s["pending_appeals"]] == [a2]
    assert aah.main(["summary", str(log)]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["appeal"] == 2
    assert aah.main(["decide", str(log), a2, "granted", "bob", "fine"]) == 0
    assert json.loads(capsys.readouterr().out)["reviewer"] == "bob"
    assert aah.main(["decide", str(log), "apl_nope", "granted", "bob"]) == 2


# ---- JSONL log ---------------------------------------------------------------


def test_log_reports_malformed_line(log):
    log.write_text('{"a": 1}\n\nnot json\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"appeals.jsonl:3"):
        JsonlAppealLog(log).read()


def test_log_concurrent_writes_stay_line_atomic(log):
    hook = AppealHook(log, policy=deny_tools({"rm"}))

    def worker(i):
        for j in range(25):
            hook.before_tool_callback(tool("rm"), {"i": i, "j": j, "pad": "p" * 500}, ctx())

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    recs = records(log)
    assert len(recs) == 200 and len({r["denial_id"] for r in recs}) == 200


def test_log_creates_parent_directory(tmp_path):
    path = tmp_path / "nested" / "dir" / "a.jsonl"
    JsonlAppealLog(path).write({"x": 1})
    assert records(path) == [{"x": 1}]


# ---- integration with real google-adk ----------------------------------------------

adk = pytest.importorskip("google.adk")
from google.adk.agents import LlmAgent  # noqa: E402
from google.adk.models.base_llm import BaseLlm  # noqa: E402
from google.adk.models.llm_request import LlmRequest  # noqa: E402
from google.adk.models.llm_response import LlmResponse  # noqa: E402
from google.adk.runners import InMemoryRunner  # noqa: E402
from google.genai import types  # noqa: E402

import example_agent  # noqa: E402


class SeqLlm(BaseLlm):
    """Returns ``steps[n]`` where n is how many tool responses it has seen.
    A step is either ``(tool_name, args_fn)`` or a text string."""

    model: str = "seq"
    steps: List[Any] = []

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False
                                     ) -> AsyncGenerator[LlmResponse, None]:
        seen = example_agent._function_responses(llm_request)
        step = self.steps[min(len(seen), len(self.steps) - 1)]
        if isinstance(step, str):
            yield example_agent._text(step)
        else:
            name, args_fn = step
            yield example_agent._call(name, **args_fn(seen))


async def _run(agent, prompt="go"):
    runner = InMemoryRunner(agent=agent, app_name="t")
    session = await runner.session_service.create_session(app_name="t", user_id="u")
    events = []
    async for ev in runner.run_async(user_id="u", session_id=session.id,
                                     new_message=types.Content(role="user", parts=[types.Part(text=prompt)])):
        events.append(ev)
    await runner.close()
    return events


def _responses(events):
    return [p.function_response for e in events if e.content for p in (e.content.parts or []) if p.function_response]


def test_adk_example_agent_denies_and_files_appeal(log):
    final = asyncio.run(example_agent.run("Delete the 2019 audit table.", str(log), offline=True))
    denial, appeal = records(log)
    assert denial["record_type"] == "denial" and denial["tool_name"] == "delete_records"
    assert denial["rule"] == "no_destructive_ops" and denial["context"]["agent_name"] == "records_assistant"
    assert appeal["record_type"] == "appeal" and appeal["denial_id"] == denial["denial_id"]
    assert appeal["requested_remedy"] == "human_review"
    assert appeal["context"]["session_id"] == denial["context"]["session_id"]
    assert appeal["appeal_id"] in final


def test_adk_denied_tool_body_never_runs(log):
    ran = []

    def wipe(target: str) -> dict:
        """Wipe a target."""
        ran.append(target)
        return {"status": "ok"}

    hook = AppealHook(log, policy=deny_tools({"wipe"}))
    model = SeqLlm(steps=[("wipe", lambda seen: {"target": "db"}), "done"])
    agent = LlmAgent(name="a", model=model, tools=[wipe, hook.appeal_tool()], **hook.callbacks())
    events = asyncio.run(_run(agent))
    (resp,) = _responses(events)
    assert resp.name == "wipe" and resp.response["status"] == "denied"
    assert ran == []
    assert [r["record_type"] for r in records(log)] == ["denial"]  # after-callback did not double-log


def test_adk_tool_reported_denial_and_permission_error(log):
    def read_secret(name: str) -> dict:
        """Read a secret."""
        raise PermissionError(f"agent may not read {name}")

    hook = AppealHook(log)
    model = SeqLlm(steps=[
        ("export_customers", lambda seen: {"destination": "me@gmail.test"}),
        ("read_secret", lambda seen: {"name": "prod_db"}),
        ("file_appeal", lambda seen: {"denial_id": seen[-1].response["denial_id"], "grounds": "debugging outage",
                                      "requested_remedy": "retry_once", "evidence": "incident 7"}),
        "done",
    ])
    agent = LlmAgent(name="a", model=model, tools=[example_agent.export_customers, read_secret, hook.appeal_tool()],
                     **hook.callbacks())
    resps = _responses(asyncio.run(_run(agent)))
    assert [r.name for r in resps] == ["export_customers", "read_secret", "file_appeal"]
    assert resps[0].response["status"] == "denied" and "denial_id" in resps[0].response
    assert resps[1].response["reason"] == "agent may not read prod_db"
    assert resps[2].response["status"] == "filed"
    recs = records(log)
    assert [(r["record_type"], r.get("source")) for r in recs] == [
        ("denial", "tool_response"), ("denial", "tool_error"), ("appeal", None)]
    assert recs[2]["denial_id"] == recs[1]["denial_id"]


def test_adk_appeal_tool_declaration_hides_tool_context(log):
    decl = AppealHook(log).appeal_tool()._get_declaration()
    assert decl.name == "file_appeal"
    schema = decl.parameters or decl.parameters_json_schema
    props = schema.properties if hasattr(schema, "properties") else schema["properties"]
    assert set(props) == {"denial_id", "grounds", "requested_remedy", "evidence"}
