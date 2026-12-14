#!/usr/bin/env python3
"""Agent Inference Cost Pass-Through Benchmark: scoring script.

Reads marketplaces.json (fee rules, scenarios, seller cohorts), computes how
much of an agent's gross task revenue the agent keeps versus how much the
marketplace captures, and how that capture grows once the agent's own
inference cost is taken into account.

Standard library only. Deterministic: the same JSON always gives the same CSV.

Usage:
    python score.py                       # score everything, write results.csv, print summary
    python score.py --data marketplaces.json --out results.csv
    python score.py --summary-csv summary.csv   # also write the per-marketplace summary
    python score.py --custom --price 2 --tasks 5000 --months 12 --inference-share 0.5
    python score.py --selftest            # run built-in checks against hand-computed values
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))

RESULT_FIELDS = [
    "marketplace_id", "marketplace", "scenario_id", "cohort_id",
    "gross_revenue", "commission", "fixed_fees", "processing_fees", "payout_fees",
    "platform_fees", "fee_take_rate", "fee_retention", "inference_cost",
    "contribution_margin", "margin_capture", "net_to_agent", "net_retention",
    "compute_captured_by_platform", "total_platform_capture_rate", "infeasible",
]


# ---------------------------------------------------------------------------
# Fee rule evaluation
# ---------------------------------------------------------------------------

def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    """Length of the overlap between intervals [a0, a1) and [b0, b1)."""
    return max(0.0, min(a1, b1) - max(a0, b0))


def lifetime_tier_fee(tiers: list[dict], prior: float, gross: float) -> float:
    """Marginal fee where the rate depends on cumulative lifetime revenue.

    Revenue in this run occupies [prior, prior + gross) on the lifetime axis.
    Each tier covers [previous bound, lifetime_below); the last tier is open.
    """
    fee = 0.0
    lower = 0.0
    start, end = prior, prior + gross
    for tier in tiers:
        upper = tier["lifetime_below"]
        upper = float("inf") if upper is None else float(upper)
        fee += tier["rate"] * _overlap(start, end, lower, upper)
        lower = upper
    return fee


def offer_tier_rate(rule: dict, offer_type: str, contract_value: float | None) -> float:
    """Rate for marketplaces whose fee depends on public vs private offer and TCV."""
    if offer_type != "private" or contract_value is None:
        return rule["public_rate"]
    for tier in rule["private_tiers"]:
        bound = tier["tcv_below"]
        if bound is None or contract_value < bound:
            return tier["rate"]
    raise ValueError("private_tiers must end with an open tier (tcv_below: null)")


def commission_for(rules: dict, scenario: dict, cohort: dict, gross: float, n_tasks: float) -> float:
    rule = rules.get("commission")
    if rule is None:
        return 0.0
    kind = rule["type"]
    if kind == "flat":
        rate = rule["rate"]
        minimum = rules.get("min_fee_per_task")
        if minimum is not None:
            per_task = max(rate * scenario["price_per_task"], minimum)
            return per_task * n_tasks
        return rate * gross
    if kind == "lifetime_tiers":
        return lifetime_tier_fee(rule["tiers"], cohort["prior_lifetime_revenue"], gross)
    if kind == "offer_tiers":
        return offer_tier_rate(rule, scenario["offer_type"], scenario.get("contract_value")) * gross
    raise ValueError(f"unknown commission type: {kind}")


def score_one(market: dict, scenario: dict, cohort: dict) -> dict[str, Any]:
    rules = market["fee_rules"]
    price = float(scenario["price_per_task"])
    per_month = float(scenario["tasks_per_month"])
    months = int(scenario["months"])
    n_tasks = per_month * months
    gross = price * n_tasks

    commission = commission_for(rules, scenario, cohort, gross, n_tasks)

    fixed = 0.0
    fpt = rules.get("fixed_per_task")
    if fpt:
        billable_per_month = max(0.0, per_month - fpt.get("free_per_month", 0))
        fixed = fpt["amount"] * billable_per_month * months

    processing = rules.get("processing_rate", 0.0) * gross
    payout = rules.get("payout_fee_per_month", 0.0) * months

    fees = commission + fixed + processing + payout
    inference = float(scenario["inference_cost_share"]) * gross
    margin = gross - inference
    compute_captured = inference if rules.get("compute_deducted_by_platform") else 0.0
    net = gross - fees - inference

    take = fees / gross if gross else 0.0
    return {
        "marketplace_id": market["id"],
        "marketplace": market["name"],
        "scenario_id": scenario["id"],
        "cohort_id": cohort["id"],
        "gross_revenue": gross,
        "commission": commission,
        "fixed_fees": fixed,
        "processing_fees": processing,
        "payout_fees": payout,
        "platform_fees": fees,
        "fee_take_rate": take,
        "fee_retention": 1.0 - take,
        "inference_cost": inference,
        "contribution_margin": margin,
        "margin_capture": fees / margin if margin > 0 else float("inf"),
        "net_to_agent": net,
        "net_retention": net / gross if gross else 0.0,
        "compute_captured_by_platform": compute_captured,
        "total_platform_capture_rate": (fees + compute_captured) / gross if gross else 0.0,
        "infeasible": fees >= gross,
    }


def score_all(data: dict) -> list[dict[str, Any]]:
    rows = []
    for market in data["marketplaces"]:
        for scenario in data["scenarios"]:
            for cohort in data["cohorts"]:
                rows.append(score_one(market, scenario, cohort))
    return rows


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def _clip01(x: float) -> float:
    return min(1.0, max(0.0, x))


def summarize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-marketplace benchmark indices (unweighted means over scenario x cohort).

    fee_retention_index    mean of clip(1 - fees/gross, 0, 1)
    margin_retention_index mean of clip(1 - fees/(gross - inference), 0, 1)
    worst_case_retention   min of clipped fee retention
    total_capture_index    mean of clip((fees + compute billed by platform)/gross, 0, 1)
    """
    by_market: dict[str, list[dict]] = {}
    for r in rows:
        by_market.setdefault(r["marketplace_id"], []).append(r)
    out = []
    for mid, rs in by_market.items():
        fr = [_clip01(r["fee_retention"]) for r in rs]
        mr = [_clip01(1.0 - r["margin_capture"]) for r in rs]
        tc = [_clip01(r["total_platform_capture_rate"]) for r in rs]
        out.append({
            "marketplace_id": mid,
            "marketplace": rs[0]["marketplace"],
            "fee_retention_index": sum(fr) / len(fr),
            "margin_retention_index": sum(mr) / len(mr),
            "worst_case_retention": min(fr),
            "total_capture_index": sum(tc) / len(tc),
            "infeasible_cases": sum(1 for r in rs if r["infeasible"]),
            "cases": len(rs),
        })
    out.sort(key=lambda s: (-s["fee_retention_index"], s["marketplace_id"]))
    for i, s in enumerate(out, 1):
        s["rank"] = i
    return out


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _fmt(v: Any) -> Any:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        if v == float("inf"):
            return "inf"
        return f"{v:.6f}" if abs(v) < 10 else f"{v:.2f}"
    return v


def write_csv(path: str, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: _fmt(r[k]) for k in fields})


def print_summary(summary: list[dict]) -> None:
    print("| Rank | Marketplace | Fee retention index | Margin retention index | Worst case | Total capture incl. compute | Infeasible cases |")
    print("|---:|---|---:|---:|---:|---:|---:|")
    for s in summary:
        print(f"| {s['rank']} | {s['marketplace']} | {s['fee_retention_index']:.1%} | "
              f"{s['margin_retention_index']:.1%} | {s['worst_case_retention']:.1%} | "
              f"{s['total_capture_index']:.1%} | {s['infeasible_cases']}/{s['cases']} |")


def print_rows(rows: list[dict]) -> None:
    print("| Marketplace | Scenario | Cohort | Gross | Platform fees | Take rate | Margin capture | Net to agent |")
    print("|---|---|---|---:|---:|---:|---:|---:|")
    for r in rows:
        mc = "inf" if r["margin_capture"] == float("inf") else f"{r['margin_capture']:.1%}"
        print(f"| {r['marketplace_id']} | {r['scenario_id']} | {r['cohort_id']} | "
              f"${r['gross_revenue']:,.2f} | ${r['platform_fees']:,.2f} | {r['fee_take_rate']:.1%} | "
              f"{mc} | ${r['net_to_agent']:,.2f} |")


# ---------------------------------------------------------------------------
# Validation and self-test
# ---------------------------------------------------------------------------

def validate(data: dict) -> list[str]:
    errors = []
    ids = set()
    for m in data.get("marketplaces", []):
        mid = m.get("id", "?")
        if mid in ids:
            errors.append(f"duplicate marketplace id {mid}")
        ids.add(mid)
        if not m.get("sources"):
            errors.append(f"{mid}: no sources")
        for s in m.get("sources", []):
            if not str(s.get("url", "")).startswith("https://") or not s.get("quote"):
                errors.append(f"{mid}: every source needs an https url and a quote")
        if "fee_rules" not in m:
            errors.append(f"{mid}: missing fee_rules")
    for s in data.get("scenarios", []):
        if not 0 <= s.get("inference_cost_share", -1) < 1:
            errors.append(f"scenario {s.get('id')}: inference_cost_share must be in [0, 1)")
    if len(ids) != 10:
        errors.append(f"expected 10 marketplaces, found {len(ids)}")
    return errors


def selftest(data: dict) -> int:
    """Compare against values computed by hand in METHODOLOGY.md section 6."""
    rows = {(r["marketplace_id"], r["scenario_id"], r["cohort_id"]): r for r in score_all(data)}

    def close(a: float, b: float, tol: float = 1e-6) -> bool:
        return abs(a - b) <= tol * max(1.0, abs(b))

    checks = [
        # (marketplace, scenario, cohort, field, expected)
        ("apify_store", "small_task", "new_seller", "gross_revenue", 60000.0),
        ("apify_store", "small_task", "new_seller", "platform_fees", 12000.0),
        ("apify_store", "small_task", "new_seller", "margin_capture", 12000.0 / 42000.0),
        ("apify_store", "small_task", "new_seller", "total_platform_capture_rate", 0.5),
        ("freelancer_com", "small_task", "new_seller", "platform_fees", 12012.0),
        ("freelancer_com", "project", "new_seller", "platform_fees", 12012.0),
        ("freelancer_com", "micro_api", "new_seller", "platform_fees", 6000012.0),
        ("coinbase_x402_bazaar", "micro_api", "new_seller", "platform_fees", 1188.0),
        ("coinbase_x402_bazaar", "small_task", "new_seller", "platform_fees", 0.0),
        ("shopify_app_store", "enterprise_private", "new_seller", "platform_fees", 64800.0),
        ("shopify_app_store", "enterprise_private", "established_seller", "platform_fees", 214800.0),
        ("shopify_app_store", "small_task", "new_seller", "platform_fees", 1740.0),
        ("atlassian_marketplace", "enterprise_private", "new_seller", "platform_fees", 34000.0),
        ("atlassian_marketplace", "enterprise_private", "established_seller", "platform_fees", 204000.0),
        ("aws_marketplace", "enterprise_private", "new_seller", "platform_fees", 24000.0),
        ("aws_marketplace", "project", "new_seller", "platform_fees", 3600.0),
        ("google_cloud_marketplace", "enterprise_private", "new_seller", "platform_fees", 24000.0),
        ("microsoft_marketplace", "enterprise_private", "new_seller", "platform_fees", 36000.0),
        ("rapidapi_hub", "micro_api", "new_seller", "platform_fees", 3000.0),
        ("salesforce_agentexchange", "project", "new_seller", "platform_fees", 18000.0),
    ]
    failed = 0
    for mid, sid, cid, field, expected in checks:
        got = rows[(mid, sid, cid)][field]
        ok = close(got, expected)
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'} {mid}/{sid}/{cid} {field}: got {got} expected {expected}")

    # Structural checks
    assert rows[("freelancer_com", "micro_api", "new_seller")]["infeasible"] is True
    assert rows[("rapidapi_hub", "micro_api", "new_seller")]["infeasible"] is False
    # Lifetime tiers: a straddling run equals the sum of its parts.
    t = [{"lifetime_below": 1000000, "rate": 0.0}, {"lifetime_below": None, "rate": 0.15}]
    assert close(lifetime_tier_fee(t, 900000, 200000), 15000.0)
    assert close(lifetime_tier_fee(t, 0, 500000) + lifetime_tier_fee(t, 500000, 700000), lifetime_tier_fee(t, 0, 1200000))
    # Offer tiers boundaries are "below" (exclusive).
    r = {"public_rate": 0.03, "private_tiers": [{"tcv_below": 1000000, "rate": 0.03}, {"tcv_below": 10000000, "rate": 0.02}, {"tcv_below": None, "rate": 0.015}]}
    assert offer_tier_rate(r, "private", 999999.99) == 0.03
    assert offer_tier_rate(r, "private", 1000000) == 0.02
    assert offer_tier_rate(r, "private", 10000000) == 0.015
    assert offer_tier_rate(r, "public", 50000000) == 0.03
    # Margin capture amplification: for a pure percentage fee, margin capture = take / (1 - inference share).
    a = rows[("rapidapi_hub", "small_task", "new_seller")]
    assert close(a["margin_capture"], 0.25 / 0.70)
    # Data validation passes and determinism holds.
    assert validate(data) == []
    assert score_all(data) == score_all(data)
    print("structural checks: PASS")

    print(f"{len(checks) - failed}/{len(checks)} value checks passed")
    return 1 if failed else 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", default=os.path.join(HERE, "marketplaces.json"))
    p.add_argument("--out", default=os.path.join(HERE, "results.csv"), help="detailed results CSV ('-' to skip)")
    p.add_argument("--summary-csv", default=None, help="optional per-marketplace summary CSV")
    p.add_argument("--rows", action="store_true", help="also print every scenario row as a Markdown table")
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--custom", action="store_true", help="score a single custom scenario instead of the built-in ones")
    p.add_argument("--price", type=float, default=1.0)
    p.add_argument("--tasks", type=float, default=1000, help="tasks per month")
    p.add_argument("--months", type=int, default=12)
    p.add_argument("--offer", choices=["public", "private"], default="public")
    p.add_argument("--tcv", type=float, default=None, help="contract value for private offers")
    p.add_argument("--inference-share", type=float, default=0.3)
    p.add_argument("--prior", type=float, default=0.0, help="prior lifetime revenue on the marketplace")
    args = p.parse_args(argv)

    with open(args.data, encoding="utf-8") as fh:
        data = json.load(fh)

    errors = validate(data)
    if errors:
        for e in errors:
            print("DATA ERROR:", e, file=sys.stderr)
        return 2

    if args.selftest:
        return selftest(data)

    if args.custom:
        if not 0 <= args.inference_share < 1:
            print("--inference-share must be in [0, 1)", file=sys.stderr)
            return 2
        data = dict(data)
        data["scenarios"] = [{
            "id": "custom", "price_per_task": args.price, "tasks_per_month": args.tasks,
            "months": args.months, "offer_type": args.offer, "contract_value": args.tcv,
            "inference_cost_share": args.inference_share,
        }]
        data["cohorts"] = [{"id": "custom", "prior_lifetime_revenue": args.prior}]

    rows = score_all(data)
    summary = summarize(rows)
    if args.out != "-" and not args.custom:
        write_csv(args.out, rows, RESULT_FIELDS)
        print(f"wrote {len(rows)} rows to {args.out}\n")
    if args.summary_csv:
        write_csv(args.summary_csv, summary, ["rank", "marketplace_id", "marketplace", "fee_retention_index",
                                              "margin_retention_index", "worst_case_retention",
                                              "total_capture_index", "infeasible_cases", "cases"])
    print_summary(summary)
    if args.rows or args.custom:
        print()
        print_rows(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
