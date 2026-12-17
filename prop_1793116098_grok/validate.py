#!/usr/bin/env python3
"""Validate the Agent Orphaning Policy Dataset and regenerate the CSV.

Standard library only. Checks policies.json against the rules in schema.json
(a subset of JSON Schema: required fields, enums, types, patterns, bounds, no extra
fields), checks the continuity-score coding rule, and checks that policies.csv
matches the JSON row for row.

Usage:
    python validate.py                 # validate JSON + CSV, print summary
    python validate.py --write-csv     # regenerate policies.csv from policies.json, then validate
    python validate.py --dir PATH      # use dataset files in another folder
"""
import argparse
import csv
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

CSV_FIELDS = [
    "id", "entity", "policy_name", "source_type", "sector", "jurisdiction", "url",
    "accessed", "account_fate", "content_access", "funds_handling",
    "predeath_designation", "designation_mechanism", "inactivity_trigger_months",
    "who_may_act", "proof_required", "transferability", "mentions_automation",
    "continuity_score", "evidence_quote", "notes",
]
LIST_SEP = "; "


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _type_ok(value, spec_type):
    types = spec_type if isinstance(spec_type, list) else [spec_type]
    for t in types:
        if t == "null" and value is None:
            return True
        if t == "string" and isinstance(value, str):
            return True
        if t == "boolean" and isinstance(value, bool):
            return True
        if t == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if t == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
        if t == "array" and isinstance(value, list):
            return True
        if t == "object" and isinstance(value, dict):
            return True
    return False


def check_field(name, value, spec, where):
    errs = []
    if "enum" in spec and value not in spec["enum"]:
        errs.append(f"{where}.{name}: {value!r} not in {spec['enum']}")
        return errs
    if "type" in spec and not _type_ok(value, spec["type"]):
        errs.append(f"{where}.{name}: wrong type {type(value).__name__}, expected {spec['type']}")
        return errs
    if isinstance(value, str):
        if "pattern" in spec and not re.search(spec["pattern"], value):
            errs.append(f"{where}.{name}: {value!r} does not match {spec['pattern']}")
        if len(value) < spec.get("minLength", 0):
            errs.append(f"{where}.{name}: empty")
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            errs.append(f"{where}.{name}: longer than {spec['maxLength']}")
        if spec.get("format") == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            errs.append(f"{where}.{name}: not YYYY-MM-DD")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in spec and value < spec["minimum"]:
            errs.append(f"{where}.{name}: below {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            errs.append(f"{where}.{name}: above {spec['maximum']}")
    if isinstance(value, list) and "items" in spec:
        for i, item in enumerate(value):
            errs += check_field(f"{name}[{i}]", item, spec["items"], where)
    return errs


def expected_continuity(p):
    """Codebook rule for continuity_score (see README, 'Continuity score')."""
    fate = p["account_fate"]
    if fate in ("transfer_to_successor",) or p["transferability"] == "transfer_on_death":
        return 3
    if fate in ("memorialize", "governed_by_user_direction", "family_choice", "heir_access"):
        return 2
    if p["content_access"] in ("partial", "full", "user_directed", "court_order_only") or p["funds_handling"] in (
        "paid_to_estate", "transfer_to_heir_account", "check_in_decedent_name", "case_by_case"
    ):
        return 1
    return 0


def validate_data(data, schema):
    errs = []
    for key in schema["required"]:
        if key not in data:
            errs.append(f"top-level: missing {key}")
    policies = data.get("policies", [])
    if len(policies) < schema["properties"]["policies"]["minItems"]:
        errs.append(f"top-level: only {len(policies)} policies, need {schema['properties']['policies']['minItems']}")
    pspec = schema["$defs"]["policy"]
    props = pspec["properties"]
    seen_ids, seen_urls = set(), set()
    for idx, p in enumerate(policies):
        where = p.get("id", f"policies[{idx}]")
        for key in pspec["required"]:
            if key not in p:
                errs.append(f"{where}: missing {key}")
        for key in p:
            if key not in props:
                errs.append(f"{where}: unexpected field {key}")
        for key, value in p.items():
            if key in props:
                errs += check_field(key, value, props[key], where)
        if p.get("id") in seen_ids:
            errs.append(f"{where}: duplicate id")
        seen_ids.add(p.get("id"))
        if p.get("url") in seen_urls:
            errs.append(f"{where}: duplicate url {p.get('url')}")
        seen_urls.add(p.get("url"))
        if p.get("predeath_designation") is False and p.get("designation_mechanism"):
            errs.append(f"{where}: designation_mechanism set but predeath_designation is false")
        if p.get("predeath_designation") is True and not p.get("designation_mechanism"):
            errs.append(f"{where}: predeath_designation true but no designation_mechanism")
        try:
            exp = expected_continuity(p)
            if p.get("continuity_score") != exp:
                errs.append(f"{where}: continuity_score {p.get('continuity_score')} but codebook rule gives {exp}")
        except KeyError:
            pass
    return errs


def to_csv_row(p):
    row = {}
    for k in CSV_FIELDS:
        v = p[k]
        if isinstance(v, list):
            v = LIST_SEP.join(v)
        elif isinstance(v, bool):
            v = "true" if v else "false"
        elif v is None:
            v = ""
        row[k] = str(v)
    return row


def render_csv(policies):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    w.writeheader()
    for p in policies:
        w.writerow(to_csv_row(p))
    return buf.getvalue()


def check_csv(csv_path, policies):
    errs = []
    with open(csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != len(policies):
        return [f"CSV has {len(rows)} rows, JSON has {len(policies)}"]
    for row, p in zip(rows, policies):
        exp = to_csv_row(p)
        for k in CSV_FIELDS:
            if row.get(k) != exp[k]:
                errs.append(f"CSV {p['id']}.{k} differs from JSON")
    return errs


def summary(policies):
    lines = [f"policies: {len(policies)}"]
    for field in ("source_type", "sector", "account_fate", "content_access", "funds_handling", "continuity_score"):
        c = Counter(p[field] for p in policies)
        lines.append(f"{field}: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0])))))
    n = len(policies)
    pre = sum(p["predeath_designation"] for p in policies)
    inact = sum(p["inactivity_trigger_months"] is not None for p in policies)
    auto = sum(p["mentions_automation"] for p in policies)
    lines.append(f"predeath_designation: {pre}/{n}")
    lines.append(f"inactivity trigger stated: {inact}/{n}")
    lines.append(f"mentions bots/AI/automation: {auto}/{n}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parent))
    ap.add_argument("--write-csv", action="store_true")
    args = ap.parse_args(argv)
    d = Path(args.dir)
    data = load(d / "policies.json")
    schema = load(d / "schema.json")
    if args.write_csv:
        (d / "policies.csv").write_text(render_csv(data["policies"]), encoding="utf-8", newline="")
    errs = validate_data(data, schema)
    csv_path = d / "policies.csv"
    if csv_path.exists():
        errs += check_csv(csv_path, data["policies"])
    else:
        errs.append("policies.csv missing (run with --write-csv)")
    if errs:
        print("INVALID")
        for e in errs:
            print(" -", e)
        return 1
    print("OK")
    print(summary(data["policies"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
