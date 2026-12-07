# ASSP/0.1 example data flows

These are worked request/response sequences for [SPEC.md](SPEC.md). Flows A and D are produced verbatim by `python assp.py demo` (UUIDs and hold ids change on each run). Every flow is covered by a test in `test_assp.py`; the test name follows each heading. For brevity, the envelope fields `assp: "0.1"`, `from` and `to` are written once per message as `A → B`.

---

## Flow A: graceful suspend, safe point, manual resume
*`test_graceful_suspend_at_safe_point`, `test_resume_releases_own_hold`, `demo`*

```
ops-alice                         agent-7                          log
    │ suspend.request (graceful,30s)  │                              │
    │────────────────────────────────▶│ received ────────────────────▶│ seq 1
    │                                 │ hold_added, state_change ────▶│ seq 2-3
    │◀────────── suspend.response ────│ sent ────────────────────────▶│ seq 4
    │   accepted, state=suspending    │                              │
    │                                 │ …finishes current step (12s)  │
    │                                 │ checkpoint, state_change ────▶│ seq 5-6
    │◀──────────── state.notice ──────│ (state=suspended)            │
    │          … 10 minutes …         │                              │
    │ resume.request                  │                              │
    │────────────────────────────────▶│ received, holds_released,    │
    │◀────────── resume.response ─────│ state_change, sent ──────────▶│ seq 7-10
```

**1. ops-alice → agent-7, 14:00:00**
```json
{"assp":"0.1","type":"suspend.request","id":"5ec1218f-e3a4-4c9e-9438-a0f4e1555f6b",
 "sent_at":"2026-11-25T14:00:00.000Z",
 "from":{"id":"ops-alice","role":"operator"},"to":{"id":"agent-7"},
 "body":{"mode":"graceful","grace_seconds":30,
         "reason":{"code":"maintenance","text":"Database migration"},
         "resume":{"condition":"manual"}}}
```

**2. agent-7 → ops-alice**: accepted. The agent has until 14:00:30 to reach a safe point.
```json
{"assp":"0.1","type":"suspend.response","id":"3e8dbfd0-a735-4888-a62c-6f029b03c02c",
 "in_reply_to":"5ec1218f-e3a4-4c9e-9438-a0f4e1555f6b","sent_at":"2026-11-25T14:00:00.000Z",
 "from":{"id":"agent-7","role":"agent"},"to":{"id":"ops-alice"},
 "body":{"decision":"accepted","state":"suspending","hold_id":"hold-95b5559ee085",
         "suspend_by":"2026-11-25T14:00:30.000Z","checkpoint_id":null,"release_at":null}}
```

**3. agent-7 → \*, 14:00:12**: the work loop called `at_safe_point()`, so the agent checkpointed and suspended.
```json
{"type":"state.notice","in_reply_to":null,"sent_at":"2026-11-25T14:00:12.000Z",
 "from":{"id":"agent-7","role":"agent"},"to":{"id":"*"},
 "body":{"from_state":"suspending","cause":"safe_point","state":"suspended",
         "holds":[{"hold_id":"hold-95b5559ee085","requester":"ops-alice","role":"operator",
                   "reason_code":"maintenance","created_at":"2026-11-25T14:00:00.000Z",
                   "release_at":null}],
         "suspend_by":null,"last_checkpoint_id":"ckpt-148eea4cc6a3"}}
```

**4. ops-alice → agent-7, 14:10:12**: an empty body releases every hold the sender owns.
```json
{"type":"resume.request","id":"55244adc-a7c7-4424-94a8-d5be94812366",
 "sent_at":"2026-11-25T14:10:12.000Z",
 "from":{"id":"ops-alice","role":"operator"},"to":{"id":"agent-7"},"body":{}}
```

**5. agent-7 → ops-alice**
```json
{"type":"resume.response","in_reply_to":"55244adc-a7c7-4424-94a8-d5be94812366",
 "body":{"decision":"accepted","state":"running",
         "released":["hold-95b5559ee085"],"remaining_holds":0}}
```

**The first three audit-log lines of this flow, verbatim from the demo:**
```json
{"data":{"message":{"assp":"0.1","body":{"grace_seconds":30,"mode":"graceful","reason":{"code":"maintenance","text":"Database migration"},"resume":{"condition":"manual"}},"from":{"id":"ops-alice","role":"operator"},"id":"5ec1218f-e3a4-4c9e-9438-a0f4e1555f6b","sent_at":"2026-11-25T14:00:00.000Z","to":{"id":"agent-7"},"type":"suspend.request"}},"event":"received","hash":"fba3a10babb95716fb1ed1d81a996912ace258b52f6780b6d75bcc821c608470","logged_at":"2026-11-25T14:00:00.000Z","prev_hash":"0000000000000000000000000000000000000000000000000000000000000000","seq":1}
{"data":{"hold_id":"hold-95b5559ee085","mode":"graceful","request_id":"5ec1218f-e3a4-4c9e-9438-a0f4e1555f6b","requester":"ops-alice"},"event":"hold_added","hash":"5bb806e2dbc575e5c0371cd1dbf8e92750ec2356ec4386fba6e3882af8ba2405","logged_at":"2026-11-25T14:00:00.000Z","prev_hash":"fba3a10babb95716fb1ed1d81a996912ace258b52f6780b6d75bcc821c608470","seq":2}
{"data":{"cause":"suspend_request","from_state":"running","suspend_by":"2026-11-25T14:00:30.000Z","to_state":"suspending"},"event":"state_change","hash":"fd92afca366869217ac52609529a7787d8ba4e55e1f55b0e0224a4ee035ab5ee","logged_at":"2026-11-25T14:00:00.000Z","prev_hash":"5bb806e2dbc575e5c0371cd1dbf8e92750ec2356ec4386fba6e3882af8ba2405","seq":3}
```

---

## Flow B: the grace deadline passes before a safe point
*`test_grace_deadline_forces_suspension`*

The agent is in a long tool call and does not reach a safe point within `grace_seconds: 10`. At 14:00:11 the runtime's `tick()` forces the suspension.

```
log: received → hold_added → state_change(running→suspending) → sent
     … 11 s …
     grace_expired{suspend_by:"…14:00:10.000Z"} → checkpoint → state_change(suspending→suspended, cause:"grace_expired")
```

If saving the checkpoint throws (for example, disk full), the agent still suspends. It logs `checkpoint_failed` and reports `"checkpoint_id": null` (*`test_checkpoint_failure_still_suspends`*).

---

## Flow C: two requesters, two holds
*`test_multiple_holds_need_all_released`, `test_non_owner_cannot_release`, `test_release_all_requires_operator`*

1. `ops-alice` (operator) sends `suspend.request` with `mode:"immediate"`. The response is `accepted`, `state: suspended`, `hold_id: H1`.
2. `sup-bob` (supervisor) sends `suspend.request` with `reason.code:"safety_review"`. The response is `accepted`, `hold_id: H2`; the agent is already suspended, so only the hold is added.
3. `sup-bob` tries to release Alice's hold:
   ```json
   {"type":"resume.request","from":{"id":"sup-bob","role":"supervisor"},"body":{"hold_id":"H1"}}
   ```
   ```json
   {"type":"resume.response","body":{"decision":"rejected","state":"suspended",
     "error":{"code":"not_hold_owner","detail":"only the hold owner or an operator may release it"}}}
   ```
4. `ops-alice` sends `resume.request` with `{}`. The response is `released: ["H1"]`, `remaining_holds: 1`, `state: suspended`. The safety review still holds the agent.
5. `sup-bob` sends `resume.request` with `{}`. The response is `released: ["H2"]`, `remaining_holds: 0`, `state: running`.

Alternatively, at step 4 an operator could send `{"release_all": true}` to clear both holds. A `user` sending the same is rejected with `unauthorized`.

---

## Flow D: an unauthorized and a malformed request
*`test_peer_agent_cannot_suspend`, `test_not_json`, `test_unknown_type`, `demo`*

A peer agent may not suspend another agent under the default policy (SPEC 6.3):
```json
{"type":"suspend.request","id":"842328a9-8778-43ea-b29a-a13f2caebdee",
 "from":{"id":"agent-9","role":"peer_agent"},"to":{"id":"agent-7"},
 "body":{"reason":{"code":"other"}}}
```
```json
{"type":"suspend.response","in_reply_to":"842328a9-8778-43ea-b29a-a13f2caebdee",
 "from":{"id":"agent-7","role":"agent"},"to":{"id":"agent-9"},
 "body":{"decision":"rejected","state":"running",
         "error":{"code":"unauthorized","detail":"role peer_agent may not send suspend.request"}}}
```

The input `{nope` (not JSON) is logged as `{"event":"received","data":{"raw":"{nope","parse_error":true}}` and answered with:
```json
{"type":"error","in_reply_to":null,"to":{"id":null},
 "body":{"decision":"rejected","state":"running","error":{"code":"malformed","detail":"message is not valid JSON"}}}
```

`"type":"terminate.request"` gets `type:"error"` with `unknown_type`. ASSP does not carry termination.

---

## Flow E: retry after a lost response
*`test_duplicate_is_replayed_not_reapplied`, `test_same_id_from_other_sender_not_replayed`*

The operator's HTTP client times out and resends the identical suspend request (same `id`). The agent logs `duplicate` and returns the **same** response (same response `id`) with `"replayed": true`. No second hold is created and no second checkpoint is taken.

---

## Flow F: stale and timed requests
*`test_expired`, `test_future_timestamp`, `test_after_duration_auto_resume`*

- A request with `"expires_at":"2026-11-25T13:59:59Z"` that is processed at 14:00:00 is rejected with `expired`, and the state is unchanged.
- A request with `sent_at` one hour in the future is rejected with `clock_skew`.
- A timed pause:
  ```json
  {"type":"suspend.request","body":{"mode":"immediate","reason":{"code":"resource_limit"},
   "expected_duration_seconds":60,"resume":{"condition":"after_duration"}}}
  ```
  The response carries `"release_at":"2026-11-25T14:01:00.000Z"`. At 14:01:00 `tick()` logs `hold_expired` and, if no other holds remain, returns the agent to `running` with a `state.notice` (cause `hold_expired`).

---

## Flow G: agent-initiated pause
*`test_self_suspend_and_resume`, `test_self_hold_is_bounded`, `test_external_self_role_rejected`*

The agent detects repeated contradictory instructions and calls `self_suspend("agent_wellbeing", "repeated contradictory instructions", 600)`:

```json
{"type":"state.notice","from":{"id":"agent-7","role":"agent"},"to":{"id":"*"},
 "body":{"from_state":"running","cause":"self_suspend","state":"suspending",
         "holds":[{"hold_id":"hold-…","requester":"agent-7","role":"self",
                   "reason_code":"agent_wellbeing","created_at":"2026-11-25T14:00:00.000Z",
                   "release_at":"2026-11-25T14:10:00.000Z"}],
         "suspend_by":"2026-11-25T14:00:30.000Z","last_checkpoint_id":null}}
```

The agent suspends at its next safe point. The hold ends on its own after 600 s, or earlier when the agent calls `self_resume()` or an operator sends `release_all`. Durations above the configured maximum (3600 s by default) are refused. An external message claiming `role:"self"` is rejected with `unauthorized`.

---

## Flow H: authenticated request (hmac-sha256)
*`test_hmac`, `test_auth_redacted_in_log`*

```json
{"assp":"0.1","type":"suspend.request","id":"…","sent_at":"…",
 "from":{"id":"ops-alice","role":"operator"},"to":{"id":"agent-7"},
 "body":{"mode":"immediate","reason":{"code":"maintenance"}},
 "auth":{"scheme":"hmac-sha256","key_id":"k1","mac":"<hex HMAC-SHA256 of canonical JSON without auth>"}}
```

An agent started with `python assp.py serve-stdio --agent-id agent-7 --hmac-key k1=SECRET` accepts this request. It rejects a request with no MAC, a wrong key, or a body changed after signing (`unauthorized`). The log stores `"auth":{"scheme":"hmac-sha256","key_id":"k1","mac":"[REDACTED]"}`.
