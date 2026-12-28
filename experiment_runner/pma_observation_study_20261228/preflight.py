"""Run the session adapter on synthetic replies and a local HTTP mock. No model."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'
import httpx
from harbor.llms import lite_llm
from launch import writer_snapshot
from memory_agent.memory import reminder_tool_memory_agent as module
from observer_view import projector
from litellm.llms.anthropic.chat.transformation import AnthropicConfig
from replay import PLAN, SESSIONS, check, expected_system, load, one, session, source_group, study

PROFILE = dict(provider='anthropic', api_mode='messages', model='claude-opus-5-5',
    apibase='https://example.invalid', apikey='synthetic', max_tokens=8192, temperature=1,
    reasoning_effort='high', thinking_type='adaptive', max_retries=0, read_timeout=60)


def script(wakes, buffered):
    for step in wakes:
        yield 'memory_read', {'bank_id': 'knowledge'}
        if step != 1:
            if buffered:
                yield 'think', {'thought': 'Isolated.'}
            yield 'send_reminder', {'content': 'Isolated.'}
        if buffered:
            yield 'think', {'thought': 'Test entry.'}
        yield 'memory_add', {'content': 'Test entry.'}
        yield None, None


def read(directory, name):
    with (directory / (name+'.jsonl')).open(encoding='utf-8') as f:
        return list(map(json.loads, f))


def mock_writer(root, row, inputs):
    ref = int(row['carry_from'])
    writer = session(ref)
    directory = root / str(ref).zfill(3)
    directory.mkdir()
    bank = inputs[writer['case']][3]
    with (directory/'wakes.jsonl').open('w', encoding='utf-8') as stream:
        for index, step in enumerate(writer['wakes'].split('+')):
            after = bank + [(f'fixture{index+1}', f'Example from W{step}')]
            record = dict(wake=int(step), before=bank, after=after, outcome='wake_no_tool', delivered=False)
            print(json.dumps(record), file=stream)
            bank = after
    saved = dict(session=ref, schedule=PLAN['sessions_sha256'], bank=bank)
    (directory/'complete.json').write_text(json.dumps(saved), encoding='utf-8')
    completed = writer_snapshot(root, row)
    check(completed[ref][-1][0], 'fixture1', 'only the first snapshot')
    return completed


async def test_session(directory, number, logdir, inputs):
    row = session(number)
    old = row['stage'] == 'notes'
    key, arm = row['case'], row['arm']
    options = {} if old else PLAN['options'][arm]
    expected = expected_system(row)
    steps = list(map(int, row['wakes'].split('+')))
    replies = list(script(steps, expected.get('think_buffer', True)))
    sent = []

    async def complete(**kwargs):
        check(kwargs['thinking'], {'type': 'adaptive'}, 'thinking')
        check(kwargs['output_config'], {'effort': 'high'}, 'effort')
        check(kwargs['temperature'], 1, 'temperature')
        api = AnthropicConfig()
        tools, _ = api._map_tools(deepcopy(kwargs['tools']))
        body = api.transform_request(model=PROFILE['model'], messages=deepcopy(kwargs['messages']),
            optional_params={'max_tokens': kwargs['max_tokens'], 'tools': tools,
                             'thinking': kwargs['thinking']}, litellm_params={}, headers={})
        body.update(output_config=kwargs['output_config'], temperature=kwargs['temperature'])
        mock = httpx.MockTransport(lambda _: httpx.Response(200, json={}))
        async with httpx.AsyncClient(transport=mock, trust_env=False) as client:
            await client.post('https://example.invalid/v1/messages', json=body)
        name, args = replies[len(sent)]
        sent.append(name)
        msg = {'content': 'Finished.'}
        if name:
            msg = {'content': '', 'tool_calls': [{'id': f'id-{len(sent)}', 'type': 'function',
                   'function': {'name': name, 'arguments': json.dumps(args)}}]}
        return {'choices': [{'message': msg, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 1, 'completion_tokens': 1}}

    completed = {}
    if row['carry_from']:
        ref = int(row['carry_from'])
        with tempfile.TemporaryDirectory() as mock_root:
            completed = mock_writer(Path(mock_root), row, inputs)
    with patch.object(lite_llm.litellm, 'acompletion', complete), \
            patch.object(httpx.AsyncClient, 'send', httpx.AsyncClient.send):
        final = await one(PROFILE, number, directory, completed, logdir)

    results = read(logdir, 'wakes')
    check([r['wake'] for r in results], steps, 'wake numbers')
    check({r['outcome'] for r in results}, {'wake_no_tool'}, 'wake completion')
    check([r['reminder'] for r in results], [None if w==1 else 'Isolated.' for w in steps], 'notes')
    check(all(r['delivered'] is False for r in results), True, 'isolation')
    check([list(x) for x in final], results[-1]['after'], 'final')
    if len(steps)==2:
        check(results[0]['after'], results[1]['before'], 'continuous bank')
    if row['stage']=='start':
        check(results[0]['before'], [], 'fresh bank')
    if row['carry_from']:
        check(results[0]['before'], completed[ref], 'handoff')
    if row['prefix_only']:
        check(results[0]['before'], list(map(list, inputs[row['prefix_only']][3])), 'prefix only')
    calls = read(logdir, 'memory_payload')
    check(len(calls), len(replies), 'tool loop')
    wire = read(logdir, 'memory_http_wire')
    check(len(wire), len(calls), 'mock outbound')
    check({q['actual_request']['system_sha256'] for q in wire},
          {expected['base'], expected['conditional']}, 'both systems')
    check(all(json.loads(t['content'])['success'] for r in read(logdir, 'memory_tool_results')
              for t in r['tool_results']), True, 'receipts')
    check([q['cycle_step'] for q in calls if q['prompt']], steps, 'initial prompts')
    for q in calls:
        w = q['cycle_step']
        mode = options.get('commission', 'none')
        tail = module.wake_commission(mode, w == 1) if mode != 'none' else ''
        messages = [m['content'][0]['text'] for m in q['message_history'] if m['role']=='user']
        if q['prompt']:
            messages.append(q['prompt'])
        active = [m for m in messages if '## Your task as the information manager' in m]
        check(len(active), int(bool(tail)), 'one active commission')
        if tail:
            check(active[0].endswith(tail), True, 'active text through tool calls')
        if q['prompt'] is None:
            check(q['message_history'][-1]['role'], 'tool', 'receipt-only')
            continue
        k = key[0]+'8' if w==8 else key
        original = '<task_description>\n' + inputs[k][0] + '\n</task_description>'
        if options.get('work_view'):
            original = "## Task agent's assignment\n\n" + original
        if options.get('start') == 'brief':
            original = module._ASSIGNMENT_BRIEF + '\n\n' + original
        if w==1:
            check(q['prompt'], original + tail, 'initial assignment')
        else:
            check(q['message_history'][0]['content'][0]['text'], original, 'anchor')
            shown = inputs[k][1] if old else inputs[k][1][projector(options)]
            header = "## Task agent's recent work\n\n" if options.get('work_view') else ''
            check(q['prompt'], header+'<task_trajectory>\n'+shown+'\n</task_trajectory>'+tail, 'visible input')
    return len(calls)


async def main(group, directory):
    inputs = study.load_cases(directory) if group in study.SYSTEMS else load(directory)
    count = wakes = calls = 0
    with tempfile.TemporaryDirectory() as tmp:
        for i, r in enumerate(SESSIONS, 1):
            if source_group(r) == group:
                calls += await test_session(directory, i, Path(tmp)/str(i), inputs)
                count += 1
                wakes += len(r['wakes'].split('+'))
    check(count, {'A':22, 'S':7, 'D':7, 'SD':7, 'new':135, 'TLR+S':17}[group], 'session count')
    print(group, count, 'sessions', wakes, 'wakes', calls, 'mock requests matched')


def offline(group, directory):
    loop = asyncio.new_event_loop()
    try:
        with patch.object(socket.socket, 'connect', side_effect=AssertionError('network disabled')):
            loop.run_until_complete(main(group, directory))
    finally:
        loop.close()
