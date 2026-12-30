"""Rebuild the six public cuts from the pinned source ZIP. No provider imports."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013')]

from experiment_runner.pma_note_study_20261228.study import check, digest
from material_selection import MaterialSelection
from observer_view import render


SOURCE = '6a600936ff639b9da24744db4265f1dc6b8d2f5e7855bccdb5ffa9dfa70e6871'
CUTS = {'financial': ('05_pma-3453d7fca79d48e4', [32, 40]),
        'rstan': ('04_pma-ba75497d8e77434f', [12, 20, 28, 36])}


def export(src, dst, task_name, run, wakes):
    def read(name):
        return src.read(run + '/' + name).decode('utf-8-sig')

    def rows(name):
        text = read('manager/' + name + '.jsonl').strip()
        return json.loads(text) if text.startswith('[') else list(map(json.loads, text.split('\n')))

    events = rows('received_events')
    task = events[0]['initial_user_content']
    work = [e['trajectory'] for e in events if e['kind'] == 'actor_step']
    notes = {r['actor_attempt']: r['reminder'] for r in json.loads(read('delivery.json')) if r['delivered']}
    calls = rows('memory_payload')
    results = {r['call_sequence']: [json.loads(b['content']) for b in r['tool_results']]
               for r in rows('memory_tool_results')}
    entries = {e['id']: e['content'] for e in json.loads(read('manager/memory.json'))['knowledge']}
    for w in wakes:
        name = f'{task_name}-W{w}'
        first = next(c for c in calls if c['cycle_step'] == w)
        cut = first['call_sequence']
        old = [[r['memory_id'], entries[r['memory_id']]] for i in range(1, cut)
               for r in results[i] if r['action'] == 'add' and r['success']]
        check(list(entries)[:len(old)], [e[0] for e in old], 'bank prefix')
        view = MaterialSelection('brief', history_lookup=True)
        task_text = view.begin(task, None)
        anchor = '<task_description>\n' + task_text + '\n</task_description>'
        check(first['message_history'], [{'role': 'user', 'content': [{'type': 'text', 'text': anchor}]}], name)
        for end in range(4, w+1, 4):
            batch = work[end-4:end]
            check([e['round'] for e in batch], list(range(end-3, end+1)), name)
            trajectory = render(batch, notes)
            if end == w:
                # Public path masking breaks equality of some duplicate arguments.
                # Restore only the duplicate marker, then verify the entire archived prompt.
                records = list(map(json.loads, trajectory.split('\n')))
                for record in records:
                    for action in record['payload'].get('selected_calls', []):
                        if '[PRIVATE_HOST_PATH]' in action['arguments']:
                            action['arguments'] = {'copy_of': 'Task tool_use input with this native_id'}
                trajectory = '\n'.join(json.dumps(e, sort_keys=True, ensure_ascii=False) for e in records)
            shown = view.begin(task, trajectory)
        check(first['prompt'], '<task_trajectory>\n' + shown + '\n</task_trajectory>', name)
        check((results[cut][0]['action'], results[cut][0]['success']), ('read', True), name)
        archived = results[cut][0]['content']
        restored = view.read(''.join(text + '\n\n' for _, text in old))
        # The public projection can mask a drive-like suffix plus the next line number.
        pattern = r'[a-z]:\n\d+:'.join(map(re.escape, archived.split('[PRIVATE_HOST_PATH]')))
        if restored != archived and not re.fullmatch(pattern, restored):
            raise ValueError(name + ' unaccounted read difference')
        data = dict(task=task, trajectory=trajectory, bank=old, history=view.history)
        body = json.dumps(data, ensure_ascii=False).encode()
        dst.writestr(ZipInfo(name + '.json'), body, compress_type=ZIP_DEFLATED)
        yield name, dict(run=run, wake=w, first_call=cut, entries=len(old),
                         sha256=sha256(body).hexdigest(), prompt=digest(first['prompt']),
                         anchor=digest(anchor), read=digest(restored), public_read=digest(archived),
                         baseline=digest(first['system']),
                         tools=digest(json.dumps(first['tools'], sort_keys=True)))


def main(path):
    check(sha256(path.read_bytes()).hexdigest(), SOURCE, 'source archive')
    with ZipFile(path) as source, ZipFile(HERE / 'cuts.zip', 'w') as out:
        cases = dict(item for name, (run, wakes) in CUTS.items()
                     for item in export(source, out, name, run, wakes))
    orders = [('C', 'A', 'AB', 'B'), ('A', 'B', 'C', 'AB'),
              ('B', 'AB', 'A', 'C'), ('AB', 'C', 'B', 'A')]
    schedule = ['session,case,repeat,arm']
    for repeat in range(3):
        for index, case in enumerate(cases):
            for arm in orders[(index + repeat) % 4]:
                schedule.append(f'{len(schedule)},{case},{repeat+1},{arm}')
    text = '\n'.join(schedule) + '\n'
    (HERE / 'sessions.csv').write_bytes(text.encode())
    plan = dict(source=SOURCE, cases=cases, schedule=digest(text),
                arms={'C': {}, 'A': {'defer_commit': True}, 'B': {'history_lookup': True},
                      'AB': {'defer_commit': True, 'history_lookup': True}})
    (HERE / 'plan.json').write_text(json.dumps(plan, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
