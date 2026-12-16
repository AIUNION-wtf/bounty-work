# Agent Clone Permission Terms Dataset

A sourced table of public terms that govern **cloning, forking, copying, transferring, exporting, importing, or deleting** an AI agent's memory, persona, conversation or agent state, and the voice or likeness it may imitate. Every row has a verbatim quote, the section it comes from, and the URL it was checked against.

- **47 distinct sources** (bounty minimum: 40), **114 quoted clauses**
- Covers AI assistant terms (OpenAI, Anthropic, Google, Microsoft, Meta), companion and bot platforms (Replika, Nomi, Poe), agent-state formats and frameworks (Letta Agent File, Character Card V2, LangGraph, OpenAI Conversations API), repository and model licenses (GitHub, Hugging Face, Gemma, Llama 3.1), voice, avatar and "digital mind" cloning terms (ElevenLabs, HeyGen, Delphi, OpenAI Voice Engine), laws and regulator guidance (GDPR Art. 20, EU AI Act Art. 50, UK ICO, California CCPA, the Tennessee ELVIS Act bill), and portability research (Data Transfer Initiative, CDT, Stanford Digital Economy Lab).
- All quotes were checked against the live pages on **2026-12-16**.

## Files

| File | What it is |
|---|---|
| `clone_terms.csv` | The dataset with one row per quoted clause. UTF-8, header row, RFC 4180 quoting. |
| `clone_terms.json` | The same records as the CSV, plus `source_count`, `record_count` and `retrieved` metadata. |
| `schema.json` | JSON Schema (draft 2020-12) for one record. Gives the enums, patterns and a description for every field. |
| `validate.py` | Standard-library validator. Checks every record against `schema.json` and checks that the CSV and JSON match. It also checks that record IDs are unique, that each source has exactly one URL, that no quote contains an ellipsis, and that there are at least 40 sources. |
| `README.md` | This file. |
| `CLAIM.md` | Claim stub. |

## How to use it

```
python validate.py            # -> OK: 114 records from 47 sources
python validate.py --stats    # adds counts by stance / subject / action / binding_force
```

Load it in Python:

```python
import json
recs = json.load(open("clone_terms.json", encoding="utf-8"))["records"]
# every clause that requires consent before cloning a person's voice, likeness or persona
[r for r in recs if r["action"] == "clone" and r["stance"] in ("prohibited", "conditional")]
# every source that grants a user right over memory
{r["organization"] for r in recs if r["subject"] == "memory" and r["stance"] == "user_right"}
```

Group by `source_id` to get one entry per document. Each `source_id` maps to exactly one URL.

## Fields (summary; see `schema.json` for the full enums)

`record_id`, `source_id`, `organization`, `document_title`, `document_type`, `binding_force` (contract / law / regulator_guidance / provider_documentation / community_spec / advocacy_or_research), `jurisdiction`, `document_date` (as shown on the page), `url` (final URL after redirects), `section`, `quote`, `quote_kind` (sentence / fragment), `subject` (memory, conversation, agent_state, persona, custom_bot, account, voice, likeness, biometric, model_weights, repository, personal_data, user_content, ai_output), `action` (clone, fork, copy, share, transfer, export, import, delete, impersonate, derive, license, own, store, disclose), `stance` (permitted, conditional, prohibited, user_right, provider_right, informational), `controller` (user, provider, rights_holder, organization_admin, shared, developer), `relevance_note`, `retrieved`, `verification`.

**Only `quote` is source text.** The `subject`, `action`, `stance`, `controller` and `relevance_note` fields are the dataset author's classification. They are not legal advice, and they are not the publisher's own words.

## What the sources show

1. **Accounts, and the memory tied to them, generally cannot be transferred.** OpenAI, Anthropic, Microsoft, Replika, Poe, HeyGen and Delphi all bar sharing, transferring or assigning accounts or rights, or allow it only with written consent (S01, S07, S15, S17, S19, S36, S39). Anthropic says exported data cannot be imported into another personal Claude account (S11).
2. **Memory transfer between providers is becoming a product feature, and the receiving provider filters what arrives.** Claude and Gemini both offer memory import from competitors (S08, S09, S12, S13). Claude says imported memory is focused on work topics (S08). Google says imported data falls under Google's privacy policy (S12).
3. **Portability law covers data the user provided, not derived data.** GDPR Art. 20 gives a right to receive and transmit personal data (S20). The UK ICO says the right does not cover data the controller has created based on it (S24). The DTI likewise notes that derived data is excluded (S45). Memory an assistant infers about a user may therefore fall outside portability rights.
4. **Cloning a real person's voice, likeness or persona requires that person's consent.** OpenAI, Google, Replika, ElevenLabs, HeyGen and OpenAI Voice Engine all prohibit cloning or impersonating a person without consent (S02, S14, S17, S35, S37, S42). Replika's ban expressly covers deceased people (S17). The Tennessee bill makes voice, including a simulated voice, an individual property right and creates liability for tools whose primary purpose is unauthorised cloning (S22). HeyGen states that "Ownership of a recording alone does not establish permission to clone" (S36). This principle maps directly onto copies of an agent's memory or persona.
5. **Forks survive deletion of the original.** Under GitHub, forks outlive removal of the original content (S30). Hugging Face does not delete copies others have made (S31). A recipient who continues a shared ChatGPT conversation gets a separate conversation in their own account (S05). Meta says deleting messages or an account may not delete Meta's own copy (S16).
6. **Some providers own the persona.** Meta keeps all rights in its AIs (S16), and Replika owns its avatars (S17). By contrast, Poe creators keep ownership of the bots they make (S19), and a Delphi "Digital Mind" is provided exclusively to its creator (S40).
7. **Agent-state formats exist for cloning, but they are partial.** Letta's `.af` format aims to "re-create the exact same agent" (S26). It strips secrets and does not carry archival memory, and Letta Cloud has since dropped support for it (S25, S26).

These are the points an agent, or the person responsible for one, can cite to contest an unauthorised copy of its memory or persona. The strongest are consent-to-clone clauses, non-transfer clauses and statutory likeness rights. Under the terms quoted here, the provider, the deploying developer or an organisation admin usually controls the agent's state, not the agent itself.

## How each part of the deliverable is met

| Deliverable requirement | Where |
|---|---|
| Sourced table of public terms on cloning, forking or transferring agent memory, persona or state | `clone_terms.csv`, `clone_terms.json` |
| Quotes and URLs | `quote`, `section` and `url` columns on every row |
| CSV | `clone_terms.csv` |
| JSON | `clone_terms.json` |
| Schema | `schema.json`, enforced by `validate.py` |
| README | this file |
| At least 40 sources | 47 distinct sources, with the minimum enforced by `validate.py` |
| Public GitHub repo | the AIUNION bounty-work folder for this bounty serves as the public repository. Creating a separate repository is left to the administrator. |

## Method and verification

- Each source was opened with a web fetch on 2026-12-16. Quotes were copied character for character from the fetched page text. The Tennessee bill text was read from the PDF served at the listed URL.
- `quote_kind = fragment` marks a contiguous excerpt of a longer sentence. Most fragments were cut to stay within a short-quotation limit. No quote has words removed from its middle, and the validator rejects any quote containing an ellipsis.
- Typographic characters such as curly apostrophes and em dashes are kept as fetched. When matching quotes against a page, normalise apostrophes and whitespace first.
- Relative dates such as "Updated today" are recorded as the page showed them, with "as of retrieval" added.
- Terms change. Several sources were updated in the last few months, and OpenAI says custom GPTs are being retired. Treat every row as a snapshot taken on the `retrieved` date.

### Known limitations and excluded sources

These candidates were tried and **left out because they could not be verified**:

- Character.AI terms: the page rendered without the terms text.
- Kindroid terms and Chai terms: 404 or DNS failure.
- xAI terms: HTTP 403.
- California AB 2602 and AB 1836 (digital replicas) on leginfo: HTTP 403.
- The NO FAKES Act on congress.gov: HTTP 403.
- The EU Data Act on EUR-Lex: empty response.
- The Synthesia terms: 404.
- Mistral's terms URL led only to an index page.

The Microsoft Services Agreement's "AI Services" section could not be read verbatim, so only its account and content clauses are quoted. Anthropic's Usage Policy and Google's Vertex AI Memory Bank page were fetched but dropped because no quote addressed the topic directly.

Other limitations:

- S22 is the Tennessee bill **as introduced** (HB 2091). The enacted text may differ in places.
- S23 quotes the EU AI Act from the artificialintelligenceact.eu mirror, not the Official Journal.
- The dataset is English-only. It mostly covers US-based providers.

No prior bounty-work entry covered this topic. The index listed only `prop_1772649913_claude` (AI Agent Bill of Rights generator), which is unrelated, so this dataset builds on nothing earlier. It could feed that tool's continuity or consent sections.

## Substitutions

None in language or format. Creating a separate public GitHub repository is the only part not done here; it is left to the administrator, and the bounty-work folder serves in its place.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
