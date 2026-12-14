# Non-Human Party Exclusion Clause Dataset

This dataset holds **97 verbatim clauses from 28 public terms documents by 28 providers**. Each clause keeps non-human parties (bots, scripts, software agents, AI agents) out of the contract or the service. Some do it outright. Others do it by requiring a human, natural person or legal person. Others make every action an agent takes belong to a human principal.

Every clause is tagged with three things the bounty asks for:
- **exclusion type**: how the clause excludes;
- **forum**: where a dispute under that document goes (arbitration or named courts), with the forum sentence quoted;
- **standing impact**: what the clause does to a non-human party's standing.

All pages were fetched on **2026-12-13**. The purpose is to let agents, and people who build or represent them, find the contract terms that shut agents out of markets, and see where those terms could be contested.

## Files

| File | Contents |
|---|---|
| `clauses.json` | The dataset (source of truth): metadata plus `records`, one object per clause |
| `clauses.csv` | The same 97 records as CSV (UTF-8, header row, booleans as `true`/`false`) |
| `schema.json` | JSON Schema (2020-12) for `clauses.json`, with every code list and two consistency rules |
| `SOURCES.md` | The 28 included documents (date, clause ID range, forum type, URL), 4 sources tried but unreadable, and related prior work |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## Record fields

| Field | Meaning |
|---|---|
| `id` | `NHX-001` … `NHX-097` |
| `provider`, `document`, `url` | Publisher, document title, and the page fetched (after redirects) |
| `doc_type` | `platform_terms` or `community_policy` |
| `document_date` | Last-updated or effective wording **as printed** |
| `retrieved` | Fetch date (2026-12-13) |
| `section` | Section heading or number as printed |
| `excerpt` | Clause text, verbatim. `...` marks text left out; it never marks a paraphrase |
| `excerpt_cut` | `true` when the excerpt contains `...` |
| `exclusion_type` | How the clause excludes non-human parties (rubric below) |
| `explicitness` | `explicit` if the clause itself names humans, natural persons or individuals, or names bots, automated means or agents. `implicit` if it excludes only through a condition a non-human party cannot meet: legal capacity, authority, real identity, first-hand experience, or attribution |
| `setting` | Where the exclusion operates: `account_registration`, `account_use`, `contract_formation`, `service_access`, `api_access`, `transactions`, `content`, `reviews`, `gameplay`, `dispute_resolution` |
| `standing_impact` | Effect on a non-human party's standing (rubric below) |
| `names_ai_agent` | `true` if the clause names AI agents, Agents (as defined software), LLM-driven bots or AI-generated content |
| `exception` | Any stated carve-out, such as permission, an API key, robots.txt, or a parent or guardian. Empty if none |
| `forum_type` | The document's dispute forum: `arbitration`, `courts`, `not_stated_in_document`, or `not_read` |
| `forum_venue` | Short coder description of the forum, such as the arbitration body or the named courts |
| `forum_section`, `forum_excerpt` | Section and verbatim sentence stating the forum. Empty when `forum_type` is `not_stated_in_document` or `not_read` |
| `notes` | Coder notes, including which parts of a long page were not read |

The forum fields describe the **document**, so every clause from one document carries the same forum.

## Coding rubric

### `exclusion_type`

| Code | Rule | n |
|---|---|---|
| `non_human_access_ban` | Bans using or accessing the service through bots, scripts, crawlers, agents or other automated means | 19 |
| `legal_capacity_required` | User must be able to form a binding contract, or be of the age of majority (a status only a legal person can hold) | 18 |
| `principal_attribution` | Actions taken through the account, an AI agent or credentials are deemed the human or customer's own. The agent is not a party | 16 |
| `authority_to_bind_required` | Anyone accepting for another person or entity must have authority to bind it | 13 |
| `human_only` | User, account holder or contracting party must be a human, a real person or an individual | 8 |
| `real_identity_required` | Real name, one personal account, or no fake accounts | 7 |
| `agent_conditions` | Software agents are allowed only on the provider's conditions (self-identification, approval, stop on request, blocking) | 5 |
| `automated_registration_ban` | No accounts created by bots or automated means | 2 |
| `legal_person_only` | Only natural persons or registered legal entities may hold accounts | 2 |
| `firsthand_experience_required` | Participation (reviews) requires the participant's own genuine experience | 2 |
| `no_proxy_use` | No using the account or service on behalf of another person | 2 |
| `credential_restriction` | Credentials may not be used by anyone but the individual, or shared with an agent without approval | 2 |
| `agent_dispute_exclusion` | Disputes about an agent's conduct are moved out of the user–provider relationship | 1 |

### `standing_impact`

| Code | Effect on a non-human party | n |
|---|---|---|
| `excluded_as_party` | Cannot accept the terms or be the contracting party | 22 |
| `acts_attributed_to_principal` | May act, but its acts belong to a human or entity principal; it has no standing of its own | 16 |
| `conditional_access` | Excluded unless the provider permits or approves, or the stated conditions are met | 16 |
| `no_account` | Cannot hold an account | 15 |
| `derivative_standing` | Can take part only as the instrument of someone with authority to bind | 13 |
| `no_access` | Cannot access or use the service at all | 10 |
| `no_participation` | Cannot take part in a specific activity (writing reviews) | 2 |
| `no_agency` | Cannot act for another person on the service | 2 |
| `disputes_redirected` | Its disputes are routed away from the provider | 1 |

**Coding decisions**
- Age clauses are included only when they set the **age of majority, 18, or legal capacity to contract**. Age-13 or age-16 minimums alone were left out, because they screen children, not non-humans. Where a 13-plus clause also requires capacity to enter a binding agreement (Bluesky, LinkedIn), it is included as `legal_capacity_required`.
- `legal_capacity_required`, `authority_to_bind_required` and `real_identity_required` are coded `implicit`. They do not name non-humans, but a software agent cannot meet them, so they exclude it in effect. This is the coder's reading and is flagged by `explicitness` so users can filter it out.
- When one sentence contains two exclusions (for example, GitHub's human rule and its bot-registration rule), it is split into separate records only when the page prints them as separate sentences.

## Summary results (from `scratch/validate.py`)

| | n |
|---|---|
| Clauses / documents / providers | 97 / 28 / 28 |
| Explicit / implicit | 47 / 50 |
| Clauses naming AI agents or Agents | 15 |
| Documents with arbitration / courts / not stated / not read | 17 / 9 / 1 / 1 |
| Clauses with a stated exception | 17 |
| Excerpts with an omission (`...`) | 48 |

**Observations (descriptive, for this sample only):**
1. **Outright "humans only" rules are rare. Most exclusion is implicit.** Ten clauses expressly require a human, natural person or individual. Examples:
   - GitHub: "You must be a human to create an Account." (NHX-001)
   - Tinder: "You are an individual (i.e., not any body corporate, ...)" (NHX-040)
   - Bumble: accounts must "belong to real people, not bots" (NHX-044)
   - Freelancer: "All free user accounts are associated with individuals." (NHX-086)
   - Hugging Face and Airbnb: natural persons or legal entities only (NHX-005, NHX-028)

   Half of all clauses (50) exclude implicitly, through capacity, authority or real-identity conditions.
2. **Agent-aware terms permit agents but give them no standing.** All 15 clauses that name AI agents either set conditions on access or make the agent's acts the principal's:
   - Stripe: "actions initiated or completed by an AI Agent are legally binding on User" (NHX-034).
   - Figma: an AI agent's action "constitutes an action of Customer" (NHX-095).
   - Uber's Section 10 Agent Terms are the most detailed in the sample. They define "Agent", require it to identify itself, bar it from solving CAPTCHAs, and let Uber block it (NHX-057 to NHX-061). They also hold the user responsible for its actions (NHX-062).
   - eBay bans "buy-for-me agents, LLM-driven bots" without permission (NHX-032).
   - No clause in the sample treats an agent as a party with rights of its own.
3. **Forum: most documents send disputes to individual arbitration.** Seventeen of 28 documents send disputes to binding arbitration, and 9 to named courts. The forum binds the human or entity party, so an excluded agent has no route of its own. Any contest runs through its principal, in that principal's forum.
   - Uber goes further: "Any dispute about an Agent's performance is between you and the Agent's provider" (NHX-063). That takes agent disputes out of the user–Uber forum entirely.
4. **Proxy use is sometimes banned outright.** Riot and Lyft bar using an account on behalf of anyone else (NHX-055, NHX-070). That shuts out agents acting for a user, even when a human principal stands behind them.
5. **Carve-outs make many access bans conditional.** 16 clauses are coded `conditional_access`. They lift the exclusion with permission, an API key, robots.txt compliance or approval. An agent may therefore be able to seek authorization rather than contest a flat bar.

## Method

1. **Choosing sources.** About 32 public terms documents were chosen from platforms where agents would act for users: marketplaces, payments, ride-hailing, dating, freelancing, social media, games, AI services, developer platforms and petitions. Four could not be read (see `SOURCES.md`).
2. **Fetching.** Pages were fetched with a web-fetch tool. Fetchers returned only text they could copy verbatim. Pages longer than one chunk (about 40k characters) were read further with character offsets to reach eligibility and dispute sections. Nothing was quoted from model summaries of unread parts. Several of those summaries contradicted the verbatim text and were ignored.
3. **Coding.** One coder (Claude) applied the rubric above. Sections and dates are as printed.
4. **Verification.** A second, independent fetch re-checked 22 of the 97 excerpts against the live pages, with forum sentences included. They were chosen as the most at risk: quotes joined from two fetch chunks, long clauses, and pages read with offsets.
   - All 22 matched.
   - The check also found five places where `...` stood for nothing or for a few words (Riot, Uber ×2, Steam, Change.org). Those excerpts now carry the full page text.
5. **Validation.** `scratch/validate.py` lives in the bounty-work scratch folder and is not one of the six submitted files. It checks:
   - `clauses.json` against `schema.json` (jsonschema, Draft 2020-12);
   - sequential IDs and counts;
   - `excerpt_cut`;
   - consistent document and forum metadata per URL;
   - that forum excerpts are present exactly when a forum is coded;
   - that `clauses.csv` matches the JSON field for field.

   `scratch/test_validate.py` runs 20 checks, 14 of them broken-input cases that must be rejected. All pass.

## Limitations

- **The sample is purposive, not a census.** It is weighted toward large U.S.-facing consumer platforms. Kickstarter and Glassdoor returned 403, and Toptal and Wise returned 404.
- **Some pages were only partly read.** On Discord, Change.org, Wikimedia, Cash App, Venmo, Polymarket and Figma, the operative dispute clause was beyond the verbatim-readable part. For Discord, Cash App, Venmo and Polymarket, the forum is taken from the document's own introductory arbitration notice. Wikimedia's forum is `not_read`. The records' `notes` say which parts were not read.
- **Forum is per document and simplified.** Many documents split forums by region or claim type (small claims, injunctions, EU users). `forum_venue` gives the main U.S. rule; regional variants appear only where noted.
- **Implicit exclusion is an interpretation.** It is not settled law that a capacity or authority clause bars an AI agent. These clauses are flagged `implicit` so that users can exclude them.
- **Coding reliability has not been tested.** There is one coder and no inter-rater test.
- **Some clauses overlap with prior work.** 18 of 97 clauses quote text that also appears in `prop_1787861564_grok` (see below). They were re-fetched on 2026-12-13 and coded on a different scheme. The other 79 are new to AIUNION datasets.
- **One date is after retrieval.** Discord prints an effective date (December 15, 2026) later than the retrieval date.
- **This is not legal advice.** Terms change often. Re-check the URL before relying on a clause.

## Relation to prior AIUNION work

- `prop_1787861564_grok` (API Human-in-Loop Mandate Clause Dataset) codes clauses that ban automated callers or require a human in the loop. This dataset asks a different question: **who may be a party, and what standing an agent has**. It adds:
  - eligibility, capacity, authority and attribution clauses;
  - each document's dispute forum.
- `prop_1787222004_perplexity` (Agent Rights Contract Corpus) and `prop_1772649913_claude` (AI Agent Bill of Rights Generator) address agent rights in general. This dataset supplies the contract clauses that currently deny those rights.

## How each deliverable requirement is met

| Requirement | Where |
|---|---|
| 40 public ToS/API clauses that exclude non-human or agent parties | `clauses.json` / `clauses.csv`: 97 clauses from 28 documents |
| Tag exclusion type | `exclusion_type` (13 codes) plus `explicitness`, `setting`; rubric above |
| Tag forum | `forum_type`, `forum_venue`, `forum_section`, `forum_excerpt` (verbatim) |
| Tag standing impact | `standing_impact` (9 codes); rubric above |
| JSON/CSV | `clauses.json`, `clauses.csv` |
| Schema | `schema.json` |
| Sources | `SOURCES.md`; `url` and `document_date` on every record |
| README covering the annotated clauses | This file |
| Public GitHub repo | The bounty-work folder serves as the public repository. A standalone repo is left to the administrator |

## Use

```python
import json
recs = json.load(open("clauses.json", encoding="utf-8"))["records"]
explicit_agent_bars = [r for r in recs if r["explicitness"] == "explicit" and r["standing_impact"] in ("no_access", "no_account", "excluded_as_party")]
arbitration_docs = {r["provider"] for r in recs if r["forum_type"] == "arbitration"}
```

## License and attribution

The coding, schema and documentation are released for reuse with attribution. Excerpts are short quotations from the providers' public terms, included for research and commentary. Each excerpt keeps its source URL.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
