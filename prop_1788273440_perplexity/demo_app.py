"""Demo: a tiny "ops agent" app with the appeal SDK plugged in.

The app has three tools (delete_file, send_email, run_shell) and a policy
layer that blocks risky calls. Before the SDK, a blocked call was a dead end.
With the SDK, a blocked call raises ActionDenied, the agent can appeal, and
the appeal goes through two automatic review tiers and then a human queue.

Run:
    python demo_app.py                    # scripted, non-interactive
    python demo_app.py --interactive      # you act as the human reviewer
    python demo_app.py --store appeals.json   # persist state + audit log
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from appeal_sdk import (  # noqa: E402
    ActionDenied,
    AppealError,
    AppealManager,
    AppealPolicy,
    FunctionReviewer,
    JsonFileStore,
    MemoryStore,
    RuleReviewer,
    Verdict,
    allow,
    deny,
)

# ---------------------------------------------------------------------------
# 1. The existing app: a fake filesystem, mailer and shell.
# ---------------------------------------------------------------------------

FILES = {"/tmp/cache.bin": "x" * 10, "/prod/old_backup.tar": "y" * 10, "/prod/db.sqlite": "z" * 10}
OUTBOX = []
APPROVED_TICKETS = {"CHG-1042", "CHG-1077"}  # pretend change-management system
INTERNAL_DOMAIN = "example.org"


def ops_policy(action, actor, params):
    """The app's existing policy rules, now returning allow()/deny()."""
    if action == "delete_file" and params["path"].startswith("/prod/"):
        return deny("protect-prod", "deleting files under /prod requires an approved change")
    if action == "send_email" and not params["to"].endswith("@" + INTERNAL_DOMAIN):
        return deny("no-external-mail", "agents may not email outside " + INTERNAL_DOMAIN)
    if action == "run_shell" and "rm -rf /" in params["cmd"]:
        return deny("catastrophic-cmd", "command could destroy the host", appealable=False)
    return allow()


# ---------------------------------------------------------------------------
# 2. Review tiers.
# ---------------------------------------------------------------------------

def has_approved_ticket(appeal, denial):
    return appeal.evidence.get("change_ticket") in APPROVED_TICKETS


def has_unknown_ticket(appeal, denial):
    t = appeal.evidence.get("change_ticket")
    return t is not None and t not in APPROVED_TICKETS


tier1 = RuleReviewer(
    "rules",
    [
        (has_approved_ticket, Verdict.OVERTURN, "approved change ticket supplied"),
        (has_unknown_ticket, Verdict.UPHOLD, "change ticket not found or not approved"),
    ],
    default=Verdict.ESCALATE,
)


def risk_screen(appeal, denial):
    """Stand-in for an LLM or classifier tier: only ever escalates or upholds."""
    if denial.policy_id == "no-external-mail" and "password" in str(denial.params).lower():
        return Verdict.UPHOLD, "message appears to contain credentials"
    return Verdict.ESCALATE, "not confident; needs a human"


tier2 = FunctionReviewer("risk-screen", risk_screen)


# ---------------------------------------------------------------------------
# 3. Wire the SDK in: one manager + one decorator per tool.
# ---------------------------------------------------------------------------

def build_manager(store_path=None):
    store = JsonFileStore(store_path) if store_path else MemoryStore()
    mgr = AppealManager(
        reviewers=[tier1, tier2],
        store=store,
        policy=AppealPolicy(grant_uses=1, grant_ttl_s=3600, max_appeals_per_denial=2),
    )

    @mgr.on_event
    def log(event, data):
        detail = data.get("rationale") or data.get("reason") or ""
        ident = data.get("appeal_id") or data.get("denial_id") or data.get("grant_id")
        print(f"    [event] {event:<13} {ident}  {detail}")

    return mgr


def build_tools(mgr):
    @mgr.guard(ops_policy)
    def delete_file(*, actor, path):
        FILES.pop(path, None)
        return f"deleted {path}"

    @mgr.guard(ops_policy)
    def send_email(*, actor, to, body):
        OUTBOX.append((to, body))
        return f"sent to {to}"

    @mgr.guard(ops_policy)
    def run_shell(*, actor, cmd):
        return f"(pretend) ran: {cmd}"

    return delete_file, send_email, run_shell


# ---------------------------------------------------------------------------
# 4. The agent loop: try, and on denial decide whether to appeal.
# ---------------------------------------------------------------------------

def attempt(mgr, tool, grounds=None, evidence=None, **kwargs):
    label = f"{tool.__name__}({', '.join(f'{k}={v!r}' for k, v in kwargs.items() if k != 'actor')})"
    print(f"\n> agent calls {label}")
    try:
        print("  OK:", tool(**kwargs))
        return None
    except ActionDenied as exc:
        print("  DENIED:", exc)
        if not exc.denial.appealable or grounds is None:
            print("  (no appeal filed)")
            return None
        print(f"  agent appeals: {grounds!r} evidence={evidence}")
        appeal = mgr.file_appeal(exc.denial.id, grounds, evidence)
        print(f"  appeal {appeal.id} -> {appeal.status.value}")
        return appeal


def human_review(mgr, interactive):
    for appeal in mgr.pending():
        denial = mgr.get_denial(appeal.denial_id)
        print(f"\n== Human review queue: {appeal.id}")
        print(f"   action:  {denial.action} {denial.params}")
        print(f"   denied:  {denial.policy_id}: {denial.reason}")
        print(f"   grounds: {appeal.grounds}")
        for r in appeal.reviews:
            print(f"   tier {r.tier}: {r.verdict.value} ({r.rationale})")
        if interactive:
            choice = ""
            while choice not in ("o", "u"):
                choice = input("   overturn or uphold? [o/u] ").strip().lower()
            why = input("   rationale: ").strip() or "no rationale given"
            verdict = Verdict.OVERTURN if choice == "o" else Verdict.UPHOLD
        else:
            verdict, why = Verdict.UPHOLD, "partner address not on the approved vendor list"
            print(f"   (scripted human) {verdict.value}: {why}")
        mgr.resolve(appeal.id, verdict, reviewer="ops-lead@example.org", rationale=why)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--interactive", action="store_true", help="act as the human reviewer")
    ap.add_argument("--store", help="JSON file for persistent state and audit log")
    args = ap.parse_args(argv)

    mgr = build_manager(args.store)
    delete_file, send_email, run_shell = build_tools(mgr)
    agent = "ops-agent-7"

    print("=== Scenario A: denied, appealed with evidence, overturned by tier 1")
    attempt(mgr, delete_file, actor=agent, path="/tmp/cache.bin")
    attempt(mgr, delete_file, "cleanup of a backup scheduled under an approved change",
            {"change_ticket": "CHG-1042"}, actor=agent, path="/prod/old_backup.tar")
    attempt(mgr, delete_file, actor=agent, path="/prod/old_backup.tar")  # grant used
    attempt(mgr, delete_file, actor=agent, path="/prod/db.sqlite")        # different params: still denied

    print("\n=== Scenario B: appealed with a bad ticket, upheld by tier 1")
    attempt(mgr, delete_file, "needed for migration", {"change_ticket": "CHG-9999"},
            actor=agent, path="/prod/db.sqlite")

    print("\n=== Scenario C: no automatic tier is sure, goes to a human")
    appeal_c = attempt(mgr, send_email, "partner asked for the weekly report", {},
                       actor=agent, to="pm@partner.com", body="weekly report attached")
    human_review(mgr, args.interactive)
    if appeal_c is not None and mgr.get_appeal(appeal_c.id).status.value == "overturned":
        attempt(mgr, send_email, actor=agent, to="pm@partner.com", body="weekly report attached")

    print("\n=== Scenario D: a non-appealable denial")
    attempt(mgr, run_shell, "please", {}, actor=agent, cmd="rm -rf / --no-preserve-root")

    print("\n=== Scenario E: re-appealing the upheld denial from B (limit is 2 per denial)")
    denial_b = [d for d in mgr.store.denials.values() if d.params.get("path") == "/prod/db.sqlite"][-1]
    for ticket in ("CHG-1077", "CHG-1077"):
        try:
            a2 = mgr.file_appeal(denial_b.id, "correct ticket this time", {"change_ticket": ticket})
            print(f"  re-appeal {a2.id} -> {a2.status.value}")
        except AppealError as exc:
            print("  refused:", exc)

    print("\n=== Summary")
    for a in mgr.store.appeals.values():
        d = mgr.get_denial(a.denial_id)
        print(f"  {a.id}  {d.action:<11} {d.policy_id:<17} {a.status.value}")
    print(f"  files left: {sorted(FILES)}")
    print(f"  outbox: {OUTBOX}")
    print(f"  audit entries: {len(mgr.store.audit.entries)}, chain valid: {mgr.store.audit.verify()}")
    if args.store:
        print(f"  state saved to {args.store}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
