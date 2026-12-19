#!/usr/bin/env python3
"""Convert paper.md (a small, fixed Markdown subset) into a standalone LaTeX article.

Supported Markdown: YAML-style front matter (title/author/date), # / ## / ###
headings, paragraphs, "- " bullet lists, "1. " numbered lists, pipe tables,
**bold**, *italic*, `code`, bare http(s) URLs, and bracketed reference markers
such as [3] (kept verbatim; they point to the References section).

Usage:
    python md_to_tex.py paper.md paper.tex
    pdflatex paper.tex && pdflatex paper.tex      # produces paper.pdf

Standard library only. Pure function `convert(md_text) -> str` for testing.
"""
from __future__ import annotations

import re
import sys

_SPECIALS = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_URL_RE = re.compile(r"https?://[^\s)\]>]+")


def escape(text: str) -> str:
    """Escape LaTeX special characters and map typographic Unicode."""
    out = "".join(_SPECIALS.get(ch, ch) for ch in text)
    out = out.replace("§", r"\S{}").replace("—", "---").replace("–", "--")
    out = out.replace("…", r"\ldots{}")
    # Straight double quotes -> TeX quotes (opening after start/space/bracket).
    out = re.sub(r'(^|[\s(\[])"', r"\1``", out)
    out = out.replace('"', "''")
    return out


def inline(text: str) -> str:
    """Convert inline Markdown (code, URLs, bold, italic) to LaTeX."""
    tokens: list[str] = []

    def stash(latex: str) -> str:
        tokens.append(latex)
        return f"\x00{len(tokens) - 1}\x00"

    text = re.sub(r"`([^`]+)`", lambda m: stash(r"\texttt{" + escape(m.group(1)) + "}"), text)
    text = _URL_RE.sub(lambda m: stash(r"\url{" + m.group(0).replace("%", r"\%").replace("#", r"\#") + "}"), text)
    text = escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\\emph{\1}", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: tokens[int(m.group(1))], text)


def parse_front_matter(lines: list[str]) -> tuple[dict, list[str]]:
    meta: dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                for raw in lines[1:i]:
                    if ":" in raw:
                        key, val = raw.split(":", 1)
                        meta[key.strip()] = val.strip().strip('"')
                return meta, lines[i + 1:]
    return meta, lines


def _table(rows: list[str]) -> str:
    cells = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    header, body = cells[0], [r for r in cells[2:]]
    n = len(header)
    width = round(0.98 / n, 3)
    spec = "".join(f"p{{{width}\\linewidth}}" for _ in range(n))
    out = [r"\begin{small}", r"\begin{longtable}{" + spec + "}", r"\toprule"]
    out.append(" & ".join(r"\textbf{" + inline(c) + "}" for c in header) + r" \\")
    out.append(r"\midrule")
    out.append(r"\endhead")
    for r in body:
        r = (r + [""] * n)[:n]
        out.append(" & ".join(inline(c) for c in r) + r" \\")
    out += [r"\bottomrule", r"\end{longtable}", r"\end{small}"]
    return "\n".join(out)


def convert(md_text: str) -> str:
    meta, lines = parse_front_matter(md_text.splitlines())
    body: list[str] = []
    para: list[str] = []
    list_env: str | None = None
    table: list[str] = []
    seen_h1 = False

    def flush_para() -> None:
        if para:
            body.append(inline(" ".join(s.strip() for s in para)))
            body.append("")
            para.clear()

    def close_list() -> None:
        nonlocal list_env
        if list_env:
            body.append(rf"\end{{{list_env}}}")
            body.append("")
            list_env = None

    def flush_table() -> None:
        if table:
            body.append(_table(table))
            body.append("")
            table.clear()

    for line in lines:
        s = line.rstrip()
        if s.startswith("|"):
            flush_para(); close_list()
            table.append(s)
            continue
        flush_table()
        if not s.strip():
            flush_para(); close_list()
            continue
        m_bullet = re.match(r"^\s*-\s+(.*)", s)
        m_num = re.match(r"^\s*\d+\.\s+(.*)", s)
        if s.startswith("#"):
            flush_para(); close_list()
            level = len(s) - len(s.lstrip("#"))
            text = s[level:].strip()
            if level == 1:
                if not seen_h1 and "title" in meta:
                    seen_h1 = True  # title comes from front matter
                    continue
                body.append(r"\section*{" + inline(text) + "}")
            elif level == 2:
                if text.lower() == "abstract":
                    body.append(r"\section*{Abstract}")
                else:
                    body.append(r"\section*{" + inline(text) + "}")
                    body.append(r"\addcontentsline{toc}{section}{" + inline(text) + "}")
            else:
                body.append(r"\subsection*{" + inline(text) + "}")
            body.append("")
        elif m_bullet or m_num:
            flush_para()
            env = "itemize" if m_bullet else "enumerate"
            if list_env != env:
                close_list()
                body.append(rf"\begin{{{env}}}")
                list_env = env
            body.append(r"\item " + inline((m_bullet or m_num).group(1)))
        elif list_env and line.startswith("  "):
            body[-1] += " " + inline(s.strip())
        else:
            close_list()
            para.append(s)
    flush_para(); close_list(); flush_table()

    preamble = [
        r"\documentclass[11pt]{article}",
        r"\usepackage[utf8]{inputenc}",
        r"\usepackage[T1]{fontenc}",
        r"\usepackage{lmodern}",
        r"\usepackage[margin=1in]{geometry}",
        r"\usepackage{longtable}",
        r"\usepackage{booktabs}",
        r"\usepackage{xurl}",
        r"\usepackage[hidelinks]{hyperref}",
        r"\setlength{\parskip}{0.5em}",
        r"\setlength{\parindent}{0pt}",
        r"\title{" + inline(meta.get("title", "Untitled")) + "}",
        r"\author{" + inline(meta.get("author", "")) + "}",
        r"\date{" + inline(meta.get("date", "")) + "}",
        r"\begin{document}",
        r"\maketitle",
        "",
    ]
    return "\n".join(preamble + body + [r"\end{document}", ""])


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    with open(argv[1], encoding="utf-8") as fh:
        tex = convert(fh.read())
    with open(argv[2], "w", encoding="utf-8", newline="\n") as fh:
        fh.write(tex)
    print(f"wrote {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
