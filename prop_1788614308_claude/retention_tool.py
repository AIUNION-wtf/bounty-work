#!/usr/bin/env python3
"""Validate retention_clauses.json and (re)generate retention_clauses.csv from it.

Usage:
    python retention_tool.py validate          # check JSON against the schema rules
    python retention_tool.py csv               # write retention_clauses.csv from the JSON
    python retention_tool.py check-csv         # confirm the CSV matches the JSON exactly
    python retention_tool.py stats             # print counts by provider / period class

Only the Python standard library is used. The JSON file is the source of truth;
the CSV is a flattened export of it (list fields joined with "; ").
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
JSON_PATH = HERE / "retention_clauses.json"
CSV_PATH = HERE / "retention_clauses.csv"

FIELDS = [
    "id",
    "provider",
    "product",
    "document",
    "source_url",
    "accessed",
    "clause_text",
    "data_covered",
    "retention_period",
    "retention_days",
    "period_class",
    "deletion_rights",
    "opt_out",
    "notes",
]
LIST_FIELDS = {"data_covered"}
DATA_COVERED_VALUES = {"prompts", "outputs", "logs", "agent_state", "files", "cache", "metadata", "account"}
PERIOD_CLASSES = {
    "not_stored",        # provider says inputs/outputs are not stored / not retained after processing
    "fixed_days",        # a fixed or maximum number of days / hours (retention_days set)
    "until_deleted",     # kept until the customer deletes it (or the account is closed)
    "customer_set",      # customer configures the retention period
    "as_needed",         # open-ended "as long as necessary" language
}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^RC-\d{3}$")


def load(path: Path = JSON_PATH) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def validate(doc: dict) -> list[str]:
    """Return a list of error strings (empty list means valid)."""
    errors: list[str] = []
    clauses = doc.get("clauses")
    if not isinstance(clauses, list):
        return ["top-level 'clauses' must be a list"]
    seen_ids: set[str] = set()
    seen_text: set[tuple[str, str]] = set()
    for i, c in enumerate(clauses):
        where = f"clause[{i}] ({c.get('id', '?')})"
        missing = [f for f in FIELDS if f not in c]
        extra = [f for f in c if f not in FIELDS]
        if missing:
            errors.append(f"{where}: missing fields {missing}")
            continue
        if extra:
            errors.append(f"{where}: unknown fields {extra}")
        if not ID_RE.match(c["id"]):
            errors.append(f"{where}: id must look like RC-001")
        if c["id"] in seen_ids:
            errors.append(f"{where}: duplicate id")
        seen_ids.add(c["id"])
        for f in ("provider", "product", "document", "clause_text", "retention_period", "deletion_rights", "opt_out"):
            if not isinstance(c[f], str) or not c[f].strip():
                errors.append(f"{where}: '{f}' must be a non-empty string")
        if not str(c["source_url"]).startswith("https://"):
            errors.append(f"{where}: source_url must be https")
        if not DATE_RE.match(str(c["accessed"])):
            errors.append(f"{where}: accessed must be YYYY-MM-DD")
        if not isinstance(c["data_covered"], list) or not c["data_covered"]:
            errors.append(f"{where}: data_covered must be a non-empty list")
        else:
            bad = set(c["data_covered"]) - DATA_COVERED_VALUES
            if bad:
                errors.append(f"{where}: data_covered has unknown values {sorted(bad)}")
        if c["period_class"] not in PERIOD_CLASSES:
            errors.append(f"{where}: period_class must be one of {sorted(PERIOD_CLASSES)}")
        rd = c["retention_days"]
        if c["period_class"] == "fixed_days":
            if not isinstance(rd, (int, float)) or isinstance(rd, bool) or rd < 0:
                errors.append(f"{where}: fixed_days clauses need a numeric retention_days >= 0")
        elif c["period_class"] == "not_stored":
            if rd not in (0, None):
                errors.append(f"{where}: not_stored clauses need retention_days 0 or null")
        elif rd is not None:
            errors.append(f"{where}: retention_days must be null unless period_class is fixed_days/not_stored")
        if c["notes"] is not None and not isinstance(c["notes"], str):
            errors.append(f"{where}: notes must be a string or null")
        key = (c["provider"], c["clause_text"])
        if key in seen_text:
            errors.append(f"{where}: duplicate clause_text for the same provider")
        seen_text.add(key)
    return errors


def to_rows(doc: dict) -> list[dict]:
    rows = []
    for c in doc["clauses"]:
        row = {}
        for f in FIELDS:
            v = c[f]
            if f in LIST_FIELDS:
                v = "; ".join(v)
            elif v is None:
                v = ""
            row[f] = v
        rows.append(row)
    return rows


def render_csv(doc: dict) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    w.writeheader()
    for row in to_rows(doc):
        w.writerow(row)
    return buf.getvalue()


def check_csv(doc: dict, path: Path = CSV_PATH) -> list[str]:
    expected = render_csv(doc)
    actual = path.read_text(encoding="utf-8")
    if actual != expected:
        return [f"{path.name} is out of date; run: python retention_tool.py csv"]
    return []


def stats(doc: dict) -> str:
    cs = doc["clauses"]
    providers = Counter(c["provider"] for c in cs)
    classes = Counter(c["period_class"] for c in cs)
    lines = [f"clauses: {len(cs)}", f"providers: {len(providers)}", "by period_class:"]
    lines += [f"  {k}: {v}" for k, v in sorted(classes.items())]
    lines.append("by provider:")
    lines += [f"  {k}: {v}" for k, v in sorted(providers.items())]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "validate"
    doc = load()
    if cmd == "validate":
        errs = validate(doc)
    elif cmd == "csv":
        errs = validate(doc)
        if not errs:
            CSV_PATH.write_text(render_csv(doc), encoding="utf-8", newline="")
            print(f"wrote {CSV_PATH.name} ({len(doc['clauses'])} rows)")
    elif cmd == "check-csv":
        errs = validate(doc) + check_csv(doc)
    elif cmd == "stats":
        print(stats(doc))
        return 0
    else:
        print(__doc__)
        return 2
    for e in errs:
        print("ERROR:", e)
    if not errs and cmd != "csv":
        print(f"OK: {len(doc['clauses'])} clauses")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
