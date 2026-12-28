"""A manager-only rendering of validated public events. Never edits the ledger."""
from __future__ import annotations

from copy import deepcopy
import json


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


def _reference_arguments(payload):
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
            args = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        if (raw in (json.dumps(args, ensure_ascii=False), json.dumps(args))
                and json.dumps(args, sort_keys=True) == json.dumps(block['input'], sort_keys=True)):
            call['arguments'] = {'copy_of': 'Task tool_use input with this native_id'}


def _mark_note(text, note):
    # The bridge appends exactly two newlines and the returned note. A literal
    # <memory_context> inside Task text is not sufficient proof of provenance.
    if note and isinstance(text, str) and text.endswith('\n\n' + note):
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
                _reference_arguments(data)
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
