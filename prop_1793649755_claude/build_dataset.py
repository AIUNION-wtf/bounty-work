#!/usr/bin/env python3
"""Validate the Model Retirement Commitment dataset and keep the CSV in sync.

Standard library only (Python 3.8+).

    python build_dataset.py            # validate dataset.json against schema.json + consistency rules
    python build_dataset.py --csv      # validate, then (re)write dataset.csv from dataset.json
    python build_dataset.py --check    # validate, and fail if dataset.csv differs from dataset.json
    python build_dataset.py --summary  # validate, then print coded tallies

dataset.json is the source of truth; dataset.csv is generated from it.
"""
import csv
import io
import json
import re
import sys
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ARCHIVE_PREFIX = "https://web.archive.org/web/*/"

_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
}


def _resolve(schema, root):
    ref = schema.get("$ref")
    if ref:
        if not ref.startswith("#/"):
            raise ValueError("only local $ref supported: " + ref)
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        return node
    return schema


def validate(value, schema, root=None, path="$"):
    """Validate the JSON Schema subset used by schema.json. Returns a list of error strings."""
    root = root if root is not None else schema
    schema = _resolve(schema, root)
    errors = []
    if "type" in schema:
        allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[t](value) for t in allowed):
            return [f"{path}: expected {allowed}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if schema.get("format") == "date":
            try:
                date.fromisoformat(value)
            except ValueError:
                errors.append(f"{path}: {value!r} is not a YYYY-MM-DD date")
    if _TYPES["integer"](value) and "minimum" in schema and value < schema["minimum"]:
        errors.append(f"{path}: below minimum {schema['minimum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                errors += validate(item, schema["items"], root, f"{path}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required '{key}'")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}: unexpected property '{key}'")
        for key, sub in props.items():
            if key in value:
                errors += validate(value[key], sub, root, f"{path}.{key}")
    return errors


def consistency_errors(data):
    """Rules the schema cannot express."""
    errors = []
    records = data["records"]
    for i, rec in enumerate(records, start=1):
        rid = rec.get("id", f"#{i}")
        if rid != f"MRC-{i:03d}":
            errors.append(f"{rid}: ids must be sequential (expected MRC-{i:03d})")
        if rec["accessed"] != data["accessed"]:
            errors.append(f"{rid}: accessed differs from dataset accessed date")
        if rec["archive_lookup"] != ARCHIVE_PREFIX + rec["final_url"]:
            errors.append(f"{rid}: archive_lookup must be {ARCHIVE_PREFIX}<final_url>")
        if rec["doc_date"] is not None:
            try:
                if date.fromisoformat(rec["doc_date"]) > date.fromisoformat(rec["accessed"]):
                    errors.append(f"{rid}: doc_date is after accessed date")
            except ValueError:
                errors.append(f"{rid}: doc_date {rec['doc_date']!r} is not YYYY-MM-DD")
        # Every positive code must carry evidence; every 'not stated' code must say so.
        pairs = [
            ("weight_preservation", "not_stated", "weight_evidence"),
            ("exit_process", "none_stated", "exit_evidence"),
        ]
        for field, empty_code, ev in pairs:
            stated = not rec[ev].lower().startswith("not stated")
            if rec[field] == empty_code and stated:
                errors.append(f"{rid}: {field}={empty_code} but {ev} quotes text")
            if rec[field] != empty_code and not stated:
                errors.append(f"{rid}: {field}={rec[field]} needs evidence in {ev}")
        if rec["post_retirement_access"] != "not_stated" and rec["access_evidence"].lower().startswith("not stated"):
            errors.append(f"{rid}: post_retirement_access needs evidence")
        if rec["notice_period_min_days"] is not None and rec["notice_evidence"].lower().startswith("not stated"):
            errors.append(f"{rid}: notice_period_min_days set without evidence")
        if rec["weight_preservation"] == "open_weights_released" and rec["commitment_form"] not in ("license_terms", "operational_notice"):
            errors.append(f"{rid}: open_weights_released expects license_terms or operational_notice")
    urls = Counter(r["final_url"] for r in records)
    for url, n in urls.items():
        if n > 1:
            errors.append(f"duplicate final_url ({n}x): {url}")
    return errors


def load():
    schema = json.loads((HERE / "schema.json").read_text(encoding="utf-8"))
    data = json.loads((HERE / "dataset.json").read_text(encoding="utf-8"))
    return schema, data


def field_order(schema):
    return list(schema["$defs"]["record"]["properties"].keys())


def to_csv(data, columns):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for rec in data["records"]:
        row = {}
        for col in columns:
            v = rec[col]
            if v is None:
                v = ""
            elif isinstance(v, bool):
                v = "true" if v else "false"
            row[col] = v
        writer.writerow(row)
    return buf.getvalue()


def summary(data):
    recs = data["records"]
    lines = [f"records: {len(recs)}", f"providers: {len({r['provider'] for r in recs})}"]
    for field in ("provider_type", "document_type", "weight_preservation",
                  "post_retirement_access", "exit_process", "commitment_form"):
        counts = Counter(r[field] for r in recs)
        lines.append(f"{field}: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    days = sorted(r["notice_period_min_days"] for r in recs if r["notice_period_min_days"] is not None)
    lines.append(f"stated GA notice minimum (days): n={len(days)} values={days}")
    lines.append("migration_guidance: " + str(sum(r["migration_guidance"] for r in recs)))
    return "\n".join(lines)


def main(argv):
    schema, data = load()
    errors = validate(data, schema) + (consistency_errors(data) if not validate(data, schema) else [])
    if errors:
        print("INVALID:")
        for e in errors:
            print("  " + e)
        return 1
    print(f"valid: {len(data['records'])} records")
    expected = to_csv(data, field_order(schema))
    csv_path = HERE / "dataset.csv"
    if "--csv" in argv:
        csv_path.write_text(expected, encoding="utf-8", newline="")
        print(f"wrote {csv_path.name}")
    if "--check" in argv:
        actual = csv_path.read_text(encoding="utf-8") if csv_path.exists() else ""
        if actual != expected:
            print("dataset.csv is out of sync with dataset.json (run with --csv)")
            return 2
        print("dataset.csv in sync")
    if "--summary" in argv:
        print(summary(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
