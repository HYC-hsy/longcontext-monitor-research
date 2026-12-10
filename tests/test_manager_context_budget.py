"""Keep the historical trimming policy distinct from the complete wire payload."""
import copy
import json

from episode import construct_upstream
from manager_request_audit import wire_size
from pma_model_profile import READ_CONTEXT
from test_manager_temperature import profile
from test_predictive_tool_recovery import block_network  # noqa: F401


def test_wire_size_counts_tools_system_and_opaque_bytes_without_exposing_them():
    body = {'system': '原题', 'messages': [{'role': 'assistant', 'content': [
        {'type': 'thinking', 'thinking': 'synthetic-private', 'signature': 'opaque'}]}],
        'tools': [{'name': 'read', 'input_schema': {'type': 'object'}}], 'max_tokens': 8192}
    raw = json.dumps(body, ensure_ascii=False).encode()
    before = copy.deepcopy(body)
    actual = wire_size(body, len(raw))
    assert actual['encoded_body_bytes'] == len(raw)
    assert all(actual[key] > 0 for key in ('system_chars', 'messages_chars', 'tools_chars'))
    assert actual['body_chars'] > actual['messages_chars']
    assert actual['input_tokens'] is None
    assert 'synthetic-private' not in json.dumps(actual) and body == before


def test_protected_over_budget_is_not_a_model_context_failure(tmp_path):
    host = construct_upstream(tmp_path/'agent', research_candidate=READ_CONTEXT,
        memory_profile=profile(model_context_window=200000))
    manager = host._memory_agent
    task = 'x' * 110000
    manager.set_phase1_context(task=task, trajectory='')
    prompt = manager._build_phase1_prompt('', 1)
    manager._p1_prior(prompt, new_wake=True)
    row = manager._history_transforms[-1]
    assert row['protected_over_budget'] is True
    assert row['policy']['history_budget_chars'] == 90000
    assert row['policy']['budget_scope'] == 'history_only'
    assert host._memory_llm.context_window_tokens == 200000
    assert task in manager._task_anchor['content'][0]['text']


def test_unknown_provider_window_is_not_guessed(tmp_path):
    host = construct_upstream(tmp_path/'agent', research_candidate=READ_CONTEXT, memory_profile=profile())
    assert host._memory_llm.context_window_tokens is None
    assert host._memory_llm.output_limit_tokens == 8192
