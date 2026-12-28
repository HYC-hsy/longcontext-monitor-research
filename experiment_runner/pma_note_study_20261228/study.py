"""Fixed visible-input study. No provider or Task client is constructed here."""
from hashlib import sha256
from base64 import b32encode
import json
from pathlib import Path
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'plan.json').read_text(encoding='utf-8'))
SYSTEMS = json.loads((HERE / 'systems.json').read_text(encoding='utf-8'))


def digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def check(value, expected, label):
    if value != expected:
        raise ValueError(f'{label} mismatch')


def unwrap(text, name):
    prefix, suffix = f'<{name}>\n', f'\n</{name}>'
    if not text.startswith(prefix) or not text.endswith(suffix):
        raise ValueError(name)
    return text[len(prefix):-len(suffix)]


def load_cases(directory):
    """Read the public projections only. The later reader never loads a later bank."""
    directory = Path(directory)
    cases = {}
    for src in PLAN['sources']:
        path = directory / Path(src['path']).name
        check(sha256(path.read_bytes()).hexdigest(), src['sha256'], path.name)
        with ZipFile(path) as z:
            for name, spec in src['cuts'].items():
                prefix = spec['root'] + '/manager/memory_'

                def row(kind, c):
                    with z.open(prefix + kind + '.jsonl') as f:
                        return next(item for item in map(json.loads, f)
                                    if item['call_sequence'] == c)

                p = row('payload', spec['call'])
                check(p['cycle_step'], spec['wake'], name)
                task = row('payload', 1)['prompt']
                check(digest(task), spec['task'], 'original task')
                check(digest(p['prompt']), spec['trajectory'], 'new trajectory')
                bank = []
                if 'read' in spec:
                    # No memory.json, future samples or archived replies are used.
                    r = row('tool_results', spec['read'])['tool_results']
                    receipt = json.loads(r[0]['content'])
                    check((len(r), receipt['action'], receipt['success']), (1, 'read', True), name)
                    raw = receipt['content']
                    check(digest(raw), spec['bank'], 'historical bank')
                    entries = unwrap(raw, 'memory_bank')
                    for mid in reversed(spec['ids']):
                        entries, sep, text = entries.rpartition('[' + mid + '] ')
                        check(bool(sep), True, mid)
                        entries = entries.removesuffix('\n')
                        bank.insert(0, (mid, text))
                    check(entries, '', 'unparsed bank')
                cases[name] = (unwrap(task, 'task_description'),
                               unwrap(p['prompt'], 'task_trajectory'), spec['wake'], bank)
    edit = PLAN['stress']
    task, trajectory, wake, bank = cases[edit['source']]
    changed = [(mid, text.replace(edit['before'], edit['after']) if mid == edit['id'] else text)
               for mid, text in bank]
    check(sum(t.count(edit['before']) for i, t in bank if i == edit['id']), 1, 'edit count')
    check(sum(a != b for a, b in zip(bank, changed)), 1, 'stress scope')
    cases[edit['name']] = (task, trajectory, wake, changed)
    return cases


def prepare(llm, arm, case, carried=None):
    """Fresh real manager. Call agent.process('', step_count=wake) exactly once."""
    from memory_agent.memory import reminder_tool_memory_agent as module
    from memory_agent.memory.universal_memory import MemoryEntry
    config = SYSTEMS[arm]
    origin = Path(module.__file__).resolve().parent
    for filename, expected in config['sources'].items():
        check(digest((origin / filename).read_text(encoding='utf-8')), expected, filename)
    buffered = config['think_buffer']
    system = module.THINK_REMINDER_SYSTEM if buffered else module.DIRECT_NOTE_SYSTEM
    check(digest(system), config['base'], 'base system')
    check(digest(system + '\n\n' + module.PUBLIC_FORECAST_REMINDER),
          config['conditional'], 'conditional system')
    agent = module.ReminderToolMemoryAgent(llm=llm, think_buffer=buffered,
        receipt_only_continuation=True, max_wake_rounds=PLAN['max_calls_per_wake'])
    task, trajectory, wake, initial = case
    check(carried is None, bool(initial), 'historical or transferred bank')
    rows = initial if carried is None else carried
    check(len(set(i for i, _ in rows)), len(rows), 'bank IDs')
    agent.memory.knowledge.extend(MemoryEntry(id=i, content=t) for i, t in rows)
    # Matched synthetic IDs for new writes only. Never overwrite historical IDs.
    used = {i for i, _ in rows}
    ids = (b32encode(sha256(f'new-note-{n}'.encode()).digest()).decode()[:8]
           for n in range(2 * PLAN['max_calls_per_wake']))
    agent.memory._generate_id = (i for i in ids if i not in used).__next__
    agent.set_phase1_context(task=task, trajectory=trajectory)
    agent._task_anchor = {'role': 'user', 'content': [
        {'type': 'text', 'text': '<task_description>\n' + task + '\n</task_description>'}]}
    return agent, wake


def prepare_slot(llm, slot, cases, completed):
    """completed maps successful slot numbers to full ordered (id, text) lists."""
    spec = PLAN['slots'][slot - 1]
    check(slot, spec['slot'], 'slot order')
    case = cases[spec['case']]
    prior = None
    if 'prefix_only' in spec:
        check(spec['prefix_only'], spec['case'][0] + '1', 'control cut')
        check(spec['arm'], 'A', 'fixed reader')
        prior = cases[spec['prefix_only']][3]
    elif 'carry_from' in spec:
        ref = spec['carry_from']
        source = PLAN['slots'][ref - 1]
        check(source['case'], spec['case'][0] + '1', 'paired cut')
        check(spec['arm'], 'A', 'fixed reader')
        prior = completed[ref]  # No fallback to a later historical bank.
        original = cases[source['case']][3]
        check([tuple(row) for row in prior[:len(original)]], original, 'unmodified prefix')
    return prepare(llm, spec['arm'], case, prior)


if __name__ == '__main__':
    import sys
    cases = load_cases(sys.argv[1])
    for name, (_, trajectory, w, bank) in cases.items():
        print(name, w, len(trajectory), len(bank) if bank else 'carried')
