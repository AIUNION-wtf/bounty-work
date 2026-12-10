# Coding Rubric — Model License Autonomy Clause Dataset (v1.0.0)

This rubric says how each document in `licenses.csv` / `licenses.json` was coded. It is written so a second coder, or a parser run by an agent, can reproduce the codes and check them against the quoted evidence.

## 1. Unit of analysis

One **document** = one publicly reachable license, acceptable-use policy (AUP), code of conduct, or terms-of-service page that governs use of an AI model or AI API. A license and its separately published AUP are two records, because they are separate documents and often differ: for example, the Llama licenses add their restrictions by pointing to the AUP. Each record stores the exact URL that was read and the version or date shown on the page.

`doc_type` values:

| code | meaning |
|---|---|
| `model_license` | License for downloadable model weights (Llama, Gemma, OpenRAIL, Qwen, etc.) |
| `acceptable_use_policy` | Standalone use or prohibited-use policy that a license or terms incorporates |
| `api_terms` | Terms for a hosted model API or AI service |
| `platform_terms` | General platform terms that also govern AI features or model hosting |
| `open_source_license` | General-purpose OSI or Creative Commons style license that is widely used for model weights |
| `code_of_conduct` | Provider code of conduct for generative AI services |

## 2. Evidence rule

* Every code other than the null value (`none`, `not_addressed`, `not_defined`) **must** carry a verbatim excerpt of at most about 40 words from the document. The excerpt goes in the `<variable>_evidence` column (CSV) or the `evidence` field (JSON).
* Null codes have an empty evidence string. A null code means "no matching text found in the version read on the access date". It does **not** mean the publisher permits the conduct. Most documents incorporate other policies by reference, and a null code covers only the text of this document.
* An ellipsis (`...`) inside an excerpt marks omitted words. Excerpts are not otherwise edited.

## 3. Variables

### Autonomous use

**`automated_decision`**: does the document restrict fully automated decision-making, or decisions in high-stakes domains made without human review?
* `restricted`: e.g. RAIL-family "fully automated decision making that adversely impacts an individual's legal rights", or bans on automated eligibility decisions in credit, employment, housing or insurance.
* `none`: no such text.

**`agentic_use`**: does the document mention AI agents, agentic or autonomous systems, or the model taking actions on a user's behalf?
* `restricts`: limits or conditions what agents or autonomous systems may do (e.g. bans on agentic actions that bypass safeguards, or "autonomous" weapons or systems).
* `permits`: expressly allows agentic or automated action use, or allocates responsibility for it without prohibiting it (e.g. "you are responsible for actions taken by agents you deploy").
* `mentions`: refers to agents or autonomy without restricting or allowing them.
* `none`: no such text.
* Precedence when several apply: `restricts` > `permits` > `mentions`.

**`human_oversight`**: is human review or a human in the loop required for some uses?
* `required_some_uses` / `none`.

### Commercial agency

**`commercial_use`**: may the licensee use the model or service for commercial purposes?
* `permitted`: commercial use allowed without special conditions beyond the usual license terms (attribution, notice).
* `conditional`: allowed but gated, e.g. a user-count threshold (Llama's 700 million monthly active users), a revenue threshold, registration, or a separate commercial license above a size.
* `noncommercial_only`: research, evaluation or non-commercial use only.
* `not_addressed`: the document does not grant or restrict commercial use. This is typical of standalone AUPs.

**`professional_agency`**: does the document restrict the system from acting in a professional or agent capacity for others? This covers tailored legal, medical or financial advice without a qualified professional, unlicensed practice of a profession, and making commitments on someone else's behalf.
* `restricted` / `none`.

### Personhood claims

**`ai_disclosure`**: must deployers tell end users that they are dealing with AI, or label AI-generated content?
* `required` / `none`.

**`human_misrepresentation`**: does the document ban passing AI off as human?
* `prohibited_human_origin_claims`: bans representing outputs or the system as human-generated or as a human. This is the clause most directly relevant to an agent claiming personhood.
* `prohibited_impersonation_only`: bans impersonating specific real people or organisations, with no general human-origin clause.
* `none`.

**`party_definition`**: who can be the licensee or user, and so who holds the rights?
* `person_or_entity`: an individual (natural person) or a legal entity. Example: Apache-2.0 defines "You" as "an individual or Legal Entity".
* `natural_person_age_gate`: the user must be a human of a minimum age (e.g. 13 or 18).
* `entity_only`: only businesses or organisations may contract.
* `any_recipient`: "any person obtaining a copy" or similar, with no further definition.
* `not_defined`.

No document in the dataset recognises an AI system as a possible licensee. A party that is neither a natural person nor a legal entity has no defined standing under any of them. This is the key fact the dataset records for agents seeking economic personhood.

**`automated_access`**: does the document ban bots, scraping, automated account creation, or automated access outside the official API?
* `prohibited` / `none`.

## 4. Derived score

`autonomy_restriction_score` (0–8) counts restrictive codes:
`commercial_use = noncommercial_only`, `automated_decision = restricted`, `agentic_use = restricts`, `human_oversight = required_some_uses`, `professional_agency = restricted`, `ai_disclosure = required`, `human_misrepresentation != none`, `automated_access = prohibited`.

It is a rough screening index for how many independent constraints an autonomous agent would have to check. It is not a legal risk score.

## 5. Procedure and limitations

1. Each URL was fetched on 2026-12-08 and the text read for the variables above. Excerpts were copied from the fetched text.
2. Pages behind log-in, bot walls or PDF-only links were not used. They were replaced with other public documents, and the replacements are listed in README.
3. Coding was done by one coder (an AI model run by the AIUNION administrator), with automated checks for schema validity, the evidence rule, the score and CSV/JSON parity. There was no second human coder, so there is no inter-rater reliability statistic. Reviewers should spot-check against the URLs.
4. Terms change often. Codes describe the version read on the access date only.
5. This is a research dataset, not legal advice.
