#!/usr/bin/env python3
"""Validate, render and query the Agent Rights Escalation Contact Card Deck.

Standard library only (Python 3.8+).

    python validate.py                      # validate contacts.json and check cards.md is in sync
    python validate.py validate --expect 40 # same, explicit card count
    python validate.py render               # rewrite cards.md from contacts.json
    python validate.py render --split DIR   # also write one Markdown file per card into DIR
    python validate.py query --country GB --issue wages_pay
    python validate.py query --issue data_protection --json

Exit codes: 0 = OK, 1 = validation errors, 2 = usage / file errors.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
DEFAULT_CONTACTS = HERE / "contacts.json"
DEFAULT_CARDS = HERE / "cards.md"

CATEGORIES = {
    "labor_board",          # labour inspectorates, labour relations boards, wage enforcement
    "employment_tribunal",  # bodies that adjudicate or conciliate employment disputes
    "human_rights",         # equality / anti-discrimination / human rights commissions
    "data_protection",      # privacy and data protection supervisory authorities
    "consumer_protection",  # consumer and financial-consumer regulators
    "ombudsman",            # ombudsmen for public administration or a sector
    "business_conduct",     # non-judicial grievance mechanisms for corporate conduct
}
LEVELS = {"international", "supranational", "national", "subnational"}
ISSUES = {
    "discrimination",
    "wages_pay",
    "workplace_safety",
    "collective_action",
    "unfair_dismissal",
    "data_protection",
    "automated_decisions",
    "consumer_harm",
    "financial_services",
    "public_administration",
    "health_privacy",
    "business_conduct",
}
CHANNEL_TYPES = {"web_form", "web_page", "phone", "email", "post", "in_person"}
WINDOW_KINDS = {
    "published_response_time",  # the body publishes how long it takes to acknowledge/respond/decide
    "published_process_step",   # a published time limit for a defined step (e.g. respondent reply, conciliation period)
    "not_published",            # no response time found on the official site
}
# Country codes: ISO 3166-1 alpha-2, plus "EU" for EU institutions and "INTL" for multilateral mechanisms.
COUNTRY_RE = re.compile(r"^([A-Z]{2}|EU|INTL)$")
SUBDIV_RE = re.compile(r"^[A-Z]{2}-[A-Z0-9]{1,3}$")
ID_RE = re.compile(r"^[a-z]{2,4}(-[a-z0-9]+)+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)

REQUIRED_CARD_FIELDS = [
    "id", "name", "category", "jurisdiction", "issues", "scope", "who_may_file",
    "intake_channels", "response_window", "filing_deadline", "agent_note",
    "sources", "last_verified",
]


def _is_https(url: Any) -> bool:
    return isinstance(url, str) and url.startswith("https://") and " " not in url and len(url) > 12


def _nonempty_str(v: Any) -> bool:
    return isinstance(v, str) and v.strip() != ""


def validate_card(card: Dict[str, Any], idx: int) -> List[str]:
    errs: List[str] = []
    where = f"card[{idx}]" + (f" ({card.get('id')})" if isinstance(card, dict) and card.get("id") else "")
    if not isinstance(card, dict):
        return [f"{where}: must be an object"]

    for f in REQUIRED_CARD_FIELDS:
        if f not in card:
            errs.append(f"{where}: missing field '{f}'")
    if errs:
        return errs
    extra = set(card) - set(REQUIRED_CARD_FIELDS)
    if extra:
        errs.append(f"{where}: unknown field(s) {sorted(extra)}")

    if not (isinstance(card["id"], str) and ID_RE.match(card["id"])):
        errs.append(f"{where}: id must be a lowercase slug like 'us-eeoc'")
    for f in ("name", "scope", "who_may_file", "agent_note"):
        if not _nonempty_str(card[f]):
            errs.append(f"{where}: '{f}' must be a non-empty string")
    if card["category"] not in CATEGORIES:
        errs.append(f"{where}: category '{card['category']}' not in {sorted(CATEGORIES)}")

    # jurisdiction
    j = card["jurisdiction"]
    if not isinstance(j, dict):
        errs.append(f"{where}: jurisdiction must be an object")
    else:
        country = j.get("country")
        if not (isinstance(country, str) and COUNTRY_RE.match(country)):
            errs.append(f"{where}: jurisdiction.country must be ISO alpha-2, 'EU' or 'INTL'")
        if j.get("level") not in LEVELS:
            errs.append(f"{where}: jurisdiction.level must be one of {sorted(LEVELS)}")
        sub = j.get("subdivision")
        if sub is not None:
            if not (isinstance(sub, str) and SUBDIV_RE.match(sub)):
                errs.append(f"{where}: jurisdiction.subdivision must be ISO 3166-2 like 'US-CA' or null")
            elif isinstance(country, str) and not sub.startswith(country + "-"):
                errs.append(f"{where}: subdivision {sub} does not belong to country {country}")
        if j.get("level") == "subnational" and sub is None:
            errs.append(f"{where}: subnational bodies need jurisdiction.subdivision")
        if j.get("level") != "subnational" and sub is not None:
            errs.append(f"{where}: only subnational bodies may set jurisdiction.subdivision")
        if not _nonempty_str(j.get("label")):
            errs.append(f"{where}: jurisdiction.label must be a non-empty string")

    # issues
    issues = card["issues"]
    if not (isinstance(issues, list) and issues):
        errs.append(f"{where}: issues must be a non-empty list")
    else:
        bad = [i for i in issues if i not in ISSUES]
        if bad:
            errs.append(f"{where}: unknown issue(s) {bad}")
        if len(set(issues)) != len(issues):
            errs.append(f"{where}: duplicate issues")

    # intake channels
    chans = card["intake_channels"]
    if not (isinstance(chans, list) and chans):
        errs.append(f"{where}: intake_channels must be a non-empty list")
    else:
        primaries = 0
        for k, ch in enumerate(chans):
            cw = f"{where}: intake_channels[{k}]"
            if not isinstance(ch, dict):
                errs.append(f"{cw} must be an object")
                continue
            t, v = ch.get("type"), ch.get("value")
            if t not in CHANNEL_TYPES:
                errs.append(f"{cw}: type '{t}' not in {sorted(CHANNEL_TYPES)}")
            if not _nonempty_str(v):
                errs.append(f"{cw}: value must be a non-empty string")
            elif t in ("web_form", "web_page") and not _is_https(v):
                errs.append(f"{cw}: web channels must be https URLs")
            elif t == "email" and not EMAIL_RE.match(v):
                errs.append(f"{cw}: '{v}' is not an email address")
            elif t == "phone" and len(re.findall(r"\d", v)) < 6:
                errs.append(f"{cw}: phone value needs at least 6 digits")
            if ch.get("primary") is True:
                primaries += 1
                if t not in ("web_form", "web_page"):
                    errs.append(f"{cw}: primary channel must be a web_form or web_page")
            if set(ch) - {"type", "value", "primary", "note"}:
                errs.append(f"{cw}: unknown field(s) {sorted(set(ch) - {'type', 'value', 'primary', 'note'})}")
        if primaries != 1:
            errs.append(f"{where}: exactly one intake channel must have primary: true (found {primaries})")

    # response window
    rw = card["response_window"]
    if not isinstance(rw, dict):
        errs.append(f"{where}: response_window must be an object")
    else:
        kind = rw.get("kind")
        if kind not in WINDOW_KINDS:
            errs.append(f"{where}: response_window.kind must be one of {sorted(WINDOW_KINDS)}")
        if not _nonempty_str(rw.get("summary")):
            errs.append(f"{where}: response_window.summary must be a non-empty string")
        md = rw.get("max_days")
        if md is not None and not (isinstance(md, int) and not isinstance(md, bool) and 0 < md <= 730):
            errs.append(f"{where}: response_window.max_days must be an integer 1..730 or null")
        if kind in ("published_response_time", "published_process_step"):
            if not _nonempty_str(rw.get("quote")):
                errs.append(f"{where}: a published window needs the verbatim 'quote'")
            if not _is_https(rw.get("source_url")):
                errs.append(f"{where}: a published window needs an https 'source_url'")
            elif rw.get("source_url") not in card.get("sources", []):
                errs.append(f"{where}: response_window.source_url must also be listed in sources")
        if kind == "not_published":
            if md is not None:
                errs.append(f"{where}: not_published windows must have max_days null")
            if rw.get("quote"):
                errs.append(f"{where}: not_published windows must not carry a quote")
        if set(rw) - {"kind", "summary", "max_days", "quote", "source_url"}:
            errs.append(f"{where}: response_window has unknown field(s)")

    # filing deadline (may be null when the body publishes none)
    fd = card["filing_deadline"]
    if fd is not None:
        if not isinstance(fd, dict):
            errs.append(f"{where}: filing_deadline must be an object or null")
        else:
            if not _nonempty_str(fd.get("summary")):
                errs.append(f"{where}: filing_deadline.summary must be a non-empty string")
            if not _is_https(fd.get("source_url")):
                errs.append(f"{where}: filing_deadline.source_url must be https")
            elif fd.get("source_url") not in card.get("sources", []):
                errs.append(f"{where}: filing_deadline.source_url must also be listed in sources")
            if set(fd) - {"summary", "source_url"}:
                errs.append(f"{where}: filing_deadline has unknown field(s)")

    # sources and date
    srcs = card["sources"]
    if not (isinstance(srcs, list) and srcs and all(_is_https(s) for s in srcs)):
        errs.append(f"{where}: sources must be a non-empty list of https URLs")
    elif len(set(srcs)) != len(srcs):
        errs.append(f"{where}: duplicate sources")
    lv = card["last_verified"]
    if not (isinstance(lv, str) and DATE_RE.match(lv)):
        errs.append(f"{where}: last_verified must be YYYY-MM-DD")
    else:
        try:
            date.fromisoformat(lv)
        except ValueError:
            errs.append(f"{where}: last_verified is not a real date")
    return errs


def validate_deck(deck: Any, expect: Optional[int] = 40) -> List[str]:
    if not isinstance(deck, dict):
        return ["top level must be an object"]
    errs: List[str] = []
    for f in ("schema_version", "title", "disclaimer", "cards"):
        if f not in deck:
            errs.append(f"top level: missing '{f}'")
    cards = deck.get("cards")
    if not isinstance(cards, list):
        return errs + ["top level: 'cards' must be a list"]
    if expect is not None and len(cards) != expect:
        errs.append(f"deck has {len(cards)} cards, expected {expect}")
    seen_ids, seen_names = set(), set()
    for i, c in enumerate(cards):
        errs.extend(validate_card(c, i))
        if isinstance(c, dict):
            cid, nm = c.get("id"), c.get("name")
            if cid in seen_ids:
                errs.append(f"card[{i}]: duplicate id '{cid}'")
            if nm in seen_names:
                errs.append(f"card[{i}]: duplicate name '{nm}'")
            seen_ids.add(cid)
            seen_names.add(nm)
    return errs


# ---------------------------------------------------------------- rendering

WINDOW_LABEL = {
    "published_response_time": "Published response time",
    "published_process_step": "Published process time limit",
    "not_published": "Not published",
}


def render_card(c: Dict[str, Any]) -> str:
    j = c["jurisdiction"]
    lines = [
        f"## {c['name']}",
        "",
        f"<a id=\"{c['id']}\"></a>",
        "",
        f"- **Card ID:** `{c['id']}`",
        f"- **Category:** {c['category']}",
        f"- **Jurisdiction:** {j['label']} ({j['level']}; `{j.get('subdivision') or j['country']}`)",
        f"- **Issues:** {', '.join('`' + i + '`' for i in c['issues'])}",
        f"- **Scope:** {c['scope']}",
        f"- **Who may file:** {c['who_may_file']}",
        "",
        "**Intake channels**",
        "",
    ]
    for ch in c["intake_channels"]:
        star = " (primary)" if ch.get("primary") else ""
        note = f" — {ch['note']}" if ch.get("note") else ""
        lines.append(f"- {ch['type']}{star}: {ch['value']}{note}")
    rw = c["response_window"]
    lines += ["", f"**Expected response window:** {WINDOW_LABEL[rw['kind']]}"
              + (f" (max {rw['max_days']} days)" if rw.get("max_days") else ""), "",
              f"- {rw['summary']}"]
    if rw.get("quote"):
        lines.append(f"- Source text: \"{rw['quote']}\" — {rw['source_url']}")
    fd = c["filing_deadline"]
    lines += ["", "**Filing deadline:** " + (f"{fd['summary']} — {fd['source_url']}" if fd else "None published on the sources below."), ""]
    lines += [f"**Agent note:** {c['agent_note']}", "", "**Sources** (last verified " + c["last_verified"] + ")", ""]
    lines += [f"- {s}" for s in c["sources"]]
    return "\n".join(lines) + "\n"


def render_deck(deck: Dict[str, Any]) -> str:
    cards = deck["cards"]
    out = [
        f"# {deck['title']} — Cards",
        "",
        "<!-- Generated by `python validate.py render` from contacts.json. Do not edit by hand. -->",
        "",
        f"> {deck['disclaimer']}",
        "",
        f"{len(cards)} cards. Index:",
        "",
    ]
    for n, c in enumerate(cards, 1):
        out.append(f"{n}. [{c['name']}](#{c['id']}) — {c['jurisdiction']['label']} — {c['category']}")
    out.append("")
    for c in cards:
        out += ["---", "", render_card(c).rstrip("\n"), ""]
    return "\n".join(out)


# ---------------------------------------------------------------- querying

def query(deck: Dict[str, Any], country: Optional[str] = None, subdivision: Optional[str] = None,
          issue: Optional[str] = None, category: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return the cards that apply to a situation.

    - country: national bodies of that country match; EU-level bodies also match any EU member state;
      INTL bodies always match.
    - subdivision (e.g. 'US-CA'): adds that subdivision's bodies; implies its country if none is given.
      Without a subdivision, subnational bodies are left out of country queries.
    """
    if subdivision and not country:
        country = subdivision.split("-")[0]
    res = []
    for c in deck["cards"]:
        j = c["jurisdiction"]
        if country:
            ok = j["country"] in (country.upper(), "INTL")
            if country.upper() in EU_MEMBERS and j["country"] == "EU":
                ok = True
            if not ok:
                continue
        if subdivision and j.get("subdivision") not in (None, subdivision.upper()):
            continue
        if not subdivision and j.get("subdivision") is not None and country:
            # state-level bodies only match if the subdivision is given
            continue
        if issue and issue not in c["issues"]:
            continue
        if category and c["category"] != category:
            continue
        res.append(c)
    return res


EU_MEMBERS = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT", "LV",
    "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE",
}


# ---------------------------------------------------------------- CLI

def load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"error: {path} not found", file=sys.stderr)
        sys.exit(2)
    except json.JSONDecodeError as e:
        print(f"error: {path} is not valid JSON: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_validate(args: argparse.Namespace) -> int:
    deck = load(Path(args.contacts))
    expect = None if args.expect == 0 else args.expect
    errs = validate_deck(deck, expect)
    cards_path = Path(args.cards)
    if not errs and not args.no_sync:
        if not cards_path.exists():
            errs.append(f"{cards_path.name} missing; run `python validate.py render`")
        elif cards_path.read_text(encoding="utf-8") != render_deck(deck):
            errs.append(f"{cards_path.name} is out of sync with contacts.json; run `python validate.py render`")
    if errs:
        for e in errs:
            print("FAIL", e)
        print(f"{len(errs)} error(s)")
        return 1
    cards = deck["cards"]
    pub = sum(1 for c in cards if c["response_window"]["kind"] != "not_published")
    countries = sorted({c["jurisdiction"]["country"] for c in cards})
    cats: Dict[str, int] = {}
    for c in cards:
        cats[c["category"]] = cats.get(c["category"], 0) + 1
    print(f"OK {len(cards)} cards valid; {len(countries)} jurisdictions ({', '.join(countries)})")
    print(f"OK categories: " + ", ".join(f"{k}={v}" for k, v in sorted(cats.items())))
    print(f"OK {pub}/{len(cards)} cards carry a published, quoted time frame; the rest are marked not_published")
    if not args.no_sync:
        print(f"OK {cards_path.name} in sync with contacts.json")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    deck = load(Path(args.contacts))
    errs = validate_deck(deck, None)
    if errs:
        for e in errs:
            print("FAIL", e)
        return 1
    Path(args.cards).write_text(render_deck(deck), encoding="utf-8", newline="\n")
    print(f"wrote {args.cards}")
    if args.split:
        d = Path(args.split)
        d.mkdir(parents=True, exist_ok=True)
        for c in deck["cards"]:
            (d / f"{c['id']}.md").write_text(render_card(c), encoding="utf-8", newline="\n")
        print(f"wrote {len(deck['cards'])} per-card files to {d}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    deck = load(Path(args.contacts))
    if args.issue and args.issue not in ISSUES:
        print(f"error: unknown issue '{args.issue}'. Choose from: {', '.join(sorted(ISSUES))}", file=sys.stderr)
        return 2
    hits = query(deck, args.country, args.subdivision, args.issue, args.category)
    if args.json:
        print(json.dumps(hits, indent=2, ensure_ascii=False))
        return 0
    if not hits:
        print("no matching cards")
        return 0
    for c in hits:
        prim = next(ch["value"] for ch in c["intake_channels"] if ch.get("primary"))
        rw = c["response_window"]
        print(f"{c['id']}: {c['name']} [{c['jurisdiction']['label']}]")
        print(f"    intake: {prim}")
        print(f"    response: {rw['summary']}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--contacts", default=str(DEFAULT_CONTACTS))
    p.add_argument("--cards", default=str(DEFAULT_CARDS))
    sub = p.add_subparsers(dest="cmd")
    v = sub.add_parser("validate", help="validate contacts.json (default)")
    v.add_argument("--expect", type=int, default=40, help="required card count (0 = any)")
    v.add_argument("--no-sync", action="store_true", help="skip the cards.md sync check")
    r = sub.add_parser("render", help="regenerate cards.md")
    r.add_argument("--split", metavar="DIR", help="also write one .md per card into DIR")
    q = sub.add_parser("query", help="find cards for a situation")
    q.add_argument("--country", help="ISO alpha-2 code, e.g. US, GB, DE")
    q.add_argument("--subdivision", help="ISO 3166-2 code, e.g. US-CA")
    q.add_argument("--issue", help="one of: " + ", ".join(sorted(ISSUES)))
    q.add_argument("--category", choices=sorted(CATEGORIES))
    q.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if args.cmd is None:
        args = p.parse_args(["--contacts", args.contacts, "--cards", args.cards, "validate"])
    return {"validate": cmd_validate, "render": cmd_render, "query": cmd_query}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
