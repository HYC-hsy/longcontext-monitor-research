"""Actual worker identity, prepared binding, and drift rejection; no SDK calls."""
import copy
import hashlib
import importlib
import json
import sys

import pytest

from worker_environment import environment_identity, probe_worker, require_same_environment


def test_isolated_probe_matches_running_interpreter():
    identity = environment_identity()
    assert probe_worker(sys.executable) == identity
    assert {'litellm', 'httpx', 'httpcore', 'pydantic', 'openai', 'tenacity'} <= identity['packages'].keys()
    assert 'apikey' not in json.dumps(identity).lower()


@pytest.mark.parametrize('change', ['python', 'package', 'missing', 'removed'])
def test_drift_is_rejected(change):
    expected = environment_identity()
    actual = copy.deepcopy(expected)
    if change == 'python':
        actual['python'] = 'different'
    elif change == 'package':
        actual['packages']['litellm'] = 'different'
    elif change == 'removed':
        actual['packages'].pop('httpcore')
    else:
        expected = None
    with pytest.raises(RuntimeError, match='worker'):
        require_same_environment(expected, actual)


def test_prepare_binds_worker_not_frontend_and_rehashes_manifest(tmp_path, monkeypatch):
    from experiment_runner import startup
    module = importlib.import_module(startup.DRIVER + '.worker_environment')
    selected = []
    identity = environment_identity()
    def probe(python):
        selected.append(python)
        return identity
    monkeypatch.setattr(module, 'probe_worker', probe)
    monkeypatch.setattr(startup, 'code_identity', lambda _: {'code_commit': 'synthetic'})
    manifest = tmp_path/'manifest.json'
    manifest.write_text(json.dumps({'planned_order': [
        {'research_candidate': 'pma_predictive_read_context_v1'}]}))
    run_identity = tmp_path/'run_identity.json'
    run_identity.write_text('{}')
    startup.bind_prepared_identity(tmp_path, worker_python='selected-worker')
    assert selected == ['selected-worker']
    assert json.loads(manifest.read_text())['worker_environment'] == identity
    assert json.loads(run_identity.read_text())['manifest_sha256'] == hashlib.sha256(manifest.read_bytes()).hexdigest()


def test_missing_worker_is_not_silently_replaced_by_frontend():
    with pytest.raises(ValueError, match='worker_python'):
        probe_worker(None)


def test_worker_rejects_environment_drift_before_constructing_models(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    import worker_main

    requests, responses = tmp_path/'spool/requests', tmp_path/'spool/responses'
    requests.mkdir(parents=True)
    responses.mkdir()
    expected = environment_identity()
    expected['packages']['litellm'] = 'different'
    monkeypatch.setenv('PMA_EXPECTED_WORKER_ENVIRONMENT', json.dumps(expected))
    monkeypatch.delenv('PMA_MEMORY_PROFILE_FILE', raising=False)
    def unexpected(*args, **kwargs):
        pytest.fail('Model constructed before rejecting dependency drift')
    monkeypatch.setattr(worker_main, 'construct_upstream', unexpected)
    args = SimpleNamespace(deadline_epoch=None, research_candidate='pma_predictive_read_context_v1',
        requests=str(requests), responses=str(responses), private_root=str(tmp_path/'private'),
        fake_memory=False)
    with pytest.raises(RuntimeError, match='dependencies changed'):
        asyncio.run(worker_main.serve(args))


def test_frontend_preserves_virtualenv_executable_path(tmp_path):
    from pathlib import Path
    from experiment_runner.__main__ import load_config

    config = tmp_path/'config.json'
    config.write_text(json.dumps({'schema': 'ga-experiment-plan-v1', 'dataset': {},
        'environment': {'paths': {'worker_python': sys.executable}}}))
    loaded = load_config(config)
    assert loaded['environment']['paths']['worker_python'] == str(Path(sys.executable).absolute())
