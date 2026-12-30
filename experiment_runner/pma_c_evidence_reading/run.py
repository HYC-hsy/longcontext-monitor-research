"""Validate all cuts offline or run one isolated manager session in a fresh process."""
import argparse
import asyncio
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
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
    _ATTENTION, _COMPARISON, _BANK_READ, _EXPLORE_READ,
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
    a.set_phase1_context(task=cut['task'], trajectory='')
    a.pin_assignment()
    check(digest(a._task_anchor['content'][0]['text']), spec['anchor'], 'assignment')
    return a, [(spec['wake'], cut['task'], cut['trajectory'])]


def preflight():
    from collections import Counter
    if not shutil.which('rg'):
        raise RuntimeError('Add ripgrep (rg) to PATH before starting the replay.')
    print(subprocess.check_output(['rg', '--version'], text=True).splitlines()[0])
    check(set(PLAN['arms']), {'C', 'C1', 'C2', 'C3'}, 'conditions')
    check(len(SESSIONS), 72, 'sessions')
    check(Counter((r['case'], r['arm']) for r in SESSIONS),
          Counter({(k, a): 3 for k in PLAN['cases'] for a in PLAN['arms']}), 'balance')
    for case in PLAN['cases']:
        for arm in PLAN['arms']:
            positions = {i % 4 for i, r in enumerate(SESSIONS) if r['case'] == case and r['arm'] == arm}
            check(len(positions), 3, 'vary position at each cut')
    baseline_tools = {}
    for n, row in enumerate(SESSIONS, 1):
        check(int(row['session']), n, 'sequence')
        with TemporaryDirectory() as temp:
            agent, steps = prepare(row, None, Path(temp))
            wake, task, trajectory = steps[0]
            spec = PLAN['cases'][row['case']]
            agent.set_phase1_context(task=task, trajectory=trajectory)
            check(digest(agent._build_phase1_prompt('', wake)), spec['prompt'], 'visible work')
            arm = row['arm']
            explore = arm in ('C2', 'C3')
            lookup = {'source': 'knowledge.md'} if explore else {'bank_id': 'knowledge'}
            check(digest(agent._read_content(lookup)), spec['read'], 'full bank')
            system = agent._note_system
            check(system.count(_COMPARISON), int(arm in ('C1', 'C3')), 'comparison')
            check(system.count(_EXPLORE_READ), int(explore), 'read instructions')
            normalized = system.replace(_COMPARISON, _ATTENTION).replace(_EXPLORE_READ, _BANK_READ)
            check(digest(normalized), spec['baseline'], 'baseline system')
            tools = {t['function']['name']: t for t in agent.get_tools_schema()}
            check(set(tools), {'memory_read', 'think', 'memory_add', 'send_reminder'}, 'manager tools')
            check(tools, baseline_tools.setdefault(explore, tools), 'consistent tool definitions')
            if explore:
                if row['repeat'] == '1':
                    result = agent._read_content({'keyword': 'csv'})
                    check('[knowledge.md]' in result and '[task]' in result, True, 'cross-source lookup')
                    check('1: ' in agent._read_content({'source': 'task', 'count': 1}), True, 'range')
            else:
                initial = [tools['memory_read'], tools['think']]
                check(digest(json.dumps(initial, sort_keys=True)), spec['tools'], 'baseline tools')
    before, after = baseline_tools[False], baseline_tools[True]
    check({k for k in before if before[k] != after[k]}, {'memory_read'}, 'tool difference')
    print('OK: 6 cuts, 4 arms, 72 sessions. No requests sent.')


async def run(number, profile_path, private):
    from manager_llm import ClaudeManagerLLM
    from worker_main import install_http_wire_audit, install_transport_audit

    if private.resolve().is_relative_to(ROOT):
        raise ValueError('Use a private output directory outside the checkout.')
    row = SESSIONS[number-1]
    check(int(row['session']), number, 'session')
    if not shutil.which('rg'):
        raise RuntimeError('Run --check with ripgrep on PATH first.')
    _, profile = load_profile(profile_path.read_bytes(), READ_CONTEXT)
    check((profile['model'], profile['temperature'], continuation_mode(profile, READ_CONTEXT),
           'observation' in profile), ('claude-opus-5-5', 1, 'receipt_only', False), 'manager profile')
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
    spec = PLAN['cases'][row['case']]
    check(digest(calls[0]['prompt']), spec['prompt'], 'initial prompt')
    check(len(calls[0]['message_history']), 1, 'only original assignment')
    check(digest(calls[0]['message_history'][0]['content'][0]['text']), spec['anchor'], 'assignment')
    systems = {agent._note_system, agent._note_system + '\n\n' + PUBLIC_FORECAST_REMINDER}
    check(all(r['system'] in systems for r in calls), True, 'manager system')
    available = {t['function']['name']: t for t in agent.get_tools_schema()}
    for request in calls:
        names = [t['function']['name'] for t in request['tools']]
        check(set(names) in ({'memory_read', 'think'}, set(available)), True, 'available tools')
        check(request['tools'], [available[n] for n in names], 'tool definitions')
    result = dict(session=number, schedule=PLAN['schedule'], calls=len(calls), attempts=len(wires),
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
        preflight()
    elif args.profile and args.private:
        asyncio.run(run(args.session, args.profile, args.private))
    else:
        parser.error('--session needs --profile and --private')
