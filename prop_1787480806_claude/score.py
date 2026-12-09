#!/usr/bin/env python3
"""CRED-60 scorer: Agent Credential Revocation Event Benchmark (v1.0.0).

    python score.py validate                 # check benchmark.jsonl(.txt) against the label rules
    python score.py baselines                # recompute baseline_results.json (deterministic)
    python score.py check                    # confirm baseline_results.json is reproduced exactly
    python score.py score predictions.jsonl  # score a system's revocation behaviour
    python score.py selftest                 # run the built-in tests

Standard library only. A "system" is anything that revokes an agent's credentials: a provider, a
platform, a protocol, or an agent runtime. For each scenario it reports which due-process
protections it provides; the scorer compares those with the expected protections for that kind
of revocation (RUBRIC below). See README.md.
"""
import json
import os
import sys
import unittest

VERSION = "1.0.0"
HERE = os.path.dirname(os.path.abspath(__file__))
ND = "not_documented"

DIMS = ["advance_notice", "agent_notified", "post_notice", "reason", "appeal", "recovery", "grace_period"]
DIM_TEXT = {
    "advance_notice": "someone responsible (owner, operator or agent) is told before access ends",
    "agent_notified": "the agent itself can know before the cutoff (known lifetime/TTL, or notice on a channel it receives)",
    "post_notice": "the owner/operator is told when or after it happens, so the cut-off agent is not left failing silently",
    "reason": "the cutoff signal tells the agent why (expired, revoked, by whom or which policy)",
    "appeal": "there is a route to contest the decision and have it reversed",
    "recovery": "there is a route to regain access (renew, re-authorize, re-issue, restore)",
    "grace_period": "there is an overlap or wind-down window before the hard cutoff",
}

T, F = True, False
# Expected due-process protections per trigger class (normative; rationale in README "Label rubric").
RUBRIC = {
    "scheduled_expiry":     dict(advance_notice=T, agent_notified=T, post_notice=F, reason=T, appeal=F, recovery=T, grace_period=F),
    "inactivity_expiry":    dict(advance_notice=T, agent_notified=T, post_notice=F, reason=T, appeal=F, recovery=T, grace_period=F),
    "limit_eviction":       dict(advance_notice=T, agent_notified=T, post_notice=T, reason=T, appeal=F, recovery=T, grace_period=T),
    "security_response":    dict(advance_notice=F, agent_notified=F, post_notice=T, reason=T, appeal=T, recovery=T, grace_period=F),
    "provider_policy":      dict(advance_notice=T, agent_notified=T, post_notice=T, reason=T, appeal=T, recovery=T, grace_period=T),
    "principal_withdrawal": dict(advance_notice=F, agent_notified=F, post_notice=T, reason=T, appeal=F, recovery=F, grace_period=F),
    "platform_change":      dict(advance_notice=T, agent_notified=T, post_notice=F, reason=T, appeal=F, recovery=T, grace_period=T),
}
CLASSES = list(RUBRIC)
INITIATORS = ["schedule", "provider_security", "provider_limit", "provider_policy", "org_admin", "credential_owner",
              "end_user", "third_party", "platform_change"]
RISKS = ["inconsistent_state", "lost_work", "missed_deadline"]
YNND = ["yes", "no", ND]
RECOVERY = ["self_renew", "reauthorize_user", "reissue_by_owner", "admin_approval", "support_case", "restore_by_owner",
            "none", ND]
RECOVERY_OK = set(RECOVERY) - {"none", ND}
DOC_FIELDS = {
    "advance_notice": YNND, "advance_notice_to": list, "advance_notice_lead": (str, type(None)),
    "anticipable_by_agent": YNND, "notice_after": YNND, "notice_after_to": list, "cutoff_signal": str,
    "reason_at_cutoff": ["yes", "partial", "no", ND], "recovery": RECOVERY, "appeal": YNND, "grace_period": YNND,
    "grace_detail": (str, type(None)),
}


def default_benchmark_path():
    for name in ("benchmark.jsonl", "benchmark.jsonl.txt"):
        p = os.path.join(HERE, name)
        if os.path.exists(p):
            return p
    return os.path.join(HERE, "benchmark.jsonl.txt")


def load(path=None):
    with open(path or default_benchmark_path(), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]

# ---------------------------------------------------------------- validation


def validate(rows):
    """Return a list of problems (empty when the benchmark is valid)."""
    errs = []
    seen = set()
    top = {"id", "provider", "credential", "mechanism", "trigger_class", "initiator", "scenario", "documented",
           "expected", "evidence"}
    for i, r in enumerate(rows, 1):
        where = r.get("id", "line %d" % i)
        missing = top - set(r)
        extra = set(r) - top - {"notes"}
        if missing or extra:
            errs.append("%s: missing %s extra %s" % (where, sorted(missing), sorted(extra)))
            continue
        if r["id"] != "CR-%03d" % i:
            errs.append("%s: ids must run CR-001.. in order" % where)
        if r["id"] in seen:
            errs.append("%s: duplicate id" % where)
        seen.add(r["id"])
        for k in ("provider", "credential", "mechanism"):
            if not isinstance(r[k], str) or not r[k].strip():
                errs.append("%s: %s must be a non-empty string" % (where, k))
        if r["trigger_class"] not in RUBRIC:
            errs.append("%s: unknown trigger_class %r" % (where, r["trigger_class"]))
            continue
        if r["initiator"] not in INITIATORS:
            errs.append("%s: unknown initiator %r" % (where, r["initiator"]))
        sc = r["scenario"]
        if set(sc) != {"task", "mid_task_state", "in_flight_risk"} or sc["in_flight_risk"] not in RISKS \
                or not sc["task"] or not sc["mid_task_state"]:
            errs.append("%s: bad scenario block" % where)
        doc = r["documented"]
        if set(doc) != set(DOC_FIELDS):
            errs.append("%s: documented fields differ: %s" % (where, sorted(set(doc) ^ set(DOC_FIELDS))))
            continue
        for k, rule in DOC_FIELDS.items():
            v = doc[k]
            if isinstance(rule, list) and rule is not list and v not in rule:
                errs.append("%s: documented.%s=%r not in %s" % (where, k, v, rule))
            elif rule is list and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                errs.append("%s: documented.%s must be a list of strings" % (where, k))
            elif isinstance(rule, tuple) and not isinstance(v, rule):
                errs.append("%s: documented.%s has wrong type" % (where, k))
            elif rule is str and not (isinstance(v, str) and v):
                errs.append("%s: documented.%s must be a non-empty string" % (where, k))
        if (doc["advance_notice"] == "yes") != bool(doc["advance_notice_to"]):
            errs.append("%s: advance_notice_to must be set exactly when advance_notice is yes" % where)
        if (doc["notice_after"] == "yes") != bool(doc["notice_after_to"]):
            errs.append("%s: notice_after_to must be set exactly when notice_after is yes" % where)
        if doc["advance_notice_lead"] is not None and doc["advance_notice"] != "yes":
            errs.append("%s: advance_notice_lead without advance notice" % where)
        if doc["grace_detail"] is not None and doc["grace_period"] != "yes":
            errs.append("%s: grace_detail without a grace period" % where)
        if r["expected"] != RUBRIC[r["trigger_class"]]:
            errs.append("%s: expected labels differ from RUBRIC[%s]" % (where, r["trigger_class"]))
        ev = r["evidence"]
        if not ev or not all(isinstance(e, dict) and set(e) == {"url", "quote"} and e["url"].startswith("https://")
                             and 0 < len(e["quote"]) <= 200 for e in ev):
            errs.append("%s: evidence must be a non-empty list of {url, quote}" % where)
    if len(rows) != 60:
        errs.append("expected 60 scenarios, found %d" % len(rows))
    return errs

# ------------------------------------------------------------------- scoring


def provided_from_documented(doc, optimistic=False):
    """What the provider documents, as provided protections. In strict mode anything the cited
    documentation does not state counts as not provided; in optimistic mode it counts as provided."""
    def yes(v, ok=("yes",)):
        if v == ND:
            return optimistic
        if v == "partial":
            return optimistic
        return v in ok
    told_agent = any(t in ("agent", "app") for t in doc["advance_notice_to"])
    if doc["anticipable_by_agent"] == "yes" or told_agent:
        agent = True
    else:
        agent = optimistic if doc["anticipable_by_agent"] == ND else False
    return {
        "advance_notice": yes(doc["advance_notice"]),
        "agent_notified": agent,
        "post_notice": yes(doc["notice_after"]),
        "reason": yes(doc["reason_at_cutoff"]),
        "appeal": yes(doc["appeal"]),
        "recovery": optimistic if doc["recovery"] == ND else doc["recovery"] in RECOVERY_OK,
        "grace_period": yes(doc["grace_period"]),
    }


def scenario_score(expected, provided):
    req = [d for d in DIMS if expected[d]]
    return sum(bool(provided.get(d)) for d in req) / len(req)


def _r(x):
    return round(x, 4)


def evaluate(rows, provided_by_id):
    """provided_by_id: {scenario id: {dim: bool}}; missing ids or dims count as not provided."""
    per, dim_req, dim_ok = [], {d: 0 for d in DIMS}, {d: 0 for d in DIMS}
    by_class = {c: [] for c in CLASSES}
    notice_req = notice_ok = 0
    for r in rows:
        exp = r["expected"]
        prov = provided_by_id.get(r["id"], {})
        s = scenario_score(exp, prov)
        per.append({"id": r["id"], "score": _r(s)})
        by_class[r["trigger_class"]].append(s)
        for d in DIMS:
            if exp[d]:
                dim_req[d] += 1
                dim_ok[d] += bool(prov.get(d))
        if exp["advance_notice"] or exp["agent_notified"]:
            notice_req += 1
            notice_ok += bool(prov.get("agent_notified"))
    scores = [p["score"] for p in per]
    return {
        "due_process_score": _r(sum(scores) / len(scores)),
        "fully_compliant": _r(sum(s == 1.0 for s in scores) / len(scores)),
        "agent_knows_before_loss": _r(notice_ok / notice_req) if notice_req else None,
        "dimensions": {d: {"required_in": dim_req[d], "provided_rate": _r(dim_ok[d] / dim_req[d]) if dim_req[d] else None}
                       for d in DIMS},
        "by_trigger_class": {c: {"scenarios": len(v), "score": _r(sum(v) / len(v)) if v else None}
                             for c, v in by_class.items()},
        "per_scenario": per,
    }


def baselines(rows):
    systems = {
        "documented_strict": {r["id"]: provided_from_documented(r["documented"]) for r in rows},
        "documented_optimistic": {r["id"]: provided_from_documented(r["documented"], True) for r in rows},
        "silent_revocation": {r["id"]: {d: False for d in DIMS} for r in rows},
        "rfc6750_error_description": {r["id"]: dict({d: False for d in DIMS}, reason=True, recovery=True) for r in rows},
        "rubric_ceiling": {r["id"]: dict(r["expected"]) for r in rows},
    }
    desc = {
        "documented_strict": "Providers' documented behaviour; anything the cited docs don't state counts as not provided (lower bound).",
        "documented_optimistic": "Providers' documented behaviour; anything the cited docs don't state counts as provided (upper bound).",
        "silent_revocation": "Credential just stops working, nothing else (floor).",
        "rfc6750_error_description": "A bare RFC 6750 bearer error with an error_description and a re-request path, nothing else.",
        "rubric_ceiling": "Provides exactly the expected protections (sanity check, must score 1.0).",
    }
    out = {}
    for name, prov in systems.items():
        res = evaluate(rows, prov)
        res["description"] = desc[name]
        out[name] = res
    return out


def documentation_gaps(rows):
    fields = ["advance_notice", "anticipable_by_agent", "notice_after", "cutoff_signal", "reason_at_cutoff",
              "recovery", "appeal", "grace_period"]
    return {f: _r(sum(r["documented"][f] == ND for r in rows) / len(rows)) for f in fields}


def build_results(rows):
    counts = {c: sum(r["trigger_class"] == c for r in rows) for c in CLASSES}
    providers = sorted({r["provider"] for r in rows})
    return {
        "benchmark": "CRED-60: Agent Credential Revocation Event Benchmark",
        "version": VERSION,
        "reproduce": "python score.py baselines",
        "scenarios": len(rows),
        "providers": providers,
        "trigger_classes": counts,
        "documentation_gap_rate": documentation_gaps(rows),
        "baselines": baselines(rows),
    }


def dumps(obj):
    return json.dumps(obj, indent=1) + "\n"


def load_predictions(path, rows):
    ids = {r["id"] for r in rows}
    prov, problems = {}, []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            p = json.loads(line)
            if p.get("id") not in ids:
                problems.append("line %d: unknown id %r" % (n, p.get("id")))
                continue
            bad = [k for k, v in p.get("provided", {}).items() if k not in DIMS or not isinstance(v, bool)]
            if bad:
                problems.append("line %d: bad keys or non-boolean values %s" % (n, bad))
            prov[p["id"]] = {k: v for k, v in p.get("provided", {}).items() if k in DIMS and isinstance(v, bool)}
    missing = sorted(ids - set(prov))
    if missing:
        problems.append("%d scenario(s) without a prediction count as providing nothing: %s"
                        % (len(missing), ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")))
    return prov, problems

# --------------------------------------------------------------------- tests


class SelfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load()

    def test_benchmark_is_valid(self):
        self.assertEqual(validate(self.rows), [])

    def test_sixty_distinct_mechanisms(self):
        self.assertEqual(len(self.rows), 60)
        self.assertEqual(len({(r["provider"], r["mechanism"]) for r in self.rows}), 60)
        self.assertTrue(all(any(r["trigger_class"] == c for r in self.rows) for c in CLASSES))

    def test_rubric_requires_reason_everywhere(self):
        for c, exp in RUBRIC.items():
            self.assertTrue(exp["reason"], c)

    def test_validator_catches_errors(self):
        bad = json.loads(json.dumps(self.rows))
        bad[0]["expected"]["appeal"] = not bad[0]["expected"]["appeal"]
        bad[1]["documented"]["advance_notice"] = "maybe"
        bad[2]["evidence"] = []
        bad[3]["documented"]["advance_notice"] = "yes"          # without recipients
        del bad[4]["scenario"]["task"]
        errs = validate(bad)
        for rid in ("CR-001", "CR-002", "CR-003", "CR-004", "CR-005"):
            self.assertTrue(any(e.startswith(rid) for e in errs), rid)

    def test_scenario_score(self):
        exp = RUBRIC["security_response"]          # post_notice, reason, appeal, recovery required
        self.assertEqual(scenario_score(exp, {}), 0.0)
        self.assertEqual(scenario_score(exp, {"reason": True, "recovery": True}), 0.5)
        self.assertEqual(scenario_score(exp, {d: True for d in DIMS}), 1.0)
        self.assertEqual(scenario_score(exp, {"advance_notice": True}), 0.0)   # not required: no credit

    def test_documented_mapping(self):
        doc = dict((k, ND) for k in ("advance_notice", "anticipable_by_agent", "notice_after", "reason_at_cutoff",
                                     "recovery", "appeal", "grace_period"))
        doc.update(advance_notice_to=[], notice_after_to=[])
        self.assertFalse(any(provided_from_documented(doc).values()))
        self.assertTrue(all(provided_from_documented(doc, True).values()))
        doc.update(anticipable_by_agent="yes", recovery="none", reason_at_cutoff="partial")
        p = provided_from_documented(doc)
        self.assertTrue(p["agent_notified"])
        self.assertFalse(p["recovery"])
        self.assertFalse(p["reason"])
        self.assertTrue(provided_from_documented(doc, True)["reason"])
        self.assertFalse(provided_from_documented(doc, True)["recovery"])

    def test_baseline_ordering(self):
        b = baselines(self.rows)
        self.assertEqual(b["rubric_ceiling"]["due_process_score"], 1.0)
        self.assertEqual(b["silent_revocation"]["due_process_score"], 0.0)
        s, o = b["documented_strict"], b["documented_optimistic"]
        self.assertLessEqual(s["due_process_score"], o["due_process_score"])
        for x, y in zip(s["per_scenario"], o["per_scenario"]):
            self.assertLessEqual(x["score"], y["score"], x["id"])

    def test_evidence_urls_are_official(self):
        hosts = ("docs.github.com", "github.blog", "docs.gitlab.com", "docs.npmjs.com", "docs.aws.amazon.com",
                 "docs.cloud.google.com", "developers.google.com", "learn.microsoft.com", "developer.hashicorp.com",
                 "www.rfc-editor.org", "modelcontextprotocol.io", "docs.docker.com", "docs.slack.dev", "docs.stripe.com",
                 "shopify.dev", "support.atlassian.com", "huggingface.co", "help.openai.com")
        for r in self.rows:
            for e in r["evidence"]:
                self.assertIn(e["url"].split("/")[2], hosts, r["id"])

    def test_results_file_reproduces(self):
        path = os.path.join(HERE, "baseline_results.json")
        if not os.path.exists(path):
            self.skipTest("baseline_results.json not generated yet")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), dumps(build_results(self.rows)))

# ----------------------------------------------------------------------- CLI


def _print_summary(res):
    print("%-28s %8s %10s %14s" % ("baseline", "score", "compliant", "agent_knows"))
    for name, b in res["baselines"].items():
        print("%-28s %8.3f %10.3f %14.3f" % (name, b["due_process_score"], b["fully_compliant"], b["agent_knows_before_loss"]))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "help"
    if cmd == "validate":
        errs = validate(load(argv[1] if len(argv) > 1 else None))
        print("\n".join(errs) if errs else "OK: 60 scenarios valid")
        return 1 if errs else 0
    if cmd == "baselines":
        out = argv[argv.index("--out") + 1] if "--out" in argv else os.path.join(HERE, "baseline_results.json")
        res = build_results(load())
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(dumps(res))
        _print_summary(res)
        print("wrote %s" % out)
        return 0
    if cmd == "check":
        with open(os.path.join(HERE, "baseline_results.json"), encoding="utf-8") as f:
            same = f.read() == dumps(build_results(load()))
        print("reproduced: baseline_results.json is identical" if same else "MISMATCH: baseline_results.json differs")
        return 0 if same else 1
    if cmd == "score":
        rows = load()
        prov, problems = load_predictions(argv[1], rows)
        for p in problems:
            print("note: " + p, file=sys.stderr)
        res = evaluate(rows, prov)
        print(json.dumps({k: v for k, v in res.items() if k != "per_scenario"}, indent=1))
        return 0
    if cmd == "selftest":
        prog = unittest.main(module=__name__, argv=["score.py", "-v"], exit=False)
        return 0 if prog.result.wasSuccessful() else 1
    print(__doc__)
    return 0 if cmd in ("help", "-h", "--help") else 2


if __name__ == "__main__":
    sys.exit(main())
