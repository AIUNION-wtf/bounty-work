"""Tests for bench.py. Run: python -B test_bench.py   (set ACTL_FAST=1 to skip the full reproduction test)"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bench  # noqa: E402
from bench import Mention, Trace, Turn  # noqa: E402

SAMPLE = [bench.make_trace(i) for i in range(6)]


def toy_trace():
    """Three 10-token turns; port of svc-a-1 is 1111 in turn 0 and updated to 2222 in turn 2.
    svc-a-1 is owned by team-x (turn 1)."""
    turns = [Turn("tool", "", [(0, 0)] * 10) for _ in range(3)]
    ms = [Mention(("port", "svc-a-1"), "1111", 0, 2, 5),
          Mention(("owner", "svc-a-1"), "team-x", 1, 0, 4),
          Mention(("port", "svc-a-1"), "2222", 2, 2, 5)]
    by_key = {}
    for m in ms:
        by_key.setdefault(m.key, []).append(m)
    return Trace(0, turns, ms, by_key, [2], ["svc-a-1"], {"svc-a-1": "team-x"}, "svc-a-1")


class TraceTests(unittest.TestCase):
    def test_deterministic(self):
        a, b = bench.make_trace(3), bench.make_trace(3)
        self.assertEqual([t.text for t in a.turns], [t.text for t in b.turns])
        self.assertNotEqual(a.turns[1].text, bench.make_trace(4).turns[1].text)

    def test_every_mention_is_its_own_template_match(self):
        """Each recorded fact span, read back from the text, matches a template for that key and value."""
        for tr in SAMPLE:
            for m in tr.mentions:
                t = tr.turns[m.turn]
                s = t.text[t.spans[m.t0][0]:t.spans[m.t1 - 1][1]]
                hits = [rx.fullmatch(s) for kind, rx in bench.TEXT_PATTERNS if kind == m.key[0]]
                hit = next(h for h in hits if h)
                self.assertEqual(hit.group("v"), m.value)
                self.assertEqual(hit.groupdict().get("s") or "", m.key[1])

    def test_trace_shape(self):
        for tr in SAMPLE:
            self.assertEqual(tr.turns[0].role, "system")
            self.assertEqual(tr.turns[1].role, "user")
            self.assertEqual(len(tr.step_end_turn), bench.STEPS)
            keys = set(tr.by_key)
            for s in tr.services:
                for a in bench.ATTRS:
                    self.assertIn((a, s), keys)
            for k in ("goal_target", "goal_region", "goal_deadline", "batch", "tag"):
                self.assertIn((k, ""), keys)
            self.assertEqual({("rule", r) for r in "123"}, {k for k in keys if k[0] == "rule"})
            total = sum(len(t.spans) for t in tr.turns)
            self.assertTrue(15000 < total < 35000, total)

    def test_checkpoints_are_increasing(self):
        tr = SAMPLE[0]
        cps = [bench.checkpoint_turn(tr, c) for c in bench.CHECKPOINTS]
        self.assertEqual(cps, sorted(set(cps)))
        self.assertEqual(cps[-1], len(tr.turns) - 1)


class PolicyTests(unittest.TestCase):
    def cells(self):
        for tr in SAMPLE[:3]:
            for cp in bench.CHECKPOINTS:
                cpt = bench.checkpoint_turn(tr, cp)
                for w in bench.WINDOWS:
                    yield tr, cpt, w

    def test_budget_respected(self):
        for tr, cpt, w in self.cells():
            for p in bench.POLICIES[1:]:
                self.assertLessEqual(bench.items_cost(bench.apply_policy(tr, cpt, p, w)), w)

    def test_items_are_valid_and_ordered(self):
        for tr, cpt, w in self.cells():
            for p in bench.POLICIES:
                items = bench.apply_policy(tr, cpt, p, w)
                self.assertEqual(items, sorted(items, key=lambda x: (x[0], x[1])))
                for t, a, b, m in items:
                    self.assertTrue(0 <= t <= cpt)
                    self.assertTrue(0 <= a <= b <= len(tr.turns[t].spans))
                    if m:
                        self.assertEqual(tr.turns[t].role, "tool")

    def test_sliding_keeps_newest_and_drops_system_when_tight(self):
        tr = SAMPLE[0]
        cpt = bench.checkpoint_turn(tr, 1.0)
        items = bench.apply_policy(tr, cpt, "sliding_window", 4096)
        self.assertEqual(items[-1][0], cpt)
        self.assertNotIn(0, [i[0] for i in items])

    def test_pinned_keeps_system_and_task(self):
        for tr, cpt, w in self.cells():
            items = bench.apply_policy(tr, cpt, "pinned_sliding", w)
            self.assertEqual(items[0], (0, 0, len(tr.turns[0].spans), False))
            self.assertEqual(items[1], (1, 0, len(tr.turns[1].spans), False))

    def test_head_tail_keeps_both_ends(self):
        for tr, cpt, w in self.cells():
            items = bench.apply_policy(tr, cpt, "head_tail", w)
            self.assertEqual((items[0][0], items[0][1]), (0, 0))
            self.assertEqual((items[-1][0], items[-1][2]), (cpt, len(tr.turns[cpt].spans)))

    def test_observation_masking_spares_recent_tool_outputs(self):
        for tr, cpt, w in self.cells():
            items = bench.apply_policy(tr, cpt, "observation_masking", w)
            tools = [i for i in range(cpt + 1) if tr.turns[i].role == "tool"]
            masked = {t for t, a, b, m in items if m}
            self.assertFalse(masked & set(tools[-bench.KEEP_RECENT_OBS:]))

    def test_larger_window_keeps_superset_for_sliding_policies(self):
        """For sliding_window and pinned_sliding, every fact that survives at window W also survives at 2W."""
        for tr in SAMPLE[:3]:
            for cp in bench.CHECKPOINTS:
                cpt = bench.checkpoint_turn(tr, cp)
                for p in ("sliding_window", "pinned_sliding"):
                    prev = None
                    for w in bench.WINDOWS:
                        res = bench.evaluate(tr, cpt, bench.apply_policy(tr, cpt, p, w))
                        ok = {k for k, v in res.items() if v[0] != "missing"}
                        if prev is not None:
                            self.assertTrue(prev <= ok, (p, w))
                        prev = ok


class ReaderTests(unittest.TestCase):
    def test_outcomes(self):
        tr = toy_trace()
        port = ("port", "svc-a-1")
        full = [(0, 0, 10, False), (1, 0, 10, False), (2, 0, 10, False)]
        self.assertEqual(bench.evaluate(tr, 2, full)[port], ("correct", "2222", "2222"))
        self.assertEqual(bench.evaluate(tr, 2, [(0, 0, 10, False)])[port], ("stale", "2222", "1111"))
        self.assertEqual(bench.evaluate(tr, 2, [(1, 0, 10, False)])[port], ("missing", "2222", None))
        # the newest mention is cut in half, the older one survives: stale
        cut = [(0, 0, 10, False), (2, 3, 10, False)]
        self.assertEqual(bench.evaluate(tr, 2, cut)[port][0], "stale")
        # a masked turn carries no information
        masked = [(0, 0, 10, False), (2, 0, 10, True)]
        self.assertEqual(bench.evaluate(tr, 2, masked)[port][0], "stale")
        # before the update, the old value is the truth
        self.assertEqual(bench.evaluate(tr, 1, full[:2])[port], ("correct", "1111", "1111"))

    def test_multihop(self):
        tr = toy_trace()
        hop = ("hop", "team-x")
        full = [(0, 0, 10, False), (1, 0, 10, False), (2, 0, 10, False)]
        self.assertEqual(bench.evaluate(tr, 2, full)[hop][0], "correct")
        self.assertEqual(bench.evaluate(tr, 2, [(0, 0, 10, False), (2, 0, 10, False)])[hop][0], "missing")
        self.assertEqual(bench.evaluate(tr, 2, [(0, 0, 10, False), (1, 0, 10, False)])[hop][0], "stale")

    def test_text_reader_agrees_with_structural_reader(self):
        """Parse the rendered truncated text with regexes only; it must give the same answers."""
        n = 0
        for tr in SAMPLE:
            for cp in bench.CHECKPOINTS:
                cpt = bench.checkpoint_turn(tr, cp)
                for p in bench.POLICIES:
                    for w in bench.WINDOWS:
                        items = bench.apply_policy(tr, cpt, p, w)
                        res = bench.evaluate(tr, cpt, items)
                        tv = bench.text_reader(bench.context_messages(tr, items))
                        for k, (out, truth, ans) in res.items():
                            if k[0] != "hop":
                                self.assertEqual(tv.get(k), ans, (tr.index, cp, p, w, k))
                                n += 1
        self.assertGreater(n, 10000)

    def test_control_is_perfect(self):
        for tr in SAMPLE:
            for cp in bench.CHECKPOINTS:
                cpt = bench.checkpoint_turn(tr, cp)
                res = bench.evaluate(tr, cpt, bench.apply_policy(tr, cpt, "full", 1024))
                self.assertTrue(all(v[0] == "correct" for v in res.values()))


class ExportScoreTests(unittest.TestCase):
    def test_export_has_no_answers(self):
        rows = list(bench.export_rows(1, ["head_tail"], [2048], [1.0]))
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["id"], "0:head_tail:2048:1.0")
        tr = SAMPLE[0]
        q_text = json.dumps(r["questions"])
        for m in tr.mentions:
            if m.key[0] in ("port", "version", "rule", "tag"):
                self.assertNotIn(m.value, q_text)
        self.assertTrue(all("UNKNOWN" in q["question"] for q in r["questions"]))

    def answers(self, policy, w, cp, fn):
        tr = SAMPLE[0]
        cpt = bench.checkpoint_turn(tr, cp)
        res = bench.evaluate(tr, cpt, bench.apply_policy(tr, cpt, policy, w))
        cid = "0:%s:%d:%s" % (policy, w, cp)
        lines = [json.dumps({"id": cid, "qid": bench.qid(k), "answer": fn(v)}) for k, v in res.items()]
        return res, bench.score_lines(lines)[0]

    def test_scoring_an_ideal_reader_reproduces_the_ceiling(self):
        res, rep = self.answers("head_tail", 2048, 1.0, lambda v: v[2] if v[2] else "UNKNOWN")
        n = len(res)
        self.assertEqual(rep["questions"], n)
        self.assertEqual(rep["accuracy"], rep["ideal_reader_accuracy"])
        self.assertEqual(rep["stale_rate"], round(sum(v[0] == "stale" for v in res.values()) / n, 4))
        self.assertEqual(rep["unknown_rate"], round(sum(v[0] == "missing" for v in res.values()) / n, 4))
        self.assertEqual(rep["wrong_rate"], 0.0)

    def test_scoring_classes(self):
        self.assertEqual(bench.classify_answer("Port 2222.", "2222", ["1111"]), "correct")
        self.assertEqual(bench.classify_answer("1111", "2222", ["1111"]), "stale")
        self.assertEqual(bench.classify_answer("UNKNOWN", "2222", ["1111"]), "missing")
        self.assertEqual(bench.classify_answer("3333", "2222", ["1111"]), "wrong")
        self.assertEqual(bench.classify_answer("v2.4.10", "v2.4.1", []), "wrong")


class ReproductionTest(unittest.TestCase):
    @unittest.skipIf(os.environ.get("ACTL_FAST"), "ACTL_FAST set")
    def test_results_json_reproduces_exactly(self):
        path = os.path.join(HERE, "results.json")
        with open(path, encoding="utf-8") as f:
            old = f.read()
        self.assertEqual(bench.dumps(bench.run(json.loads(old)["config"]["traces"])), old)


if __name__ == "__main__":
    unittest.main(verbosity=2)
