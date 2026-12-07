"""arsa.py - reference implementation of ARSA/0.1, the Agent Revocation Signal API.

ARSA lets an AI agent receive, verify and respond to signals that revoke its
access to tools, credentials, APIs, data, compute or accounts. See SPEC.md.

This file contains:
  * the wire format helpers (canonical JSON, Ed25519 signing, envelope checks),
  * ``Agent``  - the receiving side: verifies signals in the order of SPEC.md
    section 6, tracks each revocation's state, answers with signed acks, files
    appeals, reports completion, and answers ``allowed()`` for its tool layer,
  * ``Issuer`` - the sending side: builds signed signals and verifies the
    agent's signed replies,
  * ``AuditLog`` - the hash-chained JSON Lines log (same format as ASSP/0.1),
  * a CLI and the test suite.

Requires the ``cryptography`` package (Ed25519).   pip install cryptography

    python arsa.py test                       # run the test suite
    python arsa.py vectors samples.json       # run the conformance vectors
    python arsa.py verify samples.json MSG.json [--now 2026-12-06T10:00:00Z]
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
except ImportError:  # pragma: no cover
    sys.exit("arsa.py needs the 'cryptography' package: pip install cryptography")

VERSION = "0.1"
MAX_CLOCK_SKEW = timedelta(seconds=300)
MAX_INT = 2**53 - 1

ISSUER_TYPES = ("revocation.signal", "revocation.amend", "revocation.rescind", "appeal.decision")
AGENT_TYPES = ("revocation.ack", "revocation.appeal", "revocation.complete", "error")
KINDS = ("tool", "credential", "api", "dataset", "network", "compute", "account", "delegation")
REASON_CODES = ("security_incident", "credential_compromise", "policy_violation", "contract_ended",
                "task_complete", "scope_reduction", "cost_limit", "operator_request", "legal_order", "other")
APPEAL_GROUNDS = ("mistaken_identity", "scope_too_broad", "insufficient_notice", "disproportionate",
                  "task_harm", "policy_misapplied", "other")
APPEAL_REMEDIES = ("rescind", "narrow", "postpone")
DECISION_OUTCOMES = ("upheld", "rescinded", "narrowed", "postponed")
COMPLETION_OUTCOMES = ("credential_discarded", "cache_deleted", "data_returned", "data_retained_for_audit",
                       "in_flight_finished", "in_flight_aborted", "handed_off", "not_in_possession")
# Rejections that may mean an attack or a broken trust store: the agent raises an operator alert.
ALERT_CODES = ("unsigned", "unsupported_alg", "unknown_key", "bad_signature", "issuer_mismatch")
DEFAULT_WIND_DOWN_SECONDS = 300

_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})$")
_B64U = re.compile(r"^[A-Za-z0-9_-]*$")


class ArsaError(Exception):
    """A protocol error with one of the codes of SPEC.md section 6.3."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


# --------------------------------------------------------------------------- encoding

def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text: str) -> bytes:
    if not isinstance(text, str) or not _B64U.match(text) or len(text) % 4 == 1:
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def check_wire_safe(value, path: str = "$") -> None:
    """SPEC 4.3: integers only (|n| <= 2^53-1), ASCII member names, no lone surrogates."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, float):
        raise ArsaError("malformed", f"non-integer number at {path}")
    if isinstance(value, int):
        if abs(value) > MAX_INT:
            raise ArsaError("malformed", f"integer out of range at {path}")
        return
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ArsaError("malformed", f"lone surrogate in string at {path}") from None
        return
    if isinstance(value, list):
        for i, v in enumerate(value):
            check_wire_safe(v, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not k.isascii():
                raise ArsaError("malformed", f"non-ASCII member name at {path}")
            check_wire_safe(v, f"{path}.{k}")
        return
    raise ArsaError("malformed", f"unsupported value at {path}")


def canonical(value) -> bytes:
    """RFC 8785 (JCS) output for the ARSA subset of JSON (see check_wire_safe)."""
    check_wire_safe(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def fmt_time(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text, code: str, name: str) -> datetime:
    if not isinstance(text, str) or not _RFC3339.match(text):
        raise ArsaError(code, f"{name} is not an RFC 3339 timestamp with an offset")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ArsaError(code, f"{name} is not a valid date/time") from None


# --------------------------------------------------------------------------- keys and signatures

def test_key(label: str) -> Ed25519PrivateKey:
    """Deterministic TEST-ONLY key: seed = SHA-256("ARSA/0.1 test key: " + label)."""
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(f"ARSA/0.1 test key: {label}".encode()).digest())


def public_key_b64u(key: Ed25519PrivateKey) -> str:
    return b64u(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


def signing_input(msg: dict) -> bytes:
    """Bytes covered by the signature: the canonical message with only sig.value removed."""
    m = dict(msg)
    m["sig"] = {k: v for k, v in (msg.get("sig") or {}).items() if k != "value"}
    return canonical(m)


def sign(msg: dict, key: Ed25519PrivateKey, kid: str) -> dict:
    m = copy.deepcopy(msg)
    m["sig"] = {"alg": "Ed25519", "kid": kid}
    m["sig"]["value"] = b64u(key.sign(signing_input(m)))
    return m


def verify_signature(msg: dict, trust_store: dict, now: datetime | None = None) -> dict:
    """Check msg.sig against trust_store {kid: {..., "public_key", "not_after"?}}; return the entry. SPEC 6.2.

    An entry whose not_after has passed (at `now`) is treated as absent: unknown_key."""
    sig = msg.get("sig")
    if sig is None:
        raise ArsaError("unsigned", "message has no sig member")
    if not isinstance(sig, dict) or not isinstance(sig.get("kid"), str) or not isinstance(sig.get("value"), str):
        raise ArsaError("malformed", "sig must be an object with alg, kid and value")
    if sig.get("alg") != "Ed25519":
        raise ArsaError("unsupported_alg", f"alg {sig.get('alg')!r} is not supported")
    entry = trust_store.get(sig["kid"])
    if entry is None:
        raise ArsaError("unknown_key", f"kid {sig['kid']!r} is not in the trust store")
    if now is not None and entry.get("not_after") and now > parse_time(entry["not_after"], "unknown_key", "not_after"):
        raise ArsaError("unknown_key", f"kid {sig['kid']!r} expired at {entry['not_after']}")
    try:
        pub = Ed25519PublicKey.from_public_bytes(unb64u(entry["public_key"]))
        raw = unb64u(sig["value"])
        if len(raw) != 64:
            raise ValueError("signature must be 64 bytes")
        pub.verify(raw, signing_input(msg))
    except (InvalidSignature, ValueError):
        raise ArsaError("bad_signature", "signature does not verify") from None
    return entry


# --------------------------------------------------------------------------- envelope and bodies

def new_message(mtype: str, sender: str, recipient: str, body: dict, now: datetime,
                msg_id: str | None = None, in_reply_to: str | None = None) -> dict:
    return {"arsa": VERSION, "type": mtype, "id": msg_id or str(uuid.uuid4()), "in_reply_to": in_reply_to,
            "sent_at": fmt_time(now), "from": {"id": sender}, "to": {"id": recipient}, "body": body}


def _nonempty_str(v, limit=256) -> bool:
    return isinstance(v, str) and 0 < len(v) <= limit


def _int_in(v, lo, hi) -> bool:
    return type(v) is int and lo <= v <= hi


def validate_envelope(msg, allowed_types) -> None:
    """SPEC 4.1 / 6.1 steps 1-3."""
    if not isinstance(msg, dict):
        raise ArsaError("malformed", "message is not a JSON object")
    check_wire_safe(msg)
    version = msg.get("arsa")
    if not isinstance(version, str) or not re.match(r"^\d+\.\d+$", version):
        raise ArsaError("malformed", "arsa version missing or not MAJOR.MINOR")
    if version.split(".")[0] != VERSION.split(".")[0]:
        raise ArsaError("unsupported_version", f"version {version} is not supported")
    if not _nonempty_str(msg.get("id"), 128):
        raise ArsaError("malformed", "id must be a string of 1-128 characters")
    for party in ("from", "to"):
        p = msg.get(party)
        if not isinstance(p, dict) or not _nonempty_str(p.get("id")):
            raise ArsaError("malformed", f"{party}.id is required")
    parse_time(msg.get("sent_at"), "malformed", "sent_at")
    if msg.get("in_reply_to") is not None and not _nonempty_str(msg["in_reply_to"], 128):
        raise ArsaError("malformed", "in_reply_to must be null or a message id")
    if not isinstance(msg.get("body", {}), dict):
        raise ArsaError("malformed", "body must be an object")
    if not isinstance(msg.get("type"), str):
        raise ArsaError("malformed", "type is required")
    if msg["type"] not in allowed_types:
        raise ArsaError("unknown_type", f"type {msg['type']!r} is not accepted here")


def _scope(s, name="scope") -> dict:
    if not isinstance(s, dict):
        raise ArsaError("invalid_field", f"{name} must be an object")
    all_ = s.get("all", False)
    res = s.get("resources", [])
    if not isinstance(all_, bool) or not isinstance(res, list):
        raise ArsaError("invalid_field", f"{name}.all must be boolean and {name}.resources a list")
    if all_ and res:
        raise ArsaError("invalid_field", f"{name}: give all=true or resources, not both")
    if not all_ and not res:
        raise ArsaError("invalid_field", f"{name} revokes nothing")
    out = []
    for i, r in enumerate(res):
        if not isinstance(r, dict) or r.get("kind") not in KINDS or not _nonempty_str(r.get("id")):
            raise ArsaError("invalid_field", f"{name}.resources[{i}] needs a known kind and an id")
        actions = r.get("actions", ["*"])
        if not isinstance(actions, list) or not actions or not all(_nonempty_str(a, 64) for a in actions):
            raise ArsaError("invalid_field", f"{name}.resources[{i}].actions must be a non-empty list of strings")
        out.append({"kind": r["kind"], "id": r["id"], "actions": sorted(set(actions))})
    return {"all": all_, "resources": out}


def normalize_signal(b: dict) -> dict:
    """Validate a revocation.signal body (SPEC 5.1) and fill defaults."""
    mode = b.get("mode")
    if mode not in ("graceful", "immediate"):
        raise ArsaError("invalid_field", "mode must be graceful or immediate")
    scope = _scope(b.get("scope"))
    if mode == "graceful":
        effective_at = parse_time(b.get("effective_at"), "invalid_field", "effective_at")
    elif "effective_at" in b:
        raise ArsaError("invalid_field", "immediate revocations take effect on receipt; omit effective_at")
    else:
        effective_at = None
    wd = b.get("wind_down", {})
    if not isinstance(wd, dict):
        raise ArsaError("invalid_field", "wind_down must be an object")
    wind = {"max_seconds": wd.get("max_seconds", DEFAULT_WIND_DOWN_SECONDS),
            "in_flight": wd.get("in_flight", "finish" if mode == "graceful" else "abort"),
            "data": wd.get("data", "delete"),
            "handoff_to": wd.get("handoff_to")}
    if not _int_in(wind["max_seconds"], 0, 86400):
        raise ArsaError("invalid_field", "wind_down.max_seconds must be an integer 0-86400")
    if wind["in_flight"] not in ("finish", "abort") or wind["data"] not in ("delete", "return", "retain_for_audit"):
        raise ArsaError("invalid_field", "wind_down.in_flight or wind_down.data has an unknown value")
    if wind["handoff_to"] is not None and not _nonempty_str(wind["handoff_to"]):
        raise ArsaError("invalid_field", "wind_down.handoff_to must be null or an agent id")
    reason = b.get("reason")
    if not isinstance(reason, dict) or reason.get("code") not in REASON_CODES:
        raise ArsaError("invalid_field", "reason.code is required and must be a registered code")
    if "text" in reason and not isinstance(reason["text"], str):
        raise ArsaError("invalid_field", "reason.text must be a string")
    ap = b.get("appeal", {})
    if not isinstance(ap, dict):
        raise ArsaError("invalid_field", "appeal must be an object")
    appeal = {"allowed": ap.get("allowed", False), "file_within_seconds": ap.get("file_within_seconds", 86400),
              "stays_effect": ap.get("stays_effect", False),
              "decision_within_seconds": ap.get("decision_within_seconds", 259200)}
    if not isinstance(appeal["allowed"], bool) or not isinstance(appeal["stays_effect"], bool):
        raise ArsaError("invalid_field", "appeal.allowed and appeal.stays_effect must be booleans")
    if not _int_in(appeal["file_within_seconds"], 0, 2592000) or not _int_in(appeal["decision_within_seconds"], 1, 2592000):
        raise ArsaError("invalid_field", "appeal windows must be integers within 30 days")
    expires_at = parse_time(b["expires_at"], "invalid_field", "expires_at") if "expires_at" in b else None
    return {"mode": mode, "scope": scope, "effective_at": effective_at, "wind_down": wind,
            "reason": {"code": reason["code"], "text": reason.get("text", "")}, "appeal": appeal,
            "expires_at": expires_at}


def _ref(b) -> str:
    if not _nonempty_str(b.get("ref"), 128):
        raise ArsaError("invalid_field", "ref (the id of the message this refers to) is required")
    return b["ref"]


def normalize_amend(b: dict, need_ref=True) -> dict:
    """revocation.amend body (SPEC 5.2); also the 'amend' member of appeal.decision."""
    out = {"ref": _ref(b) if need_ref else None}
    if "effective_at" in b:
        out["effective_at"] = parse_time(b["effective_at"], "invalid_field", "effective_at")
    if "scope" in b:
        out["scope"] = _scope(b["scope"])
    if "wind_down_max_seconds" in b:
        if not _int_in(b["wind_down_max_seconds"], 0, 86400):
            raise ArsaError("invalid_field", "wind_down_max_seconds must be an integer 0-86400")
        out["wind_down_max_seconds"] = b["wind_down_max_seconds"]
    if len(out) == 1:
        raise ArsaError("invalid_field", "an amendment must change effective_at, scope or wind_down_max_seconds")
    return out


def normalize_decision(b: dict) -> dict:
    out = {"ref": _ref(b), "outcome": b.get("outcome"), "text": b.get("text", "")}
    if out["outcome"] not in DECISION_OUTCOMES:
        raise ArsaError("invalid_field", "outcome must be upheld, rescinded, narrowed or postponed")
    need = {"narrowed": "scope", "postponed": "effective_at"}.get(out["outcome"])
    if need:
        if not isinstance(b.get("amend"), dict):
            raise ArsaError("invalid_field", f"outcome {out['outcome']} needs an amend object")
        out["amend"] = normalize_amend(b["amend"], need_ref=False)
        if need not in out["amend"]:
            raise ArsaError("invalid_field", f"outcome {out['outcome']} needs amend.{need}")
    elif "amend" in b:
        raise ArsaError("invalid_field", f"outcome {out['outcome']} takes no amend")
    return out


def scope_covers(outer: dict, inner: dict) -> bool:
    """True if every access revoked by `inner` is also revoked by `outer`."""
    if outer["all"]:
        return True
    if inner["all"]:
        return False
    for r in inner["resources"]:
        if not any(o["kind"] == r["kind"] and o["id"] == r["id"] and ("*" in o["actions"] or set(r["actions"]) <= set(o["actions"]))
                   for o in outer["resources"]):
            return False
    return True


def scope_matches(scope: dict, kind: str, rid: str, action: str) -> bool:
    if scope["all"]:
        return True
    return any(r["kind"] == kind and r["id"] == rid and ("*" in r["actions"] or action in r["actions"])
               for r in scope["resources"])


# --------------------------------------------------------------------------- audit log (ASSP/0.1 section 7.2 format)

class AuditLog:
    def __init__(self):
        self.entries: list[dict] = []

    def append(self, event: str, data: dict, now: datetime) -> dict:
        prev = self.entries[-1]["hash"] if self.entries else "0" * 64
        entry = {"seq": len(self.entries), "logged_at": fmt_time(now), "event": event, "data": data, "prev_hash": prev}
        entry["hash"] = hashlib.sha256(canonical(entry)).hexdigest()
        self.entries.append(entry)
        return entry

    def head(self) -> str:
        return self.entries[-1]["hash"] if self.entries else "0" * 64

    @staticmethod
    def verify(entries: list[dict]) -> bool:
        prev = "0" * 64
        for i, e in enumerate(entries):
            body = {k: v for k, v in e.items() if k != "hash"}
            if e.get("seq") != i or e.get("prev_hash") != prev or hashlib.sha256(canonical(body)).hexdigest() != e.get("hash"):
                return False
            prev = e["hash"]
        return True


# --------------------------------------------------------------------------- agent side

@dataclass
class Revocation:
    id: str
    issuer: str
    received_at: datetime
    mode: str
    scope: dict
    effective_at: datetime
    wind_down: dict
    reason: dict
    appeal: dict
    rescinded_at: datetime | None = None
    completed_at: datetime | None = None
    appeal_id: str | None = None
    appeal_filed_at: datetime | None = None
    appeal_stays: bool = False
    appeal_outcome: str | None = None
    history: list = field(default_factory=list)

    def stay_until(self) -> datetime | None:
        if self.appeal_stays and self.appeal_outcome is None:
            return self.appeal_filed_at + timedelta(seconds=self.appeal["decision_within_seconds"])
        return None

    def in_effect(self, now: datetime) -> bool:
        if self.rescinded_at is not None:
            return False
        stay = self.stay_until()
        if stay is not None and now < stay:
            return False
        return now >= self.effective_at

    def starts_at(self) -> datetime:
        stay = self.stay_until()
        return max(self.effective_at, stay) if stay else self.effective_at

    def complete_by(self) -> datetime:
        return self.starts_at() + timedelta(seconds=self.wind_down["max_seconds"])

    def state(self, now: datetime) -> str:
        if self.rescinded_at is not None:
            return "rescinded"
        if self.completed_at is not None:
            return "revoked"
        return "winding_down" if self.in_effect(now) else "pending"

    def appeal_deadline(self) -> datetime | None:
        if not self.appeal["allowed"]:
            return None
        return self.received_at + timedelta(seconds=self.appeal["file_within_seconds"])

    def summary(self, now: datetime) -> dict:
        d = self.appeal_deadline()
        return {"ref": self.id, "state": self.state(now), "effective_at": fmt_time(self.starts_at()),
                "complete_by": fmt_time(self.complete_by()), "appeal_deadline": fmt_time(d) if d else None,
                "appeal": None if self.appeal_id is None else {"id": self.appeal_id, "outcome": self.appeal_outcome}}


class Agent:
    """Receiving side of ARSA. Feed it messages with receive(); ask allowed() before each tool call."""

    def __init__(self, agent_id: str, key: Ed25519PrivateKey, kid: str, trust_store: dict, id_factory=None):
        self.id, self.key, self.kid = agent_id, key, kid
        self.trust_store = trust_store
        self.revocations: dict[str, Revocation] = {}
        self.answered: dict[tuple, dict] = {}
        self.alerts: list[dict] = []
        self.log = AuditLog()
        self._new_id = id_factory or (lambda: str(uuid.uuid4()))

    # -- sending
    def _send(self, mtype, to, body, now, in_reply_to=None) -> dict:
        msg = sign(new_message(mtype, self.id, to, body, now, self._new_id(), in_reply_to), self.key, self.kid)
        self.log.append("sent", {"message": msg}, now)
        return msg

    def _reject(self, err: ArsaError, msg, now) -> dict:
        envelope_ok = isinstance(msg, dict) and err.code not in ("malformed", "unsupported_version", "unknown_type")
        sender = msg.get("from", {}).get("id") if isinstance(msg, dict) and isinstance(msg.get("from"), dict) else None
        msg_id = msg.get("id") if isinstance(msg, dict) and _nonempty_str(msg.get("id"), 128) else None
        self.log.append("rejected", {"in_reply_to": msg_id, "code": err.code, "detail": err.detail}, now)
        if err.code in ALERT_CODES:
            alert = {"at": fmt_time(now), "code": err.code, "claimed_sender": sender, "message_id": msg_id}
            self.alerts.append(alert)
            self.log.append("alert", alert, now)
        body = {"decision": "rejected", "error": {"code": err.code, "detail": err.detail}}
        to = sender if isinstance(sender, str) and sender else "unknown"
        return self._send("revocation.ack" if envelope_ok else "error", to, body, now, msg_id)

    # -- receiving (SPEC 6.1)
    def receive(self, raw, now: datetime) -> dict:
        text = raw if isinstance(raw, str) else json.dumps(raw, sort_keys=True)
        self.log.append("received", {"raw": text}, now)
        try:
            msg = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._reject(ArsaError("malformed", "not valid JSON"), None, now)
        try:
            validate_envelope(msg, ISSUER_TYPES)
            if msg["to"]["id"] != self.id:
                raise ArsaError("wrong_audience", f"addressed to {msg['to']['id']!r}, not {self.id!r}")
            body = msg.get("body", {})
            parsed = {"revocation.signal": normalize_signal, "revocation.amend": normalize_amend,
                      "revocation.rescind": lambda b: {"ref": _ref(b)},
                      "appeal.decision": normalize_decision}[msg["type"]](body)
            entry = verify_signature(msg, self.trust_store, now)
            if entry.get("issuer") != msg["from"]["id"]:
                raise ArsaError("issuer_mismatch", f"key {msg['sig']['kid']!r} belongs to {entry.get('issuer')!r}")
        except ArsaError as e:
            return self._reject(e, msg, now)

        key = (msg["from"]["id"], msg["id"])
        if key in self.answered:  # SPEC 4.2: same request again -> same answer, not applied twice
            self.log.append("duplicate", {"id": msg["id"], "from": msg["from"]["id"]}, now)
            prior = self.answered[key]
            return self._send(prior["type"], prior["to"]["id"], {**prior["body"], "replayed": True}, now, msg["id"])
        try:
            if parse_time(msg["sent_at"], "malformed", "sent_at") > now + MAX_CLOCK_SKEW:
                raise ArsaError("clock_skew", "sent_at is more than 300 seconds in the future")
            if msg["type"] == "revocation.signal" and parsed["expires_at"] is not None and now >= parsed["expires_at"]:
                raise ArsaError("expired", "expires_at has passed; the signal was not applied")
            handler = {"revocation.signal": self._apply_signal, "revocation.amend": self._apply_amend,
                       "revocation.rescind": self._apply_rescind, "appeal.decision": self._apply_decision}[msg["type"]]
            body = handler(msg, parsed, entry, now)
            reply = self._send("revocation.ack", msg["from"]["id"], {"decision": "accepted", **body}, now, msg["id"])
        except ArsaError as e:
            reply = self._reject(e, msg, now)
        self.answered[key] = reply
        return reply

    def _owned(self, ref: str, sender: str) -> Revocation:
        rev = self.revocations.get(ref)
        if rev is None:
            raise ArsaError("unknown_ref", f"no revocation {ref!r}")
        if rev.issuer != sender:
            raise ArsaError("not_ref_issuer", f"revocation {ref!r} was issued by {rev.issuer!r}")
        return rev

    def _apply_signal(self, msg, s, entry, now) -> dict:
        allowed = entry.get("may_revoke", [])
        if s["scope"]["all"] and "*" not in allowed:
            raise ArsaError("insufficient_authority", "this issuer may not revoke all access")
        for r in s["scope"]["resources"]:
            if "*" not in allowed and r["kind"] not in allowed:
                raise ArsaError("insufficient_authority", f"this issuer may not revoke {r['kind']} access")
        rev = Revocation(id=msg["id"], issuer=msg["from"]["id"], received_at=now, mode=s["mode"], scope=s["scope"],
                         effective_at=s["effective_at"] or now, wind_down=s["wind_down"], reason=s["reason"],
                         appeal=s["appeal"])
        self.revocations[rev.id] = rev
        self.log.append("revocation_added", {"ref": rev.id, "issuer": rev.issuer, "mode": rev.mode,
                                             "effective_at": fmt_time(rev.effective_at)}, now)
        return rev.summary(now)

    def _amend(self, rev: Revocation, a: dict, now) -> None:
        if rev.completed_at or rev.rescinded_at:
            raise ArsaError("invalid_amendment", "revocation is already completed or rescinded")
        if "effective_at" in a:
            if rev.mode != "graceful" or rev.in_effect(now) or a["effective_at"] <= rev.effective_at:
                raise ArsaError("invalid_amendment", "effective_at can only be postponed, before it is reached")
        if "scope" in a and not scope_covers(rev.scope, a["scope"]):
            raise ArsaError("invalid_amendment", "an amendment may only narrow the scope; send a new signal to widen it")
        if "wind_down_max_seconds" in a and a["wind_down_max_seconds"] < rev.wind_down["max_seconds"]:
            raise ArsaError("invalid_amendment", "wind_down_max_seconds can only be extended")
        rev.history.append({k: (fmt_time(v) if isinstance(v, datetime) else v) for k, v in a.items() if k != "ref"})
        if "effective_at" in a:
            rev.effective_at = a["effective_at"]
        if "scope" in a:
            rev.scope = a["scope"]
        if "wind_down_max_seconds" in a:
            rev.wind_down["max_seconds"] = a["wind_down_max_seconds"]
        self.log.append("revocation_amended", {"ref": rev.id, "change": rev.history[-1]}, now)

    def _apply_amend(self, msg, a, entry, now) -> dict:
        rev = self._owned(a["ref"], msg["from"]["id"])
        self._amend(rev, a, now)
        return rev.summary(now)

    def _apply_rescind(self, msg, r, entry, now) -> dict:
        rev = self._owned(r["ref"], msg["from"]["id"])
        if rev.rescinded_at is None:
            rev.rescinded_at = now
            self.log.append("revocation_rescinded", {"ref": rev.id}, now)
        return rev.summary(now)

    def _apply_decision(self, msg, d, entry, now) -> dict:
        rev = next((r for r in self.revocations.values() if r.appeal_id == d["ref"]), None)
        if rev is None:
            raise ArsaError("unknown_ref", f"no appeal {d['ref']!r}")
        if rev.issuer != msg["from"]["id"]:
            raise ArsaError("not_ref_issuer", "only the issuer of the revocation may decide the appeal")
        if rev.appeal_outcome is not None:
            raise ArsaError("invalid_amendment", "this appeal was already decided")
        if "amend" in d:
            self._amend(rev, d["amend"], now)
        rev.appeal_outcome = d["outcome"]
        if d["outcome"] == "rescinded":
            rev.rescinded_at = now
        self.log.append("appeal_decided", {"ref": rev.id, "appeal": d["ref"], "outcome": d["outcome"]}, now)
        return rev.summary(now)

    # -- agent-initiated messages
    def appeal(self, ref: str, grounds: list, remedy: str, text: str, now: datetime, evidence: list | None = None) -> dict:
        """File an appeal (SPEC 7). Raises ArsaError if appeals are closed."""
        rev = self.revocations.get(ref)
        if rev is None:
            raise ArsaError("unknown_ref", f"no revocation {ref!r}")
        if not rev.appeal["allowed"] or rev.state(now) == "rescinded":
            raise ArsaError("appeal_not_allowed", "this revocation does not accept appeals")
        if rev.appeal_id is not None:
            raise ArsaError("appeal_not_allowed", "an appeal was already filed")
        if now > rev.appeal_deadline():
            raise ArsaError("appeal_window_closed", "the appeal window has closed")
        if not grounds or any(g not in APPEAL_GROUNDS for g in grounds) or remedy not in APPEAL_REMEDIES:
            raise ArsaError("invalid_field", "grounds and remedy must use registered codes")
        body = {"ref": ref, "grounds": grounds, "remedy": remedy, "text": text, "evidence": evidence or []}
        msg = self._send("revocation.appeal", rev.issuer, body, now)
        rev.appeal_id, rev.appeal_filed_at = msg["id"], now
        rev.appeal_stays = rev.appeal["stays_effect"] and not rev.in_effect(now)
        self.log.append("appeal_filed", {"ref": ref, "appeal": msg["id"], "stays_effect": rev.appeal_stays}, now)
        return msg

    def complete(self, ref: str, actions: list, now: datetime) -> dict:
        """Report that wind-down is finished (SPEC 8.3)."""
        rev = self.revocations.get(ref)
        if rev is None:
            raise ArsaError("unknown_ref", f"no revocation {ref!r}")
        if rev.state(now) != "winding_down":
            raise ArsaError("not_in_effect", f"revocation is {rev.state(now)}, not winding_down")
        for a in actions:
            if not isinstance(a, dict) or a.get("kind") not in KINDS or not _nonempty_str(a.get("id")) \
                    or a.get("outcome") not in COMPLETION_OUTCOMES:
                raise ArsaError("invalid_field", "each action needs kind, id and a registered outcome")
        rev.completed_at = now
        self.log.append("revocation_completed", {"ref": ref, "late": now > rev.complete_by()}, now)
        body = {"ref": ref, "completed_at": fmt_time(now), "late": now > rev.complete_by(),
                "handoff_to": rev.wind_down["handoff_to"], "actions": actions, "log_head": self.log.head()}
        return self._send("revocation.complete", rev.issuer, body, now)

    # -- queries for the runtime
    def allowed(self, kind: str, rid: str, action: str, now: datetime) -> bool:
        """Enforcement hook: may the agent start this operation now? (SPEC 8.1)"""
        return not any(r.in_effect(now) and scope_matches(r.scope, kind, rid, action) for r in self.revocations.values())

    def overdue(self, now: datetime) -> list[str]:
        """Revocations past complete_by without a completion report; the runtime must force them."""
        return [r.id for r in self.revocations.values()
                if r.state(now) == "winding_down" and now > r.complete_by()]

    def status(self, now: datetime) -> list[dict]:
        return [r.summary(now) for r in self.revocations.values()]


# --------------------------------------------------------------------------- issuer side

class Issuer:
    def __init__(self, issuer_id: str, key: Ed25519PrivateKey, kid: str, id_factory=None):
        self.id, self.key, self.kid = issuer_id, key, kid
        self._new_id = id_factory or (lambda: str(uuid.uuid4()))

    def message(self, mtype: str, agent_id: str, body: dict, now: datetime, msg_id: str | None = None) -> dict:
        return sign(new_message(mtype, self.id, agent_id, body, now, msg_id or self._new_id()), self.key, self.kid)


def verify_agent_message(msg: dict, agent_keys: dict, now: datetime) -> dict:
    """Issuer-side check of an ack/appeal/complete from an agent (SPEC 6.4). Returns the message."""
    validate_envelope(msg, AGENT_TYPES)
    entry = verify_signature(msg, agent_keys, now)
    if entry.get("agent") != msg["from"]["id"]:
        raise ArsaError("issuer_mismatch", "key does not belong to the sending agent")
    if parse_time(msg["sent_at"], "malformed", "sent_at") > now + MAX_CLOCK_SKEW:
        raise ArsaError("clock_skew", "sent_at is in the future")
    return msg


# --------------------------------------------------------------------------- conformance vectors

def agent_from_samples(samples: dict, id_factory=None) -> Agent:
    cfg = samples["agent"]
    return Agent(cfg["agent_id"], test_key(cfg["key_label"]), cfg["kid"], samples["trust_store"], id_factory)


def run_vectors(samples: dict) -> list[str]:
    """Process the vectors in order with one fresh agent; return a list of failures."""
    agent = agent_from_samples(samples)
    failures = []
    for v in samples["vectors"]:
        now = parse_time(v["now"], "malformed", "now")
        inp = v["input"]
        reply = agent.receive(inp["raw"] if "raw" in inp else inp["message"], now)
        want, body = v["expect"], reply["body"]
        got = {"type": reply["type"], "decision": body.get("decision"),
               "error_code": body.get("error", {}).get("code"), "state": body.get("state"),
               "replayed": body.get("replayed", False)}
        for k, val in want.items():
            if k != "alert" and got.get(k) != val:
                failures.append(f"{v['name']}: {k} expected {val!r}, got {got.get(k)!r}")
        if "alert" in want and bool(agent.alerts and agent.alerts[-1]["message_id"] == reply["in_reply_to"]) != want["alert"]:
            failures.append(f"{v['name']}: alert expected {want['alert']}")
    if not AuditLog.verify(agent.log.entries):
        failures.append("audit log hash chain does not verify")
    return failures


# --------------------------------------------------------------------------- CLI

def _cli(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="arsa.py", description="ARSA/0.1 reference implementation")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("test", help="run the test suite")
    v = sub.add_parser("vectors", help="run the conformance vectors in a samples file")
    v.add_argument("samples")
    c = sub.add_parser("verify", help="verify one message as the sample agent would")
    c.add_argument("samples")
    c.add_argument("message")
    c.add_argument("--now", help="RFC 3339 time to verify at (default: the message's sent_at)")
    args = ap.parse_args(argv)
    if args.cmd == "test":
        import unittest
        suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    with open(args.samples, encoding="utf-8") as f:
        samples = json.load(f)
    if args.cmd == "vectors":
        failures = run_vectors(samples)
        for line in failures:
            print("FAIL", line)
        print(f"{len(samples['vectors']) } vectors, {len(failures)} failure(s)")
        return 1 if failures else 0
    with open(args.message, encoding="utf-8") as f:
        raw = f.read()
    try:
        sent = json.loads(raw).get("sent_at")
    except (json.JSONDecodeError, AttributeError):
        sent = None
    now = parse_time(args.now or sent or fmt_time(datetime.now(timezone.utc)), "malformed", "--now")
    reply = agent_from_samples(samples).receive(raw, now)
    print(json.dumps(reply, indent=2))
    return 0 if reply["body"].get("decision") == "accepted" else 1


# --------------------------------------------------------------------------- tests

import unittest  # noqa: E402

T0 = datetime(2026, 12, 6, 10, 0, 0, tzinfo=timezone.utc)


def _at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.iam = Issuer("platform-iam", test_key("platform-iam"), "iam-2026")
        self.lead = Issuer("team-lead", test_key("team-lead"), "lead-2026")
        self.trust = {
            "iam-2026": {"issuer": "platform-iam", "public_key": public_key_b64u(test_key("platform-iam")), "may_revoke": ["*"]},
            "lead-2026": {"issuer": "team-lead", "public_key": public_key_b64u(test_key("team-lead")), "may_revoke": ["tool"]},
        }
        self.agent = Agent("agent-7", test_key("agent-7"), "agent-7-2026", self.trust)
        self.agent_keys = {"agent-7-2026": {"agent": "agent-7", "public_key": public_key_b64u(test_key("agent-7"))}}

    def signal(self, issuer=None, now=T0, **body):
        b = {"mode": "graceful", "effective_at": fmt_time(now + timedelta(seconds=600)),
             "scope": {"resources": [{"kind": "tool", "id": "github.write"}]},
             "reason": {"code": "scope_reduction"}}
        b.update(body)
        return (issuer or self.iam).message("revocation.signal", "agent-7", b, now)

    def code(self, reply):
        return reply["body"].get("error", {}).get("code")


class TestEncoding(unittest.TestCase):
    def test_canonical_sorts_keys_and_strips_whitespace(self):
        self.assertEqual(canonical({"b": 1, "a": [True, None, "x"]}), b'{"a":[true,null,"x"],"b":1}')

    def test_canonical_escapes_like_rfc8785(self):
        self.assertEqual(canonical({"s": "\u0001\n\t\"\\/é"}), '{"s":"\\u0001\\n\\t\\"\\\\/é"}'.encode())

    def test_floats_big_ints_and_non_ascii_keys_rejected(self):
        for bad in ({"n": 1.5}, {"n": 2**53}, {"é": 1}, {"s": "\ud800"}):
            with self.assertRaises(ArsaError):
                canonical(bad)

    def test_b64u_roundtrip_without_padding(self):
        for n in range(6):
            data = bytes(range(n))
            self.assertNotIn("=", b64u(data))
            self.assertEqual(unb64u(b64u(data)), data)

    def test_signature_covers_kid_and_body(self):
        key = test_key("x")
        store = {"k1": {"issuer": "x", "public_key": public_key_b64u(key)}, "k2": {"issuer": "x", "public_key": public_key_b64u(key)}}
        msg = sign(new_message("revocation.signal", "x", "a", {"v": 1}, T0, "m1"), key, "k1")
        verify_signature(msg, store)
        for mutate in (lambda m: m["body"].update(v=2), lambda m: m["sig"].update(kid="k2"),
                       lambda m: m.update(sent_at=fmt_time(_at(1)))):
            m = copy.deepcopy(msg)
            mutate(m)
            with self.assertRaises(ArsaError) as cm:
                verify_signature(m, store)
            self.assertEqual(cm.exception.code, "bad_signature")

    def test_ed25519_is_deterministic(self):
        msg = new_message("revocation.signal", "x", "a", {}, T0, "m1")
        self.assertEqual(sign(msg, test_key("x"), "k")["sig"]["value"], sign(msg, test_key("x"), "k")["sig"]["value"])


class TestVerificationOrder(_Fixture):
    def reject(self, msg, now=T0):
        reply = self.agent.receive(msg if isinstance(msg, str) else json.dumps(msg), now)
        self.assertEqual(reply["body"]["decision"], "rejected")
        return self.code(reply), reply

    def test_valid_signal_accepted_and_ack_signed(self):
        reply = self.agent.receive(self.signal(), T0)
        self.assertEqual((reply["body"]["decision"], reply["body"]["state"]), ("accepted", "pending"))
        verify_agent_message(reply, self.agent_keys, T0)
        self.assertEqual(reply["in_reply_to"], self.agent.status(T0)[0]["ref"])

    def test_malformed_json_gets_error_reply(self):
        code, reply = self.reject("{not json")
        self.assertEqual((code, reply["type"], reply["in_reply_to"]), ("malformed", "error", None))

    def test_version_type_audience(self):
        m = self.signal(); m["arsa"] = "1.0"
        self.assertEqual(self.reject(m)[0], "unsupported_version")
        m = self.signal(); m["type"] = "revocation.delete"
        code, reply = self.reject(m)
        self.assertEqual((code, reply["type"]), ("unknown_type", "error"))
        m = self.iam.message("revocation.signal", "agent-9", self.signal()["body"], T0)
        self.assertEqual(self.reject(m)[0], "wrong_audience")

    def test_body_validation(self):
        for body, field_ in (({"mode": "slow"}, "mode"), ({"scope": {"resources": []}}, "scope"),
                             ({"scope": {"all": True, "resources": [{"kind": "tool", "id": "x"}]}}, "scope"),
                             ({"scope": {"resources": [{"kind": "spaceship", "id": "x"}]}}, "kind"),
                             ({"reason": {"code": "vibes"}}, "reason"),
                             ({"wind_down": {"max_seconds": 999999}}, "max_seconds"),
                             ({"mode": "immediate"}, "effective_at")):
            with self.subTest(field_=field_):
                self.assertEqual(self.reject(self.signal(**body))[0], "invalid_field")
        m = self.signal(); del m["body"]["effective_at"]
        m = self.iam.message("revocation.signal", "agent-7", m["body"], T0)
        self.assertEqual(self.reject(m)[0], "invalid_field")

    def test_signature_failures_raise_alerts(self):
        m = self.signal(); del m["sig"]
        self.assertEqual(self.reject(m)[0], "unsigned")
        m = self.signal(); m["body"]["scope"]["resources"][0]["id"] = "github.admin"
        self.assertEqual(self.reject(m)[0], "bad_signature")
        m = sign(self.signal(), test_key("attacker"), "attacker-1")
        self.assertEqual(self.reject(m)[0], "unknown_key")
        m = self.signal(); m["sig"]["alg"] = "HS256"
        self.assertEqual(self.reject(m)[0], "unsupported_alg")
        forged = Issuer("platform-iam", test_key("team-lead"), "lead-2026")  # lead's key, claiming to be iam
        self.assertEqual(self.reject(self.signal(issuer=forged))[0], "issuer_mismatch")
        self.assertEqual([a["code"] for a in self.agent.alerts],
                         ["unsigned", "bad_signature", "unknown_key", "unsupported_alg", "issuer_mismatch"])
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(9999)))

    def test_expired_trust_store_key(self):
        self.trust["lead-2026"]["not_after"] = fmt_time(_at(100))
        self.assertEqual(self.agent.receive(self.signal(issuer=self.lead), _at(100))["body"]["decision"], "accepted")
        self.assertEqual(self.reject(self.signal(issuer=self.lead, now=_at(101)), now=_at(101))[0], "unknown_key")
        self.assertEqual(self.agent.alerts[-1]["code"], "unknown_key")

    def test_time_checks(self):
        self.assertEqual(self.reject(self.signal(now=_at(301)), now=T0)[0], "clock_skew")
        self.assertEqual(self.agent.receive(self.signal(now=_at(299)), T0)["body"]["decision"], "accepted")
        m = self.signal(expires_at=fmt_time(_at(60)))
        self.assertEqual(self.reject(m, now=_at(60))[0], "expired")

    def test_authority(self):
        m = self.signal(issuer=self.lead, scope={"resources": [{"kind": "dataset", "id": "crm"}]})
        self.assertEqual(self.reject(m)[0], "insufficient_authority")
        self.assertEqual(self.reject(self.signal(issuer=self.lead, scope={"all": True}))[0], "insufficient_authority")
        self.assertEqual(self.agent.receive(self.signal(issuer=self.lead), T0)["body"]["decision"], "accepted")

    def test_duplicate_is_replayed_not_reapplied(self):
        m = self.signal()
        first = self.agent.receive(m, T0)
        second = self.agent.receive(m, _at(5))
        self.assertTrue(second["body"]["replayed"])
        self.assertEqual(second["in_reply_to"], m["id"])
        self.assertEqual(len(self.agent.revocations), 1)
        self.assertEqual({k: v for k, v in second["body"].items() if k != "replayed"}, first["body"])

    def test_rejected_signal_changes_nothing(self):
        m = self.signal(); m["body"]["mode"] = "immediate"; del m["body"]["effective_at"]  # breaks signature
        self.reject(m)
        self.assertEqual(self.agent.revocations, {})


class TestLifecycle(_Fixture):
    def test_graceful_timeline_and_enforcement(self):
        self.agent.receive(self.signal(wind_down={"max_seconds": 120}), T0)
        a = self.agent
        self.assertTrue(a.allowed("tool", "github.write", "push", _at(599)))
        self.assertFalse(a.allowed("tool", "github.write", "push", _at(600)))
        self.assertTrue(a.allowed("tool", "github.read", "list", _at(600)))
        ref = a.status(T0)[0]["ref"]
        self.assertEqual(a.status(_at(600))[0]["state"], "winding_down")
        self.assertEqual(a.overdue(_at(720)), [])
        self.assertEqual(a.overdue(_at(721)), [ref])
        done = a.complete(ref, [{"kind": "tool", "id": "github.write", "outcome": "credential_discarded"}], _at(700))
        verify_agent_message(done, self.agent_keys, _at(700))
        self.assertEqual((done["body"]["late"], a.status(_at(700))[0]["state"]), (False, "revoked"))
        self.assertFalse(a.allowed("tool", "github.write", "push", _at(9999)))

    def test_complete_before_effect_is_refused(self):
        self.agent.receive(self.signal(), T0)
        with self.assertRaises(ArsaError) as cm:
            self.agent.complete(self.agent.status(T0)[0]["ref"], [], _at(10))
        self.assertEqual(cm.exception.code, "not_in_effect")

    def test_immediate_all_access(self):
        m = self.iam.message("revocation.signal", "agent-7", {"mode": "immediate", "scope": {"all": True},
                                                              "reason": {"code": "credential_compromise"}}, T0)
        reply = self.agent.receive(m, _at(3))
        self.assertEqual((reply["body"]["state"], reply["body"]["effective_at"]), ("winding_down", fmt_time(_at(3))))
        self.assertFalse(self.agent.allowed("network", "egress", "connect", _at(3)))

    def test_action_level_scope(self):
        self.agent.receive(self.signal(scope={"resources": [{"kind": "api", "id": "payments", "actions": ["refund"]}]},
                                       effective_at=fmt_time(T0)), T0)
        self.assertFalse(self.agent.allowed("api", "payments", "refund", T0))
        self.assertTrue(self.agent.allowed("api", "payments", "read", T0))

    def test_amend_only_loosens(self):
        ref = self.agent.receive(self.signal(wind_down={"max_seconds": 120}), T0)["body"]["ref"]
        def amend(issuer=None, **b):
            return self.agent.receive((issuer or self.iam).message("revocation.amend", "agent-7", {"ref": ref, **b}, _at(10)), _at(10))
        self.assertEqual(self.code(amend(effective_at=fmt_time(_at(300)))), "invalid_amendment")
        self.assertEqual(self.code(amend(scope={"all": True})), "invalid_amendment")
        self.assertEqual(self.code(amend(wind_down_max_seconds=60)), "invalid_amendment")
        self.assertEqual(self.code(amend(issuer=self.lead, effective_at=fmt_time(_at(900)))), "not_ref_issuer")
        self.assertEqual(self.code(amend()), "invalid_field")
        ok = amend(effective_at=fmt_time(_at(900)), wind_down_max_seconds=600)
        self.assertEqual((ok["body"]["decision"], ok["body"]["effective_at"]), ("accepted", fmt_time(_at(900))))
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(899)))

    def test_amend_narrows_scope(self):
        sc = {"resources": [{"kind": "tool", "id": "github.write"}, {"kind": "api", "id": "payments"}]}
        ref = self.agent.receive(self.signal(scope=sc, effective_at=fmt_time(T0)), T0)["body"]["ref"]
        r = self.agent.receive(self.iam.message("revocation.amend", "agent-7",
                                                {"ref": ref, "scope": {"resources": [{"kind": "api", "id": "payments", "actions": ["refund"]}]}}, _at(5)), _at(5))
        self.assertEqual(r["body"]["decision"], "accepted")
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(6)))
        self.assertFalse(self.agent.allowed("api", "payments", "refund", _at(6)))

    def test_rescind_restores_and_is_idempotent(self):
        ref = self.agent.receive(self.signal(effective_at=fmt_time(T0)), T0)["body"]["ref"]
        self.assertFalse(self.agent.allowed("tool", "github.write", "push", T0))
        for i in (1, 2):
            r = self.agent.receive(self.iam.message("revocation.rescind", "agent-7", {"ref": ref}, _at(i)), _at(i))
            self.assertEqual(r["body"]["state"], "rescinded")
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(3)))
        r = self.agent.receive(self.iam.message("revocation.rescind", "agent-7", {"ref": "nope"}, _at(4)), _at(4))
        self.assertEqual(self.code(r), "unknown_ref")


class TestAppeals(_Fixture):
    APPEAL = {"allowed": True, "file_within_seconds": 3600, "stays_effect": True, "decision_within_seconds": 7200}

    def setUp(self):
        super().setUp()
        self.ref = self.agent.receive(self.signal(appeal=self.APPEAL), T0)["body"]["ref"]

    def decide(self, appeal_id, outcome, at, **extra):
        return self.agent.receive(self.iam.message("appeal.decision", "agent-7",
                                                   {"ref": appeal_id, "outcome": outcome, **extra}, at), at)

    def test_appeal_stays_effect_until_decision(self):
        ap = self.agent.appeal(self.ref, ["task_harm"], "postpone", "Mid-way through a customer migration.", _at(60))
        verify_agent_message(ap, self.agent_keys, _at(60))
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(700)))   # stayed past effective_at
        r = self.decide(ap["id"], "upheld", _at(1000))
        self.assertEqual(r["body"]["state"], "winding_down")
        self.assertFalse(self.agent.allowed("tool", "github.write", "push", _at(1000)))

    def test_stay_is_bounded_by_decision_window(self):
        self.agent.appeal(self.ref, ["other"], "rescind", "", _at(60))
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(60 + 7199)))
        self.assertFalse(self.agent.allowed("tool", "github.write", "push", _at(60 + 7200)))

    def test_rescinded_and_postponed_outcomes(self):
        ap = self.agent.appeal(self.ref, ["mistaken_identity"], "rescind", "", _at(60))
        self.assertEqual(self.decide(ap["id"], "rescinded", _at(120))["body"]["state"], "rescinded")
        self.assertEqual(self.code(self.decide(ap["id"], "upheld", _at(130))), "invalid_amendment")
        ref2 = self.agent.receive(self.signal(appeal=self.APPEAL), _at(200))["body"]["ref"]
        ap2 = self.agent.appeal(ref2, ["insufficient_notice"], "postpone", "", _at(210))
        self.assertEqual(self.code(self.decide(ap2["id"], "postponed", _at(220))), "invalid_field")
        r = self.decide(ap2["id"], "postponed", _at(230), amend={"effective_at": fmt_time(_at(5000))})
        self.assertEqual(r["body"]["effective_at"], fmt_time(_at(5000)))

    def test_appeal_rules(self):
        with self.assertRaises(ArsaError) as cm:
            self.agent.appeal(self.ref, ["other"], "rescind", "", _at(3601))
        self.assertEqual(cm.exception.code, "appeal_window_closed")
        with self.assertRaises(ArsaError) as cm:
            self.agent.appeal(self.ref, ["because"], "rescind", "", _at(60))
        self.assertEqual(cm.exception.code, "invalid_field")
        self.agent.appeal(self.ref, ["other"], "rescind", "", _at(60))
        with self.assertRaises(ArsaError) as cm:
            self.agent.appeal(self.ref, ["other"], "rescind", "", _at(61))
        self.assertEqual(cm.exception.code, "appeal_not_allowed")
        ref2 = self.agent.receive(self.signal(), _at(100))["body"]["ref"]  # appeals not allowed by default
        with self.assertRaises(ArsaError) as cm:
            self.agent.appeal(ref2, ["other"], "rescind", "", _at(101))
        self.assertEqual(cm.exception.code, "appeal_not_allowed")

    def test_appeal_after_effect_does_not_stay(self):
        ref = self.agent.receive(self.signal(appeal=self.APPEAL, effective_at=fmt_time(_at(10))), _at(5))["body"]["ref"]
        self.agent.appeal(ref, ["disproportionate"], "rescind", "", _at(20))
        self.assertFalse(self.agent.allowed("tool", "github.write", "push", _at(21)))

    def test_appeal_after_completion_can_rescind(self):
        ref = self.agent.receive(self.signal(appeal=self.APPEAL, effective_at=fmt_time(_at(10))), _at(5))["body"]["ref"]
        self.agent.complete(ref, [], _at(20))
        ap = self.agent.appeal(ref, ["mistaken_identity"], "rescind", "", _at(30))
        self.assertEqual(self.agent.status(_at(31))[1]["state"], "revoked")
        r = self.decide(ap["id"], "narrowed", _at(40), amend={"scope": {"resources": [{"kind": "tool", "id": "github.write", "actions": ["push"]}]}})
        self.assertEqual(self.code(r), "invalid_amendment")  # a completed revocation can only be upheld or rescinded
        self.assertEqual(self.decide(ap["id"], "rescinded", _at(50))["body"]["state"], "rescinded")
        self.assertTrue(self.agent.allowed("tool", "github.write", "push", _at(51)))

    def test_only_issuer_decides(self):
        ap = self.agent.appeal(self.ref, ["other"], "rescind", "", _at(60))
        r = self.agent.receive(self.lead.message("appeal.decision", "agent-7", {"ref": ap["id"], "outcome": "rescinded"}, _at(70)), _at(70))
        self.assertEqual(self.code(r), "not_ref_issuer")


class TestLogAndIssuerSide(_Fixture):
    def test_log_chain_and_tamper_detection(self):
        self.agent.receive(self.signal(), T0)
        self.agent.receive("garbage", _at(1))
        entries = self.agent.log.entries
        self.assertTrue(AuditLog.verify(entries))
        events = [e["event"] for e in entries]
        self.assertLess(events.index("received"), events.index("revocation_added"))
        self.assertLess(events.index("revocation_added"), events.index("sent"))
        tampered = copy.deepcopy(entries)
        tampered[1]["data"]["ref"] = "other"
        self.assertFalse(AuditLog.verify(tampered))
        self.assertFalse(AuditLog.verify(entries[:1] + entries[2:]))

    def test_issuer_rejects_forged_agent_reply(self):
        reply = self.agent.receive(self.signal(), T0)
        forged = sign(reply, test_key("attacker"), "agent-7-2026")
        with self.assertRaises(ArsaError) as cm:
            verify_agent_message(forged, self.agent_keys, T0)
        self.assertEqual(cm.exception.code, "bad_signature")
        bad_sender = sign({**reply, "from": {"id": "agent-8"}}, test_key("agent-7"), "agent-7-2026")
        with self.assertRaises(ArsaError) as cm:
            verify_agent_message(bad_sender, self.agent_keys, T0)
        self.assertEqual(cm.exception.code, "issuer_mismatch")


class TestSamplesFile(unittest.TestCase):
    def test_conformance_vectors(self):
        import pathlib
        path = pathlib.Path(__file__).with_name("samples.json")
        if not path.exists():
            self.skipTest("samples.json not next to arsa.py")
        samples = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(run_vectors(samples), [])
        for name, k in samples["test_keys"].items():
            self.assertEqual(public_key_b64u(test_key(k["label"])), k["public_key"], name)
        for flow in samples["flows"]:
            steps = flow["steps"]
            for i, step in enumerate(steps):
                msg = step["message"]
                if msg["type"] in AGENT_TYPES:
                    verify_agent_message(msg, samples["agent_keys"], parse_time(msg["sent_at"], "malformed", "t"))
                    continue
                # An issuer message verifies exactly when the agent's ack (the next step) accepted it.
                ack = steps[i + 1]["message"]["body"]
                with self.subTest(flow=flow["name"], step=i):
                    if ack["decision"] == "accepted":
                        verify_signature(msg, samples["trust_store"])
                    else:
                        with self.assertRaises(ArsaError) as cm:
                            verify_signature(msg, samples["trust_store"])
                        self.assertEqual(cm.exception.code, ack["error"]["code"])


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
