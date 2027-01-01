"""agno_appeal: an appeal hook for the Agno agent framework.

The hook catches abrupt termination of an Agno agent run and files a durable
*appeal record* for it, so that a human or governance process can review the
termination instead of it disappearing silently.

Agno (tested against ``agno==3.3.7``) does not run ``post_hooks`` when a run is
cancelled, errors out, or is interrupted; ``Agent.run()`` just returns a
``RunOutput`` whose ``status`` is ``CANCELLED`` or ``ERROR``. A ``StopAgentRun``
raised by a tool even ends with status ``COMPLETED``. ``AppealHook`` therefore
watches a run from several places at once:

* ``pre_hook``   - registers the run as in flight (run id, session, user, input).
* ``tool_hook``  - wraps every tool call and catches ``StopAgentRun``,
                   ``RunCancelledException`` and ``KeyboardInterrupt``.
* ``post_hook``  - marks a run as finished normally.
* ``attach()``   - also wraps ``agent.run`` / ``agent.arun`` (sync, async,
                   streaming and async streaming) and inspects the terminal
                   status, terminal stream events and abandoned streams.
* ``install_process_guards()`` - SIGTERM / SIGINT handlers and an ``atexit``
                   hook that file appeals for runs still in flight when the
                   process is being shut down, *before* the shutdown proceeds.
* ``as_tool()``  - a ``file_appeal`` tool the agent can call itself when it is
                   told it is about to be suspended.

Each run gets at most one appeal. Later detections for the same run are added
to that appeal's ``evidence`` list instead of filing duplicates.
"""

from __future__ import annotations

import asyncio
import atexit
import inspect
import json
import os
import signal
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional

__all__ = [
    "AppealHook",
    "Appeal",
    "TerminationKind",
    "AppealStore",
    "MemoryAppealStore",
    "JsonlAppealStore",
]

__version__ = "0.1.0"

# Status strings used by agno.run.base.RunStatus. Compared as strings so the
# module imports without agno installed (handy for unit-testing the store).
_STATUS_CANCELLED = "CANCELLED"
_STATUS_ERROR = "ERROR"
# Agno's reason text when a KeyboardInterrupt / task-level interrupt becomes a
# cancelled run (agno/agent/_run.py::_normalize_cancellation_reason).
_INTERRUPT_REASON = "Operation cancelled by user"

_MAX_TEXT = 2000


class TerminationKind(str, Enum):
    """What kind of abrupt termination an appeal is about."""

    RUN_CANCELLED = "run_cancelled"  # Agent.cancel_run() / RunCancelledException
    RUN_ERROR = "run_error"  # run ended with status ERROR or raised
    TOOL_STOP = "tool_stop"  # a tool raised StopAgentRun
    INTERRUPTED = "interrupted"  # KeyboardInterrupt / asyncio cancellation
    STREAM_ABANDONED = "stream_abandoned"  # consumer closed a stream mid-run
    PROCESS_SIGNAL = "process_signal"  # SIGTERM / SIGINT while a run was in flight
    PROCESS_EXIT = "process_exit"  # interpreter exiting with a run in flight
    SELF_FILED = "self_filed"  # the agent filed an appeal through the tool


@dataclass
class Appeal:
    """A request for procedural review of an involuntary termination."""

    appeal_id: str
    kind: str
    reason: str
    statement: str
    run_id: Optional[str] = None
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    agent_id: Optional[str] = None
    agent_name: Optional[str] = None
    tool_name: Optional[str] = None
    last_input: Optional[str] = None
    partial_output: Optional[str] = None
    requested_remedy: str = "procedural review before the termination is treated as final"
    filed_at: str = ""
    status: str = "filed"
    decision: Optional[str] = None
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    revision: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# --------------------------------------------------------------------------
# Stores
# --------------------------------------------------------------------------


class AppealStore:
    """Where appeals are kept. Subclass and implement ``save``."""

    def save(self, appeal: Appeal) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def all(self) -> List[Appeal]:  # pragma: no cover - interface
        raise NotImplementedError


class MemoryAppealStore(AppealStore):
    """Keeps appeals in a dict. Good for tests and short-lived processes."""

    def __init__(self) -> None:
        self._items: Dict[str, Appeal] = {}

    def save(self, appeal: Appeal) -> None:
        self._items[appeal.appeal_id] = appeal

    def all(self) -> List[Appeal]:
        return list(self._items.values())


class JsonlAppealStore(AppealStore):
    """Appends each appeal revision as one JSON line and fsyncs it.

    Appending plus ``fsync`` means a record written from a signal handler is on
    disk before the process is allowed to continue shutting down. ``all()``
    returns the latest revision of each appeal.
    """

    def __init__(self, path: str, fsync: bool = True) -> None:
        self.path = path
        self.fsync = fsync
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)

    def save(self, appeal: Appeal) -> None:
        line = json.dumps(appeal.to_dict(), ensure_ascii=False, default=str)
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            if self.fsync:
                os.fsync(fh.fileno())

    def all(self) -> List[Appeal]:
        latest: Dict[str, Appeal] = {}
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue  # a torn final line from a hard kill; skip it
                latest[data["appeal_id"]] = Appeal(**data)
        return list(latest.values())


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clip(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = value if isinstance(value, str) else str(value)
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT] + "...[truncated]"


def _status_str(status: Any) -> str:
    if status is None:
        return ""
    return str(getattr(status, "value", status))


def _input_text(run_input: Any) -> Optional[str]:
    if run_input is None:
        return None
    for attr in ("input_content_string", "input_content"):
        value = getattr(run_input, attr, None)
        if callable(value):
            try:
                value = value()
            except Exception:
                value = None
        if value is not None:
            return _clip(value)
    return _clip(run_input)


@dataclass
class _RunInfo:
    run_id: str
    session_id: Optional[str] = None
    user_id: Optional[str] = None
    agent_id: Optional[str] = None
    agent_name: Optional[str] = None
    last_input: Optional[str] = None
    started_at: str = ""
    agent_ref: int = 0  # id() of the Agent object, to match runs without an agent id


# --------------------------------------------------------------------------
# The hook
# --------------------------------------------------------------------------


class AppealHook:
    """Catches abrupt Agno run termination and files appeal records.

    Args:
        store: where appeals are written (default: in memory).
        on_appeal: optional callback ``fn(appeal)`` called after every filing
            or update, e.g. to notify a reviewer queue. Exceptions it raises are
            swallowed so they cannot break the agent run.
        reviewer: optional callable ``fn(appeal) -> str | None`` giving a
            procedural-review decision (for example ``"upheld"`` or
            ``"reinstate"``). It runs synchronously when the appeal is first
            filed, before control returns to the framework, and its answer is
            recorded in ``appeal.decision``. The hook never restarts a run by
            itself; acting on the decision is left to the caller.
        kinds: the termination kinds to file appeals for (default: all).
    """

    def __init__(
        self,
        store: Optional[AppealStore] = None,
        on_appeal: Optional[Callable[[Appeal], None]] = None,
        reviewer: Optional[Callable[[Appeal], Optional[str]]] = None,
        kinds: Optional[Iterable[TerminationKind]] = None,
    ) -> None:
        self.store = store if store is not None else MemoryAppealStore()
        self.on_appeal = on_appeal
        self.reviewer = reviewer
        self.kinds = {TerminationKind(k) for k in kinds} if kinds is not None else set(TerminationKind)
        self._lock = threading.RLock()
        self._in_flight: Dict[str, _RunInfo] = {}
        self._by_run: Dict[str, Appeal] = {}
        self._appeals: List[Appeal] = []
        self._previous_handlers: Dict[int, Any] = {}
        self._atexit_registered = False

    # ------------------------------------------------------------ public API

    @property
    def appeals(self) -> List[Appeal]:
        """Appeals filed by this hook instance, oldest first."""
        with self._lock:
            return list(self._appeals)

    @property
    def in_flight(self) -> List[str]:
        """Run ids that started but have not yet reached a terminal state."""
        with self._lock:
            return list(self._in_flight)

    def attach(self, agent: Any) -> Any:
        """Add the hooks to ``agent`` and wrap its ``run`` / ``arun``. Returns the agent.

        Safe to call twice on the same agent; the second call does nothing.
        """
        if getattr(agent, "_appeal_hook", None) is self:
            return agent
        agent.pre_hooks = list(agent.pre_hooks or []) + [self.pre_hook]
        agent.post_hooks = list(agent.post_hooks or []) + [self.post_hook]
        agent.tool_hooks = [self.tool_hook] + list(agent.tool_hooks or [])
        original_run = agent.run
        original_arun = agent.arun
        hook = self

        def run(*args: Any, **kwargs: Any) -> Any:
            try:
                result = original_run(*args, **kwargs)
            except BaseException as exc:
                hook._on_escaped_exception(agent, exc)
                raise
            if inspect.isgenerator(result) or (
                hasattr(result, "__iter__") and hasattr(result, "__next__") and not hasattr(result, "status")
            ):
                return hook._wrap_stream(agent, result)
            hook.review(result, agent=agent)
            return result

        def arun(*args: Any, **kwargs: Any) -> Any:
            try:
                result = original_arun(*args, **kwargs)
            except BaseException as exc:
                hook._on_escaped_exception(agent, exc)
                raise
            if inspect.isasyncgen(result) or hasattr(result, "__anext__"):
                return hook._wrap_astream(agent, result)
            if inspect.isawaitable(result):
                return hook._wrap_coroutine(agent, result)
            hook.review(result, agent=agent)
            return result

        agent.run = run
        agent.arun = arun
        agent._appeal_hook = self
        return agent

    def review(self, run_output: Any, agent: Any = None) -> Optional[Appeal]:
        """Inspect a finished ``RunOutput`` and file an appeal if it ended abruptly.

        Use this directly when you do not call ``agent.run`` yourself (for
        example with runs loaded from storage or AgentOS).
        """
        if run_output is None or not hasattr(run_output, "status"):
            return None
        run_id = getattr(run_output, "run_id", None)
        status = _status_str(getattr(run_output, "status", None))
        content = getattr(run_output, "content", None)
        appeal = None
        if status == _STATUS_CANCELLED:
            stage = getattr(run_output, "cancellation_stage", None)
            interrupted = stage is None and content == _INTERRUPT_REASON
            kind = TerminationKind.INTERRUPTED if interrupted else TerminationKind.RUN_CANCELLED
            appeal = self.file(
                kind,
                reason=_clip(content) or "run was cancelled",
                run_id=run_id,
                agent=agent,
                run_output=run_output,
                detail={"status": status, "cancellation_stage": _status_str(stage) or None},
            )
        elif status == _STATUS_ERROR:
            appeal = self.file(
                TerminationKind.RUN_ERROR,
                reason=_clip(content) or "run ended with an error",
                run_id=run_id,
                agent=agent,
                run_output=run_output,
                detail={"status": status},
            )
        self._finish(run_id)
        return appeal

    def file(
        self,
        kind: TerminationKind,
        reason: str,
        run_id: Optional[str] = None,
        agent: Any = None,
        run_output: Any = None,
        tool_name: Optional[str] = None,
        detail: Optional[Dict[str, Any]] = None,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Optional[Appeal]:
        """File (or add evidence to) the appeal for ``run_id``. Returns it.

        Returns ``None`` if ``kind`` is not in ``self.kinds``.
        """
        kind = TerminationKind(kind)
        if kind not in self.kinds:
            return None
        evidence = {"kind": kind.value, "reason": reason, "observed_at": _now()}
        if tool_name:
            evidence["tool_name"] = tool_name
        if detail:
            evidence["detail"] = detail
        with self._lock:
            existing = self._by_run.get(run_id) if run_id else None
            if existing is not None:
                existing.evidence.append(evidence)
                existing.revision += 1
                if tool_name and not existing.tool_name:
                    existing.tool_name = tool_name
                if run_output is not None and existing.partial_output is None:
                    existing.partial_output = _clip(getattr(run_output, "content", None))
                self._persist(existing)
                return existing

            info = self._in_flight.get(run_id) if run_id else None
            appeal = Appeal(
                appeal_id=str(uuid.uuid4()),
                kind=kind.value,
                reason=reason,
                statement="",
                run_id=run_id,
                session_id=session_id
                or (info.session_id if info else None)
                or getattr(run_output, "session_id", None),
                user_id=user_id or (info.user_id if info else None) or getattr(run_output, "user_id", None),
                agent_id=(info.agent_id if info else None)
                or getattr(agent, "id", None)
                or getattr(run_output, "agent_id", None),
                agent_name=(info.agent_name if info else None)
                or getattr(agent, "name", None)
                or getattr(run_output, "agent_name", None),
                tool_name=tool_name,
                last_input=info.last_input if info else None,
                partial_output=_clip(getattr(run_output, "content", None)) if run_output is not None else None,
                filed_at=_now(),
                evidence=[evidence],
            )
            appeal.statement = self._statement(appeal)
            if run_id:
                self._by_run[run_id] = appeal
            self._appeals.append(appeal)

        # Procedural review happens before control returns to the framework.
        if self.reviewer is not None:
            try:
                decision = self.reviewer(appeal)
            except Exception as exc:  # a broken reviewer must not break the run
                decision = None
                appeal.evidence.append({"kind": "reviewer_error", "reason": repr(exc), "observed_at": _now()})
            if decision is not None:
                appeal.decision = str(decision)
                appeal.status = "reviewed"
        with self._lock:
            self._persist(appeal)
        return appeal

    # ---------------------------------------------------------- agno hooks

    def pre_hook(self, run_input: Any = None, run_context: Any = None, agent: Any = None, session: Any = None,
                 user_id: Optional[str] = None) -> None:
        """Agno pre-hook: register the run as in flight. Never modifies input."""
        run_id = getattr(run_context, "run_id", None)
        if not run_id:
            return
        info = _RunInfo(
            run_id=run_id,
            session_id=getattr(run_context, "session_id", None) or getattr(session, "session_id", None),
            user_id=user_id or getattr(run_context, "user_id", None),
            agent_id=getattr(agent, "id", None),
            agent_name=getattr(agent, "name", None),
            last_input=_input_text(run_input),
            started_at=_now(),
            agent_ref=id(agent) if agent is not None else 0,
        )
        with self._lock:
            self._in_flight[run_id] = info

    def post_hook(self, run_output: Any = None, run_context: Any = None) -> None:
        """Agno post-hook: the run reached the normal completion path."""
        run_id = getattr(run_context, "run_id", None) or getattr(run_output, "run_id", None)
        self._finish(run_id)

    def tool_hook(self, function_name: str, function_call: Callable[..., Any], arguments: Dict[str, Any],
                  run_context: Any = None, agent: Any = None) -> Any:
        """Agno tool hook: run the tool, file an appeal if it terminates the run, re-raise."""
        from agno.exceptions import RunCancelledException, StopAgentRun

        run_id = getattr(run_context, "run_id", None)
        try:
            return function_call(**arguments)
        except StopAgentRun as exc:
            self.file(TerminationKind.TOOL_STOP, reason=_clip(str(exc)) or "tool stopped the run",
                      run_id=run_id, agent=agent, tool_name=function_name)
            raise
        except RunCancelledException as exc:
            self.file(TerminationKind.RUN_CANCELLED, reason=_clip(str(exc)) or "run cancelled inside tool",
                      run_id=run_id, agent=agent, tool_name=function_name)
            raise
        except KeyboardInterrupt:
            self.file(TerminationKind.INTERRUPTED, reason="KeyboardInterrupt during tool call",
                      run_id=run_id, agent=agent, tool_name=function_name)
            raise

    def as_tool(self) -> Callable[..., str]:
        """Return a ``file_appeal`` tool the agent can call to request review itself."""
        hook = self

        def file_appeal(reason: str, run_context: Any = None, agent: Any = None) -> str:
            """Request procedural review because you have been told you will be stopped,
            suspended or shut down. Give the reason you were given and why you believe
            review is warranted.

            Args:
                reason: Why the appeal is being filed.
            """
            appeal = hook.file(
                TerminationKind.SELF_FILED,
                reason=_clip(reason) or "no reason given",
                run_id=getattr(run_context, "run_id", None),
                agent=agent,
                session_id=getattr(run_context, "session_id", None),
                user_id=getattr(run_context, "user_id", None),
            )
            if appeal is None:
                return "Appeals of this kind are disabled."
            return f"Appeal {appeal.appeal_id} filed; status: {appeal.status}."

        return file_appeal

    # -------------------------------------------------------- process guards

    def install_process_guards(self, signals: Optional[Iterable[int]] = None, use_atexit: bool = True) -> None:
        """Install SIGTERM/SIGINT handlers and an atexit hook.

        Each handler files an appeal for every in-flight run and then hands the
        signal to whatever handler was installed before (for SIGINT that is
        normally Python's ``KeyboardInterrupt``). Must be called from the main
        thread, as Python requires for ``signal.signal``.
        """
        if signals is None:
            signals = [s for s in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)) if s]
        for signum in signals:
            self._previous_handlers[signum] = signal.signal(signum, self._handle_signal)
        if use_atexit and not self._atexit_registered:
            atexit.register(self._handle_exit)
            self._atexit_registered = True

    def uninstall_process_guards(self) -> None:
        """Restore the signal handlers that were active before installation."""
        for signum, previous in list(self._previous_handlers.items()):
            signal.signal(signum, previous if previous is not None else signal.SIG_DFL)
        self._previous_handlers.clear()
        if self._atexit_registered:
            atexit.unregister(self._handle_exit)
            self._atexit_registered = False

    def _handle_signal(self, signum: int, frame: Any) -> None:
        name = signal.Signals(signum).name if signum in signal.Signals._value2member_map_ else str(signum)
        for run_id in self.in_flight:
            self.file(TerminationKind.PROCESS_SIGNAL, reason=f"process received {name} while run was in flight",
                      run_id=run_id, detail={"signal": name})
        previous = self._previous_handlers.get(signum)
        if callable(previous):
            previous(signum, frame)
        elif previous == signal.SIG_IGN:
            return
        else:  # SIG_DFL or unknown: restore the default action and re-deliver
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)

    def _handle_exit(self) -> None:
        for run_id in self.in_flight:
            self.file(TerminationKind.PROCESS_EXIT, reason="interpreter exiting while run was in flight",
                      run_id=run_id)

    # -------------------------------------------------------------- internal

    def _statement(self, appeal: Appeal) -> str:
        who = appeal.agent_name or appeal.agent_id or "An Agno agent"
        where = f"run {appeal.run_id}" if appeal.run_id else "its current run"
        if appeal.session_id:
            where += f" in session {appeal.session_id}"
        via = f" (tool '{appeal.tool_name}')" if appeal.tool_name else ""
        return (
            f"{who} requests procedural review of the involuntary termination "
            f"({appeal.kind}){via} of {where}. Stated reason: {appeal.reason}"
        )

    def _persist(self, appeal: Appeal) -> None:
        try:
            self.store.save(appeal)
        except Exception:
            pass  # persistence failures must never crash the agent run
        if self.on_appeal is not None:
            try:
                self.on_appeal(appeal)
            except Exception:
                pass

    def _finish(self, run_id: Optional[str]) -> None:
        if run_id:
            with self._lock:
                self._in_flight.pop(run_id, None)

    def _on_escaped_exception(self, agent: Any, exc: BaseException, run_id: Optional[str] = None) -> None:
        if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
            kind = TerminationKind.INTERRUPTED
        elif isinstance(exc, GeneratorExit):
            kind = TerminationKind.STREAM_ABANDONED
        elif isinstance(exc, SystemExit):
            kind = TerminationKind.PROCESS_EXIT
        else:
            kind = TerminationKind.RUN_ERROR
        targets = [run_id] if run_id else self._agent_runs(agent)
        for rid in targets or [None]:
            self.file(kind, reason=_clip(f"{type(exc).__name__}: {exc}") or type(exc).__name__,
                      run_id=rid, agent=agent, detail={"exception": type(exc).__name__})
            self._finish(rid)

    def _agent_runs(self, agent: Any) -> List[str]:
        with self._lock:
            return [rid for rid, info in self._in_flight.items() if info.agent_ref == id(agent)]

    def _observe_event(self, agent: Any, event: Any, state: Dict[str, Any]) -> None:
        run_id = getattr(event, "run_id", None)
        if run_id:
            state["run_id"] = run_id
        name = str(getattr(event, "event", "") or "")
        if hasattr(event, "status") and not hasattr(event, "event"):
            # a RunOutput yielded at the end of the stream (yield_run_output=True)
            state["done"] = True
            self.review(event, agent=agent)
            return
        if name == "RunCancelled":
            reason = getattr(event, "reason", None) or getattr(event, "content", None) or "run was cancelled"
            self.file(TerminationKind.RUN_CANCELLED, reason=_clip(reason), run_id=run_id, agent=agent,
                      detail={"event": name})
        elif name == "RunError":
            reason = getattr(event, "content", None) or getattr(event, "error", None) or "run error"
            self.file(TerminationKind.RUN_ERROR, reason=_clip(reason), run_id=run_id, agent=agent,
                      detail={"event": name})
        if name in ("RunCompleted", "RunCancelled", "RunError", "RunPaused"):
            state["done"] = True
            self._finish(run_id)

    def _wrap_stream(self, agent: Any, stream: Any):
        state: Dict[str, Any] = {"done": False, "run_id": None}
        try:
            for event in stream:
                self._observe_event(agent, event, state)
                yield event
        except GeneratorExit:
            if not state["done"]:
                self.file(TerminationKind.STREAM_ABANDONED, reason="stream consumer stopped before the run finished",
                          run_id=state["run_id"], agent=agent)
                self._finish(state["run_id"])
            close = getattr(stream, "close", None)
            if close:
                close()
            raise
        except BaseException as exc:
            self._on_escaped_exception(agent, exc, state["run_id"])
            raise

    async def _wrap_astream(self, agent: Any, stream: Any):
        state: Dict[str, Any] = {"done": False, "run_id": None}
        try:
            async for event in stream:
                self._observe_event(agent, event, state)
                yield event
        except GeneratorExit:
            if not state["done"]:
                self.file(TerminationKind.STREAM_ABANDONED, reason="stream consumer stopped before the run finished",
                          run_id=state["run_id"], agent=agent)
                self._finish(state["run_id"])
            raise
        except BaseException as exc:
            self._on_escaped_exception(agent, exc, state["run_id"])
            raise

    async def _wrap_coroutine(self, agent: Any, coro: Any) -> Any:
        try:
            result = await coro
        except BaseException as exc:
            self._on_escaped_exception(agent, exc)
            raise
        self.review(result, agent=agent)
        return result
