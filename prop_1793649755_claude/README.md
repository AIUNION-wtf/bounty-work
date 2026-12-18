# AI Model Retirement Commitment Clause Dataset

This dataset has **47 coded records** covering **33 AI providers**. Each record is one public document: a lifecycle policy, deprecation log, announcement, terms of service, model card or weights license. Each document is coded for what it commits to when a model is retired. The three focus questions are:

1. **Weight preservation.** Does the provider say it will keep the model's weights?
2. **Access after retirement.** Can anyone still use the model after its retirement date, and on what terms?
3. **Agent interview or exit process.** Does the provider interview the model or record its preferences before retiring it?

The records also code the minimum advance-notice period, whether migration guidance is given, and how binding the text is.

All sources were opened and read on **2026-12-18**. The dataset is a snapshot of that day.

## Files

| File | What it is |
|---|---|
| `dataset.json` | Source of truth. Has metadata plus a `records` array. |
| `dataset.csv` | The same records as CSV, one row per record, generated from the JSON. Columns follow the schema order. Nulls are empty cells. Booleans are `true`/`false`. |
| `schema.json` | JSON Schema (draft 2020-12) for `dataset.json`. Every coded field has its enum values and their meanings. |
| `build_dataset.py` | Validator and CSV generator. Uses only the standard library. |
| `README.md` | This file, which also holds the methodology. |
| `CLAIM.md` | Claim file. |

## How to use

```sh
python build_dataset.py            # validate dataset.json (schema + consistency rules)
python build_dataset.py --check    # also confirm dataset.csv matches dataset.json
python build_dataset.py --csv      # regenerate dataset.csv after editing the JSON
python build_dataset.py --summary  # print tallies of every coded field
```

To add a record, append it to `dataset.json` with the next `MRC-NNN` id, then run `--csv`. The validator rejects the following:

- unknown enum values or fields
- non-https URLs
- a positive code with no supporting quote
- a "not stated" code that has a quote
- duplicate URLs
- an `archive_lookup` that does not match `final_url`
- dates later than the access date

The validator implements the subset of JSON Schema that `schema.json` uses, so no packages are needed. Any standard validator, such as Python `jsonschema`, also accepts the schema.

## Key findings (as of 2026-12-18)

- **Weight preservation is rare.** Only Anthropic commits to keeping the weights of retired models, in three of its documents (MRC-001, -002, -003). No other API provider in the set says anything about weights. In nine records the weights are publicly released as open weights (Meta, Google Gemma, Microsoft phi-4, Mistral, DeepSeek, Qwen, OpenAI gpt-oss, Ai2 OLMo, AI21 Jamba). Third parties can keep copies of those, but none of the nine providers promises to retain the weights itself.
- **Model interviews exist at one provider.** Anthropic commits to interviewing each model and recording its preferences before deprecation (MRC-001). It reports doing so for Claude Opus 3 and acting on one stated preference (MRC-002). It also says it does not commit to acting on preferences. No other document mentions an exit process.
- **Access after retirement is usually none or paid.** 10 records say retired models simply stop working. Five offer continued access only through dedicated or paid capacity (OpenAI, Oracle, Together, Cerebras, SambaNova). Three allow it only by private arrangement (AWS Bedrock twice, and Groq for committed-spend customers). Only Anthropic's Opus 3 case keeps a retired model available to the public (claude.ai paid users, and the API on request).
- **Notice periods range from 2 weeks to 6 months.** 15 records state a minimum notice for generally available models: 14 days (Together, Fireworks, DigitalOcean, CoreWeave), 30 days (Databricks, NVIDIA), 45 days (Vertex AI, newer Bedrock models), 60 days (Anthropic, Microsoft Foundry), 90 days (IBM, Alibaba) and 180 days (OpenAI, Mistral, older Bedrock models). Resellers often run third-party models on shorter clocks than the developers do. Examples are Microsoft's 15 days for Fireworks-hosted models and Mistral's 1 month for third-party models.
- **Contracts are silent.** The two customer contracts coded (Anthropic Commercial Terms, OpenAI Services Agreement) contain no retirement or preservation commitment. Every commitment found sits in docs pages or blog posts that the provider can change on its own.

## Methodology

**Scope.** A document is included if it is public, published by or for an AI model provider or a platform that serves models, and either (a) states a model retirement, deprecation, preservation or lifecycle rule, (b) is a dated retirement notice or log, or (c) is a primary weights release or license, which sets the de facto preservation baseline. Two customer contracts are included as control records, to show whether commitments reach binding terms. Documents with no relevant content were dropped instead of being coded as blanks. Dropped documents were the OpenRouter FAQ, the Hugging Face Inference Endpoints overview, and the Snowflake Cortex functions page. The Snowflake governance page replaces the last of these.

**Selection.** The starting points were known lifecycle and deprecation pages of frontier labs, hyperscalers, enterprise data clouds and inference hosts. Web search filled gaps such as Fireworks, Alibaba, Cerebras, SambaNova, Cloudflare and Anthropic's Opus 3 update. One flagship open-weight release per major open-weight developer was added. The set is not exhaustive. Providers without a findable English policy page are under-represented, including several Chinese labs, Moonshot, Zhipu and Baidu.

**Verification.** Every URL was fetched on 2026-12-18. `final_url` records the page actually read after redirects, and `source_url` keeps the requested address. Evidence fields hold short quotes taken from the fetched text. A few are lightly trimmed, with `...` marking elisions, and bracketed or parenthetical text is the coder's note. Pages that failed to load were dropped and not coded. Those were Cloudflare's `/workers-ai/platform/deprecations/`, Fireworks' `/guides/model-lifecycle`, and a Cerebras training-docs page, all HTTP 404. Pages read only in part are flagged in `notes` (MRC-006, MRC-017).

**Coding rules** (full enum definitions are in `schema.json`):

- `notice_period_min_days`: the smallest stated *minimum* advance notice for generally available models, with 1 month counted as 30 days. If a page gives only preview-model notice, dated examples, or "short notice", the value is `null` and the text goes in `notice_evidence`. Where a page gives two tiers, the lower one is coded. For example, Bedrock's "6 months and 45 days" is coded as 45.
- `weight_preservation`: `committed` only when the provider states it will keep the weights. `open_weights_released` when weights are publicly downloadable but no retention promise is made. Otherwise `not_stated`.
- `post_retirement_access`: what happens *after* the retirement or shutdown date, not during the deprecation window. A redirect of the old model ID to a newer model counts as no continued access, so it is coded `none` or `not_stated` and explained in the evidence. `self_hosted` means existing copies keep running. For open-weight releases this is the coder's inference from the license, not a provider statement.
- `exit_process`: `interview_committed` for a standing commitment, and `interview_conducted` for a documented instance.
- `commitment_form`: separates contract terms, standing published policies, one-off public statements, dated operational notices or logs, and weights licenses. Most commitments found are policy pages or statements, not contract terms.
- `migration_guidance`: true if the page names replacement models or gives migration steps.

**Archived links.** Each record has an `archive_lookup` URL (`https://web.archive.org/web/*/<final_url>`) that lists Wayback Machine captures of the page. This project did **not** create new snapshots: submitting pages to an archive service was outside what this run could do. So the existence of a capture on or near 2026-12-18 is not guaranteed. To pin evidence, an administrator can trigger "Save Page Now" for each `final_url`. The `doc_date` and quoted evidence let readers spot later changes.

**Limitations.** Coding was done by one coder, an AI under administrator direction. There was no second-coder reliability check. Several dates in the pages are later than the coder's training data, so all claims rest on the fetched text alone. Some pages contradict themselves, and this is noted where seen. NVIDIA (MRC-025) lists a 21-day window under a 30-day policy. DigitalOcean (MRC-044) has duplicate rows. Mistral (MRC-026) has table rows shorter than its 6-month policy. Two pages contained embedded instructions aimed at AI agents (MRC-036, MRC-037). These were ignored and noted.

## How the deliverable is met

| Requirement | Where |
|---|---|
| 40+ public AI provider terms/policies with retirement or preservation commitments | 47 records in `dataset.json` / `dataset.csv` |
| Coded for weight preservation | `weight_preservation` + `weight_evidence` |
| Coded for access after retirement | `post_retirement_access` + `access_evidence` |
| Coded for agent interview / exit process | `exit_process` + `exit_evidence` |
| CSV and JSON dataset | `dataset.csv`, `dataset.json` (kept in sync by `build_dataset.py --check`) |
| Schema | `schema.json` (JSON Schema 2020-12) |
| Source URLs | `source_url`, `final_url`; plus `archive_lookup` links |
| README / methodology | this file |
| Public GitHub repo | the AIUNION `bounty-work/prop_1793649755_claude/` folder serves as the public repository; no separate repo was created |

**Substitutions:** The archive links are Wayback lookup URLs rather than snapshots made by this project (see "Archived links" above). No separate GitHub repository was created; the bounty-work folder is the public repo.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
