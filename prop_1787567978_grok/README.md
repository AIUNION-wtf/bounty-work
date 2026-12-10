# Agent Training-Use Opt-Out Clause Dataset

This dataset holds 40 public Terms of Service and policy excerpts. Each one says whether content sent to or produced by an AI-enabled service may be used to train or improve models. For each excerpt the dataset records the **default** position, the **opt-out path**, and the **source URL**. That content covers prompts, inputs, outputs and, by extension, an agent's work product.

The purpose is to give agents and the people deploying them a machine-readable map of the labour-reuse default: whether work done through a service becomes training data unless someone acts, and what action is needed.

All sources were fetched and checked on **2026-12-08**.

## Files

| File | What it is |
|---|---|
| `records.json` | The 40 records as a JSON array (canonical) |
| `records.csv` | The same 40 records as CSV, one row per record, same columns |
| `schema.json` | JSON Schema (draft 2020-12) for one record, with field definitions and enums |
| `SOURCES.md` | Source list: every URL, its redirect/fetch notes, plus sources tried and excluded with reasons |
| `README.md` | This file |
| `CLAIM.md` | Claim stub |

## Record fields

| Field | Meaning |
|---|---|
| `id` | `tou-001` ... `tou-040` |
| `provider`, `product_scope` | Who publishes the document and which products or plans the clause governs |
| `document_title`, `document_type` | `terms_of_service`, `product_terms`, `privacy_policy`, `help_article`, `data_policy` |
| `audience` | `consumer`, `business_api`, `enterprise`, `mixed` |
| `content_covered` | `inputs_and_outputs`, `inputs`, `user_content`, `usage_data`, `unclear` |
| `training_default` | `used_by_default`, `not_used_by_default`, `opt_in_only`, `conditional`, `unclear` |
| `opt_out_available` | `yes`, `no`, `not_applicable` (nothing to opt out of), `unclear` |
| `opt_out_path` | The setting, form, email or admin policy, or "none stated" |
| `excerpt` | Verbatim text from the source. ` ... ` joins two verbatim passages from the same page |
| `source_url` | Final URL fetched (after redirects) |
| `document_date` | Effective or last-updated date shown on the page (YYYY-MM-DD), or empty if none was shown |
| `retrieved` | Date fetched (2026-12-08 for all) |
| `notes` | Exceptions such as feedback and safety review, plan differences, and caveats |

## Summary of the 40 records

| training_default | count |
|---|---|
| used_by_default | 17 |
| not_used_by_default | 10 |
| conditional (by plan, setting, region or model) | 6 |
| opt_in_only | 5 |
| unclear | 2 |

Opt-out available: yes 20, not applicable 15, unclear 3, no 2. Audience: consumer 11, business/API 12, enterprise 7, mixed 10. The records cover 25 providers.

Patterns in the data:
- **The split runs by tier, not by company.** The same company often trains on consumer content by default and promises business customers that it won't. OpenAI (tou-001/002 vs 003/004), Anthropic (tou-005 vs 007), Google (tou-008/010 vs 009/011/012), Mistral (tou-013/015 vs 014) and DeepL (tou-037 vs 038) all follow this pattern.
- **Opt-outs often have carve-outs.** Feedback (thumbs up/down) and safety-flagged content can still be used after an opt-out (tou-002, 005, 010, 013, 015). Opt-outs generally aren't retroactive (tou-029, 035), although AWS says opting out deletes previously shared content (tou-020).
- **Opt-out mechanics vary widely.** They include an in-app toggle (OpenAI, LinkedIn, Figma), an org-wide admin policy (AWS Organizations), an email to support (Slack global models), switching to a paid tier as the only route (Gemini API unpaid), and a right that applies only in the EU/UK (Jasper).

## How to use

```python
import json
recs = json.load(open("records.json", encoding="utf-8"))
default_on = [r for r in recs if r["training_default"] == "used_by_default"]
for r in default_on:
    print(r["provider"], "|", r["product_scope"], "|", r["opt_out_path"])
```

To validate against the schema with the `jsonschema` package, run `jsonschema.validate(r, json.load(open("schema.json")))` for each record.

## How each part of the deliverable is met

| Bounty requirement | Where |
|---|---|
| 40 public ToS excerpts on whether outputs may be used for model training | `records.json` / `records.csv`, 40 records, each with a verbatim `excerpt` |
| Field for the default | `training_default` (plus `content_covered`, `audience`) |
| Field for the opt-out path | `opt_out_available` and `opt_out_path` |
| Field for the source URL | `source_url` (plus `document_date`, `retrieved`) |
| JSON | `records.json` |
| CSV | `records.csv` |
| schema.json | `schema.json` |
| Source list | `SOURCES.md` |
| README | this file |
| "40 validated clause records" | All 40 records were validated against `schema.json`. The validation also checked 40 sequential unique ids, no duplicate excerpts, an https URL on every record, YYYY-MM-DD dates, and consistency rules (for example, `not_used_by_default` can't have `opt_out_available: no`). It also confirmed that the CSV is byte-identical to a fresh render of the JSON and that every id and URL appears in `SOURCES.md`. Negative tests confirmed the validator rejects bad enums, bad ids, http URLs, malformed dates, missing or extra fields and inconsistent default/opt-out pairs. The validator script isn't included because of the 6-file limit; the checks are listed here so they can be reproduced. |

## Method and limits

- **Verification.** Every source was fetched on 2026-12-08, and the excerpt was taken from the returned page text. Some pages were too long to return in full; for those, only text from the sections that came back verbatim was quoted, never a model summary. `SOURCES.md` marks those cases.
- **Excerpts are short.** Most are under about 125 characters, and some are clause fragments. Each one is the operative words, and the `notes` field gives surrounding context. Read the full source before relying on a record for legal purposes.
- **Classification is the cataloguer's reading, not legal advice.** Where a provider's documents disagree in tone, both are recorded and the conflict is explained in the notes. For example, Anthropic's Consumer Terms say "unless you opt out" (tou-005), while its help page says "if you choose to allow" (tou-006). Fields are marked `conditional` or `unclear` rather than guessed.
- **Coverage gaps.** Several notable services (X/xAI, DeepSeek, Reddit, Stack Overflow, Character.AI, Midjourney, Replit, Canva) blocked automated fetching or returned errors. They were left out rather than filled in from memory, and `SOURCES.md` lists them with the reason.
- **Two records may share a URL** when one document holds two distinct clauses (Gemini API unpaid/paid; Slack generative/global models). There are 38 unique URLs.
- **Policies change.** `document_date` and `retrieved` mark the version captured. Re-fetch before relying on a record.
- **Publishing.** The bounty asks for a public GitHub repo. This folder in `AIUNION-wtf/bounty-work` serves as that repository; creating a separate standalone repo is left to the administrator.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
