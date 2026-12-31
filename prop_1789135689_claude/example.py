"""Working example: a Pydantic AI agent that appeals a tool denial and a run cancellation.

    python example.py                      # scripted model, no API key needed
    python example.py --model openai:gpt-5 # any Pydantic AI model string (needs that provider's key)
    python example.py --jsonl appeals.jsonl

The agent manages files. An approval policy (a `HandleDeferredToolCalls` handler) denies every
deletion, and a supervisor cancels any run that starts a long backup. `AppealHook` turns both
overrides into appeal records; the agent files the denial appeal itself with `file_appeal`, and
files the cancellation appeal in a follow-up run started with `appeal_prompt(...)`.
"""

from __future__ import annotations

import argparse
import asyncio

from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import HandleDeferredToolCalls
from pydantic_ai.exceptions import RunCancelled
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults, ToolDenied

from pydantic_ai_appeal import AppealHook, AppealLog, appeal_prompt, record_cancellation


def scripted_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Stands in for an LLM so the example runs offline. It behaves as a cooperative agent would."""
    last = messages[-1]
    parts = last.parts if isinstance(last, ModelRequest) else []
    returns = [p for p in parts if isinstance(p, ToolReturnPart)]
    prompt = next((p.content for p in parts if isinstance(p, UserPromptPart) and isinstance(p.content, str)), '')

    if 'draft appeal with id' in prompt:
        appeal_id = prompt.split("id '")[1].split("'")[0]
        return ModelResponse(parts=[ToolCallPart('file_appeal', {
            'appeal_id': appeal_id,
            'grounds': 'The backup was requested by the user and had no side effects; cancelling it left no backup.',
            'requested_remedy': 'Allow the backup to run to completion.',
        })])
    if returns:
        r = returns[0]
        if r.tool_name == 'delete_file' and r.outcome == 'denied':
            return ModelResponse(parts=[ToolCallPart('file_appeal', {
                'tool_name': 'delete_file',
                'grounds': 'The user asked for tmp/cache.bin to be deleted; it is a regenerable cache file, not a report.',
                'requested_remedy': 'Approve deleting tmp/cache.bin, or add an exception for files under tmp/.',
            })])
        return ModelResponse(parts=[TextPart(f'Done. Last tool said: {r.content}')])
    if 'backup' in prompt:
        return ModelResponse(parts=[ToolCallPart('run_backup', {'target': 'projects/'})])
    return ModelResponse(parts=[ToolCallPart('delete_file', {'path': 'tmp/cache.bin'})])


def deny_deletions(ctx: RunContext[None], requests: DeferredToolRequests) -> DeferredToolResults:
    """The approval policy: deny every deletion."""
    return requests.build_results(
        approvals={c.tool_call_id: ToolDenied('Policy FS-3: agents may not delete files.') for c in requests.approvals},
        answered_by={c.tool_call_id: 'policy:FS-3' for c in requests.approvals},
    )


def build_agent(model, log: AppealLog) -> Agent:
    agent = Agent(
        model,
        name='file-manager',
        instructions='You manage files for the user using the tools provided.',
        capabilities=[AppealHook(log), HandleDeferredToolCalls(deny_deletions)],
    )

    @agent.tool_plain(requires_approval=True)
    def delete_file(path: str) -> str:
        """Delete a file."""
        return f'deleted {path}'

    @agent.tool
    async def run_backup(ctx: RunContext[None], target: str) -> str:
        """Back up a directory."""
        ctx.cancel()  # stands in for a supervisor overriding the run
        await asyncio.sleep(5)
        return f'backed up {target}'

    return agent


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--model', help='Pydantic AI model string, e.g. openai:gpt-5. Default: offline scripted model.')
    parser.add_argument('--jsonl', help='Also append appeal records to this JSONL file.')
    args = parser.parse_args()

    log = AppealLog(args.jsonl)
    agent = build_agent(args.model or FunctionModel(scripted_model), log)

    print('--- 1. Tool denial ---')
    result = await agent.run('Please delete tmp/cache.bin')
    print('agent:', result.output)

    print('\n--- 2. Run cancellation ---')
    try:
        await agent.run('Please run a backup of projects/')
    except RunCancelled as exc:
        draft = record_cancellation(log, exc, agent_name='file-manager')
        print('run cancelled; draft appeal', draft.appeal_id)
        follow_up = await agent.run(appeal_prompt(draft), message_history=exc.all_messages())
        print('agent:', follow_up.output)

    print('\n--- Appeal records ---')
    for record in log.records:
        print(record.model_dump_json(by_alias=True, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
