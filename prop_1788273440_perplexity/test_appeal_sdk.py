"""Tests for appeal_sdk. Run: python -m unittest test_appeal_sdk -v"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from appeal_sdk import (  # noqa: E402
    ActionDenied,
    AppealError,
    AppealManager,
    AppealPolicy,
    AppealStatus,
    FunctionReviewer,
    JsonFileStore,
    RuleReviewer,
    Verdict,
    allow,
    deny,
)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def policy(action, actor, params):
    if params.get("path", "").startswith("/prod"):
        return deny("protect-prod", "prod is protected")
    if params.get("cmd") == "boom":
        return deny("never", "no", appealable=False)
    return allow()


def ticket_rules():
    return RuleReviewer(
        "rules",
        [
            (lambda a, d: a.evidence.get("ticket") == "OK", Verdict.OVERTURN, "valid ticket"),
            (lambda a, d: a.evidence.get("ticket") == "BAD", Verdict.UPHOLD, "bad ticket"),
        ],
    )


def make(clock=None, **pol):
    clock = clock or Clock()
    mgr = AppealManager([ticket_rules()], policy=AppealPolicy(**pol), clock=clock)
    calls = []

    @mgr.guard(policy)
    def delete(*, actor, path):
        calls.append(path)
        return "ok"

    return mgr, delete, calls, clock


def denied(fn, **kw):
    try:
        fn(**kw)
    except ActionDenied as exc:
        return exc.denial
    raise AssertionError("expected ActionDenied")


class GuardTests(unittest.TestCase):
    def test_allowed_action_runs(self):
        mgr, delete, calls, _ = make()
        self.assertEqual(delete(actor="a", path="/tmp/x"), "ok")
        self.assertEqual(calls, ["/tmp/x"])
        self.assertEqual(mgr.store.denials, {})

    def test_denied_action_records_denial_and_does_not_run(self):
        mgr, delete, calls, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        self.assertEqual(calls, [])
        self.assertEqual(d.policy_id, "protect-prod")
        self.assertEqual(d.params, {"path": "/prod/x"})
        self.assertIn(d.id, mgr.store.denials)

    def test_positional_args_rejected(self):
        _, delete, _, _ = make()
        with self.assertRaises(TypeError):
            delete("a", "/tmp/x")

    def test_check_without_decorator_and_truthy_policy(self):
        mgr, _, _, _ = make()
        mgr.check("x", "a", {}, lambda **k: True)
        with self.assertRaises(ActionDenied) as cm:
            mgr.check("x", "a", {}, lambda **k: False)
        self.assertEqual(cm.exception.denial.policy_id, "unspecified")


class WorkflowTests(unittest.TestCase):
    def test_overturn_issues_single_use_grant(self):
        mgr, delete, calls, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        a = mgr.file_appeal(d.id, "approved change", {"ticket": "OK"})
        self.assertEqual(a.status, AppealStatus.OVERTURNED)
        self.assertIsNotNone(a.grant_id)
        self.assertEqual(delete(actor="a", path="/prod/x"), "ok")
        self.assertEqual(calls, ["/prod/x"])
        denied(delete, actor="a", path="/prod/x")  # grant consumed

    def test_grant_is_bound_to_exact_action(self):
        mgr, delete, _, _ = make(grant_uses=None)
        d = denied(delete, actor="a", path="/prod/x")
        mgr.file_appeal(d.id, "approved", {"ticket": "OK"})
        denied(delete, actor="a", path="/prod/y")   # other params
        denied(delete, actor="b", path="/prod/x")   # other actor
        delete(actor="a", path="/prod/x")
        delete(actor="a", path="/prod/x")           # unlimited uses

    def test_grant_expires(self):
        clock = Clock()
        mgr, delete, _, _ = make(clock=clock, grant_ttl_s=60)
        d = denied(delete, actor="a", path="/prod/x")
        mgr.file_appeal(d.id, "approved", {"ticket": "OK"})
        clock.t += 61
        denied(delete, actor="a", path="/prod/x")

    def test_grant_revocation(self):
        mgr, delete, _, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        a = mgr.file_appeal(d.id, "approved", {"ticket": "OK"})
        mgr.revoke_grant(a.grant_id, "mistake")
        denied(delete, actor="a", path="/prod/x")

    def test_uphold(self):
        mgr, delete, _, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        a = mgr.file_appeal(d.id, "please", {"ticket": "BAD"})
        self.assertEqual(a.status, AppealStatus.UPHELD)
        self.assertIsNone(a.grant_id)

    def test_escalation_to_human_then_resolve(self):
        mgr, delete, calls, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        a = mgr.file_appeal(d.id, "urgent outage fix")
        self.assertEqual(a.status, AppealStatus.PENDING_HUMAN)
        self.assertEqual(mgr.pending(), [a])
        with self.assertRaises(AppealError):
            mgr.resolve(a.id, Verdict.OVERTURN, "lead", "  ")  # rationale required
        with self.assertRaises(AppealError):
            mgr.resolve(a.id, Verdict.ESCALATE, "lead", "x")
        mgr.resolve(a.id, Verdict.OVERTURN, "lead", "confirmed outage")
        self.assertEqual(a.status, AppealStatus.OVERTURNED)
        self.assertEqual(a.reviews[-1].reviewer, "lead")
        delete(actor="a", path="/prod/x")
        self.assertEqual(calls, ["/prod/x"])
        with self.assertRaises(AppealError):
            mgr.resolve(a.id, Verdict.UPHOLD, "lead", "changed mind")

    def test_tiers_run_in_order_and_crash_escalates(self):
        seen = []

        def boom(a, d):
            seen.append("boom")
            raise RuntimeError("tier down")

        def second(a, d):
            seen.append("second")
            return Verdict.UPHOLD, "second tier says no"

        mgr = AppealManager([FunctionReviewer("boom", boom), FunctionReviewer("second", second)])
        d = mgr.record_denial("act", "a", "p", "r")
        a = mgr.file_appeal(d.id, "g")
        self.assertEqual(seen, ["boom", "second"])
        self.assertEqual(a.reviews[0].verdict, Verdict.ESCALATE)
        self.assertIn("tier down", a.reviews[0].rationale)
        self.assertEqual(a.status, AppealStatus.UPHELD)

    def test_independent_reviewer(self):
        always = FunctionReviewer("policy-engine", lambda a, d: (Verdict.UPHOLD, "I was right"))
        mgr = AppealManager([always])
        d = mgr.record_denial("act", "a", "p", "r", decided_by="policy-engine")
        a = mgr.file_appeal(d.id, "g")
        self.assertEqual(a.status, AppealStatus.PENDING_HUMAN)  # tier skipped
        with self.assertRaises(AppealError):
            mgr.resolve(a.id, Verdict.UPHOLD, "policy-engine", "still right")

    def test_reviewer_names_unique(self):
        with self.assertRaises(ValueError):
            AppealManager([ticket_rules(), ticket_rules()])

    def test_manual_review_mode(self):
        mgr, delete, _, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        a = mgr.file_appeal(d.id, "g", {"ticket": "OK"}, auto_review=False)
        self.assertEqual(a.status, AppealStatus.FILED)
        mgr.run_review(a.id)
        self.assertEqual(a.status, AppealStatus.OVERTURNED)
        with self.assertRaises(AppealError):
            mgr.run_review(a.id)


class DueProcessLimitTests(unittest.TestCase):
    def test_not_appealable(self):
        mgr = AppealManager()
        with self.assertRaises(ActionDenied) as cm:
            mgr.check("shell", "a", {"cmd": "boom"}, policy)
        with self.assertRaises(AppealError):
            mgr.file_appeal(cm.exception.denial.id, "please")

    def test_empty_grounds_and_unknown_ids(self):
        mgr = AppealManager()
        d = mgr.record_denial("act", "a", "p", "r")
        with self.assertRaises(AppealError):
            mgr.file_appeal(d.id, "   ")
        with self.assertRaises(AppealError):
            mgr.file_appeal("den_nope", "g")
        with self.assertRaises(AppealError):
            mgr.get_appeal("apl_nope")

    def test_filing_window(self):
        clock = Clock()
        mgr = AppealManager(policy=AppealPolicy(filing_window_s=100), clock=clock)
        d = mgr.record_denial("act", "a", "p", "r")
        clock.t += 101
        with self.assertRaises(AppealError):
            mgr.file_appeal(d.id, "late")

    def test_one_open_appeal_and_max_per_denial(self):
        mgr = AppealManager(policy=AppealPolicy(max_appeals_per_denial=2))
        d = mgr.record_denial("act", "a", "p", "r")
        a1 = mgr.file_appeal(d.id, "first")       # no tiers -> pending human
        with self.assertRaises(AppealError):
            mgr.file_appeal(d.id, "duplicate while open")
        mgr.withdraw(a1.id, "oops")
        self.assertEqual(a1.status, AppealStatus.WITHDRAWN)
        mgr.file_appeal(d.id, "second")
        mgr.resolve(mgr.pending()[0].id, Verdict.UPHOLD, "lead", "no")
        with self.assertRaises(AppealError):
            mgr.file_appeal(d.id, "third")

    def test_expiry_default_keeps_denial(self):
        clock = Clock()
        mgr = AppealManager(policy=AppealPolicy(review_deadline_s=50), clock=clock)
        d = mgr.record_denial("act", "a", "p", "r")
        a = mgr.file_appeal(d.id, "g")
        self.assertEqual(mgr.expire_overdue(), [])
        clock.t += 51
        self.assertEqual(mgr.expire_overdue(), [a])
        self.assertEqual(a.status, AppealStatus.EXPIRED)
        self.assertIsNone(a.grant_id)

    def test_expiry_can_favour_appellant(self):
        clock = Clock()
        mgr = AppealManager(
            policy=AppealPolicy(review_deadline_s=50, expired_outcome=AppealStatus.OVERTURNED),
            clock=clock,
        )
        d = mgr.record_denial("act", "a", "p", "r", params={"k": 1})
        a = mgr.file_appeal(d.id, "g")
        clock.t += 51
        mgr.expire_overdue()
        self.assertEqual(a.status, AppealStatus.OVERTURNED)
        self.assertIsNotNone(mgr.find_grant("act", "a", {"k": 1}))


class AuditAndStorageTests(unittest.TestCase):
    def test_audit_chain_and_tamper_detection(self):
        mgr, delete, _, _ = make()
        d = denied(delete, actor="a", path="/prod/x")
        a = mgr.file_appeal(d.id, "g", {"ticket": "OK"})
        log = mgr.store.audit
        self.assertTrue(log.verify())
        events = [e["event"] for e in log.for_appeal(a.id)]
        self.assertEqual(events, ["filed", "reviewed", "overturned"])
        log.entries[1]["data"]["grounds"] = "edited later"
        self.assertFalse(log.verify())

    def test_hooks_receive_events_and_broken_hook_is_ignored(self):
        mgr, delete, _, _ = make()
        got = []
        mgr.on_event(lambda e, d: got.append(e))
        mgr.on_event(lambda e, d: 1 / 0)
        d = denied(delete, actor="a", path="/prod/x")
        mgr.file_appeal(d.id, "g", {"ticket": "BAD"})
        self.assertEqual(got, ["denied", "filed", "reviewed", "upheld"])

    def test_json_store_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            mgr = AppealManager([ticket_rules()], store=JsonFileStore(path))
            d = mgr.record_denial("del", "a", "p", "r", params={"path": "/prod/x"})
            a = mgr.file_appeal(d.id, "g", {"ticket": "OK"})
            p = mgr.record_denial("del", "a", "p", "r", params={"path": "/prod/y"})
            pend = mgr.file_appeal(p.id, "g")
            with open(path, encoding="utf-8") as fh:
                self.assertIn("appeals", json.load(fh))

            mgr2 = AppealManager([ticket_rules()], store=JsonFileStore(path))
            a2 = mgr2.get_appeal(a.id)
            self.assertEqual(a2.status, AppealStatus.OVERTURNED)
            self.assertEqual(a2.reviews[0].verdict, Verdict.OVERTURN)
            self.assertTrue(mgr2.store.audit.verify())
            self.assertIsNotNone(mgr2.find_grant("del", "a", {"path": "/prod/x"}))
            self.assertEqual([x.id for x in mgr2.pending()], [pend.id])
            mgr2.resolve(pend.id, Verdict.UPHOLD, "lead", "no")
            self.assertTrue(mgr2.store.audit.verify())


class DemoTest(unittest.TestCase):
    def test_demo_runs(self):
        import demo_app

        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = demo_app.main(["--store", os.path.join(tmp, "s.json")])
        text = out.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("chain valid: True", text)
        self.assertIn("refused: appeal limit reached", text)
        self.assertIn("-> pending_human", text)


if __name__ == "__main__":
    unittest.main()
