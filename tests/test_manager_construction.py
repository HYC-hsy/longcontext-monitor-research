"""Current production construction does not create components to discard them."""
import inspect

from episode import construct_upstream
from manager_llm import ClaudeManagerLLM
from memory_agent import memory_enabled_agent
from harbor.agents.terminus_2 import terminus_2
from pma_model_profile import READ_CONTEXT
from test_manager_temperature import profile
from test_predictive_tool_recovery import block_network  # noqa: F401
from responses_memory_llm import ResponsesMemoryLLM


def test_current_manager_constructed_directly_with_one_transport(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError('An unused default model/manager was constructed')

    monkeypatch.setattr(memory_enabled_agent, 'LiteLLM', unexpected)
    monkeypatch.setattr(terminus_2, 'LiteLLM', unexpected)
    monkeypatch.setattr(memory_enabled_agent.MemoryAgent, '__init__', unexpected)
    host = construct_upstream(tmp_path/'agent', research_candidate=READ_CONTEXT,
                              memory_profile=profile())
    assert isinstance(host._memory_llm, ClaudeManagerLLM)
    assert inspect.ismethod(host._memory_llm.call)
    assert 'call' not in vars(host._memory_llm)
    assert host._memory_agent.llm is host._memory_llm
    assert host._memory_agent.memory is host._memory
    assert host._llm.calls == 0


def test_responses_explicit_legacy_mode_uses_original_adapter(tmp_path):
    p = dict(provider='openai', api_mode='responses', model='gpt-6.1-sol',
        apibase='https://example.invalid', apikey='synthetic-only', store=False,
        reasoning_effort='high', max_tokens=8192, model_context_window=200000,
        read_timeout=300, max_retries=1, continuation_mode='legacy_text')
    host = construct_upstream(tmp_path/'agent', research_candidate=READ_CONTEXT, memory_profile=p)
    assert isinstance(host._memory_llm, ResponsesMemoryLLM)
    assert host._manager_continuation_mode == 'legacy_text'
    assert host._memory_agent.llm is host._memory_llm
