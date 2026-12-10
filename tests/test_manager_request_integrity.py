"""Final outgoing payload checks reject corruption without rewriting requests."""
import asyncio
import copy
from contextvars import ContextVar
import json

import httpx
import pytest

from manager_request_audit import expected_request
from test_predictive_tool_recovery import block_network  # noqa: F401
from worker_main import install_http_wire_audit, PMAAuditIntegrityError


@pytest.mark.parametrize('mutation,field', [
    ('missing_system', 'system_present'), ('changed_system', 'system_sha256'),
    ('missing_receipt', 'tool_result_ids'), ('changed_receipt', 'visible_messages_sha256'),
    ('changed_call_id', 'tool_call_ids'), ('changed_arguments', 'visible_messages_sha256'),
    ('extra_prompt', 'visible_messages_sha256'), ('changed_tools', 'tool_definitions_sha256'),
])
def test_corruption_stops_before_http_and_logs_only_fingerprints(tmp_path, monkeypatch, mutation, field):
    secret = 'synthetic-sensitive-text'
    tools = [{'type': 'function', 'function': {'name': 'memory_read', 'description': 'Read.',
             'parameters': {'type': 'object'}}}]
    history = [{'role': 'user', 'content': secret}, {'role': 'assistant', 'content': '',
        'tool_calls': [{'id': 'r', 'type': 'function', 'function': {'name': 'memory_read',
                       'arguments': '{"bank_id":"knowledge"}'}}]},
        {'role': 'tool', 'tool_call_id': 'r', 'content': 'receipt'}]
    body = {'model': 'claude-opus-5-5', 'system': secret, 'messages': [
        {'role': 'user', 'content': [{'type': 'text', 'text': secret}]},
        {'role': 'assistant', 'content': [{'type': 'tool_use', 'id': 'r', 'name': 'memory_read',
                                         'input': {'bank_id': 'knowledge'}}]},
        {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'r', 'content': 'receipt'}]}],
        'tools': [{'name': 'memory_read', 'description': 'Read.', 'input_schema': {'type': 'object'}}]}
    if mutation == 'missing_system':
        del body['system']
    elif mutation == 'changed_system':
        body['system'] += ' altered'
    elif mutation == 'missing_receipt':
        body['messages'].pop()
    elif mutation == 'changed_receipt':
        body['messages'][-1]['content'][0]['content'] = 'wrong result'
    elif mutation == 'changed_call_id':
        body['messages'][1]['content'][0]['id'] = 'wrong'
    elif mutation == 'changed_arguments':
        body['messages'][1]['content'][0]['input'] = {'bank_id': 'wrong'}
    elif mutation == 'extra_prompt':
        body['messages'][-1]['content'].append({'type': 'text', 'text': 'Continue.'})
    else:
        body['tools'][0]['input_schema'] = {'type': 'string'}
    scope = {'value': 1, 'wake': 4, 'capture_context': ContextVar('integrity_test', default=None)}
    monkeypatch.setattr(httpx.AsyncClient, 'send', httpx.AsyncClient.send)
    install_http_wire_audit(tmp_path, scope)

    def must_not_send(request):
        pytest.fail('Corrupted payload reached the transport')

    async def exercise():
        token = scope['capture_context'].set({'owner_task': asyncio.current_task(),
            'call_sequence': 1, 'wake': 4,
            'expected_request': expected_request(secret, history, None, tools)})
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(must_not_send)) as client:
                with pytest.raises(PMAAuditIntegrityError):
                    await client.post('https://example.invalid/v1/messages', json=body)
        finally:
            scope['capture_context'].reset(token)
    before = copy.deepcopy(body)
    asyncio.run(exercise())
    assert body == before
    raw = (tmp_path/'memory_http_wire.jsonl').read_text()
    assert secret not in raw
    row = json.loads(raw)
    assert row['request_check_status'] == 'mismatch' and row['request_sent'] is False
    assert field in row['request_mismatch_fields']
    assert 'http_status' not in row
