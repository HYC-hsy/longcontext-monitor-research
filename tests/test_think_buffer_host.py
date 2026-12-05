"""Execute the actual host delivery methods with a scripted manager, offline."""
import asyncio
import logging
from datetime import datetime, timezone

import pytest

from memory_agent.memory.context_predictive_memory_agent import PMAPhaseError
from test_predictive_memory_read_integration import STAGE, load_definition
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import done, read
from test_reminder_tool_loop import remind
from test_think_buffer import make, think


def host_for(manager):
    Host = load_definition(
        STAGE / 'vendor/pma_89e5c0d/src/memory_agent/memory_enabled_agent.py',
        'MemoryEnabledTerminus2', {'Terminus2': object,
            'logger': logging.getLogger(__name__), 'datetime': datetime, 'timezone': timezone})
    host = object.__new__(Host)
    host._memory_agent = manager
    manager.set_phase1_context(task='Original task', trajectory='')
    host._get_memory_agent_context = lambda: 'Observed material'
    for key in ('_memory_trigger_count', '_memory_step_in_episode',
                '_memory_operation_count', '_injection_count', '_noop_count'):
        setattr(host, key, 0)
    host._pending_injection = host._snapshot_dir = host._environment = None
    host._injection_used = False
    host.recorded = []
    host._record_memory_step = lambda **kwargs: host.recorded.append(kwargs)
    return host


def test_successful_wake_delivers_only_reminder_once_after_final_response():
    manager = make(read(), think('scratchpad only'), remind('present this'), done())
    host = host_for(manager)
    original = manager.llm.call

    async def observed(**kwargs):
        assert host._pending_injection is None
        return await original(**kwargs)

    manager.llm.call = observed
    asyncio.run(host._trigger_memory_agent(1))
    assert host._injection_count == 1 and len(manager.llm.calls) == 4
    assert host._pending_injection == 'present this'
    delivered = host._get_memory_system_prompt()
    assert 'present this' in delivered and 'scratchpad only' not in delivered
    assert host._get_memory_system_prompt() is None
    assert host.recorded[0]['result'].termination == 'wake_no_tool'


@pytest.mark.parametrize('cancel', [False, True])
def test_failed_wake_never_installs_a_queued_reminder(cancel):
    tail = asyncio.CancelledError() if cancel else read('keep-going')
    manager = make(read(), think(), remind('must not deliver'), tail, max_wake_rounds=4)
    host = host_for(manager)
    with pytest.raises(asyncio.CancelledError if cancel else PMAPhaseError) as caught:
        asyncio.run(host._trigger_memory_agent(1))
    if not cancel:
        assert caught.value.error_type == 'PMAWakeBudgetExhausted'
    assert host._pending_injection is None
    assert host._injection_count == host._noop_count == 0
    assert host.recorded == []
    assert manager._recorded_reminders == ['must not deliver']
