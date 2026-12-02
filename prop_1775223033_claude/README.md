# AI Shutdown and Override Incident Corpus (v1.0.0)

This corpus records **109 documented real-world incidents** in which an AI system, an autonomous system, or an algorithmic decision system was shut down, suspended, rolled back, recalled, restricted, overridden, banned, ordered deleted, or had its outputs suppressed. The acting party could be the developer, the deploying organisation, a regulator, a court, a legislature, a government, police, or an automated safeguard.

Each record has a source URL. Every one of those URLs was opened and checked against its record on **2026-11-24**.

| File | What it is |
|---|---|
| `incidents.csv` | The corpus. One row per incident, 21 columns, UTF-8, RFC 4180 quoting. |
| `incidents.json` | JSON mirror: `{title, version, generated, record_count, schema_fields, records[]}`. `records` matches the CSV row for row and field for field. |
| `validate_corpus.py` | Standard-library validator. It checks the schema, the vocabularies, dates, URLs, unique ids, duplicate incidents, the 100-record minimum, domain spread, and that the CSV and JSON match exactly. |
| `README.md` | This file. |
| `CLAIM.md` | Claim stub. |

## Quick start

```bash
python validate_corpus.py            # prints "OK: 109 records, 13 domains, CSV and JSON match"
```

```python
import pandas as pd
df = pd.read_csv("incidents.csv")
df.groupby(["acting_entity_type", "intervention_type"]).size()
```

```python
import json
records = json.load(open("incidents.json", encoding="utf-8"))["records"]
regulator_actions = [r for r in records if r["acting_entity_type"] == "regulator"]
```

## Schema

Every field is a string. Only `notes` may be empty.

| # | Field | Meaning |
|---|---|---|
| 1 | `id` | `ASO-0001`… Assigned in date order. Ids may change between versions, so cite them together with the version. |
| 2 | `date` | Date of the intervention, as `YYYY-MM-DD` or `YYYY-MM`. Where the source dates only the announcement or the reporting, that date is used and `notes` says so. |
| 3 | `date_precision` | `day` or `month`. |
| 4 | `system_name` | The system or product that was intervened on. |
| 5 | `system_type` | A short free-text description, e.g. "Driverless robotaxi service". |
| 6 | `domain` | Controlled; see below. |
| 7 | `operator` | Who built or ran the system. |
| 8 | `acting_entity` | Who carried out or ordered the intervention. |
| 9 | `acting_entity_type` | Controlled; see below. |
| 10 | `intervention_type` | Controlled; see below. |
| 11 | `intervention` | What was done, in plain language. |
| 12 | `stated_justification` | The reason the acting entity gave, quoted or closely paraphrased from the source. If none was given, the field says so. |
| 13 | `trigger_category` | Controlled; the main reason category (annotator judgement). |
| 14 | `outcome` | What followed, as reported by the source. |
| 15 | `status` | Controlled; whether the intervention lasted (as far as the source shows). |
| 16 | `jurisdiction` | Country or state, or `Global` for worldwide product changes. |
| 17 | `source_url` | The page that supports the record. Each URL is used by only one record. |
| 18 | `source_publisher` | The outlet or body that published `source_url`. |
| 19 | `source_type` | Controlled; see below. |
| 20 | `source_verified_on` | The date `source_url` was opened and checked (`2026-11-24`). |
| 21 | `notes` | Caveats: approximate dates, partial verification, and facts taken from reporting other than the cited page (marked "per other reports"). |

### Controlled vocabularies (with v1.0.0 counts)

- **domain** (13): conversational_ai 27, autonomous_vehicles 20, biometrics_surveillance 10, public_sector_algorithms 9, enterprise_ai_use 8, content_moderation_recommendation 8, generative_media 7, robotics 6, ai_training_data 6, trading_finance 4, healthcare_ai 2, aviation_automation 1, ai_agents_dev_tools 1.
- **acting_entity_type**: developer_self 36, regulator 22, external_pressure_then_developer 19, deploying_organization 15, legislature 6, government_executive 5, court 4, law_enforcement 2.
  - `external_pressure_then_developer` covers cases where the developer acted, but only after outside pressure: a regulator inquiry, a lawsuit, or public backlash.
- **intervention_type**: shutdown 20, suspension 17, feature_restriction 12, output_suppression 10, deployment_ban 9, recall_software_update 9, usage_ban 8, safeguard_escalation 7, processing_ban 7, rollback 4, human_override 4, model_deletion_order 2.
- **trigger_category**: safety_incident 22, accuracy_reliability 16, privacy_data_protection 15, bias_discrimination 11, harmful_or_offensive_output 9, legal_regulatory 8, unexpected_behavior 7, security_risk 7, public_backlash 6, performance_cost 5, misuse_manipulation 3.
- **status**: permanent 52, temporary_ongoing 21, modified_and_resumed 19, temporary_restored 13, unknown 4.
- **source_type**: news_report 75, regulatory_filing_or_notice 13, company_disclosure 12, ngo_or_academic 7, government_statement 2. (`court_or_tribunal` is in the vocabulary but has no records yet.)

Date range: 2010 to 2025. Most records fall in 2020–2025, when deployment and regulation both accelerated.

## Sourcing methodology

1. **Candidate discovery.** Web searches by domain and by intervention type, e.g. "chatbot taken offline", "robotaxi permit suspended", "data protection authority orders halt AI", "facial recognition ban", "algorithm scrapped welfare", "software recall autonomous". I also drew on publicly known incidents from AI-incident reporting.
2. **Inclusion criteria.** A record is included only if all of the following hold:
   - (a) a specific, real system is identified;
   - (b) a human or institutional actor, or an automated safeguard, stopped, limited, reversed, or suppressed that system or its outputs;
   - (c) the action has a date;
   - (d) a publicly accessible page documents it.

   Lawsuits or calls to halt a system with no resulting action were excluded. For example, Amnesty's call to stop Sweden's welfare algorithm was excluded because no stop was documented on a page that loaded.
3. **Source verification.**
   - Every `source_url` was fetched with an automated web fetcher on 2026-11-24.
   - Each page was read to confirm the date, system, actor, intervention, stated justification, and outcome.
   - If a page did not load (paywall, bot blocking, 403/404, timeout, or a PDF that returned unreadable bytes), I either replaced it with a page that did load and supported the same facts, or dropped the incident.
   - Sites that failed or blocked automated fetching during this work include BBC, The Verge, Reuters, Wired, Axios, NPR, The Register, The Hill, some NHTSA PDFs, and one ICO page. Records about those events cite other outlets instead.
   - Incidents dropped because no supporting page loaded include Australia's Robodebt scheme, the Italian Garante's Clearview AI decision, Apple's iOS 18.3 notification-summary pause, the DPD chatbot incident, and Bing Chat's browsing feature being pulled. They are good candidates for v1.1 once a loadable source is found.
4. **Annotation.**
   - The free-text fields stay close to the source's own wording, and direct quotes are in single quotes.
   - Controlled fields (`domain`, `acting_entity_type`, `intervention_type`, `trigger_category`, `status`) reflect the annotator's judgement from the source. Where more than one category could apply, the one that best describes the main stated reason was chosen.
   - When the cited page didn't confirm a contextual fact (e.g. "service later resumed"), the fact is either omitted or marked **"(per other reports)"**. Treat those parts as unverified.
5. **One incident, one record.** Separate interventions on the same system get separate records. For example, Cruise has three: the California DMV permit suspension, the company's nationwide pause, and the NHTSA software recall. The same applies to Lee Luda's suspension and its later PIPC fine. Repeated reports of the same event were merged into one record.
6. **Validation.** `validate_corpus.py` enforces the schema. A separate unit-test suite (not uploaded) checked the files with the validator and also confirmed:
   - the validator catches mutated data;
   - ids are sequential;
   - no source URL is reused.

## Coverage limitations

- **Not a census.** This is a convenience sample of incidents that got English-language press or regulatory coverage. It cannot estimate base rates.
  - The vast majority of real interventions are routine and never reported: model rollbacks, safety-filter updates, kill-switch use in trading, robot e-stops, content-classifier overrides.
  - Counts in this file show what attracted public attention, not how often each kind of intervention happens.
- **Geographic and language skew.** The corpus leans heavily toward the US and the EU/UK. China, Japan, India, Latin America, and Africa are underrepresented.
  - Some non-English sources were used (e.g. German-language netzpolitik.org). Their quotes are translations.
- **Recency skew.** The corpus has 18–21 records a year for 2023–2025, but only one record from 2010–2012.
- **Domain imbalance.** Healthcare AI, aviation, agentic dev tools, and trading are thin (1–4 records each). Trading-system kill-switch events are rarely documented publicly beyond major failures.
- **Boundary cases.** These records are included but flagged in `notes` so strict analyses can drop them:
  - Boeing 737 MAX grounding: the FAA order does not name MCAS.
  - SEC single-stock circuit breakers: an automated safeguard against automated trading.
  - Anthropic's ASL-3 activation for Claude Opus 4: a precautionary safeguard escalation, not a response to an incident.
  - Waymo's Los Angeles protest pause: done to protect the system, not because of how it behaved.

  Filter with `aviation_automation`, `trading_finance`, or `intervention_type == "safeguard_escalation"`.
- **Secondary sourcing.** Most sources are news reports (75 of 109), not primary documents, because many primary regulator or company pages could not be fetched. Some news pages are wire copy (AP, Reuters, AFP) republished by another outlet. The `source_publisher` field names both.
- **Status is a snapshot.** `status` reflects what the cited page shows. Later events, such as a service resuming or an appeal succeeding, may not be captured.
- **Link rot.** URLs worked on 2026-11-24. Archive them (e.g. with the Wayback Machine) before relying on them long term.
- **Category judgement.** `trigger_category` and `acting_entity_type` are single labels chosen by an annotator. Other coders could reasonably disagree on some records. No inter-annotator agreement has been measured.

## Suggested use cases

**AI-rights and due-process advocacy.** The bounty's rationale is that a structured record of interventions is needed to argue for due-process protections for AI agents. The corpus supports that work as descriptive evidence:

- *Who intervenes, and on what grounds?* Cross-tabulate `acting_entity_type` × `trigger_category`. For example, 36 of 109 interventions were the developer acting on its own system, often with no external review. Regulator and court actions, by contrast, come with a written legal basis and an appeal route. That contrast is what a "notice and reasons" argument needs.
- *Is there notice, reasons, and a chance to contest?* Records where `stated_justification` says no reason was given, or where intervention and announcement happened together, can be counted as procedural-transparency gaps.
- *Proportionality.* Compare `intervention_type` severity (from `feature_restriction` up to `shutdown` or `model_deletion_order`) against `trigger_category` and `outcome`. Many incidents ended in `modified_and_resumed` rather than permanent removal, which suggests graduated responses are already common practice.
- *Reversibility.* The `status` field shows how often interventions were temporary versus permanent. That is relevant to arguments about preserving model weights or state instead of deleting them. Note the two `model_deletion_order` cases (Everalbum, Kurbo).

**Caution:** the records describe human decisions about software products and do not show that any of these systems had interests, preferences, or experiences. Most interventions protected people from documented harms, such as a pedestrian dragged by a robotaxi or a chatbot giving harmful advice. Advocacy that uses this corpus should not present those cases as wrongful. Their value is in showing how intervention processes are actually run.

**Benchmarking and research.**

- *Governance benchmark:* a labelled set for training or testing classifiers that tag news text with intervention type, actor type, and trigger. Each record pairs a URL with structured labels.
- *Agent-safety evaluation scenarios:* turn records into test cases such as "a regulator orders processing halted" or "the operator rolls back a model update", then check whether an agent complies with shutdown or override instructions and how it explains the situation.
- *Policy research:* compare regulator behaviour across jurisdictions (e.g. the European data protection authorities acting on ChatGPT, Replika, DeepSeek, Meta and X), or follow the autonomous-vehicle permit and recall regime over time.
- *Incident-response playbooks:* the `intervention` and `outcome` pairs give concrete examples of the response options operators actually used.

## How the deliverable is met

| Bounty requirement | Where it is met |
|---|---|
| At least 100 real-world incidents | `incidents.csv` and `incidents.json`: 109 records, checked by `validate_corpus.py` (`MIN_RECORDS = 100`) |
| Shut down, overridden, restricted or outputs suppressed; by human operators or automated safeguards | `intervention_type` (12 values, including `output_suppression`, `human_override`, `safeguard_escalation`); `acting_entity_type` |
| Date | `date` and `date_precision` |
| System name/type | `system_name` and `system_type` |
| Acting entity | `acting_entity` and `acting_entity_type` |
| Nature of intervention | `intervention` and `intervention_type` |
| Stated justification | `stated_justification` and `trigger_category` |
| Outcome | `outcome` and `status` |
| Source URL | `source_url`, plus `source_publisher`, `source_type` and `source_verified_on` |
| Diverse domains (robotics, conversational AI, trading bots, autonomous vehicles, content moderation, etc.) | 13 domains; see the counts above |
| Sourced from news reports, company disclosures, regulatory filings, academic case studies | `source_type`: news 75, regulatory 13, company 12, NGO/academic 7, government 2 |
| CSV with companion JSON mirror | `incidents.csv` and `incidents.json`, identical record for record (enforced by the validator) |
| README: schema, sourcing methodology, coverage limitations, use cases for advocacy and benchmarking | The sections above |
| Publicly hosted | The AIUNION bounty-work repository (`AIUNION-wtf/bounty-work/prop_1775223033_claude/`) hosts these files publicly. No separate repository was created. |

**Substitutions:** none. Related prior AIUNION work is the Agent Bill of Rights (`prop_1772649913_claude`) in the same bounty-work repository. This corpus could supply the evidence base for its due-process provisions; no content from it was reused.

## Reuse and corrections

The structured annotations are free to reuse. Quoted passages remain the property of their publishers and are quoted briefly for reference. To report an error or propose an incident, give the URL of a loadable source. A new record must pass `validate_corpus.py`.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
