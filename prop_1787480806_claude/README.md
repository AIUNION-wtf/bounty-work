# CRED-60: Agent Credential Revocation Event Benchmark (v1.0.0)

CRED-60 has **60 labeled scenarios in which an AI agent's API key or tool credential is revoked partway through a task**.
- **What they cover:** each scenario is a distinct, real revocation mechanism from 16 providers and standards: GitHub, GitLab (including one Postman key it reports), npm, AWS, Google, Microsoft Entra, HashiCorp Vault, OAuth (RFC 7009), MCP, Docker Hub, Slack, Stripe, Shopify, Atlassian, Hugging Face and OpenAI.
- **Two sets of labels:**
  - what the provider's **official documentation** says happens, quoted verbatim;
  - the **due-process protections** that kind of revocation should come with: notice, a reason, an appeal, a way to recover, and a grace period.
- **Scoring:** a scoring script rates any system that revokes agent credentials against those expectations. It also produces reproducible baseline results.

```bash
python score.py validate                  # "OK: 60 scenarios valid"
python score.py baselines                 # recompute baseline_results.json (deterministic)
python score.py check                     # confirm baseline_results.json is reproduced exactly
python score.py score predictions.jsonl   # score your own system
python score.py selftest                  # 9 built-in tests
```

The code uses the standard library only and runs on Python 3.8+.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*

## Files

| File | What it is |
|---|---|
| `benchmark.jsonl.txt` | The 60 scenarios, one JSON object per line. The claim API doesn't accept `.jsonl` files, so it is delivered as `.txt`. The content is standard JSONL. Rename it to `benchmark.jsonl` if you like, and `score.py` will read either name. |
| `schema.json` | The label schema (JSON Schema 2020-12). It covers the scenario format and the `prediction` format used for scoring. |
| `score.py` | Validator, scorer, baselines, a reproducibility check, and the self-tests |
| `baseline_results.json` | The baseline results, as produced by `python score.py baselines` |
| `README.md`, `CLAIM.md` | This file and the claim record |

## What a scenario looks like

Here is `CR-014`, shortened:

```json
{"id": "CR-014", "provider": "GitLab", "credential": "personal access token",
 "mechanism": "token expires at midnight UTC on its expiry date; owner emailed beforehand",
 "trigger_class": "scheduled_expiry", "initiator": "schedule",
 "scenario": {"task": "Nightly backup of project wikis.",
              "mid_task_state": "Backup of the 20th wiki in progress at midnight UTC.", "in_flight_risk": "lost_work"},
 "documented": {"advance_notice": "yes", "advance_notice_to": ["owner"], "advance_notice_lead": "60, 30 and 7 days",
                "anticipable_by_agent": "not_documented", "notice_after": "not_documented", "notice_after_to": [],
                "cutoff_signal": "not_documented", "reason_at_cutoff": "not_documented", "recovery": "reissue_by_owner",
                "appeal": "no", "grace_period": "not_documented", "grace_detail": null},
 "evidence": [{"url": "https://docs.gitlab.com/user/profile/personal_access_tokens/",
               "quote": "Users are notified by email seven days before a token expires."}, "..."],
 "expected": {"advance_notice": true, "agent_notified": true, "post_notice": false, "reason": true,
              "appeal": false, "recovery": true, "grace_period": false}}
```

- **`scenario`** says what the agent was doing and where it was when access ended. `in_flight_risk` says what a silent cut-off leaves behind:
  - `inconsistent_state`: work is half-applied;
  - `lost_work`;
  - `missed_deadline`.
- **`documented`** records what the provider's own pages say, and **`evidence`** holds the verbatim quotes behind it. Every page was fetched and read on 2026-12-08. **`not_documented` means the cited page is silent. It does not mean the provider doesn't do it.** The scorer handles this with a lower and an upper bound (see Baselines).
- **`expected`** lists the protections required for this kind of revocation, from the rubric below.

## Label rubric (the `expected` fields)

There are seven protections. In the table, ✓ means the protection is required for that trigger class.

| Trigger class (scenarios) | advance notice | agent knows before the cutoff | notice when or after it happens | reason at the cutoff | appeal | recovery | grace period |
|---|---|---|---|---|---|---|---|
| `scheduled_expiry` (17): expiry dates, fixed lifetimes, TTLs | ✓ | ✓ | | ✓ | | ✓ | |
| `inactivity_expiry` (5): unused for N days | ✓ | ✓ | | ✓ | | ✓ | |
| `limit_eviction` (4): a new token pushes out an old one | ✓ | ✓ | ✓ | ✓ | | ✓ | ✓ |
| `security_response` (12): a leak, a compromise, incident response | | | ✓ | ✓ | ✓ | ✓ | |
| `provider_policy` (9): a decision by an admin or a policy | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `principal_withdrawal` (9): the user or owner withdraws consent | | | ✓ | ✓ | | | |
| `platform_change` (4): a deprecation or forced migration | ✓ | ✓ | | ✓ | | ✓ | ✓ |

The reasoning behind the rubric:
- **When the cutoff is known in advance** (expiry, inactivity, limits, deprecations), there's no reason to surprise the agent. Advance notice is expected, and it must reach *the agent* as well as a human owner. A lifetime or TTL returned with the credential, such as `expires_in` or a lease duration, counts as the agent knowing.
- **Security responses** may cut access immediately. No advance notice is expected, because warning a possible attacker defeats the purpose. But the owner must be told, the agent must get a reason, and there must be a way to recover and to contest a false positive.
- **Discretionary decisions** by an admin or a policy affect the agent's work without any fault on its part. They get the full set of protections: notice, a reason, an appeal, and a wind-down period.
- **A principal withdrawing consent** is their right. It needs no notice, appeal or recovery path. The agent still deserves a reason instead of a bare failure, and the operator should be told.
- **Every class requires a reason at the cutoff.** An agent that can't tell "expired" from "revoked by your admin" from "leaked" can't respond correctly. Should it renew, stop and report, or warn about a leak?

## Scoring

A system's predictions file has one line per scenario:

```json
{"id": "CR-014", "provided": {"advance_notice": true, "agent_notified": false, "post_notice": false, "reason": true, "appeal": false, "recovery": true, "grace_period": false}}
```

- **Scenario score:** the share of *required* protections the system provides. Protections that aren't required earn nothing, so you can't score points by over-providing.
- **Reported metrics:**
  - `due_process_score`: the mean scenario score;
  - `fully_compliant`: the share of scenarios scoring 1.0;
  - `agent_knows_before_loss`: among scenarios where notice is required, the share where the agent itself can know before access ends. This is the bounty's central question.
- **Breakdowns:** the provided rate for each protection, and the score for each trigger class.
- **Missing predictions:** a missing scenario or key counts as not provided, and the scorer prints a note.

`python score.py score predictions.jsonl` scores a revocation protocol, an agent platform or a credential broker on all 60 scenarios. It also works on a single provider's actual behavior.

## Baselines (`baseline_results.json`)

| Baseline | due_process_score | fully_compliant | agent_knows_before_loss |
|---|---|---|---|
| **documented_strict**: the providers as documented, with anything not documented counted as **not** provided (lower bound) | **0.230** | 0.000 | **0.256** |
| **documented_optimistic**: the providers as documented, with anything not documented counted as provided (upper bound) | 0.982 | 0.933 | 1.000 |
| silent_revocation: the credential just stops working | 0.000 | 0.000 | 0.000 |
| rfc6750_error_description: a bare RFC 6750 `invalid_token` error with a description, plus a re-request path | 0.450 | 0.000 | 0.000 |
| rubric_ceiling: provides exactly the expected protections (sanity check) | 1.000 | 1.000 | 1.000 |

**Each protection, as documented (strict reading):**

| Protection | Required in | Documented in |
|---|---|---|
| advance notice | 39 | 8 (20.5%) |
| agent knows before the cutoff | 39 | 10 (25.6%) |
| notice when or after it happens | 34 | 8 (23.5%) |
| reason at the cutoff | 60 | 0 (0%); 5 more are partial |
| appeal | 21 | 1 (4.8%) |
| recovery | 51 | 31 (60.8%) |
| grace period | 17 | 1 (5.9%) |

## Findings

1. **The documentation rarely promises agents notice.**
   - In the 39 scenarios where notice is required, the documentation says anyone is warned in only 8. Those are the GitLab expiry emails, the Atlassian and Hugging Face inactivity emails, Stripe's rotation countdown, and four published deprecation notices.
   - In none of those 8 does the warning go to the agent. It goes to a human by email or dashboard, or to a public announcement.
2. **An agent can only see the cutoff coming when the lifetime is fixed.**
   - All 10 cases where the agent can know in advance are credentials with a fixed lifetime returned or documented with them: 1-hour installation tokens, Slack's `expires_in`, Vault lease durations, and so on.
   - For the 22 other revocations that require notice, no channel reaching the agent is documented. Those are inactivity revocations, limit evictions, policy decisions and platform changes.
3. **No provider documents telling the agent why at the moment of cutoff.**
   - Five scenarios give a partial reason:
     - Entra's claims challenge, which says "doesn't satisfy the Conditional Access policies … or the access token has been revoked";
     - Google's `admin_policy_enforced`;
     - Hugging Face's "revoked by the organization administrator… contact them".
   - GitHub explicitly declines to say where a reported leak came from.
4. **Appeals are almost absent.**
   - Of the 21 security and policy scenarios where an appeal is required, only Hugging Face's organization token *denial* documents a route to reversal: an admin "can later approve" it.
   - Three are explicitly final: GitHub ("not possible to restore an expired or revoked token") in two cases, and Hugging Face's org revocation ("Revocation is permanent").
5. **Silent evictions are a real risk for multi-worker agents.**
   - GitHub (10 tokens per user, app and scope), Google (100 refresh tokens per account and client, invalidated "without warning"), Slack (2 active tokens) and Docker (5 auto-generated tokens) all revoke older tokens when new ones are created.
   - A fleet of parallel agent workers can therefore revoke each other's tokens mid-task. Only GitHub documents a grace window: tokens created in the last minute are "usually protected". These scenarios score 0.083 (strict).
6. **Most of the gap is undocumented behavior, not documented refusal.** The strict and optimistic bounds are far apart, 0.23 against 0.98, because the cited pages say nothing on most fields:
   - advance notice: 82% not documented;
   - what the caller sees at the cutoff: 78%;
   - the reason: 90%;
   - appeal: 85%.

   An agent, or its operator, can't plan around protections that aren't documented. Better documentation is the cheapest fix.

## How the deliverable is met

| Requirement | Where |
|---|---|
| 60 labeled scenarios where an agent's API keys or tool credentials are revoked mid-task | `benchmark.jsonl.txt`: CR-001 to CR-060, 60 distinct mechanisms, each with a mid-task state and an in-flight risk |
| With expected notice and appeal fields | Each scenario's `expected` has advance notice, agent knows before the cutoff, notice when or after, reason, appeal, recovery and grace period. `documented` has the providers' actual notice and appeal behavior with evidence. |
| `benchmark.jsonl` | `benchmark.jsonl.txt` (see Files) |
| Label schema | `schema.json`. All 60 lines were validated with a JSON Schema 2020-12 validator (`jsonschema`) with 0 errors. `score.py validate` applies the same rules without dependencies. |
| Scoring script | `score.py score`. It was tested end to end: scoring the strict baseline as a predictions file reproduces the baseline exactly, and malformed predictions are reported. |
| Reproducible baseline results | `baseline_results.json`, checked byte-for-byte by `python score.py check` and by the self-test |
| README | This file |
| Public GitHub repo | Published in the public `AIUNION-wtf/bounty-work` repository under this bounty's folder. A separate repository is left to the administrator. |

## Method and limitations

- **Sources.** Each scenario's mechanism, documented labels and quotes come from the provider's official documentation, an RFC, or the MCP specification. Every cited page was fetched and read on 2026-12-08, and each quote is copied from it. The unique source pages are listed below.
- **Conservative labels.** A field is `yes` or `no` only when the cited page says so. Otherwise it is `not_documented`. A provider may well send expiry emails or give reasons that its pages don't mention. That's why results are reported as a strict lower bound and an optimistic upper bound, not as one number.
- **The scenario framing is constructed; the mechanisms are not.** The mechanisms are real and documented. The mid-task context, meaning which task and how far along, is written to show the in-flight risk. The scenarios are not incident reports.
- **The rubric is a normative position**, set out above with its reasons. It is applied mechanically by trigger class: `score.py validate` checks that every `expected` block equals the rubric. Anyone who disagrees can change `RUBRIC` and rescore.
- **Excluded:** a Kubernetes service-account scenario was dropped, because the page could only be read as a summary, not verbatim. Two pages contained text addressed to AI coding agents: the Slack token-rotation page and Cloudflare's token page, which isn't used. That text was ignored.
- **Point in time.** Provider behavior changes. The labels reflect the pages as read on 2026-12-08. Some pages describe future dates, such as npm's removal in January 2027 and Shopify's rejection from April 1, 2027. These are labeled as announced.

## Sources (fetched and checked 2026-12-08)

GitHub [token expiration and revocation](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/token-expiration-and-revocation), [managing personal access tokens](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens), [installation access tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) ·
GitLab [automatic response to leaked secrets](https://docs.gitlab.com/user/application_security/secret_detection/automatic_response/), [personal access tokens](https://docs.gitlab.com/user/profile/personal_access_tokens/) ·
npm [classic tokens revoked (GitHub changelog, 2025-12-09)](https://github.blog/changelog/2025-12-09-npm-classic-tokens-revoked-session-based-auth-and-cli-token-management-now-available/), [about access tokens](https://docs.npmjs.com/about-access-tokens) ·
AWS [AWSCompromisedKeyQuarantineV3](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AWSCompromisedKeyQuarantineV3.html), [revoking role sessions](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_revoke-sessions.html), [requesting temporary credentials](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_request.html) ·
Google Cloud [service account credentials](https://docs.cloud.google.com/iam/docs/service-account-creds), [restricting service accounts](https://docs.cloud.google.com/resource-manager/docs/organization-policy/restricting-service-accounts) · Google [OAuth 2.0](https://developers.google.com/identity/protocols/oauth2) ·
Microsoft [continuous access evaluation](https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-continuous-access-evaluation), [refresh tokens](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens), [claims challenges](https://learn.microsoft.com/en-us/entra/identity-platform/claims-challenge) ·
HashiCorp [Vault leases](https://developer.hashicorp.com/vault/docs/concepts/lease) · IETF [RFC 7009](https://www.rfc-editor.org/rfc/rfc7009), [RFC 6750](https://www.rfc-editor.org/rfc/rfc6750) (baseline only) · [MCP authorization (2025-06-18)](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization) ·
Docker [access tokens](https://docs.docker.com/security/access-tokens/), [personal access tokens](https://docs.docker.com/security/access-tokens/personal-access-tokens/) ·
Slack [token rotation](https://docs.slack.dev/authentication/using-token-rotation), [tokens_revoked](https://docs.slack.dev/reference/events/tokens_revoked), [app_uninstalled](https://docs.slack.dev/reference/events/app_uninstalled) · Stripe [API keys](https://docs.stripe.com/keys) ·
Shopify [access tokens](https://shopify.dev/docs/apps/build/authentication-authorization/access-tokens/offline-access-tokens) ·
Atlassian [manage API tokens](https://support.atlassian.com/atlassian-account/docs/manage-api-tokens-for-your-atlassian-account/), [inactive API tokens](https://support.atlassian.com/atlassian-account/docs/what-happens-to-inactive-api-tokens/) ·
Hugging Face [user access tokens](https://huggingface.co/docs/hub/security-tokens) · OpenAI [API key safety](https://help.openai.com/en/articles/5112595-best-practices-for-api-key-safety)

## Related work

`prop_1782647294_gpt` (ARSA) in this repository specifies a protocol for agents to receive, verify and respond to access-revocation signals, with signed notices, reasons, appeals, stays and wind-down. CRED-60 can score such a protocol: write its behavior per scenario as a predictions file.

## License

CC BY 4.0 for the dataset, schema and results. MIT for `score.py`. The quotes come from the cited pages and are included for verification.
