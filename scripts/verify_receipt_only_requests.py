"""Validate archived host requests through the current adapter, with no model/network.

Reads an extracted public archive, captures the SDK input and runs the real
Anthropic request translation. Writes only structural results, not message text.
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'method_discovery/curator_supervisor_convergence_v0/pma_full_upstream_ga_v1_20261013'
sys.path[:0] = [str(STAGE), str(STAGE / 'vendor/pma_89e5c0d/src'),
               str(STAGE / 'vendor/pma_89e5c0d/external/harbor/src')]
os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'


class Captured(BaseException):
    """Stop at the replaced SDK entry, without constructing a model response."""


def text(content):
    return content if isinstance(content, str) else ''.join(
        b['text'] for b in content if b['type'] == 'text')


async def verify(payload_root, constructor=None):
    if constructor is None:
        from episode import construct_upstream as constructor
    from harbor.llms import lite_llm
    from litellm.llms.anthropic.chat.transformation import AnthropicConfig
    from pma_model_profile import READ_CONTEXT
    from manager_request_audit import expected_request, wire_request

    files = sorted(payload_root.rglob('memory_payload.jsonl'))
    if not files:
        raise ValueError('No archived memory_payload.jsonl found')
    result = {'scope': 'Offline request construction/translation; zero model/network calls',
              'litellm_version': importlib.metadata.version('litellm'), 'files': []}
    with tempfile.TemporaryDirectory() as temporary:
        host = constructor(Path(temporary), research_candidate=READ_CONTEXT,
            memory_profile=dict(provider='anthropic', api_mode='messages',
                model='claude-opus-5-5', apibase='https://example.invalid',
                apikey='synthetic-only', thinking_type='adaptive', reasoning_effort='high',
                temperature=1, max_tokens=32768, read_timeout=600, max_retries=0))
        for path in files:
            rows = []
            for line in path.read_text().splitlines():
                p = json.loads(line)

                async def capture(**kwargs):
                    messages = kwargs['messages']
                    systems = [text(m['content']) for m in messages if m['role'] == 'system']
                    assert systems == [p['system']]
                    assert kwargs['tools'] == p['tools']
                    config = AnthropicConfig()
                    tools, _ = config._map_tools(copy.deepcopy(kwargs['tools']))
                    body = config.transform_request(model='claude-opus-5-5',
                        messages=copy.deepcopy(messages), optional_params={'max_tokens': 32768,
                            'thinking': {'type': 'adaptive'}, 'tools': tools},
                        litellm_params={}, headers={})
                    assert text(body['system']) == p['system']
                    assert wire_request(body) == expected_request(
                        p['system'], p['message_history'], p['prompt'], p['tools'])
                    expected = [(m['tool_call_id'], m['content'])
                        for m in p['message_history'] if m['role'] == 'tool']
                    actual = [(b['tool_use_id'], text(b['content']))
                        for m in body['messages'] for b in m['content'] if b['type'] == 'tool_result']
                    assert actual == expected
                    if p['prompt'] is None:
                        assert len(messages) == len(p['message_history']) + 1
                        assert messages[-1]['role'] == 'tool'
                        assert all(b['type'] == 'tool_result' for b in body['messages'][-1]['content'])
                    else:
                        assert text(messages[-1]['content']) == p['prompt']
                    rows.append({'call_sequence': p['call_sequence'], 'wake': p['cycle_step'],
                        'receipt_only': p['prompt'] is None, 'full_system_preserved': True,
                        'system_sha256': hashlib.sha256(p['system'].encode()).hexdigest(),
                        'receipts_preserved': True, 'tools_preserved': True,
                        'visible_request_matched': True,
                        'sdk_request_sha256': hashlib.sha256(json.dumps(
                            kwargs, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest(),
                        'wire_body_sha256': hashlib.sha256(json.dumps(
                            body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()})
                    raise Captured()

                with patch.object(lite_llm.litellm, 'acompletion', capture):
                    try:
                        await host._memory_llm.call(**{k: copy.deepcopy(p[k])
                            for k in ('prompt', 'system', 'tools', 'message_history')})
                    except Captured:
                        pass
                    else:
                        raise AssertionError('SDK input was not captured')
            result['files'].append({'path': str(path.relative_to(payload_root)),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'rows': rows})
        assert host._llm.calls == 0
    result['requests'] = sum(len(f['rows']) for f in result['files'])
    result['receipt_only_requests'] = sum(r['receipt_only'] for f in result['files'] for r in f['rows'])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('payload_root', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--baseline-ref', help='Optional trusted Git revision of episode.py to compare offline')
    args = parser.parse_args()
    constructor = None
    if args.baseline_ref:
        source = subprocess.check_output(['git', 'show', args.baseline_ref + ':' +
            (STAGE/'episode.py').relative_to(ROOT).as_posix()], cwd=ROOT, text=True)
        namespace = {'__name__': 'pma_baseline_episode', '__file__': str(STAGE/'episode.py')}
        exec(compile(source, 'baseline_episode.py', 'exec'), namespace)
        constructor = namespace['construct_upstream']
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('Network forbidden')):
        result = asyncio.run(verify(args.payload_root))
        if constructor is not None:
            baseline = asyncio.run(verify(args.payload_root, constructor))
            assert result['files'] == baseline['files'], 'Request construction changed from baseline'
            result['baseline_comparison'] = {'ref': args.baseline_ref,
                                            'identical_requests': result['requests']}
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'files'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
