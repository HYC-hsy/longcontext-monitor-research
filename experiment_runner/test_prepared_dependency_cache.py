"""Dependency-only cache contract; no model, Task or native verifier run."""

import asyncio
import hashlib
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from .evaluation_cache import _archive_index
from .prepared_dependency_cache import (verify_bundle, restore,
                                        verify_script_declarations, offline_effective_script,
                                        _relocated_uv_files, _preflight_script)


class PreparedDependencyCacheTests(unittest.TestCase):
    def test_isolated_cache_leaves_task_links_outside_destination_preflight(self):
        cache = '/tmp/ga-verifier-uv-' + 'a' * 32 + '/cache'
        old = 'root/.cache/uv'
        interpreter = '/root/.local/share/uv/python/bin/python3.13'
        files = {old: {'type': 'directory'},
                 old + '/wheel': {'type': 'symlink', 'target': '/' + old + '/archive'},
                 old + '/python': {'type': 'symlink', 'target': interpreter},
                 old + '/relative': {'type': 'symlink', 'target': 'archive'},
                 'root/.local/bin/uvx': {'type': 'file'}}
        projected = _relocated_uv_files(files, cache)
        self.assertEqual(projected[cache[1:] + '/wheel']['target'], cache + '/archive')
        self.assertEqual(projected[cache[1:] + '/relative']['target'], 'archive')
        self.assertEqual(projected[cache[1:] + '/python']['target'], interpreter)
        script = _preflight_script(projected)
        self.assertNotIn(old.encode(), script)
        self.assertIn(b'unsafe file: root/.local/bin/uvx', script)
        body = b'#!/bin/bash\nuvx pytest --ctrf /logs/verifier/ctrf.json tests\n'
        for coverage in ('apt_curl_uvx', 'uvx'):
            effective = offline_effective_script(body, coverage, verifier_uv_cache=cache)
            self.assertIn(('export UV_CACHE_DIR=' + cache + '\n').encode(), effective)
            self.assertTrue(effective.endswith(body.split(b'\n', 1)[1]))
        with self.assertRaises(ValueError):
            offline_effective_script(body, 'pip', verifier_uv_cache=cache)
        with self.assertRaises(ValueError):
            offline_effective_script(body, 'apt_curl_uvx', verifier_uv_cache='/tmp/../root')

    def test_prepared_evaluator_stays_offline_without_changing_test_suffix(self):
        original = (b'#!/bin/bash\nsource $HOME/.local/bin/env\n'
                    b'uvx -p 3.13 pytest --ctrf /logs/verifier/ctrf.json tests\n')
        effective = offline_effective_script(original, 'apt_curl_uvx')
        self.assertTrue(effective.startswith(
            b'#!/bin/bash\nexport UV_OFFLINE=1\n'
            b'export UV_PYTHON_DOWNLOADS=never\n'
            b'export UV_PYTHON_PREFERENCE=only-managed\n'))
        self.assertEqual(effective.split(b'source $HOME/.local/bin/env\n', 1)[1],
                         original.split(b'source $HOME/.local/bin/env\n', 1)[1])
        with self.assertRaises(ValueError):
            offline_effective_script(original, 'uncovered_original_once')

    def test_official_package_declarations_must_match_bundle(self):
        uv = (b'#!/bin/bash\nuvx \\\n  -p 3.13 \\\n  -w pytest==8.4.1 \\\n'
              b'  pytest --ctrf /logs/verifier/ctrf.json tests\n')
        verify_script_declarations(uv, 'uvx', {'uv_wheels': ['pytest==8.4.1']})
        with self.assertRaisesRegex(ValueError, 'differs'):
            verify_script_declarations(uv, 'uvx', {'uv_wheels': ['pytest==9.0.0']})
        pip = b'#!/bin/bash\npip install pytest==8.4.1 --break-system-packages\n'
        verify_script_declarations(pip, 'pip', {'pip_packages': ['pytest==8.4.1'],
                                                  'pip_flags': ['--break-system-packages']})
        with self.assertRaisesRegex(ValueError, 'differs'):
            verify_script_declarations(pip, 'pip', {'pip_packages': ['pytest==9.0.0'],
                                                     'pip_flags': ['--break-system-packages']})

    def test_pinned_bundle_and_offline_restore_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = root / 'payload.tar'
            content = root / 'uv'
            content.write_bytes(b'synthetic dependency file')
            deb = root / 'curl.deb'
            deb.write_bytes(b'synthetic pinned package')
            uv_files = root / 'uv-cache'
            uv_files.mkdir()
            with tarfile.open(payload, 'w') as archive:
                archive.add(content, 'root/.local/bin/uv', recursive=False)
                archive.add(deb, 'var/cache/evaluation-debs/curl_1_amd64.deb', recursive=False)
                archive.add(uv_files, 'root/.cache/uv', recursive=False)
            manifest = {
                'schema': 'ga20-apt-uv-dependency-prototype-v1',
                'status': 'clean_container_offline_ready',
                'task': 'sample', 'image_repo_digest': 'sample@sha256:' + 'a' * 64,
                'image_id': 'sha256:' + 'a' * 64,
                'original_test_sha256': 'b' * 64,
                'apt': ['curl'], 'uv_wheels': ['pytest==8.4.1'],
                'payload_sha256': hashlib.sha256(payload.read_bytes()).hexdigest(),
                'files': _archive_index(payload),
            }
            manifest_file = root / 'manifest.json'
            manifest_file.write_text(json.dumps(manifest), encoding='utf-8')
            for name in ('builder.exit.json', 'offline.exit.json'):
                (root / name).write_text('{"exit_code": 0}', encoding='utf-8')
            cache = {'bundle_path': str(root),
                     'manifest_sha256': hashlib.sha256(manifest_file.read_bytes()).hexdigest()}
            self.assertEqual(verify_bundle(cache, task='sample',
                image_digest=manifest['image_repo_digest'], image_id=manifest['image_id'],
                original_sha256='b' * 64, coverage='apt_curl_uvx'), manifest)
            with self.assertRaisesRegex(ValueError, 'identity'):
                verify_bundle(cache, task='wrong', image_digest=manifest['image_repo_digest'],
                              image_id=manifest['image_id'], original_sha256='b' * 64,
                              coverage='apt_curl_uvx')
            commands, uploads, receipts = [], [], []

            async def execute(*, command, **_):
                commands.append(command)
                return type('Result', (), {'return_code': 0})()

            async def upload(*, source_path, target_path):
                uploads.append((source_path, target_path))

            asyncio.run(restore(execute, upload, cache, manifest, receipts.append))
            self.assertEqual(len(uploads), 2)
            self.assertTrue(any('sha256sum -c' in cmd for cmd in commands))
            self.assertTrue(any('UV_OFFLINE=1' in cmd for cmd in commands))
            self.assertTrue(any('dpkg -i' in cmd for cmd in commands))
            self.assertTrue(any('curl_1_amd64.deb' in cmd for cmd in commands))
            self.assertFalse(any('*.deb' in cmd for cmd in commands))
            verification = next(cmd for cmd in commands if 'dpkg-query -W' in cmd)
            self.assertIn("-f='${Version}'", verification)
            self.assertFalse(any('apt-get' in cmd or 'curl ' in cmd for cmd in commands))
            self.assertEqual(receipts[-1]['stage'], 'cache_stage_cleanup')

            isolated = '/tmp/ga-verifier-uv-' + 'c' * 32 + '/cache'
            commands.clear()
            receipts.clear()
            uvx = dict(manifest, schema='ga20-uvx-dependency-prototype-v1')
            asyncio.run(restore(execute, upload, cache, uvx, receipts.append,
                                verifier_uv_cache=isolated))
            self.assertIn('cache_isolated_directory', [r['stage'] for r in receipts])
            self.assertTrue(any('--transform=' in cmd and isolated in cmd for cmd in commands))
            self.assertFalse(any('dpkg -i' in cmd for cmd in commands))
            self.assertTrue(any('UV_CACHE_DIR=' + isolated in cmd for cmd in commands))


if __name__ == '__main__':
    unittest.main()
