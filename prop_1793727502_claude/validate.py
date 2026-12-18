#!/usr/bin/env python3
"""Validate the Agent Subpoena & Data Demand Response clause dataset.

Usage:
    python validate.py              # validate clauses.json against schema.json and check clauses.csv matches
    python validate.py --write-csv  # regenerate clauses.csv from clauses.json, then validate
    python validate.py --summary    # validate and print coded summary tables

Standard library only. Exit code 0 = valid, 1 = problems found.
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIST_SEP = ";"

_TYPES = {
    "string": str,
    "boolean": bool,
    "array": list,
    "object": dict,
    "null": type(None),
}


def _type_ok(value, expected) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        py = _TYPES[name]
        if name == "boolean" and isinstance(value, bool):
            return True
        if name != "boolean" and isinstance(value, py) and not isinstance(value, bool):
            return True
    return False


def check_value(value, rule: dict, path: str, errors: list[str]) -> None:
    """Minimal JSON-Schema subset: type, enum, pattern, minLength, minItems, uniqueItems, items."""
    if "type" in rule and not _type_ok(value, rule["type"]):
        errors.append(f"{path}: expected type {rule['type']}, got {type(value).__name__}")
        return
    if "enum" in rule and value not in rule["enum"]:
        errors.append(f"{path}: {value!r} not in allowed values")
    if isinstance(value, str):
        if "pattern" in rule and not re.search(rule["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {rule['pattern']}")
        if "minLength" in rule and len(value) < rule["minLength"]:
            errors.append(f"{path}: shorter than {rule['minLength']}")
    if isinstance(value, list):
        if "minItems" in rule and len(value) < rule["minItems"]:
            errors.append(f"{path}: fewer than {rule['minItems']} items")
        if rule.get("uniqueItems") and len(set(map(json.dumps, value))) != len(value):
            errors.append(f"{path}: duplicate items")
        if "items" in rule:
            for i, item in enumerate(value):
                check_value(item, rule["items"], f"{path}[{i}]", errors)


def validate_record(rec: dict, schema: dict, idx: int) -> list[str]:
    errors: list[str] = []
    where = f"record {idx} ({rec.get('clause_id', '?')})"
    if not isinstance(rec, dict):
        return [f"{where}: not an object"]
    for key in schema["required"]:
        if key not in rec:
            errors.append(f"{where}: missing field {key}")
    if schema.get("additionalProperties") is False:
        for key in rec:
            if key not in schema["properties"]:
                errors.append(f"{where}: unexpected field {key}")
    for key, rule in schema["properties"].items():
        if key in rec:
            check_value(rec[key], rule, f"{where}.{key}", errors)
    # Cross-field consistency rules
    text = rec.get("clause_text", "")
    if isinstance(text, str) and isinstance(rec.get("excerpt_truncated"), bool):
        if ("[...]" in text) != rec["excerpt_truncated"]:
            errors.append(f"{where}: excerpt_truncated does not match presence of '[...]'")
    scope = rec.get("scope_data", [])
    if isinstance(scope, list) and "not_specified" in scope and len(scope) > 1:
        errors.append(f"{where}: 'not_specified' combined with other scope values")
    if rec.get("notice_code") == "not_addressed" and rec.get("notice_exceptions"):
        errors.append(f"{where}: notice exceptions listed but notice_code is not_addressed")
    return errors


def flatten(rec: dict, fields: list[str]) -> dict:
    row = {}
    for f in fields:
        v = rec.get(f)
        if isinstance(v, list):
            row[f] = LIST_SEP.join(v)
        elif isinstance(v, bool):
            row[f] = "true" if v else "false"
        elif v is None:
            row[f] = ""
        else:
            row[f] = v
    return row


def render_csv(records: list[dict], fields: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for rec in records:
        w.writerow(flatten(rec, fields))
    return buf.getvalue()


def compare_csv(records: list[dict], fields: list[str], csv_path: Path) -> list[str]:
    if not csv_path.exists():
        return [f"{csv_path.name} missing (run with --write-csv)"]
    with csv_path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    errors = []
    if len(rows) != len(records):
        errors.append(f"CSV has {len(rows)} rows, JSON has {len(records)} records")
    for rec, row in zip(records, rows):
        expected = flatten(rec, fields)
        for f in fields:
            if str(expected[f]) != row.get(f, None):
                errors.append(f"CSV mismatch in {rec.get('clause_id')} field {f}")
    return errors


def summary(records: list[dict]) -> str:
    out = []
    providers = Counter(r["provider"] for r in records)
    out.append(f"Clauses: {len(records)}   Providers: {len(providers)}   Source URLs: {len({r['source_url'] for r in records})}")
    for field in ("notice_code", "contest_code", "disclosure_standard", "document_type"):
        out.append(f"\n{field}:")
        for k, n in Counter(r[field] for r in records).most_common():
            out.append(f"  {k:32s} {n}")
    out.append("\nscope_data (multi-valued):")
    for k, n in Counter(s for r in records for s in r["scope_data"]).most_common():
        out.append(f"  {k:32s} {n}")
    for flag in ("mentions_logs", "mentions_memory", "mentions_weights", "minimization_commitment", "transparency_report_referenced"):
        out.append(f"{flag:32s} {sum(r[flag] for r in records)}")
    out.append("\nBest notice code per provider:")
    rank = ["notify_unless_prohibited", "reasonable_efforts_notify", "may_notify", "no_notice_commitment", "not_addressed"]
    for p in sorted(providers):
        best = min((r["notice_code"] for r in records if r["provider"] == p), key=rank.index)
        out.append(f"  {p:28s} {best}")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    schema = json.loads((HERE / "schema.json").read_text(encoding="utf-8"))
    records = json.loads((HERE / "clauses.json").read_text(encoding="utf-8"))
    fields = list(schema["properties"].keys())
    if "--write-csv" in argv:
        (HERE / "clauses.csv").write_text(render_csv(records, fields), encoding="utf-8", newline="")
    errors: list[str] = []
    if not isinstance(records, list):
        errors.append("clauses.json must be a JSON array")
        records = []
    for i, rec in enumerate(records):
        errors.extend(validate_record(rec, schema, i))
    ids = [r.get("clause_id") for r in records if isinstance(r, dict)]
    dupes = [k for k, n in Counter(ids).items() if n > 1]
    if dupes:
        errors.append(f"duplicate clause_id: {dupes}")
    if not errors:
        errors.extend(compare_csv(records, fields, HERE / "clauses.csv"))
    if errors:
        print(f"INVALID: {len(errors)} problem(s)")
        for e in errors[:50]:
            print("  -", e)
        return 1
    print(f"OK: {len(records)} clauses from {len({r['provider'] for r in records})} providers validate; CSV matches JSON.")
    if "--summary" in argv:
        print(summary(records))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
