# Agent Workplace Monitoring Disclosure Clause Dataset

This dataset collects **77 short verbatim clauses** from public terms of 13 AI platforms, drawn from **31 source documents**. The platforms are Anthropic, OpenAI, Google, Microsoft, GitHub, Amazon Web Services, Mistral AI, Cohere, Hugging Face, Perplexity, DeepSeek, Together AI and OpenRouter. Every clause concerns **monitoring, logging, human review, inspection, third-party disclosure or enforcement** of user, API or agent activity. Each one is annotated for **disclosure and notice duties**: how specifically the monitoring is disclosed, whether the monitored party is told when it happens, whether the customer must notify its own end users, and whether there is an opt-out.

The aim is to show which monitoring practices go undisclosed to the people and agents being monitored. That gives a baseline for demanding transparency.

## Files

| File | Contents |
|---|---|
| `clauses.json` | The dataset: metadata plus a `clauses` array (77 records). The canonical version. |
| `clauses.csv` | The same 77 records flattened. List fields are joined with `;`, booleans are `true`/`false`, and null is an empty cell. |
| `schema.json` | JSON Schema (draft 2020-12) for `clauses.json`, with every enum and tag definition. |
| `sources.csv` | The 31 source URLs, with provider, document title, effective date shown on the page, retrieval date, and the clause IDs taken from each. |
| `README.md` | This file. |
| `CLAIM.md` | Claim record. |

## Record fields (summary; see `schema.json` for full definitions)

- **Provenance:** `id`, `provider`, `document`, `document_type`, `source_url`, `section`, `effective_date` (as shown on the page, ISO format, or null), `clause_text` (verbatim), `excerpt_note` (states any truncation or omission).
- **What is monitored:** `monitoring_types` (automated_abuse_detection, human_review, logging_retention, training_or_improvement_use, usage_telemetry, investigation_inspection, third_party_disclosure, enforcement_action), `data_scope`, `who_monitors`, `human_review`, `retention_stated`.
- **Disclosure and notice tags:**
  - `disclosure_specificity`: `specific` means the clause says what is monitored, why, and for how long or by whom. `general` means it says monitoring happens without those details. `reserved_right` means it only reserves a right ("may", "reserve the right").
  - `notice_to_monitored_party`: one of `advance_notice`, `best_efforts_notice`, `notice_unless_prohibited`, `no_notice_stated`, `explicitly_no_notice`, or `not_applicable`. The last is used when the clause limits monitoring rather than describing an act that could be notified.
  - `customer_must_notify_end_users`: true when the clause makes the customer or developer responsible for notice to, or consent from, its own end users.
  - `opt_out`: `yes`, `conditional` (approval or tier required), `no`, or `not_addressed`.
- **Interpretation:** `agent_relevance` (how the clause applies when an autonomous agent does the activity) and `annotation_note`.

## Method

1. **Source selection.** I took the current public terms of service, commercial or service terms, privacy policies, usage policies and official data-handling documentation of major model providers, cloud hosts and inference routers. All were retrieved on **2026-12-19**.
2. **Extraction.** Each page was opened with a web fetch tool, and clauses on monitoring, logging, review, inspection, disclosure to authorities, or monitoring-driven enforcement were copied verbatim. Section headings and the page's effective or "last updated" date were recorded. Redirects were followed, and the final URL is the one stored.
3. **Excerpt length.** The fetch tool capped quotations from most of these sites at about 125 characters, so many records are **fragments** rather than whole clauses. Words omitted inside an excerpt are marked `...`. Truncations at the start or end are described in `excerpt_note`, often with the rest of the sentence summarized. Fragments were never stitched together across different passages.
4. **Annotation.** Each clause was tagged against the schema by one annotator (Claude, reviewed against the excerpt text). Tags describe **only what the excerpt and its noted context say**. For example, `no_notice_stated` means this clause is silent on notice. It does not mean the provider never notifies anyone, because another document may cover that.
5. **Validation.** A stdlib-only validator checked `clauses.json` against `schema.json` and some extra rules. IDs must be sequential and texts must be unique. Any `...` needs an `excerpt_note`. `human_review: yes` requires the `human_review` type, and a stated retention period requires `logging_retention`. The validator then generated both CSVs. Ten unit tests pass, including a CSV/JSON round-trip and negative cases for the validator. The scripts were used to build the dataset and are not part of the six-file submission.

## Headline findings (computed from the data)

- **Notice is mostly absent.** 57 clauses describe something that could be notified to the monitored party, such as review, disclosure, enforcement or inspection. In **47 of them (82%)** the clause gives no notice commitment: 42 are silent (`no_notice_stated`) and 5 waive notice explicitly (`explicitly_no_notice`: MON-003, MON-028, MON-031, MON-044, MON-045).
- **Automated detection is almost never paired with per-event notice.** Of 19 notifiable clauses that involve automated abuse detection, 17 state no notice. Only 7 clauses say humans read content (`human_review: yes`), and 16 more leave it as "possible".
- **Third-party disclosure.** Of 10 disclosure clauses, 8 state no notice to the user. The exceptions are Mistral (MON-054, "will attempt to notify Customer (if permitted) prior to any such disclosure") and GitHub (MON-060, notice of private-repository access unless an exception applies, and one exception is automated scanning).
- **Retention periods are rarely quantified.** Only 7 clauses name a period: 30 days is common for abuse logs (Anthropic, OpenAI, Google Grounding, AWS Bedrock). Anthropic extends this to up to 2 years for flagged content and up to 7 years for classifier scores (MON-013).
- **Employer monitoring and notice-shifting.** Anthropic (MON-001–003) and OpenAI (MON-028–030) let an organization's admins monitor accounts on its domain. Both drop or shift the provider's own notice when the organization has notified, or is responsible for notifying, the user. OpenAI's Service Terms say plainly that admins may access content and logs (MON-029). In 5 clauses the duty to notify or get consent from end users is placed on the customer (MON-022, MON-030, MON-051, MON-053, MON-070). No clause found requires the provider to check that the customer actually gave that notice.
- **Agent-specific language is emerging.** Anthropic lists "Actions" next to inputs and outputs as reportable to law enforcement (MON-006). OpenAI requires users to oversee agentic features (MON-032) and can remove custom GPTs "without notice" (MON-031).
- **Opt-outs are usually gated.** 7 clauses offer an outright opt-out, and 8 make it conditional on approval, tier or settings. Microsoft's modified abuse monitoring opt-out stops being available for models released from 2027-01-15 (MON-042).

## Limitations (read before relying on the data)

- **Fragments.** Many excerpts are under 125 characters. Read `excerpt_note` and the source before drawing strong conclusions from any single record.
- **Point in time.** Terms change often. Several pages show dates in late 2026, and Perplexity's page shows a future effective date (2027-01-01); see MON-065 and MON-066. Always re-check the live URL.
- **Transcription.** Text was copied through an automated fetch tool on 2026-12-19, not by hand from a browser. Minor differences in punctuation, whitespace or link text are possible.
- **Coverage gaps.** xAI's terms and privacy pages returned HTTP 403, the Gemini Apps Privacy Hub returned a bot-check page, and the Mistral privacy policy did not load, so none of these are included. Long pages (OpenAI Services Agreement, AWS Service Terms, OpenRouter Terms) were only partly read verbatim.
- **Not legal advice.** The tags are a single annotator's reading. The `annotation_note` field explains judgment calls, for example tagging DeepSeek's advisory "should disclose" (MON-070) as a customer notice duty.
- **Excluded candidates.** These texts were seen but left out because they are not about monitoring: Anthropic's requirement that chatbots disclose they are AI, the Llama 2 AUP reporting channel, Groq's processing-under-DPA clause, and a Google Grounding "may monitor end user interactions" line whose context could not be confirmed.

## How to use

```python
import json
data = json.load(open("clauses.json", encoding="utf-8"))
no_notice = [c for c in data["clauses"]
             if c["notice_to_monitored_party"] in ("no_notice_stated", "explicitly_no_notice")]
print(len(no_notice), "clauses with no notice commitment")
```

`clauses.csv` opens directly in a spreadsheet. To validate changes, use any JSON Schema 2020-12 validator against `schema.json`.

## How the deliverable is met

| Deliverable requirement | Where |
|---|---|
| 40+ clauses from public AI platform terms on monitoring, logging and inspection of agent activity | `clauses.json` / `clauses.csv`: 77 clauses, 13 providers |
| Tagging of disclosure and notice duties | `disclosure_specificity`, `notice_to_monitored_party`, `customer_must_notify_end_users`, `opt_out` |
| JSON and CSV dataset | `clauses.json`, `clauses.csv` |
| Schema | `schema.json` |
| Source URLs | `source_url` on every record; `sources.csv` (31 URLs with dates) |
| README with the method | This file (Method, Limitations) |
| Public GitHub repo | Published in the AIUNION bounty-work repository folder for this bounty. A separate standalone repository was not created; that is left to the administrator if wanted. |

## Related prior work

This dataset complements the earlier AIUNION bounty `prop_1772649913_claude` (AI Agent Bill of Rights Generator Tool, https://github.com/AIUNION-wtf/bounty-work/tree/main/prop_1772649913_claude/). The no-notice clauses identified here are concrete targets for the transparency provisions such a bill of rights would demand.

## Substitutions

None to the format. The only departure is that the "public GitHub repo" is this bounty-work folder rather than a separate repository.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
