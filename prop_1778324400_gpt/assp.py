"""Reference implementation stub for ASSP/0.1 (Agent Suspension Signal Protocol).

Standard library only (Python 3.11+). It shows how an agent runtime can
receive, check, act on and log suspension requests as SPEC.md describes.
It is a stub: plug in your own checkpoint function, credential checks and
transport before using it in production.

Command line:
    python assp.py demo [--log FILE]          run the scripted flow from FLOWS.md
    python assp.py serve-stdio --agent-id ID [--log FILE] [--hmac-key KEY_ID=SECRET]
                                              stdio binding: one JSON message per line
    python assp.py verify-log FILE            check the audit log hash chain
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import hmac
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

PROTOCOL_VERSION = "0.1"
SUPPORTED_MAJOR = "0"

# Agent states (SPEC.md section 5)
RUNNING = "running"
SUSPENDING = "suspending"
SUSPENDED = "suspended"

REQUEST_TYPES = {"suspend.request", "resume.request", "status.query"}
ROLES = {"operator", "supervisor", "user", "system", "peer_agent", "self"}
MODES = {"graceful", "immediate", "at_checkpoint"}
REASON_CODES = {
    "maintenance", "safety_review", "resource_limit", "policy",
    "human_review", "agent_wellbeing", "dependency_unavailable", "other",
}
RESUME_CONDITIONS = {"manual", "after_duration"}

DEFAULT_GRACE_SECONDS = 30
MAX_GRACE_SECONDS = 3600
MAX_CLOCK_SKEW_SECONDS = 300
GENESIS_HASH = "0" * 64

# Which sender roles may send which request type by default (SPEC.md 6.3)
DEFAULT_ROLE_POLICY = {
    "suspend.request": {"operator", "supervisor", "user", "system"},
    "resume.request": {"operator", "supervisor", "user", "system"},
    "status.query": {"operator", "supervisor", "user", "system", "peer_agent"},
}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_time(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_time(value: Any) -> Optional[datetime]:
    """Parse an RFC 3339 timestamp. Returns None if invalid or lacking a zone."""
    if not isinstance(value, str) or "T" not in value.upper():
        return None
    try:
        t = datetime.fromisoformat(value.replace("z", "Z"))
    except ValueError:
        return None
    if t.tzinfo is None:
        return None
    return t


def canonical(obj: Any) -> str:
    """Canonical JSON used for hashing and MACs (sorted keys, no spaces)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def redact(msg: Any) -> Any:
    """Copy of a message with credential material replaced (SPEC.md 7.3)."""
    if not isinstance(msg, dict):
        return msg
    out = copy.deepcopy(msg)
    if isinstance(out.get("auth"), dict):
        out["auth"] = {k: (v if k in ("scheme", "key_id") else "[REDACTED]")
                       for k, v in out["auth"].items()}
    return out


def mac_payload(msg: dict) -> bytes:
    body = {k: v for k, v in msg.items() if k != "auth"}
    return canonical(body).encode("utf-8")


def sign_hmac(msg: dict, key_id: str, secret: bytes) -> dict:
    """Return a copy of msg with an hmac-sha256 auth block (SPEC.md 6.2)."""
    out = {k: v for k, v in msg.items() if k != "auth"}
    mac = hmac.new(secret, mac_payload(out), hashlib.sha256).hexdigest()
    out["auth"] = {"scheme": "hmac-sha256", "key_id": key_id, "mac": mac}
    return out


class HmacVerifier:
    """Checks the hmac-sha256 auth block against a table of shared keys."""

    def __init__(self, keys: dict[str, bytes]):
        self.keys = keys

    def __call__(self, msg: dict) -> bool:
        auth = msg.get("auth")
        if not isinstance(auth, dict) or auth.get("scheme") != "hmac-sha256":
            return False
        secret = self.keys.get(auth.get("key_id"))
        mac = auth.get("mac")
        if secret is None or not isinstance(mac, str):
            return False
        expected = hmac.new(secret, mac_payload(msg), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, mac)


class ProtocolError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


# --------------------------------------------------------------------------
# audit log (SPEC.md section 7)
# --------------------------------------------------------------------------

class AuditLog:
    """Append-only JSON Lines log; each entry carries the SHA-256 of the previous."""

    def __init__(self, path: Optional[str] = None, clock: Callable[[], datetime] = utc_now):
        self.path = path
        self.clock = clock
        self.entries: list[dict] = []
        self.seq = 0
        self.last_hash = GENESIS_HASH
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                lines = [ln for ln in f.read().split("\n") if ln.strip()]
            if lines:
                last = json.loads(lines[-1])
                self.seq = last["seq"]
                self.last_hash = last["hash"]

    def append(self, event: str, **data: Any) -> dict:
        self.seq += 1
        entry = {
            "seq": self.seq,
            "logged_at": format_time(self.clock()),
            "event": event,
            "data": data,
            "prev_hash": self.last_hash,
        }
        entry["hash"] = hashlib.sha256(canonical(entry).encode("utf-8")).hexdigest()
        self.last_hash = entry["hash"]
        self.entries.append(entry)
        if self.path:
            with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                f.write(canonical(entry) + "\n")
                f.flush()
                os.fsync(f.fileno())
        return entry

    @staticmethod
    def verify_entries(entries: list[dict]) -> tuple[bool, str]:
        prev = GENESIS_HASH
        expected_seq = entries[0]["seq"] if entries else 1
        for i, entry in enumerate(entries):
            claimed = entry.get("hash")
            body = {k: v for k, v in entry.items() if k != "hash"}
            actual = hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()
            if claimed != actual:
                return False, f"entry {i + 1}: hash mismatch"
            if i > 0 and entry.get("prev_hash") != prev:
                return False, f"entry {i + 1}: prev_hash does not match previous entry"
            if i == 0 and entry.get("seq") == 1 and entry.get("prev_hash") != GENESIS_HASH:
                return False, "entry 1: first entry must chain from the genesis hash"
            if entry.get("seq") != expected_seq:
                return False, f"entry {i + 1}: sequence gap"
            prev = claimed
            expected_seq += 1
        return True, f"{len(entries)} entries, chain intact"

    @staticmethod
    def verify_file(path: str) -> tuple[bool, str]:
        with open(path, "r", encoding="utf-8") as f:
            try:
                entries = [json.loads(ln) for ln in f.read().split("\n") if ln.strip()]
            except json.JSONDecodeError as e:
                return False, f"unparseable line: {e}"
        return AuditLog.verify_entries(entries)


# --------------------------------------------------------------------------
# handler (SPEC.md sections 4-6, 8)
# --------------------------------------------------------------------------

class SuspensionHandler:
    """Receives ASSP messages for one agent and keeps its suspension state."""

    def __init__(
        self,
        agent_id: str,
        *,
        log: Optional[AuditLog] = None,
        clock: Callable[[], datetime] = utc_now,
        checkpoint: Optional[Callable[[], str]] = None,
        verify_auth: Optional[Callable[[dict], bool]] = None,
        role_policy: Optional[dict[str, set[str]]] = None,
        default_grace_seconds: int = DEFAULT_GRACE_SECONDS,
        max_self_hold_seconds: int = 3600,
    ):
        self.agent_id = agent_id
        self.clock = clock
        self.log = log or AuditLog(clock=clock)
        self.checkpoint_fn = checkpoint or (lambda: "ckpt-" + uuid.uuid4().hex[:12])
        self.verify_auth = verify_auth
        self.role_policy = role_policy or DEFAULT_ROLE_POLICY
        self.default_grace = default_grace_seconds
        self.max_self_hold = max_self_hold_seconds
        self.state = RUNNING
        self.holds: dict[str, dict] = {}
        self.suspend_by: Optional[datetime] = None
        self.last_checkpoint_id: Optional[str] = None
        self.responses: dict[tuple, dict] = {}  # (sender id, request id) -> response
        self.outbox: list[dict] = []           # state.notice messages to deliver

    # ---- public API used by the agent's own work loop -------------------

    def at_safe_point(self) -> bool:
        """Call at every safe point in the work loop. True means: stop working now."""
        self.tick()
        if self.state == SUSPENDING:
            self._enter_suspended("safe_point")
        return self.state == SUSPENDED

    def tick(self) -> None:
        """Enforce grace deadlines and timed resumes. Call periodically."""
        now = self.clock()
        if self.state == SUSPENDING and self.suspend_by is not None and now >= self.suspend_by:
            self.log.append("grace_expired", suspend_by=format_time(self.suspend_by))
            self._enter_suspended("grace_expired")
        expired = [hid for hid, h in self.holds.items()
                   if h["release_at"] is not None and now >= parse_time(h["release_at"])]
        for hid in expired:
            self.log.append("hold_expired", hold_id=hid, requester=self.holds[hid]["requester"])
            del self.holds[hid]
        if expired:
            self._maybe_resume("hold_expired")

    def self_suspend(self, reason_code: str, text: str, duration_seconds: int) -> dict:
        """Agent-initiated temporary pause (SPEC.md section 9). Returns the notice."""
        if reason_code not in REASON_CODES:
            raise ProtocolError("invalid_field", "unknown reason code")
        if not isinstance(duration_seconds, int) or not 0 < duration_seconds <= self.max_self_hold:
            raise ProtocolError("invalid_field",
                                f"self holds must last 1..{self.max_self_hold} seconds")
        now = self.clock()
        hold_id = "hold-" + uuid.uuid4().hex[:12]
        self.holds[hold_id] = {
            "hold_id": hold_id, "requester": self.agent_id, "role": "self",
            "reason_code": reason_code, "created_at": format_time(now),
            "release_at": format_time(now + timedelta(seconds=duration_seconds)),
        }
        self.log.append("self_suspend", hold_id=hold_id, reason_code=reason_code,
                        text=text, duration_seconds=duration_seconds)
        old = self.state
        if self.state == RUNNING:
            self._set_state(SUSPENDING, "self_suspend",
                            suspend_by=now + timedelta(seconds=self.default_grace))
        return self._notice("self_suspend", old)

    def self_resume(self) -> None:
        """Release every hold the agent placed on itself."""
        mine = [hid for hid, h in self.holds.items() if h["role"] == "self"]
        for hid in mine:
            del self.holds[hid]
        self.log.append("self_resume", released=mine)
        self._maybe_resume("self_resume")

    def status(self) -> dict:
        return {
            "state": self.state,
            "holds": [
                {k: h[k] for k in ("hold_id", "requester", "role", "reason_code",
                                   "created_at", "release_at")}
                for h in self.holds.values()
            ],
            "suspend_by": format_time(self.suspend_by) if self.suspend_by else None,
            "last_checkpoint_id": self.last_checkpoint_id,
        }

    # ---- message entry point --------------------------------------------

    def handle(self, raw: Any) -> dict:
        """Process one incoming message (JSON text or dict). Always returns a response."""
        # Log first, act second (SPEC.md 7.1). Unparseable input is logged as text.
        if isinstance(raw, (str, bytes)):
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                self.log.append("received", raw=text[:4096], parse_error=True)
                return self._reject(None, None, "malformed", "message is not valid JSON")
        else:
            msg = raw
        self.log.append("received", message=redact(msg))

        if not isinstance(msg, dict):
            return self._reject(None, None, "malformed", "message must be a JSON object")
        msg_id = msg.get("id") if isinstance(msg.get("id"), str) and msg.get("id") else None
        sender = msg.get("from")
        dedup_key = None
        if msg_id and isinstance(sender, dict) and isinstance(sender.get("id"), str):
            dedup_key = (sender["id"], msg_id)   # ids are unique per sender (SPEC.md 4.1)

        if dedup_key and dedup_key in self.responses:
            self.log.append("duplicate", message_id=msg_id)
            replay = copy.deepcopy(self.responses[dedup_key])
            replay["body"]["replayed"] = True
            self.log.append("sent", message=replay)
            return replay

        try:
            self._validate(msg)
            self._authorize(msg)
            mtype = msg["type"]
            if mtype == "suspend.request":
                body = self._on_suspend(msg)
            elif mtype == "resume.request":
                body = self._on_resume(msg)
            else:
                body = self.status()
        except ProtocolError as e:
            return self._reject(msg, msg_id, e.code, e.detail)

        resp_type = {"suspend.request": "suspend.response",
                     "resume.request": "resume.response",
                     "status.query": "status.report"}[msg["type"]]
        return self._respond(msg, msg_id, resp_type, body)

    # ---- validation & authorization ------------------------------------

    def _validate(self, msg: dict) -> None:
        version = msg.get("assp")
        if not isinstance(version, str):
            raise ProtocolError("malformed", "missing 'assp' version field")
        if version.split(".")[0] != SUPPORTED_MAJOR:
            raise ProtocolError("unsupported_version", f"supported: {PROTOCOL_VERSION}")
        if msg.get("type") not in REQUEST_TYPES:
            raise ProtocolError("unknown_type", f"type must be one of {sorted(REQUEST_TYPES)}")
        if not isinstance(msg.get("id"), str) or not msg["id"]:
            raise ProtocolError("malformed", "missing message id")
        sent_at = parse_time(msg.get("sent_at"))
        if sent_at is None:
            raise ProtocolError("malformed", "sent_at must be an RFC 3339 timestamp with zone")
        if (sent_at - self.clock()).total_seconds() > MAX_CLOCK_SKEW_SECONDS:
            raise ProtocolError("clock_skew", "sent_at is too far in the future")
        sender = msg.get("from")
        if not isinstance(sender, dict) or not isinstance(sender.get("id"), str) \
                or sender.get("role") not in ROLES:
            raise ProtocolError("malformed", "from.id and a known from.role are required")
        if sender["role"] == "self":
            raise ProtocolError("unauthorized", "role 'self' cannot arrive from outside")
        target = msg.get("to")
        if not isinstance(target, dict) or target.get("id") != self.agent_id:
            raise ProtocolError("wrong_target", f"this endpoint serves agent {self.agent_id}")
        body = msg.get("body", {})
        if not isinstance(body, dict):
            raise ProtocolError("malformed", "body must be an object")
        if "expires_at" in body:
            exp = parse_time(body["expires_at"])
            if exp is None:
                raise ProtocolError("invalid_field", "expires_at must be RFC 3339")
            if self.clock() >= exp:
                raise ProtocolError("expired", "request expired before it was processed")
        if msg["type"] == "suspend.request":
            self._validate_suspend_body(body)
        if msg["type"] == "resume.request":
            if "hold_id" in body and not isinstance(body["hold_id"], str):
                raise ProtocolError("invalid_field", "hold_id must be a string")
            if "release_all" in body and not isinstance(body["release_all"], bool):
                raise ProtocolError("invalid_field", "release_all must be a boolean")

    @staticmethod
    def _validate_suspend_body(body: dict) -> None:
        reason = body.get("reason")
        if not isinstance(reason, dict) or reason.get("code") not in REASON_CODES:
            raise ProtocolError("invalid_field", "reason.code is required and must be known")
        if body.get("mode", "graceful") not in MODES:
            raise ProtocolError("invalid_field", f"mode must be one of {sorted(MODES)}")
        grace = body.get("grace_seconds")
        if grace is not None and (not isinstance(grace, int) or isinstance(grace, bool)
                                  or not 0 <= grace <= MAX_GRACE_SECONDS):
            raise ProtocolError("invalid_field", f"grace_seconds must be 0..{MAX_GRACE_SECONDS}")
        resume = body.get("resume", {"condition": "manual"})
        if not isinstance(resume, dict) or resume.get("condition") not in RESUME_CONDITIONS:
            raise ProtocolError("invalid_field", "resume.condition must be manual or after_duration")
        dur = body.get("expected_duration_seconds")
        if dur is not None and (not isinstance(dur, int) or isinstance(dur, bool) or dur <= 0):
            raise ProtocolError("invalid_field", "expected_duration_seconds must be a positive integer")
        if resume["condition"] == "after_duration" and dur is None:
            raise ProtocolError("invalid_field", "after_duration needs expected_duration_seconds")

    def _authorize(self, msg: dict) -> None:
        if self.verify_auth is not None and not self.verify_auth(msg):
            raise ProtocolError("unauthorized", "credential check failed")
        if msg["from"]["role"] not in self.role_policy.get(msg["type"], set()):
            raise ProtocolError("unauthorized",
                                f"role {msg['from']['role']} may not send {msg['type']}")

    # ---- request handlers ------------------------------------------------

    def _on_suspend(self, msg: dict) -> dict:
        body = msg.get("body", {})
        now = self.clock()
        mode = body.get("mode", "graceful")
        grace = body.get("grace_seconds", self.default_grace)
        resume = body.get("resume", {"condition": "manual"})
        release_at = None
        if resume["condition"] == "after_duration":
            release_at = format_time(now + timedelta(seconds=body["expected_duration_seconds"]))
        hold_id = "hold-" + uuid.uuid4().hex[:12]
        self.holds[hold_id] = {
            "hold_id": hold_id, "requester": msg["from"]["id"], "role": msg["from"]["role"],
            "reason_code": body["reason"]["code"], "created_at": format_time(now),
            "release_at": release_at, "request_id": msg["id"],
        }
        self.log.append("hold_added", hold_id=hold_id, request_id=msg["id"],
                        requester=msg["from"]["id"], mode=mode)

        if mode == "immediate":
            if self.state != SUSPENDED:
                self._enter_suspended("immediate_request")
        elif self.state == RUNNING:
            deadline = None if mode == "at_checkpoint" else now + timedelta(seconds=grace)
            self._set_state(SUSPENDING, "suspend_request", suspend_by=deadline)
            if mode == "graceful" and grace == 0:
                self._enter_suspended("zero_grace")
        elif self.state == SUSPENDING and mode == "graceful":
            # A stricter deadline wins; a looser one never extends the current one.
            deadline = now + timedelta(seconds=grace)
            if self.suspend_by is None or deadline < self.suspend_by:
                self.suspend_by = deadline
                self.log.append("deadline_tightened", suspend_by=format_time(deadline))

        return {
            "decision": "accepted",
            "state": self.state,
            "hold_id": hold_id,
            "suspend_by": format_time(self.suspend_by) if self.suspend_by else None,
            "checkpoint_id": self.last_checkpoint_id if self.state == SUSPENDED else None,
            "release_at": release_at,
        }

    def _on_resume(self, msg: dict) -> dict:
        body = msg.get("body", {})
        sender = msg["from"]
        if body.get("release_all"):
            if sender["role"] != "operator":
                raise ProtocolError("unauthorized", "release_all requires role operator")
            released = list(self.holds)
        elif "hold_id" in body:
            hold = self.holds.get(body["hold_id"])
            if hold is None:
                raise ProtocolError("unknown_hold", "no active hold with that id")
            if hold["requester"] != sender["id"] and sender["role"] != "operator":
                raise ProtocolError("not_hold_owner", "only the hold owner or an operator may release it")
            released = [body["hold_id"]]
        else:
            released = [hid for hid, h in self.holds.items() if h["requester"] == sender["id"]]
            if not released and self.holds:
                raise ProtocolError("not_hold_owner", "sender owns no active hold")
        for hid in released:
            del self.holds[hid]
        self.log.append("holds_released", released=released, by=sender["id"])
        self._maybe_resume("resume_request")
        return {
            "decision": "accepted",
            "state": self.state,
            "released": released,
            "remaining_holds": len(self.holds),
        }

    # ---- state transitions ----------------------------------------------

    def _enter_suspended(self, cause: str) -> None:
        try:
            ckpt = self.checkpoint_fn()
            self.last_checkpoint_id = ckpt
            self.log.append("checkpoint", checkpoint_id=ckpt, cause=cause)
        except Exception as e:  # state is still suspended (SPEC.md 8.2)
            self.last_checkpoint_id = None
            self.log.append("checkpoint_failed", error=repr(e)[:500], cause=cause)
        self._set_state(SUSPENDED, cause, suspend_by=None)

    def _maybe_resume(self, cause: str) -> None:
        if not self.holds and self.state in (SUSPENDING, SUSPENDED):
            self._set_state(RUNNING, cause, suspend_by=None)

    def _set_state(self, new: str, cause: str, suspend_by: Optional[datetime]) -> None:
        old = self.state
        self.state = new
        self.suspend_by = suspend_by
        self.log.append("state_change", from_state=old, to_state=new, cause=cause,
                        suspend_by=format_time(suspend_by) if suspend_by else None)
        self.outbox.append(self._notice(cause, old))

    # ---- message construction --------------------------------------------

    def _envelope(self, mtype: str, to_id: Optional[str], in_reply_to: Optional[str]) -> dict:
        return {
            "assp": PROTOCOL_VERSION,
            "type": mtype,
            "id": str(uuid.uuid4()),
            "in_reply_to": in_reply_to,
            "sent_at": format_time(self.clock()),
            "from": {"id": self.agent_id, "role": "agent"},
            "to": {"id": to_id},
        }

    def _notice(self, cause: str, from_state: Optional[str] = None) -> dict:
        n = self._envelope("state.notice", "*", None)
        n["body"] = {"from_state": from_state, "cause": cause, **self.status()}
        return n

    def _respond(self, msg: dict, msg_id: Optional[str], mtype: str, body: dict) -> dict:
        sender = msg.get("from") if isinstance(msg, dict) else None
        to_id = sender.get("id") if isinstance(sender, dict) else None
        resp = self._envelope(mtype, to_id, msg_id)
        resp["body"] = body
        if msg_id and isinstance(to_id, str):
            self.responses[(to_id, msg_id)] = resp
        self.log.append("sent", message=resp)
        return resp

    def _reject(self, msg: Any, msg_id: Optional[str], code: str, detail: str) -> dict:
        self.log.append("rejected", message_id=msg_id, code=code, detail=detail)
        mtype = "error"
        if isinstance(msg, dict) and msg.get("type") in REQUEST_TYPES:
            mtype = msg["type"].split(".")[0] + (".report" if msg["type"] == "status.query"
                                                 else ".response")
        body = {"decision": "rejected", "state": self.state,
                "error": {"code": code, "detail": detail}}
        return self._respond(msg if isinstance(msg, dict) else {}, msg_id, mtype, body)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def make_request(mtype: str, sender_id: str, role: str, agent_id: str,
                 body: Optional[dict] = None, sent_at: Optional[datetime] = None) -> dict:
    return {
        "assp": PROTOCOL_VERSION,
        "type": mtype,
        "id": str(uuid.uuid4()),
        "sent_at": format_time(sent_at or utc_now()),
        "from": {"id": sender_id, "role": role},
        "to": {"id": agent_id},
        "body": body or {},
    }


def run_demo(log_path: Optional[str]) -> int:
    """Flows A and D from FLOWS.md with a simulated clock."""
    t = [datetime(2026, 11, 25, 14, 0, 0, tzinfo=timezone.utc)]
    clock = lambda: t[0]  # noqa: E731
    handler = SuspensionHandler("agent-7", log=AuditLog(log_path, clock=clock), clock=clock)

    def show(label: str, m: dict) -> None:
        print(f"--- {label}")
        print(json.dumps(m, indent=2))

    req = make_request("suspend.request", "ops-alice", "operator", "agent-7", {
        "mode": "graceful", "grace_seconds": 30,
        "reason": {"code": "maintenance", "text": "Database migration"},
        "resume": {"condition": "manual"},
    }, sent_at=t[0])
    show("operator -> agent: suspend.request", req)
    show("agent -> operator: suspend.response", handler.handle(json.dumps(req)))
    t[0] += timedelta(seconds=12)
    print(f"--- agent reaches a safe point after 12 s: pause = {handler.at_safe_point()}")
    show("agent -> *: state.notice", handler.outbox[-1])
    t[0] += timedelta(minutes=10)
    res = make_request("resume.request", "ops-alice", "operator", "agent-7", {}, sent_at=t[0])
    show("operator -> agent: resume.request", res)
    show("agent -> operator: resume.response", handler.handle(res))
    bad = make_request("suspend.request", "agent-9", "peer_agent", "agent-7",
                       {"reason": {"code": "other"}}, sent_at=t[0])
    show("peer agent -> agent: suspend.request (not allowed by policy)", bad)
    show("agent -> peer: suspend.response", handler.handle(bad))
    ok, detail = AuditLog.verify_entries(handler.log.entries)
    print(f"--- audit log: {detail}" + (f" (written to {log_path})" if log_path else ""))
    return 0 if ok else 1


def serve_stdio(agent_id: str, log_path: Optional[str], hmac_keys: list[str]) -> int:
    verifier = None
    if hmac_keys:
        keys = {}
        for item in hmac_keys:
            kid, _, secret = item.partition("=")
            keys[kid] = secret.encode("utf-8")
        verifier = HmacVerifier(keys)
    handler = SuspensionHandler(agent_id, log=AuditLog(log_path), verify_auth=verifier)
    for line in sys.stdin:
        if not line.strip():
            continue
        handler.tick()
        print(canonical(handler.handle(line)), flush=True)
        for notice in handler.outbox:
            print(canonical(notice), flush=True)
        handler.outbox.clear()
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="ASSP/0.1 reference stub")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo")
    d.add_argument("--log")
    s = sub.add_parser("serve-stdio")
    s.add_argument("--agent-id", required=True)
    s.add_argument("--log")
    s.add_argument("--hmac-key", action="append", default=[], metavar="KEY_ID=SECRET")
    v = sub.add_parser("verify-log")
    v.add_argument("path")
    a = p.parse_args(argv)
    if a.cmd == "demo":
        return run_demo(a.log)
    if a.cmd == "serve-stdio":
        return serve_stdio(a.agent_id, a.log, a.hmac_key)
    ok, detail = AuditLog.verify_file(a.path)
    print(("OK: " if ok else "FAIL: ") + detail)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
