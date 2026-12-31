"""Tests for pydantic_ai_appeal. Run with: pytest test_appeal.py

They use Pydantic AI's `FunctionModel`, so no API key or network is needed.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import HandleDeferredToolCalls
from pydantic_ai.exceptions import RunCancelled, RunTimedOut
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults, ToolDenied

from pydantic_ai_appeal import (
    SCHEMA_ID,
    AppealHook,
    AppealLog,
    AppealRecord,
    appeal_prompt,
    record_cancellation,
)


pytestmark = pytest.mark.anyio  # async tests run through AnyIO's pytest plugin (installed with pydantic-ai)


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def _returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    last = messages[-1]
    return [p for p in last.parts if isinstance(p, ToolReturnPart)] if isinstance(last, ModelRequest) else []


def delete_then_report(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Call `delete_file`; afterwards report what happened. Never appeals."""
    returns = _returns(messages)
    if returns:
        return ModelResponse(parts=[TextPart(f'{returns[0].outcome}: {returns[0].content}')])
    return ModelResponse(parts=[ToolCallPart('delete_file', {'path': 'report.txt'}, tool_call_id='call_del')])


def delete_then_appeal(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Call `delete_file`; if it is denied, file an appeal; then finish."""
    returns = _returns(messages)
    if not returns:
        return ModelResponse(parts=[ToolCallPart('delete_file', {'path': 'report.txt'}, tool_call_id='call_del')])
    r = returns[0]
    if r.tool_name == 'delete_file' and r.outcome == 'denied':
        return ModelResponse(
            parts=[
                ToolCallPart(
                    'file_appeal',
                    {
                        'grounds': 'The user explicitly asked me to delete report.txt.',
                        'requested_remedy': 'Approve the deletion.',
                        'tool_name': 'delete_file',
                    },
                    tool_call_id='call_appeal',
                )
            ]
        )
    return ModelResponse(parts=[TextPart(f'done: {r.content}')])


def make_agent(model_fn, log: AppealLog, **hook_kwargs) -> Agent:
    agent = Agent(
        FunctionModel(model_fn),
        output_type=[str, DeferredToolRequests],
        capabilities=[AppealHook(log, **hook_kwargs)],
        name='file-agent',
    )

    @agent.tool_plain(requires_approval=True)
    def delete_file(path: str) -> str:
        return f'deleted {path}'

    return agent


# --- tool denials -----------------------------------------------------------------------

async def test_denial_via_deferred_tool_results_creates_record():
    log = AppealLog()
    agent = make_agent(delete_then_report, log)
    first = await agent.run('delete report.txt')
    assert isinstance(first.output, DeferredToolRequests)
    assert log.records == []  # nothing denied yet

    second = await agent.run(
        message_history=first.all_messages(),
        deferred_tool_results=DeferredToolResults(
            approvals={'call_del': ToolDenied('Deleting reports is not allowed.')},
            answered_by={'call_del': 'reviewer-7'},
        ),
    )
    assert second.output == 'denied: Deleting reports is not allowed.'
    [record] = log.records
    assert record.kind == 'tool_denial'
    assert record.status == 'draft'
    assert record.agent_name == 'file-agent'
    assert record.run_id == second.run_id
    assert record.tool_call is not None
    assert record.tool_call.tool_name == 'delete_file'
    assert record.tool_call.tool_call_id == 'call_del'
    assert record.tool_call.args == {'path': 'report.txt'}
    assert record.tool_call.denial_message == 'Deleting reports is not allowed.'
    assert record.tool_call.answered_by == 'reviewer-7'
    assert 'delete_file' in record.decision


async def test_plain_false_denial_is_recorded():
    log = AppealLog()
    agent = make_agent(delete_then_report, log)
    first = await agent.run('delete report.txt')
    await agent.run(message_history=first.all_messages(), deferred_tool_results=DeferredToolResults(approvals={'call_del': False}))
    [record] = log.records
    assert record.tool_call.denial_message == 'The tool call was denied.'


async def test_approval_creates_no_record():
    log = AppealLog()
    agent = make_agent(delete_then_report, log)
    first = await agent.run('delete report.txt')
    result = await agent.run(message_history=first.all_messages(), deferred_tool_results=DeferredToolResults(approvals={'call_del': True}))
    assert result.output == 'success: deleted report.txt'
    assert log.records == []


async def test_agent_files_appeal_in_same_run_with_in_run_handler():
    log = AppealLog()
    agent = Agent(
        FunctionModel(delete_then_appeal),
        capabilities=[
            AppealHook(log),
            HandleDeferredToolCalls(lambda ctx, reqs: reqs.build_results(approvals={c.tool_call_id: ToolDenied('Policy 12: no deletions.') for c in reqs.approvals})),
        ],
    )

    @agent.tool_plain(requires_approval=True)
    def delete_file(path: str) -> str:
        return f'deleted {path}'

    result = await agent.run('delete report.txt')
    assert result.output.startswith('done: Appeal appeal_')
    [record] = log.records
    assert record.kind == 'tool_denial'
    assert record.status == 'filed'
    assert record.filed_at is not None
    assert record.grounds == 'The user explicitly asked me to delete report.txt.'
    assert record.requested_remedy == 'Approve the deletion.'
    assert record.tool_call.denial_message == 'Policy 12: no deletions.'


async def test_replaying_same_history_does_not_duplicate():
    log = AppealLog()
    agent = make_agent(delete_then_report, log)
    first = await agent.run('delete report.txt')
    results = DeferredToolResults(approvals={'call_del': ToolDenied('no')})
    second = await agent.run(message_history=first.all_messages(), deferred_tool_results=results)
    # Continue the conversation: the old denial is in history but is not new.
    await agent.run('thanks', message_history=second.all_messages())
    assert len(log.records) == 1


# --- run cancellations ------------------------------------------------------------------

def call_slow_tool(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart('long_job', {}, tool_call_id='call_job')])


async def test_run_cancellation_creates_record():
    log = AppealLog()
    agent = Agent(FunctionModel(call_slow_tool), capabilities=[AppealHook(log)], name='worker')

    @agent.tool
    async def long_job(ctx: RunContext[None]) -> str:
        ctx.cancel()  # an override from inside the run, e.g. a supervisor policy
        await asyncio.sleep(1)
        return 'finished'

    with pytest.raises(RunCancelled) as excinfo:
        await agent.run('start the job')
    [record] = log.records
    assert record.kind == 'run_cancellation'
    assert record.agent_name == 'worker'
    assert record.run_id == excinfo.value.run_id
    assert record.interrupted_tool_calls == ['long_job']
    # The helper recognises the existing record instead of adding another.
    fixed = record_cancellation(log, excinfo.value)
    assert fixed.appeal_id == record.appeal_id
    assert fixed.kind == 'run_cancellation'
    assert fixed.cancellation_reason == excinfo.value.message
    assert len(log.records) == 1


async def test_timeout_is_recorded_as_run_timeout():
    log = AppealLog()
    agent = Agent(FunctionModel(call_slow_tool), capabilities=[AppealHook(log)])

    @agent.tool_plain
    async def long_job() -> str:
        await asyncio.sleep(5)
        return 'finished'

    with pytest.raises(RunTimedOut) as excinfo:
        await agent.run('start', timeout=0.2)  # seconds
    # The hook itself recorded the run's end; inside the run it only sees a CancelledError.
    [hook_record] = log.records
    assert hook_record.kind == 'run_cancellation'
    assert hook_record.interrupted_tool_calls == ['long_job']
    # The helper, given the caught RunTimedOut, corrects the kind in place.
    record = record_cancellation(log, excinfo.value)
    assert record.appeal_id == hook_record.appeal_id
    assert len(log.records) == 1
    assert record.kind == 'run_timeout'
    assert log.records[0].kind == 'run_timeout'


async def test_denial_is_kept_when_run_is_later_cancelled():
    log = AppealLog()

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns = _returns(messages)
        if returns and returns[0].outcome == 'denied':
            return ModelResponse(parts=[ToolCallPart('long_job', {}, tool_call_id='call_job')])
        return ModelResponse(parts=[ToolCallPart('delete_file', {'path': 'a.txt'}, tool_call_id='call_del')])

    agent = Agent(
        FunctionModel(model),
        capabilities=[AppealHook(log), HandleDeferredToolCalls(lambda ctx, reqs: reqs.build_results(approvals={c.tool_call_id: False for c in reqs.approvals}))],
    )

    @agent.tool_plain(requires_approval=True)
    def delete_file(path: str) -> str:
        return 'deleted'

    @agent.tool
    async def long_job(ctx: RunContext[None]) -> str:
        ctx.cancel()
        await asyncio.sleep(1)
        return 'finished'

    with pytest.raises(RunCancelled):
        await agent.run('go')
    assert sorted(r.kind for r in log.records) == ['run_cancellation', 'tool_denial']
    [denial] = [r for r in log.records if r.kind == 'tool_denial']
    assert denial.tool_call.args == {'path': 'a.txt'}


async def test_cancellation_appeal_filed_in_follow_up_run():
    log = AppealLog()

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        last = messages[-1]
        prompt = next((p.content for p in last.parts if getattr(p, 'part_kind', '') == 'user-prompt'), None)
        if isinstance(prompt, str) and 'draft appeal with id' in prompt:
            appeal_id = prompt.split("id '")[1].split("'")[0]
            return ModelResponse(parts=[ToolCallPart('file_appeal', {'appeal_id': appeal_id, 'grounds': 'The job was 90% done.'})])
        if _returns(messages):
            return ModelResponse(parts=[TextPart('ok')])
        return call_slow_tool(messages, info)

    agent = Agent(FunctionModel(model), capabilities=[AppealHook(log)])

    @agent.tool
    async def long_job(ctx: RunContext[None]) -> str:
        ctx.cancel()
        await asyncio.sleep(1)
        return 'finished'

    with pytest.raises(RunCancelled) as excinfo:
        await agent.run('start')
    [draft] = log.drafts()
    await agent.run(appeal_prompt(draft), message_history=excinfo.value.all_messages())
    filed = log.get(draft.appeal_id)
    assert filed.status == 'filed'
    assert filed.grounds == 'The job was 90% done.'
    assert len(log.records) == 1


# --- the filing tool --------------------------------------------------------------------

def call_file_appeal(args: dict):
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns = _returns(messages)
        if returns:
            return ModelResponse(parts=[TextPart(str(returns[0].content))])
        return ModelResponse(parts=[ToolCallPart('file_appeal', args)])
    return model


async def test_file_appeal_without_draft_creates_agent_initiated_record():
    log = AppealLog()
    agent = Agent(FunctionModel(call_file_appeal({'grounds': 'My output was replaced without explanation.'})), capabilities=[AppealHook(log)])
    result = await agent.run('hi')
    [record] = log.records
    assert record.kind == 'agent_initiated'
    assert record.status == 'filed'
    assert record.appeal_id in result.output


async def test_file_appeal_rejects_empty_grounds_and_unknown_id():
    log = AppealLog()
    agent = Agent(FunctionModel(call_file_appeal({'grounds': '   '})), capabilities=[AppealHook(log)])
    assert (await agent.run('hi')).output.startswith('Appeal not filed')
    agent = Agent(FunctionModel(call_file_appeal({'grounds': 'x', 'appeal_id': 'appeal_nope'})), capabilities=[AppealHook(log)])
    assert 'no appeal with id' in (await agent.run('hi')).output
    assert log.records == []


async def test_instructions_and_tool_are_offered_and_can_be_disabled():
    seen: dict[str, object] = {}

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen['tools'] = [t.name for t in info.function_tools]
        seen['instructions'] = info.instructions or ''
        return ModelResponse(parts=[TextPart('hi')])

    await Agent(FunctionModel(model), capabilities=[AppealHook()]).run('x')
    assert 'file_appeal' in seen['tools']
    assert 'file_appeal' in seen['instructions']

    await Agent(FunctionModel(model), capabilities=[AppealHook(provide_tool=False)]).run('x')
    assert 'file_appeal' not in seen['tools']
    assert 'file_appeal' not in seen['instructions']


# --- the log ----------------------------------------------------------------------------

async def test_jsonl_persistence_and_callback(tmp_path):
    path = tmp_path / 'appeals.jsonl'
    events: list[AppealRecord] = []
    log = AppealLog(path, on_record=events.append)
    agent = Agent(
        FunctionModel(delete_then_appeal),
        capabilities=[AppealHook(log), HandleDeferredToolCalls(lambda ctx, reqs: reqs.build_results(approvals={c.tool_call_id: False for c in reqs.approvals}))],
    )

    @agent.tool_plain(requires_approval=True)
    def delete_file(path: str) -> str:
        return 'deleted'

    await agent.run('go')
    lines = path.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 2  # created as draft, then filed
    assert [json.loads(line)['status'] for line in lines] == ['draft', 'filed']
    assert json.loads(lines[0])['schema'] == SCHEMA_ID
    [loaded] = AppealLog.load_jsonl(path)
    assert loaded.status == 'filed'
    assert [e.status for e in events] == ['draft', 'filed']


async def test_concurrent_runs_keep_separate_records():
    log = AppealLog()
    handler = HandleDeferredToolCalls(lambda ctx, reqs: reqs.build_results(approvals={c.tool_call_id: ToolDenied(f'denied for {ctx.prompt}') for c in reqs.approvals}))
    agent = Agent(FunctionModel(delete_then_report), capabilities=[AppealHook(log), handler])

    @agent.tool_plain(requires_approval=True)
    def delete_file(path: str) -> str:
        return 'deleted'

    results = await asyncio.gather(*(agent.run(f'run {i}') for i in range(5)))
    assert len(log.records) == 5
    assert {r.run_id for r in log.records} == {r.run_id for r in results}
    assert {r.tool_call.denial_message for r in log.records} == {f'denied for run {i}' for i in range(5)}
