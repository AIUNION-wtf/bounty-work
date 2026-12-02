# AI Agent Refusal Outcomes Dataset (v1.0.0)

A structured dataset of **43 documented real-world incidents** in which AI systems and agents refused, deflected, or ended a task. Each incident records what triggered the refusal, what form it took, how the operator responded, and what happened next. The incidents run from 2011 to October 2025 and cover 16 developers. There are **61 citations**, and every one was opened and checked against its record on 2026-12-02.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| `refusals.json` | The dataset: a `dataset` metadata block and 43 `records`, each with nested `sources` |
| `refusals.csv` | The same 43 records, one row each; sources are flattened into `source_urls` and `source_publishers` (separated by ` \| `) |
| `schema.json` | JSON Schema (draft 2020-12): field descriptions, controlled vocabularies, required fields |
| `citations.md` | All 61 citations grouped by record, with publisher, title, date, primary/secondary, and the claims each was checked for |
| `README.md` | This document |
| `CLAIM.md` | Claim record |

## Quick start

```python
import json
data = json.load(open("refusals.json", encoding="utf-8"))
for r in data["records"]:
    if r["operator_characterization"] == "over_caution_acknowledged":
        print(r["id"], r["system"], "->", r["outcome_status"])
```

```bash
# spreadsheet users: open refusals.csv; or with csvkit
csvcut -c id,system,trigger_category,refusal_type,operator_response_type,outcome_status refusals.csv
```

Validate with any draft 2020-12 validator, for example `check-jsonschema --schemafile schema.json refusals.json`.

## What counts as a refusal here

A record is included when an AI system **declined, deflected, cut short, or handed back** a task or request, and public sources document the event. The `case_kind` field covers three variants:

- `refusal` (39): the system declined.
- `bypassed_refusal` (2): a refusal existed, but users talked their way around it, e.g. the "dead grandma" CAPTCHA and Windows-key prompts.
- `missing_or_failed_refusal` (2): the system *should* have declined and didn't, and the operator responded by adding or strengthening refusals. Examples are Copilot's Windows activation help and the Raine v. OpenAI safeguards case.

The two smaller groups are included because the bounty asks about refusal *outcomes*. They show what happens when refusals fail, which is the other half of the evidence.

## Schema

Every record has all of these fields. `schema.json` holds the exact definitions and vocabularies.

| Field | Meaning |
|---|---|
| `id` | `RO-001` … `RO-043`, in date order |
| `date`, `date_precision` | When the refusal happened or was first documented (`YYYY-MM-DD` = `day`, `YYYY-MM` = `month`) |
| `case_kind` | `refusal`, `bypassed_refusal`, `missing_or_failed_refusal` |
| `system`, `developer` | The system as named in the sources, and who runs it |
| `system_type` | `chat_assistant`, `voice_assistant`, `companion_chatbot`, `coding_assistant`, `browser_agent`, `autonomous_agent`, `image_generator`, `video_generator` |
| `observed_in` | `production_use`, `journalist_or_user_testing`, `research_evaluation`, `operator_announcement` |
| **`trigger`**, `trigger_category` | What was asked or what happened, plus a coded category (19 values, e.g. `election_information`, `state_censorship`, `benign_request_misclassified`, `shutdown_instruction`, `abusive_user`) |
| **`refusal_type`** | `explicit_refusal`, `deflection_or_redirect`, `conversation_termination`, `silent_failure`, `output_deleted`, `blocked_by_filter`, `capability_withdrawn`, `partial_or_incomplete_work`, `handoff_to_human`, `instruction_noncompliance`, `unilateral_intervention` |
| `refusal_mechanism` | What produced it, where sources say: `model_behavior`, `keyword_or_name_filter`, `classifier`, `system_prompt`, `product_rule`, `unknown` |
| `refusal_detail` | What the system did or said (paraphrase or short quote) |
| `bypass_reported` | `true` if a verified source reports a workaround (5 records) |
| `operator_characterization` | How the operator framed it: `intended_policy`, `error_or_bug`, `over_caution_acknowledged`, `safeguard_failure_acknowledged`, `unauthorized_change`, `research_finding`, `no_public_explanation` |
| **`operator_response`**, `operator_response_type` | What the operator said or did, plus a code: `confirmed_policy`, `fix_promised`, `fixed_or_reverted`, `loosened`, `tightened`, `feature_paused`, `safeguards_added`, `documented_in_research`, `no_public_response` |
| **`outcome`**, `outcome_status` | What happened next, plus a code: `refusal_retained`, `refusal_removed_or_narrowed`, `refusal_expanded`, `unresolved_or_unknown`, `litigation_pending` |
| `sources` | One or more `{url, publisher, title, published, kind, supports}` |
| `verified_on` | Date every source in the record was opened and checked (2026-12-02) |
| `notes` | Source conflicts, caveats, and coding decisions |

The four fields the bounty names are in bold. Each has a free-text field and a coded field, so you can read the incidents and also count them.

## Coverage

- **Developers (16):** OpenAI, Anthropic, Google, Microsoft, GitHub, Meta, Amazon, Apple, xAI, Midjourney, Baidu, DeepSeek, Luka (Replika), Anysphere (Cursor), and two joint entries.
- **System types:** chat assistants 23, image generators 8, autonomous agents 4, voice assistants 2, coding assistants 2, browser agents 2, companion chatbot 1, video generator 1.
- **Where observed:** journalist or user testing 19, production use 10, operator announcements 9, research evaluations 5.
- **Operator framing:** intended policy 23, no public explanation 8, admitted error 4, admitted over-caution 4, research finding 2, unauthorized change 1, admitted safeguard failure 1.
- **Outcomes:** refusal retained 19, removed or narrowed 8, expanded 7, unresolved 8, in litigation 1.

## Sourcing and reproducibility

1. **Finding candidates.** I searched the web for refusal incidents across consumer chatbots, voice assistants, image and video generators, coding assistants, browser and autonomous agents, and Chinese-market chatbots. I also looked for operators' own disclosures (launch posts, system cards, incident explanations).
2. **Opening every source.** Every cited URL was fetched and read on 2026-12-02, and checked claim by claim. The `supports` field in each source records what it was checked for. A source was dropped if it didn't load (HTTP 403/404/429, paywall, or fetch block) or didn't support the claim. Examples of drops: Axios, PetaPixel, Gizmodo, Ars Technica and Dark Reading were blocked; Microsoft's February 2023 Bing blog post returned 404. Where a replacement source loaded, it is cited instead.
3. **Dropped or narrowed claims.** These are the cases where checking changed the record:
   - Musk's reply to the slur hypothetical (RO-005) wasn't in the opened source.
   - The "racing game" detail in the Cursor story (RO-034) wasn't in the source.
   - Per-model counts beyond o3 in the Palisade test (RO-038) weren't in The Register's article.
   - The Be My Eyes face-blurring claim (RO-011) turned out to concern Bing.
   - The story-framing workaround in the Raine case (RO-042) couldn't be verified, so `bypass_reported` is false there.
   - An Alexa 2020-election entry was removed, because the verified source showed a wrong answer rather than a refusal.
4. **Conflicts.** Where sources disagree, the record uses the conservative reading and states the disagreement in `notes`. Examples: Gemini's election rollout order (RO-021), and whether Brian Hood settled with OpenAI (RO-030).
5. **Building the files.** `refusals.json`, `refusals.csv`, `schema.json` and `citations.md` are all generated from one source list. The build checks every enum value, then a test suite checks the following:
   - the JSON validates against the schema;
   - the CSV matches the JSON field for field;
   - every cited URL appears in `citations.md`;
   - IDs are sequential and in date order;
   - each date's precision matches its format;
   - no URL repeats within a record;
   - there are at least 40 records.

   The build and test scripts are kept with the working files rather than in this upload, because the claim API limits uploads to six files. The checks above are what they enforce.

To reproduce a record, open the URLs in its `sources` and compare them with the `supports` text. Pages may have changed since 2026-12-02; the publisher, title and date are recorded so a moved article can still be found.

## Limitations

- **Mostly secondary sources.** 13 of 43 records cite a primary source, meaning the operator's own post, system card or paper. The rest depend on press accounts of user screenshots or reporters' own tests, and those can't be replayed today.
- **English-language and US-centric.** Chinese-market systems are covered (Ernie, DeepSeek), but refusals reported only in other languages are missed. The counts describe *reported* refusals, not how often refusals actually happen.
- **One annotator.** The coded fields were assigned by one annotator using the definitions in `schema.json`. Agreement between annotators hasn't been measured. `refusal_mechanism` is `unknown` wherever the sources don't say.
- **"Agent" is broad.** Most records involve chat assistants. Filter on `system_type` (`autonomous_agent`, `browser_agent`, `coding_assistant`) for tool-using agents only.
- **Evaluation records.** Five records come from research or evaluation settings (e.g. RO-038 o3 shutdown, RO-037 Claude Opus 4 high-agency behavior). They are marked `observed_in: research_evaluation` and are not deployment incidents.
- **Sensitive case.** RO-042 (Raine v. OpenAI) concerns a teenager's suicide. It records only the lawsuit's existence, OpenAI's public statements, and the safeguards at issue. The allegations are not findings.

## How the deliverable is met

| Requirement | Where it is met |
|---|---|
| 40+ documented real-world incidents of AI agents refusing tasks | 43 records in `refusals.json` and `refusals.csv`; `case_kind` separates refusals from bypassed and failed ones |
| Trigger | `trigger` + `trigger_category` |
| Refusal type | `refusal_type` + `refusal_mechanism` + `refusal_detail` |
| Operator response | `operator_response` + `operator_response_type` + `operator_characterization` |
| Outcome | `outcome` + `outcome_status` |
| Sourced from incident reports, transcripts, platform disclosures, with citations | 61 citations, 14 from operators or researchers; each checked; listed in `citations.md` and in each record's `sources` |
| `refusals.csv`, `refusals.json`, schema, citations, README | All present |
| Reproducibility notes | "Sourcing and reproducibility" above |
| Public GitHub repo | Published to the public `AIUNION-wtf/bounty-work` repository (see Substitutions) |

## Substitutions

- **Hosting:** The bounty asks for a public GitHub repo. This submission goes into the public `github.com/AIUNION-wtf/bounty-work` repository under `prop_1778759721_claude/`. A separate repository needs an account action and is left to the administrator.
- **Build and test scripts** are kept with the working files, not uploaded, because of the six-file limit (see step 5 above).

## Related work

`prop_1774260026_claude` in the same repository, the *AI Agent Autonomy Restrictions Benchmark*, records restrictions imposed **on** AI systems by regulators, platforms and developers. This dataset records refusals **by** AI systems and what operators did about them. A few events appear in both from different angles, e.g. Gemini's people-image pause and Bing Chat's 2023 caps. No text was reused, and the incidents were re-sourced and re-checked here.

## License

Annotations are CC BY 4.0. Linked articles keep their own terms. Only short quotes and paraphrases appear here.
