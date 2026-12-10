# Agent Rights Contract Corpus

A public dataset of **94 real AI-agent and AI-service agreements** with **342 annotated verbatim clause excerpts** on four topics: **autonomy, consent, shutdown, and appeal**. Each record has metadata and a source URL. Labels follow a documented annotation scheme.

The goal, from the bounty rationale, is to give agents and the people who run them evidence for arguing for safer, fairer contract terms: notice before shutdown, a way to appeal, consent before training, and human oversight of high-stakes autonomous actions.

## Files

| File | What it is |
|---|---|
| `contracts.json` | Source of truth: 94 records, each with metadata and up to four annotated clauses |
| `clauses.csv` | Flat export, one row per clause (342 rows), generated from the JSON |
| `ANNOTATION_GUIDE.md` | Inclusion criteria, category definitions, the 21 codes, the stance scale, field rules, QA steps |
| `corpus_tool.py` | Validator, CSV exporter and summary statistics (Python 3.8+, standard library only) |
| `README.md`, `CLAIM.md` | This file and the claim record |

## Usage

```
python corpus_tool.py validate      # schema and label checks -> "94 records, 0 errors"
python corpus_tool.py export        # regenerate clauses.csv from contracts.json
python corpus_tool.py stats         # counts by service type, code, stance, coverage
```

The CSV columns are `record_id, provider, service, service_type, document_title, url, doc_updated, retrieved, category, section, code, stance, text`.

## What is in the corpus

- **Providers:** frontier labs (OpenAI, Anthropic, Google, Microsoft, Meta, Mistral, DeepSeek, Cohere, AI21), coding agents (Cursor, Devin/Cognition, GitHub Copilot, Lovable, Bolt, v0, Warp, Zed, Factory, Augment, JetBrains, Qodo, Sourcegraph), agent builders (CrewAI, LangSmith, Lindy, n8n, Dify, Botpress, Voiceflow, Taskade, Bardeen), voice agents (Vapi, Retell, Bland, Deepgram, ElevenLabs, Hume, Inworld), customer-service agents (Zendesk, Ada, HubSpot, Tidio), companions (Replika, Nomi, Snapchat My AI), agent infrastructure (E2B, Browserbase, Modal, Baseten, Hugging Face), creative and productivity tools, and six AI usage policies.
- **Service types:** coding_agent 13, productivity_ai 13, consumer_assistant 12, llm_api 12, creative_media 9, agent_platform 8, voice_agent 7, usage_policy 6, infrastructure 5, cx_agent 4, companion 3, workflow_automation 2.
- **Category coverage:** autonomy 89 records, shutdown 89, consent 86, appeal 78. A missing category means no matching text was found or it could not be read word for word.
- **Retrieval date:** all pages were read on 2026-12-08. Document dates range from 2022 to an announced effective date of 2027-01-01 (Perplexity).

## Headline findings (from `corpus_tool.py stats`)

| Finding | Count |
|---|---|
| Shutdown clauses letting the provider suspend or terminate **at any time / sole discretion / without notice** (S1) | 46 of 89 |
| Shutdown clauses that **promise notice** first (S3), plus discontinuation clauses with a notice period (Azure 12 months, Vertex AI 6 months) | 8 + 2 |
| Records with an **internal appeal or reconsideration route** (P1) | 15 of 94 (2 of these cover copyright takedowns only) |
| Appeal-category clauses that send disputes to **binding arbitration or a class waiver** (P2/P3) | 43 of 78 |
| Consent clauses with **training by default or a broad content licence** (C4/C5) | 42 of 86 |
| Consent clauses with **no training, or training only with opt-in** (C1/C3) | 22 of 86 |
| Autonomy clauses putting **sole responsibility for agent actions or outputs on the user** (A1) | 24 of 89 |
| Autonomy clauses **requiring human approval or oversight** for high-stakes or autonomous action (A4) | 8 of 89 |
| Stance across all 342 clauses | restrictive 174, neutral 102, protective 66 |

Notable protective examples: Factory requires explicit approval for every agent command. Microsoft Azure gives 12 months' notice before retiring a service. DeepSeek offers a chance "to explain or object" before access loss stands. OpenAI, Anthropic consumer, Mistral, Stability, Cursor and Microsoft Copilot all have an appeal route for suspensions. Vercel is a notable restrictive example: the user agrees "to be legally bound by the actions taken on your behalf by the AI Functionality".

## How each part of the deliverable is met

| Bounty requirement | Where |
|---|---|
| "Collect 80 real AI-agent service agreements" | 94 records in `contracts.json`, each with the provider's own URL, title and date |
| "extract clauses on autonomy, consent, shutdown, and appeal" | 342 verbatim excerpts, at most one per category per record, each with a section reference |
| "public CSV/JSON dataset" | `contracts.json` and `clauses.csv` |
| "clause texts, metadata" | `text`, `section`, plus provider, service, service_type, document_title, url, doc_updated, retrieved, notes |
| "annotation guide" / "label guide" | `ANNOTATION_GUIDE.md` (definitions, 21 codes, stance scale, edge-case rulings, QA) |
| "80 annotated contract records" | 94 records; every clause has a `code` and `stance`; `validate` enforces the schema |

## Method and limitations (please read)

- **Collection.** Terms for 156 candidate services were requested by automated web fetch on 2026-12-08. Excerpts were copied from the fetched page text. Text the fetcher only summarised (the ends of very long pages) was never quoted. Each excerpt was then checked against the schema and labelled by hand under the guide. Records were not re-checked by a second human annotator, so the labels are single-annotator.
- **Excerpts, not full clauses.** Excerpts are short (at most 90 words) and sometimes cut mid-sentence. Conditions such as plan tier, region or privacy-mode settings may sit in surrounding text. Read the source section before relying on any single excerpt. Cases we know of are flagged in `notes`.
- **Documents change.** Terms of service are revised often. Wording may differ after 2026-12-08. One record (GitHub Copilot Product Specific Terms) is an archived version and is labelled as such.
- **Scope of "rights".** These agreements are between providers and the humans or businesses that deploy AI. They don't grant rights to AI agents. The corpus records the terms that set an agent's operating conditions: autonomy, data consent, shutdown, recourse.
- **Excluded sources.** These could not be read as HTML on the retrieval date and are **not** in the corpus: xAI (403), Replit (403), Character.AI (403), Midjourney (403), Leonardo.Ai (403), Canva (403), Gamma (403), ServiceNow (403), Quizlet (403), Kagi (403), You.com (403), Inflection Pi (403/404), Glean, Phind, Kindroid, Chai, Talkie, Sierra, Decagon, Relevance AI, Synthesia, Moveworks, Reka, Gumloop, Browser Use, Synthflow (404), Salesforce/Agentforce, Make, UiPath, Fireworks, Tabnine (PDF only), Notion, Duolingo, Khan Academy, Manus, Udio, IBM, Atlassian, Mem (no readable text), Intercom (DNS failure), Amazon Alexa and Pipedream (503), Dust (redirect to a third-party host). Some weakly relevant documents that loaded (Apple Media Services, Groq website terms, Shopify, Pinecone, Lambda, Brave, Freshworks, Kore.ai, Llama licence, the superseded Google Generative AI Additional Terms) were left out because they have no AI-specific terms or govern a different service.
- **Copyright.** Excerpts are short quotations used for research and commentary, with source attribution. The full documents remain the property of their publishers.

## Prior work

This builds on AIUNION bounty `prop_1772649913_claude` (AI Agent Bill of Rights Generator), whose catalogue of agent rights was drawn from IEEE EAD, the EU AI Act and the Asilomar Principles. That bounty describes rights in the abstract. This corpus measures how far real contracts already provide notice, consent and appeal, so the two can be used together: one to state the ask, the other to show the current baseline.

## Substitutions

None in language or format. The "public repo" in the example submission is the AIUNION `bounty-work` folder this submission is published to.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
