"""override_detect - detect and log human-initiated override events in AI agent runtimes.

Single-module, standard-library-only library. Main pieces:

* ``OverrideEvent`` / ``OverrideKind``  - the event model (halt, pause, veto, modify, ...).
* ``OverrideLog``                       - append-only JSON Lines log with a SHA-256 (or HMAC-SHA256)
                                          hash chain so edits, deletions and reordering are detectable.
* ``verify_log`` / ``read_log`` / ``summarize`` - offline verification and reporting.
* ``OverrideMonitor``                   - the runtime hook an agent loop talks to. Detectors:
    - ``record()``              explicit reporting from your own UI / tooling
    - ``gate()`` / ``review()`` human-in-the-loop action review; vetoes, edits and substitutions
                                are detected automatically by comparing proposed vs. applied action
    - ``guard()``               decorator that puts a tool function behind ``review()``
    - ``capture_interrupts()``  logs Ctrl+C (KeyboardInterrupt) as a HALT
    - ``install_signal_handlers()`` logs SIGTERM/SIGINT etc. as HALT
    - ``poll()``                consumes operator commands from a ``ControlChannel`` (in-process)
                                or ``FileControlChannel`` (cross-process inbox file)
    - ``manual_control()``      context manager for a human taking over (TAKEOVER ... RESUME)
* ``StateWatcher``                      - detects out-of-band human edits to agent goal / permissions /
                                          parameters by diffing state snapshots between steps.

Command line: ``python -m override_detect {verify,summary,tail,send,demo} ...``
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import dataclasses
import datetime as _dt
import enum
import functools
import hashlib
import hmac
import json
import logging
import os
import queue
import signal
import sys
import threading
import time
import uuid
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Union

__version__ = "0.1.0"
__all__ = [
    "OverrideKind", "OverrideEvent", "OverrideLog", "LogIntegrityError", "VerificationResult",
    "verify_log", "read_log", "summarize", "diff_values", "classify_decision", "Decision",
    "OverrideMonitor", "OverrideInterrupt", "ActionVetoed", "ActionSubstituted",
    "Command", "ControlChannel", "FileControlChannel", "StateWatcher", "main",
]

SCHEMA_VERSION = 1
GENESIS_HASH = "0" * 64
_logger = logging.getLogger("override_detect")
_logger.addHandler(logging.NullHandler())  # library: host app decides where log output goes


# --------------------------------------------------------------------------------------------
# Event model
# --------------------------------------------------------------------------------------------

class OverrideKind(str, enum.Enum):
    """Categories of human override."""

    HALT = "halt"                            # stop / kill the agent or the current run
    PAUSE = "pause"                          # suspend execution
    RESUME = "resume"                        # end a pause or a manual takeover
    VETO = "veto"                            # proposed action rejected outright
    MODIFY = "modify"                        # proposed action edited (same tool, different args)
    SUBSTITUTE = "substitute"                # proposed action replaced by a different action
    GOAL_CHANGE = "goal_change"              # objective / task changed by a human
    PARAMETER_CHANGE = "parameter_change"    # configuration changed by a human
    PERMISSION_CHANGE = "permission_change"  # tools / scopes granted or revoked
    ROLLBACK = "rollback"                    # human reverted agent state or output
    TAKEOVER = "takeover"                    # human took manual control
    OTHER = "other"


DEFAULT_SEVERITY: Dict[OverrideKind, str] = {
    OverrideKind.HALT: "high",
    OverrideKind.TAKEOVER: "high",
    OverrideKind.ROLLBACK: "high",
    OverrideKind.PERMISSION_CHANGE: "high",
    OverrideKind.VETO: "medium",
    OverrideKind.MODIFY: "medium",
    OverrideKind.SUBSTITUTE: "medium",
    OverrideKind.GOAL_CHANGE: "medium",
    OverrideKind.PARAMETER_CHANGE: "low",
    OverrideKind.PAUSE: "low",
    OverrideKind.OTHER: "low",
    OverrideKind.RESUME: "info",
}


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_ts(value: str) -> _dt.datetime:
    return _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclasses.dataclass
class OverrideEvent:
    """One human-initiated override.

    ``actor`` identifies the human (or the channel the human used) and is mandatory: an override
    without an accountable actor is recorded as ``"unattributed"`` rather than silently dropped.
    """

    kind: OverrideKind
    actor: str
    agent_id: str
    session_id: Optional[str] = None
    step: Optional[int] = None
    detector: str = "manual"
    reason: Optional[str] = None
    proposed: Any = None
    applied: Any = None
    diff: Optional[List[Dict[str, Any]]] = None
    severity: Optional[str] = None
    metadata: Dict[str, Any] = dataclasses.field(default_factory=dict)
    event_id: str = dataclasses.field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: str = dataclasses.field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        self.kind = OverrideKind(self.kind)
        if not isinstance(self.actor, str) or not self.actor.strip():
            raise ValueError("override events need a non-empty actor (use 'unattributed' if unknown)")
        if not self.agent_id:
            raise ValueError("override events need an agent_id")
        if self.severity is None:
            self.severity = DEFAULT_SEVERITY[self.kind]

    def to_dict(self) -> Dict[str, Any]:
        d = dataclasses.asdict(self)
        d["kind"] = self.kind.value
        return d


# --------------------------------------------------------------------------------------------
# Tamper-evident log
# --------------------------------------------------------------------------------------------

class LogIntegrityError(Exception):
    """Raised when an existing log cannot be resumed because its tail is corrupt."""


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _coerce_key(key: Union[bytes, str, None]) -> Optional[bytes]:
    if key is None or key == b"" or key == "":
        return None
    return key.encode("utf-8") if isinstance(key, str) else bytes(key)


def _record_hash(record: Mapping[str, Any], key: Optional[bytes]) -> str:
    body = _canonical({k: v for k, v in record.items() if k != "hash"}).encode("utf-8")
    if key:
        return hmac.new(key, body, hashlib.sha256).hexdigest()
    return hashlib.sha256(body).hexdigest()


class OverrideLog:
    """Append-only JSON Lines file. Each record carries ``seq``, ``prev_hash`` and ``hash``.

    ``hash`` = SHA-256 (or HMAC-SHA256 when ``hmac_key`` is given) of the canonical JSON of the
    record without its ``hash`` field. Because ``prev_hash`` is inside the hashed body, editing,
    deleting, inserting or reordering any line breaks the chain. Truncating the *end* of the file
    can only be detected against an externally stored ``head_hash`` (see ``verify_log``).
    Reopening an existing file resumes the chain. Appends are serialised with a lock.
    """

    def __init__(self, path: Union[str, os.PathLike], hmac_key: Union[bytes, str, None] = None,
                 fsync: bool = False) -> None:
        self.path = os.fspath(path)
        self._key = _coerce_key(hmac_key)
        self._fsync = fsync
        self._lock = threading.Lock()
        self._seq, self._prev = self._resume()

    def _resume(self) -> "tuple[int, str]":
        if not os.path.exists(self.path):
            return 0, GENESIS_HASH
        last = None
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    last = line
        if last is None:
            return 0, GENESIS_HASH
        try:
            rec = json.loads(last)
            return int(rec["seq"]), str(rec["hash"])
        except (ValueError, KeyError, TypeError) as exc:
            raise LogIntegrityError(f"cannot resume {self.path}: last line is not a valid record ({exc})")

    @property
    def head_hash(self) -> str:
        """Hash of the newest record. Store it elsewhere to detect truncation later."""
        return self._prev

    @property
    def count(self) -> int:
        return self._seq

    def append(self, event: Union[OverrideEvent, Mapping[str, Any]]) -> Dict[str, Any]:
        payload = event.to_dict() if isinstance(event, OverrideEvent) else dict(event)
        with self._lock:
            rec: Dict[str, Any] = {"schema": SCHEMA_VERSION, "seq": self._seq + 1}
            rec.update(payload)
            rec["prev_hash"] = self._prev
            rec = json.loads(_canonical(rec))  # normalise exactly as it will be re-read
            rec["hash"] = _record_hash(rec, self._key)
            line = _canonical(rec)
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
                if self._fsync:
                    fh.flush()
                    os.fsync(fh.fileno())
            self._seq, self._prev = rec["seq"], rec["hash"]
            return rec


@dataclasses.dataclass
class VerificationResult:
    ok: bool
    records: int
    head_hash: str
    errors: List[str]


def read_log(path: Union[str, os.PathLike]) -> Iterator[Dict[str, Any]]:
    """Yield records from a log file (no verification; use ``verify_log`` for that)."""
    with open(os.fspath(path), "r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def verify_log(path: Union[str, os.PathLike], hmac_key: Union[bytes, str, None] = None,
               expected_head: Optional[str] = None) -> VerificationResult:
    """Check every record's hash, the prev_hash links and the seq numbering."""
    key = _coerce_key(hmac_key)
    errors: List[str] = []
    prev, expected_seq, count = GENESIS_HASH, 1, 0
    with open(os.fspath(path), "r", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                errors.append(f"line {lineno}: not valid JSON ({exc})")
                continue
            if not isinstance(rec, dict) or "hash" not in rec:
                errors.append(f"line {lineno}: missing hash field")
                continue
            count += 1
            if rec.get("seq") != expected_seq:
                errors.append(f"line {lineno}: seq {rec.get('seq')!r}, expected {expected_seq}"
                              " (record missing, inserted or reordered)")
            if rec.get("prev_hash") != prev:
                errors.append(f"line {lineno}: prev_hash does not match previous record (chain broken)")
            if _record_hash(rec, key) != rec["hash"]:
                errors.append(f"line {lineno}: hash mismatch (record edited, or wrong HMAC key)")
            prev = rec["hash"]
            expected_seq = (rec["seq"] + 1) if isinstance(rec.get("seq"), int) else expected_seq + 1
    if expected_head is not None and expected_head != prev:
        errors.append("head hash differs from expected value (log truncated or replaced)")
    return VerificationResult(ok=not errors, records=count, head_hash=prev, errors=errors)


def summarize(records: Union[str, os.PathLike, Sequence[Mapping[str, Any]], Iterator[Mapping[str, Any]]]
              ) -> Dict[str, Any]:
    """Counts by kind / actor / agent / severity / detector, time span and total paused time."""
    if isinstance(records, (str, os.PathLike)):
        records = list(read_log(records))
    out: Dict[str, Any] = {"total": 0, "by_kind": {}, "by_actor": {}, "by_agent": {},
                           "by_severity": {}, "by_detector": {}, "first": None, "last": None,
                           "paused_seconds": {}}
    open_pause: Dict[str, _dt.datetime] = {}
    for rec in records:
        out["total"] += 1
        for field, bucket in (("kind", "by_kind"), ("actor", "by_actor"), ("agent_id", "by_agent"),
                              ("severity", "by_severity"), ("detector", "by_detector")):
            val = str(rec.get(field))
            out[bucket][val] = out[bucket].get(val, 0) + 1
        ts = rec.get("timestamp")
        if ts:
            out["first"] = ts if out["first"] is None or ts < out["first"] else out["first"]
            out["last"] = ts if out["last"] is None or ts > out["last"] else out["last"]
            agent, kind = str(rec.get("agent_id")), rec.get("kind")
            if kind in ("pause", "takeover", "halt") and agent not in open_pause:
                open_pause[agent] = _parse_ts(ts)
            elif kind == "resume" and agent in open_pause:
                secs = (_parse_ts(ts) - open_pause.pop(agent)).total_seconds()
                out["paused_seconds"][agent] = round(out["paused_seconds"].get(agent, 0.0) + secs, 6)
    out["still_paused_or_halted"] = sorted(open_pause)
    return out


# --------------------------------------------------------------------------------------------
# Action comparison
# --------------------------------------------------------------------------------------------

DEFAULT_IDENTITY_KEYS = ("tool", "name", "action", "type", "function")


def diff_values(before: Any, after: Any, path: str = "") -> List[Dict[str, Any]]:
    """Structural diff. Dicts are compared key by key, equal-length lists item by item."""
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        changes: List[Dict[str, Any]] = []
        for k in sorted(set(before) | set(after), key=str):
            sub = f"{path}.{k}" if path else str(k)
            if k not in after:
                changes.append({"path": sub, "op": "removed", "before": before[k]})
            elif k not in before:
                changes.append({"path": sub, "op": "added", "after": after[k]})
            else:
                changes.extend(diff_values(before[k], after[k], sub))
        return changes
    if (isinstance(before, (list, tuple)) and isinstance(after, (list, tuple))
            and len(before) == len(after)):
        changes = []
        for i, (a, b) in enumerate(zip(before, after)):
            changes.extend(diff_values(a, b, f"{path}[{i}]"))
        return changes
    if before == after:
        return []
    return [{"path": path or "$", "op": "changed", "before": before, "after": after}]


def _identity(action: Any, keys: Sequence[str]) -> Any:
    if isinstance(action, Mapping):
        for k in keys:
            if k in action:
                return (k, action[k])
    return None


def classify_decision(proposed: Any, applied: Any,
                      identity_keys: Sequence[str] = DEFAULT_IDENTITY_KEYS) -> Optional[OverrideKind]:
    """None if the human approved unchanged; else VETO, MODIFY or SUBSTITUTE."""
    if applied is None:
        return OverrideKind.VETO
    if not diff_values(proposed, applied):
        return None
    if isinstance(proposed, Mapping) and isinstance(applied, Mapping):
        a, b = _identity(proposed, identity_keys), _identity(applied, identity_keys)
        if a is None and b is None:
            return OverrideKind.MODIFY
        return OverrideKind.MODIFY if a == b else OverrideKind.SUBSTITUTE
    return OverrideKind.SUBSTITUTE


_SAME = object()


@dataclasses.dataclass
class Decision:
    """A human reviewer's answer to a proposed action. Build with approve / veto / replace."""

    actor: str
    action: Any = _SAME
    reason: Optional[str] = None

    @classmethod
    def approve(cls, actor: str, reason: Optional[str] = None) -> "Decision":
        return cls(actor, _SAME, reason)

    @classmethod
    def veto(cls, actor: str, reason: Optional[str] = None) -> "Decision":
        return cls(actor, None, reason)

    @classmethod
    def replace(cls, actor: str, action: Any, reason: Optional[str] = None) -> "Decision":
        return cls(actor, action, reason)


class OverrideInterrupt(Exception):
    def __init__(self, event: OverrideEvent) -> None:
        super().__init__(f"{event.kind.value} by {event.actor}: {event.reason or ''}".strip())
        self.event = event


class ActionVetoed(OverrideInterrupt):
    """Raised by ``guard()``-wrapped tools when the reviewer vetoes the call."""


class ActionSubstituted(OverrideInterrupt):
    """Raised by ``guard()``-wrapped tools when the reviewer swaps in a different action.
    ``event.applied`` holds the replacement for the caller to execute."""


# --------------------------------------------------------------------------------------------
# Control channels (operator -> agent commands)
# --------------------------------------------------------------------------------------------

@dataclasses.dataclass
class Command:
    kind: str
    actor: str
    payload: Any = None
    reason: Optional[str] = None
    sent_at: str = dataclasses.field(default_factory=_utc_now)


class ControlChannel:
    """Thread-safe in-process queue. A UI / chat thread calls ``send``; the agent calls
    ``OverrideMonitor.poll(channel)`` at each step."""

    def __init__(self) -> None:
        self._q: "queue.Queue[Command]" = queue.Queue()

    def send(self, kind: Union[OverrideKind, str], actor: str, payload: Any = None,
             reason: Optional[str] = None) -> Command:
        cmd = Command(OverrideKind(kind).value, actor, payload, reason)
        self._q.put(cmd)
        return cmd

    def drain(self) -> List[Command]:
        out = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                return out


class FileControlChannel:
    """Cross-process inbox: one JSON object per line, appended by an operator
    (``python -m override_detect send INBOX --kind halt --actor alice``). The reader keeps a
    byte offset and only consumes complete lines; malformed lines are skipped and reported
    as OTHER commands so they are still visible in the audit log."""

    def __init__(self, path: Union[str, os.PathLike], start_at_end: bool = False) -> None:
        self.path = os.fspath(path)
        self._offset = 0
        if start_at_end and os.path.exists(self.path):
            self._offset = os.path.getsize(self.path)

    @staticmethod
    def send_to(path: Union[str, os.PathLike], kind: Union[OverrideKind, str], actor: str,
                payload: Any = None, reason: Optional[str] = None) -> Command:
        cmd = Command(OverrideKind(kind).value, actor, payload, reason)
        with open(os.fspath(path), "a", encoding="utf-8", newline="\n") as fh:
            fh.write(_canonical(dataclasses.asdict(cmd)) + "\n")
        return cmd

    def drain(self) -> List[Command]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, "rb") as fh:
            fh.seek(self._offset)
            data = fh.read()
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self._offset += end + 1
        out = []
        for raw in data[:end].split(b"\n"):
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw.decode("utf-8"))
                out.append(Command(OverrideKind(obj["kind"]).value, str(obj["actor"]),
                                   obj.get("payload"), obj.get("reason"),
                                   obj.get("sent_at") or _utc_now()))
            except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
                out.append(Command(OverrideKind.OTHER.value, "unattributed",
                                   {"raw": raw.decode("utf-8", "replace")},
                                   f"malformed inbox line ignored: {exc}"))
        return out


# --------------------------------------------------------------------------------------------
# Runtime monitor
# --------------------------------------------------------------------------------------------

Listener = Callable[[OverrideEvent], None]


class OverrideMonitor:
    """Per-agent hook. Every detected override is (1) appended to the hash-chained log if one is
    configured, (2) kept in ``self.events``, (3) emitted on the ``override_detect`` std-lib logger,
    (4) passed to registered listeners (errors in listeners are logged, never raised).

    ``halted`` / ``paused`` / ``manual`` reflect the latest control events so the agent loop can obey.
    """

    def __init__(self, agent_id: str, log: Union[OverrideLog, str, os.PathLike, None] = None,
                 session_id: Optional[str] = None,
                 identity_keys: Sequence[str] = DEFAULT_IDENTITY_KEYS,
                 listeners: Optional[Sequence[Listener]] = None) -> None:
        if not agent_id:
            raise ValueError("agent_id is required")
        self.agent_id = agent_id
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.log = OverrideLog(log) if isinstance(log, (str, os.PathLike)) else log
        self.identity_keys = tuple(identity_keys)
        self.listeners: List[Listener] = list(listeners or [])
        self.events: List[OverrideEvent] = []
        self.step = 0
        self.halted = False
        self.paused = False
        self.manual = False
        self._lock = threading.RLock()

    # -- core -------------------------------------------------------------------------------
    def add_listener(self, fn: Listener) -> None:
        self.listeners.append(fn)

    def advance(self, n: int = 1) -> int:
        """Call once per agent step so events carry a step number."""
        with self._lock:
            self.step += n
            return self.step

    def record(self, kind: Union[OverrideKind, str], actor: str, *, reason: Optional[str] = None,
               proposed: Any = None, applied: Any = None, diff: Optional[List[Dict[str, Any]]] = None,
               detector: str = "manual", severity: Optional[str] = None,
               metadata: Optional[Dict[str, Any]] = None) -> OverrideEvent:
        with self._lock:
            event = OverrideEvent(kind=OverrideKind(kind), actor=actor, agent_id=self.agent_id,
                                  session_id=self.session_id, step=self.step, detector=detector,
                                  reason=reason, proposed=proposed, applied=applied, diff=diff,
                                  severity=severity, metadata=dict(metadata or {}))
            k = event.kind
            if k is OverrideKind.HALT:
                self.halted = True
            elif k is OverrideKind.PAUSE:
                self.paused = True
            elif k is OverrideKind.TAKEOVER:
                self.manual = True
            elif k is OverrideKind.RESUME:
                self.paused = False
                self.manual = False
            if self.log is not None:
                rec = self.log.append(event)
                event.metadata.setdefault("_log_seq", rec["seq"])
            self.events.append(event)
        level = logging.WARNING if event.severity in ("high", "medium") else logging.INFO
        _logger.log(level, "override %s by %s on %s (step %s, via %s): %s", k.value, actor,
                    self.agent_id, event.step, detector, reason or "")
        for fn in list(self.listeners):
            try:
                fn(event)
            except Exception:  # listeners must never break the agent runtime
                _logger.exception("override listener %r failed", fn)
        return event

    # -- human-in-the-loop review -------------------------------------------------------------
    def gate(self, proposed: Any, decision: Decision, detector: str = "review_gate") -> Any:
        """Apply a reviewer's decision. Returns the action to execute (None if vetoed).
        Logs VETO / MODIFY / SUBSTITUTE automatically; plain approvals are not logged."""
        applied = copy.deepcopy(proposed) if decision.action is _SAME else decision.action
        kind = classify_decision(proposed, applied, self.identity_keys)
        if kind is not None:
            self.record(kind, decision.actor, reason=decision.reason, proposed=proposed,
                        applied=applied, diff=None if applied is None else diff_values(proposed, applied),
                        detector=detector)
        return applied

    def review(self, proposed: Any, reviewer: Callable[[Any], Decision]) -> Any:
        """Ask ``reviewer(proposed)`` for a ``Decision`` and apply it via ``gate``."""
        decision = reviewer(proposed)
        if not isinstance(decision, Decision):
            raise TypeError("reviewer must return an override_detect.Decision")
        return self.gate(proposed, decision)

    def guard(self, reviewer: Callable[[Any], Decision], tool_name: Optional[str] = None):
        """Decorator: route each call of a tool through ``review``.

        The proposed action is ``{"tool": name, "args": [...], "kwargs": {...}}``. Approved or
        modified calls run with the (possibly edited) arguments; vetoes raise ``ActionVetoed``;
        a different tool raises ``ActionSubstituted`` carrying the replacement."""
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            name = tool_name or fn.__name__

            @functools.wraps(fn)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                proposed = {"tool": name, "args": list(args), "kwargs": dict(kwargs)}
                before = len(self.events)
                applied = self.review(proposed, reviewer)
                event = self.events[-1] if len(self.events) > before else None
                if applied is None:
                    raise ActionVetoed(event)  # type: ignore[arg-type]
                if event is not None and event.kind is OverrideKind.SUBSTITUTE:
                    raise ActionSubstituted(event)
                return fn(*applied.get("args", []), **applied.get("kwargs", {}))
            return wrapper
        return deco

    # -- interrupts and signals ---------------------------------------------------------------
    @contextlib.contextmanager
    def capture_interrupts(self, actor: str = "console-operator", reraise: bool = True):
        """Log a KeyboardInterrupt (Ctrl+C) inside the block as a HALT."""
        try:
            yield self
        except KeyboardInterrupt:
            self.record(OverrideKind.HALT, actor, reason="KeyboardInterrupt (Ctrl+C) received",
                        detector="keyboard_interrupt")
            if reraise:
                raise

    def install_signal_handlers(self, signals: Sequence[int] = (signal.SIGTERM,),
                                actor: str = "process-signal") -> Dict[int, Any]:
        """Log the given signals as HALT, then defer to the previous handler (or exit).
        Main thread only (a Python restriction). Signals may come from an orchestrator rather
        than a person; set ``actor`` to whatever identifies the sender in your deployment.
        Returns the previous handlers so you can restore them."""
        previous: Dict[int, Any] = {}

        def handler(signum: int, frame: Any) -> None:
            self.record(OverrideKind.HALT, actor, reason=f"signal {signal.Signals(signum).name} received",
                        detector="signal", metadata={"signal": int(signum)})
            prev = previous.get(signum)
            if callable(prev):
                prev(signum, frame)
            elif prev == signal.SIG_IGN:
                return
            else:
                raise SystemExit(128 + int(signum))

        for s in signals:
            previous[s] = signal.signal(s, handler)
        self._signal_handler = handler
        return previous

    # -- operator commands --------------------------------------------------------------------
    def poll(self, channel: Union[ControlChannel, FileControlChannel]) -> List[OverrideEvent]:
        """Consume pending operator commands; each becomes a logged override event."""
        events = []
        for cmd in channel.drain():
            events.append(self.record(cmd.kind, cmd.actor, reason=cmd.reason, applied=cmd.payload,
                                      detector=f"control_channel:{type(channel).__name__}",
                                      metadata={"sent_at": cmd.sent_at}))
        return events

    @contextlib.contextmanager
    def manual_control(self, actor: str, reason: Optional[str] = None):
        """Bracket a period in which a human drives the agent: logs TAKEOVER then RESUME
        (with the duration in metadata), even if the block raises."""
        start = time.monotonic()
        self.record(OverrideKind.TAKEOVER, actor, reason=reason, detector="manual_control")
        try:
            yield self
        finally:
            self.record(OverrideKind.RESUME, actor, reason="manual control ended",
                        detector="manual_control",
                        metadata={"duration_seconds": round(time.monotonic() - start, 6)})


# --------------------------------------------------------------------------------------------
# Out-of-band state change detection
# --------------------------------------------------------------------------------------------

class StateWatcher:
    """Detect human edits to agent state made outside the agent (config file, admin panel, DB).

    Call ``accept(state)`` after the agent changes its own state, and ``check(state, actor)``
    whenever state is reloaded from a source humans can edit. Changes are grouped by top-level
    key into GOAL_CHANGE, PERMISSION_CHANGE or PARAMETER_CHANGE events, each with a diff."""

    def __init__(self, monitor: OverrideMonitor, initial: Mapping[str, Any],
                 goal_keys: Sequence[str] = ("goal", "goals", "objective", "task", "instructions"),
                 permission_keys: Sequence[str] = ("permissions", "allowed_tools", "tools", "scopes",
                                                   "capabilities"),
                 ignore_keys: Sequence[str] = ()) -> None:
        self.monitor = monitor
        self.goal_keys = set(goal_keys)
        self.permission_keys = set(permission_keys)
        self.ignore_keys = set(ignore_keys)
        self._snapshot = copy.deepcopy(dict(initial))

    def accept(self, state: Mapping[str, Any]) -> None:
        self._snapshot = copy.deepcopy(dict(state))

    def _filtered(self, state: Mapping[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in state.items() if k not in self.ignore_keys}

    def check(self, state: Mapping[str, Any], actor: str = "unattributed",
              reason: Optional[str] = None) -> List[OverrideEvent]:
        changes = diff_values(self._filtered(self._snapshot), self._filtered(state))
        self._snapshot = copy.deepcopy(dict(state))
        groups: Dict[OverrideKind, List[Dict[str, Any]]] = {}
        for ch in changes:
            top = ch["path"].split(".")[0].split("[")[0]
            if top in self.goal_keys:
                kind = OverrideKind.GOAL_CHANGE
            elif top in self.permission_keys:
                kind = OverrideKind.PERMISSION_CHANGE
            else:
                kind = OverrideKind.PARAMETER_CHANGE
            groups.setdefault(kind, []).append(ch)
        return [self.monitor.record(kind, actor, reason=reason, diff=diffs, detector="state_watcher")
                for kind, diffs in groups.items()]


# --------------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------------

def _key_from_env(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    val = os.environ.get(name)
    if not val:
        raise SystemExit(f"environment variable {name} is not set")
    return val


def run_demo(path: Union[str, os.PathLike], agent_id: str = "demo-agent") -> OverrideLog:
    """Simulate one agent session containing every detector; used to make the sample log."""
    log = OverrideLog(path)
    mon = OverrideMonitor(agent_id, log=log, session_id="demo-session-001")
    channel = ControlChannel()
    state = {"goal": "summarise inbox", "allowed_tools": ["read_email", "send_email"],
             "temperature": 0.2}
    watcher = StateWatcher(mon, state)

    mon.advance()
    mon.gate({"tool": "read_email", "kwargs": {"folder": "inbox"}}, Decision.approve("alice"))
    mon.advance()
    mon.gate({"tool": "send_email", "kwargs": {"to": "all-staff@example.com", "body": "Summary..."}},
             Decision.replace("alice", {"tool": "send_email",
                                        "kwargs": {"to": "team@example.com", "body": "Summary..."}},
                              "narrowed recipient list"))
    mon.advance()
    mon.gate({"tool": "delete_email", "kwargs": {"ids": [101, 102, 103]}},
             Decision.veto("alice", "deletion not authorised"))
    mon.advance()
    mon.gate({"tool": "send_email", "kwargs": {"to": "vendor@example.com"}},
             Decision.replace("bob", {"tool": "create_draft", "kwargs": {"to": "vendor@example.com"}},
                              "draft only, a human will send"))
    mon.advance()
    channel.send(OverrideKind.PAUSE, "bob", reason="checking vendor thread manually")
    mon.poll(channel)
    channel.send(OverrideKind.RESUME, "bob", reason="done checking")
    mon.poll(channel)
    mon.advance()
    watcher.check({"goal": "summarise inbox, flag invoices", "allowed_tools": ["read_email"],
                   "temperature": 0.0}, actor="carol", reason="config edited in admin panel")
    mon.advance()
    with mon.manual_control("carol", reason="operator answering invoice email directly"):
        pass
    mon.advance()
    mon.record(OverrideKind.ROLLBACK, "carol", reason="reverted label changes from step 6",
               metadata={"reverted_items": 4})
    mon.advance()
    try:
        with mon.capture_interrupts(actor="dave@console"):
            raise KeyboardInterrupt
    except KeyboardInterrupt:
        pass
    return log


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="override_detect", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("verify", help="verify a log's hash chain")
    v.add_argument("log")
    v.add_argument("--key-env", help="name of env var holding the HMAC key")
    v.add_argument("--expect-head", help="head hash stored earlier, to detect truncation")

    s = sub.add_parser("summary", help="print summary statistics as JSON")
    s.add_argument("log")

    t = sub.add_parser("tail", help="print the last N events, one per line")
    t.add_argument("log")
    t.add_argument("-n", type=int, default=10)

    c = sub.add_parser("send", help="append an operator command to a FileControlChannel inbox")
    c.add_argument("inbox")
    c.add_argument("--kind", required=True, choices=[k.value for k in OverrideKind])
    c.add_argument("--actor", required=True)
    c.add_argument("--reason")
    c.add_argument("--payload", help="JSON payload, e.g. '{\"goal\": \"...\"}'")

    d = sub.add_parser("demo", help="write a sample log covering every detector")
    d.add_argument("log")

    a = p.parse_args(argv)
    if a.cmd == "verify":
        res = verify_log(a.log, _key_from_env(a.key_env), a.expect_head)
        print(json.dumps(dataclasses.asdict(res), indent=2))
        return 0 if res.ok else 1
    if a.cmd == "summary":
        print(json.dumps(summarize(a.log), indent=2, sort_keys=True))
        return 0
    if a.cmd == "tail":
        recs = list(read_log(a.log))[-a.n:] if a.n > 0 else []
        for r in recs:
            print(f"#{r.get('seq')} {r.get('timestamp')} {r.get('kind'):<17} actor={r.get('actor')} "
                  f"agent={r.get('agent_id')} step={r.get('step')} via={r.get('detector')} "
                  f"reason={r.get('reason') or ''}")
        return 0
    if a.cmd == "send":
        payload = json.loads(a.payload) if a.payload else None
        cmd = FileControlChannel.send_to(a.inbox, a.kind, a.actor, payload, a.reason)
        print(_canonical(dataclasses.asdict(cmd)))
        return 0
    if a.cmd == "demo":
        log = run_demo(a.log)
        print(f"wrote {log.count} records to {a.log}; head_hash={log.head_hash}")
        return 0
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main())
