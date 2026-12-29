"""Offline checks for the manager's optional passage-only writes."""
import json

import pytest

from material_selection import MaterialSelection
from observer_view import render
from pma_model_profile import READ_CONTEXT, observation_settings
from test_observer_view import paired
from test_predictive_memory_read import call, receipts, response, run
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import done, read
from test_think_buffer import make, think


def lines(handle='task', start=1, end=1):
    return dict(source_handle=handle, start_line=start, end_line=end)


def write(name, ident, **args):
    return response(call(name, args, ident))


@pytest.mark.parametrize('options', [
    {'select_material': True}, {'select_material': 1, 'source_view': True},
    {'select_material': True, 'work_view': True},
])
def test_requires_a_public_source_view(options):
    with pytest.raises(ValueError):
        observation_settings({'observation': options}, READ_CONTEXT)


def test_delayed_read_and_new_evidence_keep_their_sources():
    task = 'first\n  value per part\r\nexcept returns\nunrelated'
    args = {'title': 'Quantity', 'selections': [lines('task', 2, 3)]}
    agent = make(think('never publish this'), write('memory_add', 'a', **args), done(),
                 select_material=True, independent_role=True, receipt_only_continuation=True)
    saved = run(agent, task=task)
    entry, = agent.memory.knowledge
    assert saved.operations[-1].content == entry.content
    assert entry.content.endswith('  value per part\r\nexcept returns')
    assert 'unrelated' not in entry.content
    assert '[task] Original assignment (total_lines=4)\n1: first\n2:   value per part' in saved.user_prompt_phase1
    request = agent.llm.calls[1]
    assert 'another eight turns' in request['system'] and 'disconnect' in request['system']
    assert 'use the draft verbatim' not in request['system']
    assert request['prompt'] is None
    schemas = {t['function']['name']: t['function'] for t in request['tools']}
    for tool, key in [('memory_add', 'title'), ('send_reminder', 'focus')]:
        assert set(schemas[tool]['parameters']['required']) == {'selections', key}
        assert '$ref' not in json.dumps(schemas[tool])
    events = paired()
    events['round'] = 12
    events['events'][2]['payload']['content'] = json.dumps({'stdout': 'part A\n17\nother', 'status': 'ok'})
    selection = {'focus': 'Which part was measured?', 'selections': [entry.id, lines('r12s4', 1, 2)]}
    agent.llm.replies = iter([read(), think(ident='t2'), write('send_reminder', 'm', **selection), done()])
    result = run(agent, render([events], {}), 12, task=task)
    sent = result.context_for_action
    assert 'never publish' not in sent and 'a claim' not in sent
    assert sent.index(entry.content) < sent.index('Tool output')
    assert sent.endswith('part A\n17')
    assert result.operations[-1].content == sent
    assert receipts(agent.llm.calls[-1])[-1]['content'] == sent
    calls = [tc for msg in agent.llm.calls[-1]['message_history'] for tc in msg.get('tool_calls', [])]
    assert json.loads(calls[-1]['function']['arguments']) == selection
    assert len(agent.memory.knowledge) == 1


@pytest.mark.parametrize('bad', [
    {'content': 'already verified'}, {'title': 'x', 'selections': []},
    {'title': 'x\nforged record', 'selections': [lines()]},
    {'title': 'x', 'selections': [lines(), lines('not-in-this-wake')]},
    {'title': 'x', 'selections': [lines(start=True)]},
    {'title': 'x', 'selections': [lines(end=2)]},
    {'title': 'x', 'selections': [lines(), 'old-memory']},
    {'title': 'x', 'selections': [dict(lines(), text='invented')]},
])
def test_failed_write_has_no_partial_effect_and_can_recover(bad):
    agent = make(think(), write('memory_add', 'bad', **bad),
                 think(ident='t2'), write('memory_add', 'ok', title='topic', selections=[lines()]),
                 done(), select_material=True)
    result = run(agent)
    assert [o.success for o in result.operations] == [True, False, True, True]
    assert not result.should_inject and len(agent.memory.knowledge) == 1
    assert not receipts(agent.llm.calls[2])[-1]['success']


def test_only_current_sources_and_last_read_can_be_forwarded():
    view = MaterialSelection()
    step = paired()
    step['events'][2]['payload']['content'] = '{"status": "ok", "stdout": "1", "stdout": "2"}'
    shown = view.begin('task', render([step], {}))
    assert '1: {"status": "ok", "stdout": "1", "stdout": "2"}' in shown
    view.notes = {'seen': 'old record'}
    view.begin('task', '')
    for ref in ('seen', lines('r1s1')):
        with pytest.raises(ValueError):
            view.render('send_reminder', {'focus': 'Which?', 'selections': [lines(), ref]})
