"""Verify or retrieve the public ZIPs and build the four isolated, pinned vendor copies."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from launch import ROOT, VENDOR
from replay import PLAN, check, digest, study


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def prepare(inputs, copies):
    inputs.mkdir(exist_ok=True, parents=True)
    for src in study.PLAN['sources']:
        path = inputs / Path(src['path']).name
        data = path.read_bytes() if path.exists() else git('show', src['ref']+':'+src['path'])
        check(sha256(data).hexdigest(), src['sha256'], path.name)
        if not path.exists():
            with path.open('xb') as f:
                f.write(data)
    if copies.resolve().is_relative_to(ROOT):
        raise ValueError('create fresh copies outside the checkout')
    src = VENDOR / 'src'
    archive = git('archive', '--format=zip', PLAN['kit1']+':'+src.as_posix())
    copies.mkdir(exist_ok=False, parents=True)
    with ZipFile(BytesIO(archive)) as z:
        for arm, config in study.SYSTEMS.items():
            target = copies / arm
            z.extractall(target / src)
            for name in config['patches']:
                subprocess.run(['git', 'apply', str(study.HERE/name)], check=True, cwd=target)
            for name, expected in config['sources'].items():
                path = target / src / 'memory_agent/memory' / name
                check(digest(path.read_text(encoding='utf-8')), expected, name)
    print('Verified all source archives and prepared A, S, D, SD.')


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
