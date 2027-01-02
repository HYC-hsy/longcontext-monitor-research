"""Serial config frontend; preparation and real execution remain distinct."""
import argparse
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import importlib
import json
import os
from pathlib import Path

from .dataset_catalog import catalog, safe_task
from .methods import resolve, validate_pma_batch_rounds, parse_pma_batch_rounds

DRIVER = 'method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013'
PATH_KEYS = {'ga_source', 'runtime_root', 'worker_python', 'harbor_python',
             'bench_root', 'harbor_source_root', 'python_home'}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def write_new(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write('\n')


def load_config(path):
    path = Path(path).resolve(strict=True)
    config = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(config, dict):
        raise ValueError('configuration must be an object')
    allowed = {'schema', 'dataset', 'method', 'slots', 'environment', 'runtime_policy',
               'native_context_policy', 'research_capture_policy', 'execution',
               'evaluation_bootstrap_protocol', 'evaluation_cache',
               'evaluation_download_retry', 'on_slot_failure', 'runtime_reuse',
               'citation_review_gate', 'citation_review_strategy', 'pma_batch_rounds'}
    if set(config) - allowed or config.get('schema') != 'ga-experiment-plan-v1':
        raise ValueError('unknown configuration schema or keys')
    config['pma_batch_rounds'] = validate_pma_batch_rounds(config.get('pma_batch_rounds', 4))
    if config.get('execution', 'serial') != 'serial':
        raise ValueError('only serial execution is supported')
    protocol = config.get('evaluation_bootstrap_protocol', 'original')
    if protocol not in {'original', 'bootstrap_retry_v1', 'persistent_bundle_v1',
                        'download_retry_v1', 'prepared_dependency_bundle_v1'}:
        raise ValueError('unsupported evaluation bootstrap protocol')
    retry = config.get('evaluation_download_retry')
    if protocol == 'download_retry_v1':
        if retry is None:
            retry = {'max_attempts': 3}
            config['evaluation_download_retry'] = retry
        if (not isinstance(retry, dict) or set(retry) != {'max_attempts'} or
                type(retry['max_attempts']) is not int or not 1 <= retry['max_attempts'] <= 10):
            raise ValueError('download retry requires max_attempts in 1..10')
    elif retry is not None:
        raise ValueError('evaluation_download_retry requires download_retry_v1')
    if config.get('on_slot_failure', 'stop') not in {'stop', 'continue'}:
        raise ValueError('invalid on_slot_failure policy')
    cache = config.get('evaluation_cache')
    if (protocol in {'persistent_bundle_v1', 'prepared_dependency_bundle_v1'}) != (cache is not None):
        raise ValueError('bundle protocol requires exactly one evaluation_cache')
    if cache is not None:
        if protocol == 'persistent_bundle_v1':
            if not isinstance(cache, dict) or set(cache) != {'bundle_path', 'manifest_sha256', 'identity'}:
                raise ValueError('invalid evaluation cache binding')
            from .evaluation_cache import verify_bundle, require_offline_ready
            cache['bundle_path'] = str((path.parent / cache['bundle_path']).resolve(strict=True))
            verify_bundle(cache['bundle_path'], cache['identity'])
            require_offline_ready(cache['bundle_path'], cache['manifest_sha256'])
        else:
            if not isinstance(cache, dict) or set(cache) != {'bundle_path', 'manifest_sha256'}:
                raise ValueError('invalid prepared dependency cache binding')
            cache['bundle_path'] = str((path.parent / cache['bundle_path']).resolve(strict=True))
    reuse = config.get('runtime_reuse')
    if reuse is not None:
        if not isinstance(reuse, dict) or set(reuse) != {
                'baseline_checkout', 'baseline_evidence', 'baseline_config', 'documentation'}:
            raise ValueError('invalid runtime reuse binding')
        for key in ('baseline_checkout', 'baseline_config'):
            reuse[key] = str((path.parent / reuse[key]).resolve(strict=True))
        if not isinstance(reuse['baseline_evidence'], str) or not isinstance(reuse['documentation'], list):
            raise ValueError('invalid runtime reuse evidence or documentation')
    from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013.stateful_runtime_policy import policies
    policies(config)
    env = config.get('environment', {})
    if not isinstance(env, dict) or set(env) - {'paths', 'profiles', 'certifications', 'fake_only'}:
        raise ValueError('invalid environment section')
    if type(env.get('fake_only', False)) is not bool:
        raise ValueError('fake_only must be boolean')
    for section, keys in (('paths', PATH_KEYS), ('profiles', {'task_profile_file', 'pma_profile_file'})):
        mapping = env.get(section, {})
        if not isinstance(mapping, dict) or set(mapping) - keys:
            raise ValueError(f'invalid environment {section}')
    if not isinstance(env.get('certifications', {}), dict):
        raise ValueError('certifications must map method names to directories')
    for name in env.get('certifications', {}):
        resolve(name)
    if not isinstance(config.get('dataset'), dict):
        raise ValueError('dataset must be an object')
    for mapping in (config.get('dataset', {}), env.get('paths', {}),
                    env.get('profiles', {}), env.get('certifications', {})):
        for key in list(mapping):
            if key == 'commit' or key == 'python_home':
                continue
            value = mapping[key]
            if not isinstance(value, str) or not value:
                raise ValueError(f'empty or invalid path: {key}')
            resolved = path.parent / value
            mapping[key] = str(resolved.absolute() if key == 'worker_python' else resolved.resolve())
    return config


def build_plan(config):
    """Only Git public metadata and deterministic parsing, never profile execution."""
    if config.get('schema') != 'ga-experiment-plan-v1' or config.get('execution', 'serial') != 'serial':
        raise ValueError('expected ga-experiment-plan-v1 serial configuration')
    config = {**config, 'pma_batch_rounds': validate_pma_batch_rounds(
        config.get('pma_batch_rounds', 4))}
    slots = config.get('slots')
    if not isinstance(slots, list) or not slots:
        raise ValueError('nonempty slots required')
    normalized = []
    seen = set()
    for row in slots:
        if not isinstance(row, dict) or set(row) - {'task', 'method', 'occurrence'}:
            raise ValueError('invalid slot fields')
        task = safe_task(row.get('task'))
        if (config.get('evaluation_bootstrap_protocol', 'original') in {
                'bootstrap_retry_v1', 'persistent_bundle_v1'}
                and task != 'sqlite-with-gcov'):
            raise ValueError('non-original bootstrap supports only sqlite-with-gcov')
        method = resolve(row.get('method', config.get('method')))
        if protocol := config.get('evaluation_bootstrap_protocol'):
            if protocol == 'prepared_dependency_bundle_v1' and (
                    method.name not in {'ga-only', 'pma-predictive-read-context'} or
                    config.get('environment', {}).get('fake_only') is True):
                raise ValueError('prepared dependency bundle requires a real GA-only or predictive-read PMA slot')
        from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013.citation_gate_config import validate_gate,validate_strategy
        validate_gate(config.get('citation_review_gate'),method.research_candidate,method.condition)
        validate_strategy(config.get('citation_review_gate'),config.get('citation_review_strategy'))
        if 'runtime_reuse' in config and method.research_candidate != 'pma_gap_memory_v0':
            raise ValueError('runtime reuse supports only the gap candidate')
        occurrence = row.get('occurrence', 1)
        if type(occurrence) is not int or occurrence < 1:
            raise ValueError('occurrence must be a positive integer')
        identity = (task, method.name, occurrence)
        if identity in seen:
            raise ValueError('duplicate slot identity')
        seen.add(identity)
        if 'runtime_policy' in config and not method.supports_runtime_policy:
            raise ValueError(f'explicit runtime policy unsupported by adapter {method.name}')
        if any(key in config for key in ('native_context_policy', 'research_capture_policy')) and method.research_candidate != 'pma_stateful_memory_v1':
            raise ValueError(f'stateful transport policy unsupported by adapter {method.name}')
        normalized.append({'task': task, 'method': method.name, 'occurrence': occurrence,
                           'adapter': asdict(method)})
    public = catalog(config['dataset'], [row['task'] for row in normalized])
    by_task = {row['task']: row for row in public['tasks']}
    for row in normalized:
        if row['adapter']['supports_runtime_policy'] and (
                'runtime_policy' in config or row['adapter']['research_candidate'] in {
                    'pma_stateful_memory_v1', 'pma_gap_memory_v0', 'pma_gap_evidence_v1'}):
            from .runtime_policy import resolve_policy
            asset = by_task[row['task']]
            row['requested_runtime_policy'] = config.get('runtime_policy', {})
            try:
                row['effective_runtime_policy'] = resolve_policy(row['requested_runtime_policy'], {
                    'native_agent_seconds': asset['agent_timeout_sec'],
                    'native_verifier_seconds': asset['verifier_timeout_sec']},
                    {'task_turns_max': row['adapter']['task_turns_max']})
            except ValueError as exc:
                raise ValueError(f"{row['method']} runtime_policy: {exc}; fix the config before run") from exc
    body = {'schema': 'ga-experiment-resolved-v1', 'config': config,
            'catalog': public, 'slots': normalized, 'execution_authorized': False}
    return {**body, 'plan_sha256': digest(body)}


def _directory(order, row):
    # Method names are not paths; registration need not enforce filesystem names.
    return f'{order:02d}-{row["task"]}-r{row["occurrence"]}'


@contextmanager
def method_environment(method):
    overrides = method.runtime_environment(os.environ)
    previous = {key: os.environ.get(key) for key in overrides}
    try:
        for key, value in overrides.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _backend():
    return importlib.import_module(DRIVER + '.single_run')


def execute(plan, output, mode, backend=None):
    from importlib import import_module
    controller = import_module(DRIVER + '.run_selection').execute_serial
    config = plan['config']
    pma_batch_rounds = validate_pma_batch_rounds(config.get('pma_batch_rounds', 4))
    env = config.get('environment', {})
    profiles = env.get('profiles', {})
    if set(profiles) != {'task_profile_file', 'pma_profile_file'}:
        raise ValueError('legacy drivers require Task and PMA profile paths')
    paths = env.get('paths', {})
    if mode == 'run' and not PATH_KEYS - {'python_home'} <= paths.keys():
        raise ValueError('run requires all GA/Harbor/worker paths')
    # Existing drivers are fixed to this benchmark commit. Catalog remains general.
    commit = import_module(DRIVER + '.export_official_evaluator').COMMIT
    if config['dataset']['commit'] != commit:
        raise ValueError('legacy execution adapter only supports its pinned dataset commit')
    root = Path(output).resolve()
    if mode == 'run' and not root.exists():
        prepared = execute(plan, root, 'prepare', backend)
        if not succeeded(prepared, len(plan['slots']), 'prepare'):
            return prepared
    if mode == 'run':
        saved = json.loads((root / 'experiment_plan.json').read_text(encoding='utf-8'))
        if saved != plan:
            raise ValueError('configuration/adapter/catalog changed since preparation')
        prep = json.loads((root / 'selection_preparation.json').read_text(encoding='utf-8'))
        if prep['remaining_not_started'] or any(r['status'] != 'prepared_not_authorized' for r in prep['slots']):
            raise ValueError('selection preparation did not complete')
    backend = backend or _backend()

    def prepare_call(directory, row):
        snapshot = root / 'experiment_plan.json'
        if not snapshot.exists():
            write_new(snapshot, plan)
        method = resolve(row['method'])
        args = dict(output=str(directory), task=row['task'], occurrence=row['occurrence'],
                    official_source_git=config['dataset']['source_git'], **profiles,
                    **method.prepare_fields(), fake_only=env.get('fake_only', False),
                    certification_dir=env.get('certifications', {}).get(method.name),
                    candidate_profile_fixture=False, synthetic_pos_fixture=False,
                    frontend_run_identity=True, pma_batch_rounds=pma_batch_rounds)
        if 'requested_runtime_policy' in row:
            args['runtime_policy'] = row['requested_runtime_policy']
        for key in ('native_context_policy', 'research_capture_policy',
                    'citation_review_gate', 'citation_review_strategy'):
            if key in config:
                args[key] = config[key]
        if 'evaluation_bootstrap_protocol' in config:
            args['evaluation_bootstrap_protocol'] = config['evaluation_bootstrap_protocol']
        if 'evaluation_cache' in config:
            args['evaluation_cache'] = config['evaluation_cache']
        if 'evaluation_download_retry' in config:
            args['evaluation_download_retry'] = config['evaluation_download_retry']
        if 'runtime_reuse' in config:
            args['runtime_reuse'] = config['runtime_reuse']
            args['current_config_sha256'] = digest({k: v for k, v in config.items()
                                                   if k != 'runtime_reuse'})
        outcome = backend.prepare(argparse.Namespace(**args))
        from .startup import bind_prepared_identity
        bind_prepared_identity(directory, worker_python=paths.get('worker_python'))
        outcome = json.loads((directory / 'run_identity.json').read_text())
        single = json.loads((directory / 'plan.json').read_text())
        actual_candidate = single.get('research_candidate', single.get('method', 'U'))
        if single.get('condition') != method.condition or actual_candidate != method.research_candidate:
            raise ValueError('driver prepared a different method identity')
        expected_response = 'complete-response-v1' if method.task_complete_response else 'disabled'
        if single.get('task_complete_response_policy', 'disabled') != expected_response:
            raise ValueError('driver prepared a different Task response protocol')
        manifest = json.loads((directory / 'manifest.json').read_text())
        if method.condition != 'P' and any(
                validate_pma_batch_rounds(actual.get('pma_batch_rounds', 4)) !=
                pma_batch_rounds for actual in (single, manifest.get('config', {}), outcome)):
            raise ValueError('driver ignored or changed pma_batch_rounds')
        from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013.citation_gate_config import require_gate_binding,require_strategy_binding
        for actual in (single,manifest.get('config',{})):
            require_gate_binding(config.get('citation_review_gate'),actual,method.research_candidate,method.condition)
            require_strategy_binding(config.get('citation_review_strategy'),actual,config.get('citation_review_gate'))
        expected_bootstrap = config.get('evaluation_bootstrap_protocol', 'original')
        if (single.get('evaluation_bootstrap_protocol', 'original') != expected_bootstrap or
                manifest.get('config', {}).get('evaluation_bootstrap_protocol', 'original') != expected_bootstrap):
            raise ValueError('driver ignored evaluation bootstrap protocol')
        if (single.get('evaluation_cache') != config.get('evaluation_cache') or
                manifest.get('config', {}).get('evaluation_cache') != config.get('evaluation_cache')):
            raise ValueError('driver ignored evaluation cache identity')
        if (single.get('evaluation_download_retry') != config.get('evaluation_download_retry') or
                manifest.get('config', {}).get('evaluation_download_retry') !=
                config.get('evaluation_download_retry')):
            raise ValueError('driver ignored evaluation download retry identity')
        if 'runtime_reuse' in config:
            if (single.get('runtime_reuse') != config['runtime_reuse'] or
                    manifest.get('config', {}).get('runtime_reuse') != config['runtime_reuse']):
                raise ValueError('driver ignored runtime reuse binding')
        if 'effective_runtime_policy' in row:
            if (single.get('runtime_policy') != row['requested_runtime_policy'] or
                    manifest.get('config', {}).get('runtime_policy') != row['effective_runtime_policy']):
                raise ValueError('driver ignored or changed the requested runtime policy')
        if method.research_candidate == 'pma_stateful_memory_v1':
            from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013.stateful_runtime_policy import policies
            expected_policies = policies(config)
            if any(single.get(key) != value or manifest.get('config', {}).get(key) != value
                   for key, value in expected_policies.items()):
                raise ValueError('driver ignored or changed stateful transport policies')
        binding = {'plan_sha256': plan['plan_sha256'], 'slot': row,
                   'manifest_sha256': hashlib.sha256((directory / 'manifest.json').read_bytes()).hexdigest(),
                   'single_plan_sha256': hashlib.sha256((directory / 'plan.json').read_bytes()).hexdigest(),
                   'run_identity_sha256': hashlib.sha256((directory / 'run_identity.json').read_bytes()).hexdigest()}
        write_new(directory / 'frontend_binding.json', binding)
        return outcome

    def run_call(directory, row, authorization):
        binding = json.loads((directory / 'frontend_binding.json').read_text())
        expected = {'plan_sha256': plan['plan_sha256'], 'slot': row,
                    'manifest_sha256': hashlib.sha256((directory / 'manifest.json').read_bytes()).hexdigest(),
                    'single_plan_sha256': hashlib.sha256((directory / 'plan.json').read_bytes()).hexdigest(),
                   'run_identity_sha256': hashlib.sha256((directory / 'run_identity.json').read_bytes()).hexdigest()}
        if 'run_identity_sha256' not in binding:
            expected.pop('run_identity_sha256')
        if binding != expected:
            raise ValueError('prepared slot method/protocol/manifest binding changed')
        stateful_replies = None
        if env.get('fake_only', False) and resolve(row['method']).research_candidate == 'pma_stateful_memory_v1':
            driver = importlib.import_module(DRIVER + '.single_run')
            fixture = Path(driver.__file__).resolve().with_name('stateful_fixture_replies.json')
            actual_hash = hashlib.sha256(fixture.read_bytes()).hexdigest()
            manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
            if manifest.get('stateful_fake_replies_sha256') != actual_hash:
                raise ValueError('stateful fixture replies identity mismatch')
            stateful_replies = str(fixture)
        args = dict(output=str(directory), authorization=str(authorization), **profiles,
                    **paths, official_source_git=config['dataset']['source_git'],
                    zero_model_fixture=env.get('fake_only', False), candidate_profile_fixture=False,
                    stateful_fake_replies=stateful_replies)
        args.setdefault('python_home', 'cpython-3.12.12-linux-x86_64-gnu')
        # Explicit run is the execution intent. The legacy file is a transient
        # internal record, not another approval step; never replace a user file.
        from .startup import internal_binding
        record = internal_binding(directory)
        write_new(authorization, record)
        try:
            with method_environment(resolve(row['method'])):
                return backend.run(argparse.Namespace(**args))
        finally:
            authorization.unlink()


    if mode == 'run':
        # Persist the claim even after failure/crash: uncertainty never means retry.
        write_new(root / 'run_claim.json', {'plan_sha256': plan['plan_sha256'],
                  'pid': os.getpid(), 'execution_intent': 'explicit_run'})
    return controller(plan['slots'], root, mode, prepare_call, run_call, _directory,
                      on_slot_failure=config.get('on_slot_failure', 'stop'),
                      internal_run=True)



def succeeded(results, expected, mode):
    if len(results) != expected:
        return False
    for row in results:
        if mode == 'prepare':
            if row['status'] != 'prepared_not_authorized':
                return False
        elif (row['status'] != 'attempted' or row['result'].get('stop_reason') or
              (row['result'].get('arm') or {}).get('disposition') != 'completed'):
            return False
    return True


def select_experiment(config, *, tasks=None, all_tasks=False, method=None):
    """Apply explicit CLI choices to one shared environment/limits config."""
    if tasks and all_tasks:
        raise ValueError('choose --task or --all-tasks, not both')
    if all_tasks:
        tasks = [row['task'] for row in catalog(config['dataset'])['tasks']]
        if not tasks:
            raise ValueError('dataset contains no runnable tasks')
    if tasks:
        config['slots'] = [{'task': safe_task(task)} for task in tasks]
    if method is not None:
        resolve(method)
        config['method'] = method
        # An explicit method choice applies to every selected slot.
        for slot in config.get('slots', []):
            slot.pop('method', None)
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('catalog', 'plan', 'prepare', 'run'))
    parser.add_argument('--config', required=True)
    parser.add_argument('--output', required=True)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--task', action='append', dest='tasks', metavar='TASK_ID',
                           help='run one task; repeat for an ordered subset')
    selection.add_argument('--all-tasks', action='store_true',
                           help='run every task in the pinned dataset')
    parser.add_argument('--method', help='override the config method for every selected task')
    parser.add_argument('--pma-batch-rounds', type=parse_pma_batch_rounds,
                        help='positive predictive PMA batch interval (default: 4)')
    args = parser.parse_args(argv)
    try:
        config = select_experiment(load_config(args.config), tasks=args.tasks,
                                   all_tasks=args.all_tasks, method=args.method)
        if args.pma_batch_rounds is not None:
            config['pma_batch_rounds'] = args.pma_batch_rounds
        if args.command == 'catalog':
            write_new(args.output, catalog(config['dataset']))
        else:
            plan = build_plan(config)
            from .runtime_policy import print_plan_summary
            print_plan_summary(plan)
            if args.command == 'plan':
                write_new(args.output, plan)
            else:
                results = execute(plan, args.output, args.command)
                if not succeeded(results, len(plan['slots']), args.command):
                    return 1
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f'{type(exc).__name__}: {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
