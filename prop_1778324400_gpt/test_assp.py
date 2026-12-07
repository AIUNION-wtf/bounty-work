"""Tests for the ASSP/0.1 reference stub. Run: python -m unittest test_assp -v"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import assp  # noqa: E402
from assp import (AuditLog, HmacVerifier, SuspensionHandler, RUNNING,  # noqa: E402
                  SUSPENDED, SUSPENDING, make_request, sign_hmac)

AGENT = "agent-7"


class FakeClock:
    def __init__(self):
        self.t = datetime(2026, 11, 25, 14, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += timedelta(seconds=seconds)


def suspend_body(**kw):
    body = {"reason": {"code": "maintenance", "text": "test"}}
    body.update(kw)
    return body


class Base(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.ckpts = []

        def checkpoint():
            cid = f"ckpt-{len(self.ckpts) + 1}"
            self.ckpts.append(cid)
            return cid

        self.h = SuspensionHandler(AGENT, clock=self.clock, checkpoint=checkpoint,
                                   log=AuditLog(clock=self.clock))

    def req(self, mtype, sender="ops-alice", role="operator", body=None, to=AGENT):
        m = make_request(mtype, sender, role, to, body, sent_at=self.clock())
        return m

    def events(self):
        return [e["event"] for e in self.h.log.entries]


class TestSuspendFlows(Base):
    def test_graceful_suspend_at_safe_point(self):
        r = self.h.handle(json.dumps(self.req("suspend.request", body=suspend_body(grace_seconds=30))))
        self.assertEqual(r["type"], "suspend.response")
        self.assertEqual(r["body"]["decision"], "accepted")
        self.assertEqual(r["body"]["state"], SUSPENDING)
        self.assertEqual(r["body"]["suspend_by"], "2026-11-25T14:00:30.000Z")
        self.clock.advance(5)
        self.assertTrue(self.h.at_safe_point())
        self.assertEqual(self.h.state, SUSPENDED)
        self.assertEqual(self.h.last_checkpoint_id, "ckpt-1")

    def test_grace_deadline_forces_suspension(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(grace_seconds=10)))
        self.clock.advance(11)
        self.h.tick()
        self.assertEqual(self.h.state, SUSPENDED)
        self.assertIn("grace_expired", self.events())

    def test_immediate_suspend(self):
        r = self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        self.assertEqual(r["body"]["state"], SUSPENDED)
        self.assertEqual(r["body"]["checkpoint_id"], "ckpt-1")

    def test_zero_grace_is_immediate(self):
        r = self.h.handle(self.req("suspend.request", body=suspend_body(grace_seconds=0)))
        self.assertEqual(r["body"]["state"], SUSPENDED)

    def test_at_checkpoint_has_no_deadline(self):
        r = self.h.handle(self.req("suspend.request", body=suspend_body(mode="at_checkpoint")))
        self.assertIsNone(r["body"]["suspend_by"])
        self.clock.advance(10_000)
        self.h.tick()
        self.assertEqual(self.h.state, SUSPENDING)
        self.assertTrue(self.h.at_safe_point())

    def test_stricter_deadline_wins(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(grace_seconds=60)))
        r = self.h.handle(self.req("suspend.request", sender="sup-bob", role="supervisor",
                                   body=suspend_body(grace_seconds=5)))
        self.assertEqual(r["body"]["suspend_by"], "2026-11-25T14:00:05.000Z")
        r = self.h.handle(self.req("suspend.request", sender="sup-carol", role="supervisor",
                                   body=suspend_body(grace_seconds=600)))
        self.assertEqual(r["body"]["suspend_by"], "2026-11-25T14:00:05.000Z")

    def test_checkpoint_failure_still_suspends(self):
        def broken():
            raise RuntimeError("disk full")
        h = SuspensionHandler(AGENT, clock=self.clock, checkpoint=broken)
        r = h.handle(make_request("suspend.request", "ops", "operator", AGENT,
                                  suspend_body(mode="immediate"), sent_at=self.clock()))
        self.assertEqual(r["body"]["state"], SUSPENDED)
        self.assertIsNone(r["body"]["checkpoint_id"])
        self.assertIn("checkpoint_failed", [e["event"] for e in h.log.entries])

    def test_state_notices_emitted(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        notices = [n for n in self.h.outbox if n["type"] == "state.notice"]
        self.assertEqual(notices[-1]["body"]["state"], SUSPENDED)
        self.assertEqual(notices[-1]["body"]["from_state"], RUNNING)  # immediate skips suspending


class TestHoldsAndResume(Base):
    def test_resume_releases_own_hold(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        r = self.h.handle(self.req("resume.request"))
        self.assertEqual(r["body"]["state"], RUNNING)
        self.assertEqual(len(r["body"]["released"]), 1)

    def test_multiple_holds_need_all_released(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        self.h.handle(self.req("suspend.request", sender="sup-bob", role="supervisor",
                               body=suspend_body(mode="immediate")))
        r = self.h.handle(self.req("resume.request"))
        self.assertEqual(r["body"]["state"], SUSPENDED)
        self.assertEqual(r["body"]["remaining_holds"], 1)
        r = self.h.handle(self.req("resume.request", sender="sup-bob", role="supervisor"))
        self.assertEqual(r["body"]["state"], RUNNING)

    def test_non_owner_cannot_release(self):
        s = self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        r = self.h.handle(self.req("resume.request", sender="sup-bob", role="supervisor",
                                   body={"hold_id": s["body"]["hold_id"]}))
        self.assertEqual(r["body"]["error"]["code"], "not_hold_owner")
        r = self.h.handle(self.req("resume.request", sender="sup-bob", role="supervisor"))
        self.assertEqual(r["body"]["error"]["code"], "not_hold_owner")
        self.assertEqual(self.h.state, SUSPENDED)

    def test_release_all_requires_operator(self):
        self.h.handle(self.req("suspend.request", sender="sup-bob", role="supervisor",
                               body=suspend_body(mode="immediate")))
        r = self.h.handle(self.req("resume.request", sender="user-1", role="user",
                                   body={"release_all": True}))
        self.assertEqual(r["body"]["error"]["code"], "unauthorized")
        r = self.h.handle(self.req("resume.request", body={"release_all": True}))
        self.assertEqual(r["body"]["state"], RUNNING)

    def test_unknown_hold(self):
        r = self.h.handle(self.req("resume.request", body={"hold_id": "hold-nope"}))
        self.assertEqual(r["body"]["error"]["code"], "unknown_hold")

    def test_resume_while_running_is_noop(self):
        r = self.h.handle(self.req("resume.request"))
        self.assertEqual(r["body"]["decision"], "accepted")
        self.assertEqual(r["body"]["released"], [])

    def test_resume_during_suspending_cancels(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(grace_seconds=30)))
        r = self.h.handle(self.req("resume.request"))
        self.assertEqual(r["body"]["state"], RUNNING)
        self.assertFalse(self.h.at_safe_point())
        self.assertEqual(self.ckpts, [])

    def test_after_duration_auto_resume(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(
            mode="immediate", expected_duration_seconds=60,
            resume={"condition": "after_duration"})))
        self.clock.advance(59)
        self.h.tick()
        self.assertEqual(self.h.state, SUSPENDED)
        self.clock.advance(1)
        self.h.tick()
        self.assertEqual(self.h.state, RUNNING)
        self.assertIn("hold_expired", self.events())

    def test_status_query(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        r = self.h.handle(self.req("status.query", sender="agent-9", role="peer_agent"))
        self.assertEqual(r["type"], "status.report")
        self.assertEqual(r["body"]["state"], SUSPENDED)
        self.assertEqual(len(r["body"]["holds"]), 1)


class TestSelfSuspend(Base):
    def test_self_suspend_and_resume(self):
        notice = self.h.self_suspend("agent_wellbeing", "repeated contradictory instructions", 600)
        self.assertEqual(notice["type"], "state.notice")
        self.assertEqual(notice["body"]["from_state"], RUNNING)
        self.assertEqual(notice["body"]["holds"][0]["role"], "self")
        self.assertEqual(self.h.state, SUSPENDING)
        self.assertTrue(self.h.at_safe_point())
        self.h.self_resume()
        self.assertEqual(self.h.state, RUNNING)

    def test_self_hold_is_bounded(self):
        with self.assertRaises(assp.ProtocolError):
            self.h.self_suspend("agent_wellbeing", "x", 10**6)
        self.h.self_suspend("agent_wellbeing", "x", 120)
        self.h.at_safe_point()
        self.clock.advance(120)
        self.h.tick()
        self.assertEqual(self.h.state, RUNNING)

    def test_external_self_role_rejected(self):
        r = self.h.handle(self.req("suspend.request", role="self", body=suspend_body()))
        self.assertEqual(r["body"]["error"]["code"], "unauthorized")


class TestValidation(Base):
    def code(self, msg):
        r = self.h.handle(msg)
        self.assertEqual(r["body"]["decision"], "rejected")
        return r["body"]["error"]["code"]

    def test_not_json(self):
        self.assertEqual(self.code("{nope"), "malformed")
        self.assertTrue(self.h.log.entries[0]["data"]["parse_error"])

    def test_not_object(self):
        self.assertEqual(self.code("[1,2]"), "malformed")

    def test_bad_version(self):
        m = self.req("suspend.request", body=suspend_body())
        m["assp"] = "2.0"
        self.assertEqual(self.code(m), "unsupported_version")

    def test_unknown_type(self):
        m = self.req("suspend.request", body=suspend_body())
        m["type"] = "terminate.request"
        r = self.h.handle(m)
        self.assertEqual(r["type"], "error")
        self.assertEqual(r["body"]["error"]["code"], "unknown_type")

    def test_wrong_target(self):
        self.assertEqual(self.code(self.req("suspend.request", body=suspend_body(), to="agent-8")),
                         "wrong_target")

    def test_missing_reason(self):
        self.assertEqual(self.code(self.req("suspend.request", body={})), "invalid_field")

    def test_bad_grace(self):
        for g in (-1, 99999, "30", True):
            self.assertEqual(self.code(self.req("suspend.request", body=suspend_body(grace_seconds=g))),
                             "invalid_field")

    def test_after_duration_needs_duration(self):
        m = self.req("suspend.request", body=suspend_body(resume={"condition": "after_duration"}))
        self.assertEqual(self.code(m), "invalid_field")

    def test_bad_timestamp(self):
        m = self.req("suspend.request", body=suspend_body())
        m["sent_at"] = "2026-11-25 14:00:00"
        self.assertEqual(self.code(m), "malformed")

    def test_future_timestamp(self):
        m = make_request("suspend.request", "ops", "operator", AGENT, suspend_body(),
                         sent_at=self.clock() + timedelta(hours=1))
        self.assertEqual(self.code(m), "clock_skew")

    def test_expired(self):
        m = self.req("suspend.request", body=suspend_body(expires_at="2026-11-25T13:59:59Z"))
        self.assertEqual(self.code(m), "expired")
        self.assertEqual(self.h.state, RUNNING)

    def test_peer_agent_cannot_suspend(self):
        m = self.req("suspend.request", sender="agent-9", role="peer_agent", body=suspend_body())
        self.assertEqual(self.code(m), "unauthorized")
        self.assertEqual(self.h.state, RUNNING)

    def test_duplicate_is_replayed_not_reapplied(self):
        m = self.req("suspend.request", body=suspend_body(mode="immediate"))
        r1 = self.h.handle(m)
        r2 = self.h.handle(m)
        self.assertEqual(r1["id"], r2["id"])
        self.assertTrue(r2["body"]["replayed"])
        self.assertEqual(len(self.h.holds), 1)
        self.assertEqual(len(self.ckpts), 1)

    def test_same_id_from_other_sender_not_replayed(self):
        m = self.req("suspend.request", body=suspend_body(mode="immediate"))
        self.h.handle(m)
        m2 = dict(m, **{"from": {"id": "sup-bob", "role": "supervisor"}})
        r = self.h.handle(m2)
        self.assertNotIn("replayed", r["body"])
        self.assertEqual(len(self.h.holds), 2)


class TestAuth(Base):
    def test_hmac(self):
        keys = {"k1": b"secret"}
        h = SuspensionHandler(AGENT, clock=self.clock, verify_auth=HmacVerifier(keys))
        m = self.req("suspend.request", body=suspend_body(mode="immediate"))
        self.assertEqual(h.handle(m)["body"]["error"]["code"], "unauthorized")
        good = sign_hmac(self.req("suspend.request", body=suspend_body(mode="immediate")), "k1", b"secret")
        self.assertEqual(h.handle(good)["body"]["decision"], "accepted")
        tampered = sign_hmac(self.req("suspend.request", body=suspend_body()), "k1", b"secret")
        tampered["body"]["grace_seconds"] = 0
        self.assertEqual(h.handle(tampered)["body"]["error"]["code"], "unauthorized")
        wrong_key = sign_hmac(self.req("suspend.request", body=suspend_body()), "k1", b"other")
        self.assertEqual(h.handle(wrong_key)["body"]["error"]["code"], "unauthorized")

    def test_auth_redacted_in_log(self):
        h = SuspensionHandler(AGENT, clock=self.clock, verify_auth=HmacVerifier({"k1": b"s"}))
        m = sign_hmac(self.req("status.query"), "k1", b"s")
        h.handle(m)
        logged = h.log.entries[0]["data"]["message"]["auth"]
        self.assertEqual(logged["mac"], "[REDACTED]")
        self.assertEqual(logged["key_id"], "k1")
        self.assertEqual(m["auth"]["mac"] != "[REDACTED]", True)


class TestAuditLog(Base):
    def test_every_message_logged_before_response(self):
        self.h.handle(self.req("suspend.request", body=suspend_body()))
        ev = self.events()
        self.assertEqual(ev[0], "received")
        self.assertEqual(ev[-1], "sent")

    def test_rejections_logged(self):
        self.h.handle(self.req("suspend.request", sender="x", role="peer_agent", body=suspend_body()))
        self.assertIn("rejected", self.events())

    def test_chain_verifies_and_detects_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "audit.jsonl")
            h = SuspensionHandler(AGENT, clock=self.clock, log=AuditLog(path, clock=self.clock))
            h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
            h.handle(self.req("resume.request"))
            ok, _ = AuditLog.verify_file(path)
            self.assertTrue(ok)
            # reopen and continue the chain
            h2 = SuspensionHandler(AGENT, clock=self.clock, log=AuditLog(path, clock=self.clock))
            h2.handle(self.req("status.query"))
            ok, detail = AuditLog.verify_file(path)
            self.assertTrue(ok, detail)
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            entry = json.loads(lines[2])
            entry["data"]["cause"] = "edited"
            lines[2] = json.dumps(entry)
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            ok, detail = AuditLog.verify_file(path)
            self.assertFalse(ok)
            self.assertIn("entry 3", detail)

    def test_deleted_entry_detected(self):
        self.h.handle(self.req("suspend.request", body=suspend_body(mode="immediate")))
        entries = list(self.h.log.entries)
        del entries[1]
        ok, _ = AuditLog.verify_entries(entries)
        self.assertFalse(ok)


class TestCli(unittest.TestCase):
    def test_demo_runs(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "demo.jsonl")
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(assp.main(["demo", "--log", path]), 0)
            self.assertIn("chain intact", buf.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertEqual(assp.main(["verify-log", path]), 0)

    def test_serve_stdio(self):
        m = make_request("suspend.request", "ops", "operator", AGENT,
                         suspend_body(mode="immediate"))
        old_in = sys.stdin
        sys.stdin = io.StringIO(json.dumps(m) + "\n\n{bad\n")
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                assp.main(["serve-stdio", "--agent-id", AGENT])
        finally:
            sys.stdin = old_in
        out = [json.loads(ln) for ln in buf.getvalue().splitlines()]
        self.assertEqual(out[0]["type"], "suspend.response")
        self.assertTrue(any(o["type"] == "state.notice" for o in out))
        self.assertEqual(out[-1]["body"]["error"]["code"], "malformed")


if __name__ == "__main__":
    unittest.main()
