import json
from pathlib import Path
import subprocess
import tarfile

from experiment_runner.pre_verifier_snapshot import capture, verify


def test_export_persists_real_bytes_and_survives_source_cleanup(tmp_path):
    source = tmp_path / 'workspace.py'
    source.write_text('final artifact\n', encoding='utf-8')
    original = source.read_bytes()
    root = tmp_path / 'snapshot'

    def fake_docker(argv, **_kwargs):
        if argv[1] == 'inspect':
            row = {'Id': 'container-123', 'Image': 'sha256:base',
                   'State': {'Running': True}, 'Mounts': [
                       {'Type': 'volume', 'Destination': '/run/model-channel',
                        'RW': False, 'Name': 'private-volume'}]}
            return subprocess.CompletedProcess(argv, 0, json.dumps([row]), '')
        assert argv[1:3] == ['export', '--output']
        with tarfile.open(argv[3], 'w') as tar:
            tar.add(source, arcname='app/workspace.py')
        return subprocess.CompletedProcess(argv, 0, b'', b'')

    result = capture('container-123', root, run_id='run-1', task_id='task-1',
                     runner=fake_docker)
    source.unlink()
    assert verify(root, run_id='run-1')
    assert not verify(root, run_id='other-run')
    with tarfile.open(root / result['rootfs']) as tar:
        assert tar.extractfile('app/workspace.py').read() == original
    assert result['restores_running_services'] is False
    assert result['restores_mounted_contents'] is False


def test_corrupt_export_is_rejected(tmp_path):
    root = tmp_path / 'snapshot'

    def fake_docker(argv, **_kwargs):
        if argv[1] == 'inspect':
            return subprocess.CompletedProcess(argv, 0, json.dumps([{
                'Id': 'container-123', 'Image': 'sha256:base',
                'State': {'Running': True}, 'Mounts': []}]), '')
        Path(argv[3]).write_bytes(b'not a tar')
        return subprocess.CompletedProcess(argv, 0, b'', b'')

    try:
        capture('container-123', root, run_id='run-1', task_id='task-1',
                runner=fake_docker)
    except tarfile.TarError:
        pass
    else:
        raise AssertionError('corrupt snapshot accepted')
