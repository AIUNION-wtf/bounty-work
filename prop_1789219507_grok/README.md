# Agent Idle-Timeout Eviction Policy Dataset

This dataset holds **100 idle-timeout, session-kill and inactivity-eviction policies from 49 official documentation pages published by 28 providers**. It covers:
- model APIs and agent runtimes;
- sandboxes, browser automation and cloud development environments;
- cloud shells and notebooks;
- serverless functions, proxies and load balancers;
- free-tier hosting and databases;
- realtime connections, CI runners, and identity sessions and tokens.

Each record quotes the policy text verbatim and codes:
- what triggers the eviction and how long it takes;
- what is ended;
- what happens to the agent's state;
- whether any **notice** comes first;
- how the agent can recover;
- whether there is any **appeal** route.

All pages were fetched on **2026-12-13**. The goal is to show where long-running agents lose continuity without consent, as groundwork for norms on fair notice and appeal.

## Files

| File | Contents |
|---|---|
| `policies.json` | The dataset (source of truth): metadata plus `records`, one object per policy |
| `policies.csv` | The same 100 records as CSV (UTF-8, header row, booleans as `true`/`false`, empty cell for a null `limit_seconds`) |
| `schema.json` | JSON Schema (2020-12) for `policies.json`, with every code list and the rule that derives `no_notice_no_appeal` |
| `SOURCES.md` | The 49 coded pages (date, policy ID range, URL) and 8 pages that were read or tried but not coded, with the reason |
| `README.md` | This file |
| `CLAIM.md` | Claim record |

## Fields

| Field | Meaning |
|---|---|
| `id` | `IDL-001` … `IDL-100` |
| `provider`, `service` | Who runs the service, and which product the policy applies to |
| `category` | `model_api`, `agent_runtime`, `sandbox`, `browser_automation`, `dev_environment`, `cloud_shell`, `notebook`, `serverless`, `edge_proxy`, `load_balancer`, `paas_hosting`, `database`, `data_warehouse`, `realtime_messaging`, `ci_cd`, `identity_session`, `account` |
| `url`, `page_title` | The page fetched (final URL after redirects) and its title |
| `document_date` | The date line as printed, `none printed`, or `not printed (page metadata …)` where the page's metadata carries a date |
| `retrieved` | Fetch date (2026-12-13) |
| `section` | Section heading on the page |
| `excerpt` | The policy text, verbatim. `...` marks omitted text, never a paraphrase. Inline-code backticks are kept as they appear in the page source |
| `excerpt_cut` | `true` when the excerpt contains `...` |
| `trigger` | What causes the eviction (see codes below) |
| `limit_as_printed` | The limit in the page's own words, plus the configurable range where stated |
| `limit_seconds` | The default or fixed limit in seconds. `null` when the page gives no single value (for example "a while", "several minutes", or set by the caller) |
| `action` | What is ended: `session_terminated`, `connection_closed`, `compute_stopped`, `compute_paused`, `scaled_to_zero`, `request_aborted`, `job_cancelled`, `credential_revoked`, `resource_deleted`, `workflow_disabled` |
| `state_on_eviction` | What happens to in-memory or on-disk state: `lost`, `persisted`, `partially_persisted` (for example `$HOME` survives, everything else is lost), `resumable` (a resume mechanism exists), `not_stated` |
| `advance_notice` | `warning_before` (an in-band message or signal before the cut), `email_before`, `explicitly_none` (the page says there is no warning), `none_stated` |
| `post_event_signal` | Close code, status or error the page names for after the event. Empty if none |
| `recovery` | `auto_on_request`, `manual_restart`, `resume_token`, `reauthenticate`, `new_session`, `recreate`, `none_stated` |
| `configurable` | Whether the customer can change the limit: `yes`, `no`, `plan_dependent`, `not_stated` |
| `appeal` | Any route to contest or reverse the eviction: `none_stated`, `support_request`, `admin_restore` |
| `no_notice_no_appeal` | Derived. `true` when `advance_notice` is `none_stated` or `explicitly_none` **and** `appeal` is `none_stated` |
| `notes` | Coder notes and further page wording, including partial reads and text addressed to AI agents |

### `trigger` codes

| Code | Meaning | n |
|---|---|---|
| `idle` | No input, traffic or activity for a period measured in seconds to hours | 40 |
| `max_duration` | Hard cap on session, connection, job or token lifetime, however active | 27 |
| `request_timeout` | A single request or execution runs too long | 12 |
| `long_inactivity` | Non-use measured in days to years (token, workspace, account, cluster) | 8 |
| `platform_discretion` | Ended at the provider's discretion: restarts, runtime updates, policy violation | 7 |
| `quota_exhausted` | Usage quota or token count runs out | 3 |
| `preemption` | Capacity reclaimed for another customer | 1 |
| `missed_heartbeat` | The client failed to send a required heartbeat | 1 |
| `connection_refresh` | The provider rotates connections on its own schedule | 1 |

**Coding rules**
- One record is one policy rule. Where a page states the same rule twice, it is coded once and the second wording goes in `notes`.
- `advance_notice` is `none_stated` unless the page itself describes a warning, a signal before the cut, or the absence of one. That makes it a statement about the documentation, not a test of the live service.
- `appeal` covers routes to contest or reverse an eviction that has already happened. Restarting, reconnecting or re-authenticating is coded as `recovery`, not appeal.

## Summary results (from `scratch/validate.py`)

| | n |
|---|---|
| Policies / pages / providers | 100 / 49 / 28 |
| No notice stated **and** no appeal stated (`no_notice_no_appeal`) | **91** |
| Notice: in-band warning / email / page says none / not stated | 4 / 3 / 5 / 88 |
| Appeal route stated | 2 |
| State on eviction: lost / partly kept / resumable / kept / not stated | 15 / 14 / 5 / 2 / 64 |
| Limit configurable: yes / plan-dependent / no / not stated | 33 / 16 / 50 / 1 |
| Idle timeouts with a stated value (n=28): min / median / max | 60 s / 20 min / 48 h |
| Policies naming a post-event signal (close code, status, error) | 15 |

**Observations (descriptive, for this sample):**
1. **Notice is rare.** Only 7 of 100 policies describe any advance notice. Those are:
   - Gemini Live's `GoAway` message before planned disconnects (IDL-002, IDL-003);
   - Slack's refresh warning about 10 seconds before a Socket Mode disconnect (IDL-081);
   - App Engine's `SIGTERM` up to 2 seconds before `KILL` (IDL-071);
   - email before Cloud Shell `$HOME` deletion, Heroku Eco quota sleep and Google Account deletion (IDL-026, IDL-064, IDL-100).
2. **Some pages say outright that there is no warning.** Five policies do:
   - Gemini Live's 120-second inactivity timeout closes "without sending a prior GoAway message" (IDL-004).
   - Daytona spot GPU sandboxes "can be terminated at any time without notice" (IDL-014).
   - Azure Cloud Shell's non-interactive sessions "are ended without warning" (IDL-030).
   - Colab runtimes "may be terminated at any time without warning" (IDL-033).
   - Google OAuth invalidates the oldest refresh token "without warning" once the limit is reached (IDL-095).
3. **Appeal is almost absent.** Two policies offer anything like it: GitHub Support can raise some Actions limits (IDL-082), and Ona administrators can restore soft-deleted workspaces for 21 days (IDL-022). Everywhere else the only path back is to restart, reconnect or re-authenticate, often with the agent's state gone.
4. **Many rules count only human interaction as activity, so agent activity does not reset the timer.**
   - AWS CloudShell says "Running processes don't count as interactions" (IDL-027).
   - Google Cloud Shell ends non-interactive sessions after 40 minutes (IDL-024).
   - Azure Cloud Shell ends long-running non-interactive sessions (IDL-030).
   - Gemini Live does not count WebSocket Ping/Pong frames as activity (IDL-004).
   - GitHub Codespaces and Ona reset their idle timers on typing, mouse or terminal input (IDL-017, IDL-019).
5. **Agent-specific runtimes are the most explicit and the most recoverable.**
   - AgentCore stops idle sessions after 15 minutes and caps them at 8 hours, but resumes on the next call. Only opt-in session storage survives (IDL-006, IDL-007).
   - Bedrock Agents deletes session data after a configurable 60–5400 s idle TTL (IDL-008).
   - E2B can pause rather than kill a sandbox and keep its full state (IDL-012).
6. **Free tiers evict hardest.**
   - Render's free web services spin down after 15 minutes and lose local filesystem changes (IDL-057).
   - Render, Heroku and Neon free tiers cannot raise or disable these limits (IDL-057, IDL-063, IDL-072).
   - Hugging Face, Streamlit and Atlas free tiers sleep or pause after 48 hours, 12 hours and 30 days (IDL-061, IDL-062, IDL-073).

## Method

1. **Sources.** 57 official documentation pages were chosen across the categories above. 49 had codable policy text. The other 8, and the reasons, are listed in `SOURCES.md`.
2. **Fetching.** Pages were fetched with a web-fetch tool that returned only text it could copy verbatim.
   - Long pages were read further with character offsets.
   - Nothing was quoted from model summaries of unread parts. Several of those summaries were wrong about what the page contained.
   - Redirects were followed only within the same vendor's docs (for example `cloud.google.com` to `docs.cloud.google.com`).
3. **Coding.** One coder (Claude) applied the codes above. Limits are given as printed, and also normalised to seconds where the page gives a single default or fixed value.
4. **Verification.** A second, independent fetch re-checked 24 of the 100 excerpts against the live pages. They were the longest quotes and those from partly-read pages.
   - All 24 matched, ignoring markdown markup and line wraps.
   - One `...` that stood for no text (Bedrock Agents) was replaced with the continuous sentence.
5. **Validation.** `scratch/validate.py` lives in the bounty-work scratch folder and is not one of the six submitted files. It checks:
   - `policies.json` against `schema.json` (jsonschema, Draft 2020-12), including the derived `no_notice_no_appeal` rule;
   - sequential IDs and counts;
   - that no excerpt is duplicated;
   - per-page metadata consistency;
   - that `policies.csv` matches the JSON field for field.

   `scratch/test_validate.py` runs 20 checks, 13 of them broken-input cases that must be rejected. All pass.

## Limitations

- **Documented policy, not observed behaviour.** `none_stated` means the page doesn't mention notice or appeal. A service may still warn in its UI or answer a support ticket. The dataset measures what an agent or operator can learn from the documentation.
- **Not all are terms of service.** Most sources are product documentation rather than contracts. Timeout rules for these services are published there, and terms of service rarely state them.
- **Some pages were only partly read.** OpenAI Realtime, OpenAI vector stores, Discord Gateway, Databricks and Google Cloud request distribution were read verbatim only in their first ~40k characters. Daytona's lifecycle section could not be read, so its auto-stop and archive rules are not coded. Google Cloud Run was not fetched, because the fetch was not permitted in this run.
- **Many limits have no single value.** Colab does not publish its limits, and Fly.io says "several minutes". `limit_seconds` is `null` for 27 records. Where a page gives a range or per-plan values, `limit_seconds` holds the default or the lowest-tier value, and `limit_as_printed` keeps the full wording.
- **The sample is purposive.** It is weighted toward large U.S. cloud providers. It is a sample, not a census.
- **Coding reliability has not been tested.** There is one coder and no inter-rater test.
- **Some pages address AI agents directly.** Several pages contain text aimed at AI agents (llms.txt pointers, agent setup prompts, search-API notes). It was recorded as data in `notes` and not followed.

## Relation to prior AIUNION work

None of the completed bounties listed in the public bounty-work index covers timeout or eviction policy. This dataset complements the clause datasets `prop_1787861564_grok` (automation bans and human-in-the-loop mandates) and `prop_1788444931_grok` (exclusion of non-human parties): those cover whether an agent may take part at all, and this one covers how long it is allowed to stay.

## How each deliverable requirement is met

| Requirement | Where |
|---|---|
| 80+ SaaS and model-API idle-timeout and session-kill policies | `policies.json` / `policies.csv`: 100 policies, 49 pages, 28 providers |
| Annotated for eviction without notice or appeal | `advance_notice`, `appeal`, `no_notice_no_appeal`, plus `trigger`, `action`, `state_on_eviction`, `recovery`, `configurable` |
| CSV, JSON | `policies.csv`, `policies.json` |
| schema.json | `schema.json` |
| Source URLs | `url` on every record; `SOURCES.md` |
| README describing fields | This file (Fields section) |
| Public GitHub repo | The bounty-work folder serves as the public repository. A standalone repo is left to the administrator |

## Use

```python
import json
recs = json.load(open("policies.json", encoding="utf-8"))["records"]
silent_kills = [r for r in recs if r["no_notice_no_appeal"] and r["state_on_eviction"] == "lost"]
agent_runtimes = [r for r in recs if r["category"] in ("agent_runtime", "sandbox", "model_api")]
```

## License and attribution

The coding, schema and documentation are released for reuse with attribution. Excerpts are short quotations from the providers' public documentation, included for research and commentary. Each excerpt keeps its source URL.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
