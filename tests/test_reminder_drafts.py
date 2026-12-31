"""Editable reminders, in the production receipt-only loop with offline calls."""
import pytest

from material_selection import MAX_MATERIAL_CHARS
from pma_model_profile import READ_CONTEXT, observation_settings
from task_knowledge_file import MarkdownBank
from test_material_selection import write
from test_predictive_memory_read import call, receipts, response, run
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import add, done, read
from test_think_buffer import make, names, think

ONE = '{{file:task:1:1}}'
TWO = '{{file:task:2:2}}'
TOOL = 'draft_reminder'


def agent(tmp_path, *steps, mode='edit', **options):
    return make(*steps, reminder_drafts=mode, select_material='brief',
                receipt_only_continuation=True, memory=MarkdownBank(tmp_path), **options)


def draft(call_id, content=ONE, **kw):
    return write(TOOL, call_id, content=content, **kw)


def test_edit_withdraw_and_append_are_independent(tmp_path):
    a = agent(tmp_path, read(), think(), draft('first'), think(ident='t2'), draft('second', TWO),
              draft('remove', '', id=1), draft('replace', ONE+' original', id=2),
              think(ident='t3'), draft('third', TWO), done())
    result = run(a, task='before\nafter')
    calls = a.llm.calls
    assert names(calls[0]) == {'memory_read', 'think'}
    assert names(calls[2]) == {'memory_read', 'memory_add', 'think', TOOL}
    assert names(calls[3]) == {'memory_read', 'think', TOOL}
    def schema(i):
        return next(t['function'] for t in calls[i]['tools'] if t['function']['name'] == TOOL)
    assert schema(2)['parameters']['required'] == ['content']
    assert set(schema(3)['parameters']['required']) == {'content', 'id'}
    assert 'send_reminder' not in str(calls)
    assert all(c['prompt'] is None for c in calls[1:])
    assert all(op.success for op in result.operations)
    drafts = [r['pending_reminders'] for r in receipts(calls[-1]) if r['action'] == TOOL]
    assert [[d['id'] for d in ds] for ds in drafts] == [[1], [1, 2], [2], [2], [2, 3]]
    assert drafts[2][0]['content'].endswith('> after')
    assert drafts[3][0]['content'].endswith('> original')
    assert result.context_for_action == '\n\n'.join(d['content'] for d in drafts[-1])
    assert not len(a.memory) and result.should_inject


@pytest.mark.parametrize('bad', [
    {'id': 0, 'content': ''}, {'id': 2, 'content': ''}, {'id': True, 'content': ''},
    {'id': 1.0, 'content': ''}, {'id': None, 'content': ''}, {'id': '1', 'content': ''},
    {'id': 1}, {'id': 1, 'content': None}, {'id': 1, 'content': ' '},
    {'id': 1, 'content': '', 'title': 'x'}, {'id': 1, 'content': 'no refs'},
    {'id': 1, 'content': ONE+'x'*33}, {'id': 1, 'content': '{{file:pending_reminders:1:1}}'},
    {'content': ''}, {'content': TWO},
])
def test_invalid_edit_keeps_old_draft_and_cannot_create_without_think(tmp_path, bad):
    a = agent(tmp_path, read(), think(), draft('first'), write(TOOL, 'bad', **bad), done())
    result = run(a, task='one\ntwo')
    before, after = receipts(a.llm.calls[-1])[-2:]
    assert not after['success'] and after['error']
    assert before['pending_reminders'] == after['pending_reminders']
    assert result.context_for_action == before['pending_reminders'][0]['content']


def test_only_b_redisplays_after_successful_read_and_save(tmp_path):
    traces = []
    for mode in ('edit', 'review'):
        a = agent(tmp_path/mode, read(), think(), draft('first', ONE+' Check'),
                  think(ident='t2'), add(TWO), read('again'),
                  draft('replace', '{{file:knowledge.md:2:2}}', id=1),
                  draft('withdraw', '', id=1), read('last'), done(), mode=mode)
        result = run(a, task='one\ntwo')
        assert not result.should_inject and result.context_for_action is None
        assert all(op.success for op in result.operations)
        first, _, created, _, saved, reread, edited, removed, last = receipts(a.llm.calls[-1])
        assert 'pending_reminders' not in first and 'pending_reminders' not in last
        assert 'Check' not in reread['content'] and 'Check' not in a.memory.read()
        assert edited['pending_reminders'][0]['content'].endswith('> two')
        assert removed['pending_reminders'] == []
        if mode == 'review':
            assert saved['saved_content'] == a.memory.knowledge[0].content
            assert saved['pending_reminders'] == reread['pending_reminders'] == created['pending_reminders']
        else:
            assert 'pending_reminders' not in saved and 'saved_content' not in saved
            assert 'pending_reminders' not in reread
        traces.append(a.llm.calls[:5])
    assert traces[0] == traces[1]


def test_replacement_reclaims_budget_but_accepted_saves_still_count(tmp_path):
    task = 'a'*(MAX_MATERIAL_CHARS//2) + '\n' + 'b'*8000
    a = agent(tmp_path, read(), think(), draft('first'), draft('rev', ONE+'? ', id=1),
              think(ident='t2'), add(TWO), draft('oversize', ONE+TWO, id=1),
              draft('withdraw', '', id=1), think(ident='t3'), add(ONE, 'again'), done())
    result = run(a, task=task)
    assert [op.action for op in result.operations if not op.success] == [TOOL]
    assert 'expanded characters' in result.operations[6].error
    assert not result.should_inject and len(a.memory) == 2


def test_no_batch_or_legacy_bypass_and_no_draft_after_budget(tmp_path):
    pair = response(call(TOOL, {'id': 1, 'content': ''}, 'remove'),
                    call('memory_add', {'content': ONE}, 'other'))
    a = agent(tmp_path, read(), think(), draft('first'), pair, think(ident='t2'),
              write('send_reminder', 'old', content=ONE), think(ident='t3'), add(ONE),
              read('next'), done(), max_wake_rounds=8, mode='review')
    result = run(a)
    assert [op.action for op in result.operations if not op.success] == [TOOL, 'memory_add', 'send_reminder']
    assert result.termination == 'wake_budget_exhausted'
    assert result.context_for_action is None and not result.should_inject
    assert len(a.memory) == 1 and not a._pending
    assert not run(a, step=4).should_inject
    assert names(a.llm.calls[-1]) == {'memory_read', 'think'}
    assert 'pending_reminders' not in receipts(a.llm.calls[-1])[-1]


@pytest.mark.parametrize('mode,choice', [('brief','other'), ('brief',None), ('mixed','edit'),
                                          ('quotes','review'), (False, 'edit')])
def test_profile_rejects_invalid_combinations(mode, choice):
    with pytest.raises(ValueError, match='reminder_drafts'):
        observation_settings({'observation': dict(source_view=True, select_material=mode,
                                                   reminder_drafts=choice)}, READ_CONTEXT)
