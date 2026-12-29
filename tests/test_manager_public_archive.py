"""Keep observable manager metadata through the existing public archive path."""
from importlib import import_module
import json

PREFIX = 'method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013'
PublicProjectionTests = import_module(PREFIX + '.test_archive_ordered_real').PublicProjectionTests
project_slot = import_module(PREFIX + '.archive_ordered_real').project_slot


def test_public_archive_keeps_request_checks_and_usage_but_not_private_fields(tmp_path):
    slot, target = tmp_path/'slot', tmp_path/'public'
    run = slot/'runs'/'synthetic'
    metadata = {'call_sequence': 1, 'response_id': 'response-id', 'actual_model': 'returned-model',
                'usage': {'prompt_tokens': 123, 'completion_tokens': 7}, 'usage_source': 'harbor_usage',
                'estimated_cost_usd': .01, 'billed_cost_usd': None, 'signature': 'private-signature'}
    wire = {'call_sequence': 1, 'request_sent': True, 'request_check_status': 'matched',
            'expected_request': {'system_present': True, 'system_sha256': 'a'*64},
            'actual_request': {'system_present': True, 'system_sha256': 'a'*64},
            'authorization': 'private-token',
            'request_size': {'encoded_body_bytes': 200, 'input_tokens': None},
            'context_budget': {'declared_model_context_tokens': None}}
    environment = {'schema': 'pma-worker-environment-v1', 'python': '3.12.13',
                   'packages': {'httpx': 'synthetic'}, 'apikey': 'private-token'}
    files = {
        slot/'run_identity.json': {'run_id': 'synthetic', 'run_root': str(run)},
        slot/'plan.json': {'schema': 'pma-ga-single-plan-v1'},
        slot/'manifest.json': {'schema': 'pma-ga-live-manifest-v4'},
        slot/'authorization.json': {'run_id': 'synthetic', 'audited_code_commit': 'synthetic'},
        run/'archive/live_result.json': {'condition': 'B', 'run_id': 'synthetic'},
        run/'archive/native_reports_checked.json': {'reports': []},
        run/'host_private/archive/trajectory_memory.json': {'steps': []},
        run/'host_private/archive/memory.json': {'knowledge': [], 'procedural': []},
        run/'host_private/archive/memory_response.jsonl': metadata,
        run/'host_private/archive/memory_http_wire.jsonl': wire,
        run/'host_private/archive/worker_environment.json': environment,
    }
    for path, value in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value)+'\n')
    for name in ('jobs/synthetic/task/agent/research_events.jsonl',
                 'host_private/archive/memory_payload.jsonl',
                 'host_private/archive/memory_transport.jsonl'):
        path = run/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('')
    document = run/'host_private/archive/knowledge.md'
    document.write_text('### Manager note\n> private-token', encoding='utf-8')
    project_slot(slot, target, ['private-token'])
    assert 'private-token' not in (target/'task_visible_document_public.json').read_text(encoding='utf-8')
    shown = json.loads((target/'pma_responses_public.json').read_text())[0]
    assert shown['usage'] == metadata['usage']
    assert shown['usage_source'] == 'harbor_usage' and shown['billed_cost_usd'] is None
    assert shown['actual_model'] == metadata['actual_model']
    actual_wire = json.loads((target/'pma_http_wire_public.json').read_text())[0]
    assert actual_wire['request_check_status'] == 'matched'
    assert actual_wire['expected_request'] == actual_wire['actual_request'] == wire['actual_request']
    assert actual_wire['request_size'] == wire['request_size']
    assert actual_wire['context_budget'] == wire['context_budget']
    actual_environment = json.loads((target/'pma_worker_environment_public.json').read_text())
    assert actual_environment['packages'] == environment['packages']
    assert actual_environment['python'] == environment['python']
    assert 'private-token' not in json.dumps(actual_environment)
    assert 'private-signature' not in json.dumps(shown)
    assert 'private-token' not in json.dumps(actual_wire)
