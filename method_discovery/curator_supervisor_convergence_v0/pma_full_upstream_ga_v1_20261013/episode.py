"""Pilot-only event adapter around the unmodified upstream PMA object.

This module never starts Terminus2's actor loop.  Its actor backend is a
deliberately unusable BaseLLM; only the upstream memory LiteLLM may infer.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from harbor.llms.base import BaseLLM, LLMResponse
from memory_agent.memory_enabled_agent import MemoryEnabledTerminus2

from pma_model_profile import (CLAUDE_MODELS, OPENAI_MODELS, READ_CONTEXT,
                               read_context_temperature)


class DisabledActorLLM(BaseLLM):
    calls = 0

    async def call(self, prompt: str, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        raise RuntimeError("Terminus2 actor is disabled; GA owns the task")

    def get_model_context_limit(self) -> int:
        return 200_000  # Inert metadata; the actor is never queried.

    def get_model_output_limit(self) -> int | None:
        return None


def stable_initial_text(content: str | list[dict[str, Any]]) -> str:
    """Preserve GA's actual pre-reminder user envelope deterministically."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return json.dumps(content, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))
    raise TypeError("unsupported initial GA user content")


def construct_upstream(logs_dir: Path, *, memory_api_base: str | None = None,
                       memory_api_key: str | None = None,
                       memory_profile: dict[str, Any] | None = None,
                       research_candidate: str = "U", pma_batch_rounds: int = 4,
                       citation_review_gate: str | None = None, citation_review_strategy: str | None = None) -> MemoryEnabledTerminus2:
    from public_trajectory import batch_rounds
    pma_batch_rounds = batch_rounds(pma_batch_rounds)
    from citation_gate_config import validate_gate,validate_strategy
    validate_gate(citation_review_gate,research_candidate)
    review_strategy=validate_strategy(citation_review_gate,citation_review_strategy)
    if research_candidate not in {"U", "V1", "D1", "S", "R", "S2", "R2", "pma_gap_memory_v0", "pma_gap_evidence_v1", "pma_predictive_f838_v1", "pma_predictive_context_v1", "pma_predictive_read_context_v1"}:
        raise ValueError("unknown research candidate")
    if memory_profile is not None:
        model = memory_profile.get("model")
        if model not in CLAUDE_MODELS | OPENAI_MODELS or (
                model != "claude-opus-4-8" and research_candidate != READ_CONTEXT):
            raise ValueError("PMA model is not bound to the selected candidate")
        if not memory_profile.get("apibase") or not memory_profile.get("apikey"):
            raise ValueError("PMA memory profile lacks transport configuration")
    # Scope the configurable default to this Claude manager only. Legacy and
    # Responses paths retain their existing settings and validation.
    configurable_temperature = (memory_profile is not None
        and research_candidate == READ_CONTEXT
        and memory_profile["model"] in CLAUDE_MODELS)
    manager_temperature = (read_context_temperature(memory_profile)
        if configurable_temperature else
        memory_profile.get("temperature", 0.3) if memory_profile is not None else 0.3)
    actor = DisabledActorLLM()
    agent = MemoryEnabledTerminus2(
        logs_dir=logs_dir, model_name="disabled-actor-not-ga-task-model",
        llm=actor, parser_name="xml", record_terminal_session=False,
        memory_model_name=((memory_profile["provider"] + "/" + memory_profile["model"])
                           if memory_profile is not None
                           else "openrouter/anthropic/claude-opus-4.6"),
        memory_api_base=(memory_profile["apibase"] if memory_profile is not None
                         else memory_api_base),
        memory_api_key=(memory_profile["apikey"] if memory_profile is not None
                        else memory_api_key),
        memory_temperature=manager_temperature, memory_max_thinking_tokens=None,
        memory_keep_thinking=False, memory_use_structured_tools=True,
        trigger_interval=1, trigger_on_first_step=True,
        sliding_window_size=pma_batch_rounds, reset_status_on_episode=True,
        reset_knowledge_on_episode=False, reset_procedural_on_episode=False,
        injection_method="user_turn",
    )
    # The pinned Harbor constructor accepts **kwargs but does not consume an
    # injected `llm` keyword. GA owns the only actor loop; replace the inert
    # backend before any episode method can call it.
    agent._llm = actor
    if agent._llm is not actor:
        raise RuntimeError("upstream actor backend was not disabled")
    if memory_profile is not None and memory_profile["model"] in OPENAI_MODELS:
        from responses_memory_llm import ResponsesMemoryLLM
        agent._memory_llm = ResponsesMemoryLLM(memory_profile)
    if research_candidate in {"pma_predictive_f838_v1", "pma_predictive_context_v1", "pma_predictive_read_context_v1"}:
        if research_candidate == "pma_predictive_read_context_v1":
            from memory_agent.memory.reminder_tool_memory_agent import ReminderToolMemoryAgent as PredictiveMemoryAgent
        elif research_candidate == "pma_predictive_context_v1":
            from memory_agent.memory.context_predictive_memory_agent import ContextPredictiveMemoryAgent as PredictiveMemoryAgent
        else:
            from memory_agent.memory.predictive_memory_agent import MemoryAgent as PredictiveMemoryAgent
        original = agent._memory_agent
        agent._memory_agent = PredictiveMemoryAgent(
            llm=agent._memory_llm, memory=agent._memory,
            max_memory_in_prompt=original.max_memory_in_prompt,
            use_bm25_prefilter=original.use_bm25_prefilter,
            keep_thinking=original.keep_thinking,
            use_structured_tools=original.use_structured_tools,
            **({'think_buffer': True, 'receipt_only_continuation': configurable_temperature}
               if research_candidate == 'pma_predictive_read_context_v1' else {}))
        agent._research_candidate = research_candidate
    elif research_candidate in {"V1", "D1"}:
        from decision_reminder_agent import DecisionReminderAgent
        original = agent._memory_agent
        agent._memory_agent = DecisionReminderAgent(
            variant=research_candidate, llm=agent._memory_llm,
            memory=agent._memory,
            max_memory_in_prompt=original.max_memory_in_prompt,
            use_bm25_prefilter=original.use_bm25_prefilter,
            keep_thinking=original.keep_thinking,
            use_structured_tools=original.use_structured_tools)
        agent._research_candidate = research_candidate
    elif research_candidate in {"pma_gap_memory_v0", "pma_gap_evidence_v1"}:
        if research_candidate == "pma_gap_evidence_v1":
            from latest_evidence_gap_agent import LatestEvidenceGapMemoryAgent as GapMemoryAgent
            from latest_evidence_gap_store import LatestEvidenceGapMemory as GapMemory
        else:
            from gap_memory_agent import GapMemoryAgent
            from gap_store import GapMemory
        original = agent._memory_agent
        bank = GapMemory.from_dict(agent._memory.to_dict())
        agent._memory = bank
        agent._memory_agent = GapMemoryAgent(
            task="", llm=agent._memory_llm, memory=bank,
            max_memory_in_prompt=original.max_memory_in_prompt,
            use_bm25_prefilter=original.use_bm25_prefilter,
            keep_thinking=original.keep_thinking,
            use_structured_tools=original.use_structured_tools)
        if citation_review_gate is not None:
            from citation_gate_agent import CitationGateMemoryAgent
            agent._memory_agent = CitationGateMemoryAgent(
                task="", llm=agent._memory_llm, memory=bank,
                max_memory_in_prompt=original.max_memory_in_prompt,
                use_bm25_prefilter=original.use_bm25_prefilter,
                keep_thinking=original.keep_thinking,
                use_structured_tools=original.use_structured_tools,
                review_directory=Path(logs_dir)/"citation_review",
                repair_limit=int(citation_review_gate=='gate-one-repair'),review_strategy=review_strategy)
            agent._citation_review_gate=citation_review_gate
            agent._citation_review_strategy=review_strategy
        if agent._memory is not agent._memory_agent.memory or agent._memory is not agent._memory_agent.gaps:
            raise RuntimeError("gap bank identity mismatch")
        agent._research_candidate = research_candidate
    elif research_candidate != "U":
        # Preserve the original trigger, process, two provider calls, BM25 and
        # reminder consumption. Only the bank and prompt/tool adapters differ.
        from source_agent import SourceMemoryAgent
        from source_agent_v2 import SourceMemoryAgentV2
        from source_memory import SourceMemory
        from source_memory_v2 import SourceMemoryV2
        bank = SourceMemoryV2() if research_candidate in {"S2", "R2"} else SourceMemory()
        agent._memory = bank
        candidate_class = SourceMemoryAgentV2 if research_candidate in {"S2", "R2"} else SourceMemoryAgent
        agent._memory_agent = candidate_class(
            variant=research_candidate, llm=agent._memory_llm, memory=bank,
            keep_thinking=False, use_structured_tools=True)
        agent._research_candidate = research_candidate
    if memory_profile is not None and memory_profile["model"] in CLAUDE_MODELS:
        # Transport-only adaptation. The upstream memory prompts, bank, trigger,
        # memory semantics remain unchanged. This profile owns bounded retries.
        memory_llm = agent._memory_llm
        memory_llm._reasoning_effort = memory_profile["reasoning_effort"]
        original_call = memory_llm.call
        # Bypass the fixed three-attempt decorator, not the Harbor adapter.
        single_attempt = original_call.__wrapped__
        from claude_memory_retry import call_with_retries

        async def profiled_call(*, prompt, system, tools=None, message_history=None):
            kwargs = dict(prompt=prompt, system=system, tools=tools,
                          max_tokens=memory_profile["max_tokens"],
                          thinking={"type": "adaptive"},
                          timeout=memory_profile["read_timeout"])
            if prompt is None:
                if not configurable_temperature or not message_history or message_history[-1].get("role") != "tool":
                    raise ValueError("receipt-only continuation requires the Claude manager's tool receipt")
                if not isinstance(system, str) or not system.strip():
                    raise ValueError("receipt-only continuation requires the full system prompt")
                from harbor.llms.utils import add_anthropic_caching
                # Pinned Harbor appends a user prompt, then applies kwargs over
                # its completion payload. Replace that entire list, retaining
                # this call's system (including soft guidance) and all history,
                # while omitting only the additional user prompt.
                messages = [{"role": "system", "content": system}, *message_history]
                kwargs["messages"] = add_anthropic_caching(messages, memory_llm._model_name)
                kwargs["prompt"] = ""  # Harbor requires an argument; not sent.
            if configurable_temperature:
                # Explicitly retain the configured value in each call/retry.
                # Do not change drop_params, thinking, or the provider route.
                kwargs["temperature"] = manager_temperature
            if message_history is not None:
                kwargs["message_history"] = message_history
            async def attempt(**request):
                return await single_attempt(memory_llm, **request)
            return await call_with_retries(attempt, max_retries=memory_profile.get("max_retries", 2),
                observer=getattr(memory_llm, "_pma_retry_observer", None), **kwargs)

        memory_llm.call = profiled_call
    return agent


class PMAEpisode:
    """One task, one original object, one serial asyncio loop, no actor run."""

    def __init__(self, agent: MemoryEnabledTerminus2, *, run_id: str,
                 task_id: str, archive: Path):
        self.agent = agent
        if hasattr(agent._memory_agent,'run_id'):
            agent._memory_agent.run_id=run_id
        self.run_id = run_id
        self.task_id = task_id
        self.archive = archive
        self.archive.mkdir(parents=True, exist_ok=False)
        self.task_knowledge_file = None
        self.started = False
        self.ended = False
        self.finalization_attempted = False
        self.last_attempt = 0
        self.last_completed_attempt = 0
        self.last_sequence = 0
        self.batch_steps = 0
        self.pma_batch_rounds = getattr(agent, "_sliding_window_size", 4)
        if type(self.pma_batch_rounds) is not int or self.pma_batch_rounds < 1:
            raise ValueError("pma_batch_rounds must be a positive integer")
        self.public_trajectory_schema = None
        self._pending_public_rounds = []
        self._responses: dict[str, tuple[str, dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    def _record(self, event: dict[str, Any], result: dict[str, Any]) -> None:
        line = json.dumps({"event": event, "result": result},
                          ensure_ascii=False, sort_keys=True)
        with (self.archive / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    async def handle(self, event: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            if not isinstance(event, dict):
                raise ValueError("event must be an object")
            if (event.get("run_id"), event.get("task_id")) != (self.run_id, self.task_id):
                raise ValueError("event identity mismatch")
            event_id = event.get("event_id")
            sequence = event.get("sequence")
            if not isinstance(event_id, str) or not event_id or type(sequence) is not int:
                raise ValueError("event ID and integer sequence required")
            digest = hashlib.sha256(json.dumps(event, sort_keys=True,
                                               ensure_ascii=False).encode()).hexdigest()
            if event_id in self._responses:
                old_digest, old_result = self._responses[event_id]
                if old_digest != digest:
                    raise ValueError("event ID reused with different content")
                return old_result
            if sequence != self.last_sequence + 1:
                raise ValueError("event sequence gap or replay with unknown receipt")
            # Persist the exact received public event before any P1/P2 call.
            # A later phase failure is not a completed receipt and is never replayed.
            with (self.archive / "received_events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            accepted_path = self.archive / "accepted.jsonl"
            with accepted_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"event_id": event_id, "sequence": sequence,
                                         "sha256": digest}, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            kind = event.get("kind")
            if kind == "task_start":
                result = await self._task_start(event)
            elif kind == "before_actor_call":
                result = self._before_actor_call(event)
            elif kind == "actor_step":
                result = await self._actor_step(event)
            elif kind == "task_end":
                result = self._task_end(event)
            else:
                raise ValueError("unknown PMA event kind")
            self._record(event, result)
            candidate_agent = self.agent._memory_agent
            if (getattr(self.agent, '_research_candidate', None) in {'pma_gap_memory_v0', 'pma_gap_evidence_v1'}
                    and result.get('triggered')):
                with (self.archive / 'gap_cycle.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps({
                        'run_id': self.run_id, 'task_id': self.task_id,
                        'event_id': event_id, 'sequence': sequence,
                        'step': 1 if kind == 'task_start' else result.get('step_count'),
                        'report': deepcopy(candidate_agent.last_gap_report),
                        'formal_gaps': [entry.to_dict() for entry in self.agent._memory.entries],
                        **({'alignment_policy': candidate_agent.expected_alignment_policy}
                           if hasattr(candidate_agent, 'expected_alignment_policy') else {}),
                        **({'citation_gate_report': deepcopy(candidate_agent.last_citation_gate_report)}
                           if hasattr(candidate_agent, 'last_citation_gate_report') else {}),
                        **({'evidence_report': deepcopy(candidate_agent.last_evidence_report)}
                           if hasattr(candidate_agent, 'last_evidence_report') else {}),
                    }, ensure_ascii=False, sort_keys=True) + '\n')
                    stream.flush()
                    os.fsync(stream.fileno())
            if hasattr(candidate_agent, "last_delivery_status"):
                with (self.archive / "candidate_audit.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({
                        "event_id": event_id, "kind": kind,
                        "candidate": candidate_agent.variant,
                        "phase2_status": candidate_agent.last_delivery_status,
                        "reminder_memory_refs": candidate_agent.last_reminder_refs,
                        "reminder_source_refs": [
                            self.agent._memory.metadata[ref["id"]]["source_refs"]
                            for ref in candidate_agent.last_reminder_refs
                            if ref["id"] in self.agent._memory.metadata],
                        "coordination": candidate_agent.coordination,
                        "transaction": (getattr(candidate_agent, "last_transaction", None)
                                        if result.get("triggered") else None),
                        "collateral_aborts": getattr(candidate_agent, "collateral_aborts", None),
                    }, ensure_ascii=False, sort_keys=True) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
            if kind == "task_end" and result.get("status") == "saved":
                self.ended = True
            self.last_sequence = sequence
            self._responses[event_id] = (digest, result)
            return result

    async def _task_start(self, event: dict[str, Any]) -> dict[str, Any]:
        if self.started or self.ended:
            raise ValueError("task_start is only valid once")
        rounds = event.get("pma_batch_rounds", self.pma_batch_rounds)
        if type(rounds) is not int or rounds != self.pma_batch_rounds:
            raise ValueError("Task/worker pma_batch_rounds mismatch")
        self.public_trajectory_schema = event.get("trajectory_schema")
        if self.public_trajectory_schema not in (None, "public-task-trajectory-v1"):
            raise ValueError("unsupported public trajectory schema")
        raw = event.get("initial_user_content")
        text = stable_initial_text(raw)
        self.agent._memory_step_in_episode = 0
        self.agent._trigger.reset()
        self.agent._accumulated_observations.clear()
        self.agent._public_active_batch = None
        if hasattr(self.agent._memory_agent, "reset_conversation_history"):
            self.agent._memory_agent.reset_conversation_history()
        self.agent._pending_injection = None
        self.agent._injection_used = False
        self.agent._task_description = text
        if getattr(self.agent, "_research_candidate", None) == "pma_predictive_read_context_v1":
            self.agent._memory_agent.set_phase1_context(task=text, trajectory="")
        if getattr(self.agent, "_research_candidate", None) in {"pma_gap_memory_v0", "pma_gap_evidence_v1"}:
            self.agent._memory_agent.task = text
        if hasattr(self.agent._memory, "register_leaf"):
            self.agent._memory.register_leaf(event["event_id"], "task_instruction",
                text, event["sequence"], "initial_user_content", event["source_record_sha256"])
        elif hasattr(self.agent._memory, "register_source"):
            self.agent._memory.register_source(event["event_id"], "task_instruction",
                                               text, event["sequence"])
        if self.agent._reset_status_on_episode:
            self.agent._memory.update_status("")
        for reset, entries in (
                (self.agent._reset_knowledge_on_episode, self.agent._memory.knowledge),
                (self.agent._reset_procedural_on_episode, self.agent._memory.procedural)):
            if reset:
                if getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1":
                    for entry in list(entries):
                        self.agent._memory.delete_bound(entry.id, cycle_id="episode_reset")
                else:
                    entries.clear()
        if self.task_knowledge_file is not None:
            self.task_knowledge_file.publish()
        self.agent._accumulate_step(step=1, observation=text)
        if getattr(self.agent, "_research_candidate", None) in {"pma_predictive_f838_v1", "pma_predictive_context_v1", "pma_predictive_read_context_v1"}:
            self.started = True
            await self.agent._trigger_memory_agent(step_count=1)
            return {"status": "started", "triggered": True,
                    "trigger_reason": "task_start",
                    "initial_envelope_sha256": hashlib.sha256(
                        json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
        if getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1":
            from evidence_gap_context import event_identity
            self.agent._evidence_task_identity = event_identity(event)
        triggered, reason = self.agent._trigger.should_trigger(step_count=1)
        self.started = True
        if triggered:
            if getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1":
                from evidence_gap_context import prepare_context
                prepare_context(self.agent)
            await self.agent._trigger_memory_agent(step_count=1)
        return {"status": "started", "triggered": triggered, "trigger_reason": reason,
                "initial_envelope_sha256": hashlib.sha256(
                    json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}

    def _before_actor_call(self, event: dict[str, Any]) -> dict[str, Any]:
        attempt = event.get("actor_attempt")
        if (not self.started or self.ended or type(attempt) is not int
                or attempt != self.last_attempt + 1
                or self.last_attempt != self.last_completed_attempt):
            raise ValueError("non-monotonic actor attempt")
        self.agent._memory_step_in_episode = attempt
        self.last_attempt = attempt
        candidate_agent = self.agent._memory_agent
        if hasattr(candidate_agent, "pending_refs_valid") and self.agent._pending_injection:
            if not candidate_agent.pending_refs_valid():
                self.agent._pending_injection = None
                candidate_agent.last_delivery_status = "invalid_reference_no_delivery"
        reminder = self.agent._get_memory_system_prompt()
        if self.task_knowledge_file is not None:
            self.task_knowledge_file.publish()
        return {"status": "reminder" if reminder else "silent", "reminder": reminder,
                "actor_attempt": attempt, "delivery": "returned_not_confirmed_in_ga_request"}

    async def _actor_step(self, event: dict[str, Any]) -> dict[str, Any]:
        attempt = event.get("actor_attempt")
        if (not self.started or self.ended or attempt != self.last_attempt
                or attempt <= self.last_completed_attempt):
            raise ValueError("actor step does not match active attempt")
        status = event.get("step_status")
        if getattr(self.agent, "_research_candidate", None) in {"pma_predictive_f838_v1", "pma_predictive_context_v1", "pma_predictive_read_context_v1"}:
            trajectory = event.get("trajectory")
            if self.public_trajectory_schema is not None or trajectory is not None:
                from public_trajectory import validate_trajectory
                trajectory = validate_trajectory(trajectory, round_number=attempt, status=status)
                self._pending_public_rounds.append({"step": attempt,
                                                     "public_trajectory": trajectory})
            if status in {"provider_cancelled", "completed", "provider_error", "tool_error", "host_interrupted"}:
                self.last_completed_attempt = attempt
                return {"status": "skipped", "reason": status, "actor_attempt": attempt}
            if status not in {"normal", "parse_error"}:
                raise ValueError("unknown actor step status")
            return await self._predictive_actor_step(event, attempt, status)
        if status in {"parse_error", "provider_cancelled", "completed"}:
            self.last_completed_attempt = attempt
            return {"status": "skipped", "reason": status, "actor_attempt": attempt}
        if status != "normal":
            raise ValueError("unknown actor step status")
        commands = event.get("commands", [])
        if not isinstance(commands, list) or not all(isinstance(c, str) for c in commands):
            raise ValueError("commands must be a list of original tool descriptions")
        observation = event.get("observation")
        if not isinstance(observation, str):
            raise ValueError("complete public observation required")
        # GA has no Terminus2 plan/analysis envelope.  Its complete public
        # response is the upstream analysis input; hidden thinking is never read.
        analysis = event.get("analysis")
        if analysis is None:
            analysis = event.get("response")
        if (hasattr(self.agent._memory, "register_source") or
                getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1"):
            # Candidate provenance accepts only GA's explicitly public body;
            # an auxiliary analysis field cannot be treated as visible text.
            analysis = event.get("response")
        if not isinstance(analysis, str):
            raise ValueError("complete public actor response required")
        plan = (None if getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1"
                else event.get("plan"))
        if plan is not None and not isinstance(plan, str):
            raise ValueError("plan must be text or absent")
        step = attempt + 1
        if hasattr(self.agent._memory, "register_source"):
            bank = self.agent._memory
            if hasattr(bank, "register_leaf"):
                raw_sha = event["source_record_sha256"]
                bank.register_leaf(event["event_id"], "agent_report", analysis,
                                   event["sequence"], "response", raw_sha)
                parsed = json.loads(observation)
                if not isinstance(parsed, dict) or set(parsed) != {"content", "tool_results"}:
                    raise ValueError("unknown GA observation envelope")
                bank.register_leaf(event["event_id"], "agent_report", parsed["content"],
                                   event["sequence"], "observation/content", raw_sha)
                if not isinstance(parsed["tool_results"], list):
                    raise ValueError("invalid GA tool results")
                for index, result in enumerate(parsed["tool_results"]):
                    if not isinstance(result, dict) or set(result) != {"tool_use_id", "content"}:
                        raise ValueError("unknown GA tool result envelope")
                    content = result["content"]
                    if not isinstance(content, str):
                        raise ValueError("unknown GA tool result content type")
                    base_path = f"observation/tool_results/{index}/content"
                    bank.register_leaf(event["event_id"], "tool_observation", content,
                                       event["sequence"], base_path, raw_sha)
                    # Decode only the GA tool-result envelope's documented text
                    # fields, once. Other JSON-looking strings are not guessed.
                    if content.startswith("{"):
                        try:
                            tool_payload = json.loads(content)
                        except json.JSONDecodeError:
                            tool_payload = None
                        if isinstance(tool_payload, dict) and "status" in tool_payload:
                            for field in ("stdout", "stderr", "msg", "output"):
                                value = tool_payload.get(field)
                                if isinstance(value, str) and value:
                                    bank.register_leaf(event["event_id"], "tool_observation",
                                        value, event["sequence"], base_path + "/" + field, raw_sha)
            else:
                bank.register_source(event["event_id"] + ":response", "agent_report",
                                     analysis, event["sequence"])
                bank.register_source(event["event_id"] + ":observation", "tool_observation",
                                     observation, event["sequence"])
            # Only handles actually present in the upstream task+window context
            # can be cited for a new assertion in this trigger.
            recent = self.agent._accumulated_observations[1:][
                -(self.agent._sliding_window_size - 1):]
            previous = [item.get("_source_event_id") for item in recent]
            bank.current_source_ids = [
                source_id for source_id in bank.sources
                if source_id == next(iter(bank.sources))
                or any(source_id.startswith(str(event_id) + ":") for event_id in previous)
                or source_id.startswith(event["event_id"] + ":")]
        self.agent._accumulate_step(step=step, observation=observation,
                                    analysis=analysis, plan=plan, commands=commands)
        if hasattr(self.agent._memory, "register_source"):
            self.agent._accumulated_observations[-1]["_source_event_id"] = event["event_id"]
        if getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1":
            from evidence_gap_context import event_identity
            self.agent._accumulated_observations[-1]["_evidence_identity"] = event_identity(event)
        triggered, reason = self.agent._trigger.should_trigger(step_count=step)
        if triggered:
            if getattr(self.agent, "_research_candidate", None) == "pma_gap_evidence_v1":
                from evidence_gap_context import prepare_context
                prepare_context(self.agent)
            await self.agent._trigger_memory_agent(step_count=step)
        self.last_completed_attempt = attempt
        return {"status": "observed", "triggered": triggered,
                "trigger_reason": reason, "step_count": step}

    async def _predictive_actor_step(self, event: dict[str, Any], attempt: int,
                                     status: str) -> dict[str, Any]:
        if event.get("trajectory") is not None:
            from public_trajectory import validate_trajectory
            trajectory = validate_trajectory(event["trajectory"], round_number=attempt, status=status)
            entry = {"step": attempt, "public_trajectory": trajectory}
        else:
            entry = self._legacy_predictive_entry(event, attempt, status)
        self.agent._accumulated_observations.append(entry)
        self.batch_steps += 1
        triggered = self.batch_steps == self.pma_batch_rounds
        if triggered:
            batch = (self._pending_public_rounds if event.get("trajectory") is not None else
                     self.agent._accumulated_observations[-self.batch_steps:])
            if event.get("trajectory") is not None:
                self.agent._public_active_batch = deepcopy(batch)
            if getattr(self.agent, "_research_candidate", None) == "pma_predictive_read_context_v1":
                trajectory = "\n\n".join(self.agent._format_step_entry(entry)
                    for entry in batch)
                self.agent._memory_agent.set_phase1_context(
                    task=self.agent._task_description, trajectory=trajectory)
            await self.agent._trigger_memory_agent(step_count=attempt)
            self.batch_steps = 0
            self._pending_public_rounds = []
        self.last_completed_attempt = attempt
        return {"status": "observed", "triggered": triggered,
                "trigger_reason": ("eight_new_steps" if triggered else "awaiting_eight_steps")
                    if self.pma_batch_rounds == 8 else
                    ("batch_complete" if triggered else "awaiting_batch"),
                "pma_batch_rounds": self.pma_batch_rounds, "step_count": attempt}

    @staticmethod
    def _legacy_predictive_entry(event, attempt, status):
        """Read the old envelope for archived fixtures; new producers handshake v1."""
        blocks, results = event.get("public_blocks"), event.get("public_results")
        actor_input = event.get("public_input")
        if actor_input is not None and (not isinstance(actor_input, list) or any(
                not isinstance(b, dict) or b.get("type") not in {"text", "tool_result"}
                for b in actor_input)):
            raise ValueError("invalid prepared actor input")
        if blocks is not None and (not isinstance(blocks, list) or any(
                not isinstance(b, dict) or b.get("type") not in {"text", "tool_use"}
                for b in blocks)):
            raise ValueError("invalid public actor blocks")
        if not isinstance(results, list) or any(
                not isinstance(b, dict) or b.get("type") not in {"text", "tool_result"}
                for b in results):
            raise ValueError("invalid public result blocks")
        return {"step": attempt, "public_blocks": blocks, "public_results": results,
                "public_input": actor_input, "step_status": status}

    def _task_end(self, event: dict[str, Any]) -> dict[str, Any]:
        if not self.started or self.ended or self.finalization_attempted:
            raise ValueError("task_end out of order")
        return self._save_final_state(event.get("terminal"), event)

    def _save_final_state(self, terminal: Any, event: dict[str, Any]) -> dict[str, Any]:
        """No-inference finalization; partial bank files never certify success."""
        self.finalization_attempted = True
        try:
            self.agent.save_memory(str(self.archive / "memory.json"))
            if self.task_knowledge_file is not None:
                # Archive the actual exposed snapshot, including a stale snapshot
                # after publication failure; never silently republish on shutdown.
                (self.archive / "task_visible_memory.json").write_bytes(
                    self.task_knowledge_file.path.read_bytes())
            if not all((self.archive / name).is_file() for name in
                       ("memory.json", "trajectory_memory.json")):
                raise RuntimeError("upstream did not save both memory artifacts")
            for name in ("memory.json", "trajectory_memory.json"):
                with (self.archive / name).open("r", encoding="utf-8") as stream:
                    if not isinstance(json.load(stream), dict):
                        raise RuntimeError("upstream memory artifact is not an object")
        except Exception as exc:
            self._record(event, {"status": "save_failed", "error_type": type(exc).__name__,
                                 "terminal": terminal})
            raise
        result = {"status": "saved", "terminal": terminal,
                  "actor_attempts": self.last_attempt}
        if getattr(self.agent, "_research_candidate", None) in {"pma_predictive_f838_v1", "pma_predictive_context_v1", "pma_predictive_read_context_v1"}:
            result.update({"pma_batch_rounds": self.pma_batch_rounds,
                           "trajectory_schema": self.public_trajectory_schema,
                           "unprocessed_tail_steps": self.batch_steps,
                           "unprocessed_tail_attempts": [entry["step"] for entry in
                               self.agent._accumulated_observations[-self.batch_steps:]]
                               if self.batch_steps else [],
                           "unprocessed_public_attempts": [entry["step"] for entry in
                               self._pending_public_rounds]})
        return result

    def finalize_without_event(self, reason: str) -> dict[str, Any]:
        """Bounded host shutdown after ordinary Task event channel is unavailable."""
        if self.finalization_attempted or not self.started:
            return {"status": "not_saved", "reason": reason}
        result = self._save_final_state({"result": "TASK_TERMINAL_UNKNOWN"},
                                        {"kind": "host_finalize", "reason": reason})
        self.ended = True
        return {**result, "status": "saved_without_task_end", "reason": reason}
