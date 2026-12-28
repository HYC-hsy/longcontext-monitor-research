"""Entry for one explicitly requested session or one offline group. Run in a fresh process."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STAGE = Path('method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013')
VENDOR = STAGE / 'vendor/pma_89e5c0d'
sys.path.insert(0, str(ROOT))
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'

from replay import PLAN, SESSIONS, check, one, session, source_group


def bind(group, copies):
    source = ROOT if group=='new' else copies / group
    vendor = source / VENDOR / 'src'
    if not (vendor / 'memory_agent/memory/reminder_tool_memory_agent.py').is_file():
        raise FileNotFoundError(vendor)
    sys.path[:0] = [str(vendor), str(ROOT/VENDOR/'external/harbor/src'), str(ROOT/STAGE)]


def writer_snapshot(root, row):
    """Pass only the bank at the designated wake, even when the writer continued to W8."""
    ref = int(row['carry_from'])
    writer = session(ref)
    check(writer['case'], row['case'][0]+'1', 'writer task')
    source = root / f'{ref:03d}'
    saved = json.loads((source/'complete.json').read_text(encoding='utf-8'))
    check((saved['session'], saved['schedule']), (ref, PLAN['sessions_sha256']), 'writer')
    with (source/'wakes.jsonl').open(encoding='utf-8') as f:
        wakes = list(map(json.loads, f))
    check([w['wake'] for w in wakes], list(map(int, writer['wakes'].split('+'))), 'writer wakes')
    check(wakes[0]['wake'] + 12, int(row['wakes']), 'writer gap')
    for wake in wakes:
        check((wake['outcome'], wake['delivered']), ('wake_no_tool', False), 'writer completion')
        check(wake['after'][:len(wake['before'])], wake['before'], 'writer prefix')
    for earlier, later in zip(wakes, wakes[1:]):
        check(earlier['after'], later['before'], 'writer continuity')
    check(saved['bank'], wakes[-1]['after'], 'writer bank')
    return {ref: wakes[0]['after']}


def run(args):
    if args.check:
        bind(args.check, args.copies)
        import preflight
        preflight.offline(args.check, args.inputs)
        return
    if not args.private or not args.profile:
        raise ValueError('real sessions require a private output root and profile')
    number = args.run_session
    row = session(number)
    bind(source_group(row), args.copies)
    root = args.private.resolve()
    if root.is_relative_to(ROOT):
        raise ValueError('use a private output directory outside the repository')
    profile = json.loads(args.profile.read_text(encoding='utf-8'))['pma_model']
    logdir = root / f'{number:03d}'
    completed = writer_snapshot(root, row) if row['carry_from'] else {}
    final = asyncio.run(one(profile, number, args.inputs, completed, logdir))
    result = dict(session=number, schedule=PLAN['sessions_sha256'], bank=final)
    with (logdir/'complete.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False)
    print('Finished isolated session', number)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', choices=sorted({source_group(row) for row in SESSIONS}))
    mode.add_argument('--run-session', type=int, choices=range(1, len(SESSIONS)+1))
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--copies', type=Path, required=True)
    parser.add_argument('--private', type=Path)
    parser.add_argument('--profile', type=Path)
    run(parser.parse_args())
