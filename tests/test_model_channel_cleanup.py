"""Abnormal teardown using a real Compose bundle and a simulated Docker CLI."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013 import (
    live_launcher, offline_launcher,
)


def test_live_bundle_labels_only_its_channel(tmp_path, monkeypatch):
    source = tmp_path / 'agent'
    source.mkdir()
    task_profile = tmp_path / 'profile.py'
    task_profile.write_text("test = dict(apibase='https://example.invalid', model='test', apikey='fake')")
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({
        'schema': 'pma-ga-live-manifest-v5', 'execution_authorized': False,
        'assets': {'example': {'image_tag': 'fixture', 'image_id': 'a', 'repo_digest': 'b',
                               'public_members': []}}}))
    root = tmp_path / 'run'
    args = SimpleNamespace(run_root=root, run_id='synthetic', condition='B', task='example',
                           manifest=manifest, official_source_git=source, ga_source=source,
                           task_profile_file=task_profile, task_profile='test',
                           runtime_root=tmp_path, python_home='python')
    monkeypatch.setattr(offline_launcher, 'materialize_public',
                        lambda src, name, task, members, registered: task.mkdir())
    monkeypatch.setattr(offline_launcher, 'image_identity',
                        lambda tag: {'image_id': 'a', 'repo_digests': ['b']})
    offline_launcher._prepare_common(args, fake_gateway=False)
    compose = json.loads((root / 'bundle/isolation.compose.json').read_text())
    assert compose['volumes']['model-channel']['labels'] == {'io.pma.run-id': args.run_id}


@pytest.mark.parametrize('scenario,expected', [
    ('unused', 'clean'), ('already-gone', 'clean'), ('read-only-check', 'remaining'),
    ('wrong-run', 'remaining'), ('wrong-project', 'remaining'), ('unlabelled', 'remaining'),
    ('other-run-identity', 'remaining'), ('ambiguous', 'remaining'),
    ('other-mount', 'remaining'), ('different-source', 'remaining'), ('attached', 'remaining'),
    ('ps-failed', 'unknown'), ('rm-failed', 'unknown'), ('still-present', 'remaining'),
])
def test_channel_cleanup_requires_exact_ownership_and_rechecks_removal(
        tmp_path, monkeypatch, scenario, expected):
    name = 'public_task__abc__env_model-channel'
    labels = {'io.pma.run-id': 'run', 'com.docker.compose.project': 'public_task__abc__env',
              'com.docker.compose.volume': 'model-channel'}
    mount = {'Name': name, 'Type': 'volume', 'Destination': '/run/model-channel',
             'RW': False, 'Source': '/volumes/channel/_data'}
    volume = {'Name': name, 'Mountpoint': mount['Source'], 'Labels': labels}
    if scenario == 'wrong-run':
        labels['io.pma.run-id'] = 'other'
    if scenario == 'wrong-project':
        labels['com.docker.compose.project'] = 'other'
    if scenario == 'unlabelled':
        volume['Labels'] = None
    if scenario == 'other-mount':
        mount['Destination'] = '/data'
    if scenario == 'different-source':
        mount['Source'] = '/elsewhere'
    archive = tmp_path / 'archive'
    archive.mkdir()
    identity = {'run_id': 'run', 'mounts': [mount]}
    if scenario == 'other-run-identity':
        identity['run_id'] = 'another-run'
    if scenario == 'ambiguous':
        identity['mounts'].append(dict(mount))
    (archive / 'agent_start_identity.json').write_text(json.dumps(identity))
    calls = []

    def docker(command, **kwargs):
        calls.append(command)
        if command == ['docker', 'volume', 'inspect', name]:
            if scenario == 'already-gone' or (scenario == 'unused' and len(calls) > 1):
                return subprocess.CompletedProcess(command, 1, '', 'no such volume')
            return subprocess.CompletedProcess(command, 0, json.dumps([volume]), '')
        assert kwargs['check']
        if command == ['docker', 'ps', '-aq', '--filter', f'volume={name}']:
            if scenario == 'ps-failed':
                raise subprocess.TimeoutExpired(command, 30)
            return subprocess.CompletedProcess(command, 0, 'stopped-id' if scenario == 'attached' else '')
        assert command == ['docker', 'volume', 'rm', name]
        if scenario == 'rm-failed':
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, name)

    monkeypatch.setattr(live_launcher.subprocess, 'run', docker)
    run_id = None if scenario == 'read-only-check' else 'run'
    status = live_launcher._owned_volume_clearance(tmp_path, run_id)
    assert status['status'] == expected
    assert sum('rm' in cmd for cmd in calls) == int(scenario in ('unused', 'rm-failed', 'still-present'))
    if scenario in ('unused', 'still-present'):
        assert calls[-1] == calls[0] and len(calls) == 4
        assert status['removed'] == ([name] if scenario == 'unused' else [])
