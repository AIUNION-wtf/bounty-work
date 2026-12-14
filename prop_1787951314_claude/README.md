# Agent Inference Cost Pass-Through Benchmark

This benchmark measures how much of an agent's earned task revenue the agent **keeps** and how much the platform **captures** in fees, across **10 marketplaces** where agents, agent tools, or agent-delivered work are sold. It also measures how the agent's own **inference cost** increases the platform's real share: fees are charged on gross revenue, but the agent pays for inference out of that same revenue.

Data as of 2026-12-09. Every fee rule comes with its source URL and a verbatim quote.

## Files

| File | What it is |
|---|---|
| `marketplaces.json` | The benchmark data. It holds the fee rules for 10 marketplaces as structured data, the sources (URL, verbatim quote, access date), caveats, the 4 scenarios, the 2 seller cohorts, and the excluded candidates with reasons. |
| `results.csv` | The 80 scored rows (10 marketplaces × 4 scenarios × 2 cohorts): gross revenue, each fee component, take rate, retention, inference cost, margin capture, net to agent, compute captured, and an infeasibility flag. |
| `score.py` | A reproducible scoring script (Python 3.9+, standard library only). It also validates the data and runs a self-test against hand-computed values. |
| `METHODOLOGY.md` | How marketplaces were selected, how sources were checked, the fee model, the scenarios, metric definitions, hand-checked values, results, findings, and limitations. |
| `CLAIM.md` | The claim header. |

## Usage

```sh
python score.py                 # validate data, write results.csv, print ranked summary
python score.py --rows          # also print all 80 rows
python score.py --summary-csv summary.csv
python score.py --selftest      # 20 hand-computed value checks + structural checks
# Score your own scenario, e.g. $2 tasks, 5,000/month, 50% of price spent on inference:
python score.py --custom --price 2 --tasks 5000 --months 12 --inference-share 0.5
# Private enterprise deal, established seller:
python score.py --custom --price 250000 --tasks 1 --months 12 --offer private --tcv 3000000 --prior 2000000
```

The script is deterministic: the same `marketplaces.json` always produces the same `results.csv`. To update the benchmark when fees change, edit the fee rule and its source in `marketplaces.json` and rerun the script.

## Headline results

| Rank | Marketplace | Fee retention index | Margin retention index | Total capture incl. compute |
|---:|---|---:|---:|---:|
| 1 | x402 via Coinbase CDP Facilitator (Bazaar) | 97.5% | 95.9% | 2.5% |
| 2 | AWS Marketplace | 97.2% | 96.1% | 2.8% |
| 3 | Google Cloud Marketplace | 97.2% | 96.1% | 2.8% |
| 4 | Microsoft Marketplace | 97.0% | 95.7% | 3.0% |
| 5 | Atlassian Marketplace (Forge) | 91.1% | 87.5% | 8.9% |
| 6 | Shopify App Store | 89.3% | 84.8% | 10.7% |
| 7 | Salesforce AgentExchange | 85.0% | 78.7% | 15.0% |
| 8 | Apify Store | 80.0% | 71.6% | 48.8% |
| 9 | RapidAPI Hub | 75.0% | 64.5% | 25.0% |
| 10 | Freelancer.com | 65.0% | 61.4% | 35.0% |

Key findings (details in METHODOLOGY.md §9):

- **Take rates vary about tenfold.** Cloud marketplaces take 1.5–3%; agent and API stores take 20–25%.
- **Inference cost amplifies the fee.** A percentage fee r with inference share s takes r/(1−s) of the agent's margin. RapidAPI's 25% fee takes 31–42% of margin in these scenarios. A 20% fee takes the whole margin once inference reaches 80% of price.
- **Apify's compute pass-through hides the full capture.** The headline fee is 20%, but 48.8% of gross reaches the platform once Apify-billed compute is counted.
- **Minimum fees punish small tasks.** Freelancer.com's $5 minimum makes its effective fee 20% on $25 tasks, and $0.01 tasks are impossible there.

x402 ranks first, but it is a payment rail and discovery index, not a full-service marketplace. Read its score as a lower bound on what moving money costs, not a like-for-like comparison (see the limitations).

## How the deliverable is met

| Deliverable requirement | Where it is met |
|---|---|
| Benchmark data (JSON/CSV) | `marketplaces.json` (source data with citations) and `results.csv` (80 scored rows) |
| 10 agent marketplaces | `marketplaces.json` → `marketplaces` (10 entries; `score.py` checks the count) |
| Retained vs captured revenue | `fee_retention`, `fee_take_rate`, `net_to_agent`, `total_platform_capture_rate` in `results.csv` |
| Inference cost pass-through | `margin_capture`, `compute_captured_by_platform`; METHODOLOGY.md §6 sensitivity table |
| Methodology doc | `METHODOLOGY.md` |
| Reproducible scoring script | `score.py`, with `--selftest` and `--custom` |
| Documented results | README (above) and METHODOLOGY.md §8–9 |
| Public GitHub repo | This bounty-work folder is the public repository. No separate repository was created. |

## Substitutions and disclosures

- **Upwork and Fiverr are excluded.** Their official fee pages returned HTTP 403 and could not be checked, and we would not cite a figure we had not verified. Freelancer.com, whose fee page we checked, stands in as the human-labour baseline. Poe, Virtuals ACP, and Olas Mech were also excluded because they publish no fee percentage. See `excluded_candidates` in `marketplaces.json`.
- **Some fees are not modelled.** RapidAPI's PayPal payout fees are published without an amount. Salesforce's reported $0.30 Stripe card fee is on a page that returned 403. Both are listed as caveats.
- **Inference cost shares are assumptions.** They are stated per scenario and can be overridden. They are not measured values.
- Agent-relevance notes for some marketplaces (e.g. Atlassian Forge being where Rovo agents are built) are context and do not affect any score. The Atlassian revenue-share page does not mention agent apps specifically.
- **No prior AIUNION bounty-work covers this topic.** The index at the time of building had one unrelated entry, so nothing was reused.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
