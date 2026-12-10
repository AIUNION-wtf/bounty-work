#!/usr/bin/env python3
"""Agent Rights Contract Corpus - validator, CSV exporter and summary tool.

Usage:
    python corpus_tool.py validate [contracts.json]
    python corpus_tool.py export   [contracts.json] [clauses.csv]
    python corpus_tool.py stats    [contracts.json]

Standard library only (Python 3.8+). The JSON file is the source of truth;
clauses.csv is a flat, one-row-per-clause export generated from it.
"""
import csv
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_JSON = os.path.join(HERE, "contracts.json")
DEFAULT_CSV = os.path.join(HERE, "clauses.csv")

CATEGORIES = ("autonomy", "consent", "shutdown", "appeal")

SERVICE_TYPES = {
    "llm_api", "consumer_assistant", "companion", "coding_agent",
    "agent_platform", "workflow_automation", "cx_agent", "productivity_ai",
    "creative_media", "voice_agent", "infrastructure", "usage_policy",
}

# Category-specific codes; see ANNOTATION_GUIDE.md section 4.
CODES = {
    "autonomy": {
        "A1_user_responsible_for_actions",
        "A2_review_outputs_before_reliance",
        "A3_no_reliance_disclaimer",
        "A4_automation_restricted",
        "A5_agent_authorized_to_act",
    },
    "consent": {
        "C1_no_training_on_customer_data",
        "C2_training_opt_out",
        "C3_training_opt_in",
        "C4_training_by_default",
        "C5_broad_license_to_content",
        "C6_usage_or_feedback_data",
        "C7_customer_specific_processing",
    },
    "shutdown": {
        "S1_sole_discretion_any_time",
        "S2_for_cause",
        "S3_notice_before_termination",
        "S4_model_or_feature_discontinuation",
    },
    "appeal": {
        "P1_internal_appeal_available",
        "P2_arbitration",
        "P3_class_action_waiver",
        "P4_courts_governing_law",
        "P5_informal_resolution_first",
    },
}

STANCES = {"restrictive", "neutral", "protective"}

RECORD_FIELDS = (
    "record_id", "provider", "service", "service_type", "document_title",
    "url", "doc_updated", "retrieved", "clauses",
)
CLAUSE_FIELDS = ("category", "section", "text", "code", "stance")

CSV_COLUMNS = (
    "record_id", "provider", "service", "service_type", "document_title",
    "url", "doc_updated", "retrieved", "category", "section", "code",
    "stance", "text",
)

ID_RE = re.compile(r"^AGC-\d{3}$")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}|none)$")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def validate(data):
    """Return a list of error strings (empty list means valid)."""
    errors = []
    if not isinstance(data, dict) or "records" not in data:
        return ["top level must be an object with a 'records' list"]
    records = data["records"]
    if not isinstance(records, list):
        return ["'records' must be a list"]
    seen_ids, seen_urls = set(), set()
    for i, rec in enumerate(records):
        where = "record[%d]" % i
        if not isinstance(rec, dict):
            errors.append("%s: not an object" % where)
            continue
        for f in RECORD_FIELDS:
            if f not in rec:
                errors.append("%s: missing field '%s'" % (where, f))
        rid = rec.get("record_id", "")
        where = rid or where
        if not ID_RE.match(str(rid)):
            errors.append("%s: bad record_id" % where)
        if rid in seen_ids:
            errors.append("%s: duplicate record_id" % where)
        seen_ids.add(rid)
        url = rec.get("url", "")
        if not str(url).startswith("https://"):
            errors.append("%s: url must start with https://" % where)
        if url in seen_urls:
            errors.append("%s: duplicate url" % where)
        seen_urls.add(url)
        if rec.get("service_type") not in SERVICE_TYPES:
            errors.append("%s: unknown service_type %r" % (where, rec.get("service_type")))
        for f in ("doc_updated", "retrieved"):
            if not DATE_RE.match(str(rec.get(f, ""))):
                errors.append("%s: %s must be YYYY-MM-DD or 'none'" % (where, f))
        clauses = rec.get("clauses", [])
        if not isinstance(clauses, list) or not clauses:
            errors.append("%s: needs at least one clause" % where)
            continue
        cats = []
        for j, cl in enumerate(clauses):
            cw = "%s.clause[%d]" % (where, j)
            for f in CLAUSE_FIELDS:
                if f not in cl:
                    errors.append("%s: missing field '%s'" % (cw, f))
            cat = cl.get("category")
            if cat not in CATEGORIES:
                errors.append("%s: unknown category %r" % (cw, cat))
                continue
            cats.append(cat)
            if cl.get("code") not in CODES[cat]:
                errors.append("%s: code %r not valid for %s" % (cw, cl.get("code"), cat))
            if cl.get("stance") not in STANCES:
                errors.append("%s: unknown stance %r" % (cw, cl.get("stance")))
            text = str(cl.get("text", "")).strip()
            if len(text) < 20:
                errors.append("%s: clause text too short" % cw)
            if len(text.split()) > 90:
                errors.append("%s: clause text over 90 words (keep excerpts short)" % cw)
        dup = [c for c, n in Counter(cats).items() if n > 1]
        if dup:
            errors.append("%s: more than one clause for %s" % (where, ",".join(dup)))
    return errors


def rows(data):
    for rec in data["records"]:
        for cl in rec["clauses"]:
            row = {k: rec[k] for k in CSV_COLUMNS if k in rec}
            for k in ("category", "section", "code", "stance", "text"):
                row[k] = cl[k]
            yield row


def export_csv(data, path):
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for row in rows(data):
            w.writerow(row)
            n += 1
    return n


def stats(data):
    recs = data["records"]
    out = {
        "records": len(recs),
        "clauses": sum(len(r["clauses"]) for r in recs),
        "by_service_type": dict(Counter(r["service_type"] for r in recs)),
        "coverage": {c: sum(1 for r in recs if any(k["category"] == c for k in r["clauses"]))
                     for c in CATEGORIES},
        "codes": dict(Counter(k["code"] for r in recs for k in r["clauses"])),
        "stances": dict(Counter(k["stance"] for r in recs for k in r["clauses"])),
    }
    return out


def main(argv):
    if len(argv) < 2 or argv[1] not in ("validate", "export", "stats"):
        print(__doc__)
        return 2
    cmd = argv[1]
    src = argv[2] if len(argv) > 2 else DEFAULT_JSON
    data = load(src)
    errors = validate(data)
    if cmd == "validate" or errors:
        for e in errors:
            print("ERROR:", e)
        print("%d records, %d errors" % (len(data.get("records", [])), len(errors)))
        return 1 if errors else 0
    if cmd == "export":
        dst = argv[3] if len(argv) > 3 else DEFAULT_CSV
        n = export_csv(data, dst)
        print("wrote %d clause rows to %s" % (n, dst))
        return 0
    print(json.dumps(stats(data), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
