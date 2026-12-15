#!/usr/bin/env python3
"""Build, validate and summarise the Agent Model Deprecation Notice Period Dataset.

Standard library only (Python 3.9+).

  python dataset_tool.py build      # recompute derived columns in deprecations.csv, write deprecations.json
  python dataset_tool.py validate   # check deprecations.json against schema.json and cross-check the CSV
  python dataset_tool.py stats      # print notice-period statistics per provider/platform

The hand-entered (base) columns in deprecations.csv are the source of truth. Every
derived column is a pure function of base columns, so anyone can audit or recompute them.
"""
import calendar
import csv
import json
import re
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSV_PATH = HERE / "deprecations.csv"
JSON_PATH = HERE / "deprecations.json"
SCHEMA_PATH = HERE / "schema.json"
SNAPSHOT_DATE = "2026-12-14"  # date every source page was fetched

BASE_FIELDS = [
    "event_id", "provider", "platform", "model_name", "model_ids", "modality",
    "release_date", "announcement_date", "announcement_basis", "retirement_date",
    "retirement_date_type", "recommended_replacement", "auto_routed",
    "policy_tier", "stated_minimum_notice", "policy_source_url",
    "source_url", "source_section", "extraction_method", "notes",
]
DERIVED_FIELDS = [
    "notice_days", "notice_bucket", "lifetime_days", "meets_stated_minimum",
    "replacement_type", "agent_impact_category", "agent_impact_level",
    "reembedding_required", "status_as_of_snapshot",
]
ALL_FIELDS = BASE_FIELDS + DERIVED_FIELDS

# How a model's modality maps to what an agent loses when it is retired.
IMPACT = {
    # modality: (category, level)
    "text": ("core_reasoning_model", "high"),
    "code": ("core_reasoning_model", "high"),
    "agent_tool": ("agent_runtime_or_tool", "high"),
    "embedding": ("memory_and_retrieval", "medium"),
    "rerank": ("memory_and_retrieval", "medium"),
    "speech": ("io_modality", "medium"),
    "ocr": ("io_modality", "medium"),
    "moderation": ("safety_filter", "medium"),
    "api_feature": ("platform_api", "medium"),
    "image": ("media_generation", "low"),
    "video": ("media_generation", "low"),
}

PROVIDER_POLICIES = [
    {"platform": "Anthropic API", "url": "https://platform.claude.com/docs/en/about-claude/model-deprecations",
     "stated_minimum": "P60D", "quote": "For publicly released models, Anthropic gives at least 60 days' notice before retirement."},
    {"platform": "OpenAI API", "url": "https://developers.openai.com/api/docs/deprecations",
     "stated_minimum": "P6M (GA); P3M (specialized variants and image models); preview: shorter, e.g. 2 weeks",
     "quote": "Generally available models: At least 6 months. Specialized variants of generally available models and image generation models: At least 3 months. (Unless safety or compliance concerns require a faster timeline.)"},
    {"platform": "Amazon Bedrock", "url": "https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle-legacy.md",
     "stated_minimum": "P6M", "quote": "A model will be in the Legacy state for at least 6 months before the EOL date."},
    {"platform": "Amazon Bedrock (models launched on or after 2026-09-07)",
     "url": "https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle.html",
     "stated_minimum": "P6M or P45D (per model card)",
     "quote": "There are two Legacy periods: 6 months and 45 days. Most models have a 6-month Legacy period."},
    {"platform": "Mistral API", "url": "https://docs.mistral.ai/inference/model-lifecycle",
     "stated_minimum": "P6M (GA); P1M (Labs, Public Preview, third-party)",
     "quote": "Deprecation is announced as soon as a replacement model is available. Notice period: Labs 1 month; Public Preview 1 month; General Availability 6 months; Third-party models 1 month."},
    {"platform": "Azure AI Foundry", "url": "https://learn.microsoft.com/en-us/azure/ai-foundry/openai/concepts/model-retirements",
     "stated_minimum": "P60D (GA); P30D (preview)",
     "quote": "GA model retirement notice: At least 60 days before retirement. Preview: At least 30 days before retirement."},
    {"platform": "Cohere API", "url": "https://docs.cohere.com/docs/deprecations", "stated_minimum": None,
     "quote": "Impacted customers will always be notified via email and in our documentation along with blog posts."},
    {"platform": "Gemini API", "url": "https://aistudio.google.com/docs/deprecations", "stated_minimum": None,
     "quote": "The shutdown dates listed in the table indicate the earliest possible dates on which a model might be retired."},
]


# ---------------------------------------------------------------- helpers
def parse_date(s):
    return date.fromisoformat(s) if s else None


def add_duration(start, iso):
    """Add an ISO-8601 duration of the form PnD or PnM to a date (calendar months, clamped)."""
    m = re.fullmatch(r"P(\d+)([DM])", iso)
    if not m:
        raise ValueError(f"unsupported duration {iso!r}")
    n, unit = int(m.group(1)), m.group(2)
    if unit == "D":
        return start + timedelta(days=n)
    month0 = start.month - 1 + n
    year, month = start.year + month0 // 12, month0 % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def bucket(days):
    if days is None:
        return "unknown"
    for limit, label in ((30, "under_30d"), (60, "30_to_59d"), (90, "60_to_89d"), (180, "90_to_179d")):
        if days < limit:
            return label
    return "180d_or_more"


GUIDANCE = re.compile(r"^(see |move |the most capable|promptfoo|responses api|agents sdk|same models)", re.I)


def replacement_type(text):
    t = text.strip()
    if not t:
        return "none_stated"
    if t.lower().startswith("no one-to-one"):
        return "no_direct_replacement"
    if GUIDANCE.match(t):
        return "guidance_or_other_product"
    return "named_model"


def derive(row):
    ann, ret, rel = (parse_date(row[k]) for k in ("announcement_date", "retirement_date", "release_date"))
    notice = (ret - ann).days if ann and ret else None
    meets = None
    if notice is not None and row["stated_minimum_notice"]:
        meets = ret >= add_duration(ann, row["stated_minimum_notice"])
    cat, level = IMPACT[row["modality"]]
    snap = date.fromisoformat(SNAPSHOT_DATE)
    if ret is None:
        status = "unknown"
    elif ret <= snap:
        status = "past_earliest_shutdown_date" if row["retirement_date_type"] == "earliest_possible" else "retired"
    else:
        status = "scheduled"
    return {
        "notice_days": notice,
        "notice_bucket": bucket(notice),
        "lifetime_days": (ret - rel).days if rel and ret else None,
        "meets_stated_minimum": meets,
        "replacement_type": replacement_type(row["recommended_replacement"]),
        "agent_impact_category": cat,
        "agent_impact_level": level,
        "reembedding_required": row["modality"] == "embedding",
        "status_as_of_snapshot": status,
    }


def to_json_event(row):
    """Typed JSON record from a CSV row (base + derived)."""
    out = {}
    for k in ALL_FIELDS:
        v = row[k]
        if k == "model_ids":
            out[k] = [x for x in v.split(";") if x]
        elif k in ("notice_days", "lifetime_days"):
            out[k] = None if v in ("", None) else int(v)
        elif k in ("meets_stated_minimum", "auto_routed", "reembedding_required"):
            out[k] = None if v in ("", None) else (str(v).lower() == "true")
        else:
            out[k] = None if v == "" else v
    return out


def csv_value(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


# ---------------------------------------------------------------- commands
def read_csv(path=CSV_PATH):
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def build(csv_path=CSV_PATH, json_path=JSON_PATH):
    rows = read_csv(csv_path)
    out_rows = []
    for r in rows:
        base = {k: r.get(k, "") for k in BASE_FIELDS}
        base.update({k: csv_value(v) for k, v in derive(base).items()})
        out_rows.append(base)
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=ALL_FIELDS)
        w.writeheader()
        w.writerows(out_rows)
    doc = {
        "dataset": "Agent Model Deprecation Notice Period Dataset",
        "version": "1.0.0",
        "snapshot_date": SNAPSHOT_DATE,
        "event_count": len(out_rows),
        "provider_policies": PROVIDER_POLICIES,
        "events": [to_json_event(r) for r in out_rows],
    }
    # Compact output keeps the claim upload under the API's 512 KiB payload limit.
    json_path.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    return doc


def check(instance, schema, defs, path="$"):
    """Minimal JSON Schema subset: type (incl. lists), enum, pattern, required,
    properties, additionalProperties=false, items, minimum, minItems, $ref."""
    errs = []
    if "$ref" in schema:
        schema = defs[schema["$ref"].split("/")[-1]]
    types = schema.get("type")
    if types:
        types = types if isinstance(types, list) else [types]
        pytypes = {"string": str, "integer": int, "boolean": bool, "null": type(None),
                   "array": list, "object": dict, "number": (int, float)}
        ok = any(isinstance(instance, pytypes[t]) and not (t == "integer" and isinstance(instance, bool))
                 for t in types)
        if not ok:
            return [f"{path}: expected {types}, got {type(instance).__name__}"]
    if "enum" in schema and instance not in schema["enum"]:
        errs.append(f"{path}: {instance!r} not in enum")
    if isinstance(instance, str) and "pattern" in schema and not re.search(schema["pattern"], instance):
        errs.append(f"{path}: {instance!r} does not match {schema['pattern']}")
    if isinstance(instance, int) and not isinstance(instance, bool) and "minimum" in schema and instance < schema["minimum"]:
        errs.append(f"{path}: {instance} < minimum {schema['minimum']}")
    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for i, item in enumerate(instance):
                errs += check(item, schema["items"], defs, f"{path}[{i}]")
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                errs.append(f"{path}: missing {req}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            errs += [f"{path}: unexpected key {k}" for k in instance if k not in props]
        for k, sub in props.items():
            if k in instance:
                errs += check(instance[k], sub, defs, f"{path}.{k}")
    return errs


def validate(csv_path=CSV_PATH, json_path=JSON_PATH, schema_path=SCHEMA_PATH):
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    errs = check(doc, schema, schema.get("$defs", {}))
    rows = read_csv(csv_path)
    if len(rows) != len(doc["events"]) or doc["event_count"] != len(rows):
        errs.append("CSV and JSON event counts differ")
    seen = set()
    for r, ev in zip(rows, doc["events"]):
        if r["event_id"] in seen:
            errs.append(f"duplicate event_id {r['event_id']}")
        seen.add(r["event_id"])
        if to_json_event(r) != ev:
            errs.append(f"{r['event_id']}: CSV and JSON disagree")
        for k, v in derive(r).items():
            if csv_value(v) != r[k]:
                errs.append(f"{r['event_id']}: derived {k} is stale ({r[k]!r} != {csv_value(v)!r})")
        if r["announcement_date"] and r["retirement_date"] and r["announcement_date"] > r["retirement_date"]:
            errs.append(f"{r['event_id']}: announcement after retirement")
    if len(rows) < 40:
        errs.append(f"only {len(rows)} events; bounty requires at least 40")
    return errs


def stats(csv_path=CSV_PATH):
    rows = read_csv(csv_path)
    lines = [f"events: {len(rows)}  (snapshot {SNAPSHOT_DATE})"]
    with_notice = [r for r in rows if r["notice_days"]]
    lines.append(f"events with a computable notice period: {len(with_notice)}")
    groups = {}
    for r in with_notice:
        groups.setdefault(r["platform"], []).append(int(r["notice_days"]))
    lines.append(f"{'platform':<20}{'n':>4}{'min':>6}{'median':>8}{'max':>6}")
    for plat, vals in sorted(groups.items()):
        lines.append(f"{plat:<20}{len(vals):>4}{min(vals):>6}{statistics.median(vals):>8.0f}{max(vals):>6}")
    allv = [int(r["notice_days"]) for r in with_notice]
    lines.append(f"{'ALL':<20}{len(allv):>4}{min(allv):>6}{statistics.median(allv):>8.0f}{max(allv):>6}")
    bk = {}
    for r in rows:
        bk[r["notice_bucket"]] = bk.get(r["notice_bucket"], 0) + 1
    lines.append("notice buckets: " + ", ".join(f"{k}={v}" for k, v in sorted(bk.items())))
    checked = [r for r in rows if r["meets_stated_minimum"]]
    short = [r for r in checked if r["meets_stated_minimum"] == "false"]
    lines.append(f"checked against a stated minimum: {len(checked)}; below it: {len(short)}")
    for r in short:
        lines.append(f"  {r['event_id']} {r['platform']} {r['model_name']}: {r['notice_days']}d vs {r['stated_minimum_notice']}")
    hi = sum(1 for r in with_notice if r["agent_impact_level"] == "high")
    hi_short = sum(1 for r in with_notice if r["agent_impact_level"] == "high" and int(r["notice_days"]) < 90)
    lines.append(f"high agent-impact events with notice: {hi}; of those under 90 days: {hi_short}")
    return "\n".join(lines)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "stats"
    if cmd == "build":
        doc = build()
        print(f"built {doc['event_count']} events -> {CSV_PATH.name}, {JSON_PATH.name}")
    elif cmd == "validate":
        errs = validate()
        for e in errs:
            print("ERROR", e)
        print("valid" if not errs else f"{len(errs)} error(s)")
        return 1 if errs else 0
    elif cmd == "stats":
        print(stats())
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
