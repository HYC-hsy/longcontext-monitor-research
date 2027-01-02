"""Derive ten GA-only configs from the actual matched C configs; no model or task calls."""
import argparse
import hashlib
import json
from pathlib import Path

from experiment_runner.__main__ import load_config, write_new

ROOT = Path(__file__).resolve().parents[2]
TASKS = (
    'reshard-c4-data', 'merge-diff-arc-agi-task', 'largest-eigenval',
    'query-optimize', 'nginx-request-logging', 'break-filter-js-from-html',
    'kv-store-grpc', 'db-wal-recovery', 'fix-ocaml-gc', 'circuit-fibsqrt',
)
DATASET = '2fd12b88aafdd04a52c298e3940bcb189f9766d6'
BUDGET = {'agent_timeout': 'uncapped', 'task_turns': 'uncapped',
          'verifier_timeout': 'official'}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def derive(paths, output):
    output = output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError('Use a fresh private config directory outside the checkout')
    if len(paths) != len(TASKS):
        raise ValueError('Supply the ten actual C single-task configurations')
    matched = {}
    for path in paths:
        path = path.resolve(strict=True)
        source_hash = sha(path)
        cfg = load_config(path)
        if sha(path) != source_hash:
            raise ValueError('C config changed while reading')
        slots = cfg.get('slots', [])
        if len(slots) != 1:
            raise ValueError('C config must contain exactly one slot')
        slot = slots[0]
        task = slot.get('task')
        if (task not in TASKS or task in matched or
                slot.get('method', cfg.get('method')) != 'pma-predictive-read-context' or
                slot.get('occurrence', 1) != 1 or
                cfg.get('dataset', {}).get('commit') != DATASET or
                cfg.get('runtime_policy') != BUDGET or
                cfg['environment'].get('fake_only', False) or
                cfg.get('evaluation_bootstrap_protocol') != 'prepared_dependency_bundle_v1' or
                any(k in cfg for k in ('runtime_reuse', 'citation_review_gate', 'citation_review_strategy'))):
            raise ValueError(f'Not the frozen C single-task configuration: {task}')
        cache = cfg['evaluation_cache']
        if sha(Path(cache['bundle_path']) / 'manifest.json') != cache['manifest_sha256']:
            raise ValueError(f'C dependency manifest changed: {task}')
        cfg.pop('method', None)
        slot['method'] = 'ga-only'
        cfg['environment']['paths']['ga_source'] = str(ROOT / 'GenericAgent-main')
        cfg['environment']['paths']['bench_root'] = str(ROOT / 'long_context_bench')
        matched[task] = (cfg, source_hash)
    if set(matched) != set(TASKS):
        raise ValueError('C configs do not cover the frozen ten tasks')
    output.mkdir(parents=True, exist_ok=False)
    ledger = []
    for n, task in enumerate(TASKS, 1):
        cfg, original = matched[task]
        path = output / f'{n:02d}.json'
        write_new(path, cfg)
        ledger.append({'sequence': n, 'task': task, 'c_config_sha256': original,
                       'control_config_sha256': sha(path),
                       'dependency_manifest_sha256': cfg['evaluation_cache']['manifest_sha256']})
    write_new(output / 'PAIRING.json', ledger)
    print('Generated 10 private GA-only configurations. No Task or model started.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('c_configs', nargs=10, type=Path)
    args = parser.parse_args()
    derive(args.c_configs, args.output)
