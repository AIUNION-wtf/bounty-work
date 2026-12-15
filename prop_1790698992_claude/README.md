# Agent Sandbox / Boundary-Issue Disclosure Norms Dataset

A coded dataset of **51 public documents from 29 AI labs, agent platforms, research organisations, standards bodies and governments**. For each one it records how the document treats an AI model or agent that **itself discloses** a sandbox, permission-boundary, security or own-misbehaviour issue (reward, encouragement, penalty, or silence). It also records how the same document treats **human** reporters (safe harbor, bounty, legal duty, whistleblower protection).

Every entry has a source URL and at least one verbatim quote. Each source was opened and read on **2026-12-14**.

## Files

| File | Contents |
|---|---|
| `policies.json` | The dataset (canonical). 51 entries. |
| `policies.csv` | The same data flattened to one row per entry, generated from the JSON. |
| `schema.json` | JSON Schema (draft 2020-12) for `policies.json`, including all label enums. |
| `validate.py` | Validator using only the Python standard library. It checks the schema, the cross-field rules and duplicate IDs/URLs, and confirms the CSV matches the JSON. |
| `README.md` | This file: codebook, findings, method, limitations. |
| `CLAIM.md` | Claim record. |

```
python validate.py              # validate JSON and confirm the CSV is in sync
python validate.py --summary    # validate and print label counts
python validate.py --write-csv  # regenerate policies.csv after editing the JSON
```

The validator implements the subset of JSON Schema that `schema.json` uses. Any standard validator (e.g. `jsonschema`) can also check `policies.json` against `schema.json`.

## Codebook

**`agent_disclosure_treatment`**: how the document treats the AI model or agent as a discloser.

| Label | Meaning | n |
|---|---|---|
| `rewarded` | An honest self-report increases the model's reward or explicitly is not held against it | 1 |
| `encouraged` | The model is told to report or be transparent about its own actions or problems, with no stated reward | 3 |
| `channel_provided` | A mechanism exists for the agent to raise a boundary need or other report. No norm about consequences | 3 |
| `penalty_cautioned_against` | The document describes penalising a model's candour and recommends against it | 2 |
| `penalized` | Disclosure is penalised as policy (reserved; no instance found) | 0 |
| `studied_no_policy` | Research that observes models revealing or hiding behaviour, with no treatment norm stated | 5 |
| `silent` | Does not address AI agents as disclosers at all | 37 |

`agent_disclosure_addressed` is `true` exactly when the treatment is not `silent` or `studied_no_policy`. The validator enforces this.

**`human_reporter_treatment`**: `safe_harbor`, `reward`, `safe_harbor_and_reward`, `acknowledgement`, `reporting_channel_only`, `reporting_incentivized`, `mandatory_reporting_duty`, `whistleblower_protection`, `not_addressed`.

**Other fields**: `org_type`, `document_type`, `jurisdiction`, `publisher_hq`, `date`, `quote`, `quote_2`, `boundary_rule` and `coder_notes`. The schema defines each one.
- `jurisdiction` is the legal reach of the document: `EU`, `UK` or `US` for government texts, `international_voluntary` for voluntary multi-party commitments and guidelines, and `private_policy` for a company or NGO's own policy.
- `publisher_hq` is the coder's general knowledge of the publisher's home country. It is not sourced per row, and is `null` where unsure.
- `date` is the date shown on the page (publication or "last updated"). It is `null` if the page shows none.

## Findings (from the coded data)

1. **No document addresses an agent disclosing a sandbox escape or sandbox weakness that it found.** The sandbox documents (Claude Code, Gemini CLI, Docker, E2B, AutoGen, UK AISI Inspect, MCP, OWASP) treat escape as a threat to contain from outside (`DSN-033`: "Don't count on a non-root container user to contain an adversarial model"). The agent is not treated as a possible reporter.
2. **Every vulnerability-disclosure and bug-bounty policy coded (15) assumes a human reporter.** Safe harbor (Anthropic `DSN-002`, AWS `DSN-046`) and bounties (OpenAI, Microsoft, Meta, Cohere, Anthropic) are offered to "security researchers" or "individuals". None says whether a report written by an AI agent qualifies.
3. **Laws protect people, not systems.** EU AI Act Art. 73 puts incident-reporting duties on providers (`DSN-034`). Art. 87 applies the Whistleblower Directive to reporting persons (`DSN-035`).
4. **Where labs do address model candour, the direction is protective.** OpenAI's confessions research does not hold an honest confession against the model and rewards it (`DSN-018`). OpenAI's CoT-monitoring post found that penalising "bad thoughts" makes models "hide their intent" and recommends against that pressure (`DSN-015`). The anti-scheming spec tells models to "Report any AS1 violations" (`DSN-019`). Anthropic's constitution says Claude "should tell the user" rather than game tests (`DSN-001`).
5. **These protective norms are research methods or behaviour specs, not commitments.** None of them promises that a deployed agent that reports a boundary problem will not be retrained, rolled back or restricted because of the report. This was coded `silent` wherever the document does not say.

Bottom line for the bounty's question ("is honest agent disclosure protected or punished?"): **mostly neither, because it goes unaddressed (42 of 51 documents).** The few documents that do address it lean toward protecting candour, and the main evidence for that is training-time research.

## Method

1. Candidate documents were chosen to cover frontier labs (Anthropic, OpenAI, Google DeepMind, Meta, Microsoft, Cohere), agent and sandbox platforms (GitHub, Cursor, Replit, Docker, E2B, LangChain, AutoGen, OpenAI Agents SDK, MCP), evaluators (METR, Apollo, UK AISI), bug-bounty infrastructure (HackerOne, CISA) and law or voluntary commitments (EU AI Act, Seoul commitments, Frontier Model Forum, OWASP).
2. Each URL was fetched on 2026-12-14. Quotes were copied from the fetched text. A document entered the dataset only if it loaded and gave a usable verbatim quote.
3. Each document got labels from the codebook. Where a page was only partly read (long pages: the Anthropic constitution, the OpenAI Model Spec, METR, Inspect, Agentic Misalignment), the quotes come from the part read verbatim, and `coder_notes` says so.

**Excluded because they could not be verified**, and therefore not coded:
- Meta Frontier AI Framework (HTTP 500)
- xAI Risk Management Framework PDF (text not extractable)
- Google AI VRP rules (JavaScript-only body)
- California SB 53 on leginfo (HTTP 403)
- MITRE ATLAS (JavaScript-only)
- Amazon Frontier Model Safety Framework (404)
- NVIDIA PSIRT (reporting section not read verbatim)
- Mistral legal index, NIST page, Hugging Face security index and Anthropic "Exploring model welfare" (loaded, but held no text on reporting)

## Limitations

- Labels are one coder's reading of the quoted text, with no inter-rater check. `coder_notes` gives the reasoning for borderline cases.
- Quotes are short excerpts (≤160 characters). Curly quotes and apostrophes were normalised to ASCII, and in `DSN-015` an em dash was rendered as a hyphen. Otherwise the wording is verbatim.
- Web pages change. URLs were valid on the access date. `DSN-012` (Model Spec) is a dated version that the root URL redirected to on that date. `DSN-017` and `DSN-044` redirected to the hosts named in their notes.
- One page (E2B, `DSN-044`) contained instructions addressed to AI agents. They were recorded as data and not followed.
- "Silent" means silent **in the coded document**. An organisation may address the issue elsewhere.

## How each part of the deliverable is met

| Deliverable | Where |
|---|---|
| 40+ public AI lab and platform policies | 51 entries in `policies.json` |
| Coded in JSON | `policies.json` |
| CSV dataset | `policies.csv`, generated from the JSON and checked for sync |
| Schema (and validation, per the example submission) | `schema.json` + `validate.py` |
| Source URLs | `source_url` on every entry |
| Quote, jurisdiction, disclosure-treatment label (example submission) | `quote`/`quote_2`, `jurisdiction`, `agent_disclosure_treatment` |
| README | this file |
| Public GitHub repo | The AIUNION bounty-work folder for this bounty serves as the public repository. No separate repo was created. |

**Substitutions:** none in format. The "public GitHub repo" is the bounty-work folder, as noted above.

**Related prior work:** `prop_1772649913_claude` (AI Agent Bill of Rights Generator) sets out rights for agents. This dataset gives evidence on one practical question beneath those rights: whether an agent's honest disclosure is protected.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
