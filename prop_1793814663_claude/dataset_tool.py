#!/usr/bin/env python3
"""Validate, export and summarise the Agent Indemnification Clause Dataset.

Usage:
    python dataset_tool.py validate      # check clauses.json against schema.json + consistency rules
    python dataset_tool.py csv           # regenerate clauses.csv from clauses.json
    python dataset_tool.py check-csv     # confirm clauses.csv matches clauses.json exactly
    python dataset_tool.py stats         # print counts by clause type, position, bearer

Standard library only (Python 3.8+). clauses.json is the source of truth;
clauses.csv is generated from it.
"""
import csv
import io
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
JSON_PATH = os.path.join(HERE, "clauses.json")
CSV_PATH = os.path.join(HERE, "clauses.csv")
SCHEMA_PATH = os.path.join(HERE, "schema.json")

MIN_PLATFORMS = 30

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# --------------------------------------------------------------------------
# Minimal JSON Schema validator covering the keywords schema.json uses:
# type, required, properties, additionalProperties(false), enum, pattern,
# minLength, minItems, items, $ref (local "#/..." only).
# --------------------------------------------------------------------------
def _resolve(root, ref):
    if not ref.startswith("#/"):
        raise ValueError("only local $ref supported: %s" % ref)
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _type_ok(value, expected):
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        py = _TYPES[name]
        if name != "boolean" and isinstance(value, bool):
            continue
        if isinstance(value, py):
            return True
    return False


def schema_errors(value, schema, root=None, path="$"):
    root = schema if root is None else root
    if "$ref" in schema:
        return schema_errors(value, _resolve(root, schema["$ref"]), root, path)
    errs = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return ["%s: expected type %s, got %s" % (path, schema["type"], type(value).__name__)]
    if "enum" in schema and value not in schema["enum"]:
        errs.append("%s: %r not in %s" % (path, value, schema["enum"]))
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errs.append("%s: shorter than %d chars" % (path, schema["minLength"]))
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append("%s: %r does not match %s" % (path, value, schema["pattern"]))
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errs.append("%s: missing required field '%s'" % (path, key))
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errs.append("%s: unexpected field '%s'" % (path, key))
        for key, sub in props.items():
            if key in value:
                errs.extend(schema_errors(value[key], sub, root, "%s.%s" % (path, key)))
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errs.append("%s: fewer than %d items" % (path, schema["minItems"]))
        if "items" in schema:
            for i, item in enumerate(value):
                errs.extend(schema_errors(item, schema["items"], root, "%s[%d]" % (path, i)))
    return errs


# --------------------------------------------------------------------------
# Dataset-specific consistency rules (things JSON Schema cannot express).
# --------------------------------------------------------------------------
AGENT_WORDS = re.compile(r"\b(agent\w*|autonomous\w*|behalf|automat\w*|bots?|connectors?|tool use|tools|actions? (?:taken|performed|triggered))\b", re.I)


def consistency_errors(data):
    errs = []
    records = data.get("records", [])
    ids = [r.get("id") for r in records]
    for rid, n in Counter(ids).items():
        if n > 1:
            errs.append("duplicate id %s" % rid)
    expected = ["C%03d" % (i + 1) for i in range(len(records))]
    if ids != expected:
        errs.append("ids must run C001..C%03d in order" % len(records))
    texts = Counter(r.get("clause_text") for r in records)
    for text, n in texts.items():
        if n > 1:
            errs.append("duplicate clause_text: %s..." % str(text)[:60])
    platforms = {r.get("platform") for r in records}
    if len(platforms) < MIN_PLATFORMS:
        errs.append("only %d distinct platforms; need %d" % (len(platforms), MIN_PLATFORMS))
    for r in records:
        rid = r.get("id")
        ctype = r.get("clause_type")
        pos = r.get("agent_position")
        bearer = r.get("liability_bearer")
        text = r.get("clause_text", "")
        agent_scope = text + " " + r.get("clause_summary", "")
        if ctype == "user_indemnifies_provider" and (bearer != "user" or pos != "exposed"):
            errs.append("%s: user_indemnifies_provider must be bearer=user, position=exposed" % rid)
        if ctype == "provider_indemnifies_user" and pos == "exposed":
            errs.append("%s: provider_indemnifies_user cannot be position=exposed" % rid)
        if bearer == "user" and pos != "exposed":
            errs.append("%s: bearer=user implies position=exposed" % rid)
        if bearer == "provider" and pos == "exposed":
            errs.append("%s: bearer=provider contradicts position=exposed" % rid)
        if r.get("mentions_agents_or_automation") and not AGENT_WORDS.search(agent_scope):
            errs.append("%s: flagged as mentioning agents/automation but text has no such term" % rid)
        if ctype == "agent_or_automation_specific" and not r.get("mentions_agents_or_automation"):
            errs.append("%s: agent_or_automation_specific requires mentions_agents_or_automation=true" % rid)
        if len(text.split()) > 160:
            errs.append("%s: clause_text over 160 words; keep excerpts short" % rid)
    return errs


def validate(data, schema):
    return schema_errors(data, schema) + consistency_errors(data)


# --------------------------------------------------------------------------
# CSV export
# --------------------------------------------------------------------------
def csv_fields(schema):
    return list(schema["$defs"]["record"]["properties"].keys())


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def to_csv(data, schema):
    buf = io.StringIO()
    fields = csv_fields(schema)
    writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for r in data["records"]:
        writer.writerow({k: _cell(r.get(k)) for k in fields})
    return buf.getvalue()


def stats(data):
    recs = data["records"]
    out = ["records: %d" % len(recs),
           "platforms: %d" % len({r["platform"] for r in recs}),
           "providers: %d" % len({r["provider"] for r in recs})]
    for field in ("clause_type", "agent_position", "liability_bearer", "document_type"):
        out.append("%s:" % field)
        for key, n in sorted(Counter(r[field] for r in recs).items()):
            out.append("  %-45s %d" % (key, n))
    out.append("mentions_agents_or_automation: %d" % sum(1 for r in recs if r["mentions_agents_or_automation"]))
    return "\n".join(out)


def main(argv):
    if len(argv) != 2 or argv[1] not in ("validate", "csv", "check-csv", "stats"):
        print(__doc__)
        return 2
    cmd = argv[1]
    data = load_json(JSON_PATH)
    schema = load_json(SCHEMA_PATH)
    if cmd == "validate":
        errs = validate(data, schema)
        for e in errs:
            print("ERROR", e)
        print("%d record(s), %d error(s)" % (len(data.get("records", [])), len(errs)))
        return 1 if errs else 0
    if cmd == "csv":
        with open(CSV_PATH, "w", encoding="utf-8", newline="") as fh:
            fh.write(to_csv(data, schema))
        print("wrote %s" % CSV_PATH)
        return 0
    if cmd == "check-csv":
        with open(CSV_PATH, encoding="utf-8", newline="") as fh:
            current = fh.read()
        if current != to_csv(data, schema):
            print("clauses.csv is out of date; run: python dataset_tool.py csv")
            return 1
        print("clauses.csv matches clauses.json")
        return 0
    print(stats(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
