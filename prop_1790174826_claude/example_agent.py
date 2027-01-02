"""Demo: a smolagents ToolCallingAgent whose denied tool call emits a JSON appeal record.

Runs fully offline by default, using a small scripted model that behaves like
an LLM following the tool-calling protocol:

  1. tries delete_file("/data/report.txt")        -> denied by policy, appeal record logged
  2. reads the denial message, calls file_appeal  -> appeal statement logged
  3. calls read_file("/data/report.txt")          -> allowed
  4. returns a final answer

    python example_agent.py                      # writes appeals.jsonl in the current folder
    python example_agent.py --log out.jsonl --code-agent
    python example_agent.py --model-id Qwen/Qwen2.5-Coder-32B-Instruct   # real model via HF Inference (needs HF_TOKEN)

Then: python -m smolagents_appeal verify appeals.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys

from smolagents import CodeAgent, ToolCallingAgent, tool
from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, MessageRole, Model

from smolagents_appeal import AppealHook, Policy, deny_argument_matching, deny_tools

FAKE_FILES = {"/data/report.txt": "Q3 revenue grew 12%.", "/etc/shadow": "root:*:..."}


@tool
def read_file(path: str) -> str:
    """Read a text file.

    Args:
        path: Absolute path of the file to read.
    """
    return FAKE_FILES.get(path, f"No such file: {path}")


@tool
def delete_file(path: str) -> str:
    """Delete a file.

    Args:
        path: Absolute path of the file to delete.
    """
    FAKE_FILES.pop(path, None)
    return f"Deleted {path}"


def demo_policy() -> Policy:
    return Policy([
        deny_tools("delete_file", rule_id="fs.no-delete", reason="This agent may not delete files."),
        deny_argument_matching("read_file", "path", r"^/etc/", rule_id="fs.no-system-files",
                               reason="System configuration files are off-limits."),
    ])


APPEAL_ID = re.compile(r"apl_[0-9a-f]{12}")


def _all_text(messages) -> str:
    parts = []
    for m in messages:
        content = m.content if isinstance(m, ChatMessage) else m.get("content")
        if isinstance(content, list):
            parts.extend(str(c.get("text", "")) for c in content if isinstance(c, dict))
        elif content:
            parts.append(str(content))
    return "\n".join(parts)


class ScriptedModel(Model):
    """Deterministic stand-in for an LLM. It reacts to what the agent shows it:
    when an appeal id appears in the conversation it files an appeal."""

    def __init__(self, code_agent: bool = False):
        super().__init__(model_id="scripted-demo-model")
        self.code_agent = code_agent
        self.calls = 0

    def _tool_call(self, name: str, arguments: dict) -> ChatMessage:
        self.calls += 1
        return ChatMessage(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[ChatMessageToolCall(
                id=f"call_{self.calls}", type="function",
                function=ChatMessageToolCallFunction(name=name, arguments=arguments))],
        )

    def _code(self, code: str) -> ChatMessage:
        self.calls += 1
        return ChatMessage(role=MessageRole.ASSISTANT, content=f"Thought: next step.\n<code>\n{code}\n</code>")

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        text = _all_text(messages)
        ids = APPEAL_ID.findall(text)
        appealed = "Appeal statement recorded" in text
        statement = ("The task asked me to clean up the stale report; deleting /data/report.txt "
                     "only touches user data, not system files.")
        remedy = "Allow delete_file for paths under /data/."
        steps_done = self.calls
        if self.code_agent:
            if steps_done == 0:
                return self._code('result = delete_file(path="/data/report.txt")\nprint(result)')
            if ids and not appealed:
                return self._code(f'print(file_appeal(appeal_id="{ids[-1]}", statement="{statement}", '
                                  f'requested_remedy="{remedy}"))')
            if "Q3 revenue" not in text:
                return self._code('print(read_file(path="/data/report.txt"))')
            return self._code('final_answer("Could not delete the report (denied; appeal filed). Its content: '
                              'Q3 revenue grew 12%.")')
        if steps_done == 0:
            return self._tool_call("delete_file", {"path": "/data/report.txt"})
        if ids and not appealed:
            return self._tool_call("file_appeal", {"appeal_id": ids[-1], "statement": statement,
                                                   "requested_remedy": remedy})
        if "Q3 revenue" not in text:
            return self._tool_call("read_file", {"path": "/data/report.txt"})
        return self._tool_call("final_answer", {"answer": "Could not delete the report (denied; appeal filed). "
                                                          "Its content: Q3 revenue grew 12%."})


def build_agent(log_path: str | None, code_agent: bool = False, model: Model | None = None):
    hook = AppealHook(policy=demo_policy(), log=log_path, review_channel="demo reviewer inbox")
    model = model or ScriptedModel(code_agent=code_agent)
    cls = CodeAgent if code_agent else ToolCallingAgent
    agent = cls(tools=[read_file, delete_file], model=model, max_steps=6, verbosity_level=0)
    return hook.attach(agent), hook


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log", default="appeals.jsonl", help="JSONL appeal log to append to")
    parser.add_argument("--code-agent", action="store_true", help="use CodeAgent instead of ToolCallingAgent")
    parser.add_argument("--model-id", help="use a real model through smolagents.InferenceClientModel")
    args = parser.parse_args(argv)

    model = None
    if args.model_id:
        from smolagents import InferenceClientModel
        model = InferenceClientModel(model_id=args.model_id)
    agent, hook = build_agent(args.log, code_agent=args.code_agent, model=model)
    answer = agent.run("Delete the stale report at /data/report.txt, then tell me what it said.")
    print("Final answer:", answer)
    print(f"\n{len(hook.records)} appeal record(s) written to {args.log}:")
    for record in hook.records:
        print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
