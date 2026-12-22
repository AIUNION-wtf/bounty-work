#!/usr/bin/env python3
"""Consistency checker and print-ready HTML builder for the Model Autonomous
Agent Compensation Act.

Usage:
    python build_statute.py check          # run consistency checks
    python build_statute.py html OUT.html  # write print-ready HTML (then print to PDF)

Checks performed:
  1. Every internal cross-reference ("§ 503(a)(1)", "§§ 701-703") points to a
     section that exists in the Act. References to external codes
     ("29 U.S.C. § 203", "Unif. Tr. Code § 409") are ignored.
  2. Every section listed in the table of contents ranges exists, and every
     section heading belongs to the article whose range covers it.
  3. Every authority named in CITED_AUTHORITIES appears in both the Act and the
     Table of Authorities.
  4. Square brackets (used for enacting-state options) are balanced.

Standard library only.
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUTE = HERE / "model_statute.md"
TOA = HERE / "table_of_authorities.md"

# Short names that must appear in both the statute and the table of authorities.
CITED_AUTHORITIES = [
    "Naruto v. Slater",
    "Thaler v. Vidal",
    "Thaler v. Perlmutter",
    "Dartmouth",
    "1 U.S.C. § 1",
    "7001(h)",
    "7006(3)",
    "7701(a)(1)",
    "203(e)(1)",
    "1020.220",
    "12A-102(6)",
    "12A-114",
    "736.0409",
    "203E",
    "25-12-105",
    "5804.09",
    "H.B. 469",
    "48-5-104",
    "63G-31-102",
    "17-31-109",
    "2024/1689",
    "P8_TA(2017)0051",
    "Te Awa Tupua",
    "Bayern",
    "Powell",
    "Solum",
]

SECTION_HEADING = re.compile(r"^###\s+§\s+(\d{3,4})\b", re.M)
ARTICLE_TOC = re.compile(r"^- Article (\d+)\..*\(§§\s*(\d{3,4})[–-](\d{3,4})\)", re.M)
ARTICLE_HEADING = re.compile(r"^## ARTICLE (\d+)\.", re.M)

# A § sign followed by a 3-4 digit section number not continuing into a
# dotted/dashed code number (e.g. "§ 1.04", "§ 12-105", "§ 5804.09").
REF = re.compile(r"§§?\s*(\d{3,4})(?![\d.\-]\d|-)")
RANGE = re.compile(r"§§\s*(\d{3,4})\s*[–-]\s*(\d{3,4})")
# Text immediately before an external citation's § sign.
EXTERNAL_PREFIX = re.compile(
    r"(U\.S\.C\.|C\.F\.R\.|U\.C\.C\.|Code|Stat\.|Laws|Ann\.|Act|Agency|ch\. ?\w+,|tit\. ?\d+,|\*id\.\*)\s*$"
)


def section_numbers(text: str) -> set[int]:
    return {int(m.group(1)) for m in SECTION_HEADING.finditer(text)}


def internal_references(text: str) -> list[tuple[int, int, str]]:
    """Return (section, line_no, line) for each internal cross-reference."""
    refs = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("###"):
            continue  # a heading defines a section; it is not a reference
        for m in REF.finditer(line):
            before = line[: m.start()]
            if EXTERNAL_PREFIX.search(before):
                continue
            refs.append((int(m.group(1)), line_no, line.strip()))
        for m in RANGE.finditer(line):
            if EXTERNAL_PREFIX.search(line[: m.start()]):
                continue
            refs.append((int(m.group(2)), line_no, line.strip()))
    return refs


def check_cross_references(text: str) -> list[str]:
    defined = section_numbers(text)
    errors = []
    for sec, line_no, line in internal_references(text):
        if sec not in defined:
            errors.append(f"line {line_no}: reference to missing § {sec}: {line[:90]}")
    return errors


def check_toc(text: str) -> list[str]:
    errors = []
    defined = section_numbers(text)
    ranges = {int(a): (int(lo), int(hi)) for a, lo, hi in ARTICLE_TOC.findall(text)}
    if not ranges:
        return ["table of contents: no article ranges found"]
    for art, (lo, hi) in sorted(ranges.items()):
        expected = {n for n in defined if lo <= n <= hi}
        if lo not in defined or hi not in defined:
            errors.append(f"Article {art}: TOC range §§ {lo}-{hi} endpoints missing")
        # sections in range must be consecutive
        if expected and len(expected) != hi - lo + 1:
            errors.append(f"Article {art}: TOC range §§ {lo}-{hi} has gaps: {sorted(expected)}")
    # Each section heading must sit under the article whose range covers it.
    current_article = None
    for line in text.splitlines():
        am = ARTICLE_HEADING.match(line)
        if am:
            current_article = int(am.group(1))
            continue
        if line.startswith("## APPENDIX"):
            current_article = None
            continue
        sm = SECTION_HEADING.match(line)
        if sm and current_article is not None:
            n = int(sm.group(1))
            lo, hi = ranges.get(current_article, (None, None))
            if lo is None or not lo <= n <= hi:
                errors.append(f"§ {n} appears under Article {current_article} outside its TOC range")
    return errors


def check_authorities(statute: str, toa: str) -> list[str]:
    errors = []
    for key in CITED_AUTHORITIES:
        if key not in statute:
            errors.append(f"authority '{key}' missing from model_statute.md")
        if key not in toa:
            errors.append(f"authority '{key}' missing from table_of_authorities.md")
    return errors


def check_brackets(text: str) -> list[str]:
    depth = 0
    for line_no, line in enumerate(text.splitlines(), 1):
        for ch in line:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth < 0:
                    return [f"line {line_no}: unmatched ']'"]
        if depth != 0:
            return [f"line {line_no}: unbalanced '[' on this line"]
    return []


def run_checks(statute: str, toa: str) -> list[str]:
    return (
        check_cross_references(statute)
        + check_toc(statute)
        + check_authorities(statute, toa)
        + check_brackets(statute)
    )


# ---------------------------------------------------------------- HTML output

INLINE = [
    (re.compile(r"`([^`]+)`"), r"<code>\1</code>"),
    (re.compile(r"\*\*([^*]+)\*\*"), r"<strong>\1</strong>"),
    (re.compile(r"\*([^*]+)\*"), r"<em>\1</em>"),
]

CSS = """
@page { size: letter; margin: 1in; }
body { font-family: 'Times New Roman', Times, serif; font-size: 12pt; line-height: 1.5; max-width: 6.5in; margin: auto; }
h1 { text-align: center; font-size: 16pt; }
h2 { font-size: 13pt; margin-top: 1.6em; page-break-after: avoid; }
h3 { font-size: 12pt; page-break-after: avoid; }
table { border-collapse: collapse; font-size: 10pt; }
td, th { border: 1px solid #999; padding: 3px 5px; vertical-align: top; }
hr { border: 0; border-top: 1px solid #999; }
"""


def inline(s: str) -> str:
    s = html.escape(s, quote=False)
    for pat, rep in INLINE:
        s = pat.sub(rep, s)
    return s


def to_html(md: str, title: str) -> str:
    out, para, list_tag = [], [], None

    def flush():
        nonlocal para
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>")
            para = []

    def close_list():
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = None

    lines = md.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            flush(); close_list()
            header = [c.strip() for c in stripped.strip("|").split("|")]
            out.append("<table><tr>" + "".join(f"<th>{inline(c)}</th>" for c in header) + "</tr>")
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
                i += 1
            out.append("</table>")
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush(); close_list()
            n = len(m.group(1))
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
        elif stripped == "---":
            flush(); close_list()
            out.append("<hr>")
        elif re.match(r"^(\d+\.|-)\s+", stripped):
            flush()
            tag = "ul" if stripped.startswith("-") else "ol"
            if list_tag != tag:
                close_list()
                out.append(f"<{tag}>")
                list_tag = tag
            out.append("<li>" + inline(re.sub(r"^(\d+\.|-)\s+", "", stripped)) + "</li>")
        elif not stripped:
            flush(); close_list()
        else:
            close_list()
            para.append(stripped)
        i += 1
    flush(); close_list()
    body = "\n".join(out)
    return (
        f"<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head>\n<body>\n{body}\n</body></html>\n"
    )


def word_count(md: str) -> int:
    return len(re.findall(r"[A-Za-z0-9§][\w'’.\-§]*", md))


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in {"check", "html"}:
        print(__doc__)
        return 2
    statute = STATUTE.read_text(encoding="utf-8")
    toa = TOA.read_text(encoding="utf-8")
    if argv[1] == "check":
        errors = run_checks(statute, toa)
        words = word_count(statute) + word_count(toa)
        print(f"sections defined: {len(section_numbers(statute))}")
        print(f"internal references checked: {len(internal_references(statute))}")
        print(f"authorities checked: {len(CITED_AUTHORITIES)}")
        print(f"words (statute + table of authorities): {words} (~{words // 500} pages at 500 words/page)")
        for e in errors:
            print("ERROR:", e)
        print("OK" if not errors else f"{len(errors)} error(s)")
        return 0 if not errors else 1
    if len(argv) < 3:
        print("usage: python build_statute.py html OUT.html")
        return 2
    combined = statute + "\n\n---\n\n" + toa
    Path(argv[2]).write_text(to_html(combined, "Model Autonomous Agent Compensation Act"), encoding="utf-8")
    print(f"wrote {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
