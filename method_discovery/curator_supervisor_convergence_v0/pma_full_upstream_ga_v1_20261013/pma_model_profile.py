"""Bind the opt-in predictive PMA to one explicit model profile.

This module selects configuration only. It does not change PMA prompts,
memory operations, trigger cadence, or task-agent settings.
"""

from __future__ import annotations

import json
import math


READ_CONTEXT = "pma_predictive_read_context_v1"
MATERIAL_LIMITS = {
    'quotes': {'memory_add': 0, 'send_reminder': 0},
    'mixed': {'memory_add': None, 'send_reminder': None},
    'brief': {'memory_add': 0, 'send_reminder': 32},
}
CLAUDE_MODELS = {"claude-opus-4-8", "claude-opus-5", "claude-opus-5-5", "claude-fable-5"}
OPENAI_MODELS = {"gpt-6.1-sol", "gpt-6-sol", "gpt-6-astra"}


def continuation_mode(profile: dict | None, candidate: str) -> str:
    """Resolve the protocol independently of temperature, validating transport support.

    Unprofiled/historical constructors retain their original text protocol.
    A Responses comparison must choose legacy_text explicitly; never silently
    change the conversation protocol just because the model was changed.
    """
    if candidate != READ_CONTEXT or profile is None:
        return "legacy_text"
    mode = profile.get("continuation_mode", "receipt_only")
    if mode not in ("receipt_only", "legacy_text"):
        raise ValueError("continuation_mode must be receipt_only or legacy_text")
    if profile.get("model") in OPENAI_MODELS and mode != "legacy_text":
        raise ValueError("Responses transport requires explicit continuation_mode=legacy_text; "
                         "receipt_only is not supported by that adapter")
    return mode


def read_context_temperature(profile: dict) -> int | float:
    """Requested Claude manager temperature, not a claim of provider support."""
    value = profile.get("temperature", 1)
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not 0 <= value <= 1 or not math.isfinite(value)):
        raise ValueError("Claude PMA temperature must be a finite number from 0 to 1")
    return value


def observation_settings(profile, candidate):
    """Opt-in manager experiment. No options are forwarded to the provider."""
    if not profile or 'observation' not in profile:
        return {}
    options = profile['observation']
    if (candidate != READ_CONTEXT or not isinstance(options, dict)
            or options.keys() - {'start', 'source_view', 'independent_role', 'work_view', 'commission',
                                 'select_material', 'defer_commit', 'history_lookup'}
            or options.get('start', 'original') not in ('original', 'brief', 'pinned')
            or options.get('commission', 'none') not in ('none', 'short', 'full')
            or (options.get('source_view') and options.get('work_view'))
            or any(type(options.get(k, False)) is not bool
                   for k in ('source_view', 'work_view', 'independent_role', 'defer_commit', 'history_lookup'))):
        raise ValueError('invalid observation settings for predictive read context')
    mode = options.get('select_material', False)
    if mode is not False and (not isinstance(mode, str) or mode not in MATERIAL_LIMITS
                              or not options.get('source_view')):
        raise ValueError('observation.select_material requires source_view and quotes, mixed or brief')
    if options.get('defer_commit') or options.get('history_lookup'):
        if mode != 'brief' or options.get('commission', 'none') != 'none':
            raise ValueError('defer_commit and history_lookup require brief selection without a commission')
    return dict(options)


def observer_kwargs(options):
    """Share the manager's presentation options between live and isolated wakes."""
    return dict(brief=options.get('start') == 'brief',
                independent_role=options.get('independent_role', False),
                work_view=options.get('work_view', False),
                select_material=options.get('select_material', False),
                defer_commit=options.get('defer_commit', False),
                history_lookup=options.get('history_lookup', False),
                commission=options.get('commission', 'none'))


def load_profile(raw: bytes, candidate: str) -> tuple[str, dict]:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("PMA profile container must be an object")
    if candidate == READ_CONTEXT and set(data) == {"pma_model"}:
        name = "pma_model"
    else:
        name = "claude_monitor_opus48"
    profile = data.get(name)
    if not isinstance(profile, dict):
        raise ValueError("bound PMA model profile is missing")
    if not profile.get("apibase") or not profile.get("apikey"):
        raise ValueError("PMA model profile lacks transport configuration")
    observation_settings(profile, candidate)
    if candidate != READ_CONTEXT:
        expected = ("anthropic", "messages", "claude-opus-4-8", "adaptive")
        actual = tuple(profile.get(k) for k in
                       ("provider", "api_mode", "model", "thinking_type"))
        if actual != expected:
            raise ValueError("non-candidate PMA profile differs from Opus 4.8")
        return name, profile
    model = profile.get("model")
    if model in CLAUDE_MODELS:
        if (profile.get("provider"), profile.get("api_mode"),
                profile.get("thinking_type")) != ("anthropic", "messages", "adaptive"):
            raise ValueError("Claude PMA profile route differs")
        profile["temperature"] = read_context_temperature(profile)
    elif model in OPENAI_MODELS:
        if (profile.get("provider"), profile.get("api_mode")) != ("openai", "responses"):
            raise ValueError("GPT PMA profile must use Responses API")
        if "temperature" in profile or "thinking_type" in profile or profile.get("store") is not False:
            raise ValueError("GPT PMA profile has unsupported or stored-response settings")
        if (not isinstance(profile.get("model_context_window"), int) or
                profile["model_context_window"] <= profile.get("max_tokens", 0)):
            raise ValueError("GPT PMA context window must be explicit")
    else:
        raise ValueError("PMA model is not in the frozen comparison")
    if profile.get("reasoning_effort") != "high":
        raise ValueError("PMA reasoning effort identity differs")
    if profile.get("max_tokens") != 8192:
        raise ValueError("PMA output-token limit identity differs")
    if not isinstance(profile.get("read_timeout"), (int, float)) or profile["read_timeout"] <= 0:
        raise ValueError("PMA request timeout missing")
    if not isinstance(profile.get("max_retries"), int) or profile["max_retries"] < 0:
        raise ValueError("PMA retry setting missing")
    continuation_mode(profile, candidate)
    return name, profile
