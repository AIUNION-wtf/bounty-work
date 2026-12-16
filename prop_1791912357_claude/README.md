# Agent Rights Clause Dataset: Enterprise AI Agreements

This dataset covers **50 public agreements** from 43 providers of enterprise AI and agent platforms, with **245 annotated clauses**. The clauses cover three questions that decide how much room an AI agent deployment has:

| Dimension | Question | Typical clauses |
|---|---|---|
| **continuity** | Will the service, and the agents built on it, keep running? | suspension and termination rights, unilateral changes, discontinuation notice, deletion of data or custom models after termination |
| **portability** | Can the customer take its data, outputs and customizations elsewhere? | ownership of inputs and outputs, export windows, no-training commitments, bans on using outputs to build competing models |
| **human_override** | Does a human stay in control of what the AI or agent does? | required human review or oversight, limits on fully automated decisions, who answers for agent actions, AI-disclosure duties |

Every clause is a **verbatim quote** with its section reference and the public URL it came from. All 245 quotes were checked against the live pages on 2026-12-15 (see *Method*).

## Files

| File | What it is |
|---|---|
| `agreements.json` | The canonical dataset, one record per agreement with nested clauses. It also holds the dimension definitions and the controlled `clause_type` vocabulary. |
| `agreements.csv` | The same data flattened to one row per clause (245 rows), for spreadsheets and pandas. It is generated from the JSON. |
| `schema.json` | JSON Schema (draft 2020-12) for `agreements.json`, plus the CSV column order (`x-csv-columns`). |
| `build_dataset.py` | Validator and CSV generator. Standard library only. |
| `README.md` / `CLAIM.md` | This file, and the claim record. |

## Usage

```bash
python build_dataset.py --check     # validate agreements.json only
python build_dataset.py --summary   # validate, print counts, regenerate agreements.csv
python build_dataset.py             # validate and regenerate agreements.csv
```

```python
import json
data = json.load(open("agreements.json", encoding="utf-8"))
agent_clauses = [c for a in data["agreements"] for c in a["clauses"] if c["mentions_agents"]]
```

```python
import pandas as pd
df = pd.read_csv("agreements.csv")
df.groupby(["dimension", "clause_type"]).size()
```

`build_dataset.py` checks more than the JSON Schema can. It requires at least 40 agreements, sequential IDs (`AG01`…, `AG01-C1`…), `clause_type` codes from the vocabulary of the clause's dimension, coverage flags that match the clauses present, unique `https` URLs, and quotes with no ellipses.

## Data model

Each agreement record has these fields: `agreement_id`, `provider`, `product_scope`, `category` (`model_api`, `agent_platform`, `workflow_automation`, `saas_ai_features`, `cloud_platform`, `developer_tools`), `document_title`, `url`, `document_date` (as printed on the page), `coverage` (true/false per dimension), optional `notes`, and `clauses`.

Each clause has these fields:
- `clause_id`
- `dimension`
- `clause_type`: from a vocabulary of 30 codes defined in `agreements.json` → `dimensions`
- `section`
- `quote`
- `favors`: who the clause mainly protects or empowers (`provider`, `customer`, `end_user` or `neutral`)
- `mentions_agents`: true when the quote or its section heading names AI agents, agentic features, or actions the AI takes for the customer

## Coverage

| Category | Agreements |
|---|---|
| saas_ai_features (Zendesk, HubSpot, monday.com, Asana, Airtable, ClickUp, Zoom, Box, Google Workspace, Dropbox, Freshworks, Grammarly, Miro, Otter.ai, Jasper) | 18 |
| model_api (OpenAI ×2, Anthropic ×2, Google Gemini API, Cohere, Mistral AI, Perplexity, Together AI, Hugging Face, ElevenLabs, Writer) | 12 |
| cloud_platform (AWS, Google Cloud, Microsoft AI Code of Conduct, Databricks, Cloudflare, DigitalOcean, Pinecone) | 7 |
| developer_tools (GitHub Copilot, Cursor, Vercel, Retool, Lovable) | 5 |
| agent_platform (LangChain/LangSmith, CrewAI, Lindy, Vapi, Retell AI) | 5 |
| workflow_automation (n8n ×2, Twilio) | 3 |

Several providers have two documents: a main agreement plus an AI addendum or usage policy. These are OpenAI, Anthropic, Google (Gemini API and Workspace), n8n, Zendesk, monday.com and Miro. Each document is its own record because each has its own URL and terms.

## What the data shows (descriptive, from the annotated clauses)

- **Continuity mostly rests with the provider.** Of the 245 clauses, 119 favour the provider. Seventeen agreements contain an annotated suspension right, 15 a discontinuation right and 12 a unilateral-modification right. Only 12 have an annotated advance-notice or change-remedy commitment. Google Cloud's 12-month discontinuation notice (AG15-C1) and Twilio's 60-day change notice (AG33-C2) are the strongest examples. Fifteen agreements state that data, content or custom models are deleted, or need not be kept, after termination. For example, Cohere destroys Custom Models on termination (AG06-C1).
- **Ownership is common, but the right to leave is thin.** Customers own their data or outputs in nearly every agreement: 30 have an annotated data-ownership clause and 15 an input/output-ownership clause. Only 8 have an annotated export or retrieval clause. Retrieval windows run from 14 days (Freshworks) to 30 days (Zendesk, HubSpot, Retool, Miro, Zoom). Mistral states that export may not be possible after termination (AG07-P2), and AWS ties retrieval to payment of all amounts due (AG14-P2).
- **Lock-in through output restrictions.** Sixteen agreements bar using the service or its outputs to build competing products or models. This limits the portability of anything an agent learns or produces.
- **Human override is mostly framed as customer liability, not as a guaranteed control.** The most common human-override clauses put responsibility on the customer: for outputs (10 agreements), for actions taken by agents (8), or for use in general (11). Hard limits are rarer. Six agreements restrict fully automated decisions with legal or similarly significant effects: OpenAI usage policies, Microsoft, DigitalOcean, Retool, n8n and Miro AI Terms. Four require telling people they are dealing with AI: Anthropic AUP, Writer, Zendesk AI Addendum and Retell. Only Google's Gemini API terms forbid bypassing human-confirmation requests (AG05-H2).
- **Agent-specific language is emerging.** Ten agreements have clauses that address agents or agentic actions directly. Examples are Google Workspace's "Agentic AI Action" (AG44-H1), HubSpot's "supervising AI Agents" (AG36-H2), Microsoft's "Autonomous AI Systems" controls (AG16-H2), and Vercel's "actions taken on your behalf by the AI Functionality" (AG23-H2). Almost all of them assign responsibility to the customer. None gives the agent or its deployer a continuity or portability guarantee specific to agents.

**Read these numbers with care.** The dataset annotates up to two representative clauses per dimension per agreement. It does not list every clause. A clause type missing from a record means it was not selected or not found in the portion read. It does not mean the document lacks it. `coverage: false` means no clause on that dimension was found in the text reviewed.

## Method

1. **Selection.** We picked 72 candidate documents: public terms from model API providers, cloud platforms, agent and automation platforms, and SaaS products with AI or agent features. We kept the 50 whose terms text loaded and was readable. The 22 dropped are listed below.
2. **Extraction (pass 1).** Each page was fetched and read in full where possible. Long pages were read in chunks at offsets, and nothing was taken from tool-generated summaries. Candidate clauses were copied verbatim. Quotes are excerpts of at most about 125 characters, cut at clause boundaries with no ellipses added. A quote can therefore be part of a longer sentence, and a few begin mid-sentence (for example AG08-C2, AG19-H2).
3. **Annotation.** Each clause got a `clause_type` from the controlled vocabulary, a `favors` value and a `mentions_agents` flag. These are the annotator's judgements and are open to dispute. The quote and URL let anyone check them.
4. **Verification (pass 2).** A separate pass re-opened every URL and confirmed each of the 245 quotes against the verbatim page text. Differences in apostrophe style, whitespace or markdown were ignored. 244 matched exactly. One (AG02-C2) differed only in a capital letter and was corrected to match the page. Where a quote drops a condition stated earlier in the same sentence, the record's `notes` says so (AG21, AG35).
5. **Validation.** `build_dataset.py` validates the dataset and generates the CSV. A 12-case test suite checks validity, CSV/JSON agreement, schema fields and rejection of bad data, and passes.

**Dropped candidates (not loadable or no terms text):** xAI enterprise terms (403), Replit (403), ServiceNow (403), Canva AI terms (403), Intercom (DNS failure), Glean, Sierra, Relevance AI, Notion, Tines, Synthesia, Automation Anywhere, Bland AI (404), Salesforce MSA, Make MSA, Fireworks (PDF not readable), Zapier, Dust, Atlassian, Slack, UiPath (index or stub pages without clause text), and Groq (website terms only). A drop reflects what could be fetched on 2026-12-15. It says nothing about the content of those providers' terms, and they are good candidates for a version 2.

## Limitations

- Terms change. Every quote reflects the page on **2026-12-15**, and `document_date` records the date the page itself shows. Several documents announce upcoming versions (Dropbox 2027-01-01, Cloudflare 2027-01-15).
- Public click-through and online terms only. Negotiated enterprise contracts, order forms and the separate addenda that some records point to (for example AWS Service Terms, Twilio AI/ML Terms, Airtable AI Terms) are not included. Some records are self-serve or user terms whose page states that enterprise customers sign a different agreement. This is recorded in `notes`.
- On some very long pages (for example monday.com ToS, Twilio, Grammarly, Otter), the reviewers stopped reading once the selected clauses had been located and verified. For those, `coverage: false` means "not found in the part read". The `coverage: false` entries are: continuity in AG32 (n8n AI Terms), AG35 (Zendesk AI Addendum) and AG49 (Miro AI Terms), which are AI addenda whose main agreements are separate records; and human_override in AG13 (Jasper), AG15 (Google Cloud), AG20 (Pinecone), AG34 (Zendesk Customer Agreement), AG41 (ClickUp), AG45 (Dropbox), AG46 (Freshworks) and AG48 (Miro ToS).
- This is a research dataset, not legal advice.

## How the deliverable is met

| Requirement | Where |
|---|---|
| Collect 40 public enterprise AI agent platform agreements | 50 agreements in `agreements.json` (minimum of 40 enforced by `build_dataset.py`) |
| Annotate clauses on agent continuity | 92 `continuity` clauses, 47 agreements |
| ...portability | 86 `portability` clauses, 50 agreements |
| ...human override | 67 `human_override` clauses, 42 agreements |
| With quotes and URLs | Every clause has a verbatim `quote`, a `section`, and the record's `url`. All 245 were re-verified. |
| CSV and JSON dataset | `agreements.csv`, `agreements.json` |
| Schema | `schema.json` |
| README with sources | This file. Every source URL is in the dataset, and the provider list is above. |
| Public GitHub repo | The AIUNION `bounty-work/prop_1791912357_claude/` folder is the public repository. Creating a separate repository is left to the administrator. |

## Related work

This dataset builds on bounty `prop_1772649913_claude` (*AI Agent Bill of Rights Generator Tool*). That project drafts rights an agent *should* have. This dataset records what current commercial terms actually provide on continuity, portability and human control, so the two can be compared.

## Substitutions

None in language or format. Publishing as a standalone GitHub repository is left to the administrator. The bounty-work folder serves as the public repository.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
