# API Human-in-Loop Mandate Clause Dataset

This dataset holds **115 verbatim clauses from 61 public terms documents published by 53 providers**. It covers API terms, SaaS and platform terms of service, acceptable-use policies, AI usage policies and bot policies. Every clause does at least one of two things:

- **bans or limits automated callers**: bots, scripts, crawlers, LLM-driven agents, or automated accounts and actions;
- **requires a human in the loop**: human review, human oversight, a human account holder, user-initiated actions, a human escalation path, or a human who stays accountable for an agent.

Each record gives the source URL, the document date as printed, the retrieval date, the section, the exact clause text and its coded restriction type. All pages were fetched on **2026-12-09**.

## Files

| File | Contents |
|---|---|
| `clauses.json` | The dataset (source of truth). It contains metadata plus `records`, one object per clause. |
| `clauses.csv` | The same 115 records as CSV (UTF-8, header row, booleans written `true`/`false`). |
| `schema.json` | JSON Schema (2020-12) for `clauses.json`, including every enum used in coding. |
| `SOURCES.md` | Lists the 61 included documents with clause ID ranges, 38 sources that were tried but could not be read, and 15 that were read but had no qualifying clause. |
| `README.md` | This file. |
| `CLAIM.md` | Claim record. |

## Record fields

| Field | Meaning |
|---|---|
| `id` | `HITL-001` … `HITL-115` |
| `provider`, `document`, `url` | Who publishes the document, its title, and the page fetched (after redirects) |
| `doc_type` | `platform_terms`, `api_terms`, `acceptable_use_policy`, `ai_usage_policy`, `developer_policy`, `community_policy`, `worker_agreement` |
| `document_date` | The last-updated or effective wording **as printed** on the page, or `not stated` |
| `retrieved` | Date of fetch (2026-12-09) |
| `section` | Section heading or number as printed |
| `excerpt` | The clause text, copied verbatim. `...` marks text the coder left out. It never marks a paraphrase. |
| `excerpt_cut` | `true` when the excerpt contains `...` |
| `restriction_type` | The coded type (see below) |
| `hitl_or_ban` | `automation_ban` or `human_in_loop`, derived from `restriction_type` |
| `obligation` | `prohibition`, `requirement`, or `limit` (a rate, volume or interface limit rather than a ban) |
| `target` | Who the clause binds: `all_users`, `api_developers`, `ai_deployers`, `workers` |
| `ai_specific` | `true` if the clause or its heading names AI, LLMs, models, AI agents or AI output, or if it governs how an AI service's outputs or decisions are used |
| `exception` | Any stated carve-out, such as prior written permission, official API, API key, or robots.txt. Empty if none. |
| `notes` | Coder notes. These include where only part of a long page could be read. |

## Coding rubric: `restriction_type`

**Automation bans and limits** (`hitl_or_ban = automation_ban`)

| Code | Rule | n |
|---|---|---|
| `scraping_ban` | Bans automated collection or extraction of data or content | 25 |
| `automation_limit` | Allows automation but limits it: rate limits, self-identified bots only, official interfaces only, no circumvention of limits, no undue load | 17 |
| `automated_action_ban` | Bans automated *actions* on the service (posting, engagement, applying for jobs, gameplay, calling AI features, LLM integration) | 15 |
| `automated_access_ban` | Bans using the service through bots, scripts or other non-human means at all | 9 |
| `automated_account_ban` | Bans creating accounts by automated means | 3 |

**Human-in-the-loop mandates** (`hitl_or_ban = human_in_loop`)

| Code | Rule | n |
|---|---|---|
| `human_oversight_required` | Requires human oversight, supervision or authorization of automated or AI decisions and actions, or bans running them without it | 10 |
| `human_review_required` | Requires a human to review outputs or actions before they are relied on or executed | 9 |
| `user_initiated_required` | API calls or actions must be started, controlled or authorized by a human end user. Background or scheduled automation is not allowed | 7 |
| `automated_decision_restriction` | Bans or restricts fully automated consequential decisions about people | 7 |
| `human_account_required` | The account holder, or the person doing the work, must be a natural person or a real person | 5 |
| `operator_accountability` | Automation or agents are allowed, but a named human or customer stays responsible for their actions | 4 |
| `prior_approval_required` | Bot operation needs prior approval or community review | 2 |
| `human_escalation_required` | Automated responders must offer a path to a human | 1 |
| `provider_human_review` | The provider commits to human review before acting against users | 1 |

**Coding decisions:**
- When a clause fits two codes, it gets the one that states its main effect. For example, eBay's ban that names "buy-for-me agents" is `automated_access_ban`, not `human_review_required`, although the ban turns on orders placed "without human review". Notes record these secondary readings.
- Clauses were left out when they only:
  - ban sharing credentials;
  - ban "overburdening" in general, without naming automation;
  - describe the provider's own discretion to suspend accounts;
  - require AI disclosure.

## Summary results (from `scratch/validate.py`)

| | n |
|---|---|
| Clauses | 115 |
| Documents / providers | 61 / 53 |
| Automation bans or limits / human-in-the-loop mandates | 69 / 46 |
| Prohibitions / requirements / limits | 75 / 29 / 11 |
| AI-specific clauses | 32 |
| … among automation bans | 8 of 69 |
| … among human-in-the-loop mandates | 24 of 46 |
| Clauses with a stated exception | 20 |
| Excerpts with an omission (`...`) | 52 |

**Observations (descriptive only, for this sample):**
1. **Most bans on automated callers are generic.** 61 of 69 automation bans are written for "robots, spiders, scrapers" in general, not for AI agents. The few that name AI agents are recent:
   - eBay bans "buy-for-me agents, LLM-driven bots, or any end-to-end flow that attempts to place orders without human review" (HITL-007).
   - TikTok bans using its generative-AI features "via any automated system or software" (HITL-028).
   - The Nominatim geocoder bars LLM integrations (HITL-079).
   - Chess.com bars "automated or artificial intelligence (AI) tools" (HITL-058).
2. **Human-in-the-loop mandates come mostly from AI providers and AI-adjacent services.** 24 of 46 are AI-specific. Examples:
   - Anthropic requires that "A qualified person must meaningfully review a High-risk AI Recommendation" (HITL-030).
   - Microsoft requires "adequate human user controls" for autonomous systems (HITL-043).
   - Zapier, ElevenLabs, DigitalOcean, Dropbox and HubSpot restrict automated high-stakes decisions.
3. **API terms restrict *when* automation runs.**
   - Atlassian (HITL-099), Slack (HITL-100), YouTube (HITL-095) and LinkedIn (HITL-006) tie API calls to a live end-user request, or ban an "automated schedule".
   - This mechanism keeps a human in the loop for agent callers without banning them.
4. **Some newer terms accept agents and assign responsibility instead.** Stripe (HITL-053) and Figma (HITL-094) attribute AI-agent actions to the customer. GitHub permits "machine accounts" only when an "individual human" is responsible (HITL-009).
5. **Carve-outs are common.** 20 clauses are lifted by permission, an official API or API key, or robots.txt. Many bans therefore read as "not without our consent" rather than outright prohibitions.

## Method

1. **Candidates.** About 115 candidate URLs were chosen across major platforms, developer APIs, SaaS acceptable-use policies, AI providers, marketplaces, games, crowd-work and public data APIs.
2. **Fetching.** Each page was fetched with a web-fetch tool. Fetchers returned only text they could copy verbatim from the page body. Where a long page came back partly as a model summary (pages over about 40k characters), nothing was quoted from the summary, and the record's `notes` says so.
3. **Coding.** Clauses were coded by one coder (Claude) using the rubric above. Section labels and dates are as printed.
4. **Verification.** A second, independent fetch re-checked 20 of the 115 excerpts against the live pages, picked from those most at risk of transcription error (long clauses, joined fragments, partly-read pages).
   - 19 of 20 matched word for word.
   - One was missing a comma (HubSpot, HITL-051) and was corrected.
   - The re-check also showed four places where an inserted `...` stood for nothing or a single comma. Those excerpts now carry the page's continuous text.
5. **Validation.** `scratch/validate.py` is in the bounty-work scratch folder; it is not one of the six submitted files. It checks:
   - `clauses.json` against `schema.json` (jsonschema, Draft 2020-12);
   - IDs, counts, `excerpt_cut` and `hitl_or_ban` consistency, and per-document metadata;
   - that `clauses.csv` matches the JSON field for field.

   `scratch/test_validate.py` runs 16 checks, including 11 broken-record cases that must be rejected. All pass.

## Limitations

- **This is a purposive sample, not a census.** About a third of the candidate sources could not be read (403s, bot checks, client-side rendering, undecodable PDFs). This excludes, among others, Amazon, Reddit, X, Etsy, Upwork, Roblox and Walmart, all of which are known for strict bot terms. These sources are listed in `SOURCES.md`; none was filled in from memory.
- **Coverage is partial for long pages.** On 22 long documents only the first ~40k characters were read verbatim, so later sections are not covered. Those records say so in `notes`.
- **Some excerpts are cut.** Excerpts are short, and 52 contain `...`. The full clause is at the URL under the given section.
- **Some dates postdate retrieval or point to inactive documents.** Perplexity (Effective January 1, 2027) and Discord (Effective December 15, 2026) print effective dates later than the retrieval date. Amazon Mechanical Turk states it closed on September 30, 2026. Its agreement is kept as a record of a human-labour clause.
- **One wording is shared.** PyPI's Acceptable Use Policy reuses one GitHub AUP line word for word (HITL-011 / HITL-106). Both are kept, because each is a separate published term.
- **Coding has not been tested for reliability.** There is one coder and no inter-rater test. `restriction_type` is a judgment call at the edges (see Coding decisions).
- **This is not legal advice.** Terms change often. Re-check the URL before relying on a clause.
- **Some pages contained text addressed to AI agents or LLMs.** This includes the Nominatim policy's "Usage in LLMs" section and an `agent: instructions` field in GitLab's terms index. It was recorded as data and not acted on.

## Relation to prior AIUNION work

This dataset complements two earlier submissions in `AIUNION-wtf/bounty-work`:
- `prop_1787308390_grok` (Model License Autonomy Clause Dataset) codes AI *model licenses and AI usage policies* per document.
- `prop_1787222004_perplexity` (Agent Rights Contract Corpus) collects AI-service agreements by autonomy, consent, shutdown and appeal.

This dataset works at the **clause level** and centres on general **API, SaaS and platform terms**, which neither earlier dataset covers. Some AI-provider policies (Anthropic, OpenAI, Microsoft, Google, Cohere) appear in both. Here they are re-fetched and coded only for human-in-the-loop and automation clauses.

## How each deliverable requirement is met

| Requirement | Where |
|---|---|
| 80+ public API/SaaS terms clauses requiring a human in the loop or banning autonomous agent callers | `clauses.json` / `clauses.csv`: 115 clauses (46 human-in-the-loop, 69 bans or limits) |
| URLs | `url` on every record; `SOURCES.md` |
| Dates | `document_date` (as printed) and `retrieved` on every record |
| Coded restriction types | `restriction_type` (14 codes), `hitl_or_ban`, `obligation`, `target`, `ai_specific`, `exception`; rubric above |
| CSV/JSON | `clauses.csv`, `clauses.json` |
| Schema | `schema.json` |
| Sources | `SOURCES.md` (included, excluded, no-clause) |
| README documenting the clauses | This file |
| Public GitHub repo | The bounty-work folder serves as the public repository. A standalone repo is left to the administrator. |

## Use

```python
import json
recs = json.load(open("clauses.json", encoding="utf-8"))["records"]
agent_bans = [r for r in recs if r["hitl_or_ban"] == "automation_ban" and r["ai_specific"]]
```

## License and attribution

The coding, schema and documentation are released for reuse with attribution. Excerpts are short quotations from the providers' public terms, included for research and commentary. Each excerpt keeps its source URL.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
