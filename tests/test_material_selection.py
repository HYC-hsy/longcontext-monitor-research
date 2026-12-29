"""Offline checks for the manager's document and reference tools."""
import json

import pytest

from material_selection import MaterialSelection
from observer_view import render
from pma_model_profile import READ_CONTEXT, observation_settings
from task_knowledge_file import MarkdownBank
from test_observer_view import paired
from test_predictive_memory_read import call, receipts, response, run
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import done, read
from test_think_buffer import make, think


def write(name, ident, **args):
    return response(call(name, args, ident))


@pytest.mark.parametrize('options', [
    {'select_material': True}, {'select_material': 1, 'source_view': True},
    {'select_material': 'mixed', 'work_view': True}, {'select_material': 'quotes'},
    {'select_material': True, 'source_view': True}, {'select_material': 'other', 'source_view': True},
])
def test_requires_a_public_source_view(options):
    with pytest.raises(ValueError):
        observation_settings({'observation': options}, READ_CONTEXT)


def test_delayed_read_and_new_evidence_keep_their_sources(tmp_path):
    task = 'first\n  value per part\r\nexcept returns\nunrelated'
    args = {'content': '{{file:task:2:3}}'}
    agent = make(think('never publish this'), write('memory_add', 'a', **args), done(),
                 select_material='quotes', independent_role=True, receipt_only_continuation=True,
                 memory=MarkdownBank(tmp_path))
    saved = run(agent, task=task)
    entry, = agent.memory.knowledge
    assert saved.operations[-1].content == entry.content
    assert entry.content.endswith('>   value per part\r\n> except returns')
    assert 'unrelated' not in entry.content
    assert '[task] Original assignment (total_lines=4)\n1: first\n2:   value per part' in saved.user_prompt_phase1
    request = agent.llm.calls[1]
    assert 'another eight turns' in request['system'] and 'disconnect' in request['system']
    assert 'use the draft verbatim' not in request['system']
    assert request['prompt'] is None
    schemas = {t['function']['name']: t['function'] for t in request['tools']}
    for tool in ('memory_add', 'send_reminder'):
        assert schemas[tool]['parameters']['required'] == ['content']
        assert '{{file:' in schemas[tool]['parameters']['properties']['content']['description']
    events = paired()
    events['round'] = 12
    events['events'][2]['payload']['content'] = json.dumps({'stdout': 'part A\n17\nother', 'status': 'ok'})
    selection = {'content': '{{file:knowledge.md:2:3}}\n{{file:r12s4:1:2}}'}
    agent.llm.replies = iter([read(), think(ident='t2'), write('send_reminder', 'm', **selection), done()])
    result = run(agent, render([events], {}), 12, task=task)
    sent = result.context_for_action
    assert 'never publish' not in sent and 'a claim' not in sent
    assert sent.index(entry.content) < sent.index('Tool output')
    assert sent.endswith('> part A\n> 17')
    assert result.operations[-1].content == sent
    assert receipts(agent.llm.calls[-1])[-1]['content'] == sent
    calls = [tc for msg in agent.llm.calls[-1]['message_history'] for tc in msg.get('tool_calls', [])]
    assert json.loads(calls[-1]['function']['arguments']) == selection
    assert len(agent.memory.knowledge) == 1


@pytest.mark.parametrize('bad', [
    {'content': 'already verified'}, {'title': 'x', 'selections': []},
    {'content': 'already verified {{file:task:1:1}}'}, {'content': ['{{file:task:1:1}}']},
    {'content': '{{file:task:1:1}}{{file:other:1:1}}'},
    {'content': '{{file:task:0:1}}'}, {'content': '{{file:task:1:2}}'},
    {'content': '{{file:task:1:1}}{{file:../secret:1:1}}'},
    {'content': '{{file:task:1:1}}', 'title': 'x'},
])
def test_failed_write_has_no_partial_effect_and_can_recover(bad, tmp_path):
    agent = make(think(), write('memory_add', 'bad', **bad),
                 think(ident='t2'), write('memory_add', 'ok', content='{{file:task:1:1}}'),
                 done(), select_material='quotes', memory=MarkdownBank(tmp_path))
    result = run(agent)
    assert [o.success for o in result.operations] == [True, False, True, True]
    assert not result.should_inject and len(agent.memory.knowledge) == 1
    assert not receipts(agent.llm.calls[2])[-1]['success']


def test_only_current_sources_and_last_read_can_be_forwarded():
    view = MaterialSelection('mixed')
    step = paired()
    step['events'][2]['payload']['content'] = '{"status": "ok", "stdout": "1", "stdout": "2"}'
    shown = view.begin('task', render([step], {}))
    assert '1: {"status": "ok", "stdout": "1", "stdout": "2"}' in shown
    view.read('### Manager note\n> old record')
    view.begin('task', '')
    for ref in ('knowledge.md', 'r1s1'):
        with pytest.raises(ValueError):
            view.render('send_reminder', '{{file:task:1:1}}{{file:%s:1:1}}' % ref)


def test_partial_quote_retains_attribution_across_entries(tmp_path):
    bank = MarkdownBank(tmp_path)
    view = MaterialSelection('mixed')
    view.begin('A\nB\n{{file:untrusted:1:1}}', None)
    bank.save_knowledge(view.render('memory_add', '{{file:task:1:1}}maybe\n### fake'))
    view.read(bank.read())
    bank.save_knowledge(view.render('memory_add', '{{file:task:2:3}}'))
    with pytest.raises(ValueError, match='inclusive range'):
        view.render('send_reminder', '{{file:knowledge.md:8:9}}')
    view.read(bank.read())
    text = view.render('send_reminder', '{{file:knowledge.md:6:9}}')
    assert '### Manager note\n> ### fake' in text
    assert '### task Original assignment, lines 2-3\n> B' in text
    assert 'maybe' not in text and '> A' not in text
    assert '{{file:untrusted:1:1}}' in view.render('send_reminder', '{{file:knowledge.md:10:10}}')
    with pytest.raises(ValueError):
        view.render('memory_add', '{{file:knowledge.md:2:2}}')
    with pytest.raises(ValueError):
        view.render('send_reminder', '{{file:knowledge.md:1:1}}')


@pytest.mark.parametrize('mode,save,remind', [
    ('quotes', 0, 0), ('mixed', None, None), ('brief', 0, 32)])
def test_shared_reference_protocol_and_boundaries(mode, save, remind):
    view = MaterialSelection(mode)
    view.begin('one\ntwo', None)
    for name, limit in [('memory_add', save), ('send_reminder', remind)]:
        note = '测 ' * (limit if limit is not None else 200)
        content = '{{file:task:2:2}}' + note + '\n{{file:task:1:1}}'
        shown = view.render(name, content)
        assert shown.index('> two') < shown.index('> one')
        assert ('Manager note' in shown) == bool(note)
        if limit is not None:
            with pytest.raises(ValueError, match='outside references'):
                view.render(name, 'X' + content)
        for invalid in ('plain text', content + '{{file:task:2:x}}', '{{file:/etc/passwd:1:1}}'):
            with pytest.raises(ValueError):
                view.render(name, invalid)
