"""Profiled Claude transport. Prompts, tools and memory policy stay in the manager."""
from harbor.llms.lite_llm import LiteLLM
from harbor.llms.utils import add_anthropic_caching

from claude_memory_retry import call_with_retries


class ClaudeManagerLLM(LiteLLM):
    supported_continuation_modes = frozenset({'receipt_only', 'legacy_text'})

    def __init__(self, profile, *, temperature, continuation_mode, explicit_temperature):
        if continuation_mode not in self.supported_continuation_modes:
            raise ValueError('unsupported Claude continuation mode')
        super().__init__(model_name=profile['provider'] + '/' + profile['model'],
            api_base=profile['apibase'], api_key=profile['apikey'], temperature=temperature,
            max_thinking_tokens=None, reasoning_effort=None)
        self.profile = dict(profile)
        self.context_window_tokens = profile.get('model_context_window')
        self.output_limit_tokens = profile['max_tokens']
        if self.context_window_tokens is not None and (
                type(self.context_window_tokens) is not int or
                self.context_window_tokens <= self.output_limit_tokens):
            raise ValueError('declared model_context_window must exceed max_tokens')
        self.continuation_mode = continuation_mode
        self.explicit_temperature = explicit_temperature

    @property
    def generation_parameters(self):
        """Native Messages fields; do not infer capabilities from SDK model aliases."""
        return {'model': self.profile['model'], 'temperature': self._temperature,
                'max_tokens': self.profile['max_tokens'],
                'thinking': {'type': self.profile.get('thinking_type', 'adaptive')},
                'output_config': {'effort': self.profile['reasoning_effort']}}

    async def call(self, *, prompt, system, tools=None, message_history=None):
        parameters = self.generation_parameters
        request = dict(prompt=prompt, system=system, tools=tools,
                       max_tokens=parameters['max_tokens'], drop_params=False,
                       thinking=parameters['thinking'], output_config=parameters['output_config'],
                       allowed_openai_params=['thinking'],
                       timeout=self.profile['read_timeout'])
        if prompt is None:
            if (self.continuation_mode != 'receipt_only' or not message_history
                    or message_history[-1].get('role') != 'tool'):
                raise ValueError("receipt-only continuation requires the Claude manager's tool receipt")
            if not isinstance(system, str) or not system.strip():
                raise ValueError('receipt-only continuation requires the full system prompt')
            messages = [{'role': 'system', 'content': system}, *message_history]
            request['messages'] = add_anthropic_caching(messages, self._model_name)
            request['prompt'] = ''  # Required by Harbor; the override above is sent.
        if self.explicit_temperature:
            request['temperature'] = self._temperature
        if message_history is not None:
            request['message_history'] = message_history
        return await call_with_retries(self.call_once,
            max_retries=self.profile.get('max_retries', 2),
            observer=getattr(self, '_pma_retry_observer', None), **request)
