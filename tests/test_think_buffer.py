"""Independent think turns: synthetic responses and offline provider adapters."""
import asyncio
import copy
import json

import pytest

from memory_agent.memory.context_predictive_memory_agent import PMAPhaseError
from memory_agent.memory.reminder_tool_memory_agent import (
    REMINDER_TOOL_SYSTEM, THINK_REMINDER_SYSTEM, ReminderToolMemoryAgent as Agent,
)
from test_predictive_memory_read import Script, call, receipts, response, run
from test_predictive_tool_recovery import block_network  # noqa: F401
from test_remind_first_loop import add, done, read
from test_reminder_tool_loop import remind


def think(note='A provisional interpretation, not a verified fact.', ident='t'):
    return response(call('think', {'thought': note}, ident))


def make(*replies, **kwargs):
    return Agent(llm=Script(*replies), think_buffer=True, **kwargs)


def names(request):
    return {tool['function']['name'] for tool in request['tools']}


def test_think_prompt_separates_attention_from_task_execution():
    principles, steps = THINK_REMINDER_SYSTEM.split('## 1. Recognize a disconnect between earlier and later steps')
    reminder, rest = steps.split('## 2. Predict and save')
    prediction, rest = rest.split('## Where a note ends')
    example, protocol = rest.split('## Tool calls')

    assert 'You decide what deserves attention. The task agent decides what to do.' in principles
    assert 'what it missed and why it matters, the reminder is complete' in principles
    assert 'the connection the records establish' in principles
    assert 'say exactly what remains unknown' in principles
    assert 'notes, reminders, and earlier summaries are not independent evidence' in principles

    assert 'If you have only the assignment, go straight to step 2.' in reminder
    assert 'a step the task agent has taken or is considering' in reminder
    assert 'An unfinished step alone is not a disconnect.' in reminder
    assert 'show how far the evidence supports it' in reminder
    assert 'If no reminder is needed, do not call send_reminder.' in reminder

    assert 'another eight turns' in prediction
    assert 'You must predict' in prediction
    assert 'rediscover or guess' in prediction
    assert 'even if today\'s explanation changes' in prediction
    assert 'Earlier memory' in example and 'Entire reminder' in example

    assert 'Before each call to send_reminder, first call memory_read' in protocol
    assert 'Immediately before each send_reminder or memory_add, call think on its own' in protocol
    assert 'draft only the note' in protocol
    assert 'use the draft verbatim or delete' in protocol
    assert 'skip the write' in protocol
    assert 'plain-text reply and no tool calls' in protocol


def test_receipt_only_wakes_publish_only_the_selected_draft_text():
    record = 'Batch A was tested indoors.'
    note = 'The report covers all settings. ' + record
    a = make(read(), think(record), add(record), done(),
             read('r2'), think(note + ' Move the test outside.', 't2'),
             remind(note), done(), receipt_only_continuation=True)
    first = run(a, task=record)
    later = run(a, 'The report covers all settings.', 8, task=record)

    assert not first.should_inject
    assert record in receipts(a.llm.calls[5])[-1]['content']
    assert later.context_for_action == note
    assert [entry.content for entry in a.memory.knowledge] == [record]


def test_each_output_has_its_own_independent_think_and_exact_history():
    note = '  暂定\n```python\nx = "\\n"\n```\n '
    a = make(read(), think(note), remind('Compare with earlier material.', 's'),
             think('Preserve the unresolved observation.', 't2'),
             add('Only this is stored.'), done())
    result = run(a)
    idle = {'memory_read', 'think'}
    ready = idle | {'memory_add', 'send_reminder'}
    assert [names(req) for req in a.llm.calls] == [idle, idle, ready, idle, ready, idle]
    assert [op.action for op in result.operations] == ['read', 'think', 'send_reminder', 'think', 'add']
    assert [entry.content for entry in a.memory.knowledge] == ['Only this is stored.']
    assert result.context_for_action == 'Compare with earlier material.'
    history = a.llm.calls[2]['message_history']
    thought_call = next(tc for m in history for tc in m.get('tool_calls', [])
                        if tc['function']['name'] == 'think')
    assert json.loads(thought_call['function']['arguments']) == {'thought': note}
    assert receipts(a.llm.calls[2])[-1]['success']
    assert receipts(a.llm.calls[2])[-1]['memory_id'] is None
    assert all(req['system'] == THINK_REMINDER_SYSTEM for req in a.llm.calls)


@pytest.mark.parametrize('prefix', [[], [read()], [think()], [read(), think()]])
def test_no_output_can_finish_without_mandatory_think_or_read(prefix):
    a = make(*prefix, done('Nothing needs reminding or saving.'))
    before = copy.deepcopy(a.memory.to_dict())
    result = run(a)
    assert a.memory.to_dict() == before and len(a.llm.calls) == len(prefix) + 1
    assert not result.should_inject and result.context_for_action is None
    assert result.termination == 'wake_no_tool'


def test_think_is_available_without_new_read_gate():
    a = make(think(), add(), done())
    result = run(a)
    assert [op.action for op in result.operations] == ['think', 'add']
    assert all(op.success for op in result.operations)


@pytest.mark.parametrize('name,args', [
    ('memory_add', {'content': 'premature'}),
    ('send_reminder', {'content': 'premature'}),
])
def test_output_without_think_is_rejected_then_recovered(name, args):
    a = make(response(call(name, args, 'early')), think(),
             response(call(name, {'content': 'after thinking'}, 'later')), done())
    result = run(a)
    assert [op.success for op in result.operations] == [False, True, True]
    assert receipts(a.llm.calls[1])[0]['success'] is False
    assert 'premature' not in str(a.memory.to_dict())
    assert result.context_for_action != 'premature'


@pytest.mark.parametrize('receipt_only', [False, True])
@pytest.mark.parametrize('name', ['memory_add', 'send_reminder'])
@pytest.mark.parametrize('prefix', [[], [think(), read()],
    [think(), add('already saved', 'first')],
    [think(), response(call('memory_read', {}, 'bad-read'))]])
def test_missing_think_receipt_explains_recovery_without_phase_change(
        receipt_only, name, prefix):
    a = make(*prefix, response(call(name, {'content': 'not executed'}, 'blocked')),
             think(ident='fresh'), response(call(name, {'content': 'recovered'}, 'retry')),
             done(), receipt_only_continuation=receipt_only)
    result = run(a)
    recovery_request = a.llm.calls[len(prefix) + 1]
    receipt = receipts(recovery_request)[-1]
    assert receipt['success'] is False and receipt['memory_id'] is None
    assert f'{name} was not executed' in receipt['error']
    assert 'fresh, successful standalone think' in receipt['error']
    assert 'after your latest read or other tool operation' in receipt['error']
    assert f'retry {name} in a separate response if still needed' in receipt['error']
    assert 'tool unavailable in this stage' not in receipt['error']
    assert 'not executed' not in str(a.memory.to_dict())
    assert 'not executed' not in (result.context_for_action or '')
    assert [op.success for op in result.operations][-3:] == [False, True, True]
    if name == 'memory_add':
        assert sum(e.content == 'recovered' for e in a.memory.knowledge) == 1
    else:
        assert result.context_for_action == 'recovered'


def test_unknown_tool_is_not_misreported_as_missing_think():
    a = make(response(call('code_run', {}, 'unknown')), done(),
             receipt_only_continuation=True)
    result = run(a)
    receipt = receipts(a.llm.calls[1])[-1]
    assert receipt['error'].startswith('unsupported tool; available tools:')
    assert 'think' in receipt['error'] and 'memory_read' in receipt['error']
    assert not result.operations[0].success and not result.should_inject
    assert not a.memory.knowledge


@pytest.mark.parametrize('args', [{}, {'thought': ''}, {'thought': '  '},
                                 {'thought': None}, {'thought': 42},
                                 {'thought': 'x', 'extra': True}])
def test_invalid_thought_revokes_previous_authorization(args):
    a = make(think(ident='prior'), response(call('think', args, 'bad')),
             add('must not save'), think(ident='good'), done())
    result = run(a)
    assert [op.success for op in result.operations] == [True, False, False, True]
    assert not a.memory.knowledge and not result.should_inject
    assert names(a.llm.calls[2]) == {'memory_read', 'think'}


@pytest.mark.parametrize('first,second', [
    ('think', 'memory_read'), ('think', 'memory_add'), ('think', 'send_reminder'),
    ('think', 'think'), ('memory_add', 'memory_read'), ('send_reminder', 'memory_read'),
    ('memory_add', 'send_reminder'), ('memory_add', 'memory_add'),
    ('send_reminder', 'send_reminder'), ('memory_add', 'unknown'),
])
@pytest.mark.parametrize('ready', [False, True])
@pytest.mark.parametrize('reverse', [False, True])
def test_buffered_action_mixed_batch_is_wholly_rejected(first, second, ready, reverse):
    prefix = [think(ident='initial')] if ready else []
    args = {'think': {'thought': 'mixed'}, 'memory_read': {'bank_id': 'knowledge'},
            'memory_add': {'content': 'must not save'},
            'send_reminder': {'content': 'must not send'}, 'unknown': {}}
    batch = [call(first, args[first], 'first'), call(second, args[second], 'second')]
    if reverse:
        batch.reverse()
    a = make(*prefix, response(*batch), add('still not authorized', 'blocked'),
             think(ident='fresh'), add('authorized', 'good'), done())
    result = run(a)
    rejected = result.operations[len(prefix):len(prefix) + 3]
    assert all(not op.success for op in rejected)
    next_history = a.llm.calls[len(prefix) + 1]['message_history']
    tool_rows = [row for row in next_history if row['role'] == 'tool'][-2:]
    assert [row['tool_call_id'] for row in tool_rows] == [tc['id'] for tc in batch]
    assert all(not json.loads(row['content'])['success'] for row in tool_rows)
    assert not result.should_inject
    assert [entry.content for entry in a.memory.knowledge] == ['authorized']
    assert names(a.llm.calls[len(prefix) + 1]) == {'memory_read', 'think'}


@pytest.mark.parametrize('first', ['memory_add', 'send_reminder'])
@pytest.mark.parametrize('second', ['memory_add', 'send_reminder'])
def test_successful_action_consumes_authorization_for_either_next_action(first, second):
    a = make(think(), response(call(first, {'content': 'first'}, 'first')),
             response(call(second, {'content': 'blocked'}, 'blocked')),
             think(ident='again'), response(call(second, {'content': 'second'}, 'second')), done())
    result = run(a)
    assert [op.success for op in result.operations] == [True, True, False, True, True]
    assert 'blocked' not in str(a.memory.to_dict())
    assert 'blocked' not in (result.context_for_action or '')


@pytest.mark.parametrize('interrupt', [read(),
    response(call('memory_read', {}, 'bad')),
    response(call('unknown', {}, 'bad')),
    response(call('memory_add', {}, 'bad')),
    response(call('send_reminder', {}, 'bad'))])
def test_new_read_or_failed_operation_requires_another_think(interrupt):
    a = make(think(), interrupt, add('must not save'), think(ident='again'), add('safe', 'safe'), done())
    result = run(a)
    assert not result.operations[2].success
    assert [entry.content for entry in a.memory.knowledge] == ['safe']
    assert not result.should_inject


def test_next_wake_does_not_reuse_unused_think_authorization():
    a = make(think('old note'), done(), add('must not save', 'early'),
             think('new note', 't2'), add('new material', 'new'), done())
    run(a)
    second = run(a, trajectory='New observations', step=4)
    assert names(a.llm.calls[2]) == {'memory_read', 'think'}
    assert not second.operations[0].success and not second.should_inject
    assert 'old note' in str(a.llm.calls[2]['message_history'])
    assert [entry.content for entry in a.memory.knowledge] == ['new material']


def test_original_manager_does_not_gain_think_or_new_completion_gate():
    a = Agent(llm=Script(think(), done()))
    result = run(a)
    assert not result.operations[0].success and not result.should_inject
    assert len(a.llm.calls) == 2
    assert names(a.llm.calls[0]) == {'memory_read', 'memory_add', 'send_reminder'}
    assert all(req['system'] == REMINDER_TOOL_SYSTEM for req in a.llm.calls)


def test_round_limit_fails_before_another_call_without_delivering_queue():
    a = make(read(), think(), remind('queued only'), read('again'), done(),
             max_wake_rounds=4)
    with pytest.raises(PMAPhaseError):
        run(a)
    assert len(a.llm.calls) == 4
    assert a._recorded_reminders == ['queued only']
    assert not any(row['wake_completed'] for row in a._unified_rounds)


def test_repeated_invalid_think_hits_existing_error_recovery_limit():
    a = make(read(), *(response(call('think', {}, f'bad-{i}')) for i in range(3)))
    with pytest.raises(PMAPhaseError):
        run(a)
    assert len(a.llm.calls) == 4 and not a.memory.knowledge


def test_empty_text_still_hits_existing_decision_recovery_limit():
    a = make(done(''), done(''))
    with pytest.raises(PMAPhaseError):
        run(a)
    assert len(a.llm.calls) == 2 and not a.memory.knowledge


def test_think_does_not_replace_existing_save_explanation_guidance():
    from memory_agent.memory.read_context_predictive_memory_agent import PUBLIC_FORECAST_REMINDER
    a = make(read(), think(), add(content=''), think(ident='later'), done())
    run(a)
    assert a.llm.calls[3]['system'] == THINK_REMINDER_SYSTEM + '\n\n' + PUBLIC_FORECAST_REMINDER
    assert a.llm.calls[4]['system'] == a.llm.calls[3]['system']


def test_cancellation_after_think_is_not_normal_completion():
    a = make(read(), think(), asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        run(a)
    assert not a._recorded_reminders
    assert not any(row['wake_completed'] for row in a._unified_rounds)


@pytest.mark.parametrize('provider', ['anthropic', 'openai'])
def test_native_thought_and_receipts_survive_provider_and_audit(provider, monkeypatch, tmp_path):
    monkeypatch.setenv('LITELLM_LOCAL_MODEL_COST_MAP', 'True')
    from test_predictive_visible_basis import install, provider_llm, rows
    note = 'Working note: an earlier observation may still matter. 中文'
    llm, wire = provider_llm(provider, [
        {'text': 'Read.', 'calls': [('r', 'memory_read', {'bank_id': 'knowledge'})]},
        {'text': '', 'calls': [('t', 'think', {'thought': note})]},
        {'text': 'Selected material.', 'calls': [('a', 'memory_add', {'content': 'saved fact'})]},
        {'text': 'Finished.'},
        {'text': '', 'calls': [('r2', 'memory_read', {'bank_id': 'knowledge'})]},
        {'text': '', 'calls': [('t2', 'think', {'thought': 'A new wake needs a new note.'})]},
        {'text': 'Selected more material.', 'calls': [('a2', 'memory_add', {'content': 'second fact'})]},
        {'text': 'No further material.'}], monkeypatch)
    a = Agent(llm=llm, think_buffer=True)
    install(a, tmp_path)
    result = run(a)
    second = run(a, trajectory='Next observations.', step=4)
    assert len(wire) == 8 and not result.should_inject and not second.should_inject
    assert {tool['name'] for tool in wire[4]['tools']} == {'memory_read', 'think'}
    for index in (2, 4):  # Retained across calls despite the action permit being consumed.
        if provider == 'anthropic':
            blocks = [b for m in wire[index]['messages'] for b in m['content']]
            thought = next(b['input'] for b in blocks if b.get('name') == 'think')
        else:
            thought = json.loads(next(item['arguments'] for item in wire[index]['input']
                                      if item.get('name') == 'think'))
        assert thought == {'thought': note}
    assert [entry.content for entry in a.memory.knowledge] == ['saved fact', 'second fact']
    tool_rows = rows(tmp_path, 'memory_tool_results.jsonl')
    thought_receipt = tool_rows[1]['tool_results'][0]
    assert thought_receipt['tool_use_id'] == 't'
    assert json.loads(thought_receipt['content'])['success']
    recorded = rows(tmp_path, 'memory_response.jsonl')[1]['tool_calls'][0]
    arguments = recorded['arguments']
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    assert recorded['name'] == 'think' and arguments == {'thought': note}
    assert [row['outcome'] for row in rows(tmp_path, 'memory_cycle.jsonl')] == ['wake_no_tool'] * 2
