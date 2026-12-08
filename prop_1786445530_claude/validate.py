#!/usr/bin/env python3
"""Validate the Agent Rate-Limit Denial Event Benchmark.

Standard library only. Checks benchmark.jsonl(.txt) against schema.json-equivalent
rules plus cross-field consistency rules and the sources.csv register.

Usage:
    python validate.py                       # validate files next to this script
    python validate.py --benchmark PATH --sources PATH [--expect 60]
    python validate.py --stats               # also print label distributions

Exit code 0 = valid, 1 = errors found.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent

REQUIRED = [
    "id", "source_url", "source_type", "title", "date_reported", "agent",
    "provider", "limit_kind", "http_status", "error_quote", "notice_given",
    "appeal_path", "recovery", "agent_impact", "issue_state", "date_closed",
]
OPTIONAL = ["plan_or_tier"]

ENUMS = {
    "source_type": {"github_issue"},
    "limit_kind": {"requests_per_window", "tokens_per_window", "plan_usage_cap",
                   "billing_or_credit_quota", "capacity_overload", "unspecified"},
    "issue_state": {"open", "closed"},
    "notice_given.advance": {"documented", "not_mentioned"},
    "notice_given.at_denial": {"limit_and_reset", "reset_time_only", "limit_value_only",
                               "generic", "no_message_quoted"},
    "appeal_path.kind": {"limit_increase_request", "upgrade_or_pay", "support_contact",
                         "issue_tracker_only", "none_found"},
    "recovery.category": {"automatic_reset", "retry_or_backoff", "user_workaround",
                          "provider_or_client_fix", "plan_change", "unresolved", "unknown"},
    "recovery.basis": {"stated_in_source", "issue_close_interval", "unknown"},
}

ID_RE = re.compile(r"^RL-[0-9]{3}$")
URL_RE = re.compile(r"^https://github\.com/[^/]+/[^/]+/issues/[0-9]+$")
SOURCES_COLUMNS = ["id", "source_url", "repo", "issue_number", "title", "verified_on"]


def _date(value, field, errs, where, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        errs.append(f"{where}: {field} must be a YYYY-MM-DD string")
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        errs.append(f"{where}: {field} '{value}' is not a valid YYYY-MM-DD date")
        return None


def _str(rec, key, errs, where, allow_empty=False):
    v = rec.get(key)
    if not isinstance(v, str) or (not allow_empty and not v.strip()):
        errs.append(f"{where}: {key} must be a {'string' if allow_empty else 'non-empty string'}")
        return ""
    return v


def _sub(rec, key, fields, optional, errs, where):
    obj = rec.get(key)
    if not isinstance(obj, dict):
        errs.append(f"{where}: {key} must be an object")
        return {}
    for f in fields:
        if f not in obj:
            errs.append(f"{where}: {key}.{f} is required")
    for f in obj:
        if f not in fields and f not in optional:
            errs.append(f"{where}: {key}.{f} is not an allowed field")
    for f in optional:
        if f in obj and not isinstance(obj[f], str):
            errs.append(f"{where}: {key}.{f} must be a string")
    return obj


def _enum(value, name, errs, where):
    if value not in ENUMS[name]:
        errs.append(f"{where}: {name} '{value}' not in {sorted(ENUMS[name])}")


def validate_record(rec, where):
    """Return a list of error strings for one record."""
    errs: list[str] = []
    if not isinstance(rec, dict):
        return [f"{where}: line is not a JSON object"]
    for k in REQUIRED:
        if k not in rec:
            errs.append(f"{where}: missing required field '{k}'")
    for k in rec:
        if k not in REQUIRED and k not in OPTIONAL:
            errs.append(f"{where}: unknown field '{k}'")
    if errs:
        return errs

    if not isinstance(rec["id"], str) or not ID_RE.match(rec["id"]):
        errs.append(f"{where}: id must match RL-NNN")
    if not isinstance(rec["source_url"], str) or not URL_RE.match(rec["source_url"]):
        errs.append(f"{where}: source_url must be a github.com issue URL")
    _enum(rec["source_type"], "source_type", errs, where)
    for k in ("title", "agent", "provider", "agent_impact"):
        _str(rec, k, errs, where)
    quote = _str(rec, "error_quote", errs, where, allow_empty=True)
    if len(quote) > 300:
        errs.append(f"{where}: error_quote longer than 300 chars")
    _enum(rec["limit_kind"], "limit_kind", errs, where)

    hs = rec["http_status"]
    if hs is not None and (not isinstance(hs, int) or isinstance(hs, bool) or not 100 <= hs <= 599):
        errs.append(f"{where}: http_status must be null or an integer 100-599")

    reported = _date(rec["date_reported"], "date_reported", errs, where)
    closed = _date(rec["date_closed"], "date_closed", errs, where, nullable=True)
    _enum(rec["issue_state"], "issue_state", errs, where)
    if rec["issue_state"] == "closed" and rec["date_closed"] is None:
        errs.append(f"{where}: closed issue needs date_closed")
    if rec["issue_state"] == "open" and rec["date_closed"] is not None:
        errs.append(f"{where}: open issue must have date_closed null")
    if reported and closed and closed < reported:
        errs.append(f"{where}: date_closed before date_reported")
    if reported and reported > dt.date.today():
        errs.append(f"{where}: date_reported is in the future")

    pt = rec.get("plan_or_tier")
    if pt is not None and not isinstance(pt, str):
        errs.append(f"{where}: plan_or_tier must be string or null")

    notice = _sub(rec, "notice_given", ["advance", "at_denial"], ["evidence"], errs, where)
    if "advance" in notice:
        _enum(notice["advance"], "notice_given.advance", errs, where)
    if "at_denial" in notice:
        _enum(notice["at_denial"], "notice_given.at_denial", errs, where)
        # Consistency: "no_message_quoted" <=> empty error_quote.
        if notice["at_denial"] == "no_message_quoted" and quote.strip():
            errs.append(f"{where}: at_denial is no_message_quoted but error_quote is non-empty")
        if notice["at_denial"] != "no_message_quoted" and not quote.strip():
            errs.append(f"{where}: at_denial '{notice['at_denial']}' needs a non-empty error_quote")

    appeal = _sub(rec, "appeal_path", ["kind"], ["evidence"], errs, where)
    if "kind" in appeal:
        _enum(appeal["kind"], "appeal_path.kind", errs, where)
        if appeal["kind"] != "none_found" and not appeal.get("evidence", "").strip():
            errs.append(f"{where}: appeal_path.kind '{appeal['kind']}' needs evidence")

    rcv = _sub(rec, "recovery", ["category", "hours", "basis"], ["evidence"], errs, where)
    if {"category", "hours", "basis"} <= rcv.keys():
        _enum(rcv["category"], "recovery.category", errs, where)
        _enum(rcv["basis"], "recovery.basis", errs, where)
        h = rcv["hours"]
        if h is not None and (isinstance(h, bool) or not isinstance(h, (int, float)) or h < 0):
            errs.append(f"{where}: recovery.hours must be null or a number >= 0")
        if (h is None) != (rcv["basis"] == "unknown"):
            errs.append(f"{where}: recovery.hours must be null exactly when basis is 'unknown'")
        if rcv["basis"] == "issue_close_interval":
            if rec["issue_state"] != "closed":
                errs.append(f"{where}: basis issue_close_interval requires a closed issue")
            elif reported and closed and isinstance(h, (int, float)):
                # Allow one day of slack because dates are day-granular.
                max_h = ((closed - reported).days + 1) * 24
                if h > max_h:
                    errs.append(f"{where}: recovery.hours {h} exceeds open->closed interval ({max_h}h)")
        if rcv["basis"] == "stated_in_source" and not rcv.get("evidence", "").strip():
            errs.append(f"{where}: recovery stated_in_source needs evidence")
        if rcv["category"] == "unresolved" and rcv["basis"] == "issue_close_interval":
            errs.append(f"{where}: unresolved recovery cannot use issue_close_interval")
    return errs


def load_sources(path: Path, errs: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != SOURCES_COLUMNS:
            errs.append(f"sources.csv: header must be {SOURCES_COLUMNS}, got {reader.fieldnames}")
            return out
        for n, row in enumerate(reader, start=2):
            where = f"sources.csv line {n}"
            if not URL_RE.match(row["source_url"] or ""):
                errs.append(f"{where}: bad source_url")
            m = re.match(r"^https://github\.com/([^/]+/[^/]+)/issues/([0-9]+)$", row["source_url"] or "")
            if m and (m.group(1) != row["repo"] or m.group(2) != row["issue_number"]):
                errs.append(f"{where}: repo/issue_number do not match source_url")
            _date(row["verified_on"], "verified_on", errs, where)
            if row["id"] in out:
                errs.append(f"{where}: duplicate id {row['id']}")
            out[row["id"]] = row
    return out


def default_benchmark() -> Path:
    for name in ("benchmark.jsonl", "benchmark.jsonl.txt"):
        p = HERE / name
        if p.exists():
            return p
    return HERE / "benchmark.jsonl"


def validate(benchmark: Path, sources: Path, expect: int | None):
    errs: list[str] = []
    records = []
    with benchmark.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as e:
                errs.append(f"line {n}: invalid JSON ({e})")
                continue
            where = f"line {n} ({rec.get('id', '?') if isinstance(rec, dict) else '?'})"
            errs.extend(validate_record(rec, where))
            records.append(rec)

    if expect is not None and len(records) != expect:
        errs.append(f"expected {expect} records, found {len(records)}")
    ids = Counter(r.get("id") for r in records if isinstance(r, dict))
    urls = Counter(r.get("source_url") for r in records if isinstance(r, dict))
    errs += [f"duplicate id {k}" for k, c in ids.items() if c > 1]
    errs += [f"duplicate source_url {k}" for k, c in urls.items() if c > 1]
    expected_ids = [f"RL-{i:03d}" for i in range(1, len(records) + 1)]
    if [r.get("id") for r in records if isinstance(r, dict)] != expected_ids:
        errs.append("ids must run RL-001..RL-NNN in order")

    src = load_sources(sources, errs)
    for r in records:
        if not isinstance(r, dict) or "id" not in r:
            continue
        row = src.get(r["id"])
        if row is None:
            errs.append(f"{r['id']}: not listed in sources.csv")
            continue
        if row["source_url"] != r.get("source_url"):
            errs.append(f"{r['id']}: source_url differs from sources.csv")
        if row["title"] != r.get("title"):
            errs.append(f"{r['id']}: title differs from sources.csv")
    extra = set(src) - set(ids)
    errs += [f"sources.csv: {i} has no benchmark record" for i in sorted(extra)]
    return records, errs


def print_stats(records):
    def show(name, values):
        c = Counter(values)
        print(f"\n{name}:")
        for k, v in c.most_common():
            print(f"  {k:<28} {v:>3}  ({100 * v / len(records):.0f}%)")

    # Group "Claude Code (VS Code extension)" etc. under their family name.
    show("provider (family)", [r["provider"].split(" (")[0] for r in records])
    show("agent (family)", [r["agent"].split(" (")[0] for r in records])
    show("limit_kind", [r["limit_kind"] for r in records])
    show("notice_given.advance", [r["notice_given"]["advance"] for r in records])
    show("notice_given.at_denial", [r["notice_given"]["at_denial"] for r in records])
    show("appeal_path.kind", [r["appeal_path"]["kind"] for r in records])
    show("recovery.category", [r["recovery"]["category"] for r in records])
    show("recovery.basis", [r["recovery"]["basis"] for r in records])
    stated = sorted(r["recovery"]["hours"] for r in records if r["recovery"]["basis"] == "stated_in_source")
    if stated:
        print(f"\nrecovery hours stated in source (n={len(stated)}): "
              f"min {stated[0]}, median {stated[len(stated) // 2]}, max {stated[-1]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--benchmark", type=Path, default=None)
    ap.add_argument("--sources", type=Path, default=HERE / "sources.csv")
    ap.add_argument("--expect", type=int, default=60, help="required record count (0 = any)")
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args(argv)
    bench = a.benchmark or default_benchmark()
    records, errs = validate(bench, a.sources, a.expect or None)
    if errs:
        for e in errs:
            print("ERROR", e)
        print(f"\nFAIL: {len(errs)} error(s) in {len(records)} record(s)")
        return 1
    print(f"OK: {len(records)} records valid ({bench.name}, {a.sources.name})")
    if a.stats:
        print_stats(records)
    return 0


if __name__ == "__main__":
    sys.exit(main())
