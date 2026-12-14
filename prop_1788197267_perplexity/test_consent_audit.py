"""Tests for consent_audit.py. Run: python -B -m unittest test_consent_audit -v (from this folder)
or python -B test_consent_audit.py."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import consent_audit as ca  # noqa: E402

SAMPLES = os.path.join(HERE, "samples.json")
EXAMPLES = os.path.join(HERE, "example_outputs.md")


def rules_of(report):
    return sorted({f.rule for f in report.findings})


def audit(text):
    return ca.audit_text(text, source="test")


class SampleExpectations(unittest.TestCase):
    """Every sample's expected rule set and verdict must match exactly."""

    def test_samples(self):
        for sample, report in ca.run_samples(SAMPLES):
            with self.subTest(sample=sample["id"]):
                self.assertEqual(rules_of(report), sorted(sample["expected_rules"]))
                self.assertEqual(report.verdict, sample["expected_verdict"])

    def test_example_outputs_are_current(self):
        with open(EXAMPLES, encoding="utf-8") as fh:
            on_disk = fh.read()
        self.assertEqual(on_disk, ca.render_samples_markdown(ca.run_samples(SAMPLES)),
                         "example_outputs.md is stale; regenerate it with the samples command")


class Detection(unittest.TestCase):
    def test_detects_agent_consent(self):
        r = audit("You authorize the AI assistant to send emails on your behalf only to contacts you approve.")
        self.assertEqual(len(r.clauses), 1)
        self.assertEqual(r.clauses[0].consent_type, "agent-delegation")

    def test_ignores_human_agents_boilerplate(self):
        r = audit("The Supplier may share this information with its officers, employees and agents. "
                  "The Supplier consents to audits.")
        self.assertEqual(r.clauses, [])
        self.assertEqual(rules_of(r), ["CA012"])

    def test_consent_without_ai_is_ignored(self):
        r = audit("You consent to receive marketing email from us for twelve months.")
        self.assertEqual(r.clauses, [])

    def test_reference_only_paragraph_is_not_a_new_clause(self):
        text = ("Consent\nYou consent to our chatbot summarising your support tickets solely to route them.\n\n"
                "You may withdraw this consent at any time in Account Settings.")
        r = audit(text)
        self.assertEqual(len(r.clauses), 1)
        self.assertEqual(r.clauses[0].revocation.status, "present")

    def test_heading_only_consent(self):
        r = audit("Consent to AI Agent\nThe agent may read your calendar only to schedule meetings.")
        self.assertEqual(len(r.clauses), 1)
        self.assertIn("heading: Consent to AI Agent", r.clauses[0].triggers)

    def test_condition_consent_is_not_a_grant(self):
        r = audit("The AI agent will not contact vendors without your prior written consent.")
        self.assertEqual(r.clauses, [])

    def test_lowercase_ai_inside_words_is_not_agent(self):
        r = audit("You consent to the maintenance schedule in Annex 2.")
        self.assertEqual(r.clauses, [])


BASE = "You authorize the AI agent to pay invoices on your behalf only for approved vendors, up to $500 per invoice."
DUR = " This authorization expires 60 days after signature."
REV = " You may revoke it at any time in Agent Settings."


class Rules(unittest.TestCase):
    def test_complete_clause_passes(self):
        r = audit(BASE + DUR + REV)
        self.assertEqual(rules_of(r), [])
        self.assertEqual(r.verdict, "pass")
        c = r.clauses[0]
        self.assertEqual(c.scope.details["monetary_limits"], ["$500"])
        self.assertIn("Agent Settings", c.revocation.details["mechanisms"])
        self.assertTrue(c.revocation.details["at_any_time"])

    def test_CA001_missing_revocation(self):
        self.assertEqual(rules_of(audit(BASE + DUR)), ["CA001"])

    def test_CA002_revocation_without_mechanism(self):
        self.assertEqual(rules_of(audit(BASE + DUR + " You may revoke it at any time.")), ["CA002"])

    def test_CA003_irrevocable(self):
        r = audit(BASE + DUR + " This authorization is irrevocable.")
        self.assertEqual(rules_of(r), ["CA003"])
        self.assertEqual(r.clauses[0].revocation.status, "denied")

    def test_CA003_cannot_be_withdrawn(self):
        self.assertIn("CA003", rules_of(audit(BASE + DUR + " Consent cannot be withdrawn once given.")))

    def test_CA004_missing_scope(self):
        r = audit("You authorize the AI agent to act for you." + DUR + REV)
        self.assertEqual(rules_of(r), ["CA004"])

    def test_CA004_and_CA005_open_ended_only(self):
        r = audit("You authorize the AI agent to take any action it deems necessary." + DUR + REV)
        self.assertEqual(rules_of(r), ["CA004", "CA005"])
        self.assertEqual(r.clauses[0].scope.status, "open-ended")

    def test_CA005_specific_but_widened(self):
        r = audit("You authorize the AI agent to pay invoices only for approved vendors, including without "
                  "limitation utilities." + DUR + REV)
        self.assertEqual(rules_of(r), ["CA005"])
        self.assertEqual(r.verdict, "review")

    def test_CA006_missing_duration(self):
        self.assertEqual(rules_of(audit(BASE + REV)), ["CA006"])

    def test_CA007_perpetual(self):
        self.assertEqual(rules_of(audit(BASE + " This authorization is perpetual." + REV)), ["CA007"])

    def test_CA007_survives_termination(self):
        r = audit(BASE + " This authorization survives termination of the Agreement." + REV)
        self.assertEqual(rules_of(r), ["CA007"])

    def test_CA008_until_revoked(self):
        r = audit(BASE + " This authorization remains in effect until you revoke it in Agent Settings.")
        self.assertEqual(rules_of(r), ["CA008"])
        self.assertEqual(r.verdict, "pass")

    def test_CA009_implied(self):
        r = audit("By using the app you consent to the AI agent paying invoices only for approved vendors."
                  + DUR + REV)
        self.assertEqual(rules_of(r), ["CA009"])

    def test_CA010_unilateral_change(self):
        r = audit(BASE + DUR + REV + " We may expand the agent's permissions at any time without notice.")
        self.assertEqual(rules_of(r), ["CA010"])

    def test_CA011_onward_delegation(self):
        r = audit(BASE + DUR + REV + " The agent may delegate payments to sub-agents.")
        self.assertEqual(rules_of(r), ["CA011"])

    def test_CA011_not_raised_when_limited(self):
        r = audit(BASE + DUR + REV + " The agent may delegate payments to sub-agents only with your prior "
                  "written consent.")
        self.assertEqual(rules_of(r), [])

    def test_terms_found_in_other_section_are_marked_elsewhere(self):
        text = ("1. Agent\n" + BASE + "\n\n2. Term\nThis authorization expires after 30 days.\n\n"
                "3. Revocation\nYou may withdraw this authorization by written notice.")
        c = audit(text).clauses[0]
        self.assertEqual(c.duration.status, "bounded")
        self.assertEqual(c.duration.evidence[0].location, "elsewhere")
        self.assertEqual(c.revocation.evidence[0].location, "elsewhere")
        self.assertEqual(c.section, "1. Agent")

    def test_notice_period_extracted(self):
        r = audit(BASE + DUR + " You may revoke it on 30 days' written notice.")
        self.assertEqual(r.clauses[0].revocation.details["notice_period"], ["30 days' written notice"])

    def test_every_rule_documented(self):
        for rid, r in ca.RULES.items():
            self.assertIn(r["severity"], ca.SEVERITY_ORDER)
            self.assertTrue(r["basis"])


class Cli(unittest.TestCase):
    def _write(self, text):
        fd, path = tempfile.mkstemp(suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = ca.main(list(args))
        return code, buf.getvalue()

    def test_json_output_and_exit_codes(self):
        bad = self._write(BASE)
        code, out = self.run_cli("audit", bad, "--format", "json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["verdict"], "fail")
        self.assertEqual(sorted({f["rule"] for f in data["findings"]}), ["CA001", "CA006"])
        code, _ = self.run_cli("audit", bad, "--fail-on", "never")
        self.assertEqual(code, 0)

    def test_fail_on_warning(self):
        warn = self._write(BASE + DUR + " You may revoke it at any time.")
        self.assertEqual(self.run_cli("audit", warn)[0], 0)
        self.assertEqual(self.run_cli("audit", warn, "--fail-on", "warning")[0], 1)

    def test_markdown_and_rules(self):
        good = self._write(BASE + DUR + REV)
        code, out = self.run_cli("audit", good)
        self.assertEqual(code, 0)
        self.assertIn("**Verdict:** `pass`", out)
        code, out = self.run_cli("rules")
        self.assertEqual(code, 0)
        for rid in ca.RULES:
            self.assertIn(rid, out)

    def test_samples_json(self):
        code, out = self.run_cli("samples", SAMPLES, "--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
