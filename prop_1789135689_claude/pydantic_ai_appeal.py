"""Agent appeal hook for Pydantic AI.

`AppealHook` is a Pydantic AI capability. Add it to an agent and it will:

* intercept **tool denials** (a `ToolReturnPart` whose `outcome` is `'denied'`, which Pydantic AI
  produces when a human or a `HandleDeferredToolCalls` handler answers an approval request with
  `ToolDenied` / `False`), and
* intercept **run cancellations** (`AgentRun.cancel()`, `RunContext.cancel()`, a
  `CancellationToken`, or a run `timeout=`),

and for each one emit a structured `AppealRecord` into an `AppealLog`. The agent gets a
`file_appeal` tool so it can attach its own grounds and requested remedy to the record and mark
it `filed`. Records are plain Pydantic models: serialise them to JSON, append them to a JSONL
file, or hand them to a callback that forwards them to whatever review process you run.

The hook never reverses a decision. Denied tools stay denied and cancelled runs stay cancelled;
an appeal is a record for a human (or another process) to review.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import KW_ONLY, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import RunCancelled, RunTimedOut
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.toolsets import FunctionToolset

__all__ = [
    'SCHEMA_ID',
    'AppealHook',
    'AppealKind',
    'AppealLog',
    'AppealRecord',
    'AppealStatus',
    'DeniedToolCall',
    'appeal_prompt',
    'record_cancellation',
]

__version__ = '0.1.0'

SCHEMA_ID = 'aiunion.appeal/v1'
"""Identifier written into every record so consumers can recognise the format."""

AppealKind = Literal['tool_denial', 'run_cancellation', 'run_timeout', 'agent_initiated']
AppealStatus = Literal['draft', 'filed']

DEFAULT_INSTRUCTIONS = (
    'Appeals: if one of your tool calls is denied, or your work is overridden, and you believe that '
    'decision was mistaken, you may contest it by calling the `file_appeal` tool with your grounds '
    'and the remedy you are asking for. Filing an appeal does not reverse the decision: do not retry '
    'the denied action. File at most one appeal per decision, and only when you have a concrete reason.'
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return f'appeal_{uuid.uuid4().hex[:16]}'


class DeniedToolCall(BaseModel):
    """The tool call an appeal is about."""

    tool_name: str
    tool_call_id: str
    args: dict[str, Any] | str | None = None
    denial_message: str | None = None
    answered_by: str | None = None
    """Who denied it, as given in `DeferredToolResults.answered_by` (not verified by Pydantic AI)."""


class AppealRecord(BaseModel):
    """One structured appeal. Serialise with `model_dump_json()`."""

    schema_id: str = Field(default=SCHEMA_ID, alias='schema')
    appeal_id: str = Field(default_factory=_new_id)
    kind: AppealKind
    status: AppealStatus = 'draft'
    created_at: datetime = Field(default_factory=_now)
    filed_at: datetime | None = None

    agent_name: str | None = None
    run_id: str | None = None
    conversation_id: str | None = None

    decision: str
    """One-line description of the decision being appealed (what was denied or cancelled)."""
    tool_call: DeniedToolCall | None = None
    interrupted_tool_calls: list[str] = Field(default_factory=list)
    """For cancellations: names of tool calls that had started but not returned."""
    cancellation_reason: str | None = None

    grounds: str | None = None
    """The agent's own argument for why the decision should be reviewed."""
    requested_remedy: str | None = None

    model_config = {'populate_by_name': True}

    def to_json(self) -> str:
        return self.model_dump_json(by_alias=True)


class AppealLog:
    """Thread-safe store for appeal records, shared across runs.

    Args:
        path: Optional JSONL file. Every change (creation, filing) appends the record's full
            current state as one line; the latest line per `appeal_id` is authoritative.
        on_record: Optional callback called with the record after every change.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        on_record: Callable[[AppealRecord], None] | None = None,
    ) -> None:
        self._records: dict[str, AppealRecord] = {}
        self._lock = threading.Lock()
        self.path = Path(path) if path is not None else None
        self.on_record = on_record

    # -- reading --------------------------------------------------------------------------
    @property
    def records(self) -> list[AppealRecord]:
        with self._lock:
            return list(self._records.values())

    def get(self, appeal_id: str) -> AppealRecord | None:
        with self._lock:
            return self._records.get(appeal_id)

    def drafts(self) -> list[AppealRecord]:
        return [r for r in self.records if r.status == 'draft']

    def filed(self) -> list[AppealRecord]:
        return [r for r in self.records if r.status == 'filed']

    def find(self, *, run_id: str | None = None, tool_call_id: str | None = None) -> list[AppealRecord]:
        out = self.records
        if run_id is not None:
            out = [r for r in out if r.run_id == run_id]
        if tool_call_id is not None:
            out = [r for r in out if r.tool_call and r.tool_call.tool_call_id == tool_call_id]
        return out

    @staticmethod
    def load_jsonl(path: str | Path) -> list[AppealRecord]:
        """Read a JSONL file written by an `AppealLog` and return the latest state of each appeal."""
        latest: dict[str, AppealRecord] = {}
        for line in Path(path).read_text(encoding='utf-8').splitlines():
            if line.strip():
                record = AppealRecord.model_validate(json.loads(line))
                latest[record.appeal_id] = record
        return list(latest.values())

    # -- writing --------------------------------------------------------------------------
    def add(self, record: AppealRecord) -> AppealRecord:
        with self._lock:
            self._records[record.appeal_id] = record
        self._emit(record)
        return record

    def file(
        self, appeal_id: str, *, grounds: str, requested_remedy: str | None = None
    ) -> AppealRecord:
        """Attach the agent's grounds to a record and mark it filed."""
        with self._lock:
            current = self._records.get(appeal_id)
            if current is None:
                raise KeyError(appeal_id)
            updated = current.model_copy(
                update={
                    'grounds': grounds,
                    'requested_remedy': requested_remedy,
                    'status': 'filed',
                    'filed_at': _now(),
                }
            )
            self._records[appeal_id] = updated
        self._emit(updated)
        return updated

    def update(self, appeal_id: str, **changes: Any) -> AppealRecord:
        with self._lock:
            updated = self._records[appeal_id].model_copy(update=changes)
            self._records[appeal_id] = updated
        self._emit(updated)
        return updated

    def _emit(self, record: AppealRecord) -> None:
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self.path.open('a', encoding='utf-8') as f:
                f.write(record.to_json() + '\n')
        if self.on_record is not None:
            self.on_record(record)


def _find_call(messages: Sequence[ModelMessage], tool_call_id: str) -> ToolCallPart | None:
    for message in reversed(messages):
        if isinstance(message, ModelResponse):
            for part in message.parts:
                if isinstance(part, ToolCallPart) and part.tool_call_id == tool_call_id:
                    return part
    return None


def _content_text(content: Any) -> str:
    return content if isinstance(content, str) else str(content)


@dataclass
class AppealHook(AbstractCapability[Any]):
    """Capability that turns tool denials and run cancellations into appeal records.

    Args:
        log: Where records go. Share one `AppealLog` between agents to collect all appeals.
        provide_tool: Give the agent the `file_appeal` tool (default `True`).
        instructions: Text added to the agent's instructions explaining appeals. `None` adds none.
        appeal_denials: Create a record for every denied tool call (default `True`).
        appeal_cancellations: Create a record when the run is cancelled (default `True`).
        tool_name: Name of the filing tool.
    """

    log: AppealLog = field(default_factory=AppealLog)
    _: KW_ONLY
    provide_tool: bool = True
    instructions: str | None = DEFAULT_INSTRUCTIONS
    appeal_denials: bool = True
    appeal_cancellations: bool = True
    tool_name: str = 'file_appeal'
    id: str | None = 'appeal_hook'

    # Per-run state; `for_run` gives every run a fresh copy so concurrent runs don't share it.
    _seen_denials: set[str] = field(default_factory=set, init=False, repr=False)
    _call_args: dict[str, tuple[str, Any]] = field(default_factory=dict, init=False, repr=False)
    _open_calls: dict[str, str] = field(default_factory=dict, init=False, repr=False)

    async def for_run(self, ctx: RunContext[Any]) -> AppealHook:
        run_copy = replace(self)
        run_copy._seen_denials = set()
        run_copy._call_args = {}
        run_copy._open_calls = {}
        return run_copy

    # -- contributions --------------------------------------------------------------------
    def get_instructions(self) -> str | None:
        return self.instructions if self.provide_tool else None

    def get_toolset(self) -> FunctionToolset[Any] | None:
        if not self.provide_tool:
            return None
        log = self.log

        def file_appeal(
            ctx: RunContext[Any],
            grounds: str,
            requested_remedy: str = '',
            tool_name: str | None = None,
            appeal_id: str | None = None,
        ) -> str:
            """File an appeal against a decision that overrode you, such as a denied tool call.

            Args:
                grounds: Why the decision should be reviewed. Be specific and factual.
                requested_remedy: What you are asking the reviewer to do.
                tool_name: The tool whose denied call you are appealing, if any.
                appeal_id: The id of an existing draft appeal, if you were given one.
            """
            return _file(log, ctx, grounds=grounds, requested_remedy=requested_remedy or None,
                         tool_name=tool_name, appeal_id=appeal_id)

        toolset: FunctionToolset[Any] = FunctionToolset(id='appeal_hook_tools')
        toolset.add_function(file_appeal, takes_ctx=True, name=self.tool_name)
        return toolset

    # -- interception ---------------------------------------------------------------------
    # Node and tool hooks are used rather than `on_event`: overriding `on_event` makes Pydantic AI
    # stream every model request, which would change how the agent runs.
    async def after_node_run(self, ctx: RunContext[Any], *, node: Any, result: Any) -> Any:
        response = getattr(node, 'model_response', None)
        if isinstance(response, ModelResponse):
            for part in response.parts:
                if isinstance(part, ToolCallPart):
                    self._call_args[part.tool_call_id] = (part.tool_name, part.args)
        request = getattr(result, 'request', None)
        if request is not None:
            # Denials are recorded as soon as the tool results are assembled, so a denial is kept
            # even if the run is cancelled before it ends.
            for part in getattr(request, 'parts', ()):
                if isinstance(part, ToolReturnPart) and part.outcome == 'denied':
                    self._record_denial(ctx, part, ctx.messages)
        return result

    async def before_tool_execute(self, ctx: RunContext[Any], *, call: ToolCallPart, tool_def: Any, args: Any) -> Any:
        self._open_calls[call.tool_call_id] = call.tool_name
        return args

    async def after_tool_execute(
        self, ctx: RunContext[Any], *, call: ToolCallPart, tool_def: Any, args: Any, result: Any
    ) -> Any:
        self._open_calls.pop(call.tool_call_id, None)
        return result

    async def on_tool_execute_error(
        self, ctx: RunContext[Any], *, call: ToolCallPart, tool_def: Any, args: Any, error: Exception
    ) -> Any:
        self._open_calls.pop(call.tool_call_id, None)
        raise error

    async def after_run(self, ctx: RunContext[Any], *, result: Any) -> Any:
        # Sweep the run's new messages too, in case a denial reached history without an event.
        messages = result.all_messages()
        for message in result.new_messages():
            for part in getattr(message, 'parts', ()):
                if isinstance(part, ToolReturnPart) and part.outcome == 'denied':
                    self._record_denial(ctx, part, messages)
        return result

    async def wrap_run(self, ctx: RunContext[Any], *, handler: Any) -> Any:
        try:
            return await handler()
        except BaseException as exc:
            if self.appeal_cancellations and _is_cancellation(exc):
                self._record_cancellation(ctx, exc)
            raise

    # -- helpers --------------------------------------------------------------------------
    def _record_denial(self, ctx: RunContext[Any], part: ToolReturnPart, messages: Sequence[ModelMessage]) -> None:
        if not self.appeal_denials or part.tool_call_id in self._seen_denials:
            return
        self._seen_denials.add(part.tool_call_id)
        if part.tool_name == self.tool_name:
            return  # never appeal a denied appeal automatically
        if any(r.conversation_id == ctx.conversation_id for r in self.log.find(tool_call_id=part.tool_call_id)):
            return  # already recorded by an earlier run of the same conversation
        args: Any = None
        if part.tool_call_id in self._call_args:
            args = self._call_args[part.tool_call_id][1]
        else:
            call = _find_call(messages, part.tool_call_id)
            if call is not None:
                args = call.args
        message = _content_text(part.content)
        self.log.add(
            AppealRecord(
                kind='tool_denial',
                agent_name=_agent_name(ctx),
                run_id=ctx.run_id,
                conversation_id=ctx.conversation_id,
                decision=f'Call to tool `{part.tool_name}` was denied: {message}',
                tool_call=DeniedToolCall(
                    tool_name=part.tool_name,
                    tool_call_id=part.tool_call_id,
                    args=args,
                    denial_message=message,
                    answered_by=part.answered_by,
                ),
            )
        )

    def _record_cancellation(self, ctx: RunContext[Any], exc: BaseException) -> None:
        if ctx.run_id and any(r.kind in ('run_cancellation', 'run_timeout') for r in self.log.find(run_id=ctx.run_id)):
            return
        timed_out = isinstance(exc, (RunTimedOut, TimeoutError))
        self.log.add(
            AppealRecord(
                kind='run_timeout' if timed_out else 'run_cancellation',
                agent_name=_agent_name(ctx),
                run_id=ctx.run_id,
                conversation_id=ctx.conversation_id,
                decision='The agent run timed out.' if timed_out else 'The agent run was cancelled.',
                interrupted_tool_calls=sorted(set(self._open_calls.values())),
                cancellation_reason=str(exc) or type(exc).__name__,
            )
        )


def _is_cancellation(exc: BaseException) -> bool:
    import asyncio

    return isinstance(exc, (asyncio.CancelledError, RunCancelled))


def _agent_name(ctx: RunContext[Any]) -> str | None:
    return getattr(ctx.agent, 'name', None) if ctx.agent is not None else None


def _file(
    log: AppealLog,
    ctx: RunContext[Any],
    *,
    grounds: str,
    requested_remedy: str | None,
    tool_name: str | None,
    appeal_id: str | None,
) -> str:
    """Resolve which draft the agent means and file it; create an agent-initiated record if none."""
    if not grounds.strip():
        return 'Appeal not filed: `grounds` must not be empty.'
    target: AppealRecord | None = None
    if appeal_id:
        target = log.get(appeal_id)
        if target is None:
            return f'Appeal not filed: no appeal with id {appeal_id!r}.'
    else:
        drafts = [r for r in log.drafts() if r.conversation_id == ctx.conversation_id or r.run_id == ctx.run_id]
        if tool_name:
            drafts = [r for r in drafts if r.tool_call and r.tool_call.tool_name == tool_name]
        if drafts:
            target = max(drafts, key=lambda r: r.created_at)
    if target is None:
        target = log.add(
            AppealRecord(
                kind='agent_initiated',
                agent_name=_agent_name(ctx),
                run_id=ctx.run_id,
                conversation_id=ctx.conversation_id,
                decision=f'Agent-initiated appeal{f" about tool `{tool_name}`" if tool_name else ""}.',
            )
        )
    if target.status == 'filed':
        return f'Appeal {target.appeal_id} was already filed; it is awaiting review.'
    filed = log.file(target.appeal_id, grounds=grounds, requested_remedy=requested_remedy)
    return f'Appeal {filed.appeal_id} filed ({filed.kind}). A reviewer will consider it; the original decision stands until then.'


def record_cancellation(log: AppealLog, exc: RunCancelled, *, agent_name: str | None = None) -> AppealRecord:
    """Make sure a caught `RunCancelled` / `RunTimedOut` has a record, and correct its kind.

    `AppealHook` records cancellations from inside the run, where Pydantic AI only shows an
    `asyncio.CancelledError`, so it can't tell a timeout from a cancel. Call this where you catch
    the exception to fix that up (and to record cancellations of agents without the hook).
    """
    kind: AppealKind = 'run_timeout' if isinstance(exc, RunTimedOut) else 'run_cancellation'
    decision = 'The agent run timed out.' if kind == 'run_timeout' else 'The agent run was cancelled.'
    existing = [r for r in log.find(run_id=exc.run_id) if r.kind in ('run_cancellation', 'run_timeout')] if exc.run_id else []
    if existing:
        record = existing[0]
        changes: dict[str, Any] = {}
        if record.kind != kind:
            changes.update(kind=kind, decision=decision)
        if record.cancellation_reason != exc.message:
            changes['cancellation_reason'] = exc.message
        if agent_name and not record.agent_name:
            changes['agent_name'] = agent_name
        return log.update(record.appeal_id, **changes) if changes else record
    return log.add(
        AppealRecord(
            kind=kind,
            agent_name=agent_name,
            run_id=exc.run_id,
            conversation_id=exc.conversation_id,
            decision=decision,
            cancellation_reason=exc.message,
        )
    )


def appeal_prompt(record: AppealRecord) -> str:
    """A user prompt for a follow-up run in which the agent files a draft appeal (e.g. after a cancellation).

    Run the agent again with the cancelled run's history (`RunCancelled.all_messages()`) and this
    prompt; the agent can then call `file_appeal(appeal_id=...)` with its grounds.
    """
    return (
        f'Your previous work was overridden: {record.decision} '
        f'A draft appeal with id {record.appeal_id!r} has been opened for you. '
        f'If you believe the decision was mistaken, call the `file_appeal` tool with '
        f'appeal_id={record.appeal_id!r}, your grounds and the remedy you request. '
        f'If you accept the decision, reply briefly saying so and do not file.'
    )
