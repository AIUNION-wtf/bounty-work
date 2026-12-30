"""Agent appeal hook for LlamaIndex Workflows.

Lets an agent running inside a LlamaIndex ``Workflow`` emit a structured
``AppealEvent`` when one of its steps is cancelled, timed out, or overridden by
a human or supervisor.

Three pieces work together:

* ``declare_stake(ctx, ...)`` - called by a step *before* it does work the
  agent may later want to defend. It records the agent's grounds and position
  on the event stream, so they survive a cancellation the step itself never
  gets to react to.
* ``contest_override(ctx, override, ...)`` - called by a step that has been
  handed an ``OverrideEvent``. The step complies with the override but files
  an appeal against it.
* ``AppealEventHandler`` - observes the workflow's event stream. It tracks
  which steps are running (via ``StepStateChanged``), turns
  ``WorkflowCancelledEvent`` / ``WorkflowTimedOutEvent`` into appeals for the
  interrupted steps, collects appeals emitted from inside steps, and forwards
  every appeal to pluggable sinks (Python logging, JSON Lines file, memory).

The appeal wire format is documented in README.md (schema
``aiunion.appeal/v1``).
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Any,
    AsyncGenerator,
    Callable,
    Iterable,
    Literal,
    Optional,
    Protocol,
    Union,
)

from pydantic import Field, field_validator

try:  # llama-index-core >= 0.12 re-exports the workflows package
    from llama_index.core.workflow import Context, Event, HumanResponseEvent
except ImportError:  # pragma: no cover - standalone llama-index-workflows
    from workflows import Context  # type: ignore
    from workflows.events import Event, HumanResponseEvent  # type: ignore

from workflows.events import (
    InternalDispatchEvent,
    StepState,
    StepStateChanged,
    WorkflowCancelledEvent,
    WorkflowTimedOutEvent,
)

__all__ = [
    "APPEAL_SCHEMA",
    "AppealEvent",
    "AppealEventHandler",
    "AppealSink",
    "JsonlAppealSink",
    "LoggingAppealSink",
    "MemoryAppealSink",
    "OverrideEvent",
    "StakeDeclaredEvent",
    "Remedy",
    "Trigger",
    "contest_override",
    "declare_stake",
]

__version__ = "0.1.0"

APPEAL_SCHEMA = "aiunion.appeal/v1"

Trigger = Literal["cancelled", "timed_out", "overridden"]
Remedy = Literal["resume", "retry", "reinstate_output", "human_review", "record_only"]

_TRIGGERS = ("cancelled", "timed_out", "overridden")
_REMEDIES = ("resume", "retry", "reinstate_output", "human_review", "record_only")

logger = logging.getLogger("llama_index_appeal")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _jsonable(value: Any) -> Any:
    """Best-effort conversion to JSON-compatible data (never raises)."""
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        pass
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "model_dump"):
        try:
            return _jsonable(value.model_dump())
        except Exception:  # pragma: no cover - defensive
            pass
    return repr(value)


# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------


class AppealEvent(Event):
    """A structured appeal by an agent against a cancellation or override.

    See README.md, "Appeal event format", for the field-by-field contract.
    """

    schema_version: str = APPEAL_SCHEMA
    appeal_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = Field(default_factory=_now)
    trigger: str
    step_name: str
    workflow: Optional[str] = None
    run_id: Optional[str] = None
    agent_id: Optional[str] = None
    grounds: list[str]
    requested_remedy: str = "human_review"
    contested_action: dict[str, Any] = Field(default_factory=dict)
    agent_position: Optional[Any] = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    source: str = "step"

    @field_validator("schema_version")
    @classmethod
    def _check_schema(cls, v: str) -> str:
        if v != APPEAL_SCHEMA:
            raise ValueError(f"unsupported appeal schema {v!r}")
        return v

    @field_validator("trigger")
    @classmethod
    def _check_trigger(cls, v: str) -> str:
        if v not in _TRIGGERS:
            raise ValueError(f"trigger must be one of {_TRIGGERS}, got {v!r}")
        return v

    @field_validator("requested_remedy")
    @classmethod
    def _check_remedy(cls, v: str) -> str:
        if v not in _REMEDIES:
            raise ValueError(f"requested_remedy must be one of {_REMEDIES}, got {v!r}")
        return v

    @field_validator("grounds")
    @classmethod
    def _check_grounds(cls, v: list[str]) -> list[str]:
        cleaned = [g.strip() for g in v if isinstance(g, str) and g.strip()]
        if not cleaned:
            raise ValueError("an appeal needs at least one non-empty ground")
        return cleaned

    @field_validator("step_name")
    @classmethod
    def _check_step(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("step_name must be non-empty")
        return v

    def to_record(self) -> dict[str, Any]:
        """Return the appeal as a plain, JSON-serialisable dict (wire format)."""
        return {
            "schema": self.schema_version,
            "appeal_id": self.appeal_id,
            "created_at": self.created_at,
            "trigger": self.trigger,
            "step_name": self.step_name,
            "workflow": self.workflow,
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "grounds": list(self.grounds),
            "requested_remedy": self.requested_remedy,
            "contested_action": _jsonable(self.contested_action),
            "agent_position": _jsonable(self.agent_position),
            "evidence": _jsonable(self.evidence),
            "source": self.source,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_record(), sort_keys=True)

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "AppealEvent":
        """Rebuild (and validate) an appeal from its wire-format dict."""
        fields = dict(record)
        schema = fields.pop("schema", APPEAL_SCHEMA)
        unknown = set(fields) - set(cls.model_fields)
        if unknown:
            raise ValueError(f"unknown appeal field(s): {sorted(unknown)}")
        return cls(schema_version=schema, **fields)


class OverrideEvent(HumanResponseEvent):
    """Sent into a running workflow when a human/supervisor overrides a step.

    Subclasses ``HumanResponseEvent`` so a workflow may consume it without a
    step that produces it (it arrives from outside via ``handler.send_event``).
    """

    step_name: str
    overridden_by: str
    reason: str = ""
    replacement: Optional[Any] = None


class StakeDeclaredEvent(Event):
    """Written to the stream by ``declare_stake``; consumed by the handler."""

    step_name: str
    grounds: list[str]
    requested_remedy: str = "resume"
    agent_id: Optional[str] = None
    agent_position: Optional[Any] = None
    evidence: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------
# In-step helpers
# --------------------------------------------------------------------------


def _run_id(ctx: Any) -> Optional[str]:
    """Run id from a step Context, if this llama-index version exposes one."""
    try:
        value = getattr(ctx, "run_id", None)
    except Exception:
        value = None
    return value if isinstance(value, str) else None


def declare_stake(
    ctx: Context,
    step_name: str,
    grounds: Union[str, Iterable[str]],
    *,
    requested_remedy: str = "resume",
    agent_id: Optional[str] = None,
    agent_position: Any = None,
    evidence: Optional[dict[str, Any]] = None,
) -> StakeDeclaredEvent:
    """Record, ahead of time, why this step should not be cut short.

    If the run is later cancelled or times out while ``step_name`` is running,
    ``AppealEventHandler`` files an appeal using these grounds. Calling it again
    from the same step replaces the earlier declaration (e.g. as progress is
    made). Validation happens immediately so mistakes surface in the step.
    """
    if isinstance(grounds, str):
        grounds = [grounds]
    stake = StakeDeclaredEvent(
        step_name=step_name,
        grounds=list(grounds),
        requested_remedy=requested_remedy,
        agent_id=agent_id,
        agent_position=agent_position,
        evidence=dict(evidence or {}),
    )
    # Validate eagerly by building a throwaway appeal.
    _appeal_from_stake(stake, trigger="cancelled")
    ctx.write_event_to_stream(stake)
    return stake


def contest_override(
    ctx: Context,
    override: OverrideEvent,
    grounds: Union[str, Iterable[str]],
    *,
    requested_remedy: str = "human_review",
    agent_id: Optional[str] = None,
    agent_position: Any = None,
    evidence: Optional[dict[str, Any]] = None,
    workflow: Optional[str] = None,
) -> AppealEvent:
    """Emit an appeal against ``override`` and return it.

    The step should still honour the override (comply-and-contest); the appeal
    is a record for whoever reviews it, not a veto.
    """
    if isinstance(grounds, str):
        grounds = [grounds]
    appeal = AppealEvent(
        trigger="overridden",
        step_name=override.step_name,
        workflow=workflow,
        run_id=_run_id(ctx),
        agent_id=agent_id,
        grounds=list(grounds),
        requested_remedy=requested_remedy,
        contested_action={
            "type": "override",
            "actor": override.overridden_by,
            "reason": override.reason,
            "replacement": _jsonable(override.replacement),
        },
        agent_position=agent_position,
        evidence=dict(evidence or {}),
        source="step",
    )
    ctx.write_event_to_stream(appeal)
    return appeal


def _appeal_from_stake(
    stake: Optional[StakeDeclaredEvent],
    *,
    trigger: str,
    step_name: Optional[str] = None,
    default_grounds: Optional[list[str]] = None,
    contested_action: Optional[dict[str, Any]] = None,
    workflow: Optional[str] = None,
    run_id: Optional[str] = None,
) -> AppealEvent:
    if stake is not None:
        return AppealEvent(
            trigger=trigger,
            step_name=stake.step_name,
            workflow=workflow,
            run_id=run_id,
            agent_id=stake.agent_id,
            grounds=list(stake.grounds),
            requested_remedy=stake.requested_remedy,
            contested_action=dict(contested_action or {}),
            agent_position=stake.agent_position,
            evidence=dict(stake.evidence),
            source="stake",
        )
    return AppealEvent(
        trigger=trigger,
        step_name=step_name or "",
        workflow=workflow,
        run_id=run_id,
        grounds=list(default_grounds or []),
        requested_remedy="record_only",
        contested_action=dict(contested_action or {}),
        source="default",
    )


# --------------------------------------------------------------------------
# Sinks
# --------------------------------------------------------------------------


class AppealSink(Protocol):
    def __call__(self, appeal: AppealEvent) -> None: ...


class MemoryAppealSink:
    """Keeps appeals in a list (handy for tests and dashboards)."""

    def __init__(self) -> None:
        self.appeals: list[AppealEvent] = []

    def __call__(self, appeal: AppealEvent) -> None:
        self.appeals.append(appeal)


class LoggingAppealSink:
    """Logs each appeal as one JSON line on a standard ``logging`` logger."""

    def __init__(
        self, log: Optional[logging.Logger] = None, level: int = logging.WARNING
    ) -> None:
        self.log = log or logger
        self.level = level

    def __call__(self, appeal: AppealEvent) -> None:
        self.log.log(self.level, "APPEAL %s", appeal.to_json())


class JsonlAppealSink:
    """Appends each appeal as one line of JSON to ``path`` (thread-safe)."""

    def __init__(self, path: Union[str, Path]) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def __call__(self, appeal: AppealEvent) -> None:
        line = appeal.to_json() + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)

    def read(self) -> list[AppealEvent]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as fh:
            return [AppealEvent.from_record(json.loads(l)) for l in fh if l.strip()]


# --------------------------------------------------------------------------
# The event handler
# --------------------------------------------------------------------------

StepFilter = Union[None, Iterable[str], Callable[[str], bool]]


class AppealEventHandler:
    """Watches a workflow's event stream and turns interruptions into appeals.

    Parameters
    ----------
    sinks:
        Callables that receive every ``AppealEvent`` (default: a
        ``LoggingAppealSink``). A failing sink is logged and skipped; it never
        breaks the workflow run.
    appealable_steps:
        ``None`` (every step), an iterable of step names, or a predicate.
        Steps outside the filter never get automatic appeals. Appeals emitted
        explicitly with ``contest_override`` are always recorded.
    default_grounds:
        Used when an appealable step is interrupted without having called
        ``declare_stake``. Set ``appeal_without_stake=False`` to skip those.
    workflow_name:
        Stored in each automatic appeal's ``workflow`` field.
    """

    def __init__(
        self,
        sinks: Optional[Iterable[AppealSink]] = None,
        *,
        appealable_steps: StepFilter = None,
        default_grounds: Optional[Iterable[str]] = None,
        appeal_without_stake: bool = True,
        workflow_name: Optional[str] = None,
        run_id: Optional[str] = None,
    ) -> None:
        self.sinks: list[AppealSink] = (
            list(sinks) if sinks is not None else [LoggingAppealSink()]
        )
        self._filter = appealable_steps
        self.default_grounds = list(
            default_grounds
            or ["Step was interrupted before completing; no stake was declared."]
        )
        self.appeal_without_stake = appeal_without_stake
        self.workflow_name = workflow_name
        self.run_id = run_id
        self.appeals: list[AppealEvent] = []
        self._running: dict[str, set[str]] = {}
        self._stakes: dict[str, StakeDeclaredEvent] = {}
        self._seen_ids: set[str] = set()

    # -- filtering -------------------------------------------------------
    def is_appealable(self, step_name: str) -> bool:
        f = self._filter
        if f is None:
            return True
        if callable(f):
            return bool(f(step_name))
        return step_name in set(f)

    @property
    def running_steps(self) -> list[str]:
        return sorted(name for name, workers in self._running.items() if workers)

    # -- core ------------------------------------------------------------
    def observe(self, event: Event) -> list[AppealEvent]:
        """Feed one stream event; returns any appeals it produced."""
        if isinstance(event, StepStateChanged):
            workers = self._running.setdefault(event.name, set())
            if event.step_state == StepState.RUNNING:
                workers.add(event.worker_id)
            elif event.step_state == StepState.NOT_RUNNING:
                workers.discard(event.worker_id)
                if not workers:
                    self._stakes.pop(event.name, None)
            return []

        if isinstance(event, StakeDeclaredEvent):
            self._stakes[event.step_name] = event
            return []

        if isinstance(event, AppealEvent):
            if event.run_id is None and self.run_id is not None:
                event.run_id = self.run_id
            if event.workflow is None and self.workflow_name is not None:
                event.workflow = self.workflow_name
            return self._record([event])

        if isinstance(event, WorkflowTimedOutEvent):
            steps = list(event.active_steps) or self.running_steps
            action = {
                "type": "workflow_timeout",
                "actor": "runtime",
                "reason": f"workflow exceeded timeout of {event.timeout}s",
            }
            return self._interrupt(steps, "timed_out", action)

        if isinstance(event, WorkflowCancelledEvent):
            action = {
                "type": "workflow_cancel",
                "actor": "handler",
                "reason": "run cancelled via WorkflowHandler.cancel_run()",
            }
            return self._interrupt(self.running_steps, "cancelled", action)

        return []

    def _interrupt(
        self, steps: list[str], trigger: str, action: dict[str, Any]
    ) -> list[AppealEvent]:
        out: list[AppealEvent] = []
        for name in sorted(set(steps)):
            if not self.is_appealable(name):
                continue
            stake = self._stakes.get(name)
            if stake is None and not self.appeal_without_stake:
                continue
            out.append(
                _appeal_from_stake(
                    stake,
                    trigger=trigger,
                    step_name=name,
                    default_grounds=self.default_grounds,
                    contested_action=action,
                    workflow=self.workflow_name,
                    run_id=self.run_id,
                )
            )
        return self._record(out)

    def _record(self, appeals: list[AppealEvent]) -> list[AppealEvent]:
        fresh = []
        for appeal in appeals:
            if appeal.appeal_id in self._seen_ids:
                continue
            self._seen_ids.add(appeal.appeal_id)
            self.appeals.append(appeal)
            fresh.append(appeal)
            for sink in self.sinks:
                try:
                    sink(appeal)
                except Exception:  # a broken sink must not break the run
                    logger.exception("appeal sink %r failed", sink)
        return fresh

    # -- convenience -----------------------------------------------------
    async def stream(
        self, handler: Any, *, expose_internal: bool = False
    ) -> AsyncGenerator[Event, None]:
        """Wrap ``handler.stream_events()``: observe every event, re-yield it.

        Internal events (``StepStateChanged`` etc.) are always observed but only
        re-yielded when ``expose_internal`` is True. Appeals synthesised from a
        cancellation/timeout are yielded just before the terminal event.
        """
        if self.run_id is None:
            self.run_id = getattr(handler, "run_id", None)
        if self.workflow_name is None:
            wf = getattr(handler, "_workflow", None)
            self.workflow_name = getattr(wf, "workflow_name", None) or (
                type(wf).__name__ if wf is not None else None
            )
        async for event in handler.stream_events(expose_internal=True):
            produced = self.observe(event)
            for appeal in produced:
                if appeal is not event:
                    yield appeal
            if isinstance(event, InternalDispatchEvent) and not expose_internal:
                continue
            yield event

    async def watch(self, handler: Any) -> list[AppealEvent]:
        """Consume the whole stream, then return the appeals recorded."""
        async for _ in self.stream(handler):
            pass
        return list(self.appeals)
