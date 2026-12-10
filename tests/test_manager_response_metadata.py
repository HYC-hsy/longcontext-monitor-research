"""Audit real Harbor metadata without converting unknown billing into zero."""
import asyncio
import json

import litellm
import pytest

from episode import construct_upstream
from harbor.llms import lite_llm
from harbor.llms.base import LLMResponse
from pma_model_profile import READ_CONTEXT
from test_manager_temperature import profile
from test_predictive_tool_recovery import block_network  # noqa: F401
from worker_main import install_transport_audit


@pytest.mark.parametrize('has_usage', [False, True])
def test_provider_response_metadata_survives_real_adapter_and_audit(tmp_path, monkeypatch, has_usage):
    host = construct_upstream(tmp_path/'host', research_candidate=READ_CONTEXT,
                              memory_profile=profile())
    log = tmp_path/'log'
    log.mkdir()
    install_transport_audit(host, log)
    body = {'id': 'synthetic-response-id', 'model': 'synthetic-returned-model',
            'choices': [{'message': {'content': 'Finished.', 'role': 'assistant'}, 'finish_reason': 'stop'}]}
    if has_usage:
        body['usage'] = {'prompt_tokens': 123, 'completion_tokens': 7, 'total_tokens': 130,
                         'prompt_tokens_details': {'cached_tokens': 30}}
        returned = litellm.ModelResponse(**body)
        returned._hidden_params['response_cost'] = .01
    else:
        returned = body  # real adapter must preserve absence, not invent zero counts
    async def completion(**kwargs):
        return returned
    monkeypatch.setattr(lite_llm.litellm, 'acompletion', completion)
    result = asyncio.run(host._memory_llm.call(prompt='Synthetic input', system='Synthetic system'))
    row = json.loads((log/'memory_response.jsonl').read_text())
    assert result.content == 'Finished.'
    assert row['response_id'] == 'synthetic-response-id'
    assert row['actual_model'] == 'synthetic-returned-model'
    assert row['billed_cost_usd'] is None
    if has_usage:
        assert row['usage'] == {'prompt_tokens': 123, 'completion_tokens': 7, 'cache_tokens': 30}
        assert row['usage_source'] == 'harbor_usage'
        assert row['estimated_cost_usd'] == .01
    else:
        assert row['usage'] is row['usage_source'] is row['estimated_cost_usd'] is None


def test_existing_responses_usage_shape_is_preserved(tmp_path):
    host = construct_upstream(tmp_path/'host', research_candidate=READ_CONTEXT,
                              memory_profile=profile())
    usage = {'input_tokens': 42, 'output_tokens': 3, 'input_tokens_details': {'cached_tokens': 10}}
    reply = LLMResponse(content='Finished.', response_id='response-id', actual_model='returned-model')
    reply.provider_usage = usage
    async def completion(**kwargs):
        return reply
    host._memory_llm.call = completion
    log = tmp_path/'log'
    log.mkdir()
    install_transport_audit(host, log)
    assert asyncio.run(host._memory_llm.call(prompt='Synthetic input', system='Synthetic system')) is reply
    row = json.loads((log/'memory_response.jsonl').read_text())
    assert row['usage'] == usage and row['usage_source'] == 'provider_usage'
    assert row['billed_cost_usd'] is row['estimated_cost_usd'] is None
