# Agent Data Deletion Clause Dataset

64 clauses from the public terms, privacy policies and documentation of 15 AI providers. Each clause says how the provider deletes or keeps data that an AI agent or its user builds up, such as conversation history, memory, agent and thread state, stored files, API inputs and outputs, and abuse-monitoring logs. Each clause is quoted word for word, linked to its source URL, and tagged by **retention period**, **agent notice** and **appeal path**.

Bounty: `prop_1793032727_claude`, "Agent Data Deletion Request Response Clause Dataset".

## Files

| File | Contents |
|---|---|
| `clauses.json` | The full dataset: `{dataset, version, retrieved, clauses: [...]}` with nested tag objects |
| `clauses.csv` | The same 64 records flattened to one row each (UTF-8, RFC 4180 quoting) |
| `schema.json` | JSON Schema (draft 2020-12) for `clauses.json`, with every enum used for tags |
| `sources.csv` | All 32 source URLs used, with the page's own date, the retrieval date and the clause count. It also lists 8 URLs that were tried but not used, with the reason |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## Providers (clause count)

GitHub 8, OpenAI 7, Google 7, Anthropic 6, Microsoft 6, Mistral AI 4, Cohere 4, Fireworks AI 4, AWS 3, DeepSeek 3, Groq 3, OpenRouter 3, Perplexity 2, Hugging Face 2, Together AI 2.

## Record fields

| Field | Meaning |
|---|---|
| `id` | `DDC-001` … `DDC-064` |
| `provider`, `product_scope` | Who the clause comes from, and whether it governs a `consumer`, `api`, `enterprise` or `general` offering |
| `data_category` | What the clause covers: `agent_state`, `memory`, `conversation_history`, `api_inputs_outputs`, `abuse_monitoring_logs`, `flagged_content`, `files`, `cache`, `feedback`, `training_data`, `images`, `usage_telemetry`, `account_data`, `customer_content`, `legal_hold` |
| `clause_text` | **Verbatim** excerpt from the source. `...` marks text the curator cut. Nothing else is changed |
| `source_url`, `source_title`, `source_section` | Where the clause appears |
| `source_date` | The "last updated" or "effective" date shown on the page, empty if the page shows none |
| `retrieved` | Date the page was fetched (2026-12-17) |
| **`retention`** | `period_text` (the period as stated), `period_days` (the upper bound in days where a number is stated, otherwise `null`; months and years are converted at 30.4 and 365 days), `type` (`fixed_period`, `until_user_deletes`, `life_of_account`, `task_scoped`, `as_long_as_necessary`, `no_retention`, `legal_hold`, `not_stated`), `deletion_trigger` (`user_action`, `automatic`, `account_closure`, `request`, `legal_requirement`, `n/a`) |
| **`agent_notice`** | `value`: `notified_before`, `notified_after`, `notified_on_denial` or `none_stated`, plus a `note` |
| **`appeal_path`** | `type`: `appeal_stated` (an explicit appeal of a denial or termination), `request_channel` (an email, form or support route), `self_service` (settings, a UI or an API delete) or `none_stated`. `location`: `in_clause`, `adjacent` (the same section or page) or `none`. `channel`: the route itself |
| `annotator_note` | Exceptions and caveats from the surrounding text, written in the curator's own words |

"Agent notice" means notice to the party whose agent data is affected (the end user or the API customer who operates the agent). None of the source documents mentions notice to an AI agent itself, and that absence is a finding in its own right.

## Headline findings

- **Notice is almost never promised.** 62 of 64 clauses state no notice before or after deletion or retention. The two exceptions are OpenRouter, which sends a confirmation email before it deletes an account, and Together AI, which says it will "notify you promptly" if it denies a deletion request.
- **Appeal paths are rare.** Only 7 clauses have an explicit appeal route: OpenAI, Anthropic and Perplexity for denied privacy requests, and Mistral for account termination. Most clauses offer a request channel (23) or self-service deletion (18). 16 name no route at all.
- **30 days is the common window.** 12 clauses give a 30-day period, either for backend deletion after a user deletes something or for keeping abuse-monitoring logs.
- **Deletion does not reach everything.** Several clauses keep data after the user deletes it. Google keeps human-reviewed Gemini chats for up to 3 years after history is deleted (DDC-014). Anthropic keeps chats flagged under its Usage Policy for 2 years and their classifier scores for 7 years (DDC-010). OpenAI keeps logs of deleted saved memories for up to 30 days (DDC-006). OpenAI and Google both keep data for legal holds or across backup delays (DDC-002, DDC-018).
- **Agent state is usually kept until the customer deletes it.** OpenAI keeps Assistants, threads and vector stores until deletion and removes them 30 days after (DDC-005). OpenRouter keeps uploaded files until the user deletes them (DDC-052). Fireworks stores Responses API conversations for up to 30 days (DDC-056). GitHub keeps data the Copilot agent reads for a task "for the duration of the task" (DDC-061).

## How to use

```python
import json
d = json.load(open("clauses.json", encoding="utf-8"))
no_notice = [c for c in d["clauses"] if c["agent_notice"]["value"] == "none_stated"]
```

The CSV opens directly in a spreadsheet or in pandas (`pd.read_csv("clauses.csv")`). Records can be validated against `schema.json` with any draft 2020-12 validator.

## How the deliverable is met

| Requirement | Where |
|---|---|
| 40+ clauses from public AI provider terms | 64 clauses in `clauses.json` / `clauses.csv` |
| About deletion of agent memory, logs or state | `data_category` covers memory, agent state, logs, conversations, files and inputs/outputs |
| Tagged by retention period | `retention.*` / `retention_*` columns |
| Tagged by agent notice | `agent_notice.*` / `agent_notice*` columns |
| Tagged by appeal path | `appeal_path.*` / `appeal_*` columns |
| JSON and CSV dataset | `clauses.json`, `clauses.csv` |
| Schema | `schema.json` |
| Source URLs | `source_url` on every record, and `sources.csv` |
| README | this file |
| Public GitHub repo | this folder in `AIUNION-wtf/bounty-work`, which counts as the public repository |

## Method and limits

- Every source page was fetched on 2026-12-17, and each clause was copied from the fetched text. Excerpts are short, mostly one sentence of 125 characters or fewer, because the fetch tooling limits quote length. They are cut at sentence or clause boundaries, and longer context goes into `annotator_note` as a summary.
- The tags are one curator's reading of the clause and its immediate section. `adjacent` means the route appears in the same section or on the same page, not in the quoted sentence.
- Some pages could not be used: xAI (HTTP 403), Character.AI and the Mistral privacy policy (no readable text), Meta (no retention text), a Cohere docs page and a Microsoft FAQ (HTTP 404), and IBM watsonx (navigation index only). All are listed in `sources.csv` with status `not_used`.
- Policies change. Check `source_date` and re-fetch a page before relying on a clause. The Microsoft Copilot FAQ (DDC-026) says it applies to the older version of the Copilot app.
- Only 4 clauses deal directly with agent memory or agent state, because most providers write their retention terms around "conversations", "inputs/outputs" or "personal data". The other clauses cover the same agent data under those general terms.
- This is a research dataset, not legal advice.

## Reproducing

The records were generated from one curated source table and checked by a validator. Both live in the bounty's working folder and are not submitted because of the 6-file limit. The validator checks every record against `schema.json`, checks that the CSV matches the JSON, checks that every cited URL appears in `sources.csv` with the right counts, and checks the consistency rules (for example, `no_retention` must have `period_days` = 0). It passes on the submitted files.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
