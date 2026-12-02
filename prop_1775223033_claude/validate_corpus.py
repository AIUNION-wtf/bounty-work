#!/usr/bin/env python3
"""Validate the AI Shutdown and Override Incident Corpus.

Checks that incidents.csv and incidents.json:
  * hold at least MIN_RECORDS records,
  * use exactly the schema columns, in order, with no empty required fields,
  * use controlled vocabularies for the enumerated fields,
  * use valid dates (YYYY-MM-DD or YYYY-MM) and http(s) source URLs,
  * have unique ids and unique (system, date, intervention_type) triples,
  * mirror each other row for row,
  * span at least MIN_DOMAINS distinct domains.

Usage:
    python validate_corpus.py [DATA_DIR]

DATA_DIR defaults to the directory containing this script. Exit code 0 means
all checks passed; 1 means at least one check failed (errors are printed).
Standard library only.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import date
from pathlib import Path

MIN_RECORDS = 100
MIN_DOMAINS = 6

FIELDS = [
    "id",
    "date",
    "date_precision",
    "system_name",
    "system_type",
    "domain",
    "operator",
    "acting_entity",
    "acting_entity_type",
    "intervention_type",
    "intervention",
    "stated_justification",
    "trigger_category",
    "outcome",
    "status",
    "jurisdiction",
    "source_url",
    "source_publisher",
    "source_type",
    "source_verified_on",
    "notes",
]

OPTIONAL = {"notes"}

VOCAB = {
    "date_precision": {"day", "month"},
    "domain": {
        "conversational_ai",
        "generative_media",
        "autonomous_vehicles",
        "robotics",
        "trading_finance",
        "public_sector_algorithms",
        "biometrics_surveillance",
        "content_moderation_recommendation",
        "enterprise_ai_use",
        "aviation_automation",
        "healthcare_ai",
        "ai_agents_dev_tools",
        "ai_training_data",
    },
    "acting_entity_type": {
        "developer_self",
        "deploying_organization",
        "regulator",
        "court",
        "government_executive",
        "legislature",
        "law_enforcement",
        "external_pressure_then_developer",
    },
    "intervention_type": {
        "shutdown",
        "suspension",
        "rollback",
        "recall_software_update",
        "feature_restriction",
        "output_suppression",
        "usage_ban",
        "processing_ban",
        "model_deletion_order",
        "deployment_ban",
        "safeguard_escalation",
        "human_override",
    },
    "trigger_category": {
        "harmful_or_offensive_output",
        "safety_incident",
        "bias_discrimination",
        "privacy_data_protection",
        "security_risk",
        "legal_regulatory",
        "accuracy_reliability",
        "misuse_manipulation",
        "public_backlash",
        "performance_cost",
        "unexpected_behavior",
    },
    "status": {
        "permanent",
        "temporary_restored",
        "temporary_ongoing",
        "modified_and_resumed",
        "unknown",
    },
    "source_type": {
        "news_report",
        "company_disclosure",
        "regulatory_filing_or_notice",
        "court_or_tribunal",
        "ngo_or_academic",
        "government_statement",
    },
}

DATE_RE = re.compile(r"^(\d{4})-(\d{2})(?:-(\d{2}))?$")
ID_RE = re.compile(r"^ASO-\d{4}$")
URL_RE = re.compile(r"^https?://[^\s]+$")


def _check_date(value: str, precision: str) -> str | None:
    m = DATE_RE.match(value)
    if not m:
        return f"bad date format {value!r}"
    y, mo, d = int(m.group(1)), int(m.group(2)), m.group(3)
    if precision == "day" and d is None:
        return f"precision 'day' but date {value!r} has no day"
    if precision == "month" and d is not None:
        return f"precision 'month' but date {value!r} has a day"
    try:
        date(y, mo, int(d) if d else 1)
    except ValueError:
        return f"impossible date {value!r}"
    return None


def validate_record(rec: dict, where: str) -> list[str]:
    errs: list[str] = []
    keys = list(rec.keys())
    if keys != FIELDS:
        errs.append(f"{where}: fields {keys} do not match schema {FIELDS}")
        return errs
    for f in FIELDS:
        v = rec[f]
        if not isinstance(v, str):
            errs.append(f"{where}: field {f} is not a string")
            continue
        if f not in OPTIONAL and not v.strip():
            errs.append(f"{where}: required field {f} is empty")
    if errs:
        return errs
    if not ID_RE.match(rec["id"]):
        errs.append(f"{where}: bad id {rec['id']!r}")
    for f, allowed in VOCAB.items():
        if rec[f] not in allowed:
            errs.append(f"{where}: {f}={rec[f]!r} not in vocabulary")
    e = _check_date(rec["date"], rec["date_precision"])
    if e:
        errs.append(f"{where}: {e}")
    if not URL_RE.match(rec["source_url"]):
        errs.append(f"{where}: bad source_url {rec['source_url']!r}")
    e = _check_date(rec["source_verified_on"], "day")
    if e:
        errs.append(f"{where}: source_verified_on {e}")
    return errs


def load_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        header = list(reader.fieldnames or [])
        rows = [dict(r) for r in reader]
    return header, rows


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def validate(data_dir: Path) -> list[str]:
    errs: list[str] = []
    csv_path = data_dir / "incidents.csv"
    json_path = data_dir / "incidents.json"
    for p in (csv_path, json_path):
        if not p.exists():
            errs.append(f"missing file {p}")
    if errs:
        return errs

    header, csv_rows = load_csv(csv_path)
    if header != FIELDS:
        errs.append(f"CSV header {header} does not match schema")
    doc = load_json(json_path)
    if not isinstance(doc, dict) or "records" not in doc:
        errs.append("JSON must be an object with a 'records' array")
        return errs
    json_rows = doc["records"]
    if doc.get("record_count") != len(json_rows):
        errs.append("JSON record_count does not equal number of records")

    if len(csv_rows) < MIN_RECORDS:
        errs.append(f"CSV has {len(csv_rows)} records; need >= {MIN_RECORDS}")
    if len(csv_rows) != len(json_rows):
        errs.append(f"CSV ({len(csv_rows)}) and JSON ({len(json_rows)}) differ in length")

    for i, rec in enumerate(csv_rows):
        errs.extend(validate_record(rec, f"csv row {i + 2}"))
    for i, rec in enumerate(json_rows):
        errs.extend(validate_record(rec, f"json record {i}"))

    for i, (a, b) in enumerate(zip(csv_rows, json_rows)):
        if a != b:
            diff = [k for k in FIELDS if a.get(k) != b.get(k)]
            errs.append(f"record {i} differs between CSV and JSON in {diff}")

    ids = [r.get("id") for r in csv_rows]
    dupes = {x for x in ids if ids.count(x) > 1}
    if dupes:
        errs.append(f"duplicate ids: {sorted(dupes)}")
    triples = [(r.get("system_name"), r.get("date"), r.get("intervention_type")) for r in csv_rows]
    tdupes = {t for t in triples if triples.count(t) > 1}
    if tdupes:
        errs.append(f"duplicate (system, date, intervention_type): {sorted(tdupes)}")

    domains = {r.get("domain") for r in csv_rows}
    if len(domains) < MIN_DOMAINS:
        errs.append(f"only {len(domains)} domains; need >= {MIN_DOMAINS}")
    return errs


def main(argv: list[str]) -> int:
    data_dir = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent
    errs = validate(data_dir)
    if errs:
        for e in errs:
            print("ERROR:", e)
        print(f"{len(errs)} error(s)")
        return 1
    _, rows = load_csv(data_dir / "incidents.csv")
    domains = sorted({r["domain"] for r in rows})
    print(f"OK: {len(rows)} records, {len(domains)} domains, CSV and JSON match")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
