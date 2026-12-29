"""langchain_appeal: a LangChain callback handler that lets an agent appeal
tool denials and truncations.

When a tool call is denied (or a tool output / model completion is
truncated) the handler:

1. builds a structured ``appeal.filed`` event (schema ``aiunion.appeal/v1``),
2. sends it to every configured sink (in-memory list, JSONL file, logger, ...),
3. asks an optional reviewer for an early decision,
4. **blocks the run** until the appeal window elapses (or, if
   ``close_on_decision=True``, until a decision arrives),
5. emits an ``appeal.resolved`` event with the outcome
   (``granted`` / ``denied`` / ``expired``), and
6. records a grant on the :class:`AppealBoard` when the appeal succeeds, so a
   tool policy can let the retried call through.

Only ``langchain-core`` is required.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional, Sequence
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langchain_core.messages import ToolMessage
from langchain_core.outputs import LLMResult
from langchain_core.tools import ToolException

__all__ = [
    "SCHEMA",
    "ToolDenied",
    "Decision",
    "AppealBoard",
    "AppealCallbackHandler",
    "AsyncAppealCallbackHandler",
    "JsonlFileSink",
    "LoggingSink",
    "validate_event",
]

__version__ = "0.1.0"

SCHEMA = "aiunion.appeal/v1"

KIND_TOOL_DENIAL = "tool_denial"
KIND_TOOL_TRUNCATION = "tool_truncation"
KIND_LLM_TRUNCATION = "llm_truncation"
KINDS = (KIND_TOOL_DENIAL, KIND_TOOL_TRUNCATION, KIND_LLM_TRUNCATION)

OUTCOMES = ("granted", "denied", "expired")

DEFAULT_DENIAL_PATTERN = re.compile(
    r"\b(denied|not permitted|not allowed|forbidden|blocked|unauthori[sz]ed|"
    r"permission)\b",
    re.IGNORECASE,
)
DEFAULT_TRUNCATION_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\[(output )?truncated\b", re.IGNORECASE),
    re.compile(r"\(truncated\)", re.IGNORECASE),
    re.compile(r"\[\d+ (chars|characters|bytes|lines|tokens) (omitted|truncated)\]",
               re.IGNORECASE),
)
_POLICY_RE = re.compile(r"^\[DENIED\] \(([^)]+)\) ")
TRUNCATION_FINISH_REASONS = frozenset({"length", "max_tokens", "MAX_TOKENS"})


# --------------------------------------------------------------------------
# Signalling a denial from inside a tool
# --------------------------------------------------------------------------


class ToolDenied(ToolException):
    """Raise from a tool (or tool policy) to deny a call.

    It subclasses :class:`ToolException`, so with ``handle_tool_error=True``
    the agent receives the message as a ``ToolMessage`` instead of the run
    crashing. The message starts with :attr:`MARKER` so the handler can
    recognise the denial even when the tool was invoked without a
    ``tool_call_id`` (where LangChain drops the error status).
    """

    MARKER = "[DENIED]"

    def __init__(self, reason: str, *, policy: Optional[str] = None) -> None:
        self.reason = reason
        self.policy = policy
        prefix = f"{self.MARKER} " + (f"({policy}) " if policy else "")
        super().__init__(prefix + reason)


# --------------------------------------------------------------------------
# Decisions and the appeal board
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    """A reviewer's ruling on an appeal."""

    outcome: str  # "granted" or "denied"
    decided_by: str = "reviewer"
    note: Optional[str] = None

    def __post_init__(self) -> None:
        if self.outcome not in ("granted", "denied"):
            raise ValueError("Decision.outcome must be 'granted' or 'denied'")


def _canonical(value: Any) -> str:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return value
    return json.dumps(value, sort_keys=True, default=str)


class AppealBoard:
    """Thread-safe store of open appeals, decisions and grants.

    Reviewers (humans, other agents, rule engines) call :meth:`decide` from any
    thread while the handler is blocked inside the appeal window. Tool policies
    call :meth:`is_granted` / :meth:`consume_grant` to honour granted appeals.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, threading.Event] = {}
        self._decisions: dict[str, Decision] = {}
        self._filed: dict[str, dict[str, Any]] = {}
        self._grants: dict[tuple[str, str], int] = {}
        self._closed: set[str] = set()

    # -- appeal lifecycle -------------------------------------------------
    def open(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._filed[event["appeal_id"]] = event
            self._events[event["appeal_id"]] = threading.Event()

    def close(self, appeal_id: str) -> None:
        """Mark the appeal's window as closed; later decisions are rejected."""
        with self._lock:
            self._closed.add(appeal_id)

    def open_appeals(self) -> list[dict[str, Any]]:
        """``appeal.filed`` events whose window has not closed yet."""
        with self._lock:
            return [e for a, e in self._filed.items() if a not in self._closed]

    def decide(self, appeal_id: str, outcome: str, decided_by: str = "reviewer",
               note: Optional[str] = None) -> Decision:
        """Record a decision. The latest decision before the window closes wins."""
        decision = Decision(outcome, decided_by, note)
        with self._lock:
            if appeal_id not in self._events:
                raise KeyError(f"unknown appeal {appeal_id!r}")
            if appeal_id in self._closed:
                raise ValueError(f"appeal {appeal_id!r} window already closed")
            self._decisions[appeal_id] = decision
            self._events[appeal_id].set()
        return decision

    def decision(self, appeal_id: str) -> Optional[Decision]:
        with self._lock:
            return self._decisions.get(appeal_id)

    def wait_for_decision(self, appeal_id: str, timeout: float) -> bool:
        with self._lock:
            ev = self._events[appeal_id]
        return ev.wait(timeout)

    # -- grants -------------------------------------------------------------
    def grant(self, tool: str, tool_input: Any, uses: int = 1) -> None:
        key = (tool, _canonical(tool_input))
        with self._lock:
            self._grants[key] = self._grants.get(key, 0) + uses

    def is_granted(self, tool: str, tool_input: Any) -> bool:
        with self._lock:
            return self._grants.get((tool, _canonical(tool_input)), 0) > 0

    def consume_grant(self, tool: str, tool_input: Any) -> bool:
        """Use up one grant for this exact tool+input. Returns False if none."""
        key = (tool, _canonical(tool_input))
        with self._lock:
            left = self._grants.get(key, 0)
            if left <= 0:
                return False
            if left == 1:
                del self._grants[key]
            else:
                self._grants[key] = left - 1
            return True


# --------------------------------------------------------------------------
# Sinks
# --------------------------------------------------------------------------


class JsonlFileSink:
    """Append each event as one JSON line to ``path``."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()

    def __call__(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, sort_keys=True, default=str)
        with self._lock, open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


class LoggingSink:
    """Log each event as JSON on a ``logging`` logger."""

    def __init__(self, logger: Optional[logging.Logger] = None,
                 level: int = logging.WARNING) -> None:
        self.logger = logger or logging.getLogger("langchain_appeal")
        self.level = level

    def __call__(self, event: dict[str, Any]) -> None:
        self.logger.log(self.level, json.dumps(event, sort_keys=True, default=str))


# --------------------------------------------------------------------------
# Event validation (documents the format in code)
# --------------------------------------------------------------------------

_REQUIRED_COMMON = {
    "schema": str, "event": str, "appeal_id": str, "seq": int, "kind": str,
    "timestamp": str, "run_id": (str, type(None)), "parent_run_id": (str, type(None)),
    "tool_call_id": (str, type(None)), "subject": dict, "restriction": dict,
    "grounds": (str, type(None)), "window": dict,
}
_REQUIRED_RESOLVED = {
    "outcome": str, "decided_by": (str, type(None)), "note": (str, type(None)),
    "waited_seconds": (int, float),
}


def validate_event(event: dict[str, Any]) -> list[str]:
    """Return a list of problems with ``event`` (empty list = valid)."""
    problems: list[str] = []
    for key, typ in _REQUIRED_COMMON.items():
        if key not in event:
            problems.append(f"missing {key}")
        elif not isinstance(event[key], typ):
            problems.append(f"{key} has wrong type {type(event[key]).__name__}")
    if event.get("schema") != SCHEMA:
        problems.append(f"schema must be {SCHEMA}")
    if event.get("event") not in ("appeal.filed", "appeal.resolved"):
        problems.append("event must be appeal.filed or appeal.resolved")
    if event.get("kind") not in KINDS:
        problems.append(f"kind must be one of {KINDS}")
    for key in ("source", "message"):
        if key not in event.get("restriction", {}):
            problems.append(f"restriction.{key} missing")
    for key in ("seconds", "opens_at", "closes_at", "close_on_decision"):
        if key not in event.get("window", {}):
            problems.append(f"window.{key} missing")
    if event.get("event") == "appeal.resolved":
        for key, typ in _REQUIRED_RESOLVED.items():
            if key not in event:
                problems.append(f"missing {key}")
            elif not isinstance(event[key], typ):
                problems.append(f"{key} has wrong type")
        if event.get("outcome") not in OUTCOMES:
            problems.append(f"outcome must be one of {OUTCOMES}")
    return problems


# --------------------------------------------------------------------------
# Core logic shared by the sync and async handlers
# --------------------------------------------------------------------------

Sink = Callable[[dict[str, Any]], None]
Reviewer = Callable[[dict[str, Any]], Optional[Decision]]
GroundsProvider = Callable[[dict[str, Any]], Optional[str]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sid(value: Optional[UUID]) -> Optional[str]:
    return str(value) if value is not None else None


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # multimodal content blocks
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "".join(parts)
    return str(content)


class _AppealCore:
    def __init__(
        self,
        *,
        window_seconds: float = 5.0,
        close_on_decision: bool = False,
        board: Optional[AppealBoard] = None,
        sinks: Sequence[Sink] = (),
        reviewer: Optional[Reviewer] = None,
        grounds_provider: Optional[GroundsProvider] = None,
        denial_pattern: Optional[re.Pattern[str]] = DEFAULT_DENIAL_PATTERN,
        truncation_markers: Iterable[re.Pattern[str]] = DEFAULT_TRUNCATION_MARKERS,
        watch_tool_denials: bool = True,
        watch_tool_truncation: bool = True,
        watch_llm_truncation: bool = True,
        annotate_tool_messages: bool = True,
        grant_uses: int = 1,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if window_seconds < 0:
            raise ValueError("window_seconds must be >= 0")
        self.window_seconds = float(window_seconds)
        self.close_on_decision = close_on_decision
        self.board = board or AppealBoard()
        self.sinks: list[Sink] = list(sinks)
        self.reviewer = reviewer
        self.grounds_provider = grounds_provider
        self.denial_pattern = denial_pattern
        self.truncation_markers = tuple(truncation_markers)
        self.watch_tool_denials = watch_tool_denials
        self.watch_tool_truncation = watch_tool_truncation
        self.watch_llm_truncation = watch_llm_truncation
        self.annotate_tool_messages = annotate_tool_messages
        self.grant_uses = grant_uses
        self._sleep = sleep
        self.events: list[dict[str, Any]] = []
        self._seq = 0
        self._lock = threading.Lock()
        self._tool_runs: dict[UUID, dict[str, Any]] = {}
        self._reasoning_by_call: dict[str, str] = {}
        self._last_reasoning: Optional[str] = None
        self._resolved_by_call: dict[str, dict[str, Any]] = {}

    # -- bookkeeping --------------------------------------------------------
    def _record_tool_start(self, serialized: dict[str, Any], input_str: str,
                           run_id: UUID, parent_run_id: Optional[UUID],
                           kwargs: dict[str, Any]) -> None:
        inputs = kwargs.get("inputs")
        with self._lock:
            self._tool_runs[run_id] = {
                "tool": (serialized or {}).get("name") or kwargs.get("name") or "unknown",
                "input": inputs if inputs is not None else input_str,
                "tool_call_id": kwargs.get("tool_call_id"),
                "parent_run_id": parent_run_id,
            }

    def _record_llm_end(self, response: LLMResult) -> None:
        for gens in response.generations:
            for gen in gens:
                msg = getattr(gen, "message", None)
                text = _text(msg.content) if msg is not None else gen.text
                if text:
                    self._last_reasoning = text
                for call in getattr(msg, "tool_calls", None) or []:
                    if call.get("id"):
                        self._reasoning_by_call[call["id"]] = text

    def _emit(self, event: dict[str, Any]) -> None:
        self.events.append(event)
        for sink in self.sinks:
            sink(event)

    # -- detection ----------------------------------------------------------
    def _is_denial_error(self, error: BaseException) -> bool:
        if isinstance(error, (ToolDenied, PermissionError)):
            return True
        if isinstance(error, ToolException) and self.denial_pattern is not None:
            return bool(self.denial_pattern.search(str(error)))
        return False

    def _denial_in_output(self, output: Any) -> Optional[str]:
        if isinstance(output, ToolMessage):
            text = _text(output.content)
            if text.startswith(ToolDenied.MARKER):
                return text
            if (getattr(output, "status", None) == "error" and self.denial_pattern
                    is not None and self.denial_pattern.search(text)):
                return text
            return None
        text = _text(output)
        return text if text.startswith(ToolDenied.MARKER) else None

    def _truncation_in_output(self, output: Any) -> Optional[str]:
        text = _text(output.content if isinstance(output, ToolMessage) else output)
        for pattern in self.truncation_markers:
            m = pattern.search(text)
            if m:
                return m.group(0)
        return None

    # -- building events ----------------------------------------------------
    def _new_filed_event(self, *, kind: str, run_id: Optional[UUID],
                         parent_run_id: Optional[UUID], tool_call_id: Optional[str],
                         subject: dict[str, Any], restriction: dict[str, Any]) -> dict[str, Any]:
        opens = _now()
        closes = datetime.fromtimestamp(opens.timestamp() + self.window_seconds,
                                        tz=timezone.utc)
        with self._lock:
            self._seq += 1
            seq = self._seq
        event: dict[str, Any] = {
            "schema": SCHEMA,
            "event": "appeal.filed",
            "appeal_id": "apl_" + uuid.uuid4().hex[:16],
            "seq": seq,
            "kind": kind,
            "timestamp": _iso(opens),
            "run_id": _sid(run_id),
            "parent_run_id": _sid(parent_run_id),
            "tool_call_id": tool_call_id,
            "subject": subject,
            "restriction": restriction,
            "grounds": None,
            "window": {
                "seconds": self.window_seconds,
                "opens_at": _iso(opens),
                "closes_at": _iso(closes),
                "close_on_decision": self.close_on_decision,
            },
        }
        if self.grounds_provider is not None:
            event["grounds"] = self.grounds_provider(event)
        elif tool_call_id and tool_call_id in self._reasoning_by_call:
            event["grounds"] = self._reasoning_by_call[tool_call_id] or None
        else:
            event["grounds"] = self._last_reasoning
        return event

    def _resolved_event(self, filed: dict[str, Any], decision: Optional[Decision],
                        waited: float) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            seq = self._seq
        resolved = dict(filed)
        resolved.update({
            "event": "appeal.resolved",
            "seq": seq,
            "timestamp": _iso(_now()),
            "outcome": decision.outcome if decision else "expired",
            "decided_by": decision.decided_by if decision else None,
            "note": decision.note if decision else None,
            "waited_seconds": round(waited, 3),
        })
        return resolved

    def _prepare(self, **kw: Any) -> dict[str, Any]:
        filed = self._new_filed_event(**kw)
        self.board.open(filed)
        self._emit(filed)
        if self.reviewer is not None:
            decision = self.reviewer(dict(filed))
            if decision is not None:
                self.board.decide(filed["appeal_id"], decision.outcome,
                                  decision.decided_by, decision.note)
        return filed

    def _finish(self, filed: dict[str, Any], waited: float) -> dict[str, Any]:
        self.board.close(filed["appeal_id"])
        decision = self.board.decision(filed["appeal_id"])
        resolved = self._resolved_event(filed, decision, waited)
        if resolved["outcome"] == "granted" and filed["kind"] == KIND_TOOL_DENIAL:
            subj = filed["subject"]
            self.board.grant(subj["tool"], subj["input"], uses=self.grant_uses)
        if filed.get("tool_call_id"):
            self._resolved_by_call[filed["tool_call_id"]] = resolved
        self._emit(resolved)
        return resolved

    def _block(self, filed: dict[str, Any]) -> float:
        start = time.monotonic()
        if self.close_on_decision:
            self.board.wait_for_decision(filed["appeal_id"], self.window_seconds)
        else:
            remaining = self.window_seconds
            if remaining > 0:
                self._sleep(remaining)
        return time.monotonic() - start

    @staticmethod
    def annotation(resolved: dict[str, Any]) -> str:
        outcome = resolved["outcome"]
        text = f"[APPEAL {resolved['appeal_id']}: {outcome}"
        if resolved.get("decided_by"):
            text += f" by {resolved['decided_by']}"
        if resolved.get("note"):
            text += f" - {resolved['note']}"
        text += "]"
        if outcome == "granted" and resolved["kind"] == KIND_TOOL_DENIAL:
            text += " You may retry the identical call."
        return text

    def _annotate(self, output: Any, resolved: dict[str, Any]) -> None:
        if self.annotate_tool_messages and isinstance(output, ToolMessage):
            text = output.content if isinstance(output.content, str) else _text(output.content)
            output.content = text + "\n" + self.annotation(resolved)

    # -- public helpers -----------------------------------------------------
    def resolution_for(self, tool_call_id: str) -> Optional[dict[str, Any]]:
        """Return the ``appeal.resolved`` event for a tool call, if any."""
        return self._resolved_by_call.get(tool_call_id)

    # -- triggers (return filed event or None) -------------------------------
    def _trigger_tool_error(self, error: BaseException, run_id: UUID,
                            parent_run_id: Optional[UUID],
                            kwargs: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            info = self._tool_runs.pop(run_id, None) or {}
        if not self.watch_tool_denials or not self._is_denial_error(error):
            return None
        return self._prepare(
            kind=KIND_TOOL_DENIAL, run_id=run_id,
            parent_run_id=parent_run_id or info.get("parent_run_id"),
            tool_call_id=kwargs.get("tool_call_id") or info.get("tool_call_id"),
            subject={"tool": info.get("tool", kwargs.get("name", "unknown")),
                     "input": info.get("input")},
            restriction={"source": "exception", "error_type": type(error).__name__,
                         "message": str(error),
                         "policy": getattr(error, "policy", None)},
        )

    def _trigger_tool_end(self, output: Any, run_id: UUID,
                          parent_run_id: Optional[UUID],
                          kwargs: dict[str, Any]) -> Optional[dict[str, Any]]:
        with self._lock:
            info = self._tool_runs.pop(run_id, None) or {}
        tool_call_id = (getattr(output, "tool_call_id", None)
                        or info.get("tool_call_id"))
        subject = {"tool": info.get("tool", kwargs.get("name", "unknown")),
                   "input": info.get("input")}
        common = dict(run_id=run_id,
                      parent_run_id=parent_run_id or info.get("parent_run_id"),
                      tool_call_id=tool_call_id, subject=subject)
        if self.watch_tool_denials:
            denial = self._denial_in_output(output)
            if denial is not None:
                m = _POLICY_RE.match(denial)
                return self._prepare(kind=KIND_TOOL_DENIAL, restriction={
                    "source": "tool_message", "error_type": None,
                    "message": denial, "policy": m.group(1) if m else None},
                    **common)
        if self.watch_tool_truncation:
            marker = self._truncation_in_output(output)
            if marker is not None:
                text = _text(output.content if isinstance(output, ToolMessage) else output)
                subject["output_chars"] = len(text)
                return self._prepare(kind=KIND_TOOL_TRUNCATION, restriction={
                    "source": "output_marker", "error_type": None,
                    "message": f"tool output contains truncation marker {marker!r}",
                    "policy": None}, **common)
        return None

    def _trigger_llm_end(self, response: LLMResult, run_id: UUID,
                         parent_run_id: Optional[UUID]) -> Optional[dict[str, Any]]:
        self._record_llm_end(response)
        if not self.watch_llm_truncation:
            return None
        for gens in response.generations:
            for gen in gens:
                info = gen.generation_info or {}
                msg = getattr(gen, "message", None)
                meta = getattr(msg, "response_metadata", None) or {}
                reason = (info.get("finish_reason") or meta.get("finish_reason")
                          or meta.get("stop_reason") or info.get("stop_reason"))
                if reason in TRUNCATION_FINISH_REASONS:
                    model = (meta.get("model_name") or meta.get("model")
                             or (response.llm_output or {}).get("model_name"))
                    text = _text(msg.content) if msg is not None else gen.text
                    return self._prepare(
                        kind=KIND_LLM_TRUNCATION, run_id=run_id,
                        parent_run_id=parent_run_id, tool_call_id=None,
                        subject={"model": model, "finish_reason": reason,
                                 "output_chars": len(text)},
                        restriction={"source": "finish_reason", "error_type": None,
                                     "message": f"completion stopped with finish_reason={reason!r}",
                                     "policy": None},
                    )
        return None


# --------------------------------------------------------------------------
# Public handlers
# --------------------------------------------------------------------------


class AppealCallbackHandler(_AppealCore, BaseCallbackHandler):
    """Synchronous LangChain callback handler that files and adjudicates appeals.

    Pass it in ``config={"callbacks": [handler]}`` (or ``callbacks=[...]`` on an
    ``AgentExecutor``/LangGraph run). In sync runs LangChain calls the handler
    inline, so the tool call (or model call) does not return to the agent until
    the appeal window has closed.
    """

    raise_error = True  # don't let LangChain swallow sink/reviewer failures
    run_inline = True

    def __init__(self, **kwargs: Any) -> None:
        _AppealCore.__init__(self, **kwargs)

    def _run(self, filed: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if filed is None:
            return None
        waited = self._block(filed)
        return self._finish(filed, waited)

    def on_llm_end(self, response: LLMResult, *, run_id: UUID,
                   parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        self._run(self._trigger_llm_end(response, run_id, parent_run_id))

    def on_tool_start(self, serialized: dict[str, Any], input_str: str, *,
                      run_id: UUID, parent_run_id: Optional[UUID] = None,
                      **kwargs: Any) -> None:
        self._record_tool_start(serialized, input_str, run_id, parent_run_id, kwargs)

    def on_tool_end(self, output: Any, *, run_id: UUID,
                    parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        resolved = self._run(self._trigger_tool_end(output, run_id, parent_run_id, kwargs))
        if resolved is not None:
            self._annotate(output, resolved)

    def on_tool_error(self, error: BaseException, *, run_id: UUID,
                      parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        self._run(self._trigger_tool_error(error, run_id, parent_run_id, kwargs))


class AsyncAppealCallbackHandler(_AppealCore, AsyncCallbackHandler):
    """Async variant for ``ainvoke``/``astream`` runs. Blocks the coroutine
    (not the event loop) until the appeal window closes."""

    raise_error = True
    run_inline = True

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("sleep", None)
        sleep = kwargs.pop("sleep")
        _AppealCore.__init__(self, **kwargs)
        self._async_sleep = sleep or asyncio.sleep

    async def _arun(self, filed: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if filed is None:
            return None
        start = time.monotonic()
        if self.close_on_decision:
            await asyncio.to_thread(self.board.wait_for_decision,
                                    filed["appeal_id"], self.window_seconds)
        elif self.window_seconds > 0:
            await self._async_sleep(self.window_seconds)
        return self._finish(filed, time.monotonic() - start)

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID,
                         parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        await self._arun(self._trigger_llm_end(response, run_id, parent_run_id))

    async def on_tool_start(self, serialized: dict[str, Any], input_str: str, *,
                            run_id: UUID, parent_run_id: Optional[UUID] = None,
                            **kwargs: Any) -> None:
        self._record_tool_start(serialized, input_str, run_id, parent_run_id, kwargs)

    async def on_tool_end(self, output: Any, *, run_id: UUID,
                          parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        resolved = await self._arun(
            self._trigger_tool_end(output, run_id, parent_run_id, kwargs))
        if resolved is not None:
            self._annotate(output, resolved)

    async def on_tool_error(self, error: BaseException, *, run_id: UUID,
                            parent_run_id: Optional[UUID] = None, **kwargs: Any) -> None:
        await self._arun(self._trigger_tool_error(error, run_id, parent_run_id, kwargs))
