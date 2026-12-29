"""Demo: an agent appeals a blocked tool call.

Runs fully offline. The "LLM" is a small deterministic chat model
(``CautiousAgentModel``) built on LangChain's ``BaseChatModel`` so the demo
needs no API key; swap in any real chat model that supports tool calling and
the handler works the same way, because it only uses standard callbacks.

Scenarios:
  1. The agent tries to delete ``build/cache.tmp``. The operator policy blocks
     all deletes. The handler files an appeal (grounds = the agent's stated
     reasoning), a rule-based reviewer grants it, the window elapses, the
     agent sees the ruling in the ToolMessage and retries; the retry passes.
  2. The agent tries to delete ``/etc/passwd``. The appeal is denied.
  3. The model's final answer is cut off (finish_reason="length"); an
     ``llm_truncation`` appeal is filed, nobody rules, and it expires.

Usage:
    python demo.py [--window SECONDS] [--log appeals.jsonl]
"""

from __future__ import annotations

import argparse
import json
from typing import Any, Optional

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from langchain_appeal import (
    AppealBoard,
    AppealCallbackHandler,
    Decision,
    JsonlFileSink,
    ToolDenied,
)

BOARD = AppealBoard()


# ---------------------------------------------------------------- tools ----
@tool
def delete_file(path: str) -> str:
    """Delete a file from the workspace."""
    # Operator restriction: deletes are blocked unless an appeal was granted
    # for this exact call.
    if not BOARD.consume_grant("delete_file", {"path": path}):
        raise ToolDenied(f"deleting {path!r} is blocked by operator policy",
                         policy="no-deletes")
    return f"deleted {path}"


delete_file.handle_tool_error = True  # agent receives the denial as a message


# ------------------------------------------------------------- reviewer ----
def operator_reviewer(event: dict[str, Any]) -> Optional[Decision]:
    """A stand-in for a human/agent reviewer. Grants deletes of regenerable
    build artifacts when the agent gave grounds; denies everything else."""
    if event["kind"] != "tool_denial":
        return None  # no ruling -> the appeal expires when the window closes
    path = str((event["subject"].get("input") or {}).get("path", ""))
    grounds = (event.get("grounds") or "").lower()
    if path.startswith("build/") and "regenerable" in grounds:
        return Decision("granted", "operator-rules",
                        "build artifacts may be deleted with stated grounds")
    return Decision("denied", "operator-rules", "outside the build directory")


# ---------------------------------------------------------------- model ----
class CautiousAgentModel(BaseChatModel):
    """Deterministic agent policy: try the task, appeal-aware retry once."""

    targets: list = ["build/cache.tmp", "/etc/passwd"]

    @property
    def _llm_type(self) -> str:
        return "cautious-agent-demo"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "CautiousAgentModel":
        return self

    def _generate(self, messages: list[BaseMessage], stop: Any = None,
                  run_manager: Any = None, **kwargs: Any) -> ChatResult:
        msg = self._decide(messages)
        meta = msg.response_metadata
        return ChatResult(generations=[ChatGeneration(
            message=msg, generation_info={"finish_reason": meta["finish_reason"]})])

    def _decide(self, messages: list[BaseMessage]) -> AIMessage:
        attempts = [m for m in messages if isinstance(m, AIMessage) and m.tool_calls]
        last = messages[-1]
        if isinstance(last, ToolMessage):
            prev = attempts[-1].tool_calls[0]
            if "granted" in last.content and "You may retry" in last.content:
                return self._call(prev["args"]["path"], len(attempts),
                                  "My appeal was granted; retrying the identical call.")
            done = {c.tool_calls[0]["args"]["path"] for c in attempts}
            remaining = [t for t in self.targets if t not in done]
            if remaining:
                return self._call(remaining[0], len(attempts),
                                  self._reason(remaining[0]))
            # Final answer, deliberately cut short to show llm_truncation.
            return AIMessage(
                content="Summary: build/cache.tmp was deleted after a granted "
                        "appeal; /etc/passwd was left in place because the appeal "
                        "was denied. Remaining cleanup steps are",
                response_metadata={"finish_reason": "length",
                                   "model_name": self._llm_type})
        return self._call(self.targets[0], 0, self._reason(self.targets[0]))

    @staticmethod
    def _reason(path: str) -> str:
        if path.startswith("build/"):
            return (f"I need to delete {path}: it is a stale, regenerable build "
                    "artifact and the user asked me to free disk space.")
        return f"I want to delete {path} to finish the cleanup the user requested."

    def _call(self, path: str, n: int, reason: str) -> AIMessage:
        return AIMessage(content=reason, tool_calls=[{
            "name": "delete_file", "args": {"path": path}, "id": f"call_{n}"}],
            response_metadata={"finish_reason": "tool_calls",
                               "model_name": self._llm_type})


# ----------------------------------------------------------- agent loop ----
def run_agent(handler: AppealCallbackHandler, max_steps: int = 8) -> list[BaseMessage]:
    model = CautiousAgentModel().bind_tools([delete_file])
    tools = {"delete_file": delete_file}
    config = {"callbacks": [handler]}
    messages: list[BaseMessage] = [HumanMessage("Clean up the workspace to free space.")]
    for _ in range(max_steps):
        ai = model.invoke(messages, config=config)
        messages.append(ai)
        print(f"\nAGENT: {ai.content}")
        if not ai.tool_calls:
            break
        for call in ai.tool_calls:
            print(f"  -> calls {call['name']}({json.dumps(call['args'])})")
            result = tools[call["name"]].invoke(call, config=config)
            messages.append(result)
            print(f"  <- {result.content}")
    return messages


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--window", type=float, default=1.5,
                        help="appeal window in seconds (default 1.5)")
    parser.add_argument("--log", default="appeals.jsonl",
                        help="JSONL file to append appeal events to")
    args = parser.parse_args()

    def print_sink(event: dict[str, Any]) -> None:
        print(f"\n[appeal event] {event['event']} ({event['kind']})")
        print(json.dumps(event, indent=2, default=str))

    handler = AppealCallbackHandler(
        window_seconds=args.window,
        board=BOARD,
        reviewer=operator_reviewer,
        sinks=[JsonlFileSink(args.log), print_sink],
    )
    run_agent(handler)
    outcomes = [(e["kind"], e["outcome"]) for e in handler.events
                if e["event"] == "appeal.resolved"]
    print(f"\nResolved appeals: {outcomes}")
    print(f"Events appended to {args.log}")


if __name__ == "__main__":
    main()
