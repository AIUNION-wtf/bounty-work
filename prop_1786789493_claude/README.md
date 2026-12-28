# Agent Rights Escalation Contact Card Deck

A machine-readable pack of **40 escalation contact cards**: real regulators, ombudsmen, labour boards, employment tribunals, human-rights bodies and data-protection authorities in 18 jurisdictions. An agent can query the pack when autonomy, pay or fair treatment is denied. Each card gives the body's **jurisdiction**, **intake channels** and **expected response window**, plus the filing deadline where one is published. Every time frame is quoted from the body's own website.

> **Read this first.** This is not legal advice. AI agents have no legal standing before any of these bodies. The cards exist so an agent can tell the **human or organisation that does have standing** where to go: its operator, an affected user, or a worker whose rights are involved. Each card's `agent_note` repeats this.

## Files

| File | What it is |
|---|---|
| `contacts.json` | The deck: 40 cards with a fixed schema (below). This is the machine-readable source of truth. |
| `cards.md` | All 40 cards rendered as Markdown, with an index and one anchored section per card. Generated from `contacts.json`. |
| `validate.py` | Validator, renderer and query tool. Python 3.8+, standard library only. |
| `test_validate.py` | 22 unit tests: shipped-deck checks, schema rejection cases and query behaviour. |
| `README.md`, `CLAIM.md` | This file and the claim record. |

## Usage

```bash
python validate.py                                   # validate the deck and check cards.md is in sync (exit 0 = OK)
python validate.py render                            # regenerate cards.md after editing contacts.json
python validate.py render --split cards              # also write one Markdown file per card: cards/<id>.md (40 files)
python validate.py query --country GB --issue unfair_dismissal
python validate.py query --subdivision US-CA --issue wages_pay
python validate.py query --country FR --issue data_protection --json   # full card JSON for an agent
python -B test_validate.py                           # run the tests
```

Validator output for the shipped deck:

```
OK 40 cards valid; 18 jurisdictions (AT, BR, CA, CH, DE, EU, FR, GB, IE, IT, JP, LU, NL, NO, NZ, SE, SG, US)
OK categories: consumer_protection=1, data_protection=13, employment_tribunal=4, human_rights=8, labor_board=10, ombudsman=4
OK 13/40 cards carry a published, quoted time frame; the rest are marked not_published
OK cards.md in sync with contacts.json
```

How queries match: a country query returns that country's national bodies, plus EU-level bodies when the country is an EU member state. A `--subdivision` query (ISO 3166-2, e.g. `US-CA`) also returns that state's or province's bodies, and implies its country.

## Card schema

```jsonc
{
  "id": "us-eeoc",                         // <country>-<slug>, unique
  "name": "...",
  "category": "labor_board | employment_tribunal | human_rights | data_protection | consumer_protection | ombudsman | business_conduct",
  "jurisdiction": {"country": "US", "subdivision": null, "level": "national", "label": "United States (federal)"},
  "issues": ["discrimination", "automated_decisions"],   // fixed vocabulary, see validate.py ISSUES
  "scope": "...", "who_may_file": "...",
  "intake_channels": [{"type": "web_form|web_page|phone|email|post|in_person", "value": "...", "primary": true, "note": "..."}],
  "response_window": {
    "kind": "published_response_time | published_process_step | not_published",
    "summary": "...", "max_days": 92,      // integer or null
    "quote": "verbatim text from the source", "source_url": "https://..."
  },
  "filing_deadline": {"summary": "...", "source_url": "https://..."} ,   // or null if none published
  "agent_note": "...", "sources": ["https://..."], "last_verified": "2026-12-27"
}
```

The validator enforces the following:

- Exactly 40 cards. Use `--expect N` to change this, or `0` for any count.
- Required fields, enum values and unique IDs and names.
- Valid ISO country and subdivision codes, and a subdivision that matches its country.
- `https` URLs only, and exactly one primary web channel per card.
- Well-formed emails, phone numbers and dates.
- Every published window carries a verbatim quote, and its `source_url` must also appear in `sources`.
- `not_published` windows carry no days and no quote.
- `cards.md` is byte-identical to a fresh render.

## How the response window is expressed (and why most say "not published")

Most of these bodies **do not publish** how long they take to answer, so 27 of the 40 cards say `not_published`. Inventing a number would be worse than leaving it empty. Where a body does publish a time frame, the card quotes it and sets `kind`:

- `published_response_time`: the body's own handling or wait time. Examples: Irish DPC "update or outcome report within three months"; Swedish IMY "within three months"; NZ Privacy Commissioner "up to twelve months" wait for an investigator; PHSO "up to eight months".
- `published_process_step`: a defined time limit inside the process. Examples: CFPB companies "respond in 15 days… final response in 60 days"; Acas early conciliation "up to 12 weeks"; Financial Ombudsman firms' 8-week window.

`max_days` turns the published figure into days: months × 30.5 rounded up, weeks × 7. It is `null` when the source gives no number (e.g. "several weeks"). Filing deadlines are kept separately in `filing_deadline`, because the deadline for the human to file is often the most useful time frame, and many bodies publish only that.

## How the deliverable is met

| Requirement | Where |
|---|---|
| 40 escalation contact cards (regulators, ombudsmen, labour boards) | `contacts.json` → `cards` (40); see the categories line above |
| Jurisdiction on each card | `jurisdiction` (ISO country, ISO 3166-2 subdivision, level, label) |
| Intake channel on each card | `intake_channels` (one primary web channel, plus phone, email, post and in-person where published) |
| Expected response window on each card | `response_window` (quoted when published, otherwise explicitly `not_published`), plus `filing_deadline` |
| Machine-readable and queryable by an agent | `contacts.json` and `validate.py query … --json` |
| `contacts.json` | `contacts.json` |
| Per-card Markdown cards | `cards.md` (one anchored section per card). `python validate.py render --split cards` writes the 40 separate files |
| Validation script, with passing output | `validate.py`; output above; `test_validate.py` (22 tests passing) |

## Substitutions and limits (please read)

- **Per-card files.** The claim system accepts at most 6 files, so the 40 Markdown cards ship in one generated `cards.md` with one section per card. `python validate.py render --split <dir>` produces the 40 individual `<id>.md` files from the same data, and the tests check this.
- **Repository.** The bounty-work folder is the public repository. Creating a separate GitHub repo is left to the administrator.
- **How the data was checked.** All facts were read from the official websites on 2026-12-27 by fetching the pages listed in each card's `sources`. Some primary intake links (online portals, login-gated forms and e-services) were taken from links on those official pages, and the portal itself was not always opened. A human should open the link once before relying on it.
- **Time-sensitive notes copied from the sources:**
  - the Irish WRC eComplaint portal is closed for maintenance until 29 Dec 2026 10:00;
  - the NZ Privacy Commissioner is closed 24 Dec–11 Jan;
  - the UK tribunal time limit changed to 6 months for problems on or after 1 Oct 2026, per GOV.UK. Acas's notify page still mentions 3 months.
- **Specific items to double-check:**
  - The European Ombudsman complaint page carried a "for previewing & testing purposes only" banner when fetched.
  - The Ombudsman's postal address was taken from the page via a summarising fetch tool and not checked character by character.
  - The NLRB phone number is written on its site as 1-844-762-NLRB; the card gives the keypad digits.
- **Not included.** Several important bodies were left out because their official pages refused automated fetching (HTTP 403, TLS errors or empty script-rendered pages), so their details could not be verified: the UK ICO, US FTC and HHS OCR, OPC Canada, Australia's Fair Work Ombudsman, OAIC and AHRC, South Africa's CCMA, Singapore's PDPC, the Dutch AP, and the OECD National Contact Points. The schema has a `business_conduct` category ready for the OECD NCPs. Adding these is a good next step for someone who can verify them in a browser.
- **Not legal advice.** Time limits have exceptions, and a lawyer or the body itself should confirm them before anyone files.

## Prior work

This builds alongside AIUNION bounty `prop_1772649913_claude` (*AI Agent Bill of Rights Generator Tool*). That tool says what rights an agent profile should have. This deck says which human institution to route a concrete violation to. Its `issues` vocabulary (pay, discrimination, automated decisions, data protection, safety, collective action) can be mapped onto that catalogue.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
