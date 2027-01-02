"""Pinned, dependency-only bundles for frozen GA native evaluations.

Bundles are built in disposable base-image containers. They contain no Task
workspace, verifier tests, model traffic or scoring output. The host verifies
the exact bundle before preparation; the verifier restores it only after the
agent writers have stopped and before the official test script starts.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shlex
from tempfile import TemporaryDirectory
import uuid

from .evaluation_cache import _archive_index

PROTOCOL = 'prepared_dependency_bundle_v1'


UV_CACHE_PREFIX = 'root/.cache/uv'


def new_verifier_uv_cache() -> str:
    return '/tmp/ga-verifier-uv-' + uuid.uuid4().hex + '/cache'


def _relocated_uv_files(files, destination):
    if not re.fullmatch(r'/tmp/ga-verifier-uv-[a-f0-9]{32}/cache', destination):
        raise ValueError('invalid isolated verifier cache path')
    if files.get(UV_CACHE_PREFIX, {}).get('type') != 'directory':
        raise ValueError('bundle has no uv cache directory')

    def relocate(name, source, target):
        if name == source or name.startswith(source + '/'):
            return target + name[len(source):]
        return name

    return {relocate(name, UV_CACHE_PREFIX, destination[1:]):
            ({**row, 'target': relocate(row['target'], '/' + UV_CACHE_PREFIX, destination)}
             if row['type'] == 'symlink' else row)
            for name, row in files.items()}


def offline_effective_script(effective: bytes, coverage: str, *, verifier_uv_cache=None) -> bytes:
    """Keep the official test suffix intact while using the accepted offline bundle."""
    if coverage not in {'apt_curl_uvx', 'uvx', 'pip'} or not effective.startswith(b'#!/bin/bash\n'):
        raise ValueError('unsupported prepared evaluator script')
    if b'\r' in effective:
        raise ValueError('prepared evaluator script must use LF')
    cache_env = b''
    if verifier_uv_cache is not None:
        if coverage not in {'apt_curl_uvx', 'uvx'} or not re.fullmatch(
                r'/tmp/ga-verifier-uv-[a-f0-9]{32}/cache', verifier_uv_cache):
            raise ValueError('invalid isolated verifier cache binding')
        cache_env = ('export UV_CACHE_DIR=' + verifier_uv_cache + '\n').encode('ascii')
    return (b'#!/bin/bash\nexport UV_OFFLINE=1\n'
            b'export UV_PYTHON_DOWNLOADS=never\n'
            b'export UV_PYTHON_PREFERENCE=only-managed\n' + cache_env +
            effective[len(b'#!/bin/bash\n'):])


SCHEMAS = {
    'apt_curl_uvx': 'ga20-apt-uv-dependency-prototype-v1',
    'pip': 'ga20-pip-dependency-prototype-v1',
    'uvx': 'ga20-uvx-dependency-prototype-v1',
}
SAFE = re.compile(r'[A-Za-z0-9_.+\-=]+\Z')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_bundle(cache, *, task, image_digest, image_id, original_sha256,
                  coverage):
    """Check frozen identity, offline acceptance, tar bytes and safe members."""
    if not isinstance(cache, dict) or set(cache) != {'bundle_path', 'manifest_sha256'}:
        raise ValueError('invalid prepared dependency cache binding')
    supplied = Path(cache['bundle_path'])
    if supplied.is_symlink():
        raise ValueError('prepared dependency cache must not be a symlink')
    root = supplied.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('prepared dependency cache must be a real directory')
    manifest_path, payload = root / 'manifest.json', root / 'payload.tar'
    if not re.fullmatch(r'[0-9a-f]{64}', cache['manifest_sha256']) or \
            sha(manifest_path) != cache['manifest_sha256']:
        raise ValueError('prepared dependency manifest hash differs')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if (manifest.get('schema') != SCHEMAS.get(coverage) or
            manifest.get('status') != 'clean_container_offline_ready' or
            manifest.get('task') != task or
            manifest.get('image_repo_digest') != image_digest or
            manifest.get('image_id') != image_id or
            manifest.get('original_test_sha256') != original_sha256 or
            not re.fullmatch(r'[0-9a-f]{64}', str(manifest.get('payload_sha256'))) or
            sha(payload) != manifest['payload_sha256'] or
            _archive_index(payload) != manifest.get('files')):
        raise ValueError('prepared dependency bundle identity or bytes differ')
    package_field = 'pip_packages' if coverage == 'pip' else 'uv_wheels'
    packages = manifest.get(package_field)
    if not isinstance(packages, list) or not packages or any(
            not isinstance(item, str) or not SAFE.fullmatch(item) or '==' not in item
            for item in packages):
        raise ValueError('prepared dependency package identity invalid')
    if coverage == 'pip' and (not isinstance(manifest.get('pip_flags'), list) or
            any(flag != '--break-system-packages' for flag in manifest['pip_flags'])):
        raise ValueError('prepared pip flags invalid')
    if coverage == 'apt_curl_uvx' and (not isinstance(manifest.get('apt'), list) or
            not manifest['apt'] or any(not SAFE.fullmatch(item) for item in manifest['apt'])):
        raise ValueError('prepared apt package identity invalid')
    for name in ('builder.exit.json', 'offline.exit.json'):
        if json.loads((root / name).read_text(encoding='utf-8')) != {'exit_code': 0}:
            raise ValueError('prepared dependency builder or offline check failed')
    return manifest


def verify_script_declarations(original: bytes, coverage: str, manifest: dict) -> None:
    """A cache must install precisely the official script's declared packages.

    The original test body and scorer remain byte-for-byte unchanged.  Unknown
    declaration shapes fail closed instead of accepting a plausible cache.
    """
    if coverage in {'uvx', 'apt_curl_uvx'}:
        packages = [item.decode('ascii') for item in re.findall(
            rb'(?m)^  -w ([A-Za-z0-9_.+\-]+==[A-Za-z0-9_.+\-]+) \\\n', original)]
        if not packages or packages != manifest.get('uv_wheels'):
            raise ValueError('prepared uv package list differs from official script')
    elif coverage == 'pip':
        lines = [line for line in original.splitlines() if line.startswith(b'pip install ')]
        if len(lines) != 1:
            raise ValueError('official pip dependency declaration unavailable')
        tokens = shlex.split(lines[0].decode('ascii'))[2:]
        packages = [item for item in tokens if not item.startswith('--')]
        flags = [item for item in tokens if item.startswith('--')]
        if packages != manifest.get('pip_packages') or flags != manifest.get('pip_flags'):
            raise ValueError('prepared pip package list differs from official script')
    else:
        raise ValueError('unsupported prepared dependency coverage')


def _preflight_script(files):
    """Check only paths the archive will touch, not unrelated base-image links."""
    parents = set()
    for name in files:
        parents.update(str(parent) for parent in PurePosixPath(name).parents
                       if str(parent) != '.')
    lines = ['#!/bin/sh', 'set -eu']
    detach = []
    for name in sorted(parents, key=lambda path: (path.count('/'), path)):
        path = shlex.quote('/' + name)
        lines.append(f'if [ -L {path} ] || {{ [ -e {path} ] && [ ! -d {path} ]; }}; '
                     f'then echo {shlex.quote("unsafe parent: " + name)} >&2; exit 3; fi')
    for name, row in sorted(files.items()):
        path = shlex.quote('/' + name)
        if row['type'] == 'symlink':
            target = shlex.quote(row['target'])
            lines.append(f'if [ -e {path} ] && [ ! -L {path} ]; '
                         f'then echo {shlex.quote("unsafe link: " + name)} >&2; exit 3; fi')
            lines.append(f'if [ -L {path} ] && [ "$(readlink {path})" != {target} ]; '
                         f'then echo {shlex.quote("different link: " + name)} >&2; exit 3; fi')
        elif row['type'] == 'file':
            lines.append(f'if [ -L {path} ] || {{ [ -e {path} ] && [ ! -f {path} ]; }}; '
                         f'then echo {shlex.quote("unsafe file: " + name)} >&2; exit 3; fi')
            # GNU tar may otherwise mutate a hardlinked base-image file outside
            # this cache path. Detach only after every destination is checked.
            temporary = shlex.quote('/' + name + '.XXXXXX')
            detach.append(f'if [ -f {path} ] && [ "$(stat -c %h {path})" != 1 ]; '
                          f'then t=$(mktemp {temporary}); cp -p -- {path} "$t"; '
                          f'mv -f -- "$t" {path}; fi')
        else:
            lines.append(f'if [ -L {path} ] || {{ [ -e {path} ] && [ ! -d {path} ]; }}; '
                         f'then echo {shlex.quote("unsafe directory: " + name)} >&2; exit 3; fi')
    return ('\n'.join(lines + detach) + '\n').encode('utf-8')


async def restore(exec_command, upload_file, cache, manifest, record, *, verifier_uv_cache=None):
    """Upload a verified bundle into this verifier, install offline, clean stage."""
    root = Path(cache['bundle_path'])
    remote = '/tmp/ga-eval-deps-' + uuid.uuid4().hex
    files = manifest['files']
    transform = ''
    if verifier_uv_cache is not None:
        if manifest['schema'] not in {SCHEMAS['apt_curl_uvx'], SCHEMAS['uvx']}:
            raise ValueError('isolated cache unsupported for this bundle schema')
        files = _relocated_uv_files(files, verifier_uv_cache)
        # Relocate members and absolute cache-local link targets; keep paths
        # to the pinned interpreter and relative cache links unchanged.
        prefix = r'root/\.cache/uv\($\|/\)'
        expression = (f'flags=rsh;s@^{prefix}@{verifier_uv_cache[1:]}\\1@;'
                      f's@^/{prefix}@{verifier_uv_cache}\\1@')
        transform = ' --transform=' + shlex.quote(expression)

    async def execute(stage, command):
        result = await exec_command(command=command, user='root', timeout_sec=600)
        receipt = {'stage': stage, 'protocol': PROTOCOL, 'return_code': result.return_code}
        if stage == 'cache_destination_preflight' and result.return_code == 3:
            match = re.fullmatch(r'(unsafe parent|unsafe file|unsafe link|different link|unsafe directory): ([A-Za-z0-9_./+=-]+)',
                                 (getattr(result, 'stderr', None) or '').strip())
            if match:
                receipt.update(conflict_kind=match[1], conflict_path=match[2])
        record(receipt)
        if result.return_code:
            raise RuntimeError(stage + ' failed; dependency bundle not ready')

    await execute('cache_stage', 'mkdir -m 700 ' + remote)
    try:
        if verifier_uv_cache is not None:
            await execute('cache_isolated_directory', 'mkdir -m 700 -- ' + str(PurePosixPath(verifier_uv_cache).parent))
        await upload_file(source_path=root / 'payload.tar', target_path=remote + '/payload.tar')
        expected = manifest['payload_sha256']
        await execute('cache_readback',
                      f'echo "{expected}  {remote}/payload.tar" | sha256sum -c -')
        with TemporaryDirectory(prefix='ga-eval-preflight-') as temporary:
            script = Path(temporary) / 'preflight.sh'
            script.write_bytes(_preflight_script(files))
            await upload_file(source_path=script, target_path=remote + '/preflight.sh')
            await execute('cache_preflight_readback',
                f'echo "{sha(script)}  {remote}/preflight.sh" | sha256sum -c -')
        await execute('cache_destination_preflight', 'sh ' + remote + '/preflight.sh')
        await execute('cache_restore',
                      f'tar --no-same-owner{transform} -xf {remote}/payload.tar -C /')
        schema = manifest['schema']
        if schema == SCHEMAS['apt_curl_uvx']:
            debs = sorted('/' + name for name, row in manifest['files'].items()
                          if name.startswith('var/cache/evaluation-debs/') and
                          name.endswith('.deb') and row['type'] == 'file')
            if not debs:
                raise RuntimeError('prepared dependency manifest lists no deb files')
            explicit_debs = ' '.join(shlex.quote(path) for path in debs)
            await execute('cache_deb_install',
                          'dpkg -i -- ' + explicit_debs)
            await execute('cache_deb_verify',
                          'set -eu; for f in ' + explicit_debs + '; do '
                          'p=$(dpkg-deb -f "$f" Package); '
                          'v=$(dpkg-deb -f "$f" Version); '
                          "test \"$(dpkg-query -W -f='${Version}' \"$p\")\" = \"$v\"; "
                          'done')
        if schema == SCHEMAS['pip']:
            wheels = sorted('/' + name for name, row in manifest['files'].items()
                            if name.startswith('var/cache/evaluation-debs/wheels/') and
                            name.endswith('.whl') and row['type'] == 'file')
            if not wheels:
                raise RuntimeError('prepared dependency manifest lists no wheel files')
            flags = ' '.join(shlex.quote(item) for item in manifest['pip_flags'])
            await execute('cache_pip_install',
                          'pip install --no-index --no-deps ' + flags + ' ' +
                          ' '.join(shlex.quote(path) for path in wheels))
            expected = sorted({tuple(Path(path).name.split('-')[:2]) for path in wheels})
            checks = '; '.join(
                'assert m.version(' + repr(name.replace('_', '-')) + ') == ' + repr(version)
                for name, version in expected)
            await execute('cache_pip_verify',
                          'python -c ' + shlex.quote('import importlib.metadata as m; ' + checks))
        else:
            wheels = ' '.join('-w ' + shlex.quote(item)
                              for item in manifest['uv_wheels'])
            uvx = ('/root/.local/bin/uvx' if schema == SCHEMAS['apt_curl_uvx']
                   else 'uvx')
            await execute('cache_uv_offline_check',
                          'HOME=/root UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never '
                          'UV_PYTHON_PREFERENCE=only-managed ' +
                          (f'UV_CACHE_DIR={verifier_uv_cache} ' if verifier_uv_cache else '') + uvx +
                          ' --offline -p 3.13 ' + wheels +
                          " python -c 'import sys; print(sys.version.split()[0])'")
    finally:
        await execute('cache_stage_cleanup', 'rm -rf -- ' + remote)
