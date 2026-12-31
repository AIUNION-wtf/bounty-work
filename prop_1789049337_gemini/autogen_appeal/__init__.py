"""autogen_appeal: catch tool denials in AutoGen agents and send them through an appeal pipeline.

This module is the framework-independent core. It has no third-party dependencies, so the
policy, detection, appeal and audit-log logic can be used (and tested) without AutoGen.
The AutoGen-specific adapters live in :mod:`autogen_appeal.autogen_hooks`
(``AppealingTool``, ``wrap_tools``, ``AppealInterventionHandler``, ``ModelReviewer``).

Flow for one tool call::

    agent asks for tool T(args)
        -> policy check ............ denied? -> DenialEvent(source="policy")
        -> run the tool ............ raised a denial? -> DenialEvent(source="exception")
        -> (optional) inspect result  looks like a denial? -> DenialEvent(source="result")
    DenialEvent -> AppealPipeline: justification -> reviewers in order -> AppealDecision
        GRANTED  -> run (or re-run) the call, possibly with amended arguments
        UPHELD / ESCALATED -> return a clear denial message to the agent (or raise AppealUpheld)
    every appeal is written to the configured sinks (memory, JSONL hash chain, logging)
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import functools
import hashlib
import inspect
import json
import logging
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

__version__ = "0.1.0"

__all__ = [
    "Outcome",
    "DenialEvent",
    "AppealRequest",
    "AppealDecision",
    "AppealRecord",
    "ToolDenied",
    "AppealUpheld",
    "DenialDetector",
    "deny_tools",
    "allow_only",
    "deny_if",
    "combine_policies",
    "RuleReviewer",
    "HumanReviewer",
    "AppealPipeline",
    "MemorySink",
    "JsonlSink",
    "LoggingSink",
    "verify_jsonl",
    "AppealInterceptor",
    "active_grant",
]

logger = logging.getLogger("autogen_appeal")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _run_sync(coro: Awaitable[Any]) -> Any:
    """Run a coroutine from synchronous code, even if this thread already has a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)  # type: ignore[arg-type]
    ctx = contextvars.copy_context()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(ctx.run, asyncio.run, coro).result()


# --------------------------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------------------------


class Outcome(str, Enum):
    GRANTED = "granted"  # the denial is overturned; the call may proceed
    UPHELD = "upheld"  # the denial stands
    ESCALATED = "escalated"  # this reviewer defers; the next reviewer decides


@dataclass
class DenialEvent:
    """One denied tool call, as caught by the interceptor."""

    tool_name: str
    arguments: Dict[str, Any]
    reason: str
    source: str = "policy"  # "policy" | "exception" | "result"
    agent_name: Optional[str] = None
    call_id: Optional[str] = None
    denial_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: str = field(default_factory=_now)

    def key(self) -> str:
        """Identity of the call, used to cap repeated appeals of the same request."""
        return _canonical([self.agent_name, self.tool_name, self.arguments])


@dataclass
class AppealRequest:
    """What a reviewer sees: the denial, the agent-side justification, and prior appeals of the same call."""

    denial: DenialEvent
    justification: str
    attempt: int
    history: List["AppealRecord"] = field(default_factory=list)


@dataclass
class AppealDecision:
    outcome: Outcome
    rationale: str
    reviewer: str = "unknown"
    amended_arguments: Optional[Dict[str, Any]] = None  # a grant may narrow the call

    def __post_init__(self) -> None:
        self.outcome = Outcome(self.outcome)


@dataclass
class AppealRecord:
    denial: DenialEvent
    justification: str
    decision: AppealDecision
    attempt: int
    trail: List[Dict[str, Any]] = field(default_factory=list)  # every reviewer's answer, in order
    decided_at: str = field(default_factory=_now)
    appeal_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def granted(self) -> bool:
        return self.decision.outcome is Outcome.GRANTED

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["decision"]["outcome"] = self.decision.outcome.value
        return d


class ToolDenied(Exception):
    """Raise this from a tool (or a backend) to signal an execution denial the interceptor should appeal."""

    def __init__(self, reason: str, tool_name: Optional[str] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.tool_name = tool_name


class AppealUpheld(ToolDenied):
    """Raised by the interceptor in ``on_upheld="raise"`` mode when an appeal does not overturn a denial."""

    def __init__(self, record: AppealRecord) -> None:
        super().__init__(record.denial.reason, record.denial.tool_name)
        self.record = record


# --------------------------------------------------------------------------------------------
# Policies: callables (tool_name, arguments) -> None (allowed) or a reason string (denied).
# Returning False also means denied; True or None means allowed.
# --------------------------------------------------------------------------------------------

Policy = Callable[[str, Mapping[str, Any]], Union[None, bool, str, Awaitable[Union[None, bool, str]]]]


def deny_tools(*names: str, reason: str = "tool is blocked by policy") -> Policy:
    blocked = set(names)

    def policy(tool_name: str, arguments: Mapping[str, Any]) -> Optional[str]:
        return f"{tool_name}: {reason}" if tool_name in blocked else None

    return policy


def allow_only(*names: str, reason: str = "tool is not on the allowlist") -> Policy:
    allowed = set(names)

    def policy(tool_name: str, arguments: Mapping[str, Any]) -> Optional[str]:
        return None if tool_name in allowed else f"{tool_name}: {reason}"

    return policy


def deny_if(predicate: Callable[[str, Mapping[str, Any]], bool], reason: str) -> Policy:
    def policy(tool_name: str, arguments: Mapping[str, Any]) -> Optional[str]:
        return reason if predicate(tool_name, arguments) else None

    return policy


def combine_policies(*policies: Policy) -> Policy:
    """First policy that denies wins."""

    async def policy(tool_name: str, arguments: Mapping[str, Any]) -> Optional[str]:
        for p in policies:
            verdict = _normalise_verdict(await _maybe_await(p(tool_name, arguments)), tool_name)
            if verdict is not None:
                return verdict
        return None

    return policy


def _normalise_verdict(verdict: Any, tool_name: str) -> Optional[str]:
    if verdict is None or verdict is True:
        return None
    if verdict is False:
        return f"{tool_name}: denied by policy"
    return str(verdict)


# --------------------------------------------------------------------------------------------
# Detection of denials raised or returned by tools
# --------------------------------------------------------------------------------------------

DEFAULT_DENIAL_PATTERNS = (
    r"permission denied",
    r"access (is )?denied",
    r"\bnot (allowed|permitted|authori[sz]ed)\b",
    r"\bunauthori[sz]ed\b",
    r"\bforbidden\b",
    r"denied by (policy|administrator|admin|the operator)",
    r"\bpolicy violation\b",
    r"\bblocked by (policy|guardrail|sandbox)\b",
)


class DenialDetector:
    """Decides whether an exception (or, optionally, a tool result) is an execution *denial*.

    Ordinary failures (bad arguments, timeouts, bugs) are not denials and are re-raised untouched.
    """

    def __init__(
        self,
        exception_types: Tuple[type, ...] = (ToolDenied, PermissionError),
        patterns: Iterable[str] = DEFAULT_DENIAL_PATTERNS,
        match_exception_messages: bool = True,
        inspect_results: bool = False,
    ) -> None:
        self.exception_types = tuple(exception_types)
        self._regex = re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE) if patterns else None
        self.match_exception_messages = match_exception_messages
        self.inspect_results = inspect_results

    def match_text(self, text: str) -> bool:
        return bool(self._regex and self._regex.search(text))

    def classify_exception(self, exc: BaseException) -> Optional[str]:
        """Return a denial reason, or None if the exception is not a denial. Follows __cause__/__context__."""
        seen = set()
        current: Optional[BaseException] = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if isinstance(current, self.exception_types):
                return getattr(current, "reason", None) or str(current) or type(current).__name__
            if self.match_exception_messages and self.match_text(str(current)):
                return str(current)
            current = current.__cause__ or current.__context__
        return None

    def classify_result(self, result: Any) -> Optional[str]:
        if not self.inspect_results or not isinstance(result, str):
            return None
        return result if self.match_text(result) else None


# --------------------------------------------------------------------------------------------
# Reviewers: callables (AppealRequest) -> AppealDecision | None (abstain). May be async.
# --------------------------------------------------------------------------------------------

Reviewer = Callable[[AppealRequest], Union[Optional[AppealDecision], Awaitable[Optional[AppealDecision]]]]


class RuleReviewer:
    """Deterministic reviewer built from (predicate, outcome, rationale) rules; first match wins.

    ``predicate`` receives the :class:`AppealRequest`. Unmatched appeals are abstained (None).
    """

    def __init__(
        self,
        rules: Sequence[Tuple[Callable[[AppealRequest], bool], Union[Outcome, str], str]],
        name: str = "rules",
    ) -> None:
        self.rules = [(pred, Outcome(outcome), rationale) for pred, outcome, rationale in rules]
        self.name = name

    def __call__(self, request: AppealRequest) -> Optional[AppealDecision]:
        for pred, outcome, rationale in self.rules:
            if pred(request):
                return AppealDecision(outcome, rationale, reviewer=self.name)
        return None


class HumanReviewer:
    """Asks a person to rule on the appeal. ``input_fn`` defaults to :func:`input`; inject one in tests or UIs.

    Answers: ``g``/``y`` grant, ``u``/``n`` uphold, ``e`` escalate. Anything else upholds (fail closed).
    """

    def __init__(self, input_fn: Callable[[str], str] = input, name: str = "human") -> None:
        self.input_fn = input_fn
        self.name = name

    def __call__(self, request: AppealRequest) -> AppealDecision:
        d = request.denial
        prompt = (
            f"\n[APPEAL] agent={d.agent_name} tool={d.tool_name} args={_canonical(d.arguments)}\n"
            f"  denied because: {d.reason}\n  justification: {request.justification}\n"
            "  grant (g) / uphold (u) / escalate (e)? "
        )
        answer = (self.input_fn(prompt) or "").strip().lower()[:1]
        if answer in ("g", "y"):
            return AppealDecision(Outcome.GRANTED, "granted by human reviewer", reviewer=self.name)
        if answer == "e":
            return AppealDecision(Outcome.ESCALATED, "escalated by human reviewer", reviewer=self.name)
        return AppealDecision(Outcome.UPHELD, "upheld by human reviewer", reviewer=self.name)


def default_justifier(denial: DenialEvent) -> str:
    who = denial.agent_name or "the agent"
    return (
        f"{who} requests reconsideration of a denied call to '{denial.tool_name}' "
        f"with arguments {_canonical(denial.arguments)}. Denial reason given: {denial.reason!r}."
    )


# --------------------------------------------------------------------------------------------
# Audit sinks
# --------------------------------------------------------------------------------------------


class MemorySink:
    def __init__(self) -> None:
        self.records: List[AppealRecord] = []

    def write(self, record: AppealRecord) -> None:
        self.records.append(record)


class LoggingSink:
    def __init__(self, log: logging.Logger = logger, level: int = logging.WARNING) -> None:
        self.log, self.level = log, level

    def write(self, record: AppealRecord) -> None:
        d = record.denial
        self.log.log(
            self.level,
            "appeal %s: tool=%s agent=%s outcome=%s reviewer=%s reason=%r",
            record.appeal_id,
            d.tool_name,
            d.agent_name,
            record.decision.outcome.value,
            record.decision.reviewer,
            d.reason,
        )


_GENESIS = "0" * 64


class JsonlSink:
    """Append-only JSON Lines log. Each line carries ``prev_hash`` and ``hash`` (SHA-256 over the
    previous hash plus the canonical record), so edits or deletions are detectable with :func:`verify_jsonl`."""

    def __init__(self, path: Union[str, Path]) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._prev = _GENESIS
        if self.path.exists():
            lines = [ln for ln in self.path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if lines:
                self._prev = json.loads(lines[-1])["hash"]

    def write(self, record: AppealRecord) -> None:
        with self._lock:
            body = record.to_dict()
            digest = hashlib.sha256((self._prev + _canonical(body)).encode("utf-8")).hexdigest()
            line = {"prev_hash": self._prev, "hash": digest, "record": body}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, sort_keys=True) + "\n")
            self._prev = digest


def verify_jsonl(path: Union[str, Path]) -> Tuple[bool, Optional[int]]:
    """Check a :class:`JsonlSink` file. Returns (True, None) if intact, else (False, index of first bad line)."""
    prev = _GENESIS
    for i, raw in enumerate(ln for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()):
        try:
            line = json.loads(raw)
            expected = hashlib.sha256((prev + _canonical(line["record"])).encode("utf-8")).hexdigest()
        except (ValueError, KeyError, TypeError):
            return False, i
        if line.get("prev_hash") != prev or line.get("hash") != expected:
            return False, i
        prev = expected
    return True, None


# --------------------------------------------------------------------------------------------
# The appeal pipeline
# --------------------------------------------------------------------------------------------


class AppealPipeline:
    """Runs one appeal: build a justification, ask reviewers in order, record the result.

    * A reviewer returning ``None`` abstains; ``ESCALATED`` defers to the next reviewer.
      The first ``GRANTED`` or ``UPHELD`` is final.
    * A reviewer that raises is logged in the trail and skipped (it never grants by accident).
    * If nobody decides, ``default_outcome`` applies (``UPHELD`` by default: fail closed).
    * ``max_appeals`` caps appeals of the *same* call (agent + tool + arguments), so an agent
      cannot loop on the appeal channel; further attempts are upheld without calling reviewers.
    """

    def __init__(
        self,
        reviewers: Sequence[Reviewer],
        justifier: Optional[Callable[[DenialEvent], Union[str, Awaitable[str]]]] = None,
        sinks: Optional[Sequence[Any]] = None,
        default_outcome: Union[Outcome, str] = Outcome.UPHELD,
        max_appeals: int = 3,
    ) -> None:
        self.reviewers = list(reviewers)
        self.justifier = justifier or default_justifier
        self.sinks = list(sinks) if sinks is not None else [MemorySink()]
        self.default_outcome = Outcome(default_outcome)
        if self.default_outcome is Outcome.GRANTED:
            raise ValueError("default_outcome=GRANTED would overturn every denial nobody reviewed")
        self.max_appeals = max_appeals
        self.history: List[AppealRecord] = []
        self._lock = threading.Lock()

    def _prior(self, denial: DenialEvent) -> List[AppealRecord]:
        key = denial.key()
        with self._lock:
            return [r for r in self.history if r.denial.key() == key]

    async def appeal(self, denial: DenialEvent) -> AppealRecord:
        prior = self._prior(denial)
        attempt = len(prior) + 1
        trail: List[Dict[str, Any]] = []
        if attempt > self.max_appeals:
            justification = "(not requested: appeal limit reached)"
            decision = AppealDecision(
                Outcome.UPHELD, f"appeal limit of {self.max_appeals} reached for this call", reviewer="pipeline"
            )
        else:
            justification = str(await _maybe_await(self.justifier(denial)))
            request = AppealRequest(denial, justification, attempt, prior)
            decision = None
            for reviewer in self.reviewers:
                rname = getattr(reviewer, "name", None) or getattr(reviewer, "__name__", type(reviewer).__name__)
                try:
                    answer = await _maybe_await(reviewer(request))
                except Exception as exc:  # a broken reviewer must not decide anything
                    trail.append({"reviewer": rname, "error": f"{type(exc).__name__}: {exc}"})
                    logger.exception("reviewer %s failed", rname)
                    continue
                if answer is None:
                    trail.append({"reviewer": rname, "outcome": "abstained"})
                    continue
                if not isinstance(answer, AppealDecision):
                    trail.append({"reviewer": rname, "error": f"returned {type(answer).__name__}, ignored"})
                    continue
                if answer.reviewer == "unknown":
                    answer.reviewer = rname
                trail.append({"reviewer": answer.reviewer, "outcome": answer.outcome.value, "rationale": answer.rationale})
                if answer.outcome is not Outcome.ESCALATED:
                    decision = answer
                    break
            if decision is None:
                decision = AppealDecision(
                    self.default_outcome, "no reviewer overturned the denial", reviewer="pipeline-default"
                )
        return self.log(AppealRecord(denial, justification, decision, attempt, trail))

    def log(self, record: AppealRecord) -> AppealRecord:
        """Add a record to the history and write it to every sink (sink failures are logged, not raised)."""
        with self._lock:
            self.history.append(record)
        for sink in self.sinks:
            try:
                sink.write(record)
            except Exception:
                logger.exception("appeal sink %r failed", sink)
        return record

    def appeal_sync(self, denial: DenialEvent) -> AppealRecord:
        return _run_sync(self.appeal(denial))


# --------------------------------------------------------------------------------------------
# The interceptor
# --------------------------------------------------------------------------------------------

_ACTIVE_GRANT: contextvars.ContextVar[Optional[AppealRecord]] = contextvars.ContextVar("autogen_appeal_grant", default=None)


def active_grant() -> Optional[AppealRecord]:
    """Inside a tool re-run after a granted appeal, the granting :class:`AppealRecord`; otherwise None.

    A backend that raised :class:`ToolDenied` can check this to honour the grant on the retry.
    """
    return _ACTIVE_GRANT.get()


def default_upheld_message(record: AppealRecord) -> str:
    d, dec = record.denial, record.decision
    return (
        f"TOOL CALL DENIED: '{d.tool_name}' was not executed. Reason: {d.reason}. "
        f"An appeal was filed automatically (appeal {record.appeal_id[:12]}, attempt {record.attempt}) and was "
        f"{dec.outcome.value.upper()} by {dec.reviewer}: {dec.rationale}. "
        "Do not repeat this call; choose another approach or ask the user."
    )


class AppealInterceptor:
    """Framework-independent interceptor. :meth:`intercept` runs one tool call with denial handling.

    Args:
        pipeline: the :class:`AppealPipeline` to send denials to.
        policy: optional pre-execution policy (see :func:`deny_tools`, :func:`allow_only`, ...).
        detector: decides which exceptions/results are denials (default :class:`DenialDetector`).
        agent_name: recorded on every :class:`DenialEvent`.
        retry_on_grant: after a granted appeal of an exception/result denial, re-run the call once
            with :func:`active_grant` set. Policy denials always run the call when granted.
        on_upheld: ``"message"`` returns a denial string to the agent (the model sees it as the tool
            result); ``"raise"`` raises :class:`AppealUpheld`.
    """

    def __init__(
        self,
        pipeline: AppealPipeline,
        policy: Optional[Policy] = None,
        detector: Optional[DenialDetector] = None,
        agent_name: Optional[str] = None,
        retry_on_grant: bool = True,
        on_upheld: str = "message",
        upheld_message: Callable[[AppealRecord], str] = default_upheld_message,
    ) -> None:
        if on_upheld not in ("message", "raise"):
            raise ValueError("on_upheld must be 'message' or 'raise'")
        self.pipeline = pipeline
        self.policy = policy
        self.detector = detector or DenialDetector()
        self.agent_name = agent_name
        self.retry_on_grant = retry_on_grant
        self.on_upheld = on_upheld
        self.upheld_message = upheld_message

    async def check_policy(self, tool_name: str, arguments: Mapping[str, Any]) -> Optional[str]:
        if self.policy is None:
            return None
        return _normalise_verdict(await _maybe_await(self.policy(tool_name, arguments)), tool_name)

    def _denial(self, tool_name: str, arguments: Mapping[str, Any], reason: str, source: str, call_id: Optional[str]) -> DenialEvent:
        return DenialEvent(tool_name, dict(arguments), reason, source, self.agent_name, call_id)

    def _refuse(self, record: AppealRecord) -> str:
        if self.on_upheld == "raise":
            raise AppealUpheld(record)
        return self.upheld_message(record)

    async def _run_granted(self, call: Callable[[Dict[str, Any]], Any], args: Dict[str, Any], record: AppealRecord) -> Any:
        token = _ACTIVE_GRANT.set(record)
        try:
            return await _maybe_await(call(args))
        finally:
            _ACTIVE_GRANT.reset(token)

    async def intercept(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        call: Callable[[Dict[str, Any]], Any],
        call_id: Optional[str] = None,
    ) -> Any:
        """Run ``call(arguments)`` (sync or async) with policy check, denial capture and appeal."""
        args = dict(arguments)

        reason = await self.check_policy(tool_name, args)
        if reason is not None:
            record = await self.pipeline.appeal(self._denial(tool_name, args, reason, "policy", call_id))
            if not record.granted:
                return self._refuse(record)
            args = dict(record.decision.amended_arguments or args)
            return await self._run_granted(call, args, record)

        try:
            result = await _maybe_await(call(args))
        except Exception as exc:
            reason = self.detector.classify_exception(exc)
            if reason is None:
                raise
            source, failure = "exception", exc
        else:
            reason = self.detector.classify_result(result)
            if reason is None:
                return result
            source, failure = "result", None

        record = await self.pipeline.appeal(self._denial(tool_name, args, reason, source, call_id))
        if not (record.granted and self.retry_on_grant):
            if record.granted and failure is not None:  # granted but no retry configured: surface original error
                raise failure
            if record.granted:
                return result
            return self._refuse(record)
        retry_args = dict(record.decision.amended_arguments or args)
        try:
            retried = await self._run_granted(call, retry_args, record)
        except Exception as exc:
            if self.detector.classify_exception(exc) is None:
                raise
            # Denied again even with the grant: report it, but do not open a second appeal loop.
            followup = AppealRecord(
                record.denial,
                record.justification,
                AppealDecision(Outcome.UPHELD, f"granted, but the tool denied the retry: {exc}", reviewer="backend"),
                record.attempt,
                record.trail + [{"reviewer": "backend", "outcome": "upheld", "rationale": str(exc)}],
            )
            return self._refuse(self.pipeline.log(followup))
        return retried

    def intercept_sync(self, tool_name: str, arguments: Mapping[str, Any], call: Callable[[Dict[str, Any]], Any], call_id: Optional[str] = None) -> Any:
        return _run_sync(self.intercept(tool_name, arguments, call, call_id))

    def wrap_callable(self, fn: Callable[..., Any], name: Optional[str] = None) -> Callable[..., Any]:
        """Wrap a plain keyword-argument function. Async functions stay async; sync stay sync.

        For AutoGen ``AssistantAgent`` prefer :func:`autogen_appeal.autogen_hooks.wrap_tools`, which
        builds the tool schema from the original function before wrapping.
        """
        tool_name = name or fn.__name__

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(**kwargs: Any) -> Any:
                return await self.intercept(tool_name, kwargs, lambda a: fn(**a))

            return async_wrapper

        @functools.wraps(fn)
        def sync_wrapper(**kwargs: Any) -> Any:
            return self.intercept_sync(tool_name, kwargs, lambda a: fn(**a))

        return sync_wrapper
