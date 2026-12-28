"""Verify the public ZIPs and build isolated, pinned vendor copies."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from launch import HERE, ROOT, VENDOR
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
    copies.mkdir(exist_ok=False, parents=True)
    prepare_sources(copies, PLAN['kit1'], study.HERE, study.SYSTEMS)
    prepare_sources(copies, PLAN['runtime'], HERE, {'TLR+S': PLAN['stop']})
    print('Verified all source archives and prepared A, S, D, SD, TLR+S.')


def prepare_sources(copies, commit, patches, configs):
    src = VENDOR / 'src'
    archive = git('archive', '--format=zip', commit+':'+src.as_posix())
    with ZipFile(BytesIO(archive)) as z:
        for arm, config in configs.items():
            target = copies / arm
            z.extractall(target / src)
            for name in config['patches']:
                subprocess.run(['git', 'apply', str(patches/name)], check=True, cwd=target)
            for name, expected in config['sources'].items():
                path = target / src / 'memory_agent/memory' / name
                check(digest(path.read_text(encoding='utf-8')), expected, name)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(sys.argv[2]))
