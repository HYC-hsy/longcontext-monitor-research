"""Content-free fingerprints across the manager/Anthropic transport boundary.

Normalize native tool envelopes and adjacent same-role messages, not their text.
Provider-private thinking blocks are excluded; this is a visible-payload check,
not a claim to verify opaque provider state. Never modify a request or history.
"""
from __future__ import annotations

import hashlib
import json


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


def _blocks(content):
    if content is None:
        return []
    if isinstance(content, str):
        return [{'type': 'text', 'text': content}] if content else []
    if not isinstance(content, list):
        raise ValueError('unsupported message content')
    result = []
    for block in content:
        if not isinstance(block, dict):
            raise ValueError('invalid content block')
        kind = block.get('type')
        if kind in {'thinking', 'redacted_thinking', 'reasoning'}:
            continue
        if kind == 'text':
            result.extend(_blocks(block['text']))
        elif kind == 'tool_result':
            result.append({'type': kind, 'tool_use_id': block['tool_use_id'],
                           'content': _blocks(block.get('content')),
                           'is_error': block.get('is_error', False)})
        else:
            result.append({k: v for k, v in block.items() if k != 'cache_control'})
    return result


def _messages(messages):
    if not isinstance(messages, list):
        raise ValueError('messages must be a list')
    result = []
    for message in messages:
        role = message['role']
        if role == 'tool':
            role = 'user'
            blocks = [{'type': 'tool_result', 'tool_use_id': message['tool_call_id'],
                       'content': _blocks(message.get('content')), 'is_error': False}]
        else:
            if role not in {'user', 'assistant'}:
                raise ValueError('unsupported message role')
            blocks = _blocks(message.get('content'))
            for call in message.get('tool_calls') or []:
                function = call['function']
                arguments = function['arguments']
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                blocks.append({'type': 'tool_use', 'id': call['id'],
                               'name': function['name'], 'input': arguments})
        if not blocks:
            continue
        if result and result[-1]['role'] == role:
            result[-1]['content'].extend(blocks)
        else:
            result.append({'role': role, 'content': blocks})
    return result


def _summary(system, messages, tools, *, wire):
    system_blocks = _blocks(system)
    if any(b['type'] != 'text' for b in system_blocks):
        raise ValueError('unsupported system block')
    system_text = ''.join(b['text'] for b in system_blocks)
    normalized = _messages(messages)
    definitions = []
    for item in tools or []:
        tool = item if wire else item['function']
        definitions.append({'name': tool['name'], 'description': tool.get('description', ''),
                            'input_schema': tool['input_schema' if wire else 'parameters']})
    return {'system_present': bool(system_text),
            'system_sha256': hashlib.sha256(system_text.encode('utf-8')).hexdigest(),
            'visible_messages_sha256': digest(normalized),
            'message_roles': [m['role'] for m in normalized],
            'tool_call_ids': [b['id'] for m in normalized for b in m['content']
                              if b['type'] == 'tool_use'],
            'tool_result_ids': [b['tool_use_id'] for m in normalized for b in m['content']
                                if b['type'] == 'tool_result'],
            'tool_definitions_sha256': digest(definitions)}


def expected_request(system, message_history, prompt, tools, generation_parameters=None):
    messages = list(message_history or [])
    if prompt is not None:
        messages.append({'role': 'user', 'content': prompt})
    result = _summary(system, messages, tools, wire=False)
    if generation_parameters is not None:
        result['generation_parameters'] = generation_parameters
    return result


def wire_request(body, generation_parameters=None):
    result = _summary(body.get('system'), body.get('messages'), body.get('tools'), wire=True)
    if generation_parameters is not None:
        result['generation_parameters'] = {key: body.get(key) for key in generation_parameters}
    return result


def wire_size(body, encoded_body_bytes):
    """Exact wire bytes and serialized component sizes; these are not token counts."""
    def characters(value):
        return len(json.dumps(value, ensure_ascii=False, separators=(',', ':'))) if value is not None else 0

    return {'encoded_body_bytes': encoded_body_bytes,
            'system_chars': characters(body.get('system', body.get('instructions'))),
            'messages_chars': characters(body.get('messages', body.get('input'))),
            'tools_chars': characters(body.get('tools')),
            'body_chars': characters(body), 'input_tokens': None,
            'token_limit_check': 'not_performed_no_authoritative_local_token_count'}
