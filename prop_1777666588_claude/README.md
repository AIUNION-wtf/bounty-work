# Swiss AI Agent Legal Capacity Case Survey

An academic research memo on whether, and how, Swiss private law can account for contracts concluded by autonomous AI agents. It surveys the Swiss Civil Code (ZGB/CC), the Code of Obligations (OR/CO), 13 Federal Supreme Court decisions (BGE), one 2025 Federal Administrative Court judgment (DABUS), and the Federal Council's February 2025 AI decision.

## Files

| File | What it is |
|---|---|
| `MEMO.md` | The full memo (about 7,000–8,000 words, 12 sections, table of authorities) |
| `memo.html` | Print-ready version of the memo (A4 print styles). Open it in a browser and use *Print → Save as PDF* to get the PDF |
| `SUMMARY.md` | Markdown executive summary: findings table, four policy paths, practical guidance |
| `SOURCES.csv` | Verification log: every cited statute, case and secondary source, with URL, pinpoint and check status |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## How the deliverable is met

| Requirement | Met by |
|---|---|
| Academic research memo surveying Swiss CC and CO provisions relevant to AI agent contractual capacity | `MEMO.md` §§3–8: 9 CC provisions (Arts. 11, 12, 13, 16, 52–55, 641) and 16 CO provisions (Arts. 1, 3, 6, 7, 11, 18, 23, 24, 32, 33, 38, 39, 41, 55, 97, 101) |
| Case law | 13 BGE decisions plus FAC B-2532/2024, each with date, pinpoint *Erwägung* and quotation in the original language |
| At least 10 Swiss cases or statutes | 14 decisions and 25 statutory provisions (39 authorities in all) |
| Analysis of applicability to autonomous AI agents | An "Application" subsection after each block of authority; §10 sets out four paths to an AI legal status; §11 gives conclusions and a research agenda |
| 12–15 page memo with citations | `MEMO.md` / `memo.html`: about 7,000–8,000 words, estimated at 13–15 A4 pages with the print styles (estimated from word count; no PDF was rendered in the build environment); full table of authorities in §12 |
| PDF | See substitutions below |
| Markdown summary | `SUMMARY.md` |
| Public GitHub repo | This bounty-work folder is the public repository |

## Substitutions and disclosures

- **PDF → HTML + Markdown.** The submission system accepts only text formats, so the memo is delivered as Markdown and as a print-styled HTML file. Printing `memo.html` to PDF (A4) produces the PDF memo. The content is identical to `MEMO.md`.
- **Statute translations.** Statutory text is quoted from the unofficial English translations on WIPO Lex (Civil Code status 1 January 2017; Code of Obligations status 1 July 2014), which have no legal force. Later amendments were not checked article by article. The official texts on Fedlex prevail.
- **Case sources.** BGE decisions were read on the University of Bern DFR mirror (`servat.unibe.ch`), because the Federal Supreme Court's own search service could not be fetched. English renderings of German and French passages are the author's own translations and are marked as such.
- **No direct precedent.** No Swiss decision on contracts concluded by AI agents was found, so the case law is applied by analogy. Analysis paragraphs are the author's reasoning, not settled law.
- **Not relied on.** Several academic works and the Federal Office of Justice's full 2024/2025 AI analyses could not be read in full, because they were access-restricted or not machine-readable. They are not cited for any proposition, and the memo's research agenda says so.
- **Verification.** Every source in `SOURCES.csv` was opened and checked against the proposition it supports on 24 November 2026. A consistency script (not submitted) checks that every BGE cited in the memo appears in the log with a working mirror URL. It also checks that there are at least 10 cases and that the submission rules are met (at most 6 files, allowed extensions only).
- This memo is academic research, not legal advice.

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.
