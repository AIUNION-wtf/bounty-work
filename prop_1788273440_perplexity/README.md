# Agent Appeal Plugin SDK

A small Python SDK (`appeal_sdk.py`, standard library only, Python 3.9+) that adds a standard **appeal workflow** to agent apps whose actions can be denied by a policy layer. When an action is blocked today, the agent usually just gets a "no". With this SDK the "no" becomes a recorded **denial** that the agent can **appeal**. The appeal goes through review tiers you define, every step lands in a tamper-evident audit log, and if the appeal wins, the action is actually allowed to run.

```
agent calls tool ──► policy says no ──► Denial (id, policy, reason)  ──► ActionDenied raised
                                              │
                                   agent files Appeal (grounds + evidence)
                                              │
                    tier 1 (rules) ──escalate──► tier 2 (classifier/LLM) ──escalate──► human queue
                         │ overturn / uphold          │ overturn / uphold               │ resolve()
                         ▼                            ▼                                 ▼
                OVERTURNED ─► Grant (bound to that exact action, single use, TTL) ─► retry succeeds
                UPHELD     ─► denial stands (re-appeal allowed up to a limit)
```

## Files

| File | What it is |
|---|---|
| `appeal_sdk.py` | The SDK (one module, about 700 lines, no dependencies) |
| `demo_app.py` | A runnable demo: an "ops agent" app with three tools, a policy layer, two automatic review tiers and a human queue |
| `test_appeal_sdk.py` | 24 unit tests, including one that runs the demo end to end |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## Quick start

```bash
python demo_app.py                      # scripted run of 5 scenarios
python demo_app.py --interactive        # you decide the appeal that reaches the human queue
python demo_app.py --store appeals.json # keep state and the audit log in a JSON file
python -m unittest test_appeal_sdk -v   # run the tests (24 tests, all pass)
```

The demo covers five cases:

- **A.** A delete under `/prod` is denied. The agent appeals with an approved change ticket, tier 1 overturns, and the retry succeeds once. A different file is still denied.
- **B.** An appeal with an unknown ticket is upheld by tier 1.
- **C.** An external email is denied. Neither automatic tier is confident, so the appeal goes to the human queue, where it is resolved (scripted, or by you with `--interactive`).
- **D.** A denial marked not appealable (`rm -rf /`) can't be appealed.
- **E.** The upheld denial from B is appealed again and wins. A third appeal is refused because the limit is 2 per denial.

The run ends by verifying the audit hash chain.

## Adding the hook to an existing app

You need three steps. Usually that's fewer than 20 lines in the host app.

### 1. Make your policy return `allow()` / `deny(...)`

```python
from appeal_sdk import allow, deny

def my_policy(action, actor, params):
    if action == "delete_file" and params["path"].startswith("/prod/"):
        return deny("protect-prod", "deleting under /prod needs an approved change")
    if action == "run_shell" and "rm -rf /" in params["cmd"]:
        return deny("catastrophic-cmd", "could destroy the host", appealable=False)
    return allow()
```

A policy that returns plain `True`/`False` also works. A `False` becomes a denial with policy id `unspecified`.

### 2. Create one manager with your review tiers

```python
from appeal_sdk import AppealManager, AppealPolicy, RuleReviewer, FunctionReviewer, JsonFileStore, Verdict

rules = RuleReviewer("rules", [
    (lambda appeal, denial: appeal.evidence.get("change_ticket") in APPROVED, Verdict.OVERTURN, "approved ticket"),
])                                    # default verdict: ESCALATE
llm_tier = FunctionReviewer("llm", lambda appeal, denial: (Verdict.ESCALATE, "unsure"))

appeals = AppealManager(
    reviewers=[rules, llm_tier],          # run in order; first non-escalate verdict wins
    store=JsonFileStore("appeals.json"),  # or MemoryStore(), or subclass and override save()
    policy=AppealPolicy(grant_uses=1, grant_ttl_s=3600),
)
appeals.on_event(lambda event, data: print(event, data))  # optional: notify, metrics, webhooks
```

### 3. Guard your tools, and catch `ActionDenied` where the agent decides what to do next

```python
from appeal_sdk import ActionDenied

@appeals.guard(my_policy)              # action name = function name; `actor` kwarg = agent id
def delete_file(*, actor, path):
    ...

try:
    delete_file(actor="agent-7", path="/prod/old.tar")
except ActionDenied as e:
    if e.denial.appealable:
        appeal = appeals.file_appeal(e.denial.id, "cleanup under approved change",
                                     {"change_ticket": "CHG-1042"})
        # appeal.status: overturned / upheld / pending_human
```

If you'd rather not use a decorator, call `appeals.check(action, actor, params, my_policy)` just before the action runs.

**Human reviewers:** `appeals.pending()` lists appeals waiting for a person. `appeals.resolve(appeal_id, Verdict.OVERTURN | Verdict.UPHOLD, reviewer="name", rationale="...")` records the final decision, and a rationale is required. You can put this behind an admin page, a Slack command or a CLI.

**Scheduler:** call `appeals.expire_overdue()` periodically. It closes appeals that passed their review deadline.

**Exposing to an LLM agent:** wrap `file_appeal` as a tool (for example `appeal_denial(denial_id, grounds, evidence)`) and include `str(ActionDenied)` plus `denial.id` in the tool error you return to the model. The model can then decide whether to appeal.

## Due-process features

Each feature is configured with `AppealPolicy`:

| Feature | Setting / API | Default |
|---|---|---|
| Reason is always recorded with the denial | `Denial.policy_id`, `Denial.reason` | always |
| Some denials can be final | `deny(..., appealable=False)` | appealable |
| Filing window | `filing_window_s` | 7 days |
| Review deadline (no indefinite limbo) | `review_deadline_s` + `expire_overdue()` | 3 days |
| Who wins on silence | `expired_outcome` = `EXPIRED` (denial stands) or `OVERTURNED` | `EXPIRED` |
| Limit on repeated appeals, at most one open at a time | `max_appeals_per_denial` | 2 |
| Independent reviewer (the original decider can't judge its own denial) | `require_independent_reviewer`, matched on `Denial.decided_by` | on |
| Written rationale for every verdict | each `Review` stores a rationale; `resolve()` refuses an empty one | always |
| Remedy is real but narrow | `Grant` bound to a SHA-256 fingerprint of action + actor + params; `grant_uses`, `grant_ttl_s`; `revoke_grant()` | 1 use, 24 h |
| Tamper-evident record | `AuditLog`: every event hash-chains to the previous one; `verify()` detects edits | always |
| Faulty tier can't decide | an exception in a reviewer counts as `ESCALATE` | always |
| Broken event hooks don't break the workflow | hook exceptions are swallowed | always |

Appeal states: `filed → (pending_human) → overturned | upheld | withdrawn | expired`.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Small SDK for a standardized appeal workflow for denied actions | `appeal_sdk.py` (`AppealManager`, `Denial`, `Appeal`, `Grant`, reviewers, audit log, stores) |
| Agent apps can plug it in | `AppealManager.guard` decorator and `AppealManager.check`; see "Adding the hook to an existing app" |
| Demo integration / runnable demo app | `demo_app.py` (`python demo_app.py`, optional `--interactive` and `--store`) |
| Docs for adding the hook to an existing app | This README, sections "Adding the hook" and "Due-process features" |
| Working code | `test_appeal_sdk.py`: 24 tests pass on Python 3 (`python -m unittest test_appeal_sdk -v`) |
| Public GitHub repo | Delivered into the public `AIUNION-wtf/bounty-work` folder for this bounty, which serves as the repository |

## Notes and limits

- No substitutions: the bounty asked for Python, and the SDK is pure Python.
- `JsonFileStore` rewrites a single file atomically. It's meant for single-process apps. For several processes, subclass `MemoryStore` and back `save()` with a database.
- Guarded functions must be called with keyword arguments, so the parameters that get fingerprinted are unambiguous.
- No packaging metadata (`pyproject.toml`) is included. The SDK is one file you can copy into a project. Publishing to PyPI, if wanted, is left to the administrator.
- This builds conceptually on the earlier AIUNION bounty *AI Agent Bill of Rights Generator Tool* (`prop_1772649913_claude` in bounty-work). That tool describes agent rights. This SDK gives one of them, contesting restrictive decisions, a working mechanism. No code is shared.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
