"""Real local command execution and environment rendering, without the GUI/LLM."""
import ast
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]


def runtime_functions(tmp_path):
    source = ROOT/'GenericAgent-main/ga.py'
    names = {'code_run', '_stop_code_process', 'get_global_memory'}
    nodes = [n for n in ast.parse(source.read_text(encoding='utf-8')).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    namespace = dict(globals(), script_dir=str(tmp_path),
                     safe_print=lambda *a, **k: None, smart_format=lambda value, **k: value)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), namespace)
    return namespace


def consume(generator):
    while True:
        try:
            next(generator)
        except StopIteration as end:
            return end.value


@pytest.mark.skipif(os.name == 'nt', reason='Linux/macOS command process groups')
@pytest.mark.parametrize('mode', ['timeout', 'cancel', 'parent_exited'])
def test_interrupted_command_cannot_leave_child_writing(tmp_path, mode):
    functions = runtime_functions(tmp_path)
    marker, ready, identities = [tmp_path/name for name in ('late-write', 'ready', 'pids.json')]
    child = (f'from pathlib import Path; import time; Path({str(ready)!r}).write_text("ready"); '
             f'time.sleep(4); Path({str(marker)!r}).write_text("late"); time.sleep(20)')
    parent = ('import os, sys, subprocess, json; from pathlib import Path; '
              f'p=subprocess.Popen([sys.executable,"-c",{child!r}]); '
              f'Path({str(identities)!r}).write_text(json.dumps([os.getpid(),p.pid])); '
              + ('p.wait()' if mode != 'parent_exited' else ''))
    stop = []
    cancel = threading.Event()

    def signal_after_ready():
        while not cancel.wait(.02):
            if ready.exists():
                stop.append(True)
                return

    worker = threading.Thread(target=signal_after_ready, daemon=True)
    unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if mode == 'cancel':
        worker.start()
    started = time.monotonic()
    try:
        result = consume(functions['code_run'](parent, timeout=10 if mode == 'cancel' else 1,
                         cwd=str(tmp_path), code_cwd=str(tmp_path), stop_signal=stop))
        assert ready.exists(), 'Child must actually start before this tests cleanup'
        assert result['status'] == 'error'
        assert ('[Stopped]' if mode == 'cancel' else '[Timeout Error]') in result['stdout']
        # Wait beyond the child's scheduled write, rather than interpreting kill(0)
        # on a zombie as proof that it can still execute.
        time.sleep(max(0, started + 5 - time.monotonic()))
        assert not marker.exists()
        assert unrelated.poll() is None
    finally:
        cancel.set()
        if worker.ident is not None:
            worker.join(timeout=1)
        if identities.exists():
            for pid in json.loads(identities.read_text()):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        unrelated.kill()
        unrelated.wait(timeout=5)


@pytest.mark.parametrize('exit_code', [0, 3])
def test_normal_commands_keep_output_and_exit_status(tmp_path, exit_code):
    result = consume(runtime_functions(tmp_path)['code_run'](
        f'import sys; print("completed"); sys.exit({exit_code})',
        cwd=str(tmp_path), code_cwd=str(tmp_path)))
    assert result['exit_code'] == exit_code and 'completed' in result['stdout']
    assert result['status'] == ('success' if exit_code == 0 else 'error')


@pytest.mark.parametrize('language', ['', 'en'])
def test_system_memory_paths_resolve_from_actual_workspace(tmp_path, monkeypatch, language):
    monkeypatch.setenv('GA_LANG', language)
    code_root, workspace = tmp_path/'runtime', tmp_path/'task'
    (code_root/'assets').mkdir(parents=True)
    (code_root/'memory').mkdir()
    workspace.mkdir()
    suffix = '_en' if language else ''
    structure = f'assets/insight_fixed_structure{suffix}.txt'
    shutil.copyfile(ROOT/'GenericAgent-main'/structure, code_root/structure)
    (code_root/'memory/global_mem_insight.txt').write_text('Utility: ../memory/example.py')
    (code_root/'memory/example.py').write_text('pass')
    (code_root/f'assets/sys_prompt{suffix}.txt').write_text('Unchanged system instructions.')
    namespace = runtime_functions(code_root)
    namespace['lang_suffix'] = suffix
    source = ROOT/'GenericAgent-main/agentmain.py'
    node = next(n for n in ast.parse(source.read_text(encoding='utf-8')).body
                if isinstance(n, ast.FunctionDef) and n.name == 'get_system_prompt')
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), 'exec'), namespace)
    for rendered in [namespace['get_system_prompt'](str(workspace)),
                     namespace['get_global_memory'](str(workspace))]:
        normalized = rendered.replace('\\', '/')
        assert f'cwd = {workspace} (./)'.replace('\\', '/') in normalized
        assert f'[Memory] ({code_root / "memory"})'.replace('\\', '/') in normalized
        assert f'CodeRoot: {code_root}/'.replace('\\', '/') in normalized
        assert '../memory' not in rendered
        utility = rendered.split('Utility: ', 1)[1].splitlines()[0]
        assert (workspace/utility).read_text() == 'pass'


def test_process_receipt_distinguishes_exited_from_live_and_unknown():
    from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013.pma_harbor_hooks import _docker_top_pids
    output = 'PID STAT COMMAND\n1 Ss init\n2 Z python\n3 R python\n4 T python\n'
    assert _docker_top_pids(output) == {'1', '2', '3', '4'}
    assert _docker_top_pids(output, live_only=True) == {'1', '3', '4'}
    with pytest.raises(RuntimeError, match='STAT'):
        _docker_top_pids('PID COMMAND\n3 python', live_only=True)
    with pytest.raises(RuntimeError, match='state'):
        _docker_top_pids('PID STAT COMMAND\n3', live_only=True)


@pytest.mark.parametrize('remaining', [[123], None])
def test_live_or_unknown_processes_still_block_artifact_verification(tmp_path, remaining):
    from method_discovery.curator_supervisor_convergence_v0.pma_full_upstream_ga_v1_20261013.pma_harbor_hooks import NativeSharedTrialHooks
    instance = object.__new__(NativeSharedTrialHooks)
    instance.archive = tmp_path
    (tmp_path/'writer_termination_check.json').write_text(json.dumps({
        'task_owned_pids_preserved': remaining, 'task_owned_zombie_pids': [456]}))
    with pytest.raises(RuntimeError, match='Task-owned processes remain'):
        instance.record_pre_verification_artifacts()
