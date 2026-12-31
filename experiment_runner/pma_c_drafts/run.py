"""Validate all cuts offline or run one isolated manager session in a fresh process."""
import argparse
import asyncio
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGE = ROOT / 'method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013'
VENDOR = STAGE / 'vendor/pma_89e5c0d'
sys.path[:0] = [str(ROOT), str(STAGE), str(VENDOR/'src'), str(VENDOR/'external/harbor/src')]
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'

from experiment_runner.pma_observation_study_20261228.replay import check, digest, run_steps
from memory_agent.memory.reminder_tool_memory_agent import (
    PUBLIC_FORECAST_REMINDER, ReminderToolMemoryAgent,
)
from memory_agent.memory.universal_memory import MemoryEntry
from pma_model_profile import READ_CONTEXT, continuation_mode, load_profile, observation_settings, observer_kwargs
from task_knowledge_file import MarkdownBank

PLAN = json.loads((HERE/'plan.json').read_text(encoding='utf-8'))
text = (HERE/'sessions.csv').read_text(encoding='utf-8')
check(digest(text), PLAN['schedule'], 'session order')
SESSIONS = list(csv.DictReader(text.splitlines()))


def prepare(row, llm, directory):
    key = row['case']
    spec = PLAN['cases'][key]
    with ZipFile(HERE/'cuts.zip') as source:
        payload = source.read(key + '.json')
    check(sha256(payload).hexdigest(), spec['sha256'], key)
    cut = json.loads(payload)
    opts = dict(source_view=True, independent_role=True, select_material='brief', **PLAN['arms'][row['arm']])
    observation_settings({'observation': opts}, READ_CONTEXT)
    bank = MarkdownBank(directory, initial=[MemoryEntry(i, s) for i, s in cut['bank']])
    check(len(bank), spec['entries'], 'initial entries')
    a = ReminderToolMemoryAgent(llm=llm, memory=bank, think_buffer=True,
                                receipt_only_continuation=True, **observer_kwargs(opts))
    systems = PLAN['systems']['C' if row['arm'] == 'C' else 'drafts']
    check([digest(a._note_system), digest(a._note_system + '\n\n' + PUBLIC_FORECAST_REMINDER)],
          systems, 'base and conditional systems')
    a.set_phase1_context(task=cut['task'], trajectory='')
    a.pin_assignment()
    check(digest(a._task_anchor['content'][0]['text']), spec['anchor'], 'assignment')
    if row['fixture']:
        fixture = PLAN['fixtures'][row['fixture']]
        check(fixture['case'], key, 'draft cut')
        start_with_drafts(a, fixture)
    return a, [(spec['wake'], cut['task'], cut['trajectory'])]


def fixture_steps(spec):
    read = ('memory_read', {'bank_id': 'knowledge'})
    yield read
    for draft in spec['drafts']:
        yield 'think', {'thought': 'Select passages for a reminder.'}
        yield 'draft_reminder', {'content': draft['content']}
    event = spec['event']
    if event['name'] == 'memory_read':
        yield read
    else:
        yield 'think', {'thought': 'Select passages to save.'}
        yield 'memory_add', {'content': event['content']}


def start_with_drafts(agent, spec):
    """Replay tool inputs locally through the normal loop. The adapter sees only the suffix."""
    steps = iter(enumerate(fixture_steps(spec), 1))
    adapter = agent.llm

    async def next_call(**request):
        step = next(steps, None)
        if step:
            i, (name, args) = step
            call = dict(id=f'toolu_{i:04d}', function=dict(name=name, arguments=args))
            return SimpleNamespace(content='', tool_calls=[call])
        ops = agent._phase1_operations
        check(all(op.success for op in ops), True, 'prefix tools')
        check([digest(op.content) for op in ops if op.action == 'draft_reminder'],
              [d['expanded'] for d in spec['drafts']], 'archived reminder text')
        if spec['event']['name'] == 'memory_add':
            check(digest(ops[-1].content), spec['event']['expanded'], 'archived save')
        agent.llm = adapter
        return await adapter.call(**request)

    agent.llm = SimpleNamespace(call=next_call)


def fingerprint(request):
    fields = {k: request[k] for k in ('prompt', 'system', 'tools', 'message_history')}
    return digest(json.dumps(fields, sort_keys=True, ensure_ascii=False))


async def probe(row):
    """Get the first would-be model input without a provider or credentials."""
    captured = []

    async def capture(**request):
        captured.append(request)
        return SimpleNamespace(content='Done.', tool_calls=[])

    with TemporaryDirectory() as temp:
        agent, steps = prepare(row, SimpleNamespace(call=capture), Path(temp))
        wake, task, trajectory = steps[0]
        spec = PLAN['cases'][row['case']]
        agent.set_phase1_context(task=task, trajectory=trajectory)
        check(digest(agent._build_phase1_prompt('', wake)), spec['prompt'], 'visible work')
        check(digest(agent._format_memory_bank()), spec['read'], 'full bank')
        if row['arm'] == 'C':
            check(digest(agent._note_system), spec['baseline'], 'original C system')
        await run_steps(agent, steps, Path(temp))
        request, = captured
        if not row['fixture']:
            check(digest(json.dumps(request['tools'], sort_keys=True)), spec['tools'], 'initial tools')
            check(digest(request['prompt']), spec['prompt'], 'initial prompt')
            check(len(request['message_history']), 1, 'assignment only')
        return request


async def preflight():
    from collections import Counter
    check(sha256((HERE/'cuts.zip').read_bytes()).hexdigest(), PLAN['cuts_sha256'], 'source ZIP')
    check(PLAN['arms'], {'C': {}, 'A': {'reminder_drafts': 'edit'},
                         'B': {'reminder_drafts': 'review'}}, 'conditions')
    check([int(row['session']) for row in SESSIONS], list(range(1, 97)), 'sequence')
    groups = [(k, '', 'CAB') for k in PLAN['cases']]
    groups += [(v['case'], k, 'AB') for k, v in PLAN['fixtures'].items()]
    expected = Counter((k, f, str(r), a) for k, f, arms in groups for r in (1, 2, 3) for a in arms)
    check(Counter((s['case'], s['fixture'], s['repeat'], s['arm']) for s in SESSIONS), expected, 'balance')
    for case, fixture, arms in groups:
        requests = {a: await probe(dict(case=case, fixture=fixture, arm=a)) for a in arms}
        if fixture:
            history = requests['B']['message_history']
            last = json.loads(history[-1]['content'])
            drafts = last.pop('pending_reminders')
            original = PLAN['fixtures'][fixture]['drafts']
            check([(d['id'], digest(d['content'])) for d in drafts],
                  [(i, d['expanded']) for i, d in enumerate(original, 1)], 'current preview')
            if last['action'] == 'add':
                check(digest(last.pop('saved_content')), PLAN['fixtures'][fixture]['event']['expanded'], 'save preview')
            history[-1]['content'] = json.dumps(last, ensure_ascii=False)
        check(fingerprint(requests['A']), fingerprint(requests['B']), 'only receipt may differ')
    print('OK: 6 cuts, 7 draft fixtures, 42 paired-arm sessions + 54 natural sessions. No requests sent.')


async def run(number, profile_path, private):
    from manager_llm import ClaudeManagerLLM
    from worker_main import install_http_wire_audit, install_transport_audit

    if private.resolve().is_relative_to(ROOT):
        raise ValueError('Use a private output directory outside the checkout.')
    row = SESSIONS[number-1]
    check(int(row['session']), number, 'session')
    _, profile = load_profile(profile_path.read_bytes(), READ_CONTEXT)
    check((profile['model'], profile['temperature'], continuation_mode(profile, READ_CONTEXT),
           'observation' in profile), ('claude-opus-5-5', 1, 'receipt_only', False), 'manager profile')
    expected = fingerprint(await probe(row))
    llm = ClaudeManagerLLM(profile, temperature=1, explicit_temperature=True, continuation_mode='receipt_only')
    out = private / f'{number:03d}'
    out.mkdir(parents=True, exist_ok=False)
    agent, steps = prepare(row, llm, out)
    host = SimpleNamespace(_memory_llm=llm, _memory_agent=agent, _research_candidate=READ_CONTEXT)
    install_http_wire_audit(out, install_transport_audit(host, out))
    await run_steps(agent, steps, out)

    def logs(kind):
        return list(map(json.loads, (out/f'memory_{kind}.jsonl').read_text(encoding='utf-8').splitlines()))

    calls = logs('payload')
    wires = [r for r in logs('http_wire') if r['route_kind'] == 'anthropic_messages']
    check({r['call_sequence'] for r in wires}, {r['call_sequence'] for r in calls}, 'wire coverage')
    check(all(r['request_check_status'] == 'matched' for r in wires), True, 'wire integrity')
    check(fingerprint(calls[0]), expected, 'first model input')
    systems = {agent._note_system, agent._note_system + '\n\n' + PUBLIC_FORECAST_REMINDER}
    check(all(r['system'] in systems for r in calls), True, 'manager system')
    for request in calls:
        names = {t['function']['name'] for t in request['tools']}
        schemas = agent.get_tools_schema(edits_only='memory_add' not in names)
        available = {t['function']['name'] for t in schemas}
        allowed = [{'memory_read', 'think'}, available]
        if row['arm'] != 'C':
            allowed.append({'memory_read', 'think', 'draft_reminder'})
        check(names in allowed, True, 'available tools')
        check(request['tools'], [t for t in schemas if t['function']['name'] in names], 'tool definitions')
    fixture_calls = len(list(fixture_steps(PLAN['fixtures'][row['fixture']]))) if row['fixture'] else 0
    expected_calls = [0] * fixture_calls + list(range(1, len(calls) + 1))
    check([r['call_sequence'] for r in logs('tool_results')], expected_calls, 'tool receipt order')
    check(len(expected_calls), len(agent._unified_rounds), 'prefix and provider counts')
    result = dict(session=number, schedule=PLAN['schedule'], prefix=fixture_calls,
                  first_request=expected, calls=len(calls), attempts=len(wires),
                  elapsed_s=wires[-1]['ended_epoch'] - wires[0]['started_epoch'])
    (out/'complete.json').write_text(json.dumps(result), encoding='utf-8')
    print(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--session', type=int, choices=range(1, len(SESSIONS)+1))
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--private', type=Path)
    args = parser.parse_args()
    if args.check:
        asyncio.run(preflight())
    elif args.profile and args.private:
        asyncio.run(run(args.session, args.profile, args.private))
    else:
        parser.error('--session needs --profile and --private')
