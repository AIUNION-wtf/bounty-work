#!/usr/bin/env python3
"""Validate statements.json against schema.json and check statements.csv matches it.

Standard library only. Implements the subset of JSON Schema used by schema.json
(type, required, additionalProperties, enum, pattern, min/maxLength,
minimum/maximum, minItems, $ref) plus cross-field checks the schema cannot express.

Usage:
    python validate.py            # validate, exit 1 on any error
    python validate.py --stats    # also print counts by lab / topic / stance
"""
import csv
import datetime
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
SCORES = {"supportive": 2, "exploratory": 1, "neutral": 0, "control_first": -1, "rejecting": -2}
TYPES = {"object": dict, "array": list, "string": str, "integer": int}


def check(node, schema, root, path, errors):
    if "$ref" in schema:
        ref = schema["$ref"].split("/")[1:]
        target = root
        for part in ref:
            target = target[part]
        return check(node, target, root, path, errors)
    t = schema.get("type")
    if t and not (isinstance(node, TYPES[t]) and not (t == "integer" and isinstance(node, bool))):
        errors.append(f"{path}: expected {t}")
        return
    if "enum" in schema and node not in schema["enum"]:
        errors.append(f"{path}: {node!r} not in {schema['enum']}")
    if isinstance(node, str):
        if len(node) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(node) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], node):
            errors.append(f"{path}: does not match {schema['pattern']}")
        if schema.get("format") == "date":
            try:
                datetime.date.fromisoformat(node)
            except ValueError:
                errors.append(f"{path}: not a valid date")
    if isinstance(node, int):
        if "minimum" in schema and node < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and node > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")
    if isinstance(node, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in node:
                errors.append(f"{path}: missing {key}")
        for key, value in node.items():
            if key in props:
                check(value, props[key], root, f"{path}.{key}", errors)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected field {key}")
    if isinstance(node, list):
        if len(node) < schema.get("minItems", 0):
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        for i, item in enumerate(node):
            check(item, schema.get("items", {}), root, f"{path}[{i}]", errors)


def cross_checks(doc, errors):
    rows = doc.get("statements", [])
    if doc.get("count") != len(rows):
        errors.append(f"count is {doc.get('count')} but there are {len(rows)} statements")
    ids = Counter(r.get("id") for r in rows)
    errors += [f"duplicate id {i}" for i, n in ids.items() if n > 1]
    seen = Counter((r.get("url"), r.get("quote")) for r in rows)
    errors += [f"duplicate quote from {u}" for (u, _), n in seen.items() if n > 1]
    by_source = {}
    today = datetime.date.today().isoformat()
    for r in rows:
        rid = r.get("id")
        if SCORES.get(r.get("stance")) != r.get("stance_score"):
            errors.append(f"{rid}: stance_score does not match stance")
        if r.get("date", "") > r.get("verified_on", ""):
            errors.append(f"{rid}: date is after verified_on")
        if r.get("verified_on", "") > today:
            errors.append(f"{rid}: verified_on is in the future")
        meta = (r.get("lab"), r.get("url"), r.get("date"), r.get("title"))
        prev = by_source.setdefault(r.get("source_id"), meta)
        if prev != meta:
            errors.append(f"{rid}: source_id {r.get('source_id')} has inconsistent lab/url/date/title")
        q = r.get("quote", "")
        if q != q.strip() or q.startswith(("\"", "“")):
            errors.append(f"{rid}: quote has surrounding whitespace or quote marks")


def check_csv(doc, csv_path, errors):
    rows = doc.get("statements", [])
    with open(csv_path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames
        csv_rows = list(reader)
    if rows and header != list(rows[0].keys()):
        errors.append("CSV header does not match JSON field order")
    if len(csv_rows) != len(rows):
        errors.append(f"CSV has {len(csv_rows)} rows, JSON has {len(rows)}")
    for j, c in zip(rows, csv_rows):
        for key, value in j.items():
            if str(value) != c.get(key):
                errors.append(f"CSV row {j['id']} differs in {key}")


def stats(doc):
    rows = doc["statements"]
    print(f"{len(rows)} statements, {len({r['source_id'] for r in rows})} source pages, "
          f"{len({r['lab'] for r in rows})} labs, dates {min(r['date'] for r in rows)} to {max(r['date'] for r in rows)}")
    for field in ("lab", "topic", "stance", "statement_type"):
        print(f"\nby {field}:")
        for k, n in Counter(r[field] for r in rows).most_common():
            print(f"  {k:28s} {n}")
    print("\nmean stance_score by lab and topic (n):")
    groups = {}
    for r in rows:
        groups.setdefault((r["lab"], r["topic"]), []).append(r["stance_score"])
    for (lab, topic), xs in sorted(groups.items()):
        print(f"  {lab:16s} {topic:20s} {sum(xs) / len(xs):+.2f} ({len(xs)})")


def validate(folder=HERE):
    errors = []
    with open(os.path.join(folder, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    with open(os.path.join(folder, "statements.json"), encoding="utf-8") as f:
        doc = json.load(f)
    check(doc, schema, schema, "$", errors)
    cross_checks(doc, errors)
    check_csv(doc, os.path.join(folder, "statements.csv"), errors)
    return doc, errors


def main(argv):
    doc, errors = validate()
    for e in errors:
        print("ERROR", e)
    if "--stats" in argv and not errors:
        stats(doc)
    print("OK" if not errors else f"{len(errors)} error(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
