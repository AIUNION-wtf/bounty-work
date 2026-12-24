"""Tests for agent_retention. Run: python -m unittest test_agent_retention -v"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_retention as ar  # noqa: E402

NOW = 1_800_000_000.0  # fixed "now" so ages are deterministic
DAY = 86400


def touch(path: Path, age_days: float = 0.0, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    t = NOW - age_days * DAY
    os.utime(path, (t, t))
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name).resolve()
        self.root = self.dir / "data"
        self.root.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def policy(self, rules, **extra):
        data = {"version": 1, "agent_id": "test-agent", "root": "data", "rules": rules}
        data.update(extra)
        p = self.dir / "policy.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def load(self, rules, **extra):
        return ar.load_policy(self.policy(rules, **extra))

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = ar.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class ParsingTests(unittest.TestCase):
    def test_durations(self):
        self.assertEqual(ar.parse_duration("30d"), 30 * DAY)
        self.assertEqual(ar.parse_duration("12h"), 12 * 3600)
        self.assertEqual(ar.parse_duration("2w"), 14 * DAY)
        self.assertEqual(ar.parse_duration(90), 90)
        for bad in ("30", "3x", "-1d", True, None, -5):
            with self.assertRaises(ar.PolicyError):
                ar.parse_duration(bad)

    def test_sizes(self):
        self.assertEqual(ar.parse_size("1KB"), 1024)
        self.assertEqual(ar.parse_size("2mb"), 2 * 1024 ** 2)
        self.assertEqual(ar.parse_size("1.5G"), int(1.5 * 1024 ** 3))
        self.assertEqual(ar.parse_size(500), 500)
        for bad in ("lots", "1PB", -1):
            with self.assertRaises(ar.PolicyError):
                ar.parse_size(bad)

    def test_globs(self):
        g = ar.glob_to_regex
        self.assertTrue(g("logs/*.log").match("logs/a.log"))
        self.assertFalse(g("logs/*.log").match("logs/sub/a.log"))
        self.assertTrue(g("logs/**").match("logs/sub/deep/a.log"))
        self.assertTrue(g("**/*.tmp").match("a.tmp"))
        self.assertTrue(g("**/*.tmp").match("x/y/a.tmp"))
        self.assertTrue(g("a?.txt").match("ab.txt"))
        self.assertFalse(g("a?.txt").match("a/.txt"))
        self.assertTrue(g("logs\\*.log").match("logs/a.log"))  # Windows-style pattern

    def test_timestamps(self):
        self.assertEqual(ar.parse_timestamp("2020-01-01T00:00:00Z"), 1577836800.0)
        self.assertEqual(ar.parse_timestamp("2020-01-01T00:00:00"), 1577836800.0)
        self.assertEqual(ar.parse_timestamp(1577836800), 1577836800.0)
        self.assertEqual(ar.parse_timestamp(1577836800000), 1577836800.0)
        self.assertIsNone(ar.parse_timestamp("yesterday"))
        self.assertIsNone(ar.parse_timestamp(None))


class PolicyValidationTests(Base):
    def bad(self, rules, msg, **extra):
        with self.assertRaises(ar.PolicyError) as cm:
            self.load(rules, **extra)
        self.assertIn(msg, str(cm.exception))

    def test_valid(self):
        pol = self.load([{"name": "a", "include": ["*"], "max_age": "1d"}])
        self.assertEqual(pol.root, self.root)
        self.assertEqual(pol.agent_id, "test-agent")
        self.assertEqual(len(pol.digest), 64)

    def test_errors(self):
        self.bad([], "non-empty list")
        self.bad([{"name": "a", "include": ["*"]}], "at least one of")
        self.bad([{"name": "a", "max_age": "1d"}], "include must list")
        self.bad([{"name": "a", "include": ["*"], "max_age": "1d", "action": "shred"}], "action")
        self.bad([{"name": "a", "include": ["*"], "max_age": "1d", "action": "archive"}], "archive_dir")
        self.bad([{"name": "a", "include": ["*"], "max_age": "1d"},
                  {"name": "a", "include": ["*"], "max_age": "1d"}], "duplicate")
        self.bad([{"name": "a", "include": ["*"], "max_age": "1d", "bogus": 1}], "unknown keys")
        self.bad([{"name": "r", "type": "records", "file": "../x.jsonl", "max_records": 1}],
                 "inside the data root")
        self.bad([{"name": "r", "type": "records", "file": "m.jsonl", "max_age": "1d"}],
                 "timestamp_field")
        self.bad([{"name": "a", "include": ["*"], "max_count": -1}], "non-negative")
        self.bad([{"name": "a", "include": ["*"], "max_age": "1d"}], "unsupported policy version",
                 version=2)

    def test_agent_id_required(self):
        p = self.dir / "p.json"
        p.write_text(json.dumps({"root": "data", "rules": [{"name": "a", "include": ["*"],
                                                             "max_age": "1d"}]}))
        with self.assertRaises(ar.PolicyError):
            ar.load_policy(p)

    def test_filesystem_root_refused(self):
        anchor = Path(self.dir.anchor)
        with self.assertRaises(ar.PolicyError):
            self.load([{"name": "a", "include": ["*"], "max_age": "1d"}], root=str(anchor))


class FileRuleTests(Base):
    def plan_paths(self, pol):
        return sorted(a.path for a in ar.build_plan(pol, NOW).files)

    def test_max_age(self):
        touch(self.root / "logs/old.log", 10)
        touch(self.root / "logs/new.log", 1)
        pol = self.load([{"name": "logs", "include": ["logs/*.log"], "max_age": "7d"}])
        self.assertEqual(self.plan_paths(pol), ["logs/old.log"])

    def test_max_count_and_keep_min(self):
        for i in range(5):
            touch(self.root / f"t/{i}.json", age_days=i)  # 0 newest .. 4 oldest
        pol = self.load([{"name": "t", "include": ["t/*"], "max_count": 2}])
        self.assertEqual(self.plan_paths(pol), ["t/2.json", "t/3.json", "t/4.json"])
        pol = self.load([{"name": "t", "include": ["t/*"], "max_age": "0s", "keep_min": 3}])
        self.assertEqual(self.plan_paths(pol), ["t/3.json", "t/4.json"])

    def test_max_total_size_drops_oldest(self):
        for i in range(4):
            touch(self.root / f"c/{i}.bin", age_days=i, size=100)
        pol = self.load([{"name": "c", "include": ["c/**"], "max_total_size": 250}])
        self.assertEqual(self.plan_paths(pol), ["c/2.bin", "c/3.bin"])

    def test_exclude_and_protect(self):
        touch(self.root / "c/index.json", 100)
        touch(self.root / "c/a.dat", 100)
        touch(self.root / "c/b.keep", 100)
        touch(self.root / "identity/key.json", 100)
        pol = self.load([{"name": "all", "include": ["**"], "exclude": ["c/index.json"],
                          "max_age": "1d"}], protect=["**/*.keep", "identity/**"])
        self.assertEqual(self.plan_paths(pol), ["c/a.dat"])

    def test_first_matching_rule_wins(self):
        touch(self.root / "logs/a.log", 5)
        pol = self.load([{"name": "keep-logs", "include": ["logs/**"], "max_age": "30d"},
                         {"name": "everything", "include": ["**"], "max_age": "1d"}])
        self.assertEqual(self.plan_paths(pol), [])

    def test_never_touches_policy_or_audit_log(self):
        # Policy file placed inside the root, and an existing audit log, both very old.
        pol_path = self.root / "policy.json"
        pol_path.write_text(json.dumps({"version": 1, "agent_id": "a", "root": ".",
                                        "rules": [{"name": "all", "include": ["**"],
                                                   "max_age": "1s"}]}))
        os.utime(pol_path, (NOW - 99 * DAY, NOW - 99 * DAY))
        touch(self.root / ".retention/audit.jsonl", 99)
        touch(self.root / "junk.txt", 99)
        pol = ar.load_policy(pol_path)
        self.assertEqual(self.plan_paths(pol), ["junk.txt"])

    @unittest.skipIf(sys.platform == "win32" and not hasattr(os, "symlink"), "no symlinks")
    def test_symlinks_not_followed(self):
        outside = self.dir / "outside"
        touch(outside / "precious.txt", 100)
        try:
            os.symlink(outside, self.root / "link", target_is_directory=True)
            os.symlink(outside / "precious.txt", self.root / "file-link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted on this system")
        pol = self.load([{"name": "all", "include": ["**"], "max_age": "1s"}])
        self.assertEqual(self.plan_paths(pol), [])
        ar.enforce(pol, now=NOW)
        self.assertTrue((outside / "precious.txt").exists())

    def test_enforce_delete_with_audit(self):
        f = touch(self.root / "scratch/sub/tmp.txt", 3)
        keep = touch(self.root / "scratch/fresh.txt", 0)
        pol = self.load([{"name": "scratch", "include": ["scratch/**"], "max_age": "1d"}])
        res = ar.enforce(pol, now=NOW)
        self.assertEqual(res.errors, [])
        self.assertFalse(f.exists())
        self.assertFalse((self.root / "scratch/sub").exists())  # emptied dir pruned
        self.assertTrue(keep.exists())
        self.assertEqual(len(res.done), 1)
        e = res.done[0]
        self.assertEqual(e["path"], "scratch/sub/tmp.txt")
        self.assertEqual(e["agent_id"], "test-agent")
        self.assertEqual(len(e["sha256"]), 64)
        ok, n, _ = ar.verify_audit_log(pol.audit_log)
        self.assertTrue(ok)
        self.assertEqual(n, 1)

    def test_enforce_archive(self):
        touch(self.root / "t/old.json", 40)
        pol = self.load([{"name": "t", "include": ["t/*"], "max_age": "30d", "action": "archive"}],
                        archive_dir=".retention/archive")
        res = ar.enforce(pol, now=NOW)
        self.assertEqual(res.errors, [])
        self.assertFalse((self.root / "t/old.json").exists())
        self.assertTrue((self.root / ".retention/archive/t/old.json").exists())
        # Archived files are not re-planned on the next run.
        self.assertEqual(ar.build_plan(pol, NOW + 400 * DAY).files, [])

    def test_stale_plan_does_not_delete_modified_file(self):
        f = touch(self.root / "s/a.txt", 5)
        pol = self.load([{"name": "s", "include": ["s/*"], "max_age": "1d"}])
        plan = ar.build_plan(pol, NOW)
        f.write_bytes(b"new important content")  # agent rewrote it after planning
        res = ar.enforce(pol, plan)
        self.assertTrue(f.exists())
        self.assertEqual(len(res.errors), 1)
        self.assertEqual(res.done, [])

    def test_idempotent(self):
        touch(self.root / "s/a.txt", 5)
        pol = self.load([{"name": "s", "include": ["s/*"], "max_age": "1d"}])
        self.assertEqual(len(ar.enforce(pol, now=NOW).done), 1)
        self.assertEqual(len(ar.enforce(pol, now=NOW).done), 0)


class RecordRuleTests(Base):
    def write_jsonl(self, rows, extra_lines=()):
        p = self.root / "memory/events.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(r) for r in rows] + list(extra_lines)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def test_prune_by_age_and_count(self):
        rows = [{"ts": ar._iso(NOW - d * DAY), "n": d} for d in (100, 50, 20, 10, 5, 1)]
        p = self.write_jsonl(rows, ["not json at all", json.dumps({"n": "no-ts"})])
        pol = self.load([{"name": "mem", "type": "records", "file": "memory/events.jsonl",
                          "timestamp_field": "ts", "max_age": "30d", "max_records": 5}])
        plan = ar.build_plan(pol, NOW)
        self.assertEqual(len(plan.records), 1)
        r = plan.records[0]
        # 2 too old (100d, 50d); 6 left (4 dated + 2 unparsed) > 5 -> drop 1 more (oldest = 20d)
        self.assertEqual(r.reasons, {"max_age": 2, "max_records": 1})
        self.assertEqual(r.remove, 3)
        self.assertTrue(any("no readable timestamp" in w for w in plan.warnings))
        res = ar.enforce(pol, plan)
        self.assertEqual(res.errors, [])
        kept = p.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(kept), 5)
        self.assertIn("not json at all", kept)
        dated = [json.loads(l) for l in kept if l.startswith("{")]
        self.assertEqual([o["n"] for o in dated if "ts" in o], [10, 5, 1])
        self.assertEqual(res.done[0]["records_removed"], 3)
        self.assertTrue(ar.verify_audit_log(pol.audit_log)[0])

    def test_unicode_line_separator_preserved(self):
        rows = [{"ts": ar._iso(NOW), "text": "a b"}]
        p = self.root / "memory/events.jsonl"
        p.parent.mkdir(parents=True)
        old = json.dumps({"ts": ar._iso(NOW - 99 * DAY)})
        p.write_text(old + "\n" + json.dumps(rows[0], ensure_ascii=False) + "\n", encoding="utf-8")
        pol = self.load([{"name": "mem", "type": "records", "file": "memory/events.jsonl",
                          "timestamp_field": "ts", "max_age": "1d"}])
        ar.enforce(pol, now=NOW)
        kept = [json.loads(l) for l in p.read_text(encoding="utf-8").split("\n") if l]
        self.assertEqual(kept, rows)

    def test_records_file_not_deleted_by_file_rule(self):
        p = self.write_jsonl([{"ts": ar._iso(NOW)}])
        os.utime(p, (NOW - 99 * DAY, NOW - 99 * DAY))
        pol = self.load([{"name": "mem", "type": "records", "file": "memory/events.jsonl",
                          "timestamp_field": "ts", "max_age": "1d"},
                         {"name": "all", "include": ["**"], "max_age": "1d"}])
        self.assertEqual(ar.build_plan(pol, NOW).files, [])

    def test_missing_records_file_is_fine(self):
        pol = self.load([{"name": "mem", "type": "records", "file": "nope.jsonl", "max_records": 1}])
        self.assertEqual(ar.build_plan(pol, NOW).records, [])


class AuditTests(Base):
    def test_tamper_detected(self):
        touch(self.root / "a.txt", 5)
        touch(self.root / "b.txt", 5)
        pol = self.load([{"name": "all", "include": ["*.txt"], "max_age": "1d"}])
        ar.enforce(pol, now=NOW)
        lines = pol.audit_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        e = json.loads(lines[0])
        e["path"] = "something-else.txt"
        pol.audit_log.write_text(json.dumps(e) + "\n" + lines[1] + "\n", encoding="utf-8")
        ok, _n, msg = ar.verify_audit_log(pol.audit_log)
        self.assertFalse(ok)
        self.assertIn("line 1", msg)
        # Deleting an entry breaks the chain too.
        pol.audit_log.write_text(lines[1] + "\n", encoding="utf-8")
        self.assertFalse(ar.verify_audit_log(pol.audit_log)[0])


class CliTests(Base):
    def test_init_validate_plan_enforce_verify(self):
        pol = self.dir / "policy.json"
        code, out, _ = self.cli("init", str(pol))
        self.assertEqual(code, 0)
        self.assertEqual(self.cli("init", str(pol))[0], 1)  # refuses to overwrite
        code, out, _ = self.cli("validate", str(pol), "--root", str(self.root), "--json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

        touch(self.root / "scratch/x.tmp", 3)
        touch(self.root / "identity/self.json", 999)
        when = ar._iso(NOW)
        code, out, _ = self.cli("plan", str(pol), "--root", str(self.root), "--now", when, "--json")
        self.assertEqual(code, 0)
        plan = json.loads(out)
        self.assertEqual([f["path"] for f in plan["files"]], ["scratch/x.tmp"])

        # enforce without --yes is a dry run
        code, out, _ = self.cli("enforce", str(pol), "--root", str(self.root), "--now", when, "--json")
        self.assertFalse(json.loads(out)["applied"])
        self.assertTrue((self.root / "scratch/x.tmp").exists())

        code, out, _ = self.cli("enforce", str(pol), "--root", str(self.root), "--now", when,
                                "--yes", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["done"]), 1)
        self.assertFalse((self.root / "scratch/x.tmp").exists())
        self.assertTrue((self.root / "identity/self.json").exists())

        code, out, _ = self.cli("verify-audit", str(pol), "--root", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("1 entries verified", out)

    def test_bad_policy_exit_code(self):
        p = self.dir / "bad.json"
        p.write_text("{not json", encoding="utf-8")
        code, _out, err = self.cli("validate", str(p))
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)

    def test_enforce_refuses_tampered_log(self):
        touch(self.root / "a.txt", 5)
        p = self.policy([{"name": "all", "include": ["*.txt"], "max_age": "1d"}])
        log = self.root / ".retention/audit.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text('{"prev": "bogus", "hash": "x"}\n', encoding="utf-8")
        code, _o, err = self.cli("enforce", str(p), "--yes", "--now", ar._iso(NOW))
        self.assertEqual(code, 3)
        self.assertTrue((self.root / "a.txt").exists())

    def test_example_policy_file_is_valid(self):
        example = Path(__file__).resolve().parent / "example_policy.json"
        if not example.exists():
            self.skipTest("example_policy.json not present")
        pol = ar.load_policy(example, root_override=self.root)
        self.assertEqual(pol.agent_id, "agent-example-001")


if __name__ == "__main__":
    unittest.main()
