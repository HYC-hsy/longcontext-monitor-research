"""Offline checks for the manager's document and reference tools."""
import json

import pytest

from material_selection import MAX_MATERIAL_CHARS, MaterialSelection
from memory_agent.memory.context_predictive_memory_agent import PMAPhaseError
from memory_agent.memory.ga_context_history import GAHistoryIntegrityError
from memory_agent.memory.reminder_tool_memory_agent import MAX_SELECTION_ROUNDS
from observer_view import render
from pma_model_profile import READ_CONTEXT, observation_settings
from task_knowledge_file import KnowledgePublicationError, MarkdownBank
from test_observer_view import paired
from test_predictive_memory_read import call, receipts, response, run
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import add, done, read
from test_reminder_tool_loop import remind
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


def test_saved_passages_keep_provenance_without_expired_addresses():
    view = MaterialSelection('quotes')
    shown = view.begin('task', render([paired()], {}))
    assert '[r1s4] Tool output' in shown
    saved = view.render('memory_add', '{{file:r1s4:1:1}}')
    assert 'r1s4' not in saved
    assert 'Tool output "1-2" (round 1, passage 4), lines 1-1' in saved
    view.begin('task', '')
    with pytest.raises(ValueError, match='memory_read'):
        view.render('send_reminder', '{{file:knowledge.md:2:2}}')
    view.read(saved)
    assert view.render('send_reminder', '{{file:knowledge.md:2:2}}').endswith(saved)
    with pytest.raises(ValueError, match='memory_read again'):
        view.render('send_reminder', '{{file:knowledge.md:2:3}}')


@pytest.mark.parametrize('mode', ['quotes', 'mixed', 'brief'])
def test_expired_source_receipt_points_to_legal_retry(tmp_path, mode):
    original = '{{file:task:1:1}}'
    stale = '{{file:r1s4:1:1}}'
    agent = make(done(), read(), think(), add(original + stale),
                 think(ident='t2'), add(original, 'fixed'), done(),
                 select_material=mode, memory=MarkdownBank(tmp_path))
    agent.set_phase1_context(task='Original exact task', trajectory='')
    agent.pin_assignment()
    assert '[r1s4]' in run(agent, render([paired()], {})).user_prompt_phase1
    result = run(agent, step=4)
    message = receipts(agent.llm.calls[4])[-1]['error']
    assert all(s in message for s in ('memory_add', 'r1s4', '[task]', 'this wake', 'think alone'))
    assert 'knowledge.md' not in message and 'memory_read' not in message
    assert result.termination == 'wake_no_tool' and len(agent.memory) == 1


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


@pytest.mark.parametrize('mode', ['quotes', 'mixed', 'brief'])
def test_rethink_and_reread_do_not_reset_rejected_writes(tmp_path, mode):
    bad = '{{file:task:1:1}}' + '字' * 33 if mode == 'brief' else '{{file:task:1:2}}'
    replies = []
    for i in range(3):
        replies.extend([read(f'r{i}'), think(ident=f't{i}'), remind(bad, f's{i}')])
    agent = make(*replies, done(), select_material=mode, memory=MarkdownBank(tmp_path))
    result = run(agent)
    assert result.termination == 'wake_tool_recovery_exhausted'
    assert '3 failed write attempts' in result.loop_rounds[-1]['stop_reason']
    assert not result.should_inject and result.context_for_action is None
    assert len(agent.llm.calls) == 9 and not agent._recorded_reminders


def test_successful_write_resets_failed_attempts(tmp_path):
    replies = []
    for i, last in enumerate((2, 2, 1, 2, 2, 1)):
        ref = '{{file:task:1:%d}}' % last
        replies.extend([think(ident=f't{i}'), add(ref, f'a{i}')])
    agent = make(*replies, done(), select_material='quotes', memory=MarkdownBank(tmp_path))
    result = run(agent)
    assert sum(not op.success for op in result.operations) == 4
    assert len(agent.memory) == 2


def test_selection_wake_budget_drops_queue_and_allows_next_wake(tmp_path):
    replies = (think(ident=f't{i}') for i in range(MAX_SELECTION_ROUNDS - 3))
    agent = make(read(), think(), remind('{{file:task:1:1}}'), *replies, done(),
                 select_material='quotes', memory=MarkdownBank(tmp_path))
    result = run(agent)
    assert result.termination == 'wake_budget_exhausted' and not result.should_inject
    assert result.context_for_action is None and not agent._recorded_reminders
    assert len(agent.llm.calls) == MAX_SELECTION_ROUNDS
    next_wake = run(agent, step=4)
    assert next_wake.termination == 'wake_no_tool' and not next_wake.should_inject


def test_selection_does_not_mask_invalid_history(tmp_path):
    bank = MarkdownBank(tmp_path)
    agent = make(read(), read(), select_material='quotes', memory=bank)
    with pytest.raises(GAHistoryIntegrityError, match='invalid P1 tool-call history'):
        run(agent)


@pytest.mark.parametrize('error,expected', [
    (KnowledgePublicationError, KnowledgePublicationError), (OSError, PMAPhaseError)])
def test_failed_storage_is_not_a_rejected_reference(tmp_path, monkeypatch, error, expected):
    def fail(content):
        raise error('disk failure')

    bank = MarkdownBank(tmp_path)
    monkeypatch.setattr(bank, 'save_knowledge', fail)
    agent = make(think(), add('{{file:task:1:1}}'), select_material='quotes', memory=bank)
    with pytest.raises(expected):
        run(agent)
    assert len(agent.llm.calls) == 2 and not bank.knowledge


@pytest.mark.parametrize('mode', ['quotes', 'mixed', 'brief'])
def test_expansion_budget_is_shared_atomic_and_resets_per_wake(tmp_path, mode):
    task = '文' * (MAX_MATERIAL_CHARS // 2) + '\nsmall'
    long, short = '{{file:task:1:1}}', '{{file:task:2:2}}'
    agent = make(think(), add(long * 3), think(ident='t2'), add(long, 'a2'),
                 read(), think(ident='t3'), remind('{{file:knowledge.md:2:2}}'),
                 think(ident='t4'), remind(short, 's2'), done(),
                 read('r2'), think(ident='t5'), remind(long, 's3'), done(),
                 select_material=mode, memory=MarkdownBank(tmp_path))
    result = run(agent, task=task)
    failed = [op for op in result.operations if not op.success]
    assert [op.action for op in failed] == ['memory_add', 'send_reminder']
    assert all('Select fewer lines' in op.error for op in failed)
    assert len(agent.memory) == 1 and agent.memory.read().count('文') == MAX_MATERIAL_CHARS // 2
    assert result.context_for_action.endswith('> small') and '文' not in result.context_for_action
    later = run(agent, step=4, task=task)
    assert later.context_for_action == agent.memory.knowledge[0].content


def test_expansion_budget_counts_separators_headings_and_notes():
    view = MaterialSelection('mixed')
    view.begin('line', None)
    selection = 'note {{file:task:1:1}}'
    text = view.render('send_reminder', selection)
    used = MAX_MATERIAL_CHARS - len(text)
    assert view.render('send_reminder', selection, used_chars=used) == text
    with pytest.raises(ValueError, match='expanded'):
        view.render('send_reminder', selection, used_chars=used + 1)


def test_document_and_task_file_reader_share_line_numbers(tmp_path):
    bank = MarkdownBank(tmp_path)
    view = MaterialSelection('quotes')
    first = 'A\fB\vC\x85D\u2028E\u2029F'
    task = first + '\r\nsecond\rthird\nfourth'
    assert '(total_lines=4)' in view.begin(task, None)
    bank.save_knowledge(view.render('memory_add', '{{file:task:1:4}}'))
    bank.save_knowledge(view.render('memory_add', '{{file:task:4:4}}'))
    with bank.path.open('r', encoding='utf-8', errors='replace') as f:
        rows = [line.rstrip('\r\n') for line in f]
    assert rows[1] == '> ' + first
    shown = view.read(bank.read())
    assert shown.split('\n')[1:] == [f'{i}: {row}' for i, row in enumerate(rows, 1)]
    assert view.render('send_reminder', '{{file:knowledge.md:8:8}}').endswith(
        '### task Original assignment, lines 4-4\n> fourth')


@pytest.mark.parametrize('key', ['seek_comparison', 'explore_records'])
def test_record_reading_options_require_explicit_selection(key):
    for options in ({key: True}, {key: 1, 'source_view': True, 'select_material': 'brief'}):
        with pytest.raises(ValueError):
            observation_settings({'observation': options}, READ_CONTEXT)


def test_search_returns_scoped_context_and_original_line_numbers():
    view = MaterialSelection('brief', explore_records=True)
    work = paired()
    work['events'][1]['payload']['content'][0]['text'] = 'new a.b'
    view.begin('aXb\r\nnext\rA.B', render([work], {}))
    bank = '### Old output\n> 1\n> 2\n> 3\n> 4\n> 5\n> 6\n> 7\n> a.b\n> 9\n> 10\n> 11\n> 12\n\n'
    result = view.explore(bank, {'keyword': 'a.b'})
    assert '3: A.B' in result and '[r1s1]' in result and '1: new a.b' in result
    assert '### Old output' in result and '6: > 5' in result and '12: > 11' in result
    assert '5: > 4' not in result and '13: > 12' not in result
    assert 'same receipt' not in result
    assert view.render('send_reminder', '{{file:knowledge.md:9:9}}').endswith('### Old output\n> a.b')
    with pytest.raises(ValueError, match='start=4'):
        view.render('send_reminder', '{{file:knowledge.md:4:6}}')
    segment = view.explore(bank, {'source': 'knowledge.md', 'start': 4, 'count': 2})
    assert '4: > 3' in segment and 'Continue at start=6' in segment
    assert view.render('send_reminder', '{{file:knowledge.md:4:6}}').endswith('> 3\n> 4\n> 5')
    assert 'No literal match' in view.explore(bank, {'keyword': 'a.*b'})
    assert 'No literal match' in view.explore(bank, {'keyword': '--help'})
    view.begin('next wake', None)
    view.explore(bank, {'source': 'task'})
    with pytest.raises(ValueError, match='start=9'):
        view.render('send_reminder', '{{file:knowledge.md:9:9}}')
    with pytest.raises(ValueError, match='numbered source'):
        view.explore(bank, {'source': 'r1s1'})


@pytest.mark.parametrize('params', [
    {}, {'source': '../private'}, {'source': '/tmp/test'}, {'source': 'task', 'start': False},
    {'source': 'task', 'start': 2}, {'source': 'task', 'count': 0}, {'keyword': ' '},
    {'keyword': 'a\nb'}, {'keyword': 'x', 'source': 'task'}, {'keyword': ['x']},
])
def test_invalid_reads_never_grant_access(params):
    view = MaterialSelection('brief', explore_records=True)
    view.begin('abc', None)
    with pytest.raises(ValueError):
        view.explore('### old\n> unseen', params)
    with pytest.raises(ValueError):
        view.render('send_reminder', '{{file:knowledge.md:2:2}}')


def test_exploration_recovery_and_writes_share_original_loop(tmp_path):
    agent = make(write('memory_read', 'r1', keyword='absent'),
                 think(ident='t1'), add('{{file:task:1:1}}'),
                 write('memory_read', 'r2', keyword='示例'),
                 write('memory_read', 'bad', source='task', start=4),
                 write('memory_read', 'r3', source='task', start=2, count=1),
                 think(ident='t2'), remind('{{file:knowledge.md:2:2}} {{file:task:2:2}}'), done(),
                 select_material='brief', receipt_only_continuation=True, independent_role=True,
                 explore_records=True, seek_comparison=True, memory=MarkdownBank(tmp_path))
    result = run(agent, task='示例\nupdated')
    calls = agent.llm.calls
    assert 'No literal match' in receipts(calls[1])[-1]['content']
    assert '2: > 示例' in receipts(calls[4])[-1]['content']
    assert calls[5]['prompt'].startswith('Review the tool receipts')
    assert not receipts(calls[5])[-1]['success']
    assert '2: updated' in receipts(calls[6])[-1]['content']
    assert result.context_for_action.endswith('> updated') and '> 示例' in result.context_for_action
    assert len(agent.memory.knowledge) == 1
    assert all('Find an original record' in item['system'] for item in calls)


def test_overbroad_search_never_exposes_omitted_lines():
    view = MaterialSelection('brief', explore_records=True)
    view.begin('task', None)
    bank = '### record\n> hit\n' * 3000
    with pytest.raises(ValueError, match='Narrow'):
        view.explore(bank, {'keyword': 'hit'})
    with pytest.raises(ValueError, match='start=2'):
        view.render('send_reminder', '{{file:knowledge.md:2:2}}')
    assert view.explore(bank, {'source': 'knowledge.md'}) == view.read(bank)
    assert view.render('send_reminder', '{{file:knowledge.md:2:2}}').endswith('> hit')
    with pytest.raises(ValueError, match='Cannot save'):
        view.render('memory_add', '{{file:knowledge.md:2:2}}')
