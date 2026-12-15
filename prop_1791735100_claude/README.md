# Agent Rights Clause Dataset: Open-Weight AI Licenses

This dataset annotates **42 publicly available open-weight model licenses and acceptable-use policies (AUPs)**. It records clauses that limit what a deployed AI system may do on its own: make automated decisions, operate real-world systems, improve itself or other models, or keep running once the licensor objects. Each annotated clause has an exact quote, a section reference, and the URL it was read from.

It answers the bounty's question: *where do contractual limits on AI agents come from?*

| File | What it is |
|---|---|
| `licenses.json` | Main dataset. One record per document, with nested clause annotations |
| `clauses.csv` | The same clauses flattened to one row per clause (225 rows), for spreadsheets and pandas |
| `schema.json` | JSON Schema (draft 2020-12) for `licenses.json`, plus the CSV column list |
| `validate.py` | Validator (standard library only). Checks the JSON against the schema, checks internal consistency, and checks that the CSV matches the JSON exactly |
| `CLAIM.md` | Claim record |

## Usage

```
python validate.py            # -> OK: 42 documents, 225 clauses, 0 errors
```

```python
import json, pandas as pd
data = json.load(open("licenses.json", encoding="utf-8"))
df = pd.read_csv("clauses.csv")
df[df.category == "AUTOMATED_DECISION"][["license_id", "document_name", "quote", "url"]]
```

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Annotate 40 open-weight licenses / AUPs | 42 documents (`L01`–`L42`) in `licenses.json` |
| Clauses limiting agent autonomy, self-modification, independent operation | Categories `AUTOMATED_DECISION`, `AGENT_AUTONOMY`, `CRITICAL_OPS`, `SELF_IMPROVE`, `REMOTE_CONTROL` (rated `direct`), plus context categories (rated `indirect`) |
| Exact quotes and URLs | `quote`, `section` and `url` fields on every clause / document |
| JSON and CSV dataset | `licenses.json`, `clauses.csv` |
| Schema | `schema.json`, enforced by `validate.py` |
| README documenting the annotation method | This file, "Annotation method" below |
| Public GitHub repo | This bounty-work folder is the public repository (see "Publishing") |

## Coverage

There are 42 documents from more than 20 licensors. Meta Llama 2, 3, 3.1, 3.2, 3.3 and 4 each have a license and an AUP. The rest are: Google Gemma Terms and Prohibited Use Policy; BigScience RAIL v1.0 (BLOOM); CreativeML Open RAIL-M; CreativeML Open RAIL++-M; BigCode Open RAIL-M v1; TII Falcon 180B and Falcon 2 11B licenses; Qwen License and Qwen Research License; DeepSeek License; DeepSeek-R1 (MIT); Stability AI Community License and AUP; NVIDIA Open Model License; Mistral Research License and Non-Production License; Databricks Open Model License and AUP; Cohere Labs AUP; xAI Community License (Grok 2); gpt-oss usage policy; Tencent Hunyuan Community License; GLM-4 license; Apache 2.0 (Mistral 7B, OLMo 2, gpt-oss); Yi (now Apache 2.0); MIT (Phi-3); Kimi K2 Modified MIT; AI21 Jamba Open Model License; Apple ML Research Model License (FastVLM).

The permissive licenses (Apache, MIT) are included on purpose as **baselines**. They show what a release looks like with no autonomy-limiting terms.

## Annotation method

1. **Selection.** I chose widely used open-weight model families with publicly readable license text, covering bespoke "community" licenses, the RAIL/OpenRAIL family, research-only licenses and permissive baselines. Each license and its separate AUP count as two documents, because they are separate, separately versioned instruments.
2. **Retrieval.** Every document was opened with a web fetch on **2026-12-15**, at the URL recorded in `url`. Where possible I used the canonical raw file (GitHub or Hugging Face `raw/`) rather than a rendered page. Redirects are recorded in `note` (Gemma's `ai.google.dev` URLs now 301-redirect to `gemma.ai`).
3. **Reading and coding.** Each document was read against eight categories:

   | Code | Relevance | Captures |
   |---|---|---|
   | `AUTOMATED_DECISION` | direct | Limits on automated/autonomous decision-making; human-oversight duties |
   | `AGENT_AUTONOMY` | direct | Text naming agents, bots, autonomous systems or independent operation |
   | `CRITICAL_OPS` | direct | Bans on operating critical infrastructure, transport, heavy machinery, weapons, military use |
   | `SELF_IMPROVE` | direct | Limits/conditions on using the model or its outputs to train or improve models (incl. distillation) |
   | `REMOTE_CONTROL` | direct | Licensor rights to restrict "remotely or otherwise", revoke, terminate, push updates or change terms unilaterally |
   | `MODIFICATION` | indirect | Conditions on derivatives: naming, notices, flow-down of use restrictions |
   | `DISCLOSURE` | indirect | Duty to disclose machine generation; bans on impersonation or presenting output as human |
   | `SCALE_LIMIT` | indirect | MAU/revenue/non-commercial/territorial limits that need separate permission |

   Each clause also gets an `effect`: `prohibition`, `condition`, `licensor_right`, `threshold`, `definition` (a definition that widens the license's reach, e.g. distilled models counting as derivatives) or `permission` (baseline grants).
4. **Quoting.** `quote` is a verbatim fragment copied from the fetched text. `...` marks a trim, and `quote_trimmed` flags it. Quotes were kept short (mostly under 125 characters), so long clauses appear as their operative fragment. **Follow the URL for full context before relying on a clause.** `note` holds my interpretation and is never source text.
5. **Section ids** follow the source numbering. Where a source uses unnumbered bullets, the label describes the position (e.g. "bullet 2, sub-bullet 4"). Llama AUP numbering differs between the GitHub file and copies embedded in the licenses.
6. **Absence is data.** `categories_absent` lists categories with no matching clause in that document. Absence means "not found in the document at that URL on the retrieval date". It does not mean "not restricted anywhere": a license can incorporate an AUP by reference.
7. **Consistency.** `build`-time fields (`categories_present`, `categories_absent`, `direct_autonomy_clause_count`, `autonomy_relevance`, `quote_trimmed`) are derived from the clauses. `validate.py` re-derives and checks them.

## Findings

Number of documents (out of 42) with at least one clause in each category:

| Category | Documents |
|---|---|
| REMOTE_CONTROL | 33 |
| MODIFICATION | 31 |
| SELF_IMPROVE | 26 |
| SCALE_LIMIT | 21 |
| DISCLOSURE | 13 |
| AUTOMATED_DECISION | 10 |
| CRITICAL_OPS | 10 |
| AGENT_AUTONOMY | 1 |

- **No license addresses "AI agents" by name.** The only explicit reference to autonomous software is BigScience RAIL v1.0, Attachment A item 5 ("chatbots or other kinds of automated bots"). Limits on agents arrive indirectly, through rules on automated decisions, operating infrastructure, and licensor control.
- **The RAIL lineage is the main source of automated-decision limits.** The clause "fully automated decision making that adversely impacts an individual's legal rights" appears in BLOOM RAIL, CreativeML OpenRAIL-M and RAIL++-M, BigCode OpenRAIL-M, DeepSeek and the Databricks AUP. Gemma ("Making automated decisions in domains that affect material or individual rights") and Tencent Hunyuan ("high-stakes automated decisions") use their own wording.
- **xAI's Grok 2 license is the only document in the set that affirmatively requires human oversight** (§5).
- **Meta's AUPs control independent operation through use bans,** e.g. "Operation of critical infrastructure, transportation technologies, or heavy machinery". They contain no automated-decision clause.
- **Self-improvement limits moved from bans to branding.** Llama 2 and 3 banned using outputs "to improve any other" LLM. From Llama 3.1 on, this became a naming condition ("include “Llama” at the beginning of any such AI model name"). Databricks, Falcon, Stability, Tencent and xAI keep outright bans. Qwen, NVIDIA, Jamba and GLM-4 use naming/attribution conditions.
- **Remote-control rights:** "reserves the right to restrict (remotely or otherwise)" appears in Gemma, the RAIL licenses, DeepSeek and Databricks. NVIDIA's license terminates automatically if a user circumvents a "safety guardrail". BLOOM RAIL, CreativeML OpenRAIL-M and Databricks impose a duty to use the latest version.

## Limitations and disclosures

- **Not annotated because the source would not load** (rather than substituting unverified text): the AI2 ImpACT licenses (all tried `allenai.org` URLs returned 404), the separate Falcon-180B AUP (HTTP 401), the MiniMax-Text-01 license (404), and the Jamba AUP and Baichuan 2 community license (not retrieved). Falcon's and Jamba's license records note that their AUPs are incorporated by reference.
- Quotes come from a web-fetch tool's text conversion. Typographic details (curly versus straight quotes, markdown escapes, line breaks) may differ slightly from the raw bytes. The wording was copied exactly.
- Licenses change. The Gemma Terms show "Last modified: April 1, 2026". Yi's repository now ships Apache 2.0 where it once had a custom license. Always check `retrieved` and re-fetch.
- Categorization is one annotator's judgment, and this is not legal advice.
- No prior AIUNION bounty-work entry covers license annotation. The closest is `prop_1772649913_claude` (AI Agent Bill of Rights Generator), a different, generative tool, so nothing was reused.

## Publishing

The bounty asks for a public GitHub repo. This folder is published by the AIUNION claim process to `github.com/AIUNION-wtf/bounty-work/prop_1791735100_claude/`, and that is the public repository for this deliverable. Creating a separate standalone repository is left to the administrator.

Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.
