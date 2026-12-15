#!/usr/bin/env python3
"""Validate policies.json against schema.json, check consistency rules, and
keep policies.csv in sync. Standard library only.

Usage:
  python validate.py              # validate JSON + check CSV matches JSON
  python validate.py --write-csv  # regenerate policies.csv from policies.json
  python validate.py --summary    # print label counts after validating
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
DATA = HERE / "policies.json"
SCHEMA = HERE / "schema.json"
CSV_PATH = HERE / "policies.csv"

# Treatments that mean the document does not set any norm for agent disclosure.
NO_NORM = {"silent", "studied_no_policy"}

_TYPES = {
    "object": dict, "array": list, "string": str,
    "boolean": bool, "null": type(None),
}


def _type_ok(value, t) -> bool:
    if isinstance(t, list):
        return any(_type_ok(value, x) for x in t)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[t])


def validate_node(value, schema: dict, root: dict, path: str, errors: list[str]) -> None:
    """Minimal JSON Schema subset: $ref (local), type, enum, required,
    properties, additionalProperties=false, items, minItems, pattern,
    minLength, maxLength."""
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            raise ValueError(f"unsupported $ref {ref}")
        target = root
        for part in ref[2:].split("/"):
            target = target[part]
        validate_node(value, target, root, path, errors)
        return
    if "type" in schema and not _type_ok(value, schema["type"]):
        errors.append(f"{path}: expected type {schema['type']}, got {type(value).__name__}")
        return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required field {key!r}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}: unexpected field {key!r}")
        for key, sub in props.items():
            if key in value:
                validate_node(value[key], sub, root, f"{path}.{key}", errors)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, item in enumerate(value):
                validate_node(item, schema["items"], root, f"{path}[{i}]", errors)


def consistency_errors(data: dict) -> list[str]:
    errors: list[str] = []
    entries = data.get("entries", [])
    for field in ("id", "source_url"):
        counts = Counter(e.get(field) for e in entries)
        for val, n in counts.items():
            if n > 1:
                errors.append(f"duplicate {field}: {val}")
    for e in entries:
        addressed = e.get("agent_disclosure_addressed")
        treatment = e.get("agent_disclosure_treatment")
        if addressed is True and treatment in NO_NORM:
            errors.append(f"{e.get('id')}: addressed=true but treatment={treatment}")
        if addressed is False and treatment not in NO_NORM:
            errors.append(f"{e.get('id')}: addressed=false but treatment={treatment}")
        if e.get("quote") and e.get("quote") == e.get("quote_2"):
            errors.append(f"{e.get('id')}: quote_2 duplicates quote")
    return errors


def validate(data: dict, schema: dict) -> list[str]:
    errors: list[str] = []
    validate_node(data, schema, schema, "$", errors)
    errors.extend(consistency_errors(data))
    return errors


def csv_columns(schema: dict) -> list[str]:
    return list(schema["$defs"]["entry"]["properties"].keys())


def to_csv(data: dict, schema: dict) -> str:
    cols = csv_columns(schema)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n")
    writer.writeheader()
    for e in data["entries"]:
        row = {}
        for c in cols:
            v = e.get(c)
            if v is None:
                row[c] = ""
            elif isinstance(v, bool):
                row[c] = "true" if v else "false"
            else:
                row[c] = v
        writer.writerow(row)
    return buf.getvalue()


def summary(data: dict) -> str:
    entries = data["entries"]
    lines = [f"entries: {len(entries)}",
             f"organizations: {len({e['organization'] for e in entries})}"]
    for field in ("agent_disclosure_treatment", "human_reporter_treatment",
                  "document_type", "jurisdiction"):
        lines.append(f"\n{field}:")
        for k, n in Counter(e[field] for e in entries).most_common():
            lines.append(f"  {k}: {n}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    errors = validate(data, schema)
    if errors:
        print("INVALID:")
        for err in errors:
            print("  " + err)
        return 1
    expected_csv = to_csv(data, schema)
    if "--write-csv" in argv:
        CSV_PATH.write_text(expected_csv, encoding="utf-8", newline="")
        print(f"wrote {CSV_PATH.name} ({len(data['entries'])} rows)")
    elif not CSV_PATH.exists() or CSV_PATH.read_text(encoding="utf-8") != expected_csv:
        print("CSV out of sync with JSON: run python validate.py --write-csv")
        return 1
    print(f"OK: {len(data['entries'])} entries valid; CSV in sync")
    if "--summary" in argv:
        print(summary(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
