import importlib.util
import contextlib
import io
import json
from pathlib import Path
import threading
import http.client
import http.server
import socket
import ssl

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


t = load('isolated_transport', 'adapters/isolated_transport.py')
b = load('isolated_run_bundle', 'scripts/isolated_run_bundle.py')


@pytest.fixture
def config():
    return {'models': {'test-model': {'base': 'https://example.invalid/v1',
        'headers': {'Authorization': 'Bearer PRIVATE'}, 'paths': ['/v1/responses'],
        'tls': {'verification_enabled': False}}},
        'telemetry': 'http://collector:15340/v1/traces'}


def test_route_is_fixed_and_session_local(config):
    url, headers, body = t.resolve_request('/v1/responses',
        b'{"model":"test-model","input":"hello","store":true}', config)
    assert url == 'https://example.invalid/v1/responses'
    assert headers['Authorization'] == 'Bearer PRIVATE'
    assert json.loads(body)['store'] is False


def test_same_model_distinct_monitor_credentials(config):
    config['models']['monitor'] = dict(config['models']['test-model'],
        model='test-model', headers={'Authorization': 'Bearer MONITOR'})
    body = b'{"model":"test-model","input":"hello"}'
    assert t.resolve_request('/v1/responses', body, config)[1]['Authorization'] == 'Bearer PRIVATE'
    assert t.resolve_request('/v1/responses', body, config, 'monitor')[1]['Authorization'] == 'Bearer MONITOR'
    with pytest.raises(ValueError):
        t.resolve_request('/v1/responses', b'{"model":"wrong"}', config, 'monitor')


@pytest.mark.parametrize('path', ['https://github.com/x', '//github.com/x',
    '/v1/responses?url=https://github.com', '/v1/../files', '/v1/files', '/'])
def test_no_arbitrary_fetch(config, path):
    with pytest.raises(ValueError):
        t.resolve_request(path, b'{"model":"test-model"}', config)


@pytest.mark.parametrize('payload', [
    {'model': 'other'}, {'model': 'test-model', 'tools': [{'type': 'web_search'}]},
    {'model': 'test-model', 'previous_response_id': 'prior'},
    {'model': 'test-model', 'conversation': 'prior'},
])
def test_no_hosted_tools_or_cross_run_session(config, payload):
    with pytest.raises(ValueError):
        t.resolve_request('/v1/responses', json.dumps(payload).encode(), config)


def test_function_tools_and_trace_ingestion_remain(config):
    t.resolve_request('/v1/responses', json.dumps({'model': 'test-model',
        'tools': [{'type': 'function', 'name': 'code_run'}]}).encode(), config)
    assert t.resolve_request('/v1/traces', b'protobuf', config)[2] == b'protobuf'


@pytest.mark.parametrize('content', [
    {'type': 'input_image', 'image_url': 'https://github.com/image'},
    {'type': 'image', 'source': {'type': 'url', 'url': 'https://github.com'}},
    {'type': 'input_file', 'file_id': 'previous-run-file'},
])
def test_no_remote_media_fetch(config, content):
    with pytest.raises(ValueError):
        t.resolve_request('/v1/responses', json.dumps({'model': 'test-model',
            'input': [{'role': 'user', 'content': [content]}]}).encode(), config)


def test_local_base64_images_remain(config):
    t.resolve_request('/v1/responses', json.dumps({'model': 'test-model',
        'input': [{'role': 'user', 'content': [{'type': 'input_image',
        'image_url': 'data:image/png;base64,AAAA'}]}]}).encode(), config)


@pytest.mark.parametrize(('error', 'stage', 'expected'), [
    (socket.gaierror('private hostname'), 'connect', 'dns'),
    (ssl.SSLError('private certificate'), 'connect', 'tls'),
    (ConnectionRefusedError('private address'), 'connect', 'connect_or_proxy_unknown'),
    (OSError('private response'), 'response_headers', 'response_headers_or_upstream_unknown'),
    (OSError('private stream'), 'response_stream', 'response_read'),
])
def test_failure_metadata_is_stage_specific_and_does_not_log_secrets(error, stage, expected):
    phase, chain = t.failure_metadata(error, stage)
    assert phase == expected
    assert chain == [type(error).__name__]
    output = io.StringIO()
    with contextlib.redirect_stderr(output):
        t.emit_transport_event(stage, status='error', request_id='a' * 32,
                               failure_phase=phase, exception_chain=chain)
    assert 'private' not in output.getvalue()
    assert json.loads(output.getvalue())['request_id'] == 'a' * 32


def test_stream_and_credentials_are_forwarded_without_url_control(monkeypatch, config):
    captured = {}

    class Response:
        status = 200
        chunks = iter([b'data: first\n\n', b'data: last\n\n', b''])

        def getheader(self, key, default=None):
            return 'text/event-stream' if key == 'Content-Type' else default

        def read1(self, _):
            return next(self.chunks)

    class Connection:
        def __init__(self, host, port, **kwargs):
            captured['host'] = host

        def connect(self):
            captured['connected'] = True

        def request(self, method, target, body, headers):
            captured.update(method=method, target=target, body=body, headers=headers)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(t.http.client, 'HTTPSConnection', Connection)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), t.Handler)
    server.mode, server.config = 'gateway', config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection(*server.server_address)
        conn.request('POST', '/v1/responses', b'{"model":"test-model"}',
                     {'Authorization': 'Bearer attacker', 'Host': 'github.com',
                      'X-PMA-Transport-ID': 'a' * 32,
                      'X-PMA-Attempt-Index': '7'})
        response = conn.getresponse()
        assert response.status == 200
        assert response.read() == b'data: first\n\ndata: last\n\n'
        assert captured['host'] == 'example.invalid'
        assert captured['connected'] is True
        assert captured['headers']['Authorization'] == 'Bearer PRIVATE'
        assert 'Host' not in captured['headers']
        assert 'X-PMA-Transport-ID' not in captured['headers']
        assert 'X-PMA-Attempt-Index' not in captured['headers']
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_gateway_failure_diagnostic_records_stage_and_type_without_message(monkeypatch, config):
    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def connect(self):
            raise ConnectionError('SECRET credential-like diagnostic content')

        def close(self):
            pass

    monkeypatch.setattr(t.http.client, 'HTTPSConnection', Connection)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), t.Handler)
    server.mode, server.config = 'gateway', config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    diagnostic = io.StringIO()
    thread.start()
    try:
        conn = http.client.HTTPConnection(*server.server_address)
        with contextlib.redirect_stderr(diagnostic):
            conn.request('POST', '/v1/responses', b'{"model":"test-model"}',
                         {'x-model-route': 'test-model'})
            response = conn.getresponse()
            response.read()
        assert response.status == 502
        events = [json.loads(line) for line in diagnostic.getvalue().splitlines()]
        assert events[-1]['stage'] == 'connect'
        assert events[-1]['exception_type'] == 'ConnectionError'
        assert events[-1]['failure_phase'] == 'connect_or_proxy_unknown'
        assert len(events[-1]['request_id']) == 32
        assert all(event['request_id'] == events[-1]['request_id'] for event in events)
        assert 'SECRET' not in diagnostic.getvalue()
    finally:
        server.shutdown()
        server.server_close()


def test_local_502_has_same_internal_request_id_as_gateway_forward(monkeypatch):
    captured = {}

    class Response:
        status = 502

        def getheader(self, _key, default=None):
            return default

        def read1(self, _size):
            return b''

    class Connection:
        def __init__(self, _socket_path):
            pass

        def connect(self):
            pass

        def request(self, _method, _target, body, headers):
            captured.update(body=body, headers=headers)

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(t, 'UnixHTTPConnection', Connection)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), t.Handler)
    server.mode, server.socket_path = 'local', '/synthetic/socket'
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    diagnostic = io.StringIO()
    thread.start()
    try:
        conn = http.client.HTTPConnection(*server.server_address)
        with contextlib.redirect_stderr(diagnostic):
            conn.request('POST', '/v1/messages', b'{"model":"test"}')
            response = conn.getresponse()
            response.read()
        assert response.status == 502
        events = [json.loads(line) for line in diagnostic.getvalue().splitlines()]
        assert events[0]['stage'] == 'local_response_headers'
        assert events[0]['request_id'] == captured['headers']['X-PMA-Transport-ID']
        assert events[0]['attempt_index'] == int(captured['headers']['X-PMA-Attempt-Index'])
        assert captured['body'] == b'{"model":"test"}'
    finally:
        server.shutdown()
        server.server_close()


def test_gateway_502_then_success_keeps_distinct_attempts_and_one_chain(monkeypatch, config):
    state = {'connects': 0}

    class Response:
        status = 200

        def getheader(self, _key, default=None):
            return default

        def read1(self, _size):
            return b''

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def connect(self):
            state['connects'] += 1
            if state['connects'] == 1:
                raise ConnectionRefusedError('private address')

        def request(self, *_args, **_kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(t.http.client, 'HTTPSConnection', Connection)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), t.Handler)
    server.mode, server.config = 'gateway', config
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    diagnostic = io.StringIO()
    thread.start()
    try:
        with contextlib.redirect_stderr(diagnostic):
            statuses = []
            for index in (1, 2):
                conn = http.client.HTTPConnection(*server.server_address)
                conn.request('POST', '/v1/responses', b'{"model":"test-model"}', {
                    'X-PMA-Transport-ID': f'{index:032x}',
                    'X-PMA-Attempt-Index': str(index)})
                response = conn.getresponse()
                statuses.append(response.status)
                response.read()
                conn.close()
        assert statuses == [502, 200]
        events = [json.loads(line) for line in diagnostic.getvalue().splitlines()]
        assert [(event['request_id'], event['attempt_index']) for event in events
                if event['stage'] == 'connect' and event['status'] == 'error'] == [
                    (f'{1:032x}', 1)]
        assert any(event['stage'] == 'response_stream_completed' and
                   event['request_id'] == f'{2:032x}' and event['attempt_index'] == 2
                   for event in events)
    finally:
        server.shutdown()
        server.server_close()


def test_bundle_has_no_source_checkout_or_credentials_in_task(tmp_path):
    source = tmp_path / 'src'
    source.mkdir()
    (source / 'agentmain.py').write_text('# fixture')
    (source / 'temp').mkdir()
    (source / 'temp' / 'answer.txt').write_text('OLD ANSWER')
    (source / 'tests').mkdir()
    (source / 'tests' / 'answer.py').write_text('OLD ANSWER')
    (source / 'memory' / 'L4_raw_sessions').mkdir(parents=True)
    (source / 'memory' / 'L4_raw_sessions' / 'answer.txt').write_text('OLD ANSWER')
    (source / 'memory' / 'plan_sop.md').write_text('Generic planning')
    (source / 'mykey.py').write_text(
        "task={'model':'claude-test','apikey':'SECRET1','apibase':'https://example.invalid'}\n"
        "monitor={'model':'test-model','apikey':'SECRET2','apibase':'https://example.invalid'}")
    copied, compose = b.build_bundle(tmp_path / 'bundle', source, tmp_path / 'runtime',
                                     'python', 'task', 'monitor', 15340)
    data = json.loads(compose.read_text())
    assert data['services']['main']['network_mode'] == 'none'
    assert 'ALL' in data['services']['main']['cap_drop']
    assert not (copied / 'temp').exists()
    assert not (copied / 'tests').exists()
    assert not (copied / 'memory' / 'L4_raw_sessions').exists()
    assert (copied / 'memory' / 'plan_sop.md').read_text() == 'Generic planning'
    assert not (copied / 'mykey.py').exists()
    assert 'SECRET' not in (copied / 'mykey.json').read_text()
    assert not any('gateway' in x for x in data['services']['main']['volumes'])
    gateway = json.loads((compose.parent / 'gateway/config.json').read_text())
    for route in gateway['models'].values():
        assert route['tls']['verification_enabled'] is True
        assert route['tls']['ca_source_kind'] == 'production_requests_certifi'
        assert route['tls']['ca_bundle_sha256']
        assert route['tls']['ca_file'].startswith('/gateway/ca-')
    assert (compose.parent / 'gateway/ca-task.pem').is_file()
    assert (compose.parent / 'gateway/ca-monitor.pem').is_file()
    with pytest.raises(FileExistsError):
        b.build_bundle(tmp_path / 'bundle', source, tmp_path / 'runtime',
                       'python', 'task', 'monitor', 15340)


def test_task_only_bundle_has_no_monitor_route_or_profile(tmp_path):
    source = tmp_path / 'src'
    source.mkdir()
    (source / 'mykey.py').write_text(
        "task={'model':'claude-test','apikey':'TASKSECRET','apibase':'https://example.invalid'}")
    copied, compose = b.build_bundle(tmp_path / 'bundle', source, tmp_path / 'runtime',
                                     'python', 'task', None, 15340)
    assert list(json.loads((copied / 'mykey.json').read_text())) == ['task']
    assert not (copied / 'monitor_agent_core/models.local.json').exists()
    gateway = json.loads((compose.parent / 'gateway/config.json').read_text())
    assert list(gateway['models']) == ['claude-test']
    assert list(json.loads((compose.parent / 'isolation_identity.json').read_text())
                ['model_names']) == ['claude-test']
    assert 'TASKSECRET' not in (copied / 'mykey.json').read_text()
    with pytest.raises(ValueError, match='Task-only bundle'):
        b.build_bundle(tmp_path / 'invalid', source, tmp_path / 'runtime',
                       'python', 'task', None, 15340,
                       monitor_profile_path=tmp_path / 'not-allowed.json')


def test_independent_monitor_bundle_same_model(tmp_path):
    source = tmp_path / 'src'
    (source / 'monitor_agent_core').mkdir(parents=True)
    (source / 'mykey.py').write_text("task={'model':'claude-test','apikey':'TASKSECRET','apibase':'https://example.invalid'}")
    private = tmp_path / 'models.local.json'
    private.write_text(json.dumps({'monitor': {'provider': 'anthropic', 'model': 'claude-test',
        'apikey': 'MONITORSECRET', 'apibase': 'https://example.invalid'}}))
    copied, compose = b.build_bundle(tmp_path / 'bundle', source, tmp_path / 'runtime',
        'python', 'task', 'monitor', 15340, monitor_profile_path=private)
    task = json.loads((copied / 'mykey.json').read_text())
    monitor = json.loads((copied / 'monitor_agent_core/models.local.json').read_text())
    gateway = json.loads((compose.parent / 'gateway/config.json').read_text())
    assert list(task) == ['task']
    assert monitor['monitor']['transport_route'] == 'monitor'
    assert monitor['monitor']['apikey'] == 'isolated-local-channel'
    assert gateway['models']['monitor']['headers']['Authorization'] == 'Bearer MONITORSECRET'
    assert gateway['models']['claude-test']['headers']['Authorization'] == 'Bearer TASKSECRET'
    assert gateway['models']['monitor']['tls']['verification_enabled'] is True
    assert gateway['models']['claude-test']['tls']['verification_enabled'] is True
    assert 'MONITORSECRET' not in ''.join(p.read_text() for p in copied.rglob('*.json'))


def test_bundle_preserves_explicit_verify_false_without_ca(tmp_path):
    source = tmp_path / 'src'
    (source / 'monitor_agent_core').mkdir(parents=True)
    (source / 'mykey.py').write_text(
        "task={'model':'claude-test','apikey':'TASKSECRET','apibase':'https://example.invalid','verify':False}\n"
        "monitor={'model':'monitor-test','apikey':'MONITORSECRET','apibase':'https://example.invalid','verify':False}")
    _, compose = b.build_bundle(tmp_path / 'bundle', source, tmp_path / 'runtime',
                                'python', 'task', 'monitor', 15340)
    gateway = json.loads((compose.parent / 'gateway/config.json').read_text())
    assert all(route['tls']['verification_enabled'] is False
               for route in gateway['models'].values())
    assert not list((compose.parent / 'gateway').glob('ca-*.pem'))


def test_generic_bundle_tls_semantics_match_audited_dcec_helper(tmp_path):
    dcec = load('dcec_record_isolation_for_bundle_test',
                '../method_discovery/dcec_record_isolation.py')
    profile = {'apibase': 'https://example.invalid', 'verify': True}
    generic, generic_ca = b.production_tls_semantics(
        profile, ca_file='/gateway/ca-task.pem')
    audited, audited_ca = dcec.production_tls_semantics(profile)
    for key in ('verification_enabled', 'verify_value_class', 'ca_source_kind',
                'ca_bundle_sha256', 'production_proxy_present'):
        assert generic[key] == audited[key]
    assert generic_ca == audited_ca
