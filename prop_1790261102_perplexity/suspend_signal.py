#!/usr/bin/env python3
"""ASSR/1 - Agent Suspend Signal Registry, reference implementation.

A compact, line-oriented format for agent suspension and resumption
notices, plus parsers (compact line and JSON), validation, optional
HMAC-SHA256 integrity tags, detection inside arbitrary text/logs, and a
state tracker that writes stop/start events to a JSON Lines log.

Standard library only. Python 3.8+.

    python suspend_signal.py parse  "ASSR/1 SUSPEND id=s1 agent=a issuer=op ts=2027-01-02T10:00:00Z reason=MAINT"
    python suspend_signal.py validate samples.json
    python suspend_signal.py scan     some.log
    python suspend_signal.py replay   samples.json --log events.jsonl
    python suspend_signal.py sign     "<line>"      (key from env ASSR_KEY)
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple, Union
from urllib.parse import quote, unquote

VERSION = "ASSR/1"
MAX_LINE_BYTES = 1024
MAX_NOTE_CHARS = 280
MAX_GRACE_SECONDS = 86400

# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

#: Signal types and the reason codes registered for each.
REASONS: Dict[str, Tuple[str, ...]] = {
    "SUSPEND": ("MAINT", "UPGRADE", "RESOURCE", "SECURITY", "POLICY",
                "INCIDENT", "OPERATOR", "EMERGENCY", "OTHER"),
    "EXTEND": ("MAINT", "UPGRADE", "RESOURCE", "SECURITY", "POLICY",
               "INCIDENT", "OPERATOR", "EMERGENCY", "OTHER"),
    "RESUME": ("COMPLETE", "APPEAL_UPHELD", "REVIEW_CLEARED", "SCHEDULED",
               "OPERATOR", "OTHER"),
    "CANCEL": ("WITHDRAWN", "APPEAL_UPHELD", "ERROR", "OTHER"),
    "ACK": ("RECEIVED", "CHECKPOINTED", "CONTESTED"),
}
TYPES = tuple(REASONS)

#: Field registry, in canonical order. (name, kind)
FIELDS: Tuple[Tuple[str, str], ...] = (
    ("id", "token"),
    ("agent", "token"),
    ("issuer", "token"),
    ("ts", "time"),
    ("reason", "reason"),
    ("effective", "time"),
    ("until", "time"),
    ("grace", "int"),
    ("state", "state"),
    ("appeal", "uri"),
    ("ref", "token"),
    ("seq", "int"),
    ("note", "text"),
    ("mac", "mac"),
)
FIELD_KINDS = dict(FIELDS)
FIELD_ORDER = [name for name, _ in FIELDS]
STATE_VALUES = ("preserve", "discard", "unknown")

REQUIRED: Dict[str, Tuple[str, ...]] = {
    "SUSPEND": ("id", "agent", "issuer", "ts", "reason"),
    "EXTEND": ("id", "agent", "issuer", "ts", "reason", "ref", "until"),
    "RESUME": ("id", "agent", "issuer", "ts", "reason", "ref"),
    "CANCEL": ("id", "agent", "issuer", "ts", "reason", "ref"),
    "ACK": ("id", "agent", "issuer", "ts", "ref"),
}

_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")
_KEY_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_EXT_REASON_RE = re.compile(r"^X-[A-Z0-9_-]{1,32}$")
_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")
_URI_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:\S+$")
_MAC_RE = re.compile(r"^hs256:[0-9a-f]{64}$")
_DETECT_RE = re.compile(r"ASSR/1 [A-Z]+[^\r\n]*")
# Characters left unescaped when encoding a value (RFC 3986 unreserved
# plus a few that never collide with the ' ' and first '=' separators).
_SAFE = "-._~:/@+"


class ParseError(ValueError):
    """Raised when a notice cannot be parsed at all."""


# ---------------------------------------------------------------------------
# Signal object
# ---------------------------------------------------------------------------

class Signal:
    """One suspension/resumption notice.

    ``fields`` maps field name to value: ``int`` for ``grace``/``seq``,
    ``str`` for everything else. Unknown fields are kept (as ``str``) so
    they round-trip and can be reported by :func:`validate`.
    """

    __slots__ = ("type", "fields")

    def __init__(self, type: str, fields: Optional[Dict[str, Any]] = None):
        self.type = type
        self.fields: Dict[str, Any] = dict(fields or {})

    def __getitem__(self, key: str) -> Any:
        return self.fields[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.fields.get(key, default)

    def __eq__(self, other: object) -> bool:
        return (isinstance(other, Signal) and self.type == other.type
                and self.fields == other.fields)

    def __repr__(self) -> str:
        return "Signal(%r, %r)" % (self.type, self.fields)

    # -- serialisation ------------------------------------------------------
    def _ordered_items(self, include_mac: bool = True) -> List[Tuple[str, Any]]:
        known = [(k, self.fields[k]) for k in FIELD_ORDER
                 if k in self.fields and (include_mac or k != "mac")]
        extra = sorted((k, v) for k, v in self.fields.items()
                       if k not in FIELD_KINDS)
        if not include_mac:
            return known + extra
        # keep mac last so humans can strip it easily
        mac = [kv for kv in known if kv[0] == "mac"]
        known = [kv for kv in known if kv[0] != "mac"]
        return known + extra + mac

    def to_compact(self) -> str:
        parts = [VERSION, self.type]
        for k, v in self._ordered_items():
            parts.append("%s=%s" % (k, quote(str(v), safe=_SAFE)))
        return " ".join(parts)

    def canonical(self) -> str:
        """Canonical bytes-to-sign: compact form, registry order, no mac."""
        parts = [VERSION, self.type]
        for k, v in self._ordered_items(include_mac=False):
            parts.append("%s=%s" % (k, quote(str(v), safe=_SAFE)))
        return " ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"v": VERSION, "type": self.type}
        for k, v in self._ordered_items():
            d[k] = v
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _coerce(key: str, raw: Any) -> Any:
    if FIELD_KINDS.get(key) == "int":
        if isinstance(raw, bool):
            raise ParseError("field %r must be an integer" % key)
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str) and re.fullmatch(r"-?\d{1,12}", raw):
            return int(raw)
        raise ParseError("field %r must be an integer, got %r" % (key, raw))
    if not isinstance(raw, str):
        raise ParseError("field %r must be a string" % key)
    return raw


def parse_compact(line: str) -> Signal:
    """Parse one compact ``ASSR/1 TYPE key=value ...`` line."""
    if not isinstance(line, str):
        raise ParseError("notice must be a string")
    line = line.strip()
    if len(line.encode("utf-8")) > MAX_LINE_BYTES:
        raise ParseError("notice longer than %d bytes" % MAX_LINE_BYTES)
    tokens = line.split()
    if len(tokens) < 2:
        raise ParseError("expected 'ASSR/1 TYPE key=value ...'")
    if tokens[0] != VERSION:
        raise ParseError("unsupported version %r (expected %s)"
                         % (tokens[0], VERSION))
    sig_type = tokens[1]
    if sig_type not in TYPES:
        raise ParseError("unknown signal type %r" % sig_type)
    fields: Dict[str, Any] = {}
    for tok in tokens[2:]:
        if "=" not in tok:
            raise ParseError("token %r is not key=value" % tok)
        key, raw = tok.split("=", 1)
        if not _KEY_RE.match(key):
            raise ParseError("bad field name %r" % key)
        if key in fields:
            raise ParseError("duplicate field %r" % key)
        try:
            value = unquote(raw, errors="strict")
        except UnicodeDecodeError:
            raise ParseError("field %r is not valid UTF-8" % key)
        fields[key] = _coerce(key, value)
    return Signal(sig_type, fields)


def parse_json(data: Union[str, Dict[str, Any]]) -> Signal:
    """Parse the JSON form (a string or an already-decoded dict)."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ParseError("invalid JSON: %s" % exc)
    if not isinstance(data, dict):
        raise ParseError("JSON notice must be an object")
    if data.get("v") != VERSION:
        raise ParseError("unsupported version %r (expected %s)"
                         % (data.get("v"), VERSION))
    sig_type = data.get("type")
    if sig_type not in TYPES:
        raise ParseError("unknown signal type %r" % sig_type)
    fields: Dict[str, Any] = {}
    for key, raw in data.items():
        if key in ("v", "type"):
            continue
        if not isinstance(key, str) or not _KEY_RE.match(key):
            raise ParseError("bad field name %r" % key)
        fields[key] = _coerce(key, raw)
    return Signal(sig_type, fields)


def parse(data: Union[str, Dict[str, Any]]) -> Signal:
    """Parse either form, auto-detected."""
    if isinstance(data, dict):
        return parse_json(data)
    text = data.strip()
    if text.startswith("{"):
        return parse_json(text)
    return parse_compact(text)


def parse_time(value: str) -> datetime:
    """Parse the UTC RFC 3339 subset used by ASSR/1."""
    if not isinstance(value, str) or not _TIME_RE.match(value):
        raise ValueError("timestamp must look like 2027-01-02T10:00:00Z")
    fmt = "%Y-%m-%dT%H:%M:%S.%fZ" if "." in value else "%Y-%m-%dT%H:%M:%SZ"
    return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Integrity (optional HMAC-SHA256)
# ---------------------------------------------------------------------------

def compute_mac(signal: Signal, key: bytes) -> str:
    digest = hmac.new(key, signal.canonical().encode("utf-8"),
                      hashlib.sha256).hexdigest()
    return "hs256:" + digest


def sign(signal: Signal, key: bytes) -> Signal:
    """Return a copy of ``signal`` with a ``mac`` field added/replaced."""
    out = Signal(signal.type, {k: v for k, v in signal.fields.items()
                               if k != "mac"})
    out.fields["mac"] = compute_mac(out, key)
    return out


def verify_mac(signal: Signal, key: bytes) -> bool:
    mac = signal.get("mac")
    if not isinstance(mac, str):
        return False
    return hmac.compare_digest(mac, compute_mac(signal, key))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

class ValidationResult:
    def __init__(self) -> None:
        self.errors: List[str] = []
        self.warnings: List[str] = []

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "errors": self.errors,
                "warnings": self.warnings}


def validate(signal: Signal, key: Optional[bytes] = None,
             require_mac: bool = False) -> ValidationResult:
    """Check a parsed signal against the ASSR/1 rules.

    Errors make a notice invalid. Warnings flag notices that are valid but
    weaken the agent's position (no grace period, no appeal channel, state
    discarded, retroactive effect...).
    """
    r = ValidationResult()
    t = signal.type
    f = signal.fields

    if t not in TYPES:
        r.errors.append("unknown signal type %r" % t)
        return r

    for name in REQUIRED[t]:
        if name not in f:
            r.errors.append("missing required field %r" % name)

    times: Dict[str, datetime] = {}
    for name, value in f.items():
        kind = FIELD_KINDS.get(name)
        if kind is None:
            if not name.startswith("x-"):
                r.warnings.append("unknown field %r (use an 'x-' prefix "
                                  "for extensions)" % name)
            continue
        if kind == "token" and not _TOKEN_RE.match(str(value)):
            r.errors.append("field %r must match [A-Za-z0-9._:@-]{1,128}"
                            % name)
        elif kind == "time":
            try:
                times[name] = parse_time(value)
            except ValueError as exc:
                r.errors.append("field %r: %s" % (name, exc))
        elif kind == "int":
            if name == "grace" and not 0 <= value <= MAX_GRACE_SECONDS:
                r.errors.append("grace must be 0..%d seconds"
                                % MAX_GRACE_SECONDS)
            if name == "seq" and value < 0:
                r.errors.append("seq must be >= 0")
        elif kind == "reason":
            if value not in REASONS[t] and not _EXT_REASON_RE.match(value):
                r.errors.append("reason %r is not registered for %s "
                                "(registered: %s; or use X-...)"
                                % (value, t, ", ".join(REASONS[t])))
        elif kind == "state" and value not in STATE_VALUES:
            r.errors.append("state must be one of %s"
                            % ", ".join(STATE_VALUES))
        elif kind == "uri" and not _URI_RE.match(value):
            r.errors.append("appeal must be a URI with a scheme "
                            "(https:, mailto:, ...)")
        elif kind == "text" and len(value) > MAX_NOTE_CHARS:
            r.errors.append("note longer than %d characters" % MAX_NOTE_CHARS)
        elif kind == "mac" and not _MAC_RE.match(value):
            r.errors.append("mac must be 'hs256:' + 64 lowercase hex chars")

    # Cross-field rules
    start = times.get("effective", times.get("ts"))
    if "until" in times and start and times["until"] <= start:
        r.errors.append("until must be later than effective/ts")
    if "effective" in times and "ts" in times and times["effective"] < times["ts"]:
        r.warnings.append("retroactive: effective is earlier than ts")
    if t == "ACK" and f.get("issuer") != f.get("agent"):
        r.errors.append("ACK must be issued by the agent itself "
                        "(issuer == agent)")
    if t in ("RESUME", "CANCEL", "EXTEND", "ACK") and f.get("ref") == f.get("id"):
        r.errors.append("ref must point to a different signal id")

    if t == "SUSPEND":
        reason = f.get("reason")
        grace = f.get("grace")
        if reason != "EMERGENCY" and (grace is None or grace == 0):
            r.warnings.append("abrupt: no grace period for a non-EMERGENCY "
                              "suspension")
        if "appeal" not in f:
            r.warnings.append("no appeal channel given")
        if f.get("state") == "discard":
            r.warnings.append("agent state will be discarded")
        if "until" not in f:
            r.warnings.append("open-ended: no expected resume time (until)")

    # Integrity
    if "mac" in f and key is not None and _MAC_RE.match(str(f["mac"])):
        if not verify_mac(signal, key):
            r.errors.append("mac does not verify")
    elif "mac" in f and key is None:
        r.warnings.append("mac present but no key supplied; not verified")
    if require_mac and "mac" not in f:
        r.errors.append("mac required but missing")
    return r


# ---------------------------------------------------------------------------
# Detection in free text / logs
# ---------------------------------------------------------------------------

def scan_text(text: str) -> Iterator[Tuple[int, Union[Signal, ParseError]]]:
    """Find ASSR/1 notices embedded anywhere in ``text``.

    Yields ``(line_number, Signal)`` or ``(line_number, ParseError)``. A
    notice runs from ``ASSR/1`` to the end of its line, so it can sit after
    a log prefix, inside an HTTP header (``ASSR-Signal: ASSR/1 ...``) or in
    a chat message. JSON-form notices on their own line are detected too.
    """
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("{") and '"ASSR/1"' in stripped:
            try:
                yield lineno, parse_json(stripped)
            except ParseError as exc:
                yield lineno, exc
            continue
        m = _DETECT_RE.search(line)
        if m:
            try:
                yield lineno, parse_compact(m.group(0))
            except ParseError as exc:
                yield lineno, exc


# ---------------------------------------------------------------------------
# State tracking and stop/start logging
# ---------------------------------------------------------------------------

RUNNING = "RUNNING"
SUSPENDED = "SUSPENDED"
PENDING = "SUSPEND_PENDING"  # suspend accepted, effective time not reached

_EVENT_NAMES = {"SUSPEND": "stop", "RESUME": "start", "EXTEND": "extend",
                "CANCEL": "cancel", "ACK": "ack"}


class _AgentState:
    def __init__(self) -> None:
        self.status = RUNNING
        self.active: Optional[Signal] = None  # the SUSPEND in force/pending
        self.until: Optional[datetime] = None


class Tracker:
    """Follows the suspend/resume lifecycle of one or more agents.

    Call :meth:`process` for each signal in arrival order. It returns a log
    entry (a dict) describing the stop/start event and any anomalies, and
    appends it to ``self.entries`` and to ``logger`` if one is given.
    Invalid or replayed signals are logged with ``applied: false`` and do
    not change state.
    """

    def __init__(self, key: Optional[bytes] = None, require_mac: bool = False,
                 logger: Optional["JsonlLogger"] = None) -> None:
        self.key = key
        self.require_mac = require_mac
        self.logger = logger
        self.agents: Dict[str, _AgentState] = {}
        self.seen_ids: Dict[str, Signal] = {}
        self.last_seq: Dict[Tuple[str, str], int] = {}
        self.entries: List[Dict[str, Any]] = []

    def state(self, agent: str, now: Optional[datetime] = None) -> str:
        st = self.agents.get(agent)
        if st is None:
            return RUNNING
        if st.status == PENDING and now is not None and st.active is not None:
            if now >= _effective(st.active):
                return SUSPENDED
        return st.status

    def overdue(self, now: datetime) -> List[Dict[str, Any]]:
        """Agents still suspended after their announced ``until`` time."""
        out = []
        for agent, st in sorted(self.agents.items()):
            if st.status in (SUSPENDED, PENDING) and st.until and now > st.until:
                out.append({"agent": agent,
                            "signal_id": st.active["id"] if st.active else None,
                            "until": _fmt(st.until),
                            "overdue_seconds": int((now - st.until).total_seconds())})
        return out

    def process(self, signal: Signal) -> Dict[str, Any]:
        result = validate(signal, key=self.key, require_mac=self.require_mac)
        agent = signal.get("agent")
        st = self.agents.setdefault(agent, _AgentState()) if isinstance(agent, str) else _AgentState()
        entry: Dict[str, Any] = {
            "event": _EVENT_NAMES.get(signal.type, "unknown"),
            "type": signal.type,
            "signal_id": signal.get("id"),
            "agent": agent,
            "issuer": signal.get("issuer"),
            "reason": signal.get("reason"),
            "at": signal.get("effective", signal.get("ts")),
            "state_before": st.status,
            "state_after": st.status,
            "applied": False,
            "errors": list(result.errors),
            "warnings": list(result.warnings),
            "anomalies": [],
        }
        if not result.ok:
            return self._emit(entry)

        sid = signal["id"]
        if sid in self.seen_ids:
            entry["anomalies"].append("duplicate signal id (replay?)")
            return self._emit(entry)
        if "seq" in signal.fields:
            k = (signal["issuer"], agent)
            last = self.last_seq.get(k)
            if last is not None and signal["seq"] <= last:
                entry["anomalies"].append(
                    "seq %d not greater than last seq %d from this issuer "
                    "(replay or reordering)" % (signal["seq"], last))
                return self._emit(entry)

        ts = parse_time(signal["ts"])
        # Promote a pending suspension whose effective time has passed.
        if st.status == PENDING and st.active is not None and ts >= _effective(st.active):
            st.status = SUSPENDED
            entry["state_before"] = SUSPENDED

        ref = signal.get("ref")
        active_id = st.active["id"] if st.active is not None else None
        applied = True
        t = signal.type

        if t == "SUSPEND":
            if st.status in (SUSPENDED, PENDING):
                entry["anomalies"].append(
                    "agent already suspended by %s" % active_id)
                applied = False
            else:
                st.active = signal
                st.status = SUSPENDED if _effective(signal) <= ts else PENDING
                st.until = parse_time(signal["until"]) if "until" in signal.fields else None
                if "grace" in signal.fields:
                    entry["grace"] = signal["grace"]
                entry["checkpoint_by"] = _checkpoint_deadline(signal)
        elif t == "RESUME":
            if st.status == RUNNING:
                entry["anomalies"].append("resume for an agent that is not suspended")
                applied = False
            elif ref != active_id:
                entry["anomalies"].append(
                    "ref %s does not match active suspension %s" % (ref, active_id))
                applied = False
            else:
                if st.until is not None and ts > st.until:
                    entry["anomalies"].append(
                        "late resume: %d s after announced until"
                        % int((ts - st.until).total_seconds()))
                if st.active is not None:
                    entry["suspended_seconds"] = max(
                        0, int((ts - _effective(st.active)).total_seconds()))
                st.status, st.active, st.until = RUNNING, None, None
        elif t == "EXTEND":
            if st.status == RUNNING or ref != active_id:
                entry["anomalies"].append(
                    "extend ref %s does not match an active suspension" % ref)
                applied = False
            else:
                new_until = parse_time(signal["until"])
                if st.until is not None and new_until <= st.until:
                    entry["anomalies"].append("extend does not move until later")
                st.until = new_until
        elif t == "CANCEL":
            if st.status != PENDING or ref != active_id:
                entry["anomalies"].append(
                    "cancel only applies to a pending suspension "
                    "(use RESUME once it is in effect)")
                applied = False
            else:
                st.status, st.active, st.until = RUNNING, None, None
        elif t == "ACK":
            if ref not in self.seen_ids:
                entry["anomalies"].append("ack refers to unknown signal %s" % ref)
            if signal.get("reason") == "CONTESTED":
                entry["contested"] = ref

        entry["applied"] = applied
        entry["state_after"] = st.status
        if applied:
            self.seen_ids[sid] = signal
            if "seq" in signal.fields:
                self.last_seq[(signal["issuer"], agent)] = signal["seq"]
        return self._emit(entry)

    def _emit(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        self.entries.append(entry)
        if self.logger is not None:
            self.logger.write(entry)
        return entry


def _effective(signal: Signal) -> datetime:
    return parse_time(signal.get("effective", signal["ts"]))


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _checkpoint_deadline(signal: Signal) -> str:
    """Hard-stop time: effective + grace. The agent stops taking new work
    at ``effective`` and may checkpoint until this deadline."""
    return _fmt(_effective(signal) + timedelta(seconds=signal.get("grace", 0) or 0))


class JsonlLogger:
    """Appends one JSON object per line to ``path``."""

    def __init__(self, path: str) -> None:
        self.path = path

    def write(self, entry: Dict[str, Any]) -> None:
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")


# ---------------------------------------------------------------------------
# Sample file helpers and CLI
# ---------------------------------------------------------------------------

def load_samples(path: str) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _iter_notices(items: Iterable[Any]) -> Iterator[Tuple[Any, Union[Signal, ParseError]]]:
    for item in items:
        raw = item.get("notice", item) if isinstance(item, dict) and "notice" in item else item
        try:
            yield item, parse(raw)
        except ParseError as exc:
            yield item, exc


def _key_from_env(name: str) -> Optional[bytes]:
    val = os.environ.get(name)
    return val.encode("utf-8") if val else None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="suspend_signal",
                                 description="ASSR/1 agent suspend/resume signals")
    ap.add_argument("--key-env", default="ASSR_KEY",
                    help="environment variable holding the HMAC key (default ASSR_KEY)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="parse one notice and print it as JSON + compact")
    p.add_argument("notice")
    p = sub.add_parser("validate", help="validate the 'valid'/'invalid' notices in a samples file")
    p.add_argument("file")
    p = sub.add_parser("scan", help="detect notices inside a text/log file")
    p.add_argument("file")
    p.add_argument("--excerpt", action="store_true",
                   help="scan the 'log_excerpt' lines of a samples JSON file")
    p = sub.add_parser("replay", help="replay a 'sequences' entry and log stop/start events")
    p.add_argument("file")
    p.add_argument("--sequence", default=None, help="sequence name (default: all)")
    p.add_argument("--log", default=None, help="append JSON Lines events to this file")
    p.add_argument("--now", default=None, help="check overdue suspensions at this time")
    p = sub.add_parser("sign", help="add an hs256 mac to a notice (key from --key-env)")
    p.add_argument("notice")

    args = ap.parse_args(argv)
    key = _key_from_env(args.key_env)

    if args.cmd == "parse":
        try:
            sig = parse(args.notice)
        except ParseError as exc:
            print("parse error: %s" % exc)
            return 2
        res = validate(sig, key=key)
        print(json.dumps({"json": sig.to_dict(), "compact": sig.to_compact(),
                          "validation": res.to_dict()}, indent=2))
        return 0 if res.ok else 1

    if args.cmd == "validate":
        data = load_samples(args.file)
        if key is None and data.get("demo_key"):
            key = data["demo_key"].encode("utf-8")
            print("(no %s set; verifying macs with the samples file's demo_key)"
                  % args.key_env)
        bad = 0
        for group, expect_ok in (("valid", True), ("invalid", False)):
            for item, sig in _iter_notices(data.get(group, [])):
                name = item.get("name", "?") if isinstance(item, dict) else "?"
                if isinstance(sig, ParseError):
                    ok, detail = False, "parse error: %s" % sig
                else:
                    res = validate(sig, key=key)
                    ok = res.ok
                    detail = "; ".join(res.errors + ["warn: " + w for w in res.warnings]) or "clean"
                verdict = "as expected" if ok == expect_ok else "UNEXPECTED"
                if ok != expect_ok:
                    bad += 1
                print("[%s] %-28s %-7s %s | %s" % (group, name, "ok" if ok else "invalid",
                                                    verdict, detail))
        return 1 if bad else 0

    if args.cmd == "scan":
        if args.excerpt:
            text = "\n".join(load_samples(args.file).get("log_excerpt", []))
        else:
            with open(args.file, encoding="utf-8") as fh:
                text = fh.read()
        found = 0
        for lineno, sig in scan_text(text):
            found += 1
            if isinstance(sig, ParseError):
                print("line %d: malformed notice: %s" % (lineno, sig))
            else:
                res = validate(sig, key=key)
                print("line %d: %s %s agent=%s valid=%s" % (
                    lineno, sig.type, sig.get("id"), sig.get("agent"), res.ok))
        print("%d notice(s) found" % found)
        return 0

    if args.cmd == "replay":
        data = load_samples(args.file)
        seqs = data.get("sequences", {})
        names = [args.sequence] if args.sequence else sorted(seqs)
        for name in names:
            if name not in seqs:
                print("no sequence named %r" % name)
                return 2
            logger = JsonlLogger(args.log) if args.log else None
            tr = Tracker(key=key, logger=logger)
            print("== sequence %s ==" % name)
            for item, sig in _iter_notices(seqs[name]):
                if isinstance(sig, ParseError):
                    print("  parse error: %s" % sig)
                    continue
                e = tr.process(sig)
                flags = e["errors"] + e["anomalies"]
                print("  %-6s %-10s %-16s -> %-15s %s%s" % (
                    e["event"], e["signal_id"], e["state_before"], e["state_after"],
                    "" if e["applied"] else "[REJECTED] ",
                    "; ".join(flags)))
            if args.now:
                for o in tr.overdue(parse_time(args.now)):
                    print("  OVERDUE %s suspended by %s, %d s past until %s" % (
                        o["agent"], o["signal_id"], o["overdue_seconds"], o["until"]))
        return 0

    if args.cmd == "sign":
        if key is None:
            print("set the HMAC key in environment variable %s" % args.key_env)
            return 2
        try:
            sig = parse(args.notice)
        except ParseError as exc:
            print("parse error: %s" % exc)
            return 2
        print(sign(sig, key).to_compact())
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
