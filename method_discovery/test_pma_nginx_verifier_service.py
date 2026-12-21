"""Offline guard checks for the native Nginx verifier's required live service."""

import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest

from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013 import (
    pma_harbor_hooks as hooks_module,
)


BASE = 'PID STAT COMMAND\n1 Ss sh -c sleep infinity\n2 S sleep infinity\n'
SERVICE = ('10 Ss nginx: master process nginx\n'
           '11 S nginx: worker process\n'
           '12 S nginx: worker process\n')


def test_only_exact_nginx_master_and_workers_are_eligible():
    expected = [
        {'pid': '10', 'role': 'master', 'command': 'nginx: master process nginx'},
        {'pid': '11', 'role': 'worker', 'command': 'nginx: worker process'},
        {'pid': '12', 'role': 'worker', 'command': 'nginx: worker process'},
    ]
    assert hooks_module._nginx_verifier_service(BASE + SERVICE,
                                                ['10', '11', '12']) == expected
    assert hooks_module._nginx_verifier_service(
        BASE + SERVICE.replace('nginx: master process nginx',
                               'nginx: master process /usr/sbin/nginx'),
        ['10', '11', '12'])[0]['role'] == 'master'
    for extra in ('13 S python /app/late_writer.py\n',
                  '13 S nginx: cache manager process\n',
                  '13 S sh -c nginx\n'):
        assert hooks_module._nginx_verifier_service(
            BASE + SERVICE + extra, ['10', '11', '12', '13']) is None
    assert hooks_module._nginx_verifier_service(
        BASE + '10 Ss nginx: master process nginx\n', ['10']) is None
    assert hooks_module._nginx_verifier_service(
        BASE + SERVICE.replace('11 S', '11 Z'), ['10', '11', '12']) is None


def _verification_fixture(tmp_path, monkeypatch, *, task='nginx-request-logging',
                          live_top=BASE + SERVICE, writers_stopped=False):
    tests = tmp_path / 'tests'
    tests.mkdir()
    script = tests / 'test.sh'
    script.write_text('true\n', encoding='utf-8')
    archive = tmp_path / 'archive'
    archive.mkdir()
    hook = object.__new__(hooks_module.NativeSharedTrialHooks)
    hook.archive = archive
    hook.container_id = 'a' * 64
    hook.baseline_pids = {'1', '2'}
    hook.spec = {
        'run_id': 'offline', 'task_id': task,
        'native_tests_tree_sha256': hooks_module._tree_sha256(tests),
        'native_test_sh_sha256': hashlib.sha256(script.read_bytes()).hexdigest(),
    }
    hook.trial = SimpleNamespace(task=SimpleNamespace(
        paths=SimpleNamespace(tests_dir=tests)))

    async def same_container():
        return hook.container_id

    monkeypatch.setattr(hook, '_main_id', same_container)
    monkeypatch.setattr(hooks_module.subprocess, 'run', lambda *args, **kwargs:
                        SimpleNamespace(returncode=0, stdout=live_top))
    service = hooks_module._nginx_verifier_service(BASE + SERVICE,
                                                   ['10', '11', '12'])
    (archive / 'agent_end_native.json').write_text(json.dumps({
        'run_id': 'offline', 'container_id': hook.container_id,
        'sidecar_clean': True, 'writers_stopped': writers_stopped,
        'verifier_service_processes': service,
    }), encoding='utf-8')
    return hook, archive


def test_unchanged_nginx_service_releases_its_native_verifier(tmp_path, monkeypatch):
    hook, archive = _verification_fixture(tmp_path, monkeypatch)
    asyncio.run(hook.verification_start(None))
    receipt = json.loads((archive / 'verification_released.json').read_text())
    assert [row['pid'] for row in receipt['verifier_service_processes']] == [
        '10', '11', '12']


@pytest.mark.parametrize('task,top', [
    ('other-task', BASE + SERVICE),
    ('nginx-request-logging', BASE + SERVICE + '13 S python /app/late_writer.py\n'),
    ('nginx-request-logging', BASE + SERVICE.replace(
        '11 S nginx: worker process', '11 S nginx: cache manager process')),
    ('nginx-request-logging', BASE + '10 Ss nginx: master process nginx\n'),
])
def test_wrong_task_extra_or_changed_process_blocks_verifier(
        tmp_path, monkeypatch, task, top):
    hook, archive = _verification_fixture(tmp_path, monkeypatch, task=task,
                                          live_top=top)
    with pytest.raises(RuntimeError):
        asyncio.run(hook.verification_start(None))
    assert not (archive / 'verification_released.json').exists()
