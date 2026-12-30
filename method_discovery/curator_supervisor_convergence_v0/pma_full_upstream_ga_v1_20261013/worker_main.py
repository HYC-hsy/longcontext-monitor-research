"""Host-side one-task PMA worker; never installed inside the GA container."""

from __future__ import annotations

import argparse
import asyncio
import copy
from contextvars import ContextVar
import hashlib
import inspect
import json
import os
from pathlib import Path
import signal
import time
from types import SimpleNamespace

import httpx

from episode import PMAEpisode, construct_upstream
from event_spool import EventDispatcher
from memory_agent.memory_enabled_agent import MemoryEnabledTerminus2
from harbor.agents.terminus_2.terminus_2 import Terminus2
from provider_response_sidecar import ResponseSidecar


class PMAAuditIntegrityError(BaseException):
    """Must cross the upstream `except Exception` phase-silence handler."""


def transport_exception_metadata(exc: BaseException) -> dict:
    """No URL or message text: a stage is known only when a type proves it."""
    chain, seen, cause = [], set(), exc
    while cause is not None and id(cause) not in seen and len(chain) < 8:
        seen.add(id(cause))
        chain.append(type(cause).__name__)
        cause = cause.__cause__ or cause.__context__
    phase = ('dns' if 'gaierror' in chain else
             'tls' if any('SSL' in name or 'TLS' in name for name in chain) else
             'response_read' if type(exc).__name__ == 'ReadError' else
             'connect_or_proxy_unknown' if type(exc).__name__ == 'ConnectError'
             else 'unknown')
    return {'transport_error_type': type(exc).__name__,
            'transport_exception_chain_types': chain,
            'transport_failure_phase': phase}


def append_private_audit(path: Path, row: dict) -> None:
    try:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True,
                                    default=str) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    except Exception as exc:
        raise PMAAuditIntegrityError("private PMA audit write failed") from exc


def install_http_wire_audit(archive: Path, current_call: dict,
                            sidecar: ResponseSidecar | None = None) -> None:
    """Record only safe final HTTP fields; forward the request unchanged."""
    from manager_request_audit import wire_request, wire_size
    original_send = httpx.AsyncClient.send
    request_index = 0
    attempts_by_call = {}
    capture_attempts_by_call = {}

    async def observed_send(client, request, *args, **kwargs):
        nonlocal request_index
        request_index += 1
        call_sequence = current_call["value"]
        attempts_by_call[call_sequence] = attempts_by_call.get(call_sequence, 0) + 1
        row = {
            "request_index": request_index,
            "call_sequence": call_sequence,
            "wake": current_call.get("wake"),
            "attempt_in_call": attempts_by_call[call_sequence],
            "started_epoch": time.time(),
            "route_kind": "anthropic_messages" if request.url.path.endswith("/messages")
                          else "other_http_request",
            "api_version": request.headers.get("anthropic-version"),
            "request_sent": False,
        }
        scope = current_call['capture_context'].get()
        capture_scope = (scope if scope is not None
                         and scope['owner_task'] is asyncio.current_task()
                         and row['route_kind'] == 'anthropic_messages' else None)
        body = None
        try:
            body = json.loads(request.content)
            if not isinstance(body, dict):
                raise ValueError("request body is not an object")
            row['request_size'] = wire_size(body, len(request.content))
            if scope is not None and scope['owner_task'] is asyncio.current_task():
                row['context_budget'] = scope.get('context_budget')
            tools = body.get("tools")
            row.update({
                "model": body.get("model"),
                "temperature_present": "temperature" in body,
                "temperature": body.get("temperature") if "temperature" in body else None,
                "thinking": body.get("thinking"),
                "thinking_present": "thinking" in body,
                "output_config": body.get("output_config"),
                "output_config_present": "output_config" in body,
                "reasoning_effort": body.get("reasoning_effort"),
                "reasoning_effort_present": "reasoning_effort" in body,
                "max_tokens": body.get("max_tokens"),
                "tool_choice_present": "tool_choice" in body,
                "tool_choice": body.get("tool_choice"),
                "tool_names": [item.get("name") for item in tools]
                              if isinstance(tools, list) else None,
                "tools_sha256": hashlib.sha256(json.dumps(
                    tools, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
                    if tools is not None else None,
            })
        except Exception as exc:
            row["body_parse_error_type"] = type(exc).__name__
        expected = capture_scope.get('expected_request') if capture_scope is not None else None
        row['request_check_status'] = 'not_scoped'
        if expected is not None:
            row['expected_request'] = expected
            try:
                actual = wire_request(body, expected.get('generation_parameters'))
                row['actual_request'] = actual
                mismatches = [k for k in expected if actual[k] != expected[k]]
                if not expected['system_present']:
                    mismatches.append('required_system')
                row['request_mismatch_fields'] = mismatches
                row['request_check_status'] = 'mismatch' if mismatches else 'matched'
            except Exception as exc:
                row['request_check_status'] = 'uncheckable'
                row['request_check_error_type'] = type(exc).__name__
            if row['request_check_status'] != 'matched':
                row.update(transport_error_type='PMAAuditIntegrityError', ended_epoch=time.time())
                append_private_audit(archive / 'memory_http_wire.jsonl', row)
                raise PMAAuditIntegrityError('manager outbound request differs from its audited input')
        capture_row = None
        if capture_scope is not None and isinstance(row.get('model'), str):
            sequence = capture_scope['call_sequence']
            capture_attempts_by_call[sequence] = capture_attempts_by_call.get(sequence, 0) + 1
            capture_row = {'run_id': current_call.get('run_id'),
                           'wake': capture_scope['wake'], 'call_sequence': sequence,
                           'request_index': request_index,
                           'attempt_in_call': capture_attempts_by_call[sequence]}
        try:
            row['request_sent'] = True
            response = await original_send(client, request, *args, **kwargs)
        except BaseException as exc:
            row.update(transport_exception_metadata(exc), ended_epoch=time.time())
            if sidecar is not None and capture_row is not None:
                try:
                    sidecar._status({**capture_row, 'capture_status': 'transport_error',
                                     'transport_error_type': type(exc).__name__})
                except Exception:
                    pass
            append_private_audit(archive / "memory_http_wire.jsonl", row)
            raise
        row.update({"http_status": response.status_code, "ended_epoch": time.time()})
        if sidecar is not None and capture_row is not None:
            try:
                sidecar.capture(response, {**row, **capture_row},
                                stream=bool(kwargs.get("stream", False)))
            except Exception as exc:
                try:
                    sidecar._status({**capture_row, "capture_status": "failed",
                                     "error_type": type(exc).__name__})
                except Exception:
                    pass
        append_private_audit(archive / "memory_http_wire.jsonl", row)
        return response

    httpx.AsyncClient.send = observed_send


def install_transport_audit(agent, archive: Path) -> None:
    """Observe actual model calls and tool receipts without adding requests."""
    from manager_request_audit import expected_request
    original = agent._memory_llm.call
    calls = 0
    current_call = {"value": None, "wake": None,
                    "capture_context": ContextVar('pma_manager_capture_scope', default=None)}
    def retry_observer(row):
        append_private_audit(archive / "memory_retry_attempts.jsonl",
                             {"call_sequence": calls, **row})
    agent._memory_llm._pma_retry_observer = retry_observer

    def response_metadata(response):
        provider_usage = getattr(response, 'provider_usage', None)
        adapter_usage = getattr(response, 'usage', None)
        # Preserve the Responses API shape; Harbor exposes a UsageInfo object.
        # Adapter costs are estimates, never independently verified billing.
        if provider_usage is not None:
            usage, source = provider_usage, 'provider_usage'
        elif adapter_usage is not None:
            usage = {key: getattr(adapter_usage, key, None) for key in
                     ('prompt_tokens', 'completion_tokens', 'cache_tokens')}
            source = 'harbor_usage'
        else:
            usage, source = None, None
        estimate = getattr(adapter_usage, 'cost_usd', None)
        return {'response_id': getattr(response, 'response_id', None),
                'actual_model': getattr(response, 'actual_model', None),
                'usage': usage, 'usage_source': source,
                'estimated_cost_usd': estimate if estimate is not None and estimate > 0 else None,
                'billed_cost_usd': None}

    async def audited_call(*, prompt, system, tools=None, message_history=None):
        nonlocal calls
        calls += 1
        current_call["value"] = calls
        candidate_agent = agent._memory_agent
        current_call["wake"] = getattr(candidate_agent, '_step', None)
        phase = (candidate_agent.transport_phase if getattr(agent, '_research_candidate', None)
                 in ('pma_gap_memory_v0', 'pma_gap_evidence_v1', 'pma_predictive_read_context_v1')
                 else "bank_management" if tools else "context_decision")
        started = time.time()
        status = "complete"
        def public_history(value):
            if isinstance(value, list):
                return [public_history(item) for item in value]
            if isinstance(value, dict):
                if value.get('type') == 'reasoning':
                    return {'type': 'reasoning', 'private_content': '[excluded]'}
                return {key: ('[provider-private blocks excluded]'
                              if key in ('thinking_blocks', '_provider_thinking_blocks',
                                         '_openai_output_items', 'encrypted_content',
                                         'signature', 'reasoning_content')
                              else public_history(item))
                        for key, item in value.items()}
            return value
        safe_history = public_history(message_history or [])
        history_transform = (candidate_agent._history_transforms[-1]
                             if getattr(candidate_agent, '_history_transforms', None) else None)
        context_budget = {
            'history_policy': history_transform.get('policy') if history_transform else None,
            'protected_over_history_budget': history_transform.get('protected_over_budget')
                if history_transform else None,
            'declared_model_context_tokens': getattr(agent._memory_llm, 'context_window_tokens', None),
            'max_output_tokens': getattr(agent._memory_llm, 'output_limit_tokens', None),
            'model_limit_basis': 'profile_declaration_not_provider_verification'}
        append_private_audit(archive / "memory_payload.jsonl", {
            "phase": phase, "prompt": prompt, "system": system,
            "tools": tools, "message_history": safe_history,
            "history_transform": history_transform, "context_budget": context_budget,
            "started_epoch": started,
            "cycle_step": getattr(candidate_agent, '_step', None), "call_sequence": calls})
        capture_token = current_call['capture_context'].set({
            'owner_task': asyncio.current_task(), 'call_sequence': calls,
            'wake': current_call['wake'],
            'context_budget': context_budget,
            'expected_request': expected_request(system, message_history, prompt, tools,
                getattr(agent._memory_llm, 'generation_parameters', None))
                if getattr(agent, '_research_candidate', None) == 'pma_predictive_read_context_v1'
                else None})
        try:
            kwargs = {"prompt": prompt, "system": system, "tools": tools}
            if message_history is not None:
                kwargs["message_history"] = message_history
            response = await original(**kwargs)
            native_calls = []
            for call in getattr(response, 'tool_calls', None) or []:
                if isinstance(call, dict):
                    function = call.get('function') or call
                    native_calls.append({'id': call.get('id'), 'name': function.get('name'),
                                         'arguments': function.get('arguments', function.get('args'))})
                else:
                    function = getattr(call, 'function', None)
                    native_calls.append({'id': getattr(call, 'id', None),
                                         'name': getattr(function, 'name', None),
                                         'arguments': getattr(function, 'arguments', None)})
            append_private_audit(archive / 'memory_response.jsonl', {
                'phase': phase, 'call_sequence': calls,
                'content': getattr(response, 'content', None),
                'tool_calls': native_calls,
                **response_metadata(response),
                'completed_epoch': time.time()})
            effective = getattr(agent._memory_llm, 'last_effective_request', None)
            if effective is not None:
                append_private_audit(archive / 'memory_effective_request.jsonl', {
                    'phase': phase, 'call_sequence': calls,
                    'request': public_history(effective)})
            if getattr(agent, '_research_candidate', None) in ('pma_gap_memory_v0', 'pma_gap_evidence_v1'):
                append_private_audit(archive / 'gap_visible_transport.jsonl', {
                    'phase': phase, 'call_sequence': calls,
                    'cycle_step': getattr(candidate_agent, '_step', None),
                    'content': getattr(response, 'content', None),
                    'tool_calls': getattr(response, 'tool_calls', None)})
            return response
        except BaseException as exc:
            status = type(exc).__name__
            raise
        finally:
            current_call['capture_context'].reset(capture_token)
            current_call["value"] = None
            append_private_audit(archive / "memory_transport.jsonl", {
                "phase": phase, "status": status,
                "started_epoch": started, "ended_epoch": time.time()})

    agent._memory_llm.call = audited_call

    if getattr(agent, '_research_candidate', None) == 'pma_predictive_read_context_v1':
        candidate = agent._memory_agent
        original_record = candidate._record_p1_response

        def audited_record(response, **kwargs):
            # Observe actual receipts immediately, including the last add-only
            # wake. Do not add a model call or infer execution from its text.
            start = len(candidate._active_phase1)
            error_type = None
            try:
                return original_record(response, **kwargs)
            except BaseException as exc:
                error_type = type(exc).__name__
                raise
            finally:
                receipts = [copy.deepcopy(block)
                    for row in candidate._active_phase1[start:]
                    for block in row.get('content', [])
                    if block.get('type') == 'tool_result']
                append_private_audit(archive / 'memory_tool_results.jsonl', {
                    'phase': candidate.transport_phase, 'call_sequence': calls,
                    'recording_error_type': error_type, 'tool_results': receipts,
                    'completed_epoch': time.time()})

        candidate._record_p1_response = audited_record
        original_process = candidate.process

        async def audited_process(observation, step_count=0):
            outcome = "failed"
            error_type = None
            try:
                result = await original_process(observation, step_count)
                outcome = result.termination
                return result
            except BaseException as exc:
                error_type = type(exc).__name__
                raise
            finally:
                append_private_audit(archive / 'memory_cycle.jsonl', {
                    'phase': candidate.transport_phase, 'cycle_step': step_count,
                    'outcome': outcome, 'error_type': error_type,
                    'loop_rounds': copy.deepcopy(candidate._unified_rounds),
                    'completed_epoch': time.time()})

        candidate.process = audited_process

    return current_call


def fake_evidence_gap_arguments(candidate_agent, prompt):
    """Fixture-only selection from actual displayed P1 sources, never invented IDs."""
    parts = candidate_agent._parts
    if parts is None or parts.text != prompt:
        raise RuntimeError('fake evidence fixture has no bound P1 request')
    for handle, visible in parts.catalog.items():
        if visible.snapshot.record.source_kind != 'public':
            continue
        text = visible.snapshot.blob.text
        for start, end in visible.visible_spans:
            quote = text[start:end]
            if quote and text.count(quote) == 1:
                return {'content': 'Confirm the synthetic task result before completion.',
                        'evidence': [{'source': handle, 'quote': quote}]}
    raise RuntimeError('fake evidence fixture has no uniquely visible public source')


async def serve(args: argparse.Namespace) -> None:
    if args.deadline_epoch is None and args.research_candidate not in ('U', 'V1', 'D1', 'pma_gap_memory_v0', 'pma_gap_evidence_v1', 'pma_predictive_f838_v1', 'pma_predictive_context_v1', 'pma_predictive_read_context_v1'):
        raise RuntimeError('uncapped PMA worker requires an eligible candidate identity')
    vendor = Path(__file__).resolve().parent / "vendor" / "pma_89e5c0d"
    sources = (Path(inspect.getfile(MemoryEnabledTerminus2)).resolve(),
               Path(inspect.getfile(Terminus2)).resolve())
    if (not sources[0].is_relative_to(vendor / "src") or
            not sources[1].is_relative_to(vendor / "external" / "harbor" / "src")):
        raise RuntimeError("PMA worker did not load both pinned upstream sources")
    private = Path(args.private_root).resolve(strict=False)
    requests = Path(args.requests).resolve(strict=True)
    responses = Path(args.responses).resolve(strict=True)
    shared_parent = requests.parent if requests.parent == responses.parent else None
    if (private.exists() or private.is_relative_to(requests)
            or private.is_relative_to(responses)
            or (shared_parent is not None and private.is_relative_to(shared_parent))):
        raise RuntimeError("PMA private root must be fresh and outside shared spool")
    if requests == responses or requests.is_symlink() or responses.is_symlink():
        raise RuntimeError("PMA spool identity invalid")
    private.mkdir(parents=True)
    profile = None
    profile_path = os.environ.get("PMA_MEMORY_PROFILE_FILE")
    if profile_path:
        raw_profile = Path(profile_path).resolve(strict=True).read_bytes()
        expected_hash = os.environ.get("PMA_MEMORY_PROFILE_SHA256")
        if not expected_hash or hashlib.sha256(raw_profile).hexdigest() != expected_hash:
            raise RuntimeError("PMA memory profile identity mismatch")
        from pma_model_profile import load_profile
        _, profile = load_profile(raw_profile, args.research_candidate)
    worker_environment = None
    if args.research_candidate == 'pma_predictive_read_context_v1':
        from worker_environment import environment_identity, require_same_environment
        worker_environment = environment_identity()
        if not args.fake_memory:
            expected = json.loads(os.environ.get('PMA_EXPECTED_WORKER_ENVIRONMENT', 'null'))
            require_same_environment(expected, worker_environment)
    agent = construct_upstream(private / "upstream_agent",
                               response_dir=responses,
                               memory_api_base=os.environ.get("PMA_MEMORY_API_BASE"),
                               memory_api_key=os.environ.get("PMA_MEMORY_API_KEY"),
                               memory_profile=profile,
                               research_candidate=getattr(args, "research_candidate", "U"),
                               pma_batch_rounds=getattr(args, "pma_batch_rounds", 4),
                               citation_review_gate=getattr(args,"citation_review_gate",None),
                               citation_review_strategy=getattr(args,"citation_review_strategy",None))
    if args.fake_memory:
        from harbor.llms.base import LLMResponse

        gate_fixture_reviews={}
        read_context_fake_calls = 0
        async def offline_memory(*, prompt, system, tools=None, message_history=None):
            nonlocal read_context_fake_calls
            read_context_fake_calls += 1
            if args.research_candidate == 'pma_predictive_read_context_v1':
                manager = agent._memory_agent
                if not any(op.action == 'read' and op.success for op in manager._phase1_operations):
                    return LLMResponse(content='Read existing memory.', tool_calls=[SimpleNamespace(
                        id=f'offline-read-{read_context_fake_calls}', function=SimpleNamespace(
                            name='memory_read', arguments={'bank_id': 'knowledge'}))])
                needs_output = (not any(op.action == 'send_reminder' and op.success
                                        for op in manager._phase1_operations) or
                    (getattr(args, 'fake_memory_update', False) and not any(
                        op.action == 'add' and op.success for op in manager._phase1_operations)))
                last = manager._phase1_operations[-1]
                if agent._observation.get('defer_commit'):
                    if last.action == 'read':
                        name = 'select'
                        n = next(i for i, line in enumerate(agent._task_description.splitlines(), 1) if line.strip())
                        inputs = {'content': '{{file:task:%d:%d}}' % (n, n)}
                    else:
                        name = 'finish'
                        inputs = {'save': [[1]] if args.fake_memory_update else [],
                                  'remind': [] if manager._selection.first else [[1]]}
                    return LLMResponse(content='', tool_calls=[SimpleNamespace(
                        id=f'offline-{name}-{read_context_fake_calls}',
                        function=SimpleNamespace(name=name, arguments=inputs))])
                if (needs_output and manager._think_buffer and
                        not (last.action == 'think' and last.success)):
                    return LLMResponse(content='', tool_calls=[SimpleNamespace(
                        id=f'offline-think-{read_context_fake_calls}', function=SimpleNamespace(
                            name='think', arguments={'thought': 'Synthetic protocol fixture note.'}))])
                reminder = saved = {'content': 'Synthetic public result remains available.'}
                if agent._observation.get('select_material') and needs_output:
                    n = next(i for i, line in enumerate(agent._task_description.splitlines(), 1) if line.strip())
                    reminder = saved = {'content': '{{file:task:%d:%d}}' % (n, n)}
                if not any(op.action == 'send_reminder' and op.success for op in manager._phase1_operations):
                    return LLMResponse(content='The synthetic result is relevant.', tool_calls=[SimpleNamespace(
                        id=f'offline-remind-{read_context_fake_calls}', function=SimpleNamespace(
                            name='send_reminder', arguments=reminder))])
                if getattr(args, 'fake_memory_update', False) and not any(
                        op.action == 'add' and op.success for op in manager._phase1_operations):
                    return LLMResponse(content='Save synthetic information.', tool_calls=[SimpleNamespace(
                        id=f'offline-add-{read_context_fake_calls}', function=SimpleNamespace(
                            name='memory_add', arguments=saved))])
                return LLMResponse(content='Information organization is complete.')
            if args.research_candidate in ('pma_predictive_f838_v1', 'pma_predictive_context_v1', 'pma_predictive_read_context_v1'):
                if tools:
                    calls = ([SimpleNamespace(id=(f'offline-call-{read_context_fake_calls}'
                        if args.research_candidate == 'pma_predictive_read_context_v1' else 'offline-call-1'), function=SimpleNamespace(
                        name='memory_add', arguments={'content':
                        'Synthetic public result remains available.'}))]
                        if getattr(args, 'fake_memory_update', False) else [])
                    content = ('<context_for_action>Synthetic public result remains available.</context_for_action>'
                               if args.research_candidate == 'pma_predictive_read_context_v1' else '')
                    return LLMResponse(content=content, tool_calls=calls)
                return LLMResponse(content='<context_for_action>Synthetic public result remains available.</context_for_action>')
            if args.research_candidate in ('pma_gap_memory_v0', 'pma_gap_evidence_v1'):
                phase = agent._memory_agent.transport_phase
                if phase == 'maintenance':
                    calls = []
                    if agent._memory_agent._step == 1:
                        arguments = (fake_evidence_gap_arguments(agent._memory_agent, prompt)
                            if args.research_candidate == 'pma_gap_evidence_v1' else
                            {'content': 'Confirm the synthetic task result before completion.'})
                        calls.append(SimpleNamespace(function=SimpleNamespace(
                            name='memory_save_gap', arguments=arguments)))
                    if getattr(args,'citation_review_gate',None):
                        if calls:
                            original=calls[0].function.arguments
                            calls=[SimpleNamespace(function=SimpleNamespace(name='memory_save_gap',arguments={**original,'content':text}))
                                   for text in ('GATE_FIXTURE_ACCEPTED','GATE_FIXTURE_REJECTED','GATE_FIXTURE_REPAIRABLE')]
                        return LLMResponse(content='GATE_FIXTURE_MAINTENANCE_RESPONSE',tool_calls=calls)
                    return LLMResponse(content='', tool_calls=calls)
                if phase == 'citation_review':
                    # Finite engineering fixture only: fixed labels, no semantic inference.
                    from citation_gate_config import CLAIM_SPLIT
                    if getattr(args,'citation_review_strategy',None)==CLAIM_SPLIT:
                        if prompt.startswith('CLOSED MATERIAL (A is not evidence):\n'):
                            material=json.loads(prompt.split('\n',1)[1])
                            op=material['original_operation'];text=op['content']
                            return LLMResponse(content=json.dumps({'op_index':op['op_index'],
                                'claims':[{'claim':text+' synthetic clause '+str(i),
                                    'original_text':text,'start':0,'end':len(text)} for i in (1,2)]}))
                        material=json.loads(prompt.split('\n',1)[1].split(
                            '\nSUBMITTED EVIDENCE ONLY (unchanged B):\n',1)[0])
                        op=material['original_operation']
                        verdict=('supported' if op['content'] in (
                            'GATE_FIXTURE_ACCEPTED','GATE_FIXTURE_REPAIRED') else 'insufficient')
                        return LLMResponse(content=json.dumps({'results':[
                            {'claim_index':claim['index'],'verdict':verdict,'evidence_ids':['E1'],
                             'original_fragment':claim['original_text'],
                             'explanation':'GATE_FIXTURE_REVIEW_CONTROL_ONLY'}
                            for claim in material['all_claims']],
                            'decomposition_complete':True,'coverage_original_fragment':'',
                            'coverage_explanation':'GATE_FIXTURE_REVIEW_CONTROL_ONLY'}))
                    material=json.loads(prompt.split('\n',1)[1].split('\nOUTPUT')[0])
                    op=material['original_operation'];index=op['op_index']
                    gate_fixture_reviews[index]=gate_fixture_reviews.get(index,0)+1
                    verdict=('supported' if op['content'] in ('GATE_FIXTURE_ACCEPTED','GATE_FIXTURE_REPAIRED') else 'insufficient')
                    return LLMResponse(content=json.dumps({'op_index':index,
                        'verdict':verdict,'explanation':'GATE_FIXTURE_REVIEW_CONTROL_ONLY'}))
                if phase == 'citation_repair':
                    original=json.loads(prompt)['original_arguments']
                    value=({'decision':'replace','content':'GATE_FIXTURE_REPAIRED','evidence':original['evidence']}
                           if original['content']=='GATE_FIXTURE_REPAIRABLE' else {'decision':'withdraw'})
                    return LLMResponse(content=json.dumps(value))
                if phase == 'selection':
                    return LLMResponse(content=(
                        '<context_for_action>Verify the synthetic result.</context_for_action>'
                        if agent._memory_agent._step == 1 else '<no_intervention/>'))
                raise RuntimeError('unexpected gap fake role')
            if tools:
                if getattr(args, "fake_memory_update", False) and "PMA_OFFLINE_TOOL_OK" in prompt:
                    call = SimpleNamespace(function=SimpleNamespace(
                        name="memory_save_knowledge", arguments={
                            "content": "Public tool returned PMA_OFFLINE_TOOL_OK"}))
                    return LLMResponse(content="", tool_calls=[call])
                return LLMResponse(content="", tool_calls=[])
            if getattr(args, "fake_memory_update", False) and "PMA_OFFLINE_TOOL_OK" not in prompt:
                return LLMResponse(content="<no_intervention/>")
            return LLMResponse(content="<context_for_action>Offline PMA reminder.</context_for_action>")

        agent._memory_llm.call = offline_memory
    episode = PMAEpisode(agent, run_id=args.run_id, task_id=args.task_id,
                         archive=private / "archive")
    if worker_environment is not None:
        (episode.archive / 'worker_environment.json').write_text(
            json.dumps(worker_environment, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.research_candidate == 'pma_predictive_read_context_v1' and not agent._observation.get('select_material'):
        from task_knowledge_file import TaskKnowledgeFile
        episode.task_knowledge_file = TaskKnowledgeFile(
            agent._memory, responses, run_id=args.run_id, task_id=args.task_id)
    current_call = install_transport_audit(agent, episode.archive)
    if args.research_candidate == 'pma_predictive_read_context_v1' and not args.fake_memory:
        current_call["run_id"] = args.run_id
        sidecar = ResponseSidecar.from_environment(
            os.environ, run_id=args.run_id, private=private,
            requests=requests, responses=responses)
        install_http_wire_audit(episode.archive, current_call, sidecar)
    dispatcher = EventDispatcher(episode, requests, responses,
                                 deadline_epoch=args.deadline_epoch)
    (private / "worker_ready.json").write_text(json.dumps({
        "run_id": args.run_id, "task_id": args.task_id,
        "deadline_epoch": args.deadline_epoch, "fake_memory": args.fake_memory,
        "research_candidate": getattr(args, "research_candidate", "U"),
        "manager_continuation_mode": agent._manager_continuation_mode,
        "pma_batch_rounds": episode.pma_batch_rounds,
        **({"citation_review_gate":args.citation_review_gate} if getattr(args,"citation_review_gate",None) else {}),
        **({"citation_review_strategy":args.citation_review_strategy} if getattr(args,"citation_review_strategy",None) else {})},
        sort_keys=True), encoding="utf-8")
    stopped = asyncio.Event()
    for name in ("SIGTERM", "SIGINT"):
        signum = getattr(signal, name, None)
        if signum is not None:
            try:
                asyncio.get_running_loop().add_signal_handler(signum, stopped.set)
            except (NotImplementedError, RuntimeError):
                pass
    reason = "task_end"
    active = None
    failure = None
    try:
        while not episode.ended:
            if stopped.is_set() or (private / "stop.request").exists():
                reason = "host_stop"
                break
            if args.deadline_epoch is not None and time.time() >= args.deadline_epoch:
                reason = "deadline"
                break
            active = asyncio.create_task(dispatcher.serve_once())
            while not active.done():
                await asyncio.wait({active}, timeout=0.05)
                if (stopped.is_set() or (private / "stop.request").exists()
                        or (args.deadline_epoch is not None and time.time() >= args.deadline_epoch)):
                    reason = "stopped_or_deadline_in_flight_unknown"
                    active.cancel()
                    break
            if reason != "task_end":
                break
            await active
            active = None
            await asyncio.sleep(0.05)
    except BaseException as exc:
        reason = f"worker_error:{type(exc).__name__}"
        failure = {"error_type": type(exc).__name__,
                   "phase": getattr(exc, "phase", None),
                   "cause_type": getattr(exc, "error_type", None),
                   **({"decision_produced": False}
                      if getattr(exc, "phase", None) in ("P1", "P2", "unified") else {})}
        raise
    finally:
        if not episode.ended:
            outcome = {"reason": reason, "task_end_received": False,
                       "remote_execution": "unknown" if active is not None else "not_in_flight"}
            try:
                outcome["local_save"] = episode.finalize_without_event(reason)
            except Exception as exc:
                outcome["local_save"] = {"status": "failed", "error_type": type(exc).__name__}
            (private / "worker_stopped_without_task_end.json").write_text(
                json.dumps(outcome, sort_keys=True), encoding="utf-8")
        (private / "worker_exit.json").write_text(json.dumps({
            "run_id": args.run_id, "task_id": args.task_id,
            "task_end_saved": episode.ended and reason == "task_end",
            "reason": reason, "failure": failure, "ended_epoch": time.time()}, sort_keys=True), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--private-root", required=True)
    parser.add_argument("--requests", required=True)
    parser.add_argument("--responses", required=True)
    parser.add_argument("--deadline-epoch", type=lambda value: None if value == 'uncapped' else float(value), required=True)
    def positive_rounds(value):
        if not value.isascii() or not value.isdecimal() or int(value) < 1:
            raise argparse.ArgumentTypeError("pma-batch-rounds must be a positive integer")
        return int(value)
    parser.add_argument("--pma-batch-rounds", type=positive_rounds, default=4)
    parser.add_argument("--fake-memory", action="store_true")
    parser.add_argument("--fake-memory-update", action="store_true")
    parser.add_argument("--citation-review-gate",choices=('gate-only','gate-one-repair'))
    from citation_gate_config import STRATEGIES
    parser.add_argument('--citation-review-strategy',choices=STRATEGIES)
    parser.add_argument("--research-candidate", choices=("U", "V1", "D1", "S", "R", "S2", "R2", "pma_gap_memory_v0", "pma_gap_evidence_v1", "pma_predictive_f838_v1", "pma_predictive_context_v1", "pma_predictive_read_context_v1"), default="U")
    asyncio.run(serve(parser.parse_args()))


if __name__ == "__main__":
    main()
