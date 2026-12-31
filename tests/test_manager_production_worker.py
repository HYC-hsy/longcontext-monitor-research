"""Actual worker, spool and delivery lifecycle; synthetic manager, no provider."""
import asyncio
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from event_spool import EventClient
from pma_model_profile import READ_CONTEXT
from test_manager_temperature import profile
from test_predictive_tool_recovery import block_network  # noqa: F401
from worker_main import serve


def run_worker(tmp_path, monkeypatch, save, options, expected_deliveries):
    pinned = options.get('start') == 'pinned'
    document = options.get('select_material')
    requests, responses = tmp_path / 'spool' / 'requests', tmp_path / 'spool' / 'responses'
    requests.mkdir(parents=True)
    responses.mkdir()
    private = tmp_path / 'private'
    profile_path = tmp_path / 'synthetic-profile.json'
    encoded = json.dumps({'pma_model': profile(**({'observation': options} if options else {}))}).encode()
    profile_path.write_bytes(encoded)
    monkeypatch.setenv('PMA_MEMORY_PROFILE_FILE', str(profile_path))
    monkeypatch.setenv('PMA_MEMORY_PROFILE_SHA256', hashlib.sha256(encoded).hexdigest())
    args = SimpleNamespace(run_id='synthetic', task_id='synthetic', private_root=str(private),
        requests=str(requests), responses=str(responses), deadline_epoch=time.time()+30,
        research_candidate=READ_CONTEXT, pma_batch_rounds=4, fake_memory=True,
        fake_memory_update=save)

    async def exercise():
        monkeypatch.setattr(asyncio.get_running_loop(), 'add_signal_handler', lambda *a: None)
        worker = asyncio.create_task(serve(args))
        client = EventClient(requests, responses, args.run_id, args.task_id,
                             deadline_monotonic=time.monotonic()+25,
                             worker_exit=private/'worker_exit.json')
        async def exchange(kind, **fields):
            return await asyncio.to_thread(client.exchange, kind, **fields)
        try:
            for _ in range(500):
                if (private/'worker_ready.json').exists():
                    break
                if worker.done():
                    await worker
                await asyncio.sleep(.01)
            else:
                pytest.fail('Worker did not become ready')
            expected_file = 'knowledge.md' if document else 'memory.json'
            knowledge = responses/'knowledge'
            assert [p.name for p in knowledge.iterdir()] == [expected_file]
            if document:
                assert (knowledge/expected_file).read_bytes() == b''
            else:
                assert json.loads((knowledge/expected_file).read_text())['knowledge'] == []
            start = await exchange('task_start', initial_user_content='Synthetic original task',
                                   trajectory_schema='public-task-trajectory-v1')
            assert start['triggered'] == (not pinned)
            assert start.get('observation', {}) == options
            for i in range(1, 6):
                delivery = await exchange('before_actor_call', actor_attempt=i)
                expected = i in expected_deliveries
                assert (delivery['status'] == 'reminder') == expected
                if expected:
                    body = ('### task Original assignment, lines 1-1\n> Synthetic original task'
                            if document else 'Synthetic public result remains available.')
                    assert delivery['reminder'].count(body) == 1
                    if options.get('reminder_drafts'):
                        assert 'superseded' not in delivery['reminder']
                        assert 'pending_reminders' not in delivery['reminder']
                    assert delivery['delivery'] == 'returned_not_confirmed_in_ga_request'
                step = await exchange('actor_step', actor_attempt=i, step_status='normal',
                    trajectory={'schema': 'public-task-trajectory-v1', 'round': i, 'events': [
                        {'event_id': f'{i}-input', 'sequence': 1, 'kind': 'input',
                         'payload': {'content': 'Synthetic input'}},
                        {'event_id': f'{i}-assistant', 'sequence': 2, 'kind': 'assistant',
                         'payload': {'content': 'Synthetic result', 'tool_call_ids': []}},
                        {'event_id': f'{i}-status', 'sequence': 3, 'kind': 'round_status',
                         'payload': {'status': 'normal'}}]})
                assert step['triggered'] == (i == 4)
            end = await exchange('task_end', terminal={'result': 'synthetic_complete'})
            assert end['status'] == 'saved' and end['unprocessed_tail_steps'] == 1
            await asyncio.wait_for(worker, 5)
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    asyncio.run(exercise())
    return private, responses


@pytest.mark.parametrize('save,options', [
    (False, {}), (True, {}), (True, {'start': 'brief'}),
    (True, {'start': 'pinned', 'source_view': True, 'independent_role': True}),
    *((True, {'source_view': True, 'independent_role': True, 'select_material': mode})
      for mode in ('quotes', 'mixed', 'brief')),
    *((True, {'source_view': True, 'independent_role': True, 'select_material': 'brief',
              'reminder_drafts': mode}) for mode in ('edit', 'review')),
    (True, {'commission': 'full'}),
    (True, {'work_view': True, 'commission': 'short'}),
    (True, {'work_view': True, 'commission': 'full', 'independent_role': True}),
])
def test_production_worker_reads_thinks_delivers_and_finalizes(tmp_path, monkeypatch, save, options):
    pinned = options.get('start') == 'pinned'
    document = options.get('select_material')
    wakes = 1 if pinned else 2
    private, responses = run_worker(tmp_path, monkeypatch, save, options, {5} if pinned else {1, 5})
    identity = json.loads((private/'archive/worker_environment.json').read_text())
    assert identity['schema'] == 'pma-worker-environment-v1'
    assert 'litellm' in identity['packages']
    ready = json.loads((private/'worker_ready.json').read_text())
    assert ready['manager_continuation_mode'] == 'receipt_only'
    cycle_path = next(private.rglob('memory_cycle.jsonl'))
    cycles = [json.loads(x) for x in cycle_path.read_text().splitlines()]
    assert len(cycles) == wakes
    payloads = [json.loads(line) for line in (cycle_path.parent/'memory_payload.jsonl').read_text().splitlines()]
    assert {p['cycle_step'] for p in payloads} == ({4} if pinned else {1, 4})
    assert all(('You manage its memory' in p['system']) == bool(options.get('independent_role'))
               for p in payloads)
    assert ('another agent' in payloads[0]['prompt']) == (options.get('start') == 'brief')
    first_batch = next(p for p in payloads if p['cycle_step'] == 4)
    assert 'Synthetic original task' in str(first_batch['message_history'][0])
    assert ('Context shown to Task' in first_batch['prompt']) == bool(options.get('source_view'))
    if options.get('work_view'):
        assert first_batch['prompt'].count('Agent output\n  Synthetic result') == 4
        assert 'Synthetic input' not in first_batch['prompt']
    if options.get('commission'):
        for p in payloads:
            user_input = json.dumps([p['prompt'], p['message_history']])
            assert user_input.count('## Your task as the information manager') == 1
        assert '## 1. Recognize' not in payloads[0]['prompt']
        assert ('## 1. Recognize' in first_batch['prompt']) == (options['commission'] == 'full')
    assert all(c['outcome'] == 'wake_no_tool' for c in cycles)
    receipts = [b for line in next(private.rglob('memory_tool_results.jsonl')).read_text().splitlines()
                for b in json.loads(line)['tool_results']]
    ops = [json.loads(b['content']) for b in receipts]
    drafts = options.get('reminder_drafts')
    expected = ['read', 'think', 'draft_reminder' if drafts else 'send_reminder'] + (['think', 'add'] if save else [])
    assert [o['action'] for o in ops] == expected * wakes
    assert all(o['success'] for o in ops)
    assert all(o['status'] == 'recorded' and o['delivered'] is False
               for o in ops if o['action'] == 'send_reminder')
    if drafts:
        for op in ops:
            if op['action'] == 'draft_reminder':
                assert not op['delivered'] and [d['id'] for d in op['pending_reminders']] == [1]
            if op['action'] == 'add':
                assert ('pending_reminders' in op) == ('saved_content' in op) == (drafts == 'review')
    if document:
        assert '[r1s1] Task statement (total_lines=1)\n1: Synthetic result' in first_batch['prompt']
        path = responses/'knowledge'/'knowledge.md'
        assert path.read_bytes() == (cycle_path.parent/'knowledge.md').read_bytes()
        entries = json.loads((cycle_path.parent/'memory.json').read_text())['knowledge']
        assert len(entries) == wakes
        assert path.read_text() == ''.join(item['content'] + '\n\n' for item in entries)
        assert '2: > Synthetic original task' in [o['content'] for o in ops if o['action']=='read'][-1]
    else:
        visible = json.loads((responses/'knowledge'/'memory.json').read_text())
        assert len(visible['knowledge']) == (wakes if save else 0)


def test_worker_survives_rejected_writes_and_delivers_only_next_wake(tmp_path, monkeypatch):
    import worker_main
    from test_predictive_memory_read import Script, receipts
    from test_remind_first_loop import read, add, done
    from test_reminder_tool_loop import remind
    from test_think_buffer import think

    original = '{{file:task:1:1}}'
    saved = '{{file:knowledge.md:2:2}}'
    script = Script(
        read(), think(), add(original), think(ident='t2'), remind(original),
        think(ident='t3'), add('{{file:r1s3:142:157}}', 'stale'), add(saved, 'no-think'),
        think(ident='t4'), add(saved, 'forbidden'),
        read('next'), think(ident='t5'), remind(saved, 'valid'), done())
    audit = worker_main.install_transport_audit

    def install(agent, archive):
        agent._memory_llm.call = script.call
        return audit(agent, archive)

    monkeypatch.setattr(worker_main, 'install_transport_audit', install)
    options = {'source_view': True, 'independent_role': True, 'select_material': 'quotes'}
    private, responses = run_worker(tmp_path, monkeypatch, True, options, {5})
    assert json.loads((private/'worker_exit.json').read_text())['task_end_saved']
    cycles = (private/'archive/memory_cycle.jsonl').read_text().splitlines()
    assert [json.loads(line)['outcome'] for line in cycles] == [
        'wake_tool_recovery_exhausted', 'wake_no_tool']
    assert len(script.calls) == 14
    assert 'knowledge.md' in receipts(script.calls[10])[-1]['error']
    assert 'Synthetic original task' in receipts(script.calls[11])[-1]['content']
    assert (responses/'knowledge/knowledge.md').read_text().count('Synthetic original task') == 1


def test_worker_delivers_only_the_revision_and_honors_withdrawal(tmp_path, monkeypatch):
    import worker_main
    from test_predictive_memory_read import Script
    from test_remind_first_loop import done, read
    from test_reminder_drafts import draft, ONE
    from test_think_buffer import think

    script = Script(
        read(), think(), draft('first', ONE + ' superseded'), draft('edit', ONE, id=1), done(),
        read('next'), think(ident='t2'), draft('second'), draft('withdraw', '', id=1), done())
    audit = worker_main.install_transport_audit

    def install(agent, archive):
        agent._memory_llm.call = script.call
        return audit(agent, archive)

    monkeypatch.setattr(worker_main, 'install_transport_audit', install)
    options = dict(source_view=True, independent_role=True, select_material='brief', reminder_drafts='review')
    _, responses = run_worker(tmp_path, monkeypatch, False, options, {1})
    assert len(script.calls) == 10
    assert (responses/'knowledge/knowledge.md').read_bytes() == b''
