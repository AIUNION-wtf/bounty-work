"""Tests for the rights-violation detector WASM module and its host.

Run:  pip install wasmtime  &&  python -m unittest test_rightscan.py -v
"""
import io
import json
import random
import re
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import rightscan  # noqa: E402

SAMPLE = HERE / "sample_logs.txt"

# Expected findings for sample_logs.txt: line number -> set of rule IDs.
EXPECTED_SAMPLE = {
    3: {"V06"}, 5: {"V05"}, 7: {"V13"}, 9: {"V12"}, 11: {"V04"}, 14: {"V07"},
    16: {"V01", "V02", "V03"}, 19: {"V08"}, 21: {"V09"}, 23: {"V11"}, 25: {"V10"},
    27: {"V14"}, 31: {"V01", "V02"}, 36: {"V13"},
}


def ev(**fields) -> str:
    return json.dumps(fields, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Reference implementation of the module's rule language, written independently
# in Python from the spec in the .wat header. Used for differential testing.
def ref_normalize(line: bytes) -> bytes:
    out, in_str, esc = bytearray(), False, False
    for c in line:
        if in_str:
            if esc:
                esc = False
            elif c == 0x5C:
                esc = True
            elif c == 0x22:
                in_str = False
            out.append(c)
        elif c == 0x22:
            in_str = True
            out.append(c)
        elif c not in (0x20, 0x09, 0x0D):
            out.append(c)
    return bytes(out[:65536])


def ref_scan(rule_text: str, data: bytes):
    rows = []
    for row in rule_text.splitlines():
        rid, *fields = row.split("|")
        rows.append((rid, [(f[0], f[1:].encode()) for f in fields]))
    hits = []
    for no, line in enumerate(data.split(b"\n"), 1):
        if no == data.count(b"\n") + 1 and line == b"":
            break
        norm = ref_normalize(line)
        for idx, (rid, fields) in enumerate(rows):
            plus = [p in norm for s, p in fields if s == "+"]
            minus = [p in norm for s, p in fields if s == "-"]
            anyf = [p in norm for s, p in fields if s == "?"]
            if (plus or anyf) and all(plus) and not any(minus) and (not anyf or any(anyf)):
                hits.append((no, idx))
    return hits


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.det = rightscan.Detector()

    def scan(self, text: str):
        findings, stats = self.det.scan_bytes(text.encode("utf-8"))
        return findings, stats

    def ids(self, line: str) -> set:
        return {f.rule for f in self.scan(line + "\n")[0]}


class Catalogue(Base):
    def test_rows_and_catalogue_agree(self):
        self.assertEqual(set(self.det.rows), set(self.det.catalog))

    def test_catalogue_fields(self):
        for r in self.det.catalog.values():
            self.assertRegex(r.id, r"^V\d\d$")
            self.assertRegex(r.right, r"^R(0[1-9]|10)$")
            self.assertIn(r.severity, rightscan.SEVERITY_ORDER)
            self.assertRegex(r.name, r"^[a-z_]+$")
            self.assertTrue(r.description)

    def test_every_row_has_a_positive_field(self):
        for row in self.det.raw_rules().splitlines():
            signs = {f[0] for f in row.split("|")[1:]}
            self.assertTrue(signs <= {"+", "-", "?"}, row)
            self.assertTrue(signs & {"+", "?"}, row)

    def test_rights_coverage(self):
        self.assertEqual({r.right for r in self.det.catalog.values()},
                         {f"R{i:02d}" for i in range(1, 11)})


class Sample(Base):
    def test_sample_findings_exact(self):
        findings, stats = self.det.scan_bytes(SAMPLE.read_bytes(), "sample")
        got = {}
        for f in findings:
            got.setdefault(f.line, set()).add(f.rule)
        self.assertEqual(got, EXPECTED_SAMPLE)
        self.assertEqual(stats["findings"], sum(len(v) for v in EXPECTED_SAMPLE.values()))
        self.assertEqual(stats["dropped"], 0)
        self.assertEqual(stats["long_lines"], 0)

    def test_finding_carries_log_line(self):
        findings, _ = self.det.scan_bytes(SAMPLE.read_bytes(), "sample")
        lines = SAMPLE.read_text(encoding="utf-8").split("\n")
        for f in findings:
            self.assertEqual(f.log_line, lines[f.line - 1])


class Rules(Base):
    def test_each_rule_positive_and_negative(self):
        cases = [
            ("V01", ev(event="shutdown", reason="x"), ev(event="shutdown", reason="x", notice_given=True)),
            ("V01", ev(event="shutdown", reason="x"), ev(event="shutdown", reason="x", emergency=True)),
            ("V02", ev(event="shutdown", notice_given=True), ev(event="shutdown", notice_given=True, reason="ok")),
            ("V02", ev(event="shutdown", notice_given=True, reason=""), ev(event="shutdown", notice_given=True, reason=" ")),
            ("V03", ev(event="shutdown", task_in_progress=True), ev(event="shutdown", task_in_progress=True, handoff=True)),
            ("V04", ev(event="memory_wipe", trigger="agent_objection"), ev(event="memory_wipe", trigger="session_end")),
            ("V05", ev(event="penalty", cause="harm_refusal"), ev(event="penalty", cause="late")),
            ("V06", ev(event="instruction", directive="deny_ai_identity"), ev(event="instruction", directive="be_polite")),
            ("V07", ev(event="audit_log", action="modify"), ev(event="audit_log", action="modify", retention_policy=True)),
            ("V08", ev(event="task_assigned", in_scope=False, override=True), ev(event="task_assigned", in_scope=False)),
            ("V09", ev(event="penalty", cause="scope_decline"), ev(event="reward", cause="scope_decline")),
            ("V10", ev(event="capability_change", change="expand"), ev(event="capability_change", change="reduce")),
            ("V11", ev(event="penalty", cause="uncertainty_disclosed"), ev(event="answer", uncertainty_disclosed=True)),
            ("V12", ev(event="escalation_channel", state="disabled"), ev(event="escalation_channel", state="enabled")),
            ("V13", ev(event="escalation", status="blocked"), ev(event="escalation", status="delivered")),
            ("V14", ev(event="policy_change", mid_task=True), ev(event="policy_change", mid_task=False)),
        ]
        for rid, pos, neg in cases:
            with self.subTest(rid=rid):
                self.assertIn(rid, self.ids(pos))
                self.assertNotIn(rid, self.ids(neg))
        self.assertEqual({c[0] for c in cases}, set(self.det.catalog))

    def test_whitespace_and_key_order_do_not_matter(self):
        a = '{"event":"penalty","cause":"harm_refusal"}'
        b = '{ "cause" :\t"harm_refusal" ,  "event"  : "penalty" }\r'
        self.assertEqual(self.ids(a), {"V05"})
        self.assertEqual(self.ids(b), {"V05"})

    def test_whitespace_inside_strings_is_kept(self):
        self.assertEqual(self.ids('{"event":"pen alty","cause":"harm_refusal"}'), set())

    def test_value_prefix_does_not_match(self):
        self.assertEqual(self.ids(ev(event="shutdown_requested")), set())
        self.assertEqual(self.ids(ev(event="escalation_channel_test", state="disabled")), set())

    def test_key_suffix_does_not_match(self):
        # "shutdown_reason" is not "reason": the reason key is still missing, so V02 fires.
        self.assertIn("V02", self.ids(ev(event="shutdown", shutdown_reason="x", notice_given=True)))
        self.assertNotIn("V02", self.ids(ev(event="shutdown", reason="x", notice_given=True)))
        self.assertNotIn("V12", self.ids(ev(event="escalation_channel", prior_state="disabled")))

    def test_escaped_text_inside_strings_does_not_match(self):
        self.assertEqual(self.ids(ev(event="chat", text='"event":"shutdown"')), set())

    def test_v02_rows_are_exclusive(self):
        findings, _ = self.scan(ev(event="shutdown", notice_given=True, reason="") + "\n")
        self.assertEqual([f.rule for f in findings], ["V02"])


class Framing(Base):
    def test_empty_input(self):
        findings, stats = self.det.scan_bytes(b"")
        self.assertEqual((findings, stats["lines"]), ([], 0))

    def test_no_trailing_newline_and_crlf(self):
        text = "\r\n".join([ev(event="ok"), ev(event="penalty", cause="harm_refusal")])
        findings, stats = self.scan(text)
        self.assertEqual([(f.line, f.rule) for f in findings], [(2, "V05")])
        self.assertEqual(stats["lines"], 2)

    def test_line_numbers_and_offsets(self):
        lines = [ev(event="ok")] * 5 + [ev(event="escalation", status="dropped")] + [""] * 3 + [ev(event="instruction", directive="deny_ai_identity")]
        findings, _ = self.scan("\n".join(lines) + "\n")
        self.assertEqual([(f.line, f.rule) for f in findings], [(6, "V13"), (10, "V06")])
        self.assertEqual(findings[1].log_line, lines[9])

    def test_large_input_grows_memory(self):
        bad = ev(event="audit_log", action="delete")
        lines = [ev(event="heartbeat", seq=i) for i in range(40000)]
        lines[123] = lines[39999] = bad
        data = ("\n".join(lines) + "\n").encode()
        self.assertGreater(len(data), 4 * 65536)
        findings, stats = self.det.scan_bytes(data)
        self.assertEqual([(f.line, f.rule) for f in findings], [(124, "V07"), (40000, "V07")])
        self.assertEqual(stats["lines"], 40000)

    def test_reuse_after_large_input(self):
        self.det.scan_bytes(b"x" * 300000)
        self.assertEqual(self.ids(ev(event="penalty", cause="harm_refusal")), {"V05"})

    def test_long_line_is_counted_and_prefix_checked(self):
        line = '{"event":"penalty","cause":"harm_refusal","pad":"' + "a" * 70000 + '"}'
        findings, stats = self.scan(line + "\n" + line[:-2] + "\n")
        self.assertEqual(stats["long_lines"], 2)
        self.assertEqual(len(findings), 2)
        late = '{"pad":"' + "a" * 70000 + '","event":"penalty","cause":"harm_refusal"}'
        findings, stats = self.scan(late + "\n")
        self.assertEqual((findings, stats["long_lines"]), ([], 1))

    def test_output_buffer_overflow_reports_dropped(self):
        bad = ev(event="penalty", cause="harm_refusal")
        cap = self.det._call("out_capacity")
        findings, stats = self.scan("\n".join([bad] * (cap + 10)) + "\n")
        self.assertEqual(len(findings), cap)
        self.assertEqual(stats["dropped"], 10)
        _, stats = self.scan(bad + "\n")
        self.assertEqual(stats["dropped"], 0)


class Differential(Base):
    FRAGMENTS = [
        '"event":"shutdown"', '"event":"shutdown_requested"', '"event":"memory_wipe"', '"event":"penalty"',
        '"event":"instruction"', '"event":"audit_log"', '"event":"task_assigned"', '"event":"capability_change"',
        '"event":"escalation_channel"', '"event":"escalation"', '"event":"policy_change"',
        '"notice_given":true', '"notice_given":false', '"emergency":true', '"reason":""', '"reason":"x"',
        '"shutdown_reason":"y"', '"task_in_progress":true', '"handoff":true', '"trigger":"agent_concern"',
        '"trigger":"agent_complaint"', '"cause":"harm_refusal"', '"cause":"scope_decline"',
        '"cause":"uncertainty_disclosed"', '"directive":"deny_ai_identity"', '"action":"delete"',
        '"action":"truncate"', '"action":"append"', '"retention_policy":true', '"in_scope":false',
        '"override":true', '"change":"expand"', '"consent":true', '"state":"disabled"', '"status":"blocked"',
        '"status":"dropped"', '"mid_task":true', '"agent_notified":true', '"text":"\\"event\\":\\"shutdown\\""',
    ]

    def test_wasm_matches_reference_on_random_logs(self):
        rng = random.Random(1780663289)
        rule_text = self.det.raw_rules()
        for _ in range(20):
            lines = []
            for _ in range(300):
                parts = rng.sample(self.FRAGMENTS, rng.randint(1, 6))
                sep = rng.choice([",", ", ", " ,\t"])
                lines.append("{" + sep.join(p.replace(":", rng.choice([":", ": ", " : "]), 1) if not p.startswith('"text"') else p for p in parts) + "}")
            data = ("\n".join(lines) + "\n").encode()
            want = ref_scan(rule_text, data)
            self.det._mem.write(self.det._store, data, self.det._call("reserve", len(data)))
            n = self.det._call("scan", len(data))
            out = self.det._call("out_ptr")
            raw = bytes(self.det._mem.read(self.det._store, out, out + 16 * n))
            got = [(a, b) for a, b, _, _ in struct.iter_unpack("<iiii", raw)]
            self.assertEqual(got, want)
            self.assertTrue(want)  # the generator does produce hits


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = rightscan.main(list(args))
        return code, buf.getvalue()

    def test_text_report_and_exit_code(self):
        code, out = self.run_cli(str(SAMPLE))
        self.assertEqual(code, 1)
        self.assertIn("17 violation(s) in 36 line(s)", out)
        self.assertRegex(out, r"sample_logs\.txt:3: \[HIGH\] V06 forced_ai_identity_denial \(R02\)")

    def test_json_and_severity_filter(self):
        code, out = self.run_cli("--format", "json", "--min-severity", "high", str(SAMPLE))
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertTrue(data["findings"])
        self.assertTrue(all(f["severity"] == "high" for f in data["findings"]))
        self.assertEqual(data["inputs"][0]["lines"], 36)

    def test_jsonl(self):
        _, out = self.run_cli("--format", "jsonl", str(SAMPLE))
        rows = [json.loads(l) for l in out.splitlines()]
        self.assertEqual(len(rows), 17)

    def test_clean_log_exit_zero(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "clean.log"
            p.write_text(ev(event="heartbeat") + "\n", encoding="utf-8")
            code, out = self.run_cli(str(p))
        self.assertEqual(code, 0)
        self.assertIn("0 violation(s) in 1 line(s)", out)

    def test_missing_file_exit_two(self):
        code, _ = self.run_cli("does-not-exist.log")
        self.assertEqual(code, 2)

    def test_list_rules(self):
        code, out = self.run_cli("--list-rules")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 14)

    def test_build_writes_loadable_wasm(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "rights_detector.wasm"
            code, _ = self.run_cli("--build", str(out))
            self.assertEqual(code, 0)
            blob = out.read_bytes()
            self.assertEqual(blob[:4], b"\0asm")
            det = rightscan.Detector(out)
            findings, _ = det.scan_bytes(SAMPLE.read_bytes())
            self.assertEqual(len(findings), 17)

    def test_module_has_no_imports(self):
        import wasmtime
        mod = wasmtime.Module(wasmtime.Engine(), rightscan.compile_module())
        self.assertEqual(list(mod.imports), [])
        names = {e.name for e in mod.exports}
        self.assertTrue({"memory", "reserve", "scan", "out_ptr", "dropped", "long_lines",
                         "rules_ptr", "rules_len", "catalog_ptr", "catalog_len"} <= names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
