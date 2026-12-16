"""Validate agreements.json and regenerate agreements.csv.

Usage:
    python build_dataset.py            # validate, then write agreements.csv
    python build_dataset.py --check    # validate only; exit 1 on any problem
    python build_dataset.py --summary  # validate and print coverage counts

Standard library only. The checks enforce the rules in schema.json, plus
some that JSON Schema cannot express: clause_type codes must come from
the dimension vocabulary, coverage flags must match the clauses present,
ids must be unique and sequential, and quotes must contain no ellipses.
"""

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
JSON_PATH = HERE / "agreements.json"
CSV_PATH = HERE / "agreements.csv"
SCHEMA_PATH = HERE / "schema.json"

DIM_LETTER = {"continuity": "C", "portability": "P", "human_override": "H"}
CATEGORIES = {"model_api", "agent_platform", "workflow_automation",
              "saas_ai_features", "cloud_platform", "developer_tools"}
FAVORS = {"provider", "customer", "end_user", "neutral"}
AGREEMENT_KEYS = {"agreement_id", "provider", "product_scope", "category",
                  "document_title", "url", "document_date", "coverage",
                  "notes", "clauses"}
CLAUSE_KEYS = {"clause_id", "dimension", "clause_type", "section", "quote",
               "favors", "mentions_agents"}


def load(path=JSON_PATH):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def validate(data, min_agreements=40):
    """Return a list of problems (empty if the dataset is valid)."""
    errors = []
    for key in ("dataset", "version", "accessed", "dimensions", "agreements"):
        if key not in data:
            errors.append(f"top level: missing '{key}'")
    if errors:
        return errors

    vocab = {}
    for dim in DIM_LETTER:
        spec = data["dimensions"].get(dim)
        if not spec or not spec.get("clause_types"):
            errors.append(f"dimensions: '{dim}' missing or has no clause_types")
            continue
        vocab[dim] = set(spec["clause_types"])

    agreements = data["agreements"]
    if len(agreements) < min_agreements:
        errors.append(f"only {len(agreements)} agreements; need {min_agreements}")

    seen_urls = set()
    for idx, ag in enumerate(agreements, start=1):
        where = ag.get("agreement_id", f"#{idx}")
        missing = (AGREEMENT_KEYS - {"notes"}) - ag.keys()
        if missing:
            errors.append(f"{where}: missing {sorted(missing)}")
            continue
        extra = ag.keys() - AGREEMENT_KEYS
        if extra:
            errors.append(f"{where}: unknown keys {sorted(extra)}")
        expected_id = f"AG{idx:02d}"
        if ag["agreement_id"] != expected_id:
            errors.append(f"{where}: expected id {expected_id}")
        if ag["category"] not in CATEGORIES:
            errors.append(f"{where}: bad category '{ag['category']}'")
        if not re.match(r"^https://", ag["url"]):
            errors.append(f"{where}: url must be https")
        if ag["url"] in seen_urls:
            errors.append(f"{where}: duplicate url {ag['url']}")
        seen_urls.add(ag["url"])

        found = {dim: False for dim in DIM_LETTER}
        counters = Counter()
        clause_ids = set()
        for cl in ag["clauses"]:
            cid = cl.get("clause_id", "?")
            cmissing = (CLAUSE_KEYS - {"mentions_agents"}) - cl.keys()
            if cmissing:
                errors.append(f"{cid}: missing {sorted(cmissing)}")
                continue
            if cl.keys() - CLAUSE_KEYS:
                errors.append(f"{cid}: unknown keys {sorted(cl.keys() - CLAUSE_KEYS)}")
            dim = cl["dimension"]
            if dim not in DIM_LETTER:
                errors.append(f"{cid}: bad dimension '{dim}'")
                continue
            found[dim] = True
            counters[dim] += 1
            want = f"{ag['agreement_id']}-{DIM_LETTER[dim]}{counters[dim]}"
            if cid != want:
                errors.append(f"{cid}: expected clause_id {want}")
            if cid in clause_ids:
                errors.append(f"{cid}: duplicate clause_id")
            clause_ids.add(cid)
            if cl["clause_type"] not in vocab.get(dim, set()):
                errors.append(f"{cid}: clause_type '{cl['clause_type']}' not in {dim} vocabulary")
            if cl["favors"] not in FAVORS:
                errors.append(f"{cid}: bad favors '{cl['favors']}'")
            quote = cl["quote"]
            if len(quote) < 20:
                errors.append(f"{cid}: quote too short")
            if "..." in quote or "…" in quote:
                errors.append(f"{cid}: quote contains an ellipsis; quotes must be verbatim and whole")
            if not cl["section"].strip():
                errors.append(f"{cid}: empty section")
        for dim, flag in ag["coverage"].items():
            if dim not in found:
                errors.append(f"{where}: unknown coverage key '{dim}'")
            elif flag != found[dim]:
                errors.append(f"{where}: coverage.{dim}={flag} but clauses say {found[dim]}")
    return errors


def rows(data):
    for ag in data["agreements"]:
        for cl in ag["clauses"]:
            yield {
                "clause_id": cl["clause_id"],
                "agreement_id": ag["agreement_id"],
                "provider": ag["provider"],
                "product_scope": ag["product_scope"],
                "category": ag["category"],
                "document_title": ag["document_title"],
                "url": ag["url"],
                "document_date": ag["document_date"] or "",
                "dimension": cl["dimension"],
                "clause_type": cl["clause_type"],
                "section": cl["section"],
                "favors": cl["favors"],
                "mentions_agents": str(bool(cl.get("mentions_agents", False))).lower(),
                "quote": cl["quote"],
            }


def csv_columns():
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        return json.load(fh)["x-csv-columns"]


def write_csv(data, path=CSV_PATH):
    cols = csv_columns()
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=cols, quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        for row in rows(data):
            writer.writerow(row)


def summary(data):
    ags = data["agreements"]
    out = [f"agreements: {len(ags)}",
           f"clauses: {sum(len(a['clauses']) for a in ags)}"]
    for dim in DIM_LETTER:
        n = sum(1 for a in ags if a["coverage"][dim])
        out.append(f"{dim}: found in {n}/{len(ags)} agreements")
    types = Counter((c["dimension"], c["clause_type"]) for a in ags for c in a["clauses"])
    for (dim, ctype), n in sorted(types.items()):
        out.append(f"  {dim}.{ctype}: {n}")
    agent = sum(1 for a in ags for c in a["clauses"] if c.get("mentions_agents"))
    out.append(f"clauses that name agents explicitly: {agent}")
    return "\n".join(out)


def main(argv):
    data = load()
    errors = validate(data)
    if errors:
        for e in errors:
            print("ERROR:", e)
        return 1
    if "--summary" in argv:
        print(summary(data))
    if "--check" not in argv:
        write_csv(data)
        print(f"wrote {CSV_PATH.name}")
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
