"""Real LiteLLM parameter mapping through HTTP; no provider or model calls."""
import asyncio
import copy
import json

import httpx
import pytest

from episode import construct_upstream
from pma_model_profile import READ_CONTEXT
from test_manager_temperature import profile
from test_predictive_tool_recovery import block_network  # noqa: F401
from worker_main import install_http_wire_audit, install_transport_audit, PMAAuditIntegrityError


@pytest.mark.parametrize('model,select', [('claude-opus-4-8', False), ('claude-opus-5-5', False),
                                          *(('claude-opus-5-5', mode) for mode in ('quotes', 'mixed', 'brief'))])
def test_actual_sdk_keeps_native_parameters_on_initial_and_receipt_requests(tmp_path, monkeypatch, model, select):
    manager_profile = profile(temperature=1)
    manager_profile['model'] = model
    if select:
        manager_profile['observation'] = {'source_view': True, 'select_material': select}
    host = construct_upstream(tmp_path/'agent', research_candidate=READ_CONTEXT,
                              memory_profile=manager_profile)
    audit = tmp_path/'audit'
    audit.mkdir()
    scope = install_transport_audit(host, audit)
    sent = []

    async def transport(client, request, **kwargs):
        assert request.url.host == 'example.invalid'
        assert request.url.path.endswith('/messages')
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(200, request=request, json={
            'id': 'synthetic-message', 'type': 'message', 'role': 'assistant', 'model': model,
            'content': [{'type': 'text', 'text': 'Synthetic reply.'}],
            'stop_reason': 'end_turn', 'stop_sequence': None,
            'usage': {'input_tokens': 20, 'output_tokens': 5}})

    monkeypatch.setattr(httpx.AsyncClient, 'send', transport)
    install_http_wire_audit(audit, scope)
    history = [{'role': 'user', 'content': 'Original material'},
               {'role': 'assistant', 'content': None, 'tool_calls': [{
                   'id': 'read-1', 'type': 'function', 'function': {
                       'name': 'memory_read', 'arguments': '{"bank_id":"knowledge"}'}}]},
               {'role': 'tool', 'tool_call_id': 'read-1', 'content': '{"success":true}'}]
    tools = [{'type': 'function', 'function': {'name': 'memory_read', 'description': 'Read.',
             'parameters': {'type': 'object', 'properties': {'bank_id': {'type': 'string'}}}}}]
    before = copy.deepcopy(history)
    if select:
        tools = host._memory_agent.get_tools_schema()

    async def exercise():
        for prompt, messages in [('Original material', []), (None, history)]:
            response = await host._memory_llm.call(prompt=prompt, system='Full system 中文',
                                                  tools=tools, message_history=messages)
            assert response.content == 'Synthetic reply.'
    asyncio.run(exercise())
    assert history == before and len(sent) == 2
    for body in sent:
        assert body['model'] == model
        assert body['thinking'] == {'type': 'adaptive'}
        assert body['output_config'] == {'effort': 'high'}
        assert body['temperature'] == 1 and body['max_tokens'] == 8192
        assert 'reasoning_effort' not in body and 'extra_body' not in body
        assert 'tool_choice' not in body
        if select:
            sent_tools = {tool['name']: tool['input_schema'] for tool in body['tools']}
            for name in ('memory_add', 'send_reminder'):
                assert list(sent_tools[name]['properties']) == sent_tools[name]['required'] == ['content']
    assert sent[-1]['messages'][-1]['content'][-1]['tool_use_id'] == 'read-1'
    rows = [json.loads(line) for line in (audit/'memory_http_wire.jsonl').read_text().splitlines()]
    assert len(rows) == 2
    assert all(row['request_check_status'] == 'matched' for row in rows)
    assert all(row['expected_request']['generation_parameters'] ==
               row['actual_request']['generation_parameters'] for row in rows)


@pytest.mark.parametrize('field', ['model', 'temperature', 'max_tokens', 'thinking', 'output_config'])
def test_lost_generation_parameter_rejected_before_send(tmp_path, monkeypatch, field):
    from contextvars import ContextVar
    from manager_request_audit import expected_request

    parameters = {'model': 'claude-opus-5-5', 'temperature': 1, 'max_tokens': 8192,
                  'thinking': {'type': 'adaptive'}, 'output_config': {'effort': 'high'}}
    body = {**parameters, 'system': 'Full system',
            'messages': [{'role': 'user', 'content': 'Material'}]}
    del body[field]
    scope = {'value': 1, 'capture_context': ContextVar('generation_test', default=None)}

    async def must_not_send(*args, **kwargs):
        pytest.fail('Missing configured parameter reached HTTP')

    monkeypatch.setattr(httpx.AsyncClient, 'send', must_not_send)
    install_http_wire_audit(tmp_path, scope)

    async def exercise():
        token = scope['capture_context'].set({'owner_task': asyncio.current_task(),
            'call_sequence': 1, 'wake': 4, 'expected_request': expected_request(
                'Full system', [], 'Material', None, parameters)})
        try:
            async with httpx.AsyncClient() as client:
                with pytest.raises(PMAAuditIntegrityError):
                    await client.post('https://example.invalid/v1/messages', json=body)
        finally:
            scope['capture_context'].reset(token)
    asyncio.run(exercise())
    row = json.loads((tmp_path/'memory_http_wire.jsonl').read_text())
    assert row['request_sent'] is False
    assert row['request_mismatch_fields'] == ['generation_parameters']
