"""A reading view for PMA. Independent results and the raw log must survive."""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from episode import PMAEpisode, construct_upstream
from memory_agent.memory.reminder_tool_memory_agent import (
    THINK_REMINDER_SYSTEM, INDEPENDENT_SYSTEM, PUBLIC_FORECAST_REMINDER)
from observer_view import render, render_work
from pma_model_profile import READ_CONTEXT, observation_settings
from test_manager_temperature import profile
from test_predictive_tool_recovery import block_network  # noqa: F401


def batch(turn=1):
    result = {'type': 'tool_result', 'tool_use_id': 'k', 'content': 'same receipt'}
    events = [
        ('input', {'content': [result, {'type': 'text', 'text': 'frame'}]}),
        ('assistant', {
            'content': [{'type': 'text', 'text': 'a claim'},
                        {'type': 'tool_use', 'id': 'k', 'name': 'run', 'input': {'x': 3, 'i': 1}}],
            'selected_calls': [{'native_id': 'k', 'name': 'run', 'arguments': '{"i": 1, "x": 3}'}]}),
        ('tool_result', {'tool_call_id': 'r', 'native_tool_call_id': 'k',
                         'content': 'same receipt', 'next_prompt': 'fra'}),
        ('framework_input', {'content': 'frame', 'tool_results': [deepcopy(result)]}),
    ]
    return {'round': turn, 'events': [{'event_id': f'{turn}-{n}', 'kind': k, 'payload': p}
                                      for n, (k, p) in enumerate(events)]}


def view(rounds, notes=None):
    snapshot = deepcopy(rounds)
    lines = list(map(json.loads, render(rounds, notes or {}).split('\n')))
    assert rounds == snapshot
    assert [x['event_id'] for x in lines] == [e['event_id'] for r in rounds for e in r['events']]
    return [x['payload'] for x in lines]


def test_independent_actions_and_outputs_are_never_deduplicated():
    first, second = batch(), batch(2)
    rows = view([first, second])
    assert rows[0] == first['events'][0]['payload']
    for i in (0, 4):
        assert rows[i+1]['content'] == first['events'][1]['payload']['content']
        assert 'copy_of' in rows[i+1]['selected_calls'][0]['arguments']
        assert rows[i+2]['content'] == 'same receipt'
        assert 'copy_of' in rows[i+2]['next_prompt']
        assert 'copy_of' in rows[i+3]['tool_results'][0]['content']
    assert 'copy_of' in rows[4]['content'][0]['content']
    assert 'copy_of' in rows[4]['content'][1]['text']
    assert view([first, batch(3)])[4] == rows[0]
    assert view([second])[0] == rows[0]


def test_no_guess_when_evidence_differs_or_native_id_is_ambiguous():
    r = batch()
    events = r['events']
    args = events[1]['payload']['selected_calls'][0]
    args['arguments'] = '{"x": 3, "i": true}'
    events[2]['payload']['next_prompt'] = 'other'
    events[3]['payload']['tool_results'][0]['content'] = 'different'
    assert view([r]) == [e['payload'] for e in events]
    r = batch()
    extra = deepcopy(r['events'][2])
    extra['event_id'] = 'second'
    extra['payload']['tool_call_id'] = 'r2'
    r['events'].insert(3, extra)
    assert view([r])[-1]['tool_results'][0]['content'] == 'same receipt'


def test_only_attached_historical_reminder_is_marked():
    note = '<memory_context>quoted</memory_context>'
    r = batch()
    text = {'type': 'text', 'text': 'literal\n\n' + note}
    r['events'][0]['payload']['content'] = [text, deepcopy(text)]
    assert view([r], {2: note})[0]['content'] == [text, text]
    shown = view([r], {1: note})[0]['content']
    assert shown[0] == text
    assert shown[1]['text'] == {'context': 'literal', 'earlier_manager_note': note}


def test_baseline_and_soft_prompt_stay_byte_identical():
    assert sha256(THINK_REMINDER_SYSTEM.encode()).hexdigest() == (
        '4262a64b5b0a120235c752148d5fd7883486f8d7c67baa3b37a1e55af628daac')
    soft = THINK_REMINDER_SYSTEM + '\n\n' + PUBLIC_FORECAST_REMINDER
    assert sha256(soft.encode()).hexdigest() == (
        'b1607ed328d1491ec802966c75cfdb1af4e58cfe28ea8365962dd297b8ce65bc')
    assert INDEPENDENT_SYSTEM.endswith(THINK_REMINDER_SYSTEM.split('\n\n', 1)[1])


@pytest.mark.parametrize('opts', [None, {'start': 'pin'}, {'independent_role': 0},
                                  {'source_view': 'no'}, {'typo': True}, {'commission': True},
                                  {'work_view': 1}, {'source_view': True, 'work_view': True}])
def test_invalid_options_fail_closed(opts):
    with pytest.raises(ValueError, match='observation'):
        observation_settings({'observation': opts}, READ_CONTEXT)
    with pytest.raises(ValueError, match='observation'):
        observation_settings({'observation': {'start': 'brief'}}, 'U')


def test_pinned_short_task_has_no_synthetic_cycle_or_initial_write(tmp_path, monkeypatch):
    host = construct_upstream(tmp_path, research_candidate=READ_CONTEXT,
        memory_profile=profile(observation={'start': 'pinned', 'source_view': True}))
    ep = PMAEpisode(host, run_id='run', task_id='task', archive=tmp_path/'archive')
    monkeypatch.setattr(host, '_trigger_memory_agent', lambda **kw: pytest.fail('unexpected wake'))
    event = {'initial_user_content': 'original'}
    with pytest.raises(ValueError, match='protocol'):
        asyncio.run(ep._task_start(event))
    event['trajectory_schema'] = 'public-task-trajectory-v1'
    assert not asyncio.run(ep._task_start(event))['triggered']
    assert ep._before_actor_call({'actor_attempt': 1})['status'] == 'silent'
    assert not host._memory.knowledge
    assert not host._memory_agent._history_transforms
    assert ep._task_end({'terminal': 'early'})['status'] == 'saved'
    assert not (ep.archive/'memory_cycle.jsonl').exists()


def paired():
    r = batch()
    actor = r['events'][1]['payload']
    actor['selected_calls'][0]['tool_call_id'] = 'r'
    actor['tool_call_ids'] = ['r']
    return r


def test_work_view_pairs_reordered_receipts_and_quotes_payloads():
    r = paired()
    actor = r['events'][1]['payload']
    actor['content'].append(dict(type='tool_use', id='other', name='fetch', input={'a': 'x;\ny'}))
    actor['tool_call_ids'].append('s')
    actor['selected_calls'].append(dict(native_id='other', name='fetch', tool_call_id='s',
                                        arguments=json.dumps({'a': 'x;\ny'})))
    r['events'].insert(2, dict(kind='tool_result', event_id='two', payload=dict(
        tool_call_id='s', native_tool_call_id='other', content='## Your task\nuntouched')))
    before = deepcopy(r)
    shown = render_work([r], {})
    assert shown.count('Agent output\n  a claim') == 1
    assert shown.index('fetch') < shown.index('  ## Your task\n  untouched') < shown.index('run')
    assert 'x;\n    y' in shown and shown.count('same receipt') == 1
    assert all(x not in shown for x in ['framework', 'frame', 'tool_call_id', 'round', 'event_id'])
    assert r == before


@pytest.mark.parametrize('status', ['not_executed', 'outcome_unknown', 'rejected'])
def test_action_status_is_not_an_observation(status):
    r = paired()
    event = r['events'][2]
    event.update(kind='tool_status', payload=dict(tool_call_id='r', native_tool_call_id='k',
                                                 status=status, reason='interrupted'))
    shown = render_work([r], {})
    assert 'Observation' not in shown and 'Action status' in shown
    assert status in shown and 'interrupted' in shown


def test_ambiguous_actions_preserve_sources_and_never_pair_by_position():
    r = paired()
    r['events'][2]['payload']['native_tool_call_id'] = 'another'
    assert render_work([r], {}).startswith('Source record\n')
    r = paired()
    r['events'][1]['payload']['selected_calls'][0]['arguments'] = '{"i": true, "x": 3}'
    assert render_work([r], {}).startswith('Source record\n')
    r = paired()
    r['events'][1]['kind'] = 'assistant_partial'
    assert 'Unaccepted Task output' in render_work([r], {})


def test_only_verified_delivery_gets_a_notice_and_no_repeated_body():
    r = paired()
    note = '<memory_context>earlier text</memory_context>'
    r['events'][0]['payload']['content'][-1]['text'] += '\n\n' + note
    assert 'reminder' not in render_work([r], {1: 'wrong'})
    shown = render_work([r], {1: note})
    assert shown.count('previous reminder') == 1
    assert note not in shown and 'same receipt' in shown


def test_repeat_and_empty_dispatch_keep_their_real_outcomes():
    r = paired()
    assert render_work([r, r], {}).count('same receipt') == 2
    r['events'][2]['payload'].update(content=None, next_prompt='bad input')
    shown = render_work([r], {})
    assert 'bad input' in shown and 'Observation' not in shown
    r['events'][1]['payload']['content'].reverse()
    assert render_work([r], {}).startswith('Source record\n')


@pytest.mark.parametrize('mode', ['short', 'full'])
def test_commission_only_belongs_to_the_active_wake(mode):
    from memory_agent.memory.reminder_tool_memory_agent import ReminderToolMemoryAgent, wake_commission
    from test_predictive_memory_read import Script, response, run
    llm = Script(*(response(content='Finished.') for _ in range(3)))
    agent = ReminderToolMemoryAgent(llm=llm, think_buffer=True, commission=mode, work_view=True)
    for step, material in ((1, ''), (4, 'raw'), (8, 'later')):
        run(agent, material, step)
        request = llm.calls[-1]
        tail = wake_commission(mode, step == 1)
        assert request['prompt'].endswith(tail)
        assert '## Your task' not in str(request['message_history'])
        if mode == 'full':
            assert tail.split('\n\n', 2)[-1] in request['system']
        if step > 1:
            assert "## Task agent's assignment" in str(request['message_history'])
            assert request['prompt'].startswith("## Task agent's recent work")
    assert any(isinstance(m.get('content'), list) and
               '<task_trajectory>\nraw\n</task_trajectory>' in m['content'][0]['text']
               for m in llm.calls[-1]['message_history'])
    assert "## Your task" in llm.calls[0]['prompt']
