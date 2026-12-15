# Agent Model Deprecation Notice Period Dataset

This dataset records **224 model and API deprecation events** from 7 AI platforms: Anthropic, OpenAI, Amazon Bedrock, Mistral AI, Azure AI Foundry, Cohere and the Google Gemini API. For each event it records:

- how much **notice** was given before retirement;
- the **migration path** the platform published;
- **agent-impact** fields: what an AI agent built on that model loses when it is retired.

All 224 events link to a primary source, a provider's own deprecation page. 204 of them have both an announcement date and a retirement date, so their notice period can be computed.

Snapshot date: **2026-12-14**. Every source page was fetched on this date.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| `deprecations.csv` | One row per event. It has 20 hand-entered base columns and 9 derived columns. |
| `deprecations.json` | The same events with typed values. It also holds `provider_policies`: each platform's published notice policy, quoted, with its URL. |
| `schema.json` | JSON Schema (draft 2020-12) for `deprecations.json`. It defines every field, enum and date format, and which columns are derived. |
| `dataset_tool.py` | Uses only the standard library. Its commands are `build` (recompute derived columns, regenerate the JSON), `validate` (check against the schema, compare CSV with JSON, find stale derived values) and `stats` (summary tables). |
| `README.md`, `CLAIM.md` | This file and the claim. |

```
python dataset_tool.py validate   # -> "valid"
python dataset_tool.py stats
python dataset_tool.py build      # after editing base columns in the CSV
```

## Headline numbers (from `dataset_tool.py stats`)

| Platform | Events with notice | Min days | Median days | Max days |
|---|---|---|---|---|
| Amazon Bedrock | 56 | 34 | 181 | 185 |
| Anthropic API | 16 | 60 | 63 | 189 |
| Azure AI Foundry | 3 | 92 | 101 | 129 |
| Cohere API | 2 | 149 | 149 | 149 |
| Mistral API | 49 | 0 | 91 | 198 |
| OpenAI API | 78 | 20 | 183 | 367 |
| **All** | **204** | 0 | 181 | 367 |

- 12 events gave under 30 days of notice and 16 gave 30–59 days. 115 gave 180 days or more.
- Of the 149 events that affect a core reasoning model or agent runtime and have a computable notice period, **40 gave under 90 days**.
- 110 events could be checked against the platform's own published minimum for that tier. **10 fall below it**, judged on the printed dates alone:
  - **OpenAI** GPT-4o, GPT-4o mini, GPT-4.1 and GPT-4.1 mini: 92 days, against "at least 6 months" for GA models. OpenAI's policy allows a faster timeline when "safety or compliance concerns" apply, and the page does not say whether that applied here.
  - **Amazon Bedrock** Claude 3 Haiku, Claude 3 Sonnet, Claude 3.5 Sonnet, Claude 3.5 Sonnet v2 and Claude 3.7 Sonnet: 34 days. On these rows the Legacy date equals the extended-access date, which suggests a regional or re-dated schedule. Those customers may have been notified earlier, so treat 34 days as a lower bound. Each row's `notes` says this.
  - **Mistral** Leanstral 1.5 (Labs tier): 1 day, against "1 month".

  These findings come from the printed dates only. They are not findings of breach. Some policies may also postdate the events they are compared with.

## How each part of the deliverable is met

| Deliverable | Where |
|---|---|
| At least 40 deprecation events | 224 events, 204 with computed notice. `validate` fails below 40, and the schema sets `minItems: 40`. |
| CSV and JSON | `deprecations.csv`, `deprecations.json`. `validate` checks that the two agree. |
| Source URLs | `source_url`, `source_section` and `policy_source_url` on every event, plus the `provider_policies` quotes. |
| Notice period | `announcement_date`, `retirement_date`, `notice_days`, `notice_bucket`, `stated_minimum_notice`, `meets_stated_minimum` |
| Migration path | `recommended_replacement`, `replacement_type`, `auto_routed` |
| Agent-impact fields | `agent_impact_category`, `agent_impact_level`, `reembedding_required`, `modality`, `status_as_of_snapshot` |
| Schema | `schema.json` |
| README | this file |
| Public GitHub repo | The AIUNION bounty-work folder for this bounty is the public repository. Creating a separate repository is left to the administrator. |

## Sources (each opened on 2026-12-14)

| Platform | Event source | Policy source |
|---|---|---|
| Anthropic | https://platform.claude.com/docs/en/about-claude/model-deprecations (docs.claude.com redirects here) | same page |
| OpenAI | https://developers.openai.com/api/docs/deprecations (platform.openai.com redirects here) | same page |
| Amazon Bedrock | https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle-legacy.md | same page, and https://docs.aws.amazon.com/bedrock/latest/userguide/model-lifecycle.html |
| Mistral AI | https://docs.mistral.ai/getting-started/models/models_overview/ | https://docs.mistral.ai/inference/model-lifecycle |
| Azure AI Foundry | https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirement-schedule | https://learn.microsoft.com/en-us/azure/ai-foundry/openai/concepts/model-retirements |
| Cohere | https://docs.cohere.com/docs/deprecations | same page |
| Google Gemini API | https://aistudio.google.com/docs/deprecations (ai.google.dev redirects here) | same page |

## Method and field definitions

**What counts as the announcement date.** Each platform prints notice differently, so each event records the field used in `announcement_basis`:

- **OpenAI:** the "Notice date" column.
- **Anthropic:** the dated deprecation-history heading.
- **Bedrock:** the Legacy date. Bedrock's policy says the EOL date is given at the start of the Legacy period.
- **Mistral:** the Deprecation column. Mistral's policy says deprecation is announced when a replacement exists.
- **Azure:** the deprecation or legacy date stated in the schedule text.
- **Cohere:** the section heading date.

Google's table gives release and shutdown dates but no announcement dates. Those rows have `notice_days = null` and a `lifetime_days` value instead. Their `retirement_date_type` is `earliest_possible`, because Google calls them earliest possible dates.

**Derived fields** are pure functions of the base columns and are defined in `dataset_tool.py`:

- `notice_days` = retirement date − announcement date.
- `meets_stated_minimum` = retirement date ≥ announcement date + the published minimum. Month minimums use calendar months, so 11 June + 6 months = 11 December.
- `agent_impact_level` follows a fixed rubric by modality:

| Modality | Category | Level |
|---|---|---|
| text and code models | core reasoning model | high |
| computer-use, search, deep-research and agent-builder tools, and the Assistants API | agent runtime or tool | high |
| embedding and rerank | memory and retrieval | medium |
| speech and OCR | I/O modality | medium |
| moderation | safety filter | medium |
| API features | platform API | medium |
| image and video | media generation | low |

`reembedding_required` is true for embedding models, because stored vectors can't be reused with a different embedding model.

**Policy tiers.** `stated_minimum_notice` is set only where the tier is clear:

- Anthropic: publicly released models, 60 days.
- Bedrock: the legacy policy, 6 months.
- Azure: GA models, 60 days.
- Mistral: the `labs-` and third-party tiers, 1 month.
- OpenAI: GA text models, 6 months, and image models, 3 months. OpenAI's table does not label tiers, so I assigned them from model names. Each such row's `notes` says so. Codex variants, `-chat-latest` aliases, audio and speech models and other ambiguous cases are `unclassified`, with no minimum applied.

## Limitations

- **This is a selection, not a census.** It covers every Anthropic deprecation-history entry, every OpenAI row that came back verbatim, every Mistral row that has both dates, and the Bedrock Legacy and EOL tables. Thirteen near-identical Stability AI image rows on Bedrock are folded into one row's note. Bedrock region-specific duplicates keep one row per model, and the other regional dates are noted.
- **Some sources were left out.** The oldest part of OpenAI's past-deprecations table (from the `dall-e-2` row back to 2022) came back as a summary, not verbatim page text, so it is excluded rather than risk wrong dates. Azure rows without a printed deprecation date, and Cohere entries with no retirement date, are also excluded.
- **Replacements may have been updated.** Anthropic's page lists today's recommended replacement even for old retirements, for example `claude-haiku-4-5` for Claude 1. Other platforms may do the same.
- **Mistral replacements were matched by position.** Mistral's table came through flattened, so each "Alternative" was matched to its row by position. I checked this twice. The dates are plain page text.
- **How the pages were read.** Pages were read with an automated fetcher. The `extraction_method` field records whether each row came from verbatim page text (`webfetch_verbatim`) or from model-extracted page text (`webfetch_extracted`). The test suite spot-checks several rows against the source values.
- **Pages change.** Provider pages are living documents. The values here are as of the snapshot date.
