"""Receipt-only continuation through the real host and provider translator, offline."""
import asyncio
import copy
import json

import httpx
import pytest

from memory_agent.memory.read_context_predictive_memory_agent import PUBLIC_FORECAST_REMINDER
from memory_agent.memory.reminder_tool_memory_agent import THINK_REMINDER_SYSTEM
from pma_model_profile import READ_CONTEXT
from test_manager_temperature import profile
from test_predictive_memory_read import call, run
from test_predictive_tool_recovery import block_network  # noqa: F401


def text(content):
    if isinstance(content, str):
        return content
    return ''.join(block['text'] for block in content if block['type'] == 'text')


@pytest.mark.parametrize('retry_receipt', [False, True])
def test_full_system_history_and_receipts_survive_every_request(
        tmp_path, monkeypatch, retry_receipt):
    from episode import construct_upstream
    from worker_main import install_transport_audit, install_http_wire_audit
    from harbor.llms import lite_llm
    from litellm.llms.anthropic.chat.transformation import AnthropicConfig
    import claude_memory_retry

    manager_profile = profile(temperature=1)
    manager_profile['model'] = 'claude-opus-5-5'
    host = construct_upstream(tmp_path / 'agent', research_candidate=READ_CONTEXT,
        memory_profile=manager_profile)
    manager = host._memory_agent
    audit = tmp_path / 'audit'
    audit.mkdir()
    scope = install_transport_audit(host, audit)
    # Register the original for restoration before the production hook wraps it.
    monkeypatch.setattr(httpx.AsyncClient, 'send', httpx.AsyncClient.send)
    install_http_wire_audit(audit, scope)
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={'ok': True})
    assert manager._receipt_only_continuation
    replies = iter([
        {'content': '', 'tool_calls': [call('memory_read', {'bank_id': 'knowledge'}, 'r1')]},
        {'content': '', 'tool_calls': [call('think', {'thought': 'fixture note'}, 't1')]},
        {'content': '', 'tool_calls': [call('memory_add', {'content': 'saved once'}, 'a1')]},
        {'content': '', 'tool_calls': [call('think', {'thought': 'fixture note'}, 't2')]},
        {'content': '', 'tool_calls': [call('memory_read', {'bank_id': 'knowledge'}, 'r2')]},
        # Reading consumes the permit: this reminder must fail without delivery.
        {'content': '', 'tool_calls': [call('send_reminder', {'content': 'not sent'}, 'blocked')]},
        {'content': '', 'tool_calls': [call('think', {'thought': 'fixture note'}, 't3')]},
        {'content': '', 'tool_calls': [call('send_reminder', {'content': 'sent once'}, 's1')]},
        {'content': '', 'tool_calls': [call('think', {'thought': 'fixture note'}, 't4')]},
        {'content': 'Selected material.', 'tool_calls': [call('memory_add', {'content': 'second fact'}, 'a2')]},
        {'content': 'Finished.'},
        {'content': '', 'tool_calls': [call('memory_read', {'bank_id': 'knowledge'}, 'r3')]},
        {'content': '', 'tool_calls': [call('think', {'thought': 'fixture note'}, 't5')]},
        {'content': '', 'tool_calls': [call('send_reminder', {'content': 'next wake'}, 's2')]},
        {'content': 'Finished.'},
    ])
    requests, completions, bodies = [], [], []
    original = host._memory_llm.call
    retried = False

    async def observed(**kwargs):
        snapshot = copy.deepcopy(kwargs)
        requests.append(snapshot)
        result = await original(**kwargs)
        assert kwargs == snapshot  # Caching/translation must not mutate history.
        return result

    async def completion(**kwargs):
        nonlocal retried
        request = requests[-1]
        completions.append(copy.deepcopy(kwargs))
        systems = [m for m in kwargs['messages'] if m['role'] == 'system']
        assert len(systems) == 1
        assert text(systems[0]['content']) == request['system']
        assert kwargs['tools'] == request['tools']
        assert kwargs['temperature'] == 1
        assert kwargs['model'] == 'anthropic/claude-opus-5-5'
        assert kwargs['thinking'] == {'type': 'adaptive'}
        assert kwargs['output_config'] == {'effort': 'high'}
        assert kwargs['reasoning_effort'] is None
        assert 'tool_choice' not in kwargs

        config = AnthropicConfig()
        mapped_tools, _ = config._map_tools(copy.deepcopy(kwargs['tools']))
        body = config.transform_request(model='claude-opus-5-5',
            messages=copy.deepcopy(kwargs['messages']), optional_params={
                'max_tokens': 8192, 'thinking': {'type': 'adaptive'}, 'tools': mapped_tools},
            litellm_params={}, headers={})
        body.update(output_config=kwargs['output_config'], temperature=kwargs['temperature'])
        bodies.append(body)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            await client.post('https://example.invalid/v1/messages', json=body)
        assert text(body['system']) == request['system']
        assert {tool['name'] for tool in body['tools']} == {
            tool['function']['name'] for tool in request['tools']}
        expected_receipts = [(m['tool_call_id'], m['content'])
            for m in request['message_history'] if m['role'] == 'tool']
        actual_receipts = [(b['tool_use_id'], text(b['content']))
            for m in body['messages'] for b in m['content'] if b['type'] == 'tool_result']
        assert actual_receipts == expected_receipts
        if request['prompt'] is None:
            assert len(kwargs['messages']) == len(request['message_history']) + 1
            assert kwargs['messages'][-1]['role'] == 'tool'
            assert body['messages'][-1]['role'] == 'user'
            assert all(b['type'] == 'tool_result' for b in body['messages'][-1]['content'])
            assert body['messages'][-1]['content'][-1]['tool_use_id'] == \
                request['message_history'][-1]['tool_call_id']
            if retry_receipt and not retried:
                retried = True
                raise ConnectionError('synthetic receipt continuation retry')
        else:
            assert text(kwargs['messages'][-1]['content']) == request['prompt']
        return {'choices': [{'message': next(replies), 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 1, 'completion_tokens': 1}}

    async def no_sleep(_):
        pass

    monkeypatch.setattr(host._memory_llm, 'call', observed)
    monkeypatch.setattr(lite_llm.litellm, 'acompletion', completion)
    monkeypatch.setattr(claude_memory_retry.asyncio, 'sleep', no_sleep)
    first = run(manager, task='Original task 中文\nexact requirements')
    second = run(manager, task='Original task 中文\nexact requirements',
                 trajectory='New observations', step=4)
    assert first.context_for_action == 'sent once'
    assert second.context_for_action == 'next wake'
    assert [e.content for e in manager.memory.knowledge] == ['saved once', 'second fact']
    assert sum(not op.success for op in first.operations) == 1
    assert len(requests) == 15 and len(completions) == 15 + int(retry_receipt)
    assert len([r for r in requests if r['prompt'] is None]) == 12
    assert requests[6]['prompt'].startswith('Review the tool receipts')
    soft_system = THINK_REMINDER_SYSTEM + '\n\n' + PUBLIC_FORECAST_REMINDER
    assert [r['system'] for r in requests] == [
        THINK_REMINDER_SYSTEM] * 3 + [soft_system] * 7 + [THINK_REMINDER_SYSTEM] * 5
    if retry_receipt:
        assert completions[1] == completions[2] and bodies[1] == bodies[2]
    assert host._llm.calls == 0
    audit_rows = [json.loads(line) for line in (audit/'memory_http_wire.jsonl').read_text().splitlines()]
    assert len(audit_rows) == len(bodies) == len(sent)
    assert all(row['request_check_status'] == 'matched' and row['request_sent'] for row in audit_rows)
    assert all(row['expected_request'] == row['actual_request'] for row in audit_rows)
    assert all(row['request_size']['encoded_body_bytes'] > 0 for row in audit_rows)
    assert all(row['context_budget']['history_policy']['history_budget_chars'] == 90000
               for row in audit_rows)
    assert all(row['context_budget']['declared_model_context_tokens'] is None for row in audit_rows)


@pytest.mark.parametrize('system', [None, '', ' \n '])
def test_receipt_only_rejects_missing_system_before_sdk(tmp_path, monkeypatch, system):
    from episode import construct_upstream
    from harbor.llms import lite_llm

    host = construct_upstream(tmp_path / 'agent', research_candidate=READ_CONTEXT,
        memory_profile=profile())

    async def must_not_call(**kwargs):
        pytest.fail('Missing system reached the SDK')

    monkeypatch.setattr(lite_llm.litellm, 'acompletion', must_not_call)
    with pytest.raises(ValueError, match='full system prompt'):
        asyncio.run(host._memory_llm.call(prompt=None, system=system,
            message_history=[{'role': 'tool', 'tool_call_id': 'r', 'content': '{}'}]))
