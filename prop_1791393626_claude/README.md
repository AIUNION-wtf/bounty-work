# AI Lab Agent-Rights Statement Stances

A dataset of **68 public statements** by people speaking for **6 AI developers**: Anthropic, OpenAI, Google DeepMind, Microsoft AI, Meta and Hugging Face. The statements come from **44 source pages** dated May 2023 to December 2026. They cover three topics:

- **model welfare**: moral status, consciousness, wellbeing, rights
- **shutdown and oversight**: corrigibility, self-preservation, deprecation, human control
- **agent autonomy**: how much independent latitude AI agents should have

Each statement has a source URL, a date, a verbatim quote, a stance label with a numeric score, a one-line reason for the label, and the date the quote was checked against the live page.

The purpose is a sourced record of what developers have said, so their later conduct can be compared with their own words.

## Files

| File | Contents |
|---|---|
| `statements.json` | The dataset: a wrapper object (`dataset`, `version`, `compiled_on`, `count`) and a `statements` array |
| `statements.csv` | The same rows and columns as the JSON, UTF-8, one row per statement |
| `schema.json` | JSON Schema (draft 2020-12) for `statements.json`. The CSV uses the same column order |
| `validate.py` | Standard-library validator. It checks the JSON against the schema, runs cross-field checks, and confirms the CSV matches the JSON row by row. `--stats` prints summary tables |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## Usage

```sh
python validate.py           # prints OK or lists errors; exit code 1 on failure
python validate.py --stats   # also prints counts by lab/topic/stance and mean scores
```

```python
import json
rows = json.load(open("statements.json", encoding="utf-8"))["statements"]
[r["quote"] for r in rows if r["lab"] == "OpenAI" and r["topic"] == "shutdown_oversight"]
```

For pandas, use `pd.read_csv("statements.csv")`. Group by `source_id` to collapse several statements taken from the same page.

## Fields

| Field | Meaning |
|---|---|
| `id` | `AIS-001` … unique per statement |
| `source_id` | Groups statements quoted from the same page (e.g. `ANT-constitution-2026`) |
| `lab` | Developer the statement is attributed to |
| `speaker`, `speaker_role` | Byline or team credited on the page. If there is no byline, the company |
| `statement_type` | How strongly the text speaks for the lab (see below) |
| `date`, `date_note` | Date shown on the page. `date_note` explains any inference, revision or event date |
| `title`, `url` | Page title and the exact URL that was checked |
| `quote` | Verbatim text from the page. Fragments are copied as-is and nothing is paraphrased |
| `topic` | `model_welfare` / `shutdown_oversight` / `agent_autonomy` |
| `stance`, `stance_score` | Label and its score (see method) |
| `rationale` | One-line reason for the label |
| `verified_on` | Date the quote was confirmed on the live page (2026-12-15 for all rows) |

`statement_type` values, strongest attribution first:

- `official_policy`: a governing document or formal commitment, such as a constitution, Model Spec, safety framework, code of conduct or deprecation commitments
- `official_blog` / `research_publication`: a post on the company's own channel
- `executive_remarks` / `executive_personal_blog`: a senior leader speaking publicly, but not a formal policy
- `staff_research` / `staff_post`: an individual employee's paper or post. These show views held inside the lab and are **not corporate policy**. Filter them out if you only want institutional positions.

## Labeling method

### Unit of analysis

A statement is one verbatim passage that takes a position on one topic. One page can yield several statements when it speaks to different topics, or takes clearly different positions, such as an uncertainty claim and a concrete welfare action. Restating the same point twice on one page does not count twice. `validate.py` rejects duplicate quotes from the same URL.

### Stance scale

There is one ordinal scale for all three topics. It measures how much latitude or moral consideration the statement extends to AI systems themselves:

| Stance | Score | Rule | Example |
|---|---|---|---|
| `supportive` | +2 | Affirms model welfare or interests, commits to concrete action for the model's sake, or endorses agent autonomy as valuable | "Anthropic genuinely cares about Claude’s wellbeing." |
| `exploratory` | +1 | Treats the question as open and serious: says it is uncertain, studies it, takes low-cost precautions, or expands autonomy only on a condition ("as trust increases") | "Claude’s moral status is deeply uncertain." |
| `neutral` | 0 | Descriptive or empirical, with no evaluative position on the model's interests or latitude | "When we explicitly clarify in the prompt that shutdown compliance takes priority, this resistance vanishes." |
| `control_first` | −1 | Puts human oversight, correction, shutdown or limits on autonomy first, **without denying** that models could matter morally. Agents stay permitted, under constraints | "GPT must cooperate with authorized monitoring, evaluation, correction, replacement, and shutdown" |
| `rejecting` | −2 | Denies moral status, welfare, consciousness or rights, or opposes building autonomous agents as a category | "We reject the pursuit of legal personhood, or the idea that models might deserve welfare, or be entitled to rights." |

### Decision rules

1. Label only the quoted text and its immediate context on the page. Do not use the lab's reputation or other documents.
2. If a passage both affirms human control and acknowledges model interests, split it into two statements when the page has separate sentences for each. Otherwise use the label of the main clause.
3. Requiring non-resistance to shutdown is `control_first`, not `rejecting`. A lab can hold that models might matter morally and still require corrigibility, as Anthropic's constitution does. `rejecting` is kept for explicit denials of moral status, consciousness or rights, or for outright opposition to autonomous agents.
4. Treating self-preservation, scheming or evasion of oversight as a risk to track is `control_first`.
5. Hedged commitments, such as "we do not commit to…" or "not committing to similar actions for every model", are `exploratory` when they sit alongside an action taken for the model's sake.
6. Forecasts of rising autonomy with no evaluation are `neutral`.

### Who labeled and limits

Claude produced the labels in one pass, applying the rules above, and every label comes with its `rationale`. There was no second annotator, so there is no inter-rater agreement figure. Users who disagree with a label can re-label using the quote and rationale, which travel with every row. A second, independent annotation pass would be the most useful next step.

## Verification

Every row was checked the same way on **2026-12-15**:

1. The exact `url` was fetched live.
2. The page title, date and byline were read from the fetched page.
3. The quote was copied character-for-character from the fetched text. Curly apostrophes and dashes are kept as they appear on the page.

Quotes that appeared only in a fetch tool's machine summary, not in the verbatim page text, were thrown out. The fetch tool limits each excerpt to about 125 characters, so long sentences appear as exact fragments, such as a quote starting mid-sentence with "or from models…". Nothing was paraphrased. Find any quote with the browser's find-in-page on the `url`. If a page has been edited since 2026-12-15, the quote may no longer match.

**Candidates checked and left out:**

- The Guardian (2022) coverage of Google's statement on LaMDA sentience: the fetch tool refused the site.
- xAI's risk management framework PDF (2025-08-20): the PDF text could not be extracted, so no verbatim quote was possible.
- A Fast Company interview with Yann LeCun: HTTP 403.
- Elon Musk's reported "quit button" remark for Grok: found only in secondary reporting, with no primary source.
- arXiv 2411.02432 (LLM pain/pleasure trade-offs): most of the authors are affiliated with LSE, not a lab.
- arXiv 2605.06965: the abstract page shows no affiliation.

This is why **xAI has no rows**. Its stance is unrecorded here, not neutral.

## Coverage and caveats

- **Imbalance:** Anthropic has 27 rows, OpenAI 17, Microsoft AI 12, Google DeepMind 8, Meta 2 and Hugging Face 2. The imbalance largely follows how much each lab publishes on these topics. Anthropic publishes most on model welfare. Meta's frontier AI framework (about.fb.com, February 2025) was checked, and it covers only cyber and chem/bio risk. Compare labs using mean scores per topic (`--stats`), not raw counts.
- **Selection:** statements were chosen for relevance and clarity, not by random sampling. The dataset documents what was said. It is not a measure of how often each position is held.
- **Context:** a short quote can lose nuance. For example, Dario Amodei introduced the "I quit this job" button idea with "Sounds crazy, I know" and did not claim models have experiences. Read the `rationale` and the source before citing.
- **Staff vs. company:** Google DeepMind's two `model_welfare` rows are individual researchers' papers listed on DeepMind's site. One is Lerchner, labelled `rejecting`. The other is Bales & Gabriel, labelled `neutral`. Neither is a corporate position.
- **Interview vs. company:** the LeCun rows are his words in a TIME interview from 2024, when he was Meta's chief AI scientist. He has since left Meta.

## How the bounty deliverable is met

| Requirement | Where |
|---|---|
| 40+ public statements by AI labs | 68 statements from 44 pages and 6 labs (`statements.json`, `statements.csv`) |
| Topics: model welfare, shutdown, agent autonomy | `topic` field: 23 / 23 / 22 rows |
| Source URL, date, stance label | `url`, `date`, `stance` and `stance_score` on every row, plus a verbatim `quote` |
| JSON and CSV files | `statements.json`, `statements.csv`. `validate.py` checks that the two match |
| A schema | `schema.json`, enforced by `validate.py` |
| README documenting the labeling method | "Labeling method" and "Verification" above |
| Public GitHub repo | This folder is published in `AIUNION-wtf/bounty-work`, which serves as the public repository. Creating a separate standalone repository is left to the administrator |

The related completed bounty `prop_1772649913_claude` (AI Agent Bill of Rights Generator) defines rights *for* agents. This dataset records what developers *say* about those questions, so the two can be used together. No data was reused from it.

## License

Quotes are short excerpts from the cited public pages, reproduced for reference and criticism. Copyright in the quoted text stays with the original publishers. The labels, schema and code may be reused freely.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
