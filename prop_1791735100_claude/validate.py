"""Validate licenses.json against schema.json and check clauses.csv matches it.

Standard library only (implements the subset of JSON Schema that schema.json uses).
Usage: python validate.py [folder]    (defaults to this file's folder)
Exit code 0 = valid, 1 = errors (printed).
"""
import csv
import json
import os
import re
import sys


def check(value, schema, root, path, errors):
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return check(value, node, root, path, errors)
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s: %r not in %s" % (path, value, schema["enum"]))
    t = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
    if t:
        ok = isinstance(value, types[t])
        if t == "integer" and isinstance(value, bool):
            ok = False
        if not ok:
            errors.append("%s: expected %s" % (path, t))
            return
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append("%s: %r does not match %s" % (path, value, schema["pattern"]))
        if len(value) < schema.get("minLength", 0):
            errors.append("%s: too short" % path)
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append("%s: longer than %d" % (path, schema["maxLength"]))
    if isinstance(value, int) and "minimum" in schema and value < schema["minimum"]:
        errors.append("%s: below minimum" % path)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append("%s: needs at least %d items" % (path, schema["minItems"]))
        if schema.get("uniqueItems") and len(set(map(json.dumps, value))) != len(value):
            errors.append("%s: duplicate items" % path)
        for i, item in enumerate(value):
            check(item, schema.get("items", {}), root, "%s[%d]" % (path, i), errors)
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                errors.append("%s: missing %s" % (path, k))
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                check(v, props[k], root, "%s.%s" % (path, k), errors)
            elif schema.get("additionalProperties") is False:
                errors.append("%s: unexpected key %s" % (path, k))
            elif isinstance(schema.get("additionalProperties"), dict):
                check(v, schema["additionalProperties"], root, "%s.%s" % (path, k), errors)


def semantic(data, errors):
    cats = data["categories"]
    ids = set()
    for d in data["documents"]:
        if d["license_id"] in ids:
            errors.append("duplicate license_id %s" % d["license_id"])
        ids.add(d["license_id"])
        present = sorted({c["category"] for c in d["clauses"]})
        if present != sorted(d["categories_present"]):
            errors.append("%s: categories_present mismatch" % d["license_id"])
        if sorted(set(cats) - set(present)) != sorted(d["categories_absent"]):
            errors.append("%s: categories_absent mismatch" % d["license_id"])
        direct = sum(1 for c in d["clauses"] if c["autonomy_relevance"] == "direct" and c["effect"] != "permission")
        if direct != d["direct_autonomy_clause_count"]:
            errors.append("%s: direct_autonomy_clause_count mismatch" % d["license_id"])
        for c in d["clauses"]:
            if not c["clause_id"].startswith(d["license_id"] + "-"):
                errors.append("%s: clause id prefix" % c["clause_id"])
            if cats[c["category"]]["autonomy_relevance"] != c["autonomy_relevance"]:
                errors.append("%s: relevance disagrees with category" % c["clause_id"])
            if c["quote_trimmed"] != ("..." in c["quote"]):
                errors.append("%s: quote_trimmed flag wrong" % c["clause_id"])


def csv_matches(data, csv_path, columns, errors):
    with open(csv_path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != columns:
            errors.append("clauses.csv: header %s != %s" % (reader.fieldnames, columns))
        rows = list(reader)
    expected = []
    for d in data["documents"]:
        for c in d["clauses"]:
            expected.append({"license_id": d["license_id"], "document_name": d["document_name"],
                             "licensor": d["licensor"], "doc_type": d["doc_type"], "url": d["url"],
                             **{k: str(v) for k, v in c.items()}})
    if len(rows) != len(expected):
        errors.append("clauses.csv: %d rows, JSON has %d clauses" % (len(rows), len(expected)))
    for r, e in zip(rows, expected):
        for k in columns:
            if r.get(k) != e.get(k):
                errors.append("clauses.csv %s: column %s differs from JSON" % (e["clause_id"], k))


def main(folder):
    with open(os.path.join(folder, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    with open(os.path.join(folder, "licenses.json"), encoding="utf-8") as f:
        data = json.load(f)
    errors = []
    check(data, schema, schema, "$", errors)
    if not errors:
        semantic(data, errors)
        csv_matches(data, os.path.join(folder, "clauses.csv"), schema["csv_columns"], errors)
    for e in errors:
        print("ERROR", e)
    n = sum(len(d["clauses"]) for d in data["documents"])
    print("%s: %d documents, %d clauses, %d errors" % ("OK" if not errors else "FAIL", len(data["documents"]), n, len(errors)))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))))
