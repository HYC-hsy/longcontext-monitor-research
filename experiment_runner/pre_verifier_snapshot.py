"""Private, read-only capture of a verifier's actual pre-test filesystem.

Docker export excludes mounts and cannot restore running processes.  The
manifest says so explicitly; a caller must not advertise this as a complete
service checkpoint.  Capturing runs before any official verifier upload.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import time


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def capture(container_id: str, root: Path, *, run_id: str, task_id: str,
            runner=subprocess.run) -> dict:
    """Export real bytes, then read them back before allowing verification.

    The directory must be new.  A failed export remains as a diagnostic and
    prevents the verifier from starting; it is never called a recovery image.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    inspected = runner(['docker', 'inspect', container_id], check=True,
                       capture_output=True, text=True, timeout=60)
    rows = json.loads(inspected.stdout)
    if len(rows) != 1 or rows[0].get('Id') != container_id or not rows[0].get('State', {}).get('Running'):
        raise RuntimeError('pre-verifier container identity or running state differs')
    identity = rows[0]
    filesystem = root / 'container-rootfs.tar'
    runner(['docker', 'export', '--output', str(filesystem), container_id],
           check=True, capture_output=True, timeout=1800)
    if not filesystem.is_file() or filesystem.stat().st_size == 0:
        raise RuntimeError('pre-verifier filesystem export is empty')
    with tarfile.open(filesystem, 'r') as archive:
        members = archive.getmembers()
        if not members:
            raise RuntimeError('pre-verifier filesystem export has no members')
        # Check actual archive bytes, not only the existence of a Docker ID.
        member_count = len(members)
    # Source paths are private and stay only in the controlled local manifest.
    mounts = [{key: mount.get(key) for key in ('Type', 'Destination', 'Source', 'RW', 'Name')}
              for mount in identity.get('Mounts', [])]
    result = {
        'schema': 'pre-verifier-filesystem-v1', 'run_id': run_id, 'task_id': task_id,
        'container_id': container_id, 'image_id': identity['Image'],
        'container_config_sha256': hashlib.sha256(json.dumps(
            identity.get('Config'), sort_keys=True).encode('utf-8')).hexdigest(),
        'captured_at_epoch': time.time(), 'rootfs': filesystem.name,
        'rootfs_bytes': filesystem.stat().st_size,
        'rootfs_sha256': _sha256(filesystem), 'tar_members': member_count,
        'mounts_not_in_export': mounts,
        'restores_filesystem': True, 'restores_mounted_contents': False,
        'restores_running_services': False,
    }
    manifest = root / 'manifest.json'
    manifest.write_text(json.dumps(result, sort_keys=True, indent=2), encoding='utf-8')
    if not verify(root, run_id=run_id):
        raise RuntimeError('pre-verifier filesystem readback failed')
    return result


def verify(root: Path, *, run_id: str) -> bool:
    root = Path(root)
    row = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    image = root / row['rootfs']
    return (row.get('run_id') == run_id and image.is_file() and
            image.stat().st_size == row.get('rootfs_bytes') and
            _sha256(image) == row.get('rootfs_sha256'))
