"""Freeze the actual worker interpreter and SDK dependency closure, without importing SDKs."""
from importlib import metadata
import json
from pathlib import Path
import platform
import subprocess


# Transport, serialization and memory lookup dependencies used by this worker.
ROOT_PACKAGES = ('litellm', 'httpx', 'pydantic', 'openai', 'tenacity',
                 'rank-bm25', 'shortuuid', 'Jinja2', 'PyYAML', 'packaging')


def environment_identity():
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    packages, pending = {}, list(ROOT_PACKAGES)
    while pending:
        name = canonicalize_name(pending.pop())
        if name in packages:
            continue
        distribution = metadata.distribution(name)
        packages[name] = distribution.version
        for raw in distribution.requires or []:
            requirement = Requirement(raw)
            if requirement.marker is None or requirement.marker.evaluate({'extra': ''}):
                pending.append(requirement.name)
    return {'schema': 'pma-worker-environment-v1',
            'python': platform.python_version(), 'implementation': platform.python_implementation(),
            'system': platform.system(), 'machine': platform.machine(),
            'packages': dict(sorted(packages.items()))}


def probe_worker(python):
    if not python:
        raise ValueError('prepare requires environment.paths.worker_python for this PMA method')
    executable = Path(python).absolute()  # Resolving a venv symlink selects the base interpreter.
    if not executable.is_file():
        raise FileNotFoundError(executable)
    result = subprocess.run([str(executable), '-I', str(Path(__file__).resolve())],
                            capture_output=True, text=True, timeout=30, check=True)
    return json.loads(result.stdout)


def require_same_environment(expected, actual):
    if not isinstance(expected, dict) or expected.get('schema') != 'pma-worker-environment-v1':
        raise RuntimeError('worker environment identity is missing; prepare a new run')
    if expected != actual:
        raise RuntimeError('worker Python/SDK dependencies changed; prepare and validate a new environment')


if __name__ == '__main__':
    print(json.dumps(environment_identity(), sort_keys=True))
