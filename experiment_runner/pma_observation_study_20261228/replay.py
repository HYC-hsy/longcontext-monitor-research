"""One isolated manager session. No Task, verifier, prompt patching or automatic retries."""
from base64 import b32encode
import csv
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from experiment_runner.pma_note_study_20261228 import study
from experiment_runner.pma_note_study_20261228.study import check, digest, unwrap

HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'plan.json').read_text(encoding='utf-8'))
SCHEDULE = (HERE / 'sessions.csv').read_text(encoding='utf-8')
check(digest(SCHEDULE), PLAN['sessions_sha256'], 'session order')
check(digest((study.HERE / 'plan.json').read_text(encoding='utf-8')),
      PLAN['inputs_sha256'], 'prior plan')
SESSIONS = list(csv.DictReader(SCHEDULE.splitlines()))


def source_group(row):
    if row['stage'] == 'notes' or row['arm'] == 'TLR+S':
        return row['arm']
    return 'new'


def expected_system(row):
    if row['stage'] == 'notes':
        return study.SYSTEMS[row['arm']]
    if row['arm'] == 'TLR+S':
        return PLAN['systems']['role_stop']
    role = PLAN['options'][row['arm']].get('independent_role')
    return PLAN['systems']['role' if role else 'original']


def session(number):
    row = SESSIONS[number-1]
    check(int(row['session']), number, 'session number')
    if row['stage'] == 'notes':
        old = study.PLAN['slots'][number-1]
        for field in ('case', 'arm', 'carry_from', 'prefix_only'):
            check(row[field], str(old.get(field, '')), field)
    return row


def _bank(z, root, name, cut):
    """Check the first actual read against successful IDs strictly before the cut."""
    ids = []
    with z.open(root + '/manager/memory_tool_results.jsonl') as f:
        for line in f:
            row = json.loads(line)
            receipts = [json.loads(t['content']) for t in row['tool_results']]
            if row['call_sequence'] == cut:
                break
            if row['call_sequence'] > cut:
                raise ValueError('missing historical read')
            ids.extend(t['memory_id'] for t in receipts if t['success'] and t['action']=='add')
        else:
            raise ValueError('missing historical read')
    receipt, = receipts
    check((receipt['action'], receipt['success']), ('read', True), name)
    check(digest(receipt['content']), PLAN['historical_banks'][name], name)
    raw = unwrap(receipt['content'], 'memory_bank')
    entries = []
    for mid in reversed(ids):
        raw, sep, text = raw.rpartition('[' + mid + '] ')
        check(bool(sep), True, 'missing historical id')
        raw = raw.removesuffix('\n')
        entries.insert(0, (mid, text))
    check(raw, '', 'bank remainder')
    return entries


def load(directory):
    """Original cuts, two extra W8 batches and only pre-existing delivery records."""
    from observer_view import render, render_work
    cases = study.load_cases(directory)
    views = {}
    for source in study.PLAN['sources']:
        with ZipFile(Path(directory) / Path(source['path']).name) as z:
            for key, spec in source['cuts'].items():
                task, _, _, bank = cases[key]
                root = spec['root']
                if key in PLAN['historical_banks']:
                    bank = _bank(z, root, key, spec['call'])
                names = [key]
                if key in ('r1', 'f1'):
                    extra = key[0] + '8'
                    names.append(extra)
                    slot = PLAN['extra_wakes'][extra]
                    with z.open(root + '/manager/memory_payload.jsonl') as f:
                        p = next(v for v in map(json.loads, f) if v['call_sequence']==slot['call'])
                    check((p['cycle_step'], digest(p['prompt'])), (8, slot['prompt']), extra)
                    cases[extra] = task, unwrap(p['prompt'], 'task_trajectory'), 8, None
                filename = 'REMINDER_DELIVERY.json' if root.startswith('runs/') else 'delivery.json'
                deliveries = json.loads(z.read(root + '/' + filename))
                for name in names:
                    t, text, step, _ = cases[name]
                    rounds = list(map(json.loads, text.split('\n\n')))
                    check([r['round'] for r in rounds], list(range(step-3, step+1)), name)
                    notes = {r['actor_attempt']: r['reminder'] for r in deliveries
                             if r['delivered'] and step-3 <= r['actor_attempt'] <= step}
                    shown = render(rounds, notes)
                    check(shown.count('"earlier_manager_note":'), len(notes), 'historical notes')
                    work = render_work(rounds, notes)
                    check('Source record\n' in work, False, 'unexpected view fallback')
                    check(digest(work), PLAN['work_sha256'][name], name)
                    formats = {None: text, render: shown, render_work: work}
                    views[name] = (t, formats, step, bank if name==key else None)
    views['m'] = (*views['c'][:3], cases['m'][3])
    return views


def reader_bank(row, views, completed):
    key = row['case']
    early = key[0] + '1'
    task, _, step, prefix = views[early]
    check((task, step + 12), (views[key][0], views[key][2]), 'reader task and gap')
    if row['prefix_only']:
        check((row['prefix_only'], row['carry_from']), (early, ''), 'reader control')
        return prefix
    ref = int(row['carry_from'])
    writer = session(ref)
    check(writer['case'], early, 'reader source')
    if row['arm'] != 'A':
        check(writer['arm'], row['arm'], 'same-arm reader')
    rows = completed[ref]
    check([tuple(x) for x in rows[:len(prefix)]], prefix, 'reader prefix')
    return rows


def prepare(llm, row, views, completed=None):
    """One manager per session. Preserve real history and all writes between its wakes."""
    import observer_view
    import pma_model_profile
    from memory_agent.memory import reminder_tool_memory_agent as module
    from memory_agent.memory.universal_memory import MemoryEntry
    from pma_model_profile import READ_CONTEXT, observation_settings
    sources = PLAN['source_files']
    if row['arm'] == 'TLR+S':
        sources = {**sources, **PLAN['stop']['sources']}
        check(digest(module.THINK_REMINDER_SYSTEM), study.SYSTEMS['S']['base'], 'same S rule')
    for source in (module, observer_view, pma_model_profile):
        path = Path(source.__file__)
        check(digest(path.read_text(encoding='utf-8')), sources[path.name], path.name)
    opts = observation_settings({'observation': PLAN['options'][row['arm']]}, READ_CONTEXT)
    role = opts.get('independent_role', False)
    system = module.INDEPENDENT_SYSTEM if role else module.THINK_REMINDER_SYSTEM
    expected = expected_system(row)
    check(digest(system), expected['base'], 'system')
    check(digest(system+'\n\n'+module.PUBLIC_FORECAST_REMINDER), expected['conditional'], 'soft')
    check(digest(module._ASSIGNMENT_BRIEF), PLAN['brief'], 'initial brief')
    cap = study.PLAN['max_calls_per_wake']
    a = module.ReminderToolMemoryAgent(llm=llm, think_buffer=True, max_wake_rounds=cap,
        receipt_only_continuation=True, **pma_model_profile.observer_kwargs(opts))
    key = row['case']
    task, _, step, initial = views[key]
    a.set_phase1_context(task=task, trajectory='')
    if row['stage'] != 'start':
        a.pin_assignment()
        if row['stage'] == 'reader':
            initial = reader_bank(row, views, completed)
        a.memory.knowledge.extend(MemoryEntry(id=i, content=t) for i,t in initial)
        if row['stage'] != 'reader' and key in PLAN['historical_banks']:
            check(digest(a._format_memory_bank()), PLAN['historical_banks'][key], 'exact read')
    elif opts.get('start') == 'pinned':
        a.pin_assignment()
    used = {x.id for x in a.memory.knowledge}
    check(len(used), len(a.memory.knowledge), 'bank identities')
    ids = (b32encode(sha256(f'new-note-{n}'.encode()).digest()).decode()[:8]
           for n in range(2*cap))
    a.memory._generate_id = (i for i in ids if i not in used).__next__
    steps = []
    for wake in map(int, row['wakes'].split('+')):
        if wake == 1:
            steps.append((1, task, ''))
        else:
            t, formats, n, _ = views[key if wake==step else key[0]+'8']
            check((task, wake), (t, n), 'session progression')
            steps.append((wake, task, formats[observer_view.projector(opts)]))
    return a, steps


def bank(agent):
    return [(x.id, x.content) for x in agent.memory.knowledge]


async def run_steps(agent, steps, logdir):
    """Save complete per-wake banks and isolated reminders. Never feed them into Task."""
    for wake, task, trajectory in steps:
        if task is not None:
            agent.set_phase1_context(task=task, trajectory=trajectory)
        before = bank(agent)
        result = await agent.process('', step_count=wake)
        after = bank(agent)
        check(after[:len(before)], before, 'prior records')
        record = dict(wake=wake, before=before, after=after, reminder=result.context_for_action,
                      outcome=result.termination, delivered=False)
        with (logdir / 'wakes.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False)+'\n')
    return after


async def one(profile, number, directory, completed, logdir):
    """Explicit experiment entry point. Use one fresh process per session."""
    from manager_llm import ClaudeManagerLLM
    from pma_model_profile import READ_CONTEXT, load_profile, continuation_mode
    from worker_main import install_transport_audit, install_http_wire_audit
    row = session(number)
    _, profile = load_profile(json.dumps({'pma_model': profile}).encode(), READ_CONTEXT)
    check((profile['model'], profile['temperature'], continuation_mode(profile, READ_CONTEXT)),
          (study.PLAN['model'], 1, 'receipt_only'), 'profile')
    check('observation' in profile, False, 'settings are bound by the session')
    llm = ClaudeManagerLLM(profile, temperature=1, explicit_temperature=True,
                           continuation_mode='receipt_only')
    if row['stage'] == 'notes':
        agent, n = study.prepare_slot(llm, number, study.load_cases(directory), completed)
        check(str(n), row['wakes'], 'old wake')
        steps = [(n, None, None)]
    else:
        agent, steps = prepare(llm, row, load(directory), completed)
    logdir = Path(logdir)
    logdir.mkdir(parents=True, exist_ok=False)
    host = SimpleNamespace(_memory_llm=llm, _memory_agent=agent, _research_candidate=READ_CONTEXT)
    scope = install_transport_audit(host, logdir)
    install_http_wire_audit(logdir, scope)
    final = await run_steps(agent, steps, logdir)
    with (logdir / 'memory_payload.jsonl').open(encoding='utf-8') as f:
        calls = {r['call_sequence'] for r in map(json.loads, f)}
    with (logdir / 'memory_http_wire.jsonl').open(encoding='utf-8') as f:
        wires = [r for r in map(json.loads, f) if r['route_kind']=='anthropic_messages']
    check({r['call_sequence'] for r in wires}, calls, 'wire coverage')
    check(all(r['request_check_status']=='matched' for r in wires), True, 'wire integrity')
    return final
