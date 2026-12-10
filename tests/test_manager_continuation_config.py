"""The selected conversation protocol must not change with model or temperature."""
import asyncio
import copy

import pytest

from episode import construct_upstream
from harbor.llms import lite_llm
from pma_model_profile import continuation_mode, READ_CONTEXT
from test_manager_temperature import profile
from test_receipt_only_transport import text
from test_predictive_tool_recovery import block_network  # noqa: F401


@pytest.mark.parametrize('mode', ['receipt_only', 'legacy_text'])
@pytest.mark.parametrize('temperature', [0, 1])
def test_mode_controls_real_manager_continuation(tmp_path, monkeypatch, mode, temperature):
    p = profile(temperature=temperature, continuation_mode=mode)
    host = construct_upstream(tmp_path/'agent', memory_profile=p, research_candidate=READ_CONTEXT)
    seen = []
    replies = iter([
        {'content': 'Read.', 'tool_calls': [{'id': 'read-1', 'type': 'function', 'function': {
            'name': 'memory_read', 'arguments': '{"bank_id":"knowledge"}'}}]},
        {'content': 'Finished.'}])

    async def completion(**kwargs):
        seen.append(copy.deepcopy(kwargs))
        return {'choices': [{'message': next(replies), 'finish_reason': 'stop'}]}

    monkeypatch.setattr(lite_llm.litellm, 'acompletion', completion)
    manager = host._memory_agent
    manager.set_phase1_context(task='Original task', trajectory='')
    asyncio.run(manager.process('', 1))
    assert host._manager_continuation_mode == mode
    assert all(req['messages'][0]['role'] == 'system' for req in seen)
    assert text(seen[0]['messages'][0]['content']) == text(seen[1]['messages'][0]['content'])
    assert seen[1]['messages'][-1]['role'] == ('tool' if mode == 'receipt_only' else 'user')
    assert any(m['role'] == 'tool' and m['tool_call_id'] == 'read-1' for m in seen[1]['messages'])


def test_responses_requires_explicit_protocol_instead_of_implicit_switch():
    p = {'model': 'gpt-6.1-sol'}
    with pytest.raises(ValueError, match='explicit continuation_mode'):
        continuation_mode(p, READ_CONTEXT)
    assert continuation_mode(dict(p, continuation_mode='legacy_text'), READ_CONTEXT) == 'legacy_text'


@pytest.mark.parametrize('bad', [None, True, '', 'auto', [], {}])
def test_invalid_mode_rejected(bad):
    with pytest.raises(ValueError, match='continuation_mode'):
        continuation_mode(profile(continuation_mode=bad), READ_CONTEXT)


def test_historical_and_unprofiled_constructors_keep_legacy_protocol():
    assert continuation_mode(None, READ_CONTEXT) == 'legacy_text'
    assert continuation_mode(profile(), 'U') == 'legacy_text'
