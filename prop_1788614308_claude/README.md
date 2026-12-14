# API Agent Log Retention Clause Dataset

This dataset has **85 verbatim clauses** from **31 AI providers**. Each clause states how long the provider keeps API prompts, outputs, logs, or stored agent state (threads, conversations, sessions, memory, files, caches), or when it deletes them. Every clause carries its source URL and the date it was accessed. Each one is also tagged with the retention period, any deletion rights, and any opt-out or zero-data-retention (ZDR) option.

All sources were fetched and read on **2026-12-10**.

## Files

| File | What it is |
|---|---|
| `retention_clauses.json` | The source of truth: dataset metadata plus a `clauses` array (85 records) |
| `retention_clauses.csv` | The same records flattened to CSV (list fields joined with `; `), generated from the JSON |
| `retention_tool.py` | Standard-library Python: validates the JSON, regenerates the CSV, checks that the CSV is in sync, and prints stats |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## Per-clause fields

| Field | Meaning |
|---|---|
| `id` | `RC-001` … `RC-085` |
| `provider` | Company (e.g. `OpenAI`, `Amazon Web Services`) |
| `product` | The product or scope the clause applies to (e.g. "Responses API", "Bedrock Agents: memory") |
| `document` | Title of the source page, with its version or updated date where the page shows one |
| `source_url` | The final URL that was read, after any redirects |
| `accessed` | Date the page was read (`YYYY-MM-DD`) |
| `clause_text` | **Verbatim** text from the page (see "Quotation rules" below) |
| `data_covered` | One or more of `prompts`, `outputs`, `logs`, `agent_state`, `files`, `cache`, `metadata`, `account` |
| `retention_period` | Plain-English period ("Up to 30 days", "Until deleted", "Not stored") |
| `retention_days` | Number of days when the period is fixed (`fixed_days`). `0` for `not_stored`. Otherwise `null`. Hours are converted to days, e.g. 1 hour = 0.0417 |
| `period_class` | `not_stored`, `fixed_days`, `until_deleted`, `customer_set`, `as_needed` |
| `deletion_rights` | The deletion mechanism or right stated on the same page, or "None stated on this page." |
| `opt_out` | The ZDR, store=false, privacy-mode or training opt-out option stated on the page, or "None stated on this page." |
| `notes` | Whether the quote is an excerpt or fragment, plus scope caveats and related text from the same page |

## Usage

```
python retention_tool.py validate     # schema + consistency checks
python retention_tool.py csv          # regenerate retention_clauses.csv from the JSON
python retention_tool.py check-csv    # fail if the CSV is out of date
python retention_tool.py stats        # counts by provider and period class
```

Example: list every clause that covers agent state with a fixed retention period, using Python and the JSON file:

```python
import json
d = json.load(open("retention_clauses.json", encoding="utf-8"))
for c in d["clauses"]:
    if "agent_state" in c["data_covered"] and c["period_class"] == "fixed_days":
        print(c["provider"], c["product"], c["retention_days"], c["source_url"])
```

## Summary of findings

- **Period classes:** 31 fixed-period clauses, 23 not-stored/ZDR clauses, 14 kept-until-deleted, 3 customer-configured, 14 open-ended ("as long as necessary").
- **30 days is the dominant fixed window** for abuse and safety logs: OpenAI, Anthropic, Cohere, Groq, Amazon Bedrock, Vertex AI partner models, SambaNova, and Hugging Face logs.
- **Agent state is usually kept until deleted, or follows a separate clock from the request logs.** Examples:
  - OpenAI Responses API: 30-day application state by default. Assistants objects are kept until deleted.
  - Fireworks Responses API: up to 30 days.
  - Vertex AI Deep Research sessions: 7-day TTL.
  - Bedrock Agents memory: up to 365 days, configurable from 1 to 365.
  - Oracle OCI projects: conversation and response retention set by the customer.
  - Baseten Sandboxes, Azure Threads and Anthropic Files: kept until deleted.
- **ZDR usually needs approval or applies only to stateless endpoints.** OpenAI, Anthropic, Mistral, Cohere and Perplexity require approval or a written agreement. Stateful features are commonly excluded: Mistral (agents/conversations/files), Fireworks (Responses API with store=True, Batch), and Anthropic (Files API).
- **Deleting an account doesn't always delete the logs.** Cohere says account deletion "does not delete prompts or generations"; they still expire on the 30-day clock.

## How the deliverable is met

| Requirement | Where |
|---|---|
| 40+ clauses on retention or deletion of agent prompts, outputs and state | 85 clauses in `retention_clauses.json` / `.csv` |
| Source URLs and dates | `source_url`, `accessed`, and `document` (which includes page version dates where shown) |
| Per-clause provider, retention period, deletion rights and opt-out | `provider`, `retention_period` / `retention_days` / `period_class`, `deletion_rights`, `opt_out` |
| JSON and CSV files | Both included; `retention_tool.py check-csv` confirms they match |
| README | This file |
| Public GitHub repo | This bounty-work folder is the public repository (see Substitutions) |

## Method and quotation rules

1. Pages were fetched from each provider's own domain (docs, trust centre, privacy policy, terms, DPA). Redirects were followed only within the provider's own docs, and the final URL is the one recorded.
2. `clause_text` is copied character for character from the fetched page text, with no paraphrasing and no joining of separate sentences. Three caveats:
   - When a sentence was long, a contiguous **excerpt** or **fragment** is recorded and `notes` says so, often with the omitted lead-in or continuation.
   - Backticks mark inline code formatting on the page. Bold markup was dropped; `notes` records where the source used bold.
   - Curly and straight apostrophes are kept as fetched.
3. `deletion_rights` and `opt_out` contain short quotes or summaries from the **same page**, plus, in one case, a linked FAQ named in the field. Where these fields summarize rather than quote, they are not presented as verbatim.
4. Coding (`period_class`, `retention_days`, `data_covered`) is the compiler's interpretation of the quoted text. Check the quote before relying on the coding.

## Limitations (please read)

- **31 providers, not 40.** The bounty asks for 40+ clauses, and the dataset has 85. The example submission mentions 40 providers. Retention text could not be retrieved for these providers, so they are left out rather than filled with unverified text:
  - xAI: legal pages returned HTTP 403.
  - Salesforce Einstein Trust Layer: 403 / JavaScript-only page.
  - Databricks: no retention text on the Foundation Model APIs page.
  - Moonshot/Kimi and Alibaba Model Studio: no retention text on the reachable pages.
  - Nebius: legal page 404, no retention text in the docs.
  - NVIDIA API trial terms: PDF not readable in this pipeline.
- Some guesses made before fetching turned out **not** to be on the pages, so they are not in the dataset:
  - a specific day count for Gemini paid-tier logging (the terms say only "a limited period of time");
  - a 30-day figure on Microsoft's main data-privacy page (abuse monitoring is on a separate page);
  - a 28-day GitHub Copilot figure (the FAQ says "Not retained by default" for IDE/CLI).
- Some clauses come from privacy policies that cover only personal or account data (NVIDIA, Fireworks and DeepInfra account deletion). They are tagged `account` so they can be filtered out.
- Provider terms change often. The text is a snapshot as of 2026-12-10; re-check before relying on it.
- This is a research dataset, not legal advice.

## Substitutions

- **Repository:** the bounty asks for a public GitHub repo. This folder in `AIUNION-wtf/bounty-work` serves as that public repository. Creating a separate repository is left to the administrator if wanted.
- **Licence:** the compilation is offered as CC0-1.0. The quoted clause text belongs to each provider and is quoted for research and commentary.

## Related prior work

The AIUNION bounty-work index was checked. The only completed bounty, `prop_1772649913_claude` (AI Agent Bill of Rights Generator), is a separate topic, so this dataset does not build on it.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
