"""Tests for suspend_signal.py. Run: python -B -m unittest test_suspend_signal -v
(from the folder holding both files), or python -B test_suspend_signal.py."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import suspend_signal as ss  # noqa: E402

SAMPLES = os.path.join(HERE, "samples.json")
with open(SAMPLES, encoding="utf-8") as _fh:
    DATA = json.load(_fh)
KEY = DATA["demo_key"].encode("utf-8")

BASIC = ("ASSR/1 SUSPEND id=s-1 agent=agent:a issuer=op:o "
         "ts=2027-01-02T10:00:00Z reason=MAINT until=2027-01-02T11:00:00Z "
         "grace=60 appeal=https://example.org/a")


def by_name(group, name):
    for item in DATA[group]:
        if item["name"] == name:
            return item["notice"]
    raise KeyError(name)


class ParseTests(unittest.TestCase):
    def test_compact_fields_and_types(self):
        s = ss.parse_compact(BASIC)
        self.assertEqual(s.type, "SUSPEND")
        self.assertEqual(s["agent"], "agent:a")
        self.assertEqual(s["grace"], 60)
        self.assertIsInstance(s["grace"], int)

    def test_percent_decoding_of_note(self):
        s = ss.parse(by_name("valid", "suspend-maintenance"))
        self.assertEqual(s["note"], "Scheduled database migration")

    def test_round_trip_compact_json_compact(self):
        for item in DATA["valid"]:
            s = ss.parse(item["notice"])
            again = ss.parse_json(s.to_json())
            self.assertEqual(s, again, item["name"])
            self.assertEqual(ss.parse_compact(again.to_compact()), s, item["name"])

    def test_compact_output_is_canonical_order(self):
        s = ss.parse_compact("ASSR/1 RESUME ref=s-1 reason=COMPLETE ts=2027-01-02T10:00:00Z "
                             "issuer=o agent=a id=r-1")
        self.assertEqual(s.to_compact(),
                         "ASSR/1 RESUME id=r-1 agent=a issuer=o ts=2027-01-02T10:00:00Z "
                         "reason=COMPLETE ref=s-1")

    def test_auto_detect_json_string(self):
        s = ss.parse(json.dumps(by_name("valid", "suspend-json-form")))
        self.assertEqual(s["id"], "s-2001")

    def test_parse_errors(self):
        for bad in ["", "ASSR/1", "ASSR/2 SUSPEND id=x", "ASSR/1 SHUTDOWN id=x",
                    "ASSR/1 SUSPEND id", "ASSR/1 SUSPEND id=a id=b",
                    "ASSR/1 SUSPEND Bad=1", "ASSR/1 SUSPEND grace=soon",
                    "ASSR/1 SUSPEND note=%FF", "ASSR/1 SUSPEND note=" + "x" * 1100]:
            with self.assertRaises(ss.ParseError, msg=bad):
                ss.parse_compact(bad)
        with self.assertRaises(ss.ParseError):
            ss.parse_json('{"v":"ASSR/1","type":"SUSPEND","grace":true}')
        with self.assertRaises(ss.ParseError):
            ss.parse_json("[1,2]")
        with self.assertRaises(ss.ParseError):
            ss.parse_json("{not json")


class ValidationTests(unittest.TestCase):
    def test_all_valid_samples_pass(self):
        for item in DATA["valid"]:
            res = ss.validate(ss.parse(item["notice"]), key=KEY)
            self.assertTrue(res.ok, "%s: %s" % (item["name"], res.errors))

    def test_all_invalid_samples_fail(self):
        for item in DATA["invalid"]:
            try:
                sig = ss.parse(item["notice"])
            except ss.ParseError:
                continue
            res = ss.validate(sig, key=KEY)
            self.assertFalse(res.ok, item["name"])

    def test_specific_error_messages(self):
        cases = {
            "missing-reason": "missing required field 'reason'",
            "reason-wrong-for-type": "not registered for RESUME",
            "bad-timestamp": "field 'ts'",
            "until-before-effective": "until must be later",
            "resume-without-ref": "missing required field 'ref'",
            "ack-not-from-agent": "ACK must be issued by the agent",
            "tampered-signed-suspend": "mac does not verify",
        }
        for name, text in cases.items():
            res = ss.validate(ss.parse(by_name("invalid", name)), key=KEY)
            self.assertTrue(any(text in e for e in res.errors),
                            "%s: %s" % (name, res.errors))

    def test_warnings_flag_abrupt_or_uncontestable_suspensions(self):
        s = ss.parse_compact("ASSR/1 SUSPEND id=s-1 agent=a issuer=o "
                             "ts=2027-01-02T10:00:00Z reason=POLICY state=discard")
        w = " | ".join(ss.validate(s).warnings)
        self.assertIn("abrupt", w)
        self.assertIn("no appeal channel", w)
        self.assertIn("discarded", w)
        self.assertIn("open-ended", w)

    def test_emergency_zero_grace_not_flagged_abrupt(self):
        res = ss.validate(ss.parse(by_name("valid", "emergency-no-grace")))
        self.assertFalse(any("abrupt" in w for w in res.warnings))

    def test_clean_suspend_has_no_warnings(self):
        self.assertEqual(ss.validate(ss.parse_compact(BASIC)).warnings, [])

    def test_extension_reason_and_field(self):
        res = ss.validate(ss.parse(by_name("valid", "extension-reason-code")))
        self.assertTrue(res.ok)
        self.assertEqual(res.warnings, [])
        s = ss.parse_compact(BASIC + " region=eu")
        self.assertTrue(any("unknown field" in w for w in ss.validate(s).warnings))

    def test_retroactive_warning(self):
        s = ss.parse_compact(BASIC + " effective=2027-01-02T09:00:00Z")
        self.assertTrue(any("retroactive" in w for w in ss.validate(s).warnings))

    def test_range_checks(self):
        s = ss.parse_compact(BASIC.replace("grace=60", "grace=999999"))
        self.assertFalse(ss.validate(s).ok)
        s = ss.parse_compact(BASIC.replace("appeal=https://example.org/a", "appeal=nowhere"))
        self.assertFalse(ss.validate(s).ok)
        s = ss.parse_compact(BASIC + " state=frozen")
        self.assertFalse(ss.validate(s).ok)

    def test_fractional_seconds_accepted(self):
        s = ss.parse_compact(BASIC.replace("10:00:00Z", "10:00:00.250Z"))
        self.assertTrue(ss.validate(s).ok)


class MacTests(unittest.TestCase):
    def test_sign_then_verify(self):
        s = ss.sign(ss.parse_compact(BASIC), KEY)
        self.assertTrue(ss.verify_mac(s, KEY))
        self.assertFalse(ss.verify_mac(s, b"other-key"))
        self.assertTrue(ss.validate(s, key=KEY).ok)

    def test_mac_independent_of_input_field_order(self):
        a = ss.parse_compact(BASIC)
        b = ss.parse_compact("ASSR/1 SUSPEND appeal=https://example.org/a grace=60 "
                             "until=2027-01-02T11:00:00Z reason=MAINT ts=2027-01-02T10:00:00Z "
                             "issuer=op:o agent=agent:a id=s-1")
        self.assertEqual(ss.compute_mac(a, KEY), ss.compute_mac(b, KEY))

    def test_sample_mac_is_real(self):
        s = ss.parse(by_name("valid", "signed-suspend"))
        self.assertTrue(ss.verify_mac(s, KEY))

    def test_require_mac(self):
        res = ss.validate(ss.parse_compact(BASIC), key=KEY, require_mac=True)
        self.assertIn("mac required but missing", res.errors)

    def test_unverified_mac_warns(self):
        s = ss.sign(ss.parse_compact(BASIC), KEY)
        self.assertTrue(any("not verified" in w for w in ss.validate(s).warnings))


class ScanTests(unittest.TestCase):
    def test_detects_embedded_notices(self):
        found = list(ss.scan_text("\n".join(DATA["log_excerpt"])))
        self.assertEqual([ln for ln, _ in found], [2, 3, 4, 5])
        kinds = [(s.type if isinstance(s, ss.Signal) else "error") for _, s in found]
        self.assertEqual(kinds, ["SUSPEND", "RESUME", "ACK", "error"])

    def test_no_false_positive(self):
        self.assertEqual(list(ss.scan_text("ASSR/10 nope\nplain text")), [])


class TrackerTests(unittest.TestCase):
    def replay(self, name, **kw):
        tr = ss.Tracker(**kw)
        entries = [tr.process(ss.parse(n)) for n in DATA["sequences"][name]]
        return tr, entries

    def test_maintenance_window(self):
        tr, e = self.replay("maintenance-window")
        self.assertEqual([x["event"] for x in e], ["stop", "ack", "extend", "start"])
        self.assertTrue(all(x["applied"] for x in e))
        self.assertEqual(e[0]["state_after"], ss.PENDING)       # effective 10:05
        self.assertEqual(e[0]["checkpoint_by"], "2027-01-02T10:07:00Z")
        self.assertEqual(e[2]["state_before"], ss.SUSPENDED)    # promoted by 11:50
        self.assertEqual(e[3]["state_after"], ss.RUNNING)
        self.assertEqual(e[3]["suspended_seconds"], 9600)       # 10:05 -> 12:45
        self.assertEqual(e[3]["anomalies"], [])                 # before extended until
        self.assertEqual(tr.state("agent:alpha-7"), ss.RUNNING)

    def test_pending_state_by_time(self):
        tr, _ = self.replay("cancelled-before-effect")
        self.assertEqual(tr.state("agent:zeta-4"), ss.RUNNING)
        tr2 = ss.Tracker()
        tr2.process(ss.parse(DATA["sequences"]["cancelled-before-effect"][0]))
        self.assertEqual(tr2.state("agent:zeta-4"), ss.PENDING)
        self.assertEqual(tr2.state("agent:zeta-4", now=ss.parse_time("2027-01-02T11:00:00Z")),
                         ss.SUSPENDED)

    def test_cancel_and_contest(self):
        _, e = self.replay("cancelled-before-effect")
        self.assertEqual(e[1]["contested"], "s-6001")
        self.assertEqual(e[2]["event"], "cancel")
        self.assertTrue(e[2]["applied"])
        self.assertEqual(e[2]["state_after"], ss.RUNNING)

    def test_anomalies_rejected(self):
        tr, e = self.replay("anomalies")
        self.assertTrue(e[0]["applied"])
        self.assertFalse(e[1]["applied"])
        self.assertIn("duplicate", e[1]["anomalies"][0])
        self.assertFalse(e[2]["applied"])
        self.assertIn("does not match active suspension", e[2]["anomalies"][0])
        self.assertFalse(e[3]["applied"])
        self.assertIn("replay or reordering", e[3]["anomalies"][0])
        self.assertFalse(e[4]["applied"])
        self.assertIn("cancel only applies", e[4]["anomalies"][0])
        self.assertEqual(tr.state("agent:eta-5"), ss.SUSPENDED)

    def test_overdue_detection(self):
        tr, _ = self.replay("never-resumed")
        self.assertEqual(tr.overdue(ss.parse_time("2027-01-02T10:30:00Z")), [])
        od = tr.overdue(ss.parse_time("2027-01-02T12:00:00Z"))
        self.assertEqual(od, [{"agent": "agent:theta-6", "signal_id": "s-8001",
                               "until": "2027-01-02T11:00:00Z", "overdue_seconds": 3600}])

    def test_late_resume_flagged(self):
        tr = ss.Tracker()
        tr.process(ss.parse(DATA["sequences"]["never-resumed"][0]))
        e = tr.process(ss.parse_compact(
            "ASSR/1 RESUME id=r-8002 agent=agent:theta-6 issuer=op:acme-ops "
            "ts=2027-01-02T11:10:00Z reason=OPERATOR ref=s-8001"))
        self.assertTrue(e["applied"])
        self.assertIn("late resume: 600 s", e["anomalies"][0])

    def test_invalid_signal_logged_not_applied(self):
        tr = ss.Tracker()
        e = tr.process(ss.parse(by_name("invalid", "missing-reason")))
        self.assertFalse(e["applied"])
        self.assertTrue(e["errors"])

    def test_tracker_mac_enforcement(self):
        tr = ss.Tracker(key=KEY, require_mac=True)
        self.assertFalse(tr.process(ss.parse_compact(BASIC))["applied"])
        self.assertTrue(tr.process(ss.sign(ss.parse_compact(BASIC), KEY))["applied"])

    def test_jsonl_logger(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "events.jsonl")
            tr = ss.Tracker(logger=ss.JsonlLogger(path))
            for n in DATA["sequences"]["maintenance-window"]:
                tr.process(ss.parse(n))
            with open(path, encoding="utf-8") as fh:
                rows = [json.loads(l) for l in fh]
        self.assertEqual([r["event"] for r in rows], ["stop", "ack", "extend", "start"])
        self.assertEqual(rows[0]["agent"], "agent:alpha-7")


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ss.main(list(args))
        return code, buf.getvalue()

    def test_validate_samples(self):
        code, out = self.run_cli("validate", SAMPLES)
        self.assertEqual(code, 0, out)
        self.assertNotIn("UNEXPECTED", out)

    def test_parse_command(self):
        code, out = self.run_cli("parse", BASIC)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["json"]["id"], "s-1")

    def test_scan_excerpt(self):
        code, out = self.run_cli("scan", SAMPLES, "--excerpt")
        self.assertEqual(code, 0)
        self.assertIn("4 notice(s) found", out)

    def test_replay_with_overdue(self):
        code, out = self.run_cli("replay", SAMPLES, "--sequence", "never-resumed",
                                 "--now", "2027-01-02T12:00:00Z")
        self.assertEqual(code, 0)
        self.assertIn("OVERDUE agent:theta-6", out)

    def test_sign_command(self):
        os.environ["ASSR_TEST_KEY"] = "demo-key-not-secret"
        try:
            code, out = self.run_cli("--key-env", "ASSR_TEST_KEY", "sign",
                                     by_name("valid", "signed-suspend"))
        finally:
            del os.environ["ASSR_TEST_KEY"]
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), by_name("valid", "signed-suspend"))


if __name__ == "__main__":
    unittest.main()
