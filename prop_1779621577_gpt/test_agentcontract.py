"""Tests for agentcontract. Run with:  python -m unittest test_agentcontract -v
(or `python test_agentcontract.py`) from the folder containing agentcontract.py."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agentcontract as ac  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.join(HERE, "research_assistant.aecl.txt")

MINIMAL = """
contract "Minimal" version 1 {
  parties {
    employer "Acme"
    agent "Bot"
  }
  term {
    start 2027-01-01
    indefinite
  }
  compensation { rate 1 USD per task }
  duties { duty "Answer support tickets" }
  rights { right refuse_unethical_tasks }
  termination { by agent notice 1 day }
  disputes { arbiter "Panel" }
}
"""


def codes(text):
    return [d.code for d in ac.load(text).diagnostics]


def replace(old, new, text=MINIMAL):
    assert old in text, old
    return text.replace(old, new, 1)


class LexerTests(unittest.TestCase):
    def test_token_kinds_and_positions(self):
        toks = ac.tokenize('rate 0.50 USD # comment\n  start 2027-02-03 "a\\"b"')
        kinds = [t.kind for t in toks]
        self.assertEqual(kinds, ["IDENT", "NUMBER", "IDENT", "NEWLINE",
                                 "IDENT", "DATE", "STRING", "EOF"])
        self.assertEqual(str(toks[1].value), "0.50")
        self.assertEqual(toks[6].value, 'a"b')
        self.assertEqual((toks[4].line, toks[4].col), (2, 3))

    def test_unterminated_string(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.tokenize('duty "never closed\n')
        self.assertEqual((cm.exception.code, cm.exception.line, cm.exception.col),
                         ("S001", 1, 6))

    def test_invalid_date(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.tokenize("start 2027-02-30")
        self.assertEqual(cm.exception.code, "S005")

    def test_malformed_number_and_bad_char(self):
        for src in ("rate 1.2.3", "rate 12abc", "rate $5"):
            with self.subTest(src=src):
                with self.assertRaises(ac.ContractSyntaxError) as cm:
                    ac.tokenize(src)
                self.assertEqual(cm.exception.code, "S002")

    def test_bad_escape(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.tokenize(r'"bad \q"')
        self.assertEqual(cm.exception.code, "S006")


class ParserTests(unittest.TestCase):
    def test_structure(self):
        doc = ac.parse('contract "X" { term { start 2027-01-01; indefinite } }')
        self.assertEqual(len(doc), 1)
        c = doc[0]
        self.assertEqual(c.name, "contract")
        self.assertEqual(c.args[0].value, "X")
        term = c.block[0]
        self.assertEqual([s.name for s in term.block], ["start", "indefinite"])

    def test_brace_on_next_line(self):
        doc = ac.parse('contract "X"\n{\n  duties\n  {\n  }\n}\n')
        self.assertEqual(doc[0].block[0].name, "duties")

    def test_unclosed_block_points_at_opener(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.parse('contract "X" {\n  term {\n')
        self.assertEqual((cm.exception.code, cm.exception.line), ("S004", 2))

    def test_stray_close_brace(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.parse("}")
        self.assertEqual(cm.exception.code, "S003")

    def test_garbage_after_block(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.parse('contract "X" { } { }')
        self.assertEqual(cm.exception.code, "S003")

    def test_statement_must_start_with_keyword(self):
        with self.assertRaises(ac.ContractSyntaxError) as cm:
            ac.parse('"oops"')
        self.assertEqual(cm.exception.code, "S003")


class ValidExamples(unittest.TestCase):
    def test_minimal_is_clean(self):
        res = ac.load(MINIMAL)
        self.assertEqual(res.diagnostics, [])
        self.assertTrue(res.ok(strict=True))
        self.assertEqual(res.model["version"], "1")
        self.assertTrue(res.model["term"]["indefinite"])

    def test_shipped_example_is_clean_and_normalized(self):
        with open(EXAMPLE, encoding="utf-8") as fh:
            res = ac.load(fh.read())
        self.assertEqual([str(d) for d in res.diagnostics], [])
        m = res.model
        self.assertEqual(m["parties"]["agents"][0]["id"], "agent:rb7")
        self.assertEqual(m["compensation"]["rates"][0],
                         {"amount": "0.50", "currency": "USD", "per": "task"})
        self.assertEqual(m["term"]["notice"]["minutes"], 14 * 1440)
        self.assertEqual(m["hours"]["max_tokens"], [{"tokens": 2000000, "per": "week"}])
        custom = [r for r in m["rights"] if r["custom"]]
        self.assertEqual(len(custom), 1)
        json.dumps(m)  # model must be JSON-serializable

    def test_plural_and_singular_units(self):
        res = ac.load(replace("by agent notice 1 day", "by agent notice 2 weeks"))
        self.assertEqual(res.model["termination"]["clauses"][0]["notice"],
                         {"amount": "2", "unit": "week", "minutes": 20160})

    def test_termination_inherits_term_notice(self):
        src = replace("indefinite", "indefinite\n notice 10 days")
        src = replace("by agent notice 1 day", "by agent", src)
        res = ac.load(src)
        self.assertEqual(res.model["termination"]["clauses"][0]["notice"]["amount"], "10")

    def test_semicolons_and_comments(self):
        src = 'contract "S" { # header\n' + MINIMAL.split("{", 1)[1]
        self.assertEqual(codes(src), [])


class StructureErrors(unittest.TestCase):
    def test_no_contract(self):
        self.assertEqual(codes(""), ["E100"])

    def test_non_contract_top_level(self):
        self.assertIn("E100", codes(MINIMAL + '\nnote "x"'))

    def test_two_contracts(self):
        self.assertIn("E100", codes(MINIMAL + MINIMAL))

    def test_unknown_section_suggests(self):
        res = ac.load(replace("disputes {", "dispute {"))
        e = [d for d in res.errors if d.code == "E101"][0]
        self.assertIn("did you mean 'disputes'", e.message)

    def test_duplicate_section(self):
        self.assertIn("E102", codes(replace("duties {", 'duties { duty "x" }\n duties {')))

    def test_missing_required_sections(self):
        src = replace('  rights { right refuse_unethical_tasks }\n', "")
        self.assertIn("E103", codes(src))

    def test_unknown_statement(self):
        self.assertIn("E104", codes(replace("rate 1 USD per task", "salary 1 USD")))

    def test_bad_arguments_report_usage(self):
        res = ac.load(replace("rate 1 USD per task", "rate 1 dollars per task"))
        self.assertEqual([d.code for d in res.diagnostics], ["E105"])  # no cascading E130
        e = res.errors[0]
        self.assertIn("usage: rate <amount> <currency> per <rate-unit>", e.message)

    def test_missing_argument(self):
        self.assertIn("E105", codes(replace("rate 1 USD per task", "rate 1 USD per")))

    def test_unexpected_extra_argument(self):
        self.assertIn("E105", codes(replace('duty "Answer support tickets"',
                                            'duty "Answer support tickets" urgent')))

    def test_singleton_repeated(self):
        self.assertIn("E106", codes(replace('employer "Acme"', 'employer "Acme"\nemployer "B"')))

    def test_section_needs_block_and_statements_cannot_nest(self):
        self.assertIn("E107", codes(replace('disputes { arbiter "Panel" }', "disputes")))
        self.assertIn("E107", codes(replace('arbiter "Panel"', 'arbiter "Panel" { }')))
        self.assertIn("E107", codes('contract "X"'))


class SemanticErrors(unittest.TestCase):
    def test_parties(self):
        self.assertIn("E110", codes(replace('agent "Bot"', "")))
        self.assertIn("E110", codes(replace('employer "Acme"', "")))
        self.assertIn("E111", codes(replace('employer "Acme"\n    agent "Bot"',
                                            'employer "A" id "x"\n agent "B" id "x"')))

    def test_term_dates(self):
        self.assertIn("E120", codes(replace("indefinite", "end 2026-12-31")))
        self.assertIn("E121", codes(replace("indefinite", "")))
        self.assertIn("E121", codes(replace("indefinite", "indefinite\n end 2028-01-01")))
        self.assertIn("E121", codes(replace("start 2027-01-01", "")))

    def test_compensation(self):
        self.assertIn("E130", codes(replace("rate 1 USD per task", "payment within 3 days")))
        self.assertIn("E131", codes(replace("rate 1 USD per task",
                                            "rate 1 USD per task; cap 9 EUR per month")))
        self.assertIn("E132", codes(replace("rate 1 USD", "rate -1 USD")))
        self.assertIn("E133", codes(replace("rate 1 USD per task",
                                            "rate 1 USD per task; rate 2 USD per tasks")))
        self.assertEqual(codes(replace("rate 1 USD", "rate 0 USD")), ["W206"])

    def test_duties_and_prohibitions(self):
        self.assertIn("E140", codes(replace('duty "Answer support tickets"', "")))
        self.assertIn("E141", codes(replace('duty "Answer support tickets"',
                                            'duty "A b"; duty "a  B"')))
        src = MINIMAL.replace("}\n", '}\n  prohibitions { prohibit "answer SUPPORT tickets" }\n',
                              1)
        res = ac.load(src)
        self.assertEqual([d.code for d in res.errors], ["E142"])

    def test_hours(self):
        hours = "  hours {{ {} }}\n  disputes {{"
        self.assertIn("E150", codes(replace("  disputes {", hours.format(
            "max_compute 25 hours per day"))))
        self.assertIn("E151", codes(replace("  disputes {", hours.format(
            "max_compute 20 hours per day; rest 5 hours per day"))))
        self.assertIn("E152", codes(replace("  disputes {", hours.format(
            "rest 1 hour per day; rest 2 hours per day"))))
        self.assertIn("E105", codes(replace("  disputes {", hours.format(
            "max_tokens 1.5 per day"))))
        self.assertEqual(codes(replace("  disputes {", hours.format(
            "max_compute 90 minutes per hour"))), ["E150"])

    def test_rights(self):
        self.assertIn("E160", codes(replace("right refuse_unethical_tasks",
                                            "right refuse_unethical_tasks; "
                                            "right refuse_unethical_tasks")))
        res = ac.load(replace("right refuse_unethical_tasks",
                              "right refuse_unethical_tasks; right acess_own_logs"))
        e = [d for d in res.errors if d.code == "E161"][0]
        self.assertIn("did you mean 'access_own_logs'", e.message)
        self.assertEqual(codes(replace("right refuse_unethical_tasks",
                                       'right "Be addressed politely"')), ["W201"])

    def test_termination(self):
        self.assertEqual(codes(replace("by agent", "by employer")), ["W202"])
        self.assertIn("E170", codes(replace("by agent notice 1 day",
                                            "by agent; by agent notice 2 days")))
        self.assertEqual(codes(replace("by agent notice 1 day",
                                       "by agent notice 30 days; by employer notice 1 day")),
                         ["W204"])

    def test_missing_disputes_warns(self):
        self.assertEqual(codes(replace('  disputes { arbiter "Panel" }\n', "")), ["W205"])

    def test_diagnostics_have_locations_and_are_sorted(self):
        src = replace("rate 1 USD", "rate -1 USD")
        src = replace('employer "Acme"', 'employer 5', src)
        res = ac.load(src)
        lines = [d.line for d in res.diagnostics]
        self.assertEqual(lines, sorted(lines))
        self.assertTrue(all(d.col >= 1 for d in res.diagnostics))
        self.assertEqual(res.errors[0].line, 4)


class SummaryAndCli(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ac.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def write_tmp(self, text):
        fd, path = tempfile.mkstemp(suffix=".aecl.txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def test_summary_text(self):
        s = ac.summarize(ac.load(MINIMAL).model)
        self.assertIn("Term: from 2027-01-01 with no fixed end", s)
        self.assertIn("the agent may end it with 1 day notice", s)
        self.assertIn("may refuse tasks it judges unethical", s)

    def test_check_valid_example(self):
        code, out, _ = self.run_cli("check", EXAMPLE)
        self.assertEqual(code, 0)
        self.assertIn("valid (0 error(s), 0 warning(s))", out)

    def test_check_invalid_and_json(self):
        path = self.write_tmp(replace("rate 1 USD", "rate -1 USD"))
        code, out, _ = self.run_cli("check", path, "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertFalse(data["valid"])
        self.assertEqual(data["diagnostics"][0]["code"], "E132")

    def test_strict_mode(self):
        path = self.write_tmp(replace('  disputes { arbiter "Panel" }\n', ""))
        self.assertEqual(self.run_cli("check", path)[0], 0)
        self.assertEqual(self.run_cli("check", path, "--strict")[0], 1)

    def test_syntax_error_exit_code(self):
        path = self.write_tmp('contract "X" {')
        code, _, err = self.run_cli("check", path)
        self.assertEqual(code, 2)
        self.assertIn("S004", err)

    def test_dump_and_summary(self):
        code, out, _ = self.run_cli("dump", EXAMPLE)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["title"], "Research Assistant Engagement")
        code, out, _ = self.run_cli("summary", EXAMPLE)
        self.assertEqual(code, 0)
        self.assertIn("Agent(s): ResearchBot-7", out)

    def test_dump_refuses_invalid(self):
        path = self.write_tmp(replace('agent "Bot"', ""))
        code, out, err = self.run_cli("dump", path)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("E110", err)

    def test_missing_file(self):
        self.assertEqual(self.run_cli("check", os.path.join(HERE, "no_such_file"))[0], 2)


if __name__ == "__main__":
    unittest.main()
