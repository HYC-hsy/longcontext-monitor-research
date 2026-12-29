"""A manager-only rendering of validated public events. Never edits the ledger."""
from __future__ import annotations

from copy import deepcopy
from itertools import count
import json
from textwrap import indent


_SOURCES = {
    'input': 'Context shown to Task',
    'assistant': 'Task statements and requested actions',
    'assistant_partial': 'Unaccepted Task output',
    'request_attempt': 'Request attempt',
    'tool_result': 'Tool output for Task',
    'tool_status': 'Tool status',
    'framework_input': 'Context prepared by the framework',
    'round_status': 'Round status',
}


def _blocks(payload, field="content"):
    content = payload.get(field)
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _unique(items, key):
    """An absent or ambiguous native ID cannot identify a copy."""
    by_id = {}
    for item in items:
        ident = item.get(key)
        if isinstance(ident, str) and ident:
            by_id[ident] = None if ident in by_id else item
    return by_id


def _reference_result(block, results, turn):
    key = block.get('tool_use_id')
    original = results.get(key) if isinstance(key, str) else None
    if (original and isinstance(block.get('content'), str)
            and block['content'] == original.get('content')):
        block['content'] = {'copy_of': f"R{turn} {original['tool_call_id']} output"}


def _canonical_json(raw):
    """Only unfold GA JSON we can reproduce exactly, including key uniqueness."""
    value = json.loads(raw)
    if raw not in (json.dumps(value, ensure_ascii=False), json.dumps(value)):
        raise ValueError("non-canonical JSON")
    return value


def _matched_calls(payload):
    """Match what was requested with what GA selected, without modifying either."""
    originals = _unique((b for b in _blocks(payload) if b.get('type') == 'tool_use'), 'id')
    for call in _blocks(payload, 'selected_calls'):
        key = call.get('native_id')
        block = originals.get(key) if isinstance(key, str) else None
        if not block or block.get('name') != call.get('name') or 'input' not in block:
            continue
        # Only collapse equivalent serializations, never a different selected action.
        raw = call.get('arguments')
        if not isinstance(raw, str):
            continue
        try:
            args = _canonical_json(raw)
        except (ValueError, RecursionError):
            continue
        if json.dumps(args, sort_keys=True) == json.dumps(block['input'], sort_keys=True):
            yield call, block


def _attached(text, note):
    # The bridge appends exactly two newlines and the returned note. A literal
    # <memory_context> inside Task text is not sufficient proof of provenance.
    return bool(note) and isinstance(text, str) and text.endswith('\n\n' + note)


def _mark_note(text, note):
    if _attached(text, note):
        return {'context': text[:-len(note)-2], 'earlier_manager_note': note}
    return text


def _render_input(payload, note, previous, results, turn):
    content = payload.get('content')
    if isinstance(content, str):
        payload['content'] = _mark_note(content, note)
        return
    for block in _blocks(payload):
        if block.get('type') == 'tool_result':
            _reference_result(block, results, turn - 1)
        elif block.get('type') == 'text':
            text = _mark_note(block.get('text'), note if block is content[-1] else None)
            if previous and text == previous:
                text = {'copy_of': f'R{turn-1} framework context'}
            if 'text' in block:
                block['text'] = text


def render(rounds, notes):
    """Project a single wake. References never depend on an older wake."""
    lines = []
    last_turn, previous, prior_results = None, None, {}
    for record in rounds:
        turn = record['round']
        events = deepcopy(record['events'])
        if last_turn != turn - 1:
            previous, prior_results = None, {}
        results = _unique((e['payload'] for e in events if e['kind'] == 'tool_result'),
                          'native_tool_call_id')
        frames = [e['payload'].get('content') for e in events if e['kind'] == 'framework_input']
        frame = frames[0] if len(frames) == 1 and isinstance(frames[0], str) else None
        for event in events:
            kind, data = event['kind'], event['payload']
            if kind == 'input':
                _render_input(data, notes.get(turn), previous, prior_results, turn)
            elif kind == 'assistant':
                for call, _ in _matched_calls(data):
                    call['arguments'] = {'copy_of': 'Task tool_use input with this native_id'}
            elif kind == 'tool_result':
                # next_prompt is a framework field. The actual output stays intact.
                prompt = data.get('next_prompt')
                if frame and isinstance(prompt, str) and prompt.strip() and frame.startswith(prompt):
                    data['next_prompt'] = {'copy_of': f'R{turn} framework context, first {len(prompt)} chars'}
            elif kind == 'framework_input':
                for block in _blocks(data, 'tool_results'):
                    _reference_result(block, results, turn)
            lines.append(json.dumps({'round': turn, 'event_id': event['event_id'],
                'source': _SOURCES[kind], 'payload': data}, ensure_ascii=False, sort_keys=True))
        last_turn, previous, prior_results = turn, frame, results
    return '\n'.join(lines)


def show_sources(trajectory, show):
    """Keep source-view metadata inline. Number the public bodies available for selection."""
    output = []
    ids = count(1)
    for line in trajectory.split('\n'):
        record = json.loads(line)
        data, source = record['payload'], record['source']
        bodies = []

        def attach(parent, key, label):
            value = parent.get(key)
            if value is None or value == '':
                return
            text = value
            if not isinstance(value, str):
                text = json.dumps(value, ensure_ascii=False)
                label += ' (JSON)'
            turn, passage = record['round'], next(ids)
            handle = f"r{turn}s{passage}"
            origin = f'{label} (round {turn}, passage {passage})'
            bodies.append(show(handle, label, text, origin=origin))
            parent[key] = {'source_handle': handle}

        if source == _SOURCES['assistant']:
            if isinstance(data.get('content'), str):
                attach(data, 'content', 'Task statement')
            for block in _blocks(data):
                if block.get('type') == 'text':
                    attach(block, 'text', 'Task statement')
                elif block.get('type') == 'tool_use' and isinstance(block.get('input'), dict):
                    name = json.dumps(block.get('name'), ensure_ascii=False)
                    for key in block['input']:
                        attach(block['input'], key, f'Task request {name} {json.dumps(key)}')
        elif source == _SOURCES['tool_result']:
            label = 'Tool output ' + json.dumps(record['event_id'])
            try:
                result = _canonical_json(data.get('content'))
            except (TypeError, ValueError, RecursionError):
                result = None
            if isinstance(result, dict) and 'status' in result:
                data['content'] = result
                for key in result:
                    attach(result, key, label + ' ' + json.dumps(key))
            else:
                attach(data, 'content', label)
        elif source == _SOURCES['tool_status']:
            attach(record, 'payload', 'Tool status ' + json.dumps(record['event_id']))
        output.append(json.dumps(record, ensure_ascii=False) if bodies else line)
        output.extend(bodies)
    return '\n'.join(output)


_ATTACHED = "A previous reminder was attached to the task agent's input for the work below."


def _section(label, value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False)
    return label + '\n' + indent(value, '  ', lambda _: True)


def _public_actions(data):
    """Keep GA's text-then-tools order. A different block layout needs the source view."""
    content = data.get('content')
    if isinstance(content, str):
        content = [{'type': 'text', 'text': content}]
    selected = data.get('selected_calls', [])
    if not isinstance(content, list) or not isinstance(selected, list):
        return None
    pairs = list(_matched_calls(data))
    if len(pairs) != len(selected):
        return None
    if [c.get('tool_call_id') for c, _ in pairs] != data.get('tool_call_ids', []):
        return None
    texts = [b for b in content if isinstance(b, dict) and b.get('type') == 'text']
    if content != texts + [block for _, block in pairs]:
        return None
    if any(not isinstance(b.get('text'), str) for b in texts):
        return None
    if any(not isinstance(b.get('name'), str) for _, b in pairs):
        return None
    return ([_section('Agent output', b['text']) for b in texts],
            {call['tool_call_id']: block for call, block in pairs})


def _work_sections(events, note):
    parts, calls = [], {}
    for event in events:
        kind, data = event['kind'], event['payload']
        if kind == 'input':
            content = data.get('content')
            if isinstance(content, list) and content and isinstance(content[-1], dict):
                content = content[-1].get('text')
            if _attached(content, note):
                parts.append(_ATTACHED)
        elif kind == 'assistant':
            output = _public_actions(data)
            if output is None or calls:
                return None
            texts, calls = output
            parts.extend(texts)
        elif kind in ('tool_result', 'tool_status'):
            action = calls.pop(data['tool_call_id'], None)
            if not action or action['id'] != data.get('native_tool_call_id'):
                return None
            parts.append(_section('Action', action['name'] + '\n' + _fields(action['input'])))
            if kind == 'tool_status':
                parts.append(_section('Action status', _fields({
                    k: v for k, v in data.items() if k not in ('tool_call_id', 'native_tool_call_id')})))
            elif data.get('content') is None:
                parts.append(_section('No result returned. Dispatcher message', data.get('next_prompt')))
            else:
                parts.append(_section('Observation', data['content']))
        elif kind == 'round_status' and data.get('status') != 'normal':
            parts.append(_section('Execution status', _fields(data)))
        elif kind not in ('request_attempt', 'framework_input', 'round_status'):
            return None  # e.g. unaccepted output must never be shown as accepted
    return parts if not calls else None


def _fields(values):
    if not isinstance(values, dict) or not values:
        return json.dumps(values, ensure_ascii=False)
    lines = []
    for key, value in values.items():
        name = key if key.isidentifier() else json.dumps(key, ensure_ascii=False)
        if isinstance(value, str) and '\n' in value:
            lines.append(_section(name + ' =', value))
        else:
            lines.append(name + ' = ' + json.dumps(value, ensure_ascii=False))
    return '\n'.join(lines)


def render_work(rounds, notes):
    """Adapt Sentry's render_trajectory to GA's multiple calls per step (vendor/sentry/LICENSE)."""
    lines = []
    for step in rounds:
        events = step['events']
        sections = _work_sections(events, notes.get(step['round']))
        if not sections or sum(e['kind'] == 'input' for e in events) != 1:
            # Preserve the full source view for ambiguous or unsupported records.
            sections = [_section('Source record', render([step], notes))]
        lines.append('\n\n'.join(sections))
    return '\n\n---\n\n'.join(lines) or '(empty)'


def projector(options):
    if options.get('work_view'):
        return render_work
    if options.get('source_view'):
        return render
    return None
