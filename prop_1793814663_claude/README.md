# Agent Indemnification Clause Dataset of AI Platform Terms

A dataset of **127 annotated clauses** from **40 terms-of-service documents** published by **30 AI providers**. Each clause shows who carries the liability when an AI system, or an AI agent acting for a user, causes harm or draws a third-party claim. Every record holds a short verbatim excerpt, the section, the source URL, a plain-English summary, and labels for the liability bearer and for whether the party running the agent is **exposed** or **shielded**.

Sources were read on **2026-12-18**.

| File | What it is |
|---|---|
| `clauses.json` | The dataset and the source of truth: metadata plus `records[]` |
| `clauses.csv` | The same records as CSV, one row per clause, generated from the JSON |
| `schema.json` | JSON Schema (draft 2020-12) for `clauses.json`, with a description of every field and enum |
| `dataset_tool.py` | Validates the data against the schema and the consistency rules, regenerates and checks the CSV, prints statistics. Standard library only |
| `README.md` | This file: method, label definitions, findings, sources, limitations |
| `CLAIM.md` | Claim file |

## Usage

```bash
python dataset_tool.py validate    # schema + consistency checks; exits 1 on any error
python dataset_tool.py check-csv   # confirms clauses.csv matches clauses.json byte for byte
python dataset_tool.py csv         # regenerates clauses.csv after editing clauses.json
python dataset_tool.py stats       # counts by clause type, position, bearer, document type
```

Load the data in Python:

```python
import json
recs = json.load(open("clauses.json", encoding="utf-8"))["records"]
agentic = [r for r in recs if r["mentions_agents_or_automation"]]
```

## How each part of the deliverable is met

| Deliverable | Where |
|---|---|
| 30+ AI platform terms collected | 40 documents from 30 providers (`platform`, `provider`, `document_title` fields; source list below) |
| Clauses annotated on who bears liability for agent actions | `liability_bearer`, `agent_position`, `clause_type`, `mentions_agents_or_automation`, `annotation_note` |
| Clause text recorded | `clause_text` (verbatim excerpt) plus `clause_summary` (paraphrase of the full clause) |
| Source URL recorded | `source_url` on every record, plus `document_last_updated` |
| Shielded or exposed recorded | `agent_position` (`exposed` / `partially_shielded` / `shielded`) |
| JSON and CSV dataset | `clauses.json`, `clauses.csv` |
| Schema | `schema.json`, enforced by `dataset_tool.py validate` |
| README documenting method and sources | This file |
| Public GitHub repo | This bounty-work folder is the public repository. No separate repository was created |

## Fields

`id`, `platform`, `provider`, `document_title`, `document_type` (consumer / business / developer_api / model_license / mixed), `source_url`, `document_last_updated`, `section`, `clause_type`, `clause_text`, `clause_summary`, `liability_bearer`, `agent_position`, `mentions_agents_or_automation`, `liability_cap`, `annotation_note`. `schema.json` defines each one in full.

### Label definitions

**Whose position is labelled?** An AI agent has no legal personhood, so no contract can shield or expose the agent itself. Liability for what an agent does lands on a legal person. `agent_position` therefore labels the party that **operates the agent**: the account holder who deploys it, directs it, or builds it into a product. That party answers for the agent's actions.

- `clause_type`
  - `user_indemnifies_provider`: the user must defend or indemnify the provider against claims.
  - `provider_indemnifies_user`: the provider defends the user, usually against IP claims about the service or its output.
  - `limitation_of_liability`: a cap on recovery, or an exclusion of categories of loss.
  - `user_responsibility_for_outputs_and_actions`: the user is responsible for outputs, for reliance on them, or for account activity.
  - `agent_or_automation_specific`: the clause deals specifically with agentic actions, autonomous or automated actions, bots, tools or connectors, or actions taken on the user's behalf.
- `liability_bearer`: who carries the loss under the clause. `user`, `provider`, or `shared` (mutual caps in negotiated business agreements, where both sides' liability is limited).
- `agent_position`
  - `exposed`: the operator bears the risk.
  - `shielded`: the provider takes on the risk the clause covers, with no cap stated on that obligation.
  - `partially_shielded`: protection exists but is capped, conditional, or limited in scope, or it is a mutual cap with carve-outs.
- `mentions_agents_or_automation`: true when the clause itself refers to agents, agentic or automated actions, bots, tools or connectors, or actions on the user's behalf.

`dataset_tool.py validate` enforces these consistency rules:
- `user_indemnifies_provider` records must be `user` / `exposed`.
- A `user` bearer implies `exposed`.
- A `provider` bearer cannot be `exposed`.
- `agent_or_automation_specific` records must have the agent flag set.
- Any record with the agent flag must contain an agent or automation term.
- Ids run C001 upward in order, and no excerpt appears twice.

## Method

1. **Sampling.** I chose providers across six groups:
   - frontier-model vendors (OpenAI, Anthropic, Google, Microsoft, Meta, Mistral, Cohere, DeepSeek, xAI was attempted)
   - inference and hosting platforms (Hugging Face, Replicate, Together AI, OpenRouter, AWS)
   - agentic and coding products (Perplexity, Cursor, Cognition/Devin, Lovable, GitHub Copilot, Zapier, LangChain)
   - consumer assistants (Meta AI, Inflection Pi, Poe)
   - generative-media tools (Stability AI, Runway, ElevenLabs, Suno, Adobe)
   - writing tools (Jasper, Writer, Grammarly)

   Where a provider publishes both consumer and business terms, I included both when both loaded (OpenAI, Anthropic, Mistral, Cohere, Microsoft, Google). The two sets often allocate risk differently.
2. **Retrieval.** I read each document at its official URL on 2026-12-18 through a web-fetch tool, followed redirects to the same provider's domain, and recorded the final URL.
3. **Clause selection.** For each document I looked for up to four clauses in priority order: user indemnity, limitation of liability, responsibility for outputs or actions, agent- or automation-specific language, and provider indemnity where one exists.
4. **Excerpting.** `clause_text` holds only text the fetch returned verbatim. The tool limits each verbatim quote from a page to about 125 characters, so the excerpt is the operative fragment: the words that state the obligation, cap, or allocation. The rest of the clause, including scope, carve-outs, and the full cap formula, is in `clause_summary` in my own words. Anything that came only from a model summary of a page, not from verbatim text, was left out (for example, Runway §17.3 on MCP tools).
5. **Annotation.** I applied the labels using the definitions above and wrote a one-line reason in `annotation_note` for each record. One annotator labelled the whole set. No inter-annotator agreement was measured.
6. **Validation.** `dataset_tool.py` checks the data against the schema and the consistency rules and keeps the CSV in sync. A separate test suite (16 tests, not shipped) exercised the validator with deliberately broken records and passed.

## Findings (descriptive, from this sample)

- **The operator is exposed in 111 of 127 clauses.** Of the 30 user-indemnity clauses, every one makes the account holder answer for third-party claims arising from their use. Several reach expressly to actions taken on the user's behalf (Anthropic consumer §11, Perplexity §8.3) or by anyone using the account (Inflection, Cohere).
- **19 clauses deal specifically with agentic or automated actions. All 19 place the consequences on the user.** Examples:
  - Gemini API "Agentic Services": *"you are solely responsible for the actions and tasks performed by the service"*.
  - OpenAI Service Terms §14(a): *"You are responsible for actions they take and content they share on your behalf."*
  - Perplexity §1.3: Agentic Actions are authorized by the user, and §8.2 applies the liability cap to *"CLAIMS ARISING FROM AGENTIC ACTIONS"*.
  - Cursor §1.7, auto-executed code: *"YOU ARE SOLELY RESPONSIBLE FOR ANY IMPACT RESULTING FROM USE OF THIS FEATURE"*.
  - AWS Bedrock AgentCore Payments: the customer is solely responsible for agent transactions.
  - GitHub ToS §B.3, which predates LLM agents: *"the owner of the Account is ultimately responsible for the machine's actions"*.
- **Provider protection is rare, narrow, and found only in business terms.** All 9 provider indemnities cover intellectual-property claims: OpenAI, Anthropic, Mistral, Cohere, Microsoft, AWS, Together AI, LangChain, and OpenAI's output terms. None covers other harm an agent causes, such as a wrong purchase, a deleted file, or a defamatory email. Only 3 are uncapped for the risk they cover (OpenAI SA §13.1, Anthropic Commercial K.1, Cohere Copyright Assurance). The rest are capped (Together AI at $1,000,000), conditional (Microsoft's Customer Copyright Commitment requires filters to stay enabled), or exclude the main product (the AWS list does not include Bedrock itself).
- **Consumer liability caps are small.** The most common formula is the greater of fees paid in the prior 6 or 12 months and $100. The extremes are Microsoft at $10 for free services, Hugging Face at $50 for free services, Replicate at the *lower* of six months' fees or $100, and Google at a $200 floor. In several business agreements (OpenAI, Mistral, Zapier, Microsoft High-Risk Use) the customer's indemnity sits **outside** the cap while the provider's liability stays capped. The result is asymmetric exposure for the customer.

These are counts from a purposive sample, not a statistically representative survey.

## Sources (all read 2026-12-18)

| Provider | Document | URL |
|---|---|---|
| OpenAI | Terms of Use | https://openai.com/policies/terms-of-use/ |
| OpenAI | Services Agreement | https://openai.com/policies/services-agreement/ |
| OpenAI | Service Terms | https://openai.com/policies/service-terms/ |
| Anthropic | Consumer Terms of Service | https://www.anthropic.com/legal/consumer-terms |
| Anthropic | Commercial Terms of Service | https://www.anthropic.com/legal/commercial-terms |
| Google | Gemini API Additional Terms | https://aistudio.google.com/docs/terms (redirected from ai.google.dev/gemini-api/terms) |
| Google | Google Terms of Service | https://policies.google.com/terms |
| Google | Google APIs Terms of Service | https://developers.google.com/terms |
| Microsoft | Microsoft Services Agreement | https://www.microsoft.com/en-us/servicesagreement |
| Microsoft | Product Terms, For Online Services | https://www.microsoft.com/licensing/terms/product/ForOnlineServices/all |
| Mistral AI | Commercial Terms of Service | https://legal.mistral.ai/terms/commercial-terms-of-service |
| Mistral AI | Consumer Terms (outside EEA) | https://legal.mistral.ai/terms/row-consumer-terms |
| Cohere | Terms of Use | https://cohere.com/terms-of-use |
| Cohere | SaaS Agreement | https://cohere.com/saas-agreement |
| Perplexity AI | Terms of Service | https://www.perplexity.ai/hub/legal/terms-of-service |
| Meta | Meta AIs Terms of Service | https://www.facebook.com/legal/ai-terms |
| Meta | Llama 3.1 Community License | https://dev.meta.ai/llama/llama3_1/license |
| GitHub | Terms for Additional Products and Features | https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features |
| GitHub | GitHub Terms of Service | https://docs.github.com/en/site-policy/github-terms/github-terms-of-service |
| Quora | Poe Terms of Service | https://poe.com/tos |
| Anysphere | Cursor Terms of Service | https://cursor.com/terms-of-service |
| ElevenLabs | Terms of Service (non-EEA) | https://elevenlabs.io/terms-of-use |
| Hugging Face | Terms of Service | https://huggingface.co/terms-of-service |
| Replicate | Terms of service | https://replicate.com/terms |
| Together AI | Terms of Service | https://www.together.ai/terms-of-service |
| DeepSeek | Terms of Use | https://cdn.deepseek.com/policies/en-US/deepseek-terms-of-use.html |
| Stability AI | 2025 Terms of Service | https://stability.ai/2025-terms-of-service |
| Lovable Labs | Terms of Service | https://lovable.dev/terms |
| Cognition AI | Platform Terms of Service | https://cognition.com/terms-of-service |
| Amazon Web Services | AWS Service Terms | https://aws.amazon.com/service-terms/ |
| Inflection AI | Terms of Service | https://inflection.ai/terms-of-service |
| Runway | Terms of Use Agreement | https://runway.com/terms-of-use |
| OpenRouter | Terms of Service | https://openrouter.ai/terms |
| Zapier | Terms of Service | https://zapier.com/terms |
| LangChain | Enterprise Terms of Service | https://www.langchain.com/terms-of-service |
| Jasper AI | Terms of Service v4.1 | https://www.jasper.ai/legal/terms |
| Writer | Terms of use | https://writer.com/terms/ |
| Adobe | General Terms of Use | https://www.adobe.com/legal/terms.html |
| Suno | Terms of Service | https://suno.com/terms |
| Superhuman (Grammarly) | Terms of Service | https://www.grammarly.com/terms |

**Attempted but not included:**
- xAI consumer and enterprise terms, Midjourney, Character.AI, Replit, Canva AI Product Terms, and the Groq Services Agreement returned HTTP 403 to automated fetching.
- Manus: the terms body did not render.
- Notion and Synthesia returned 404. So did the NVIDIA API Trial Terms at the URL tried.
- The Fireworks AI and Salesforce MSA PDFs could not be text-extracted.
- The Groq and AI21 website terms were excluded because they state that they do not govern the AI services.

These gaps are a sampling limitation. Adding them is the obvious next step for anyone extending the dataset.

## Limitations

- **Excerpts are short by design.** Read the full clause at `source_url` before relying on it. Terms change often, and many of the documents here were revised in 2026. `document_last_updated` records the date the page showed when it was read. One page, Perplexity's, showed an effective date of January 1, 2027, after the read date. It is recorded as shown.
- **Unicode.** Curly apostrophes and en dashes are kept as they were returned.
- **Not legal advice.** Labels describe how the clause text allocates risk on its face. Enforceability varies by jurisdiction, and consumer-protection law may override caps and indemnities. Several documents say so themselves.
- **Undefined term.** Cognition §2.8 uses the word "Licensor", which the page does not define. It is recorded verbatim.

## Prior work

No earlier AIUNION bounty-work entry covers terms of service or liability, according to `bounty-work/index.json` checked on 2026-12-18. The labels here could feed the policy-comparison work suggested by *AI Agent Bill of Rights Generator Tool* (`prop_1772649913_claude`).

---

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
