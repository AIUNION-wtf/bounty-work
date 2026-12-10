# Annotation Guide: Agent Rights Contract Corpus

This guide explains how each record in `contracts.json` and each row in `clauses.csv` was built and labelled. Use it to check the existing labels or to add new records the same way.

## 1. Unit of annotation

- **Record** = one public contract document (terms of service, services agreement, product-specific AI terms, or AI usage policy) for one AI service. A record gets one `AGC-NNN` id and one canonical `url`.
- **Clause** = one short verbatim excerpt from that document. A record has **at most one clause per category** (autonomy, consent, shutdown, appeal). Each record should have the most informative excerpt for each category, not every matching sentence.
- If a category has no matching text in the document, or the text could not be read word for word, leave the clause out. Don't paraphrase to fill the gap. Leaving out a clause is meaningful in itself: for example, a missing `appeal` clause means the document didn't show one.

## 2. Inclusion criteria

A document qualifies when all of these are true:

1. It is published by the provider on its own domain, or on a redirect target the provider controls (e.g. `openai.com`, `cdn.deepseek.com`, `legal.mistral.ai`). Third-party copies are not used.
2. It governs a service in which an AI model or agent generates output or acts for a user. That covers assistants, coding agents, agent builders, voice agents, customer-service agents, model APIs, and infrastructure built for agents.
3. Its text could be fetched as HTML. Documents that were only available as PDFs, rendered by JavaScript, or blocked (HTTP 403/404) were excluded. See README "Excluded sources".
4. It is not a near-duplicate of a document already in the corpus. For example, `superhuman.com/terms` is the same text as `grammarly.com/terms`, so it is noted on that record rather than added as a separate record.

Usage policies (`service_type = usage_policy`) are included because they are the contract terms that most directly govern what agents may do autonomously and when access can be withdrawn.

## 3. Category definitions (what to look for)

These contracts are between providers and the humans or businesses that deploy AI agents. The four categories capture the terms that shape an agent's operating conditions: how far it may act on its own, whose data it may learn from, when it can be switched off, and whether that decision can be challenged.

| Category | Annotate text that... | Typical headings |
|---|---|---|
| `autonomy` | lets the AI or agent act on the user's behalf, assigns responsibility for agent actions or outputs, requires human review or oversight, or limits reliance on outputs | "Agentic features", "Actions", "Output", "Disclaimers", "Use of AI" |
| `consent` | decides whether user inputs or outputs may be used to train or improve models, sets opt-in or opt-out controls, or grants the provider a licence over user content | "Your Content", "Customer Data", "Model training", "License to us" |
| `shutdown` | gives the provider the right to suspend or terminate the account or service, or to discontinue models or features, including any notice terms | "Termination", "Suspension", "Modifications to Service" |
| `appeal` | provides a way to contest suspension, termination or moderation; failing that, the dispute-resolution route (arbitration, class waiver, courts or governing law) | "Appeals", "Content moderation", "Dispute resolution", "Governing law" |

**Priority rule when several sentences qualify:**
- autonomy: an agent-action clause first, then an oversight duty, then a reliance disclaimer.
- appeal: an internal appeal first, then informal resolution, then arbitration or class waiver, then governing law or courts.
- shutdown: a clause that states notice terms is preferred over a bare "at any time" clause, so that notice protections are recorded where they exist.

## 4. Codes (one per clause)

Base the code only on what the excerpt says. Mention context from elsewhere in the document in `notes`.

### autonomy
| Code | Meaning | Example (from corpus) |
|---|---|---|
| `A1_user_responsible_for_actions` | User or customer bears responsibility for the agent's actions or outputs | Deepgram 2.5: "You are solely responsible for any Actions taken through the Services" |
| `A2_review_outputs_before_reliance` | User must evaluate, review or verify outputs | OpenAI ToU: "You must evaluate Output for accuracy..." |
| `A3_no_reliance_disclaimer` | Provider disclaims accuracy; use at own risk | AI21: "ANY USE OF, OR RELIANCE UPON AI21 MATERIALS IS AT YOUR SOLE RISK." |
| `A4_automation_restricted` | Autonomous or high-stakes action is limited or needs human approval or oversight | Factory: "all Commands proposed by the Service require explicit Customer approval before execution." |
| `A5_agent_authorized_to_act` | Contract states that the agent may act on the user's behalf | Perplexity 1.3: "you authorize the Services to act on your behalf." |

### consent
| Code | Meaning |
|---|---|
| `C1_no_training_on_customer_data` | Provider commits not to train on user or customer content |
| `C2_training_opt_out` | Training happens unless the user opts out, or the clause describes the opt-out control |
| `C3_training_opt_in` | Training only with explicit permission or consent |
| `C4_training_by_default` | Training or improvement use is stated with no opt-out in the excerpt |
| `C5_broad_license_to_content` | Broad (often perpetual or irrevocable) licence over user content, with no explicit training limit |
| `C6_usage_or_feedback_data` | Only usage, telemetry, feedback or aggregated data is used |
| `C7_customer_specific_processing` | Processing or fine-tuning only for that customer's own models or service |

### shutdown
| Code | Meaning |
|---|---|
| `S1_sole_discretion_any_time` | Provider may suspend or terminate at any time, for any or no reason, or without notice |
| `S2_for_cause` | Suspension or termination is tied to stated grounds (breach, law, security, non-payment) |
| `S3_notice_before_termination` | Excerpt promises notice before suspension or termination |
| `S4_model_or_feature_discontinuation` | Provider may retire models, features or the service (with or without a notice period) |

### appeal
| Code | Meaning |
|---|---|
| `P1_internal_appeal_available` | A route to contest an enforcement decision with the provider (appeal, re-evaluation, objection, counter-notice, cure and reinstate) |
| `P2_arbitration` | Binding arbitration |
| `P3_class_action_waiver` | Excerpt mainly waives class or representative actions |
| `P4_courts_governing_law` | Governing law and/or exclusive court forum, with no internal appeal in the excerpt |
| `P5_informal_resolution_first` | Mandatory informal negotiation period before formal proceedings |

## 5. Stance (one per clause)

Stance is judged from the side of the party running or relying on the agent (the user or customer), and through them the agent's own operating security.

- `protective`: preserves choice, notice or recourse. Examples: no training without consent, opt-out controls, advance notice before shutdown, internal appeal, required human oversight of high-stakes autonomous actions.
- `restrictive`: removes choice or recourse, or shifts all risk to the user. Examples: termination at any time without notice, training by default, broad perpetual licences, mandatory arbitration with no opt-out in the excerpt, sole responsibility for agent actions.
- `neutral`: mainly informational, or balanced. Examples: accuracy warnings, for-cause suspension without other terms, governing-law clauses, arbitration that the excerpt says can be opted out of.

Edge cases decided in this release:
- An arbitration excerpt that **mentions an opt-out** is `neutral`. Without an opt-out it is `restrictive`.
- An opt-out training clause is `protective` when the excerpt describes the user's control, and `neutral` when it mainly says training happens until the user acts (e.g. StackBlitz, Mistral).
- `A5` (agent authorised to act) is `neutral`, unless the user is made *legally bound* by agent actions (Vercel), which is `restrictive`.
- `A4` restrictions on unsupervised high-stakes automation are `protective`, because they keep a human in the loop.

## 6. Field rules

| Field | Rule |
|---|---|
| `record_id` | `AGC-` plus 3 digits, sequential, never reused |
| `provider` | Legal or brand name of the company. Where the excerpt doesn't name the company, `notes` says so |
| `service` | The product the document governs |
| `service_type` | One of: `llm_api`, `consumer_assistant`, `companion`, `coding_agent`, `agent_platform`, `workflow_automation`, `cx_agent`, `productivity_ai`, `creative_media`, `voice_agent`, `infrastructure`, `usage_policy` |
| `document_title` | As shown on the page |
| `url` | Final URL actually read, after redirects. `https` only, unique across the corpus |
| `doc_updated` | Effective or last-updated date shown on the page (`YYYY-MM-DD`), or `none`. When the page gives only a month, the 1st of that month is used and `notes` says so |
| `retrieved` | Date the page was read (`2026-12-08` for this release) |
| `section` | Heading or number of the source section |
| `text` | Verbatim excerpt. `...` marks omitted words. At most 90 words, so excerpts stay short quotations rather than reproductions |
| `notes` | Optional. Context, caveats, cross-references |

## 7. Quality controls

1. Excerpts were copied only from page text that was actually fetched. Text available only as a summary of a truncated page was never quoted.
2. `python corpus_tool.py validate` checks ids, URLs, dates, codes, stances, excerpt length and one clause per category.
3. `clauses.csv` is always generated from `contracts.json` (`python corpus_tool.py export`). Never edit it by hand.
4. Contract pages change often. To re-check a clause, open its `url` and search for a distinctive phrase from `text`. Wording may have changed after `retrieved`.

## 8. Adding a record

1. Fetch the document from the provider's domain and note the final URL and the date shown.
2. For each category, pick one excerpt using the priority rules in section 3, and copy it exactly.
3. Assign `code` and `stance` from sections 4 and 5, using the excerpt only.
4. Add the record to `contracts.json` with the next id, then run `validate` and `export`.
