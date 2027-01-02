"""Unit tests for ban_notice_parser (standard library unittest).

Run:  python -m unittest discover -s <folder containing this file> -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ban_notice_parser as bnp  # noqa: E402

SAMPLE = os.path.join(HERE, "sample_logs.txt")
EXAMPLE = os.path.join(HERE, "example_output.json")
NOW = datetime(2026, 11, 12, tzinfo=timezone.utc)


def one(text):
    notices = bnp.parse_text(text)
    assert len(notices) == 1, notices
    return notices[0]


class SampleFileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notices = bnp.parse_file(SAMPLE)

    def test_counts_and_order(self):
        self.assertEqual([n.event for n in self.notices],
                         ["imposed", "imposed", "imposed", "warning", "imposed", "lifted", "appeal_denied"])
        self.assertEqual([n.line_start for n in self.notices], [3, 6, 7, 17, 19, 20, 22])

    def test_plain_text_suspension(self):
        n = self.notices[0]
        self.assertEqual((n.action, n.platform, n.account), ("suspension", "chatrelay", "scout-7"))
        self.assertEqual(n.timestamp, "2026-11-03T14:22:05Z")
        self.assertEqual(n.reason, "repeated automated posting")
        self.assertEqual((n.duration, n.duration_seconds), ("7 days", 7 * 86400))
        self.assertEqual(n.expires_at, "2026-11-10T14:22:05Z")
        self.assertFalse(n.permanent)
        self.assertEqual(n.appeal_url, "https://chatrelay.example/appeals")
        self.assertEqual(n.appeal_window, "14 days")
        self.assertEqual(n.appeal_deadline, "2026-11-17T14:22:05Z")
        self.assertEqual(n.case_id, "CR-88213")
        self.assertEqual(n.level, "warning")

    def test_json_line_ban(self):
        n = self.notices[1]
        self.assertEqual((n.action, n.permanent), ("ban", True))
        self.assertEqual(n.platform, "pixelhub-api")
        self.assertEqual(n.account, "scout-7")
        self.assertEqual(n.http_status, 403)
        self.assertEqual(n.case_id, "PH-2026-55102")
        self.assertEqual(n.policy, "Acceptable Use Policy section 4.2")
        self.assertEqual(n.appeal_url, "https://pixelhub.example/support/appeal")
        self.assertIsNone(n.appeal_deadline)

    def test_multiline_restriction(self):
        n = self.notices[2]
        self.assertEqual((n.line_start, n.line_end), (7, 15))
        self.assertEqual(n.action, "restriction")
        self.assertEqual(n.platform, "TradeFloor Trust & Safety")
        self.assertEqual(n.account, "mb-agent-0042")
        self.assertEqual(n.reason, "suspected price manipulation")
        self.assertEqual(n.policy, "Marketplace Rules §3.1")
        self.assertEqual((n.duration, n.duration_seconds), ("72h", 72 * 3600))
        self.assertEqual(n.timestamp, "2026-11-05T08:00:00")  # no offset in the log, kept as logged
        self.assertEqual(n.expires_at, "2026-11-08T08:00:00")
        self.assertEqual(n.appeal_url, "mailto:appeals@tradefloor.example")
        self.assertEqual(n.appeal_deadline, "2026-11-15T08:00:00")
        self.assertEqual(n.case_id, "TF-7731")

    def test_warning_is_not_an_imposed_notice(self):
        n = self.notices[3]
        self.assertEqual((n.event, n.action), ("warning", "suspension"))
        self.assertEqual(n.account, "helper_bot_9")
        self.assertEqual(n.timestamp, "2026-11-06T12:00:00+02:00")
        self.assertIsNone(bnp.appeal_status(n, NOW))

    def test_until_dates_split_between_expiry_and_appeal(self):
        n = self.notices[4]
        self.assertEqual(n.expires_at, "2026-11-15T16:45:12Z")
        self.assertEqual(n.appeal_deadline, "2026-11-22T00:00:00Z")
        self.assertEqual(n.duration_seconds, 7 * 86400)  # derived from expiry - notice time
        self.assertIsNone(n.duration)
        self.assertEqual(n.policy, "Terms of Service §7")
        self.assertEqual(n.case_id, "CS-40419")
        self.assertIsNone(n.reason)

    def test_secret_is_redacted(self):
        n = self.notices[4]
        self.assertNotIn("sk-live", n.raw)
        self.assertIn("[REDACTED]", n.raw)
        raw = bnp.parse_file(SAMPLE, redact_secrets=False)[4].raw
        self.assertIn("sk-live-AbC123xYz789QwErTy456", raw)

    def test_lift_and_appeal_denied(self):
        lifted, denied = self.notices[5], self.notices[6]
        self.assertEqual((lifted.event, lifted.action, lifted.platform), ("lifted", "suspension", "chatrelay"))
        self.assertEqual((denied.event, denied.action), ("appeal_denied", "ban"))
        self.assertEqual(denied.timestamp, "2026-11-13T09:00:00Z")  # from Unix epoch seconds
        self.assertEqual(denied.case_id, "PH-2026-55102")

    def test_false_positive_lines_ignored(self):
        lines = {n.line_start for n in self.notices}
        for trap in (1, 2, 4, 5, 16, 18, 21):  # SIGTSTP, banana/urban, read-only retry, "not banned", ban list
            self.assertNotIn(trap, lines)


class FalsePositiveTests(unittest.TestCase):
    def test_noise(self):
        for text in (
            "2026-01-01T00:00:00Z INFO Process suspended by SIGTSTP",
            "2026-01-01T00:00:00Z INFO loaded banana and urban datasets",
            "2026-01-01T00:00:00Z INFO account 42 is not suspended",
            "2026-01-01T00:00:00Z INFO user ban list refreshed (120 entries)",
            "2026-01-01T00:00:00Z INFO connection terminated for client 42",
            "2026-01-01T00:00:00Z DEBUG Suspending worker pool for maintenance",
        ):
            self.assertEqual(bnp.parse_text(text), [], text)


class FieldTests(unittest.TestCase):
    def test_temporarily_banned_is_suspension(self):
        n = one("2026-02-01T10:00:00Z Your account has been temporarily banned for 2 weeks for spamming")
        self.assertEqual((n.action, n.permanent), ("suspension", False))
        self.assertEqual(n.duration_seconds, 14 * 86400)
        self.assertEqual(n.reason, "spamming")
        self.assertEqual(n.expires_at, "2026-02-15T10:00:00Z")

    def test_have_n_days_to_appeal_and_because(self):
        n = one("2026-02-01T10:00:00Z Agent bot-3 suspended because of excessive API calls; "
                "you have 30 days to appeal")
        self.assertEqual(n.account, "bot-3")
        self.assertEqual(n.reason, "excessive API calls")
        self.assertEqual(n.appeal_window, "30 days")
        self.assertEqual(n.appeal_deadline, "2026-03-03T10:00:00Z")

    def test_labeled_appeal_by_and_channel(self):
        n = one("2026-02-01T10:00:00Z account=a_1 status=403 Account restricted | "
                "Appeal: reply to this notice | Appeal by: 2026-02-20")
        self.assertEqual(n.appeal_channel, "reply to this notice")
        self.assertIsNone(n.appeal_url)
        self.assertEqual(n.appeal_deadline, "2026-02-20T00:00:00")
        self.assertEqual(n.http_status, 403)

    def test_logfmt_quoted_reason_and_minutes(self):
        n = one('ts=2026-02-01T10:00:00Z agent=scout reason="spam in #general" msg="bot muted for 30 minutes"')
        self.assertEqual(n.action, "restriction")
        self.assertEqual(n.reason, "spam in #general")
        self.assertEqual(n.duration_seconds, 1800)
        self.assertEqual(n.timestamp, "2026-02-01T10:00:00Z")

    def test_json_epoch_ms_nested_user_and_bearer_redaction(self):
        rec = {"time": 1767225600000, "user": {"id": "u-99"}, "error": "account_suspended",
               "detail": "Authorization: Bearer abcdefghijklmnop123 rejected"}
        n = one(json.dumps(rec))
        self.assertEqual(n.timestamp, "2026-01-01T00:00:00Z")
        self.assertEqual(n.account, "u-99")
        self.assertEqual(n.action, "suspension")
        self.assertIn("Bearer [REDACTED]", n.raw)

    def test_account_termination_and_http_line(self):
        n = one("2026-02-01T10:00:00Z ERROR HTTP 403 Your account has been terminated "
                "for violating our Community Guidelines")
        self.assertEqual(n.action, "ban")
        self.assertEqual(n.http_status, 403)
        self.assertEqual(n.policy, "Community Guidelines")

    def test_reinstated(self):
        n = one("2026-02-03T10:00:00Z agent=x-1 Appeal approved, account reinstated")
        self.assertEqual(n.event, "lifted")


class DatetimeTests(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(bnp.format_datetime(bnp.parse_datetime("2026-01-02T03:04:05Z")), "2026-01-02T03:04:05Z")
        self.assertEqual(bnp.format_datetime(bnp.parse_datetime("2026-01-02 03:04:05+0200")),
                         "2026-01-02T03:04:05+02:00")
        self.assertEqual(bnp.parse_datetime("2026-01-02T03:04:05.1234567Z").microsecond, 123456)
        self.assertEqual(bnp.format_datetime(bnp.parse_datetime(1767225600)), "2026-01-01T00:00:00Z")
        self.assertIsNone(bnp.parse_datetime("next tuesday"))
        self.assertIsNone(bnp.parse_datetime(42))


class AppealWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notices = bnp.parse_file(SAMPLE)

    def test_status_open_unknown_and_missing(self):
        st = bnp.appeal_status(self.notices[0], NOW)
        self.assertEqual(st["deadline_status"], "open")
        self.assertAlmostEqual(st["days_remaining"], 5.6, places=2)
        self.assertEqual(st["missing"], ["policy cited"])
        st = bnp.appeal_status(self.notices[1], NOW)
        self.assertEqual(st["deadline_status"], "unknown")
        self.assertEqual(bnp.appeal_status(self.notices[4], NOW)["missing"], ["reason", "appeal channel"])

    def test_status_passed(self):
        st = bnp.appeal_status(self.notices[0], datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertEqual(st["deadline_status"], "passed")
        self.assertLess(st["days_remaining"], 0)

    def test_timeline_groups(self):
        tl = bnp.build_timeline(self.notices)
        self.assertEqual([n.event for n in tl[("chatrelay", "scout-7")]], ["imposed", "lifted"])
        self.assertEqual([n.event for n in tl[("pixelhub-api", "scout-7")]], ["imposed", "appeal_denied"])

    def test_packet(self):
        md = bnp.render_appeal_packet(self.notices, NOW)
        self.assertEqual(md.count("\n## "), 4)  # one section per imposed notice
        self.assertIn("lifted at 2026-11-10T14:22:05Z", md)
        self.assertIn("appeal denied at 2026-11-13T09:00:00Z", md)
        self.assertIn("### Draft appeal statement", md)
        self.assertNotIn("sk-live", md)
        self.assertIn("No imposed", bnp.render_appeal_packet([], NOW))


class CliTests(unittest.TestCase):
    def test_json_output_matches_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out.json")
            rc = bnp.main([SAMPLE, "--now", "2026-11-12T00:00:00Z", "--output", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                got = json.load(fh)
        with open(EXAMPLE, encoding="utf-8") as fh:
            expected = json.load(fh)
        self.assertEqual(got, expected)
        self.assertEqual(got["count"], 7)

    def test_event_filter_jsonl_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "out.jsonl")
            bnp.main([SAMPLE, "--events", "imposed", "--format", "jsonl", "--now", "2026-11-12", "-o", out])
            with open(out, encoding="utf-8") as fh:
                rows = [json.loads(l) for l in fh]
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(r["appeal_status"] for r in rows))
            md = os.path.join(tmp, "packet.md")
            bnp.main([SAMPLE, "--format", "markdown", "--now", "2026-11-12", "-o", md])
            with open(md, encoding="utf-8") as fh:
                self.assertTrue(fh.read().startswith("# Appeal preparation packet"))


if __name__ == "__main__":
    unittest.main()
