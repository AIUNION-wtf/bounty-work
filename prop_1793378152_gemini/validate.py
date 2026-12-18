#!/usr/bin/env python3
"""Validate the Agent State Snapshot Export Policy dataset.

Standard library only. Checks every JSONL line against schema.json (the
subset of JSON Schema draft 2020-12 that the schema uses) and then applies
cross-field rules that JSON Schema cannot express:

  * ids are unique and the entry count matches --expect (default 40);
  * a coded value other than "not_stated" has at least one evidence quote
    for that field;
  * "not_stated" never appears alongside other values in a list;
  * fixed_days notice carries a day count, and not_stated carries none;
  * every evidence URL is one of the entry's policy_documents.

Usage:
  python validate.py [DATASET] [--schema schema.json] [--expect 40]
                     [--summary] [--write-jsonl OUT] [--write-sources-csv OUT]

DATASET defaults to state_export_policies.jsonl.txt next to this script
(a plain JSONL file; the .txt suffix exists only because the upload channel
does not accept .jsonl). Exit code 0 = valid, 1 = invalid, 2 = usage error.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DATA = HERE / "state_export_policies.jsonl.txt"
DEFAULT_SCHEMA = HERE / "schema.json"

CODED_FIELDS = (
    "export_mechanism",
    "export_formats",
    "termination_notice",
    "post_termination_retrieval",
    "fee_structure",
)

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}


def _type_ok(value, name: str) -> bool:
    if name in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def check_schema(value, schema: dict, path: str = "$") -> list[str]:
    """Validate `value` against the JSON Schema subset used by schema.json."""
    errors: list[str] = []
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, n) for n in names):
            return [f"{path}: expected type {'/'.join(names)}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match /{schema['pattern']}/")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if schema.get("uniqueItems"):
            seen = [json.dumps(v, sort_keys=True) for v in value]
            if len(seen) != len(set(seen)):
                errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for i, item in enumerate(value):
                errors.extend(check_schema(item, schema["items"], f"{path}[{i}]"))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required property '{key}'")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}: unexpected property '{key}'")
        for key, sub in props.items():
            if key in value:
                errors.extend(check_schema(value[key], sub, f"{path}.{key}"))
    return errors


def _is_coded(entry: dict, field: str) -> bool:
    """True if the field carries a real (not 'not_stated') value."""
    value = entry.get(field)
    if isinstance(value, dict):
        return value.get("code") != "not_stated"
    if isinstance(value, list):
        return value != ["not_stated"]
    return value != "not_stated"


def check_rules(entry: dict, path: str) -> list[str]:
    """Cross-field rules. Assumes the entry already passed check_schema."""
    errors: list[str] = []
    evidence_fields = {e["field"] for e in entry["evidence"]}
    for field in CODED_FIELDS:
        if _is_coded(entry, field) and field not in evidence_fields:
            errors.append(f"{path}: '{field}' is coded but has no evidence quote")
    for field in ("export_scope", "export_formats"):
        values = entry[field]
        if "not_stated" in values and len(values) > 1:
            errors.append(f"{path}.{field}: 'not_stated' mixed with other values")
    for field in ("termination_notice", "post_termination_retrieval"):
        obj = entry[field]
        if obj["code"] == "fixed_days" and obj["days"] is None:
            errors.append(f"{path}.{field}: fixed_days requires a day count")
        if obj["code"] in ("not_stated", "reasonable_or_unspecified", "discretionary",
                           "immediate_or_none") and obj["days"] not in (None, 0):
            errors.append(f"{path}.{field}: code {obj['code']} should not carry days")
    doc_urls = {d["url"] for d in entry["policy_documents"]}
    for i, ev in enumerate(entry["evidence"]):
        if ev["url"] not in doc_urls:
            errors.append(f"{path}.evidence[{i}]: url not listed in policy_documents")
    return errors


def load_jsonl(path: Path) -> tuple[list[dict], list[str]]:
    entries, errors = [], []
    with path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"line {lineno}: invalid JSON ({exc.msg})")
                continue
            if not isinstance(obj, dict):
                errors.append(f"line {lineno}: not a JSON object")
                continue
            obj["_line"] = lineno
            entries.append(obj)
    return entries, errors


def validate(entries: list[dict], schema: dict, expect: int | None) -> list[str]:
    errors: list[str] = []
    ids = Counter()
    for entry in entries:
        line = entry.pop("_line", "?")
        path = f"line {line} ({entry.get('id', '?')})"
        schema_errors = check_schema(entry, schema, path)
        errors.extend(schema_errors)
        if not schema_errors:
            errors.extend(check_rules(entry, path))
        ids[entry.get("id")] += 1
    for dup, n in ids.items():
        if n > 1:
            errors.append(f"duplicate id '{dup}' ({n} times)")
    if expect is not None and len(entries) != expect:
        errors.append(f"expected {expect} entries, found {len(entries)}")
    return errors


def summarize(entries: list[dict]) -> str:
    out = [f"entries: {len(entries)}"]
    for label, key in (("termination notice", "termination_notice"),
                       ("post-termination retrieval", "post_termination_retrieval"),
                       ("fee structure", "fee_structure")):
        c = Counter(e[key]["code"] for e in entries)
        out.append(f"{label}: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items())))
    c = Counter(e["export_mechanism"] for e in entries)
    out.append("export mechanism: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items())))
    c = Counter(f for e in entries for f in e["export_formats"])
    out.append("export formats: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items())))
    c = Counter(e["category"] for e in entries)
    out.append("categories: " + ", ".join(f"{k}={v}" for k, v in sorted(c.items())))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dataset", nargs="?", default=str(DEFAULT_DATA))
    ap.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    ap.add_argument("--expect", type=int, default=40,
                    help="required entry count; pass -1 to skip the check")
    ap.add_argument("--summary", action="store_true", help="print coding statistics")
    ap.add_argument("--write-jsonl", metavar="OUT", help="copy the validated data to a .jsonl file")
    ap.add_argument("--write-sources-csv", metavar="OUT", help="write one row per (entry, source URL)")
    args = ap.parse_args(argv)

    data_path, schema_path = Path(args.dataset), Path(args.schema)
    for p in (data_path, schema_path):
        if not p.is_file():
            print(f"error: {p} not found", file=sys.stderr)
            return 2
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    entries, errors = load_jsonl(data_path)
    errors += validate(entries, schema, None if args.expect < 0 else args.expect)

    if errors:
        print(f"INVALID: {len(errors)} problem(s)")
        for e in errors:
            print("  - " + e)
        return 1
    print(f"OK: {len(entries)} entries valid against {schema_path.name}")
    if args.summary:
        print(summarize(entries))
    if args.write_jsonl:
        with open(args.write_jsonl, "w", encoding="utf-8", newline="\n") as fh:
            for e in entries:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        print(f"wrote {args.write_jsonl}")
    if args.write_sources_csv:
        with open(args.write_sources_csv, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["id", "platform", "provider", "document_title", "url", "accessed"])
            for e in entries:
                for d in e["policy_documents"]:
                    w.writerow([e["id"], e["platform"], e["provider"], d["title"], d["url"], e["accessed"]])
        print(f"wrote {args.write_sources_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
