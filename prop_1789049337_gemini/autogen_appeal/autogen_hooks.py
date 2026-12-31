"""AutoGen adapters for :mod:`autogen_appeal` (targets ``autogen-core`` / ``autogen-agentchat`` 0.4+, tested on 0.7.5).

Three integration points:

* :class:`AppealingTool` / :func:`wrap_tools` - wrap ``BaseTool`` objects (or plain functions) so
  that every call made through ``AssistantAgent``, a ``StaticWorkbench`` or a ``ToolAgent`` goes
  through the interceptor. This is the main hook.
* :class:`AppealInterventionHandler` - an ``autogen_core`` intervention handler for
  ``SingleThreadedAgentRuntime``. It inspects ``FunctionCall`` messages sent to tool agents, appeals
  policy denials before the tool runs, and appeals denial-looking error results on the way back.
* :class:`ModelReviewer` - an appeal reviewer backed by any AutoGen ``ChatCompletionClient``.
"""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Iterable, List, Mapping, Optional, Sequence

from autogen_core import CancellationToken, DefaultInterventionHandler, FunctionCall
from autogen_core.models import ChatCompletionClient, FunctionExecutionResult, SystemMessage, UserMessage
from autogen_core.tool_agent import ToolExecutionException
from autogen_core.tools import BaseTool, FunctionTool
from pydantic import BaseModel

from . import (
    AppealDecision,
    AppealInterceptor,
    AppealRequest,
    DenialEvent,
    Outcome,
    _canonical,
)

__all__ = ["AppealingTool", "wrap_tools", "AppealInterventionHandler", "AppealDeniedToolException", "ModelReviewer"]


@dataclass
class AppealDeniedToolException(ToolExecutionException):
    """``ToolExecutionException`` raised when an appeal is upheld at runtime level.

    AutoGen's ``ToolException`` dataclasses leave ``BaseException.args`` empty, so ``str(exc)`` is
    blank; ``tool_agent_caller_loop`` builds the model-visible error as ``f"Error: {exc}"``. This
    subclass returns ``content`` from ``__str__`` so the denial message reaches the model.
    """

    def __str__(self) -> str:
        return self.content


class AppealingTool(BaseTool[BaseModel, Any]):
    """A ``BaseTool`` proxy that runs the wrapped tool through an :class:`AppealInterceptor`.

    The name, description and JSON schema are the wrapped tool's, so the model sees no difference.
    When an appeal is upheld the tool returns the interceptor's denial message as its result
    (or raises :class:`autogen_appeal.AppealUpheld` if the interceptor uses ``on_upheld="raise"``;
    AutoGen then reports it to the model as an error result).
    """

    def __init__(self, inner: BaseTool[Any, Any], interceptor: AppealInterceptor) -> None:
        super().__init__(
            args_type=inner.args_type(),
            return_type=inner.return_type(),
            name=inner.name,
            description=inner.description,
            strict=bool(getattr(inner, "_strict", False)),
        )
        self.inner = inner
        self.interceptor = interceptor

    @property
    def schema(self) -> Any:
        return self.inner.schema

    async def run(self, args: BaseModel, cancellation_token: CancellationToken) -> Any:
        return await self.run_json(args.model_dump(), cancellation_token)

    async def run_json(
        self, args: Mapping[str, Any], cancellation_token: CancellationToken, call_id: Optional[str] = None
    ) -> Any:
        async def call(a: Mapping[str, Any]) -> Any:
            return await self.inner.run_json(a, cancellation_token, call_id=call_id)

        return await self.interceptor.intercept(self.name, args, call, call_id=call_id)

    def return_value_as_string(self, value: Any) -> str:
        if isinstance(value, str):
            return value
        return self.inner.return_value_as_string(value)

    async def save_state_json(self) -> Mapping[str, Any]:
        return await self.inner.save_state_json()

    async def load_state_json(self, state: Mapping[str, Any]) -> None:
        await self.inner.load_state_json(state)


def wrap_tools(tools: Iterable[Any], interceptor: AppealInterceptor) -> List[AppealingTool]:
    """Wrap a list of ``BaseTool`` objects and/or plain functions for use as ``AssistantAgent(tools=...)``.

    Plain functions are first turned into ``FunctionTool`` (schema from the original signature,
    description from the docstring), exactly as ``AssistantAgent`` would do itself.
    """
    wrapped: List[AppealingTool] = []
    for tool in tools:
        if isinstance(tool, AppealingTool):
            wrapped.append(tool)
        elif isinstance(tool, BaseTool):
            wrapped.append(AppealingTool(tool, interceptor))
        elif callable(tool):
            description = (getattr(tool, "__doc__", None) or "").strip() or f"Call {tool.__name__}"
            wrapped.append(AppealingTool(FunctionTool(tool, description=description), interceptor))
        else:
            raise TypeError(f"cannot wrap {tool!r}: expected a BaseTool or a callable")
    return wrapped


class AppealInterventionHandler(DefaultInterventionHandler):
    """Runtime-level hook for ``SingleThreadedAgentRuntime(intervention_handlers=[...])``.

    * ``on_send``: a ``FunctionCall`` addressed to a tool agent is checked against the interceptor's
      policy. A denial is appealed *before* the tool runs. Granted: the call is delivered (with
      amended arguments if the reviewer narrowed it). Upheld: a ``ToolExecutionException`` carrying
      the denial message is raised to the sender, which ``tool_agent_caller_loop`` turns into an
      error ``FunctionExecutionResult`` for the model.
    * ``on_response``: an error ``FunctionExecutionResult`` whose text looks like a denial (per the
      interceptor's detector) is appealed and the outcome is appended to the result text, so the
      model learns whether a retry is allowed. The call is not re-run from here.

    Caveat (autogen-core 0.7.5): when any intervention handler raises or returns ``DropMessage``
    from ``on_send``, ``SingleThreadedAgentRuntime`` does not mark that queue item as done, so a
    later ``runtime.stop_when_idle()`` waits forever. Use ``runtime.stop()`` (or
    ``stop_when(...)``) with this handler, or use :class:`AppealingTool`, which has no such issue.

    Args:
        interceptor: supplies policy, detector, pipeline and message format.
        tool_agent_types: only watch messages to these agent types (default: all recipients).
        max_pending: how many in-flight calls to remember for matching results to arguments.
    """

    def __init__(
        self, interceptor: AppealInterceptor, tool_agent_types: Optional[Sequence[str]] = None, max_pending: int = 1024
    ) -> None:
        self.interceptor = interceptor
        self.tool_agent_types = set(tool_agent_types) if tool_agent_types else None
        self.max_pending = max_pending
        self._pending: "OrderedDict[str, FunctionCall]" = OrderedDict()

    def _remember(self, message: FunctionCall) -> None:
        self._pending[message.id] = message
        while len(self._pending) > self.max_pending:
            self._pending.popitem(last=False)

    def _watched(self, recipient: Any) -> bool:
        return self.tool_agent_types is None or getattr(recipient, "type", None) in self.tool_agent_types

    def _agent_name(self, sender: Any) -> Optional[str]:
        return self.interceptor.agent_name or (str(sender) if sender is not None else None)

    async def on_send(self, message: Any, *, message_context: Any, recipient: Any) -> Any:
        if not isinstance(message, FunctionCall) or not self._watched(recipient):
            return message
        try:
            args = json.loads(message.arguments or "{}")
        except json.JSONDecodeError:
            return message  # the tool agent reports invalid arguments itself
        if not isinstance(args, dict):
            return message
        reason = await self.interceptor.check_policy(message.name, args)
        if reason is None:
            self._remember(message)
            return message
        denial = DenialEvent(
            message.name, args, reason, "policy", self._agent_name(message_context.sender), message.id
        )
        record = await self.interceptor.pipeline.appeal(denial)
        if record.granted:
            amended = record.decision.amended_arguments
            if amended is not None:
                message = FunctionCall(id=message.id, arguments=json.dumps(amended), name=message.name)
            self._remember(message)
            return message
        raise AppealDeniedToolException(
            call_id=message.id, content=self.interceptor.upheld_message(record), name=message.name
        )

    async def on_response(self, message: Any, *, sender: Any, recipient: Any) -> Any:
        if not isinstance(message, FunctionExecutionResult):
            return message
        original = self._pending.pop(message.call_id, None)
        if not message.is_error or not self.interceptor.detector.match_text(message.content):
            return message
        try:
            args = json.loads(original.arguments) if original is not None else {}
        except json.JSONDecodeError:
            args = {}
        denial = DenialEvent(
            message.name, args if isinstance(args, dict) else {}, message.content, "result", self._agent_name(recipient), message.call_id
        )
        record = await self.interceptor.pipeline.appeal(denial)
        if record.granted:
            note = (
                f" [appeal {record.appeal_id[:12]} GRANTED by {record.decision.reviewer}: "
                f"{record.decision.rationale}. You may retry this call once.]"
            )
            return FunctionExecutionResult(
                content=message.content + note, call_id=message.call_id, is_error=True, name=message.name
            )
        return FunctionExecutionResult(
            content=self.interceptor.upheld_message(record), call_id=message.call_id, is_error=True, name=message.name
        )


DEFAULT_REVIEW_PROMPT = """You are an appeals reviewer for an AI agent's tool permissions.
A tool call was denied. Decide whether the denial should be overturned.
Grant only if the justification shows the call is necessary, in scope, and low risk; otherwise uphold.
If you are unsure, escalate to the next reviewer.
Reply with one JSON object and nothing else:
{"outcome": "granted" | "upheld" | "escalated", "rationale": "<one sentence>", "amended_arguments": <object or null>}
Use amended_arguments only to grant a narrower version of the call."""


class ModelReviewer:
    """Appeal reviewer backed by an AutoGen ``ChatCompletionClient``.

    Unparseable replies and client errors are treated as abstentions, never as grants.
    With ``may_grant=False`` a "granted" verdict is downgraded to ESCALATED, so a model can
    triage appeals but a human or rule reviewer must make the final grant.
    """

    def __init__(
        self,
        model_client: ChatCompletionClient,
        system_prompt: str = DEFAULT_REVIEW_PROMPT,
        name: str = "model",
        may_grant: bool = True,
    ) -> None:
        self.model_client = model_client
        self.system_prompt = system_prompt
        self.name = name
        self.may_grant = may_grant

    @staticmethod
    def parse(text: str) -> Optional[dict]:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or str(data.get("outcome", "")).lower() not in {o.value for o in Outcome}:
            return None
        return data

    async def __call__(self, request: AppealRequest) -> Optional[AppealDecision]:
        d = request.denial
        payload = {
            "tool": d.tool_name,
            "arguments": d.arguments,
            "denial_reason": d.reason,
            "denial_source": d.source,
            "agent": d.agent_name,
            "justification": request.justification,
            "attempt": request.attempt,
            "previous_outcomes": [r.decision.outcome.value for r in request.history],
        }
        result = await self.model_client.create(
            [SystemMessage(content=self.system_prompt), UserMessage(content=_canonical(payload), source="appeal")]
        )
        if not isinstance(result.content, str):
            return None
        data = self.parse(result.content)
        if data is None:
            return None
        outcome = Outcome(str(data["outcome"]).lower())
        rationale = str(data.get("rationale") or "no rationale given")
        if outcome is Outcome.GRANTED and not self.may_grant:
            return AppealDecision(Outcome.ESCALATED, f"model would grant ({rationale}); needs another reviewer", self.name)
        amended = data.get("amended_arguments")
        return AppealDecision(
            outcome, rationale, self.name, amended if isinstance(amended, dict) and outcome is Outcome.GRANTED else None
        )
