#!/usr/bin/env python3
"""Validate the Agent Clone Permission Terms dataset (standard library only).

Usage:
    python validate.py                 # validate files next to this script
    python validate.py DIR             # validate clone_terms.csv/.json + schema.json in DIR
    python validate.py --stats [DIR]   # also print counts by stance/subject/action

Checks: every record matches schema.json (required fields, no extra fields, enums,
patterns), record_ids are unique, each source_id maps to exactly one URL, the CSV
and JSON hold identical records, quotes contain no inserted ellipses, and there are
at least 40 distinct sources. Exit code 0 = valid, 1 = problems found.
"""
import csv
import json
import os
import re
import sys
from collections import Counter

MIN_SOURCES = 40


def load(directory):
    with open(os.path.join(directory, "schema.json"), encoding="utf-8") as fh:
        schema = json.load(fh)
    with open(os.path.join(directory, "clone_terms.json"), encoding="utf-8") as fh:
        doc = json.load(fh)
    with open(os.path.join(directory, "clone_terms.csv"), encoding="utf-8", newline="") as fh:
        csv_rows = list(csv.DictReader(fh))
    return schema, doc, csv_rows


def check_record(rec, schema, where):
    errs = []
    props = schema["properties"]
    for field in schema["required"]:
        if field not in rec:
            errs.append("%s: missing field %s" % (where, field))
    if schema.get("additionalProperties") is False:
        for field in rec:
            if field not in props:
                errs.append("%s: unexpected field %s" % (where, field))
    for field, rule in props.items():
        val = rec.get(field)
        if val is None:
            continue
        if not isinstance(val, str):
            errs.append("%s: %s must be a string" % (where, field))
            continue
        if len(val.strip()) < rule.get("minLength", 0):
            errs.append("%s: %s is empty" % (where, field))
        if "enum" in rule and val not in rule["enum"]:
            errs.append("%s: %s=%r not in enum" % (where, field, val))
        if "pattern" in rule and not re.search(rule["pattern"], val):
            errs.append("%s: %s=%r does not match %s" % (where, field, val, rule["pattern"]))
    quote = rec.get("quote", "")
    if "..." in quote or "…" in quote:
        errs.append("%s: quote contains an ellipsis (quotes must be contiguous)" % where)
    return errs


def validate(directory):
    schema, doc, csv_rows = load(directory)
    records = doc.get("records", [])
    errs = []
    for i, rec in enumerate(records):
        errs += check_record(rec, schema, "json[%d]" % i)
    for i, rec in enumerate(csv_rows):
        errs += check_record(rec, schema, "csv[%d]" % i)

    ids = [r.get("record_id") for r in records]
    dupes = [k for k, v in Counter(ids).items() if v > 1]
    if dupes:
        errs.append("duplicate record_id: %s" % ", ".join(dupes))

    url_by_source = {}
    for r in records:
        url_by_source.setdefault(r.get("source_id"), set()).add(r.get("url"))
    for sid, urls in url_by_source.items():
        if len(urls) != 1:
            errs.append("source %s maps to %d URLs" % (sid, len(urls)))
    if len(set(r.get("url") for r in records)) != len(url_by_source):
        errs.append("the same URL is used under more than one source_id")

    if records != csv_rows:
        errs.append("CSV and JSON records differ (%d vs %d rows)" % (len(csv_rows), len(records)))
    if doc.get("record_count") != len(records):
        errs.append("record_count %r != %d" % (doc.get("record_count"), len(records)))
    if doc.get("source_count") != len(url_by_source):
        errs.append("source_count %r != %d" % (doc.get("source_count"), len(url_by_source)))
    if len(url_by_source) < MIN_SOURCES:
        errs.append("only %d sources; need at least %d" % (len(url_by_source), MIN_SOURCES))
    return errs, records, url_by_source


def main(argv):
    stats = "--stats" in argv
    args = [a for a in argv if a != "--stats"]
    directory = args[0] if args else os.path.dirname(os.path.abspath(__file__))
    errs, records, sources = validate(directory)
    if errs:
        for e in errs:
            print("ERROR:", e)
        print("INVALID: %d problem(s)" % len(errs))
        return 1
    print("OK: %d records from %d sources" % (len(records), len(sources)))
    if stats:
        for field in ("stance", "subject", "action", "binding_force"):
            counts = Counter(r[field] for r in records)
            print("%s: %s" % (field, ", ".join("%s=%d" % kv for kv in counts.most_common())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
