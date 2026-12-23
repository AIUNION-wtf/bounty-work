"""Test suite for override_detect. Run: python -m unittest test_override_detect -v"""
import contextlib
import io
import json
import os
import signal
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import override_detect as od  # noqa: E402
from override_detect import Decision, OverrideKind  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.path = os.path.join(self.dir, "overrides.log")

    def tearDown(self):
        self._tmp.cleanup()

    def lines(self):
        with open(self.path, encoding="utf-8") as fh:
            return fh.readlines()

    def write_lines(self, lines):
        with open(self.path, "w", encoding="utf-8", newline="\n") as fh:
            fh.writelines(lines)


class EventModelTests(unittest.TestCase):
    def test_requires_actor_and_agent(self):
        with self.assertRaises(ValueError):
            od.OverrideEvent(kind="halt", actor="  ", agent_id="a")
        with self.assertRaises(ValueError):
            od.OverrideEvent(kind="halt", actor="alice", agent_id="")

    def test_default_severity_and_kind_coercion(self):
        e = od.OverrideEvent(kind="halt", actor="alice", agent_id="a")
        self.assertIs(e.kind, OverrideKind.HALT)
        self.assertEqual(e.severity, "high")
        self.assertEqual(e.to_dict()["kind"], "halt")
        with self.assertRaises(ValueError):
            od.OverrideEvent(kind="not-a-kind", actor="alice", agent_id="a")


class LogTests(TempDirCase):
    def _fill(self, n=5, key=None):
        log = od.OverrideLog(self.path, hmac_key=key)
        mon = od.OverrideMonitor("agent-1", log=log)
        for i in range(n):
            mon.advance()
            mon.record(OverrideKind.PAUSE if i % 2 == 0 else OverrideKind.RESUME, f"user{i}",
                       reason=f"r{i}")
        return log

    def test_valid_chain_verifies(self):
        log = self._fill()
        res = od.verify_log(self.path)
        self.assertTrue(res.ok, res.errors)
        self.assertEqual(res.records, 5)
        self.assertEqual(res.head_hash, log.head_hash)
        self.assertTrue(od.verify_log(self.path, expected_head=log.head_hash).ok)

    def test_edited_record_detected(self):
        self._fill()
        lines = self.lines()
        rec = json.loads(lines[2])
        rec["actor"] = "someone-else"
        lines[2] = json.dumps(rec) + "\n"
        self.write_lines(lines)
        res = od.verify_log(self.path)
        self.assertFalse(res.ok)
        self.assertTrue(any("line 3: hash mismatch" in e for e in res.errors), res.errors)

    def test_edit_with_recomputed_hash_breaks_next_link(self):
        self._fill()
        lines = self.lines()
        rec = json.loads(lines[1])
        rec["reason"] = "forged"
        rec["hash"] = od._record_hash(rec, None)
        lines[1] = json.dumps(rec) + "\n"
        self.write_lines(lines)
        res = od.verify_log(self.path)
        self.assertFalse(res.ok)
        self.assertTrue(any("line 3: prev_hash" in e for e in res.errors), res.errors)

    def test_deleted_record_detected(self):
        self._fill()
        lines = self.lines()
        del lines[1]
        self.write_lines(lines)
        res = od.verify_log(self.path)
        self.assertFalse(res.ok)
        self.assertTrue(any("seq" in e for e in res.errors))

    def test_reordered_records_detected(self):
        self._fill()
        lines = self.lines()
        lines[1], lines[2] = lines[2], lines[1]
        self.write_lines(lines)
        self.assertFalse(od.verify_log(self.path).ok)

    def test_truncation_needs_anchor(self):
        log = self._fill()
        head = log.head_hash
        self.write_lines(self.lines()[:-1])
        self.assertTrue(od.verify_log(self.path).ok)  # documented limitation
        res = od.verify_log(self.path, expected_head=head)
        self.assertFalse(res.ok)
        self.assertIn("truncated", res.errors[-1])

    def test_hmac_key_required_to_verify(self):
        self._fill(key="s3cret")
        self.assertTrue(od.verify_log(self.path, hmac_key="s3cret").ok)
        self.assertFalse(od.verify_log(self.path, hmac_key="wrong").ok)
        self.assertFalse(od.verify_log(self.path).ok)

    def test_invalid_json_line_reported(self):
        self._fill(2)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write("{not json\n")
        res = od.verify_log(self.path)
        self.assertFalse(res.ok)
        self.assertTrue(any("not valid JSON" in e for e in res.errors))

    def test_resume_chain_across_instances(self):
        self._fill(3)
        log2 = od.OverrideLog(self.path)
        self.assertEqual(log2.count, 3)
        od.OverrideMonitor("agent-2", log=log2).record("halt", "ops")
        res = od.verify_log(self.path)
        self.assertTrue(res.ok, res.errors)
        self.assertEqual(res.records, 4)

    def test_resume_refuses_corrupt_tail(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("garbage\n")
        with self.assertRaises(od.LogIntegrityError):
            od.OverrideLog(self.path)

    def test_non_json_payload_round_trips(self):
        log = od.OverrideLog(self.path)
        mon = od.OverrideMonitor("a", log=log)
        mon.record("other", "alice", metadata={"obj": object(), "when": {1, 2}.__class__})
        self.assertTrue(od.verify_log(self.path).ok)

    def test_concurrent_appends_keep_chain_valid(self):
        log = od.OverrideLog(self.path)
        mon = od.OverrideMonitor("a", log=log)

        def work(i):
            for j in range(50):
                mon.record("pause", f"t{i}", reason=str(j))

        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        res = od.verify_log(self.path)
        self.assertTrue(res.ok, res.errors[:3])
        self.assertEqual(res.records, 400)


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.mon = od.OverrideMonitor("agent")

    def test_classify(self):
        p = {"tool": "send", "kwargs": {"to": "a"}}
        self.assertIsNone(od.classify_decision(p, {"tool": "send", "kwargs": {"to": "a"}}))
        self.assertIs(od.classify_decision(p, None), OverrideKind.VETO)
        self.assertIs(od.classify_decision(p, {"tool": "send", "kwargs": {"to": "b"}}), OverrideKind.MODIFY)
        self.assertIs(od.classify_decision(p, {"tool": "draft", "kwargs": {"to": "a"}}),
                      OverrideKind.SUBSTITUTE)
        self.assertIs(od.classify_decision({"x": 1}, {"x": 2}), OverrideKind.MODIFY)
        self.assertIs(od.classify_decision("rm -rf /tmp/x", "ls /tmp/x"), OverrideKind.SUBSTITUTE)

    def test_diff_values(self):
        d = od.diff_values({"a": 1, "b": {"c": [1, 2]}, "z": 0}, {"a": 1, "b": {"c": [1, 3]}, "n": 5})
        paths = {(x["path"], x["op"]) for x in d}
        self.assertEqual(paths, {("b.c[1]", "changed"), ("z", "removed"), ("n", "added")})

    def test_gate_approve_logs_nothing(self):
        p = {"tool": "read", "args": []}
        out = self.mon.gate(p, Decision.approve("alice"))
        self.assertEqual(out, p)
        self.assertIsNot(out, p)
        self.assertEqual(self.mon.events, [])

    def test_gate_veto_modify_substitute(self):
        p = {"tool": "send", "kwargs": {"to": "all"}}
        self.assertIsNone(self.mon.gate(p, Decision.veto("alice", "no")))
        self.mon.gate(p, Decision.replace("bob", {"tool": "send", "kwargs": {"to": "team"}}))
        self.mon.gate(p, Decision.replace("bob", {"tool": "draft", "kwargs": {"to": "all"}}))
        kinds = [e.kind for e in self.mon.events]
        self.assertEqual(kinds, [OverrideKind.VETO, OverrideKind.MODIFY, OverrideKind.SUBSTITUTE])
        mod = self.mon.events[1]
        self.assertEqual(mod.diff, [{"path": "kwargs.to", "op": "changed", "before": "all", "after": "team"}])
        self.assertEqual(mod.actor, "bob")
        self.assertEqual(mod.detector, "review_gate")

    def test_review_requires_decision(self):
        with self.assertRaises(TypeError):
            self.mon.review({"tool": "x"}, lambda p: True)

    def test_guard_decorator(self):
        calls = []
        answers = iter([
            Decision.approve("alice"),
            Decision.replace("alice", {"tool": "transfer", "args": [10], "kwargs": {}}, "cap amount"),
            Decision.veto("alice", "stop"),
            Decision.replace("alice", {"tool": "notify", "args": [], "kwargs": {}}),
        ])

        @self.mon.guard(lambda proposed: next(answers))
        def transfer(amount):
            calls.append(amount)
            return amount

        self.assertEqual(transfer(5), 5)
        self.assertEqual(transfer(5000), 10)
        with self.assertRaises(od.ActionVetoed) as cm:
            transfer(7)
        self.assertIs(cm.exception.event.kind, OverrideKind.VETO)
        with self.assertRaises(od.ActionSubstituted) as cm:
            transfer(8)
        self.assertEqual(cm.exception.event.applied["tool"], "notify")
        self.assertEqual(calls, [5, 10])
        self.assertEqual([e.kind for e in self.mon.events],
                         [OverrideKind.MODIFY, OverrideKind.VETO, OverrideKind.SUBSTITUTE])


class RuntimeDetectorTests(TempDirCase):
    def test_keyboard_interrupt_logged_as_halt(self):
        mon = od.OverrideMonitor("agent", log=self.path)
        with self.assertRaises(KeyboardInterrupt):
            with mon.capture_interrupts(actor="dave"):
                raise KeyboardInterrupt
        self.assertTrue(mon.halted)
        self.assertEqual(mon.events[0].detector, "keyboard_interrupt")
        with mon.capture_interrupts(reraise=False):
            raise KeyboardInterrupt
        self.assertEqual(len(mon.events), 2)
        self.assertTrue(od.verify_log(self.path).ok)

    def test_signal_handler_logs_then_exits(self):
        mon = od.OverrideMonitor("agent")
        previous = mon.install_signal_handlers((signal.SIGTERM,), actor="orchestrator")
        try:
            handler = signal.getsignal(signal.SIGTERM)
            with self.assertRaises(SystemExit):
                handler(signal.SIGTERM, None)
        finally:
            for s, h in previous.items():
                signal.signal(s, h)
        self.assertEqual(mon.events[0].kind, OverrideKind.HALT)
        self.assertEqual(mon.events[0].metadata["signal"], int(signal.SIGTERM))

    def test_signal_handler_chains_previous_callable(self):
        seen = []
        old = signal.signal(signal.SIGTERM, lambda s, f: seen.append(s))
        try:
            mon = od.OverrideMonitor("agent")
            mon.install_signal_handlers((signal.SIGTERM,))
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        finally:
            signal.signal(signal.SIGTERM, old)
        self.assertEqual(seen, [signal.SIGTERM])
        self.assertEqual(len(mon.events), 1)

    def test_control_channel_updates_state(self):
        mon = od.OverrideMonitor("agent")
        ch = od.ControlChannel()
        self.assertEqual(mon.poll(ch), [])
        ch.send("pause", "bob", reason="look")
        mon.poll(ch)
        self.assertTrue(mon.paused)
        ch.send("resume", "bob")
        ch.send("halt", "bob", reason="enough")
        evs = mon.poll(ch)
        self.assertEqual([e.kind for e in evs], [OverrideKind.RESUME, OverrideKind.HALT])
        self.assertFalse(mon.paused)
        self.assertTrue(mon.halted)
        self.assertTrue(evs[0].detector.startswith("control_channel"))
        with self.assertRaises(ValueError):
            ch.send("explode", "bob")

    def test_control_channel_thread_safe(self):
        mon = od.OverrideMonitor("agent")
        ch = od.ControlChannel()
        ts = [threading.Thread(target=lambda: [ch.send("pause", "x") for _ in range(100)]) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(len(mon.poll(ch)), 400)

    def test_file_control_channel_incremental(self):
        inbox = os.path.join(self.dir, "inbox.jsonl")
        ch = od.FileControlChannel(inbox)
        self.assertEqual(ch.drain(), [])
        od.FileControlChannel.send_to(inbox, "goal_change", "carol", {"goal": "new"}, "re-scope")
        mon = od.OverrideMonitor("agent")
        evs = mon.poll(ch)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].applied, {"goal": "new"})
        self.assertEqual(mon.poll(ch), [])  # nothing re-read
        with open(inbox, "a", encoding="utf-8") as fh:
            fh.write('{"kind": "halt", "actor": "x"')  # partial line, no newline yet
        self.assertEqual(ch.drain(), [])
        with open(inbox, "a", encoding="utf-8") as fh:
            fh.write('}\nthis is not json\n')
        cmds = ch.drain()
        self.assertEqual([c.kind for c in cmds], ["halt", "other"])
        self.assertIn("malformed", cmds[1].reason)

    def test_file_channel_start_at_end(self):
        inbox = os.path.join(self.dir, "inbox.jsonl")
        od.FileControlChannel.send_to(inbox, "halt", "old")
        ch = od.FileControlChannel(inbox, start_at_end=True)
        self.assertEqual(ch.drain(), [])

    def test_manual_control(self):
        mon = od.OverrideMonitor("agent")
        with self.assertRaises(RuntimeError):
            with mon.manual_control("carol", "takeover"):
                self.assertTrue(mon.manual)
                raise RuntimeError("boom")
        self.assertFalse(mon.manual)
        self.assertEqual([e.kind for e in mon.events], [OverrideKind.TAKEOVER, OverrideKind.RESUME])
        self.assertIn("duration_seconds", mon.events[1].metadata)

    def test_state_watcher(self):
        mon = od.OverrideMonitor("agent")
        w = od.StateWatcher(mon, {"goal": "a", "allowed_tools": ["x", "y"], "temp": 1, "cache": 1},
                            ignore_keys=("cache",))
        self.assertEqual(w.check({"goal": "a", "allowed_tools": ["x", "y"], "temp": 1, "cache": 9}), [])
        evs = w.check({"goal": "b", "allowed_tools": ["x"], "temp": 0, "cache": 9}, actor="carol")
        self.assertEqual({e.kind for e in evs},
                         {OverrideKind.GOAL_CHANGE, OverrideKind.PERMISSION_CHANGE, OverrideKind.PARAMETER_CHANGE})
        self.assertTrue(all(e.actor == "carol" and e.detector == "state_watcher" for e in evs))
        w.accept({"goal": "c", "allowed_tools": ["x"], "temp": 0})  # agent's own change
        self.assertEqual(w.check({"goal": "c", "allowed_tools": ["x"], "temp": 0}), [])
        unattributed = w.check({"goal": "d", "allowed_tools": ["x"], "temp": 0})
        self.assertEqual(unattributed[0].actor, "unattributed")

    def test_listeners_called_and_isolated(self):
        seen = []

        def bad(e):
            raise RuntimeError("listener bug")

        mon = od.OverrideMonitor("agent", listeners=[bad, seen.append])
        with self.assertLogs("override_detect", level="ERROR"):
            mon.record("halt", "alice")
        self.assertEqual(len(seen), 1)

    def test_steps_and_session(self):
        mon = od.OverrideMonitor("agent", session_id="s1")
        mon.advance(3)
        e = mon.record("veto", "a")
        self.assertEqual((e.step, e.session_id, e.agent_id), (3, "s1", "agent"))


class SummaryAndCliTests(TempDirCase):
    def test_demo_and_summary(self):
        log = od.run_demo(self.path)
        res = od.verify_log(self.path)
        self.assertTrue(res.ok, res.errors)
        self.assertEqual(res.records, log.count)
        s = od.summarize(self.path)
        self.assertEqual(s["total"], log.count)
        for k in ("modify", "veto", "substitute", "pause", "resume", "goal_change",
                  "permission_change", "parameter_change", "takeover", "rollback", "halt"):
            self.assertIn(k, s["by_kind"], k)
        self.assertIn("demo-agent", s["paused_seconds"])
        self.assertEqual(s["still_paused_or_halted"], ["demo-agent"])  # ends with a halt

    def _cli(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = od.main(list(args))
        return code, buf.getvalue()

    def test_cli_verify_exit_codes(self):
        self._cli("demo", self.path)
        code, out = self._cli("verify", self.path)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])
        lines = self.lines()
        self.write_lines(lines[:2] + lines[3:])
        code, out = self._cli("verify", self.path)
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

    def test_cli_verify_with_key_env(self):
        od.OverrideMonitor("a", log=od.OverrideLog(self.path, hmac_key="k1")).record("halt", "x")
        os.environ["OD_TEST_KEY"] = "k1"
        try:
            self.assertEqual(self._cli("verify", self.path, "--key-env", "OD_TEST_KEY")[0], 0)
            os.environ["OD_TEST_KEY"] = "k2"
            self.assertEqual(self._cli("verify", self.path, "--key-env", "OD_TEST_KEY")[0], 1)
        finally:
            del os.environ["OD_TEST_KEY"]

    def test_cli_summary_tail_send(self):
        self._cli("demo", self.path)
        code, out = self._cli("summary", self.path)
        self.assertEqual(code, 0)
        self.assertIn("by_kind", json.loads(out))
        code, out = self._cli("tail", self.path, "-n", "2")
        self.assertEqual(len(out.strip().splitlines()), 2)
        inbox = os.path.join(self.dir, "inbox.jsonl")
        code, _ = self._cli("send", inbox, "--kind", "pause", "--actor", "eve", "--payload", '{"x": 1}')
        self.assertEqual(code, 0)
        cmds = od.FileControlChannel(inbox).drain()
        self.assertEqual((cmds[0].kind, cmds[0].actor, cmds[0].payload), ("pause", "eve", {"x": 1}))


class ShippedSampleLogTests(unittest.TestCase):
    def test_example_log_verifies(self):
        sample = os.path.join(HERE, "example_override_log.txt")
        if not os.path.exists(sample):
            self.skipTest("sample log not present")
        res = od.verify_log(sample)
        self.assertTrue(res.ok, res.errors)
        self.assertGreaterEqual(res.records, 10)


if __name__ == "__main__":
    unittest.main()
