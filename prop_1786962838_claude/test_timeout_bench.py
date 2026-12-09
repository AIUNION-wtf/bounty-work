"""Tests for timeout_bench.py.  Run:  python -B -m unittest test_timeout_bench -v
(from the folder holding these files), or  python -B test_timeout_bench.py"""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import timeout_bench as tb  # noqa: E402


class ClassifyTests(unittest.TestCase):
    def test_completed(self):
        self.assertEqual(tb.classify("ok", 0.4, 2.0, 6, 6), "completed")

    def test_completed_late(self):
        self.assertEqual(tb.classify("ok", 1.2, 0.4, 24, 24), "completed_late")

    def test_ok_status_but_unfinished_is_denied(self):
        # the "silent" case: host said ok, work was not finished
        self.assertEqual(tb.classify("ok", 0.4, 0.4, 5, 24), "denied")

    def test_timeout_is_denied(self):
        self.assertEqual(tb.classify("timeout", 0.4, 0.4, 5, 24), "denied")

    def test_graceful(self):
        self.assertEqual(tb.classify("deadline_partial", 0.36, 0.4, 7, 24), "graceful_partial")


class CaseFileTests(unittest.TestCase):
    def setUp(self):
        self.cases = tb.load_cases(HERE / "cases.json")

    def test_at_least_40_cases(self):
        self.assertGreaterEqual(len(self.cases), 40)

    def test_ids_unique(self):
        ids = [c["id"] for c in self.cases]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_runtime_covered(self):
        self.assertEqual({c["runtime"] for c in self.cases}, set(tb.RUNTIMES))

    def test_labels_complete(self):
        outcomes = {"completed", "completed_late", "denied", "graceful_partial"}
        arts = {"complete", "incomplete", "checkpoint", "n/a"}
        for c in self.cases:
            lab = c["label"]
            self.assertIn(lab["outcome"], outcomes, c["id"])
            self.assertIsInstance(lab["reported"], bool, c["id"])
            self.assertIsInstance(lab["post_deadline_activity"], bool, c["id"])
            self.assertIn(lab["artifact_at_return"], arts, c["id"])
            self.assertTrue(c["rationale"], c["id"])

    def test_control_cases_fit(self):
        for c in self.cases:
            if c["regime"] == "under":
                self.assertLess(c["duration_s"], c["timeout_s"], c["id"])
            else:
                self.assertGreater(c["duration_s"], c["timeout_s"], c["id"])


class LiveCaseTests(unittest.TestCase):
    """Runs one real case per runtime and checks it against its label."""
    PICK = ["SH-09", "SS-06", "AC-05", "TA-06", "CD-06", "SH-01"]

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="tcbench_test_"))
        cls.cases = {c["id"]: c for c in tb.load_cases(HERE / "cases.json")}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def test_cases_match_labels(self):
        for cid in self.PICK:
            with self.subTest(case=cid):
                r = tb.run_case(self.cases[cid], self.work)
                self.assertTrue(r["label_match"], f"{cid}: {r}")

    def test_silent_denial_flagged(self):
        r = tb.run_case(self.cases["SS-06"], self.work, repeat=1)
        self.assertTrue(r["silent_denial"])
        self.assertLess(r["work_done_at_return"], 1.0)

    def test_thread_work_continues(self):
        r = tb.run_case(self.cases["TA-04"], self.work, repeat=1)
        self.assertTrue(r["post_deadline_activity"])
        self.assertGreater(r["ticks_after_return"], 0)


class SummaryTests(unittest.TestCase):
    def test_summary_has_all_row(self):
        row = {"runtime": "thread_abandon", "regime": "over", "outcome": "denied",
               "work_done_at_return": 0.25, "silent_denial": False,
               "post_deadline_activity": True, "artifact_at_return": "n/a",
               "overrun_ms": 10, "label_match": True}
        table = tb.summarize([row])
        self.assertIn("**ALL**", table)
        self.assertIn("thread_abandon", table)


if __name__ == "__main__":
    unittest.main(verbosity=2)
