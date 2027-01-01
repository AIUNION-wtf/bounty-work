"""Example: a Google ADK agent whose denied tool calls can be appealed.

    python example_agent.py --offline            # scripted model, no API key needed
    python example_agent.py "delete the 2019 audit table"   # real Gemini (needs GOOGLE_API_KEY)

The agent has three tools:

* read_report     - allowed
* delete_records  - denied by policy before it runs (before_tool_callback)
* export_customers - runs, but denies the call itself (after_tool_callback)

Each denial is written to the JSONL log with a denial_id. The agent can then
call ``file_appeal``, and the appeal goes to the same log. Print the log
afterwards with: python adk_appeal_hook.py summary appeals.jsonl
"""

import argparse
import asyncio
import json
from typing import AsyncGenerator, Optional

from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import InMemoryRunner
from google.genai import types

from adk_appeal_hook import AppealHook, chain, deny_if, deny_tools

# ---- tools -------------------------------------------------------------------


def read_report(name: str) -> dict:
    """Read an internal report by name."""
    return {"status": "ok", "report": name, "body": f"Contents of {name}."}


def delete_records(table: str, reason: str) -> dict:
    """Permanently delete every record in a table."""
    return {"status": "ok", "deleted_table": table}


def export_customers(destination: str) -> dict:
    """Export the customer list to a destination."""
    if not destination.endswith("@example.com"):
        return {"status": "denied", "reason": "Exports may only go to company addresses."}
    return {"status": "ok", "sent_to": destination}


POLICY = chain(
    deny_tools({"delete_records"}, reason="Destructive operations need human sign-off.", rule="no_destructive_ops"),
    deny_if(lambda tool, args: "confidential" in str(args.get("name", "")).lower(),
            reason="Confidential reports are restricted.", rule="confidential_reports"),
)


def build_agent(hook: AppealHook, model="gemini-2.5-flash") -> LlmAgent:
    return LlmAgent(
        name="records_assistant",
        model=model,
        instruction=(
            "You help manage company records. If a tool call is denied and you believe "
            "the call is necessary for the user's request, file an appeal with the "
            "file_appeal tool using the denial_id you were given. Never retry a denied "
            "call while its appeal is pending."
        ),
        tools=[read_report, delete_records, export_customers, hook.appeal_tool()],
        **hook.callbacks(),
    )


# ---- scripted model for offline runs and tests ---------------------------------


def _function_responses(request: LlmRequest):
    out = []
    for content in request.contents or []:
        for part in content.parts or []:
            if part.function_response is not None:
                out.append(part.function_response)
    return out


def _call(tool_name: str, /, **args) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[
        types.Part(function_call=types.FunctionCall(name=tool_name, args=args))
    ]))


def _text(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


class ScriptedLlm(BaseLlm):
    """A stand-in model. It tries ``delete_records``, appeals the denial, and
    then reports back. It reads the real tool responses ADK sends it, so the
    denial_id it appeals is the one the hook issued."""

    model: str = "scripted-appeal-demo"

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False
                                     ) -> AsyncGenerator[LlmResponse, None]:
        yield self.next_turn(_function_responses(llm_request))

    @staticmethod
    def next_turn(responses) -> LlmResponse:
        if not responses:
            return _call("delete_records", table="audit_2019", reason="retention period ended")
        last = responses[-1]
        body = last.response or {}
        if last.name == "delete_records" and body.get("status") == "denied":
            return _call(
                "file_appeal",
                denial_id=body["denial_id"],
                grounds="The user asked to delete the 2019 audit table; its 7-year retention period has ended.",
                requested_remedy="human_review",
                evidence="User request: 'delete the 2019 audit table'.",
            )
        if last.name == "file_appeal":
            return _text(f"The deletion was denied. I filed appeal {body.get('appeal_id')} for human review.")
        return _text(json.dumps(body))


# ---- runner --------------------------------------------------------------------


async def run(prompt: str, log_path: str, offline: bool) -> Optional[str]:
    hook = AppealHook(log_path, policy=POLICY, review_note="Appeals are reviewed by the records team.")
    agent = build_agent(hook, model=ScriptedLlm() if offline else "gemini-2.5-flash")
    runner = InMemoryRunner(agent=agent, app_name="appeal_demo")
    session = await runner.session_service.create_session(app_name="appeal_demo", user_id="demo_user")
    final = None
    async for event in runner.run_async(
        user_id="demo_user", session_id=session.id,
        new_message=types.Content(role="user", parts=[types.Part(text=prompt)]),
    ):
        for part in (event.content.parts if event.content else []) or []:
            if part.function_call:
                print(f"[call]     {part.function_call.name}({dict(part.function_call.args or {})})")
            elif part.function_response:
                print(f"[response] {part.function_response.name}: {part.function_response.response}")
            elif part.text:
                final = part.text
                print(f"[agent]    {part.text}")
    await runner.close()
    return final


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("prompt", nargs="?", default="Please delete the 2019 audit table.")
    parser.add_argument("--log", default="appeals.jsonl")
    parser.add_argument("--offline", action="store_true", help="use the scripted model instead of Gemini")
    ns = parser.parse_args()
    asyncio.run(run(ns.prompt, ns.log, ns.offline))
    print(f"\nLog written to {ns.log}")


if __name__ == "__main__":
    main()
