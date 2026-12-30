"""Four material workflows, with no network or real Task."""
import json

import pytest

from material_workflow import DeferredSelection
from observer_view import render
from pma_model_profile import READ_CONTEXT, observation_settings
from task_knowledge_file import MarkdownBank, KnowledgePublicationError
from test_manager_production_worker import run_worker
from test_material_selection import write
from test_observer_view import batch
from test_predictive_memory_read import call, receipts, response, run
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import done, read
from test_think_buffer import make, names, think


TASK = '{{file:task:1:1}}'
OLD = '{{file:r1s4:1:1}}'
OPTIONS = dict(source_view=True, independent_role=True, select_material='brief')


def select(i, content=TASK):
    return write('select', i, content=content)


def finish(i, save=None, remind=None):
    return write('finish', i, save=save or [], remind=remind or [])


def staged(path, *replies, **options):
    return make(*replies, memory=MarkdownBank(path), select_material='brief',
                defer_commit=True, receipt_only_continuation=True, **options)


def test_preview_reselect_and_commit_once(tmp_path):
    a = staged(tmp_path, read(), select('a', TASK + ' {{file:task:2:2}}'), select('b', TASK),
               finish('c', [[2], [1]]), read('r2'), select('d', '{{file:knowledge.md:2:2}}'),
               select('e', OLD), finish('f', [[2]], [[1, 'vs', 2], [2]]))
    first = run(a, task='park\nriver')
    assert not first.should_inject and first.termination == 'wake_committed'
    assert [v.id for v in a.memory.knowledge] == ['1', '2']
    assert [v.content.split('> ')[1] for v in a.memory.knowledge] == ['river', 'park']
    assert receipts(a.llm.calls[2])[-1]['content'].endswith('> river')
    assert receipts(a.llm.calls[3])[-1]['content'].startswith('[1]')
    later = run(a, render([batch()], {}), 4, task='park\nriver')
    assert later.context_for_action.count('same receipt') == 2
    assert 'river' in later.context_for_action and 'Manager note' in later.context_for_action
    assert 'vs' not in a.memory.read() and len(a.memory.knowledge) == 3
    assert all(names(r) == {'memory_read', 'select', 'finish'} for r in a.llm.calls)
    assert len({r['system'] for r in a.llm.calls}) == 1
    assert len(a.llm.calls) == 8 and a.llm.calls[3]['prompt'] is None


def test_native_schema_survives_messages_conversion(tmp_path):
    from copy import deepcopy
    from litellm.llms.anthropic.chat.transformation import AnthropicConfig

    tools = staged(tmp_path, history_lookup=True).get_tools_schema()
    native, _ = AnthropicConfig()._map_tools(deepcopy(tools))
    assert [t['input_schema'] for t in native] == [t['function']['parameters'] for t in tools]
    assert [set(t['input_schema']['properties']) for t in native[1:]] == [
        {'content'}, {'save', 'remind'}]


@pytest.mark.parametrize('invalid', [
    {'save': [[1], [False]]}, {'save': [['text']]}, {'save': [[2]]},
    {'remind': [[1, 'X'*33]]}, {'remind': [[1, TASK]]}, {'remind': [['hello']]},
    {'remind': [[1], [77]]}, {'remind': [1]}, {'remind': [[]]},
])
def test_whole_submission_can_be_corrected(tmp_path, invalid):
    a = staged(tmp_path, finish('start'), read(), select('s'),
               write('finish', 'bad', **({'save': [[1]], 'remind': [[1]]} | invalid)),
               finish('fixed', [[1]]))
    run(a)
    result = run(a, render([batch()], {}), 4)
    assert not result.should_inject and len(a.memory.knowledge) == 1
    assert not receipts(a.llm.calls[-1])[-1]['success']
    assert result.termination == 'wake_committed'


def test_unsent_material_cannot_escape(tmp_path):
    a = staged(tmp_path, select('a'), finish('bad', [[1]], [[1]]), done(), done(),
               finish('expired', [[1]]), finish('none'))
    assert run(a).termination == 'wake_tool_recovery_exhausted'
    assert 'finish' in a.llm.calls[3]['prompt']
    result = run(a, render([batch()], {}), 4)
    assert not result.operations[0].success
    assert result.termination == 'wake_committed' and not result.should_inject
    assert not a.memory.read()


def test_finish_is_exclusive_and_legacy_tools_are_not_available(tmp_path):
    a = staged(tmp_path, response(call('select', {'content': TASK}, 'a'),
                                  call('finish', {'save': [[1]], 'remind': []}, 'b')),
               write('memory_add', 'c', content=TASK), finish('end'))
    result = run(a)
    assert [o.success for o in result.operations] == [False, False, False, True]
    assert 'think' not in result.operations[2].error
    assert not a.memory.read() and not a._selection.picks


def test_save_many_fails_closed(tmp_path, monkeypatch):
    a = staged(tmp_path, select('a'), finish('b', [[1], [1]]))
    def fail(*args, **kwargs):
        raise KnowledgePublicationError()
    monkeypatch.setattr(a.memory, '_replace', fail)
    with pytest.raises(KnowledgePublicationError):
        run(a)
    assert not a.memory.knowledge and not a.memory.read()


def test_preview_and_submit_limits_are_independent(tmp_path):
    a = staged(tmp_path, select('a'), finish('too-big', [[1], [1]]),
               finish('ok', [[1]]))
    result = run(a, task='X' * 16000)
    assert not result.operations[1].success and len(a.memory.knowledge) == 1
    assert result.termination == 'wake_committed'


def test_unfinished_budget_is_isolated_and_next_wake_can_recover(tmp_path):
    a = staged(tmp_path, select('one'), read(), select('two'), finish('done'), max_wake_rounds=3)
    assert run(a).termination == 'wake_budget_exhausted'
    assert not a.memory.read()
    assert run(a, render([batch()], {}), 4).termination == 'wake_committed'
    assert not a._selection.picks


@pytest.mark.parametrize('defer', [False, True])
def test_revisit_unsaved_public_work(tmp_path, defer):
    last = ([select('sel', OLD), finish('end', [[1]], [[1]])] if defer else
            [think(), write('memory_add', 'add', content=OLD), think(ident='t2'),
             write('send_reminder', 'msg', content=OLD), done()])
    a = make(finish('start') if defer else done(), finish('skip') if defer else done(),
             read(), write('memory_read', 'search', bank_id='knowledge', find='same receipt'),
             write('memory_read', 'open', bank_id='r1'), *last,
             memory=MarkdownBank(tmp_path), select_material='brief', history_lookup=True,
             defer_commit=defer, receipt_only_continuation=True)
    run(a)
    run(a, render([batch()], {}), 4)
    result = run(a, render([batch(8)], {}), 8)
    assert 'r1s4:1' in result.operations[1].content
    assert 'r8s' not in result.operations[1].content
    assert 'frame' not in result.operations[2].content
    assert result.context_for_action == a.memory.knowledge[0].content
    assert 'round 1' in result.context_for_action and 'same receipt' in result.context_for_action
    a.reset_conversation_history()
    assert not a._selection.history and not a._selection.sources


def test_search_and_selection_boundaries(tmp_path):
    m = DeferredSelection('brief', history_lookup=True)
    bank = MarkdownBank(tmp_path)
    bank.save_knowledge('### Test\n' + '> sample\n'*21)
    m.begin('T', render([batch()], {}))
    m.begin('T', '')
    query = dict(bank_id='knowledge', find='sample')
    assert 'page 2' in m.lookup(query, bank)
    assert 'knowledge.md:22' in m.lookup(dict(query, page=2), bank)
    for bad in (dict(bank_id='r8'), dict(bank_id='../'), dict(query, page=False)):
        with pytest.raises(ValueError):
            m.lookup(bad, bank)
    with pytest.raises(ValueError):
        m.select({'content': TASK + OLD})
    assert not m.picks
    m.select({'content': '{{file:knowledge.md:2:2}}'})
    with pytest.raises(ValueError):
        m.finish(dict(save=[[1]], remind=[]))


@pytest.mark.parametrize('lookup', [False, True])
def test_worker_commit_and_delivery(tmp_path, monkeypatch, lookup):
    options = dict(OPTIONS, defer_commit=True, history_lookup=lookup)
    private, responses = run_worker(tmp_path, monkeypatch, True, options, {5})
    cycles = next(private.rglob('memory_cycle.jsonl')).read_text().splitlines()
    assert [json.loads(c)['outcome'] for c in cycles] == ['wake_committed'] * 2
    assert (responses/'knowledge/knowledge.md').read_text().count('Synthetic original task') == 2


@pytest.mark.parametrize('options', [{'history_lookup': True}, dict(OPTIONS, defer_commit=1),
                                     dict(OPTIONS, defer_commit=True, commission='full')])
def test_bad_combination(options):
    with pytest.raises(ValueError):
        observation_settings({'observation': options}, READ_CONTEXT)
