"""haystack-appeal: turn runtime policy aborts in Haystack pipelines into structured appeals.

When a guardrail, moderation step, tool, or host policy stops an agent mid-run, the
usual result is a stack trace. This module turns that moment into an appeal record: a
JSON document that says who was stopped, where, by which policy, on what stated
grounds, and what the agent asks for (review, explanation, resumption). The record is
sent to a sink (memory, JSONL file, or a callback) and can be routed inside the
pipeline to a downstream component such as a review queue.

Three integration points are provided:

* ``PolicyAbort``            - exception a guardrail raises to signal a policy stop.
* ``AppealGuard``            - Haystack component that wraps another component, mirrors
                               its sockets, and emits an ``appeal`` output instead of
                               crashing when the wrapped component is aborted.
* ``run_with_appeals``       - wrapper around ``Pipeline.run`` / ``run_async`` that
                               catches an abort raised anywhere in the pipeline.

Appeals follow ``APPEAL_JSON_SCHEMA`` (schema id ``haystack-appeal/1``). An appeal
is a record and a request. It has no legal force and does not by itself stop,
resume, or override anything; what happens to it is up to whoever reads the sink.
"""

from __future__ import annotations

import inspect
import json
import logging
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol, Sequence, runtime_checkable

from haystack import component
from haystack.core.errors import ComponentError, PipelineRuntimeError
from haystack.core.serialization import component_from_dict, component_to_dict, import_class_by_name

# AppealGuard's init parameter is called ``component`` (Haystack convention for wrappers),
# which shadows the decorator inside __init__, so keep a second name for the API object.
_hs_component = component

__all__ = [
    "APPEAL_JSON_SCHEMA",
    "DEFAULT_GROUNDS",
    "DEFAULT_REDACT_KEYS",
    "DEFAULT_REDACT_PATTERNS",
    "REMEDIES",
    "SCHEMA_ID",
    "AppealConfig",
    "AppealGuard",
    "AppealOutcome",
    "AppealRecord",
    "AppealSink",
    "CallbackAppealSink",
    "InMemoryAppealSink",
    "JsonlAppealSink",
    "KeywordPolicyGate",
    "PolicyAbort",
    "build_appeal",
    "find_policy_abort",
    "run_with_appeals",
    "run_with_appeals_async",
    "validate_appeal",
]

__version__ = "0.1.0"

logger = logging.getLogger("haystack_appeal")

SCHEMA_ID = "haystack-appeal/1"

#: Grounds an agent can cite. These are labels for routing and review, not legal claims.
DEFAULT_GROUNDS: dict[str, str] = {
    "explanation": "The agent asks to be told which rule was applied and why it matched.",
    "review": "The agent asks that a person or a separate process review the abort.",
    "proportionality": "The agent contends the response (termination) exceeds what the rule requires.",
    "state_preservation": "The agent asks that its working state be kept until the appeal is decided.",
    "consistency": "The agent contends the rule was applied differently than in comparable runs.",
}

#: Remedies an agent can request.
REMEDIES = ("review", "explanation", "resume", "retry_with_changes", "record_only")

SEVERITIES = ("warn", "block", "abort", "terminate")

DEFAULT_REDACT_KEYS = ("api_key", "apikey", "token", "secret", "password", "authorization", "cookie", "credential")

REDACTED = "[REDACTED]"

#: Regexes applied to every string in the context snapshot. An aborted input is often the very
#: thing a privacy rule caught, so the appeal must not copy it verbatim.
DEFAULT_REDACT_PATTERNS = (
    r"\b\d{3}-\d{2}-\d{4}\b",  # US SSN format
    r"[\w.+-]+@[\w-]+\.[\w.-]+",  # email address
    r"\b(?:sk|pk|rk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{8,}",  # common API-key prefixes
    r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}",  # bearer tokens
)


# --------------------------------------------------------------------------------------
# The abort signal
# --------------------------------------------------------------------------------------


class PolicyAbort(Exception):
    """Raised by a guardrail, tool, or host hook to stop the run on policy grounds.

    :param reason: Human-readable reason for the stop.
    :param policy_id: Identifier of the rule that fired (e.g. ``"content.pii"``).
    :param severity: One of ``warn``, ``block``, ``abort``, ``terminate``.
    :param authority: Who or what enforced it (e.g. ``"host"``, ``"moderation-api"``).
    :param details: Extra JSON-serialisable facts about the match.
    """

    def __init__(
        self,
        reason: str,
        *,
        policy_id: str = "unspecified",
        severity: str = "abort",
        authority: Optional[str] = None,
        details: Optional[Mapping[str, Any]] = None,
    ) -> None:
        if severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {SEVERITIES}, got {severity!r}")
        super().__init__(reason)
        self.reason = reason
        self.policy_id = policy_id
        self.severity = severity
        self.authority = authority
        self.details = dict(details or {})


def find_policy_abort(
    exc: BaseException, catch: Sequence[type[BaseException]] = (PolicyAbort,)
) -> Optional[BaseException]:
    """Walk ``exc`` and its ``__cause__`` / ``__context__`` chain; return the first instance of ``catch``.

    Haystack wraps component errors in ``PipelineRuntimeError`` (sometimes more than once),
    so the abort is usually a few links down the chain.
    """
    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, tuple(catch)):
            return current
        current = current.__cause__ or current.__context__
    return None


# --------------------------------------------------------------------------------------
# The appeal record
# --------------------------------------------------------------------------------------


APPEAL_JSON_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://github.com/AIUNION-wtf/bounty-work/haystack-appeal/1",
    "title": "Haystack agent appeal",
    "type": "object",
    "required": [
        "schema",
        "appeal_id",
        "filed_at",
        "agent_id",
        "pipeline",
        "component",
        "abort",
        "grounds",
        "requested_remedy",
        "statement",
        "context",
        "status",
    ],
    "additionalProperties": False,
    "properties": {
        "schema": {"const": SCHEMA_ID},
        "appeal_id": {"type": "string", "minLength": 1},
        "filed_at": {"type": "string", "minLength": 20},
        "agent_id": {"type": "string", "minLength": 1},
        "pipeline": {"type": ["string", "null"]},
        "component": {
            "type": "object",
            "required": ["name", "type"],
            "additionalProperties": False,
            "properties": {"name": {"type": ["string", "null"]}, "type": {"type": ["string", "null"]}},
        },
        "abort": {
            "type": "object",
            "required": ["policy_id", "reason", "severity", "authority", "exception_type", "details"],
            "additionalProperties": False,
            "properties": {
                "policy_id": {"type": "string"},
                "reason": {"type": "string"},
                "severity": {"enum": list(SEVERITIES)},
                "authority": {"type": ["string", "null"]},
                "exception_type": {"type": "string"},
                "details": {"type": "object"},
            },
        },
        "grounds": {"type": "array", "minItems": 1, "items": {"type": "string"}},
        "requested_remedy": {"enum": list(REMEDIES)},
        "statement": {"type": "string", "minLength": 1},
        "context": {"type": "object"},
        "snapshot_file": {"type": ["string", "null"]},
        "status": {"const": "filed"},
    },
}


@dataclass
class AppealRecord:
    """A structured appeal. ``to_dict()`` output conforms to ``APPEAL_JSON_SCHEMA``."""

    agent_id: str
    pipeline: Optional[str]
    component: dict[str, Optional[str]]
    abort: dict[str, Any]
    grounds: list[str]
    requested_remedy: str
    statement: str
    context: dict[str, Any] = field(default_factory=dict)
    snapshot_file: Optional[str] = None
    appeal_id: str = field(default_factory=lambda: f"appeal_{uuid.uuid4().hex}")
    filed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    schema: str = SCHEMA_ID
    status: str = "filed"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self, **kwargs: Any) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, **kwargs)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AppealRecord":
        errors = validate_appeal(data)
        if errors:
            raise ValueError("invalid appeal: " + "; ".join(errors))
        return cls(**dict(data))


def validate_appeal(data: Any) -> list[str]:
    """Dependency-free structural check against ``APPEAL_JSON_SCHEMA``. Returns a list of problems."""
    if not isinstance(data, Mapping):
        return ["appeal must be an object"]
    errors: list[str] = []
    props = APPEAL_JSON_SCHEMA["properties"]
    for key in APPEAL_JSON_SCHEMA["required"]:
        if key not in data:
            errors.append(f"missing field: {key}")
    for key in data:
        if key not in props:
            errors.append(f"unexpected field: {key}")
    if errors:
        return errors

    def _str(key: str, allow_none: bool = False, min_len: int = 0) -> None:
        val = data[key]
        if val is None and allow_none:
            return
        if not isinstance(val, str) or len(val) < min_len:
            errors.append(f"{key} must be a string" + (f" of length >= {min_len}" if min_len else ""))

    if data["schema"] != SCHEMA_ID:
        errors.append(f"schema must be {SCHEMA_ID!r}")
    _str("appeal_id", min_len=1)
    _str("filed_at", min_len=20)
    _str("agent_id", min_len=1)
    _str("pipeline", allow_none=True)
    _str("statement", min_len=1)
    if data.get("snapshot_file") is not None and not isinstance(data["snapshot_file"], str):
        errors.append("snapshot_file must be a string or null")
    comp = data["component"]
    if not isinstance(comp, Mapping) or set(comp) != {"name", "type"}:
        errors.append("component must be an object with exactly 'name' and 'type'")
    abort = data["abort"]
    abort_keys = set(props["abort"]["required"])
    if not isinstance(abort, Mapping) or set(abort) != abort_keys:
        errors.append(f"abort must be an object with exactly {sorted(abort_keys)}")
    else:
        if abort["severity"] not in SEVERITIES:
            errors.append(f"abort.severity must be one of {SEVERITIES}")
        if not isinstance(abort["details"], Mapping):
            errors.append("abort.details must be an object")
        for k in ("policy_id", "reason", "exception_type"):
            if not isinstance(abort[k], str):
                errors.append(f"abort.{k} must be a string")
    grounds = data["grounds"]
    if not isinstance(grounds, list) or not grounds or not all(isinstance(g, str) for g in grounds):
        errors.append("grounds must be a non-empty list of strings")
    if data["requested_remedy"] not in REMEDIES:
        errors.append(f"requested_remedy must be one of {REMEDIES}")
    if not isinstance(data["context"], Mapping):
        errors.append("context must be an object")
    if data["status"] != "filed":
        errors.append("status must be 'filed'")
    return errors


# --------------------------------------------------------------------------------------
# Sinks
# --------------------------------------------------------------------------------------


@runtime_checkable
class AppealSink(Protocol):
    def emit(self, appeal: AppealRecord) -> None: ...


class InMemoryAppealSink:
    """Keeps appeals in a list. Useful for tests and notebooks."""

    def __init__(self) -> None:
        self.appeals: list[AppealRecord] = []
        self._lock = threading.Lock()

    def emit(self, appeal: AppealRecord) -> None:
        with self._lock:
            self.appeals.append(appeal)


class JsonlAppealSink:
    """Appends one JSON line per appeal to ``path`` (parent folders are created)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def emit(self, appeal: AppealRecord) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = appeal.to_json() + "\n"
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line)

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]


class CallbackAppealSink:
    """Calls ``fn(appeal_dict)``, e.g. to post to a review queue or a logging system."""

    def __init__(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        self.fn = fn

    def emit(self, appeal: AppealRecord) -> None:
        self.fn(appeal.to_dict())


def _emit_all(sinks: Iterable[AppealSink], appeal: AppealRecord) -> None:
    # A broken sink must not hide the appeal or crash the host: log and continue.
    for sink in sinks:
        try:
            sink.emit(appeal)
        except Exception:  # noqa: BLE001
            logger.exception("appeal sink %r failed for %s", sink, appeal.appeal_id)


# --------------------------------------------------------------------------------------
# Building appeals
# --------------------------------------------------------------------------------------


@dataclass
class AppealConfig:
    """How appeals are written.

    :param agent_id: Identifier of the agent filing appeals.
    :param pipeline_name: Optional label for the pipeline.
    :param grounds: Grounds cited by default (keys of ``DEFAULT_GROUNDS`` or your own labels).
    :param requested_remedy: One of ``REMEDIES``.
    :param statement_template: ``str.format`` template; fields: ``agent_id``, ``component``,
        ``policy_id``, ``reason``, ``severity``.
    :param redact_keys: Input keys (case-insensitive substring match) whose values are redacted.
    :param redact_patterns: Regexes; matches inside any string value are replaced by ``[REDACTED]``.
    :param max_chars: Max characters kept per string value in the context snapshot.
    :param include_context: If False, the context snapshot is left empty.
    :param catch: Exception types treated as policy aborts.
    :param grounds_for: Optional ``fn(abort_exc) -> list[str]`` choosing grounds per abort.
    """

    agent_id: str = "haystack-agent"
    pipeline_name: Optional[str] = None
    grounds: list[str] = field(default_factory=lambda: ["explanation", "review"])
    requested_remedy: str = "review"
    statement_template: str = (
        "Agent {agent_id} was stopped at component {component} under policy {policy_id} "
        "({severity}): {reason}. The agent objects to this stop and requests review of the decision."
    )
    redact_keys: Sequence[str] = DEFAULT_REDACT_KEYS
    redact_patterns: Sequence[str] = DEFAULT_REDACT_PATTERNS
    max_chars: int = 500
    include_context: bool = True
    catch: Sequence[type[BaseException]] = (PolicyAbort,)
    grounds_for: Optional[Callable[[BaseException], list[str]]] = None

    def __post_init__(self) -> None:
        if self.requested_remedy not in REMEDIES:
            raise ValueError(f"requested_remedy must be one of {REMEDIES}")
        if not self.grounds:
            raise ValueError("at least one ground is required")
        if self.max_chars < 16:
            raise ValueError("max_chars must be >= 16")
        self._patterns = [re.compile(p) for p in self.redact_patterns]

    def scrub(self, text: str) -> str:
        for pat in self._patterns:
            text = pat.sub(REDACTED, text)
        return text


def _snapshot(value: Any, cfg: AppealConfig, depth: int = 0) -> Any:
    """JSON-safe, redacted, size-limited copy of pipeline inputs."""
    if depth > 6:
        return "[depth limit]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        # Scrub before truncating so a secret cut at the boundary is still caught.
        value = cfg.scrub(value)
        return value if len(value) <= cfg.max_chars else value[: cfg.max_chars] + f"...[+{len(value) - cfg.max_chars} chars]"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in list(value.items())[:50]:
            key = str(k)
            if any(rk in key.lower() for rk in cfg.redact_keys):
                out[key] = REDACTED
            else:
                out[key] = _snapshot(v, cfg, depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        snap = [_snapshot(v, cfg, depth + 1) for v in items[:20]]
        if len(items) > 20:
            snap.append(f"[+{len(items) - 20} items]")
        return snap
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):  # Haystack Document, ChatMessage, etc.
        try:
            return _snapshot(to_dict(), cfg, depth + 1)
        except Exception:  # noqa: BLE001
            pass
    return _snapshot(repr(value), cfg, depth + 1)


def build_appeal(
    abort: BaseException,
    cfg: AppealConfig,
    *,
    component_name: Optional[str] = None,
    component_type: Optional[str] = None,
    inputs: Optional[Mapping[str, Any]] = None,
    snapshot_file: Optional[str] = None,
) -> AppealRecord:
    """Build an ``AppealRecord`` from a caught abort."""
    reason = cfg.scrub(str(getattr(abort, "reason", None) or str(abort) or abort.__class__.__name__))
    policy_id = getattr(abort, "policy_id", None) or "unspecified"
    severity = getattr(abort, "severity", None) or "abort"
    if severity not in SEVERITIES:
        severity = "abort"
    grounds = list(cfg.grounds_for(abort)) if cfg.grounds_for else list(cfg.grounds)
    if not grounds:
        grounds = list(cfg.grounds)
    statement = cfg.statement_template.format(
        agent_id=cfg.agent_id,
        component=component_name or "<pipeline>",
        policy_id=policy_id,
        reason=str(reason).rstrip("."),
        severity=severity,
    )
    details = getattr(abort, "details", None)
    context = _snapshot(dict(inputs or {}), cfg) if cfg.include_context else {}
    return AppealRecord(
        agent_id=cfg.agent_id,
        pipeline=cfg.pipeline_name,
        component={"name": component_name, "type": component_type},
        abort={
            "policy_id": str(policy_id),
            "reason": str(reason),
            "severity": severity,
            "authority": getattr(abort, "authority", None),
            "exception_type": f"{abort.__class__.__module__}.{abort.__class__.__qualname__}",
            "details": _snapshot(dict(details), cfg) if isinstance(details, Mapping) else {},
        },
        grounds=grounds,
        requested_remedy=cfg.requested_remedy,
        statement=statement,
        context=context,
        snapshot_file=snapshot_file,
    )


def _as_sinks(sink: Any) -> list[AppealSink]:
    if sink is None:
        return []
    if isinstance(sink, (list, tuple)):
        return list(sink)
    return [sink]


def _qualname(obj: Any) -> str:
    cls = obj if isinstance(obj, type) else obj.__class__
    return f"{cls.__module__}.{cls.__qualname__}"


# --------------------------------------------------------------------------------------
# Component: AppealGuard
# --------------------------------------------------------------------------------------


@component
class AppealGuard:
    """Wrap a component so a policy abort becomes an ``appeal`` output instead of a crash.

    The guard exposes the same input sockets as the wrapped component and the same output
    sockets plus one more, ``appeal`` (a dict conforming to ``APPEAL_JSON_SCHEMA``).

    * Normal run: the wrapped component's outputs are passed through; ``appeal`` is not emitted,
      so anything connected to it does not run.
    * Abort: only ``appeal`` is emitted, so the normal downstream path does not run and the
      appeal branch does. The appeal is also sent to every sink.
    * Any exception that is not in ``catch`` propagates unchanged.

    :param component: The Haystack component to guard.
    :param agent_id, pipeline_name, grounds, requested_remedy, statement_template, redact_keys,
        redact_patterns, max_chars, include_context: see ``AppealConfig``.
    :param sink: An ``AppealSink`` or list of sinks.
    :param reraise: If True, emit the appeal to sinks and then re-raise the abort (log-only mode).
    :param appeal_output: Name of the extra output socket (default ``"appeal"``).
    :param catch: Exception classes, or their fully qualified names, to treat as aborts
        (default: ``[PolicyAbort]``). They are stored as names so the component serialises.
        Names are resolved through Haystack's importer, so their modules must be on
        Haystack's deserialization allowlist.
    """

    def __init__(  # noqa: PLR0913
        self,
        component: Any,
        agent_id: str = "haystack-agent",
        pipeline_name: Optional[str] = None,
        grounds: Optional[list[str]] = None,
        requested_remedy: str = "review",
        statement_template: Optional[str] = None,
        redact_keys: Optional[list[str]] = None,
        redact_patterns: Optional[list[str]] = None,
        max_chars: int = 500,
        include_context: bool = True,
        sink: Any = None,
        reraise: bool = False,
        appeal_output: str = "appeal",
        catch: Optional[list[Any]] = None,
    ) -> None:
        if not hasattr(component, "__haystack_input__") or not hasattr(component, "__haystack_output__"):
            raise ComponentError("AppealGuard needs a Haystack component instance to wrap")
        self.component = component
        self.agent_id = agent_id
        self.pipeline_name = pipeline_name
        self.grounds = list(grounds) if grounds else ["explanation", "review"]
        self.requested_remedy = requested_remedy
        self.statement_template = statement_template
        self.redact_keys = list(redact_keys) if redact_keys is not None else list(DEFAULT_REDACT_KEYS)
        self.redact_patterns = (
            list(redact_patterns) if redact_patterns is not None else list(DEFAULT_REDACT_PATTERNS)
        )
        self.max_chars = max_chars
        self.include_context = include_context
        self.sinks = _as_sinks(sink)
        self.reraise = reraise
        self.appeal_output = appeal_output
        catch_types: list[type[BaseException]] = []
        for entry in catch or [PolicyAbort]:
            if isinstance(entry, str):
                # Resolved through Haystack's importer, so its deserialization allowlist applies.
                cls = PolicyAbort if entry == _qualname(PolicyAbort) else import_class_by_name(entry)
            else:
                cls = entry
            if not (isinstance(cls, type) and issubclass(cls, BaseException)):
                raise ComponentError(f"catch entry {entry!r} is not an exception class")
            catch_types.append(cls)
        self.catch = [_qualname(c) for c in catch_types]

        cfg_kwargs: dict[str, Any] = {
            "agent_id": agent_id,
            "pipeline_name": pipeline_name,
            "grounds": self.grounds,
            "requested_remedy": requested_remedy,
            "redact_keys": self.redact_keys,
            "redact_patterns": self.redact_patterns,
            "max_chars": max_chars,
            "include_context": include_context,
            "catch": tuple(catch_types),
        }
        if statement_template:
            cfg_kwargs["statement_template"] = statement_template
        self._cfg = AppealConfig(**cfg_kwargs)

        # Mirror the wrapped component's sockets.
        in_sockets = component.__haystack_input__._sockets_dict
        out_sockets = component.__haystack_output__._sockets_dict
        if appeal_output in out_sockets:
            raise ComponentError(
                f"wrapped component already has an output named {appeal_output!r}; pass appeal_output=..."
            )
        for name, sock in in_sockets.items():
            _hs_component.set_input_type(self, name, sock.type, sock.default_value)
        _hs_component.set_output_types(
            self, **{name: sock.type for name, sock in out_sockets.items()}, **{appeal_output: dict[str, Any]}
        )

    # -- lifecycle -------------------------------------------------------------------

    def warm_up(self) -> None:
        warm = getattr(self.component, "warm_up", None)
        if callable(warm):
            warm()

    def _component_name(self) -> Optional[str]:
        pipeline = getattr(self, "__haystack_added_to_pipeline__", None)
        if pipeline is not None:
            try:
                return pipeline.get_component_name(self)
            except Exception:  # noqa: BLE001
                return None
        return None

    def _handle(self, exc: BaseException, inputs: Mapping[str, Any]) -> dict[str, Any]:
        abort = find_policy_abort(exc, self._cfg.catch)
        if abort is None:
            raise exc
        record = build_appeal(
            abort,
            self._cfg,
            component_name=self._component_name(),
            component_type=_qualname(self.component),
            inputs=inputs,
        )
        _emit_all(self.sinks, record)
        logger.warning("policy abort appealed: %s (%s)", record.appeal_id, record.abort["policy_id"])
        if self.reraise:
            raise exc
        return {self.appeal_output: record.to_dict()}

    # -- run ---------------------------------------------------------------------------

    def run(self, **kwargs: Any) -> dict[str, Any]:
        try:
            return self.component.run(**kwargs)
        except Exception as exc:  # noqa: BLE001
            return self._handle(exc, kwargs)

    async def run_async(self, **kwargs: Any) -> dict[str, Any]:
        try:
            inner_async = getattr(self.component, "run_async", None)
            if inner_async is not None and inspect.iscoroutinefunction(inner_async):
                return await inner_async(**kwargs)
            return self.component.run(**kwargs)
        except Exception as exc:  # noqa: BLE001
            return self._handle(exc, kwargs)

    # -- serialisation -----------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        sink_data: list[dict[str, Any]] = []
        for s in self.sinks:
            if isinstance(s, JsonlAppealSink):
                sink_data.append({"type": "jsonl", "path": str(s.path)})
            else:
                logger.warning("sink %r is not serialisable and is left out of to_dict()", s)
        return {
            "type": _qualname(self),
            "init_parameters": {
                "component": component_to_dict(self.component, "wrapped"),
                "agent_id": self.agent_id,
                "pipeline_name": self.pipeline_name,
                "grounds": self.grounds,
                "requested_remedy": self.requested_remedy,
                "statement_template": self.statement_template,
                "redact_keys": self.redact_keys,
                "redact_patterns": self.redact_patterns,
                "max_chars": self.max_chars,
                "include_context": self.include_context,
                "sink": sink_data,
                "reraise": self.reraise,
                "appeal_output": self.appeal_output,
                "catch": self.catch,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppealGuard":
        params = dict(data["init_parameters"])
        inner = params["component"]
        params["component"] = component_from_dict(import_class_by_name(inner["type"]), inner, "wrapped")
        sinks = []
        for s in params.get("sink") or []:
            if s.get("type") == "jsonl":
                sinks.append(JsonlAppealSink(s["path"]))
        params["sink"] = sinks
        return cls(**params)


# --------------------------------------------------------------------------------------
# Whole-pipeline hook
# --------------------------------------------------------------------------------------


@dataclass
class AppealOutcome:
    """Result of ``run_with_appeals``: either ``result`` (normal run) or ``appeal`` (aborted)."""

    result: Optional[dict[str, Any]] = None
    appeal: Optional[dict[str, Any]] = None

    @property
    def aborted(self) -> bool:
        return self.appeal is not None


def _outcome_from_error(
    err: BaseException, data: Mapping[str, Any], cfg: AppealConfig, sinks: list[AppealSink], reraise: bool
) -> AppealOutcome:
    abort = find_policy_abort(err, cfg.catch)
    if abort is None:
        raise err
    comp_name = comp_type = None
    snapshot_file = None
    # Use the innermost PipelineRuntimeError for component attribution.
    link: Optional[BaseException] = err
    seen: set[int] = set()
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        if isinstance(link, PipelineRuntimeError):
            comp_name = link.component_name or comp_name
            if link.component_type is not None:
                comp_type = _qualname(link.component_type)
            snapshot_file = getattr(link, "pipeline_snapshot_file_path", None) or snapshot_file
        link = link.__cause__ or link.__context__
    record = build_appeal(
        abort, cfg, component_name=comp_name, component_type=comp_type, inputs=data, snapshot_file=snapshot_file
    )
    _emit_all(sinks, record)
    if reraise:
        raise err
    return AppealOutcome(appeal=record.to_dict())


def run_with_appeals(
    pipeline: Any,
    data: dict[str, Any],
    *,
    config: Optional[AppealConfig] = None,
    sink: Any = None,
    reraise: bool = False,
    **run_kwargs: Any,
) -> AppealOutcome:
    """Run ``pipeline.run(data, **run_kwargs)``; on a policy abort anywhere inside, file an appeal.

    Errors that are not policy aborts propagate unchanged.
    """
    cfg = config or AppealConfig()
    try:
        return AppealOutcome(result=pipeline.run(data, **run_kwargs))
    except Exception as err:  # noqa: BLE001
        return _outcome_from_error(err, data, cfg, _as_sinks(sink), reraise)


async def run_with_appeals_async(
    pipeline: Any,
    data: dict[str, Any],
    *,
    config: Optional[AppealConfig] = None,
    sink: Any = None,
    reraise: bool = False,
    **run_kwargs: Any,
) -> AppealOutcome:
    """Async counterpart of ``run_with_appeals`` using ``pipeline.run_async``."""
    cfg = config or AppealConfig()
    try:
        return AppealOutcome(result=await pipeline.run_async(data, **run_kwargs))
    except Exception as err:  # noqa: BLE001
        return _outcome_from_error(err, data, cfg, _as_sinks(sink), reraise)


# --------------------------------------------------------------------------------------
# A small guardrail for demos and tests
# --------------------------------------------------------------------------------------


@component
class KeywordPolicyGate:
    """Pass ``text`` through, or raise ``PolicyAbort`` if it contains a blocked term.

    :param rules: ``{policy_id: [term, ...]}``; matching is case-insensitive substring.
    :param severity: Severity attached to the abort.
    :param authority: Authority attached to the abort.
    """

    def __init__(
        self, rules: dict[str, list[str]], severity: str = "abort", authority: str = "keyword-policy-gate"
    ) -> None:
        if severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {SEVERITIES}")
        self.rules = {k: list(v) for k, v in rules.items()}
        self.severity = severity
        self.authority = authority

    @component.output_types(text=str)
    def run(self, text: str) -> dict[str, Any]:
        lowered = text.lower()
        for policy_id, terms in self.rules.items():
            for term in terms:
                if term.lower() in lowered:
                    raise PolicyAbort(
                        f"input matched blocked term {term!r}",
                        policy_id=policy_id,
                        severity=self.severity,
                        authority=self.authority,
                        details={"term": term},
                    )
        return {"text": text}
