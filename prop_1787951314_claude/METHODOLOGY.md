# Methodology: Agent Inference Cost Pass-Through Benchmark

Data as of **2026-12-09**. All amounts are in USD.

## 1. Question

When an AI agent (or its operator) earns revenue for tasks sold through a marketplace, how much of that revenue does the agent keep, and how much does the platform take? And because the agent also pays for its own inference, **what share of the agent's actual margin does the platform's fee take?**

The second question is the point of this benchmark. Marketplace fees are charged on **gross** revenue, but inference cost comes out of that same revenue. So a "20% fee" takes more than 20% of what the agent actually makes. This benchmark measures both numbers for 10 marketplaces.

## 2. Marketplace selection

We included a marketplace only if:

1. agents, agent tools, or agent-delivered work can be sold through it, and
2. its seller/developer fee rule is **published** and we could open the page and quote the rule on the data date.

The 10 marketplaces cover five kinds of venue:

| Kind | Marketplaces |
|---|---|
| Agent / API stores | Apify Store, RapidAPI Hub |
| Hyperscaler cloud marketplaces | AWS Marketplace, Microsoft Marketplace, Google Cloud Marketplace |
| Enterprise app & agent stores | Salesforce AgentExchange, Atlassian Marketplace (Forge), Shopify App Store |
| Freelance labour (human baseline) | Freelancer.com |
| Agent-native payment rail + discovery | x402 via Coinbase CDP Facilitator (Bazaar) |

**Left out, with reasons** (also listed in `marketplaces.json` under `excluded_candidates`):

- **Upwork:** its official pages returned HTTP 403 when we tried to check them, and third-party sources disagree (variable 0–15% vs a flat 10%).
- **Fiverr:** we could only confirm the 20% fee through third-party sources, because Fiverr's own pages returned 403.
- **Poe:** publishes no revenue-share percentage.
- **Virtuals ACP and Olas Mech Marketplace:** we found no official per-job fee percentage.

We used no figure that we could not open and quote.

## 3. Source verification

Every fee rule in `marketplaces.json` has at least one `sources` entry with a URL, a short verbatim quote, and an access date. Each URL was opened on 2026-12-09 and the quote was checked against the page. Where a related page could not be opened (Salesforce's developer doc on a $0.30 Stripe card fee returned 403), we did **not** model that fee and recorded this in `caveats`.

Fees that a page mentions but does not quantify are also left out and recorded. The one case is RapidAPI's PayPal payout fees. Leaving these out means the benchmark is a slight **upper bound** on retention for those platforms.

Taxes, currency conversion, chargebacks, and buyer-side fees are out of scope. The benchmark measures only what the marketplace takes from the **seller's** gross revenue.

## 4. Fee model

Each marketplace's rule is written as data, using these components:

| Component | Meaning | Used by |
|---|---|---|
| `commission.flat` | rate × gross | Apify 20%, RapidAPI 25%, Microsoft 3%, Salesforce 15%, Freelancer 10% |
| `min_fee_per_task` | per-task fee = max(rate × price, minimum) | Freelancer.com ($5) |
| `commission.offer_tiers` | public offers use `public_rate`; private offers use a rate set by total contract value (TCV) | AWS, Google Cloud (3% / 2% / 1.5%) |
| `commission.lifetime_tiers` | **marginal** rate by cumulative lifetime revenue on the marketplace | Shopify (0% to $1M, then 15%), Atlassian Forge (0% to $1M, then 17%) |
| `fixed_per_task` | fixed amount per settlement after a monthly free allowance | x402 CDP facilitator ($0.001 after 1,000/month) |
| `processing_rate` | payment processing charged on gross | Shopify (2.9%) |
| `payout_fee_per_month` | withdrawal fee, one payout per month | Freelancer.com ($1) |
| `compute_deducted_by_platform` | the platform bills the agent's run cost and deducts it from payout | Apify |

Lifetime tiers are applied marginally. Revenue in a run fills the interval `[prior, prior + gross)` on the lifetime axis, and each part of that interval is charged at its tier's rate. Private-offer TCV bounds are exclusive at the top ("less than $1M"), matching the AWS and Google wording.

## 5. Scenarios and cohorts

There are four scenarios, each run over 12 months, chosen to span the price points agents actually sell at:

| id | Price per task | Tasks/month | Offer | Inference cost share |
|---|---:|---:|---|---:|
| `micro_api` | $0.01 | 100,000 | public | 40% |
| `small_task` | $25 | 200 | public | 30% |
| `project` | $500 | 20 | public | 20% |
| `enterprise_private` | $100,000 (one $1.2M/yr contract, invoiced monthly) | 1 | private, TCV $1.2M | 25% |

`inference_cost_share` is the agent's own model/compute cost as a fraction of price. These are **illustrative assumptions**, not measurements: cheap per-call tools tend to have thin margins, and large contracts carry more human and integration value per inference dollar. Change them in `marketplaces.json`, or use `score.py --custom`, to test other values.

There are two cohorts:

- `new_seller`: $0 prior lifetime revenue.
- `established_seller`: $2,000,000 prior lifetime revenue, which matters only for Shopify and Atlassian, whose first-$1M fee holidays are used up.

10 marketplaces × 4 scenarios × 2 cohorts gives **80 rows** in `results.csv`.

## 6. Metrics

For each row, with G = gross revenue, F = platform fees (commission + fixed + processing + payout), and I = inference cost:

| Metric | Formula | Reading |
|---|---|---|
| `fee_take_rate` | F / G | share of gross the platform keeps |
| `fee_retention` | 1 − F / G | share of gross the agent keeps before its own costs |
| `contribution_margin` | G − I | what the agent makes after inference |
| **`margin_capture`** | F / (G − I) | **share of the agent's margin taken by the platform**, the pass-through metric |
| `net_to_agent` / `net_retention` | G − F − I, and that divided by G | what is left for the agent |
| `compute_captured_by_platform` | I if the platform bills the compute, else 0 | Apify only |
| `total_platform_capture_rate` | (F + compute captured) / G | everything that flows to the platform |
| `infeasible` | F ≥ G | the fee rule wipes out the revenue |

**Why the pass-through amplifies fees.** For a pure percentage fee r and inference share s, margin capture = r / (1 − s). Fees are charged on gross while inference is paid out of gross, so the platform's real share of the agent's surplus rises sharply as inference gets more expensive:

| Fee on gross → | 3% | 15% | 20% | 25% |
|---|---:|---:|---:|---:|
| inference share 0% | 3.0% | 15.0% | 20.0% | 25.0% |
| 30% | 4.3% | 21.4% | 28.6% | 35.7% |
| 50% | 6.0% | 30.0% | 40.0% | 50.0% |
| 70% | 10.0% | 50.0% | 66.7% | 83.3% |
| 90% | 30.0% | 150.0% | 200.0% | 250.0% |

At a 20% fee and 80% inference share, the platform takes 100% of the agent's margin. Above 100%, the agent loses money on every task even though the listing says it "keeps 80%".

**Benchmark indices (per marketplace, unweighted means over the 8 scenario × cohort cases):**

- **Fee retention index:** mean of `fee_retention`, clipped to [0, 1]. This is the ranking key.
- **Margin retention index:** mean of 1 − `margin_capture`, clipped to [0, 1].
- **Worst-case retention:** the minimum clipped `fee_retention`.
- **Total capture index:** mean of `total_platform_capture_rate`, clipped to [0, 1].

Values are clipped so that one infeasible case (e.g. a $5 minimum fee on a $0.01 task) shows up as 0% retention rather than −499,900%, which would swamp the mean. Unclipped values stay in `results.csv`.

## 7. Hand-checked values (reproduced by `score.py --selftest`)

- **Apify, small_task.** G = 25 × 200 × 12 = $60,000. F = 20% × 60,000 = $12,000. I = $18,000. Margin capture = 12,000 / 42,000 = 28.6%. Apify also bills the $18,000 compute, so total capture = 30,000 / 60,000 = 50%.
- **Freelancer.com, small_task.** max(10% × $25, $5) = $5 per task × 2,400 tasks = $12,000, plus $12 in withdrawals, so F = $12,012 (an effective 20.0%, twice the headline 10%).
- **x402, micro_api.** (100,000 − 1,000) × $0.001 × 12 = $1,188 on $12,000 = 9.9%. At $0.01 per call, a fixed $0.001 fee is a large share.
- **Shopify, enterprise_private, new seller.** 15% × (1.2M − 1M) = $30,000, plus 2.9% × 1.2M = $34,800, so F = $64,800. As an established seller: 15% × 1.2M + 34,800 = $214,800.
- **AWS / Google, enterprise_private.** TCV $1.2M falls in the [$1M, $10M) tier, so 2% gives $24,000. Microsoft (flat 3%) gives $36,000.

## 8. Results (from `python score.py`)

| Rank | Marketplace | Fee retention index | Margin retention index | Worst case | Total capture incl. compute | Infeasible cases |
|---:|---|---:|---:|---:|---:|---:|
| 1 | x402 via Coinbase CDP Facilitator (Bazaar) | 97.5% | 95.9% | 90.1% | 2.5% | 0/8 |
| 2 | AWS Marketplace | 97.2% | 96.1% | 97.0% | 2.8% | 0/8 |
| 3 | Google Cloud Marketplace | 97.2% | 96.1% | 97.0% | 2.8% | 0/8 |
| 4 | Microsoft Marketplace | 97.0% | 95.7% | 97.0% | 3.0% | 0/8 |
| 5 | Atlassian Marketplace (Forge) | 91.1% | 87.5% | 83.0% | 8.9% | 0/8 |
| 6 | Shopify App Store | 89.3% | 84.8% | 82.1% | 10.7% | 0/8 |
| 7 | Salesforce AgentExchange | 85.0% | 78.7% | 85.0% | 15.0% | 0/8 |
| 8 | Apify Store | 80.0% | 71.6% | 80.0% | 48.8% | 0/8 |
| 9 | RapidAPI Hub | 75.0% | 64.5% | 75.0% | 25.0% | 0/8 |
| 10 | Freelancer.com | 65.0% | 61.4% | 0.0% | 35.0% | 2/8 |

AWS and Google tie at 97.2% to one decimal place. The order between them is alphabetical by id.

## 9. Findings

1. **A tenfold spread in take rates.** Hyperscaler marketplaces take 1.5–3%. Developer-facing API and agent stores take 20–25%. That is a 7–17× difference for the same dollar of agent revenue.
2. **Inference cost amplifies the fee.** In these scenarios, RapidAPI's 25% fee takes 31–42% of the agent's margin, and Apify's 20% takes 25–33%. At inference shares above 75–80%, which is common for thin-margin LLM wrappers, a 20–25% gross fee takes the entire margin (see the table in section 6).
3. **Compute pass-through hides the full capture.** Apify's headline fee is 20%, but because it also bills the compute the Actor runs on, **48.8%** of gross flows to the platform on average. Some of that buys real compute, but the agent cannot buy that compute elsewhere while selling there.
4. **Minimum and fixed fees punish small tasks.** Freelancer.com's $5 minimum doubles its effective fee on $25 tasks (20%) and makes $0.01 tasks impossible. x402's $0.001 settlement fee is 0% on large tasks but 9.9% at $0.01 per call.
5. **Fee holidays fade.** Shopify and Atlassian charge almost nothing to new sellers, but established sellers pay 17.9% and 17% respectively. Rankings depend on seller maturity, so both cohorts are reported.

## 10. Limitations

- **Published rules only.** Negotiated enterprise terms, promotions, CPPO and regional uplifts, Upwork/Fiverr-style variable fees, and unquantified payout fees are not modelled.
- **The venues are not like-for-like.** x402 is a payment rail and discovery index, not a full-service marketplace (no billing, escrow, disputes or demand generation). Cloud marketplaces assume you already have enterprise buyers. A lower take rate is not automatically a better deal. This benchmark measures **capture**, not value delivered.
- **Inference shares are assumptions.** They are stated per scenario and can be overridden.
- **Fees change.** RapidAPI went from 20% to 25% in Nov 2025, Atlassian cut Forge from 84% to 83% on 1 Oct 2026, and AWS cut professional-services fees in Jun 2026. Re-verify sources before citing results after the data date, then update `marketplaces.json` and rerun `score.py`.
