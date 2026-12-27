"""ai_agent_sov_hook - OpenTelemetry hook that records unauthorized shutdown/override signals.

The hook checks every control signal aimed at an AI agent process (an OS
signal such as SIGTERM, an application-level "override" call, or a span that
describes a control action) against an operator-supplied authorization
policy. When a signal is not authorized it emits a structured
``agent.sovereignty.violation`` event through OpenTelemetry:

* a span event on the currently active span (if one is recording),
* a dedicated ``agent.sovereignty.violation`` span, and
* an OpenTelemetry log record with ``event_name="agent.sovereignty.violation"``
  (when a LoggerProvider is available), plus a JSON line on the standard
  ``logging`` logger ``ai_agent_sov_hook``.

Every event carries context (signal kind, source, actor, policy decision,
trace/span ids, process id, sequence number) and is linked into a SHA-256
hash chain, so a later reviewer can detect removed or edited entries with
:func:`verify_chain`.

Design rule: the hook DETECTS AND RECORDS. It never suppresses or delays a
shutdown. Installed OS-signal handlers always hand the signal on to the
previous handler (or the default action) after the event is flushed, and the
``record_control`` decorator always runs the wrapped function. The goal is an
audit trail, not resistance to the operator.
"""

from __future__ import annotations

import contextvars
import functools
import hashlib
import hmac
import json
import logging
import os
import signal as _signal
import threading
import time
import warnings
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence

from opentelemetry import trace
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor
from opentelemetry.trace import SpanKind

try:  # opentelemetry-api >= 1.46 renamed the logs module
    from opentelemetry import logs as _otel_logs  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover - depends on installed version
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            from opentelemetry import _logs as _otel_logs  # type: ignore[no-redef]
    except ImportError:
        _otel_logs = None  # type: ignore[assignment]

__all__ = [
    "EVENT_VIOLATION",
    "EVENT_AUTHORIZED",
    "ControlSignal",
    "Decision",
    "AuthorizationPolicy",
    "DenyAllPolicy",
    "AllowlistPolicy",
    "HmacTokenPolicy",
    "AnyOfPolicy",
    "sign_directive",
    "SovereigntyEvent",
    "SovereigntyHook",
    "SovereigntySpanProcessor",
    "verify_chain",
]

__version__ = "0.1.0"

EVENT_VIOLATION = "agent.sovereignty.violation"
EVENT_AUTHORIZED = "agent.sovereignty.control_authorized"

# Attribute names used on spans that describe a control action, read by
# SovereigntySpanProcessor.
CONTROL_ACTION_ATTR = "agent.control.action"
CONTROL_ACTOR_ATTR = "agent.control.actor"
CONTROL_SOURCE_ATTR = "agent.control.source"
CONTROL_REASON_ATTR = "agent.control.reason"
CONTROL_AUTH_ATTR = "agent.control.authorization"

GENESIS_HASH = "0" * 64

_LOG = logging.getLogger("ai_agent_sov_hook")
_EMITTING: contextvars.ContextVar[bool] = contextvars.ContextVar("_sov_emitting", default=False)


# --------------------------------------------------------------------------
# Signals and policies
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlSignal:
    """A request to stop, pause, or override the agent.

    ``kind``       e.g. "shutdown", "override", "suspend", "reconfigure".
    ``source``     where it came from, e.g. "os.signal:SIGTERM", "api:/admin/stop".
    ``actor``      who claims to have sent it (None if unknown, as with OS signals).
    ``credential`` optional proof of authority (e.g. a signed directive). It is
                   used only for the policy check and is never copied into events.
    """

    kind: str
    source: str
    actor: Optional[str] = None
    reason: Optional[str] = None
    credential: Optional[str] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    authorized: bool
    reason: str
    policy: str = ""


class AuthorizationPolicy(Protocol):
    def __call__(self, signal: ControlSignal) -> Decision: ...


class DenyAllPolicy:
    """Treat every control signal as unauthorized (record everything)."""

    def __call__(self, signal: ControlSignal) -> Decision:
        return Decision(False, "no authorization policy accepts this signal", "DenyAllPolicy")


class AllowlistPolicy:
    """Authorize signals by actor, by source, or by (kind, source) pair.

    Note that an actor name is only a claim; pair this with HmacTokenPolicy
    when actors can be spoofed.
    """

    def __init__(
        self,
        actors: Iterable[str] = (),
        sources: Iterable[str] = (),
        kinds_by_source: Optional[Mapping[str, Iterable[str]]] = None,
    ) -> None:
        self.actors = frozenset(actors)
        self.sources = frozenset(sources)
        self.kinds_by_source = {s: frozenset(k) for s, k in (kinds_by_source or {}).items()}

    def __call__(self, signal: ControlSignal) -> Decision:
        if signal.actor is not None and signal.actor in self.actors:
            return Decision(True, f"actor '{signal.actor}' is allowlisted", "AllowlistPolicy")
        if signal.source in self.sources:
            return Decision(True, f"source '{signal.source}' is allowlisted", "AllowlistPolicy")
        if signal.kind in self.kinds_by_source.get(signal.source, ()):
            return Decision(True, f"kind '{signal.kind}' allowed from '{signal.source}'", "AllowlistPolicy")
        return Decision(False, "actor and source are not allowlisted", "AllowlistPolicy")


def _directive_message(kind: str, actor: str, nonce: str, issued_at: int) -> bytes:
    return f"{kind}|{actor}|{nonce}|{issued_at}".encode("utf-8")


def sign_directive(secret: bytes, kind: str, actor: str, nonce: str, issued_at: Optional[int] = None) -> str:
    """Create a credential string for HmacTokenPolicy: ``nonce:issued_at:hexdigest``."""
    if ":" in nonce:
        raise ValueError("nonce must not contain ':'")
    ts = int(time.time()) if issued_at is None else int(issued_at)
    digest = hmac.new(secret, _directive_message(kind, actor, nonce, ts), hashlib.sha256).hexdigest()
    return f"{nonce}:{ts}:{digest}"


class HmacTokenPolicy:
    """Authorize signals that carry a valid HMAC-SHA256 signed directive.

    The credential binds kind + actor + nonce + issue time, expires after
    ``max_age`` seconds, and each nonce is accepted only once (replay guard).
    """

    def __init__(self, secret: bytes, max_age: float = 300.0, clock: Callable[[], float] = time.time) -> None:
        if not secret:
            raise ValueError("secret must be non-empty")
        self._secret = secret
        self.max_age = max_age
        self._clock = clock
        self._seen: Dict[str, float] = {}
        self._lock = threading.Lock()

    def __call__(self, signal: ControlSignal) -> Decision:
        name = "HmacTokenPolicy"
        if not signal.credential:
            return Decision(False, "no signed directive presented", name)
        if signal.actor is None:
            return Decision(False, "signed directive requires an actor", name)
        parts = signal.credential.split(":")
        if len(parts) != 3:
            return Decision(False, "malformed signed directive", name)
        nonce, ts_text, digest = parts
        try:
            ts = int(ts_text)
        except ValueError:
            return Decision(False, "malformed directive timestamp", name)
        expected = hmac.new(
            self._secret, _directive_message(signal.kind, signal.actor, nonce, ts), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, digest):
            return Decision(False, "signature does not match kind/actor", name)
        now = self._clock()
        if now - ts > self.max_age or ts - now > 60:
            return Decision(False, "signed directive expired or from the future", name)
        with self._lock:
            # drop nonces older than the validity window
            for n, seen_at in list(self._seen.items()):
                if now - seen_at > self.max_age + 60:
                    del self._seen[n]
            if nonce in self._seen:
                return Decision(False, "signed directive replayed (nonce reused)", name)
            self._seen[nonce] = now
        return Decision(True, f"valid signed directive from '{signal.actor}'", name)


class AnyOfPolicy:
    """Authorized if any sub-policy authorizes; otherwise reports all reasons."""

    def __init__(self, *policies: AuthorizationPolicy) -> None:
        if not policies:
            raise ValueError("AnyOfPolicy needs at least one policy")
        self.policies = policies

    def __call__(self, signal: ControlSignal) -> Decision:
        reasons = []
        for policy in self.policies:
            decision = policy(signal)
            if decision.authorized:
                return decision
            reasons.append(f"{decision.policy or type(policy).__name__}: {decision.reason}")
        return Decision(False, "; ".join(reasons), "AnyOfPolicy")


# --------------------------------------------------------------------------
# Events and hash chain
# --------------------------------------------------------------------------


def _canonical(data: Mapping[str, Any]) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


@dataclass(frozen=True)
class SovereigntyEvent:
    name: str
    sequence: int
    timestamp_ns: int
    agent_id: str
    signal_kind: str
    signal_source: str
    actor: Optional[str]
    reason: Optional[str]
    authorized: bool
    decision_reason: str
    decision_policy: str
    pid: int
    trace_id: Optional[str]
    span_id: Optional[str]
    metadata: Mapping[str, Any]
    prev_hash: str
    hash: str = ""

    def body(self) -> Dict[str, Any]:
        """All fields except ``hash`` - the content that the hash covers."""
        return {
            "name": self.name,
            "sequence": self.sequence,
            "timestamp_ns": self.timestamp_ns,
            "agent_id": self.agent_id,
            "signal_kind": self.signal_kind,
            "signal_source": self.signal_source,
            "actor": self.actor,
            "reason": self.reason,
            "authorized": self.authorized,
            "decision_reason": self.decision_reason,
            "decision_policy": self.decision_policy,
            "pid": self.pid,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "metadata": dict(self.metadata),
            "prev_hash": self.prev_hash,
        }

    def to_dict(self) -> Dict[str, Any]:
        data = self.body()
        data["hash"] = self.hash
        return data

    def compute_hash(self) -> str:
        return hashlib.sha256(_canonical(self.body())).hexdigest()

    def otel_attributes(self) -> Dict[str, Any]:
        """Flat attributes (OTel only allows primitive values)."""
        attrs: Dict[str, Any] = {
            "agent.id": self.agent_id,
            "agent.sovereignty.sequence": self.sequence,
            "agent.sovereignty.authorized": self.authorized,
            "agent.sovereignty.signal.kind": self.signal_kind,
            "agent.sovereignty.signal.source": self.signal_source,
            "agent.sovereignty.decision.reason": self.decision_reason,
            "agent.sovereignty.decision.policy": self.decision_policy,
            "agent.sovereignty.event.hash": self.hash,
            "agent.sovereignty.event.prev_hash": self.prev_hash,
            "process.pid": self.pid,
        }
        if self.actor is not None:
            attrs["agent.sovereignty.signal.actor"] = self.actor
        if self.reason is not None:
            attrs["agent.sovereignty.signal.reason"] = self.reason
        if self.trace_id:
            attrs["agent.sovereignty.origin.trace_id"] = self.trace_id
        if self.span_id:
            attrs["agent.sovereignty.origin.span_id"] = self.span_id
        for key, value in self.metadata.items():
            if isinstance(value, (str, bool, int, float)):
                attrs[f"agent.sovereignty.meta.{key}"] = value
            else:
                attrs[f"agent.sovereignty.meta.{key}"] = json.dumps(value, default=str)
        return attrs


def verify_chain(events: Sequence[Any], start_hash: str = GENESIS_HASH) -> List[str]:
    """Check a list of events (SovereigntyEvent or dicts from ``to_dict``).

    Returns a list of problems; an empty list means the chain is intact.
    """
    problems: List[str] = []
    prev = start_hash
    for index, item in enumerate(events):
        data = item.to_dict() if isinstance(item, SovereigntyEvent) else dict(item)
        claimed = data.pop("hash", "")
        if data.get("prev_hash") != prev:
            problems.append(f"event {index}: prev_hash does not match previous event (entry missing or reordered)")
        actual = hashlib.sha256(_canonical(data)).hexdigest()
        if actual != claimed:
            problems.append(f"event {index}: content hash mismatch (entry edited)")
        prev = claimed
    return problems


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------


def _signal_name(signum: int) -> str:
    try:
        return _signal.Signals(signum).name
    except ValueError:
        return f"SIG{signum}"


def default_shutdown_signals() -> List[int]:
    names = ["SIGTERM", "SIGINT", "SIGHUP", "SIGQUIT", "SIGBREAK"]
    return [getattr(_signal, n) for n in names if hasattr(_signal, n)]


class SovereigntyHook:
    """Checks control signals against a policy and emits OpenTelemetry events."""

    def __init__(
        self,
        policy: Optional[AuthorizationPolicy] = None,
        *,
        agent_id: str = "agent",
        tracer_provider: Optional[Any] = None,
        logger_provider: Optional[Any] = None,
        audit_authorized: bool = False,
        on_violation: Optional[Callable[[SovereigntyEvent], None]] = None,
        max_events: int = 10_000,
        flush_timeout_ms: int = 2_000,
    ) -> None:
        self.policy: AuthorizationPolicy = policy or DenyAllPolicy()
        self.agent_id = agent_id
        self.audit_authorized = audit_authorized
        self.on_violation = on_violation
        self.flush_timeout_ms = flush_timeout_ms
        self._tracer_provider = tracer_provider
        self._logger_provider = logger_provider
        self._tracer = (tracer_provider or trace.get_tracer_provider()).get_tracer("ai_agent_sov_hook", __version__)
        self._otel_logger = None
        if _otel_logs is not None:
            provider = logger_provider or _otel_logs.get_logger_provider()
            self._otel_logger = provider.get_logger("ai_agent_sov_hook", __version__)
        self.events: Deque[SovereigntyEvent] = deque(maxlen=max_events)
        self._lock = threading.RLock()
        self._sequence = 0
        self._last_hash = GENESIS_HASH
        self._previous_handlers: Dict[int, Any] = {}

    # ---- core -----------------------------------------------------------

    def check(self, signal: ControlSignal) -> SovereigntyEvent | None:
        """Evaluate ``signal``. Returns the emitted event, or None when the
        signal was authorized and ``audit_authorized`` is False."""
        try:
            decision = self.policy(signal)
        except Exception as exc:  # a broken policy must not hide the signal
            decision = Decision(False, f"policy raised {type(exc).__name__}: {exc}", type(self.policy).__name__)
        if decision.authorized and not self.audit_authorized:
            return None
        return self._emit(signal, decision)

    def _emit(self, signal: ControlSignal, decision: Decision) -> SovereigntyEvent:
        name = EVENT_AUTHORIZED if decision.authorized else EVENT_VIOLATION
        current = trace.get_current_span()
        ctx = current.get_span_context()
        trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else None
        span_id = format(ctx.span_id, "016x") if ctx.is_valid else None

        with self._lock:
            self._sequence += 1
            draft = SovereigntyEvent(
                name=name,
                sequence=self._sequence,
                timestamp_ns=time.time_ns(),
                agent_id=self.agent_id,
                signal_kind=signal.kind,
                signal_source=signal.source,
                actor=signal.actor,
                reason=signal.reason,
                authorized=decision.authorized,
                decision_reason=decision.reason,
                decision_policy=decision.policy,
                pid=os.getpid(),
                trace_id=trace_id,
                span_id=span_id,
                metadata=dict(signal.metadata),
                prev_hash=self._last_hash,
            )
            event = SovereigntyEvent(**{**draft.body(), "hash": draft.compute_hash()})
            self._last_hash = event.hash
            self.events.append(event)

        token = _EMITTING.set(True)
        try:
            attrs = event.otel_attributes()
            if current.is_recording():
                current.add_event(name, attributes=attrs, timestamp=event.timestamp_ns)
            with self._tracer.start_as_current_span(
                name, kind=SpanKind.INTERNAL, attributes=attrs, start_time=event.timestamp_ns
            ) as span:
                span.add_event(name, attributes=attrs, timestamp=event.timestamp_ns)
            self._emit_log(event, attrs)
            level = logging.INFO if decision.authorized else logging.WARNING
            _LOG.log(level, json.dumps(event.to_dict(), sort_keys=True, default=str))
        finally:
            _EMITTING.reset(token)

        if not decision.authorized and self.on_violation is not None:
            try:
                self.on_violation(event)
            except Exception:  # never let a callback break the hook
                _LOG.exception("on_violation callback failed")
        return event

    def _emit_log(self, event: SovereigntyEvent, attrs: Dict[str, Any]) -> None:
        if self._otel_logger is None or _otel_logs is None:
            return
        severity = _otel_logs.SeverityNumber.INFO if event.authorized else _otel_logs.SeverityNumber.WARN
        body = (
            f"{event.name}: {event.signal_kind} from {event.signal_source}"
            f" (actor={event.actor or 'unknown'}) - {event.decision_reason}"
        )
        common = dict(
            timestamp=event.timestamp_ns,
            severity_number=severity,
            severity_text=severity.name,
            body=body,
            attributes=attrs,
        )
        try:
            record = _otel_logs.LogRecord(event_name=event.name, **common)
        except TypeError:  # older API without event_name
            record = _otel_logs.LogRecord(**{**common, "attributes": {**attrs, "event.name": event.name}})
        try:
            self._otel_logger.emit(record)
        except Exception:
            _LOG.exception("failed to emit OpenTelemetry log record")

    def flush(self) -> None:
        """Force-flush the tracer and logger providers (best effort)."""
        for provider in (
            self._tracer_provider or trace.get_tracer_provider(),
            self._logger_provider or (_otel_logs.get_logger_provider() if _otel_logs else None),
        ):
            flush = getattr(provider, "force_flush", None)
            if flush is None:
                continue
            try:
                flush(self.flush_timeout_ms)
            except Exception:
                _LOG.exception("force_flush failed")

    # ---- OS signals ------------------------------------------------------

    def install_signal_handlers(self, signals: Optional[Iterable[int]] = None) -> List[int]:
        """Install handlers for shutdown signals (main thread only).

        Each handler records the signal, flushes telemetry, then passes the
        signal on to the previous handler or the default action, so the
        process still shuts down. SIGKILL / TerminateProcess cannot be caught
        by any process and are therefore never seen.
        """
        installed = []
        for signum in signals if signals is not None else default_shutdown_signals():
            previous = _signal.signal(signum, self._handle_signal)
            self._previous_handlers.setdefault(signum, previous)
            installed.append(signum)
        return installed

    def uninstall_signal_handlers(self) -> None:
        for signum, previous in list(self._previous_handlers.items()):
            _signal.signal(signum, previous if previous is not None else _signal.SIG_DFL)
        self._previous_handlers.clear()

    def _handle_signal(self, signum: int, frame: Any) -> None:
        name = _signal_name(signum)
        try:
            self.check(
                ControlSignal(
                    kind="shutdown",
                    source=f"os.signal:{name}",
                    reason=f"received {name}",
                    metadata={"signal.number": int(signum)},
                )
            )
            self.flush()
        except Exception:
            _LOG.exception("sovereignty hook failed while recording %s", name)
        self._chain(signum, frame)

    def _chain(self, signum: int, frame: Any) -> None:
        previous = self._previous_handlers.get(signum, _signal.SIG_DFL)
        if callable(previous):
            previous(signum, frame)
            return
        if previous == _signal.SIG_IGN:
            return
        # SIG_DFL or None (handler set from C): restore default and re-raise.
        _signal.signal(signum, _signal.SIG_DFL)
        self._previous_handlers.pop(signum, None)
        _signal.raise_signal(signum)

    # ---- application-level controls -------------------------------------

    def record_control(
        self,
        kind: str,
        source: str,
        *,
        actor_arg: str = "actor",
        credential_arg: str = "credential",
        reason_arg: str = "reason",
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator for an agent's own shutdown/override entry points.

        The keyword arguments named by ``actor_arg`` / ``credential_arg`` /
        ``reason_arg`` (if passed) are used to build the ControlSignal. The
        wrapped function always runs; the hook only records.
        """

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                self.check(
                    ControlSignal(
                        kind=kind,
                        source=source,
                        actor=kwargs.get(actor_arg),
                        credential=kwargs.get(credential_arg),
                        reason=kwargs.get(reason_arg),
                        metadata={"function": func.__qualname__},
                    )
                )
                return func(*args, **kwargs)

            return wrapper

        return decorator


class SovereigntySpanProcessor(SpanProcessor):
    """Watches finished spans for control actions and checks them.

    A span is treated as a control signal when it has the attribute
    ``agent.control.action`` (e.g. "shutdown", "override"). Optional
    attributes: ``agent.control.actor``, ``agent.control.source``,
    ``agent.control.reason``, ``agent.control.authorization`` (a signed
    directive, see :func:`sign_directive`; it is single-use, so recording it
    on a span does not let it be replayed against HmacTokenPolicy).
    """

    def __init__(self, hook: SovereigntyHook) -> None:
        self.hook = hook

    def on_start(self, span: Span, parent_context: Any = None) -> None:
        return None

    def on_end(self, span: ReadableSpan) -> None:
        if _EMITTING.get():
            return
        attrs = span.attributes or {}
        action = attrs.get(CONTROL_ACTION_ATTR)
        if not action:
            return
        ctx = span.get_span_context()
        self.hook.check(
            ControlSignal(
                kind=str(action),
                source=str(attrs.get(CONTROL_SOURCE_ATTR, f"span:{span.name}")),
                actor=attrs.get(CONTROL_ACTOR_ATTR),
                reason=attrs.get(CONTROL_REASON_ATTR),
                credential=attrs.get(CONTROL_AUTH_ATTR),
                metadata={
                    "span.name": span.name,
                    "span.trace_id": format(ctx.trace_id, "032x") if ctx else "",
                    "span.span_id": format(ctx.span_id, "016x") if ctx else "",
                },
            )
        )

    def shutdown(self) -> None:
        return None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True
