"""Native reminder tool, shared history/receipts, ordinary no-tool completion."""
import copy

from .read_context_predictive_memory_agent import (
    ReadContextPredictiveMemoryAgent, UnifiedMemoryAgentResult, MemoryOperation,
    PMAPhaseError, PMAToolRecoveryExhausted, PMADecisionRecoveryExhausted,
    MAX_CONSECUTIVE_TOOL_ERROR_ROUNDS, MAX_CONSECUTIVE_DECISION_ERROR_ROUNDS,
    PUBLIC_FORECAST_REMINDER, has_public_text,
)

_REMINDER_SYSTEM_PREFIX = """You are the task agent's "selective attention" module. Information can become useful long after it first appears. Anticipate what the task agent may need to look up later, save the relevant material, and recognize when that need arises. Bring overlooked information back into view so the task agent can judge for itself.

The <task_description> tags contain the task agent's original task, and the <task_trajectory> tags contain the task agent's newly observed execution trajectory.

## Tools

- memory_add: Save information in the knowledge bank.
- memory_read: Read all information currently saved in the knowledge bank. Set bank_id to "knowledge" when calling it.
- send_reminder: Record material and any necessary context to present to the task agent. Everything successfully recorded during a wake is delivered in call order after that wake completes normally; later content does not replace earlier content.

## Action Principles

- When organizing or presenting selected information, you must preserve distinctions and qualifications that could affect the judgment, including anything inconsistent with the current explanation or plan.
- Before calling memory_add, briefly explain which information you selected and why. Before calling send_reminder, briefly explain which material you selected and why it needs to be presented now.
- Before each call to send_reminder, first call memory_read to retrieve information from the knowledge bank.

Please manage task information in the following order:

1. Recognize when saved information is needed. Use memory_read to review the knowledge bank. The task agent you see now is the future reader you saved this material for. What questions can the saved material help answer? You must identify which of those questions have come up in the newly observed work, even if the task agent never asked them explicitly. When the work calls for earlier information but the task agent has overlooked it, there is a disconnect between earlier and later steps. If revisiting that disconnect would still help, use send_reminder to present the earlier information alongside the part of the work that calls for it. Otherwise, do not call send_reminder.

2. Predict and save. After making the decision above, imagine the task has progressed another eight turns and the knowledge bank is the task agent's only way to revisit the original task description and the newly observed execution trajectory."""

REMINDER_TOOL_SYSTEM = _REMINDER_SYSTEM_PREFIX + (
    " You must predict what the task agent might need to look up as it continues its work. "
    "Use memory_add to organize and save the information it would need to find, together "
    "with any necessary context, so it can understand what that information meant at the "
    "time and use it to make further judgments.\n"
)

THINK_WAKE_CONTINUATION = (
    'This is an automatic continuation of the current wake. There is no new task trajectory. '
    'Complete any remaining information management, then end this wake with ordinary text.'
)

THINK_TOOL_DESCRIPTION = (
    'Record a working note for your subsequent reasoning about the available information. '
    'This tool does not obtain or verify new information, modify the knowledge bank, '
    'or send content to the task agent. The note remains in your conversation history.'
)
THINK_REMINDER_SYSTEM = """You are the task agent's selective attention module. Save information that may matter long after it first appears, and bring it back when the task agent needs it but overlooks it. You decide what deserves attention. The task agent decides what to do.

<task_description> is the original task assigned to the task agent. <task_trajectory> contains its newly observed work. These are your sources.

## Tools

- memory_read: Read the entire knowledge bank. Set bank_id to "knowledge".
- think: Record a working note. This does not verify anything, write to the bank, or contact the task agent.
- send_reminder: Record material for the task agent. All reminders recorded during a wake are delivered in order when the wake ends normally. Later reminders do not replace earlier ones.
- memory_add: Save selected material in the knowledge bank.

## Action principles

- **Find connections.** Use your judgment to spot links or conflicts the task agent may have missed. Do not supply your own diagnosis or solution, or declare the task complete.
- **Stay faithful to the record.** Distinguish what was observed from what was inferred. Your own notes, reminders, and earlier summaries are not independent evidence.
- Before each call to send_reminder, first call memory_read.
- Immediately before each send_reminder or memory_add, call think on its own. Once it returns, refer back to the record. If the call is still needed, briefly explain what you selected and why, then make that one tool call in the new response.

Work in this order.

## 1. Recognize a disconnect between earlier and later steps

Use memory_read to review the knowledge bank. Look back over the newly observed work. Which earlier information matters to a step the task agent has taken or is considering? Has it taken that information into account?

A disconnect occurs when the work calls for earlier information and the task agent overlooks it. An unfinished step alone is not a disconnect. Only send a reminder if revisiting the step would still help.

- **think** What has the task agent overlooked? If it is drawing a conclusion, what else must be true for that conclusion to follow from the observations?
- **send_reminder** Put the overlooked detail alongside the relevant part of the work and explain the connection. If the same result could call for different actions, point out the deciding condition and whether the record establishes it.

If no reminder is needed, do not call send_reminder.

## 2. Predict and save

Imagine the task has progressed another eight turns. The task agent can revisit the original task and the newly observed work only through the knowledge bank.

You must predict which details from those records it will need to continue or reassess its work, even if it may not think to ask for them.

- **think** Without this detail, what might the task agent have to rediscover or guess?
- **memory_add** Group related details by what the task agent may need to look up. Save the information itself with enough context to use it even if today's explanation changes. Preserve the conditions under which it applies and leave unresolved questions open.
"""

THINK_TOOL = {
    'type': 'function', 'function': {
        'name': 'think', 'description': THINK_TOOL_DESCRIPTION,
        'parameters': {'type': 'object', 'properties': {
            'thought': {'type': 'string', 'description': 'Your working note about the available information.'}
        }, 'required': ['thought'], 'additionalProperties': False},
    },
}

REMINDER_TOOL = {
    'type': 'function', 'function': {
        'name': 'send_reminder',
        'description': 'Record material and any necessary context to present to the task agent. Everything successfully recorded during a wake is delivered in call order after that wake completes normally; later content does not replace earlier content. This call does not deliver it immediately.',
        'parameters': {'type': 'object', 'properties': {
            'content': {'type': 'string', 'description': 'The complete material and necessary context to present to the task agent. It may include original text, code, or formulas.'}
        }, 'required': ['content'], 'additionalProperties': False},
    },
}


def is_wake_completion(response):
    if getattr(response, 'tool_calls', None):
        return False
    raw = getattr(response, 'content', None)
    if not isinstance(raw, str) or not has_public_text(raw):
        return False
    if any(marker in raw[-100:] for marker in ('[!!! 流异常中断', '!!!Error:', 'max_tokens !!!]')):
        return False
    return not any(getattr(response, key, None) in {'length', 'max_tokens', 'error'}
                   for key in ('finish_reason', 'stop_reason'))


class PMAWakeBudgetExhausted(RuntimeError):
    """The buffered wake reached its explicit model-call budget without finishing."""


class ReminderToolMemoryAgent(ReadContextPredictiveMemoryAgent):
    """Original reminder loop, optionally requiring think before each write."""

    def __init__(self, *args, think_buffer=False, receipt_only_continuation=False,
                 max_wake_rounds=None, **kwargs):
        if not isinstance(think_buffer, bool):
            raise ValueError('think_buffer must be a boolean')
        if max_wake_rounds is not None and (type(max_wake_rounds) is not int or max_wake_rounds < 3):
            raise ValueError('max_wake_rounds must be None or an integer of at least 3')
        if receipt_only_continuation and not think_buffer:
            raise ValueError('receipt-only continuation requires think_buffer')
        self._receipt_only_continuation = receipt_only_continuation
        self._think_buffer = think_buffer
        self._max_wake_rounds = max_wake_rounds
        super().__init__(*args, **kwargs)

    def reset_conversation_history(self):
        super().reset_conversation_history()
        self._recorded_reminders = []

    def get_tools_schema(self):
        tools = super().get_tools_schema() + [copy.deepcopy(REMINDER_TOOL)]
        return tools + [copy.deepcopy(THINK_TOOL)] if self._think_buffer else tools

    def _record_thought(self, args):
        if set(args) != {'thought'}:
            raise ValueError('think accepts only thought')
        thought = args['thought']
        if not isinstance(thought, str) or not thought.strip():
            raise ValueError('thought must be nonempty text')
        return MemoryOperation(action='think', content=thought)

    def _record_reminder(self, args):
        if set(args) != {'content'}:
            raise ValueError('send_reminder accepts only content')
        content = args['content']
        if not isinstance(content, str) or not content.strip():
            raise ValueError('reminder content must be nonempty text')
        self._recorded_reminders.append(content)
        return MemoryOperation(action='send_reminder', content=content)

    async def process(self, observation, step_count=0):
        self._step = step_count
        self._unified_rounds = []
        self._phase1_operations = []
        self._recorded_reminders = []
        try:
            prompt = self._build_phase1_prompt(observation, step_count)
            response = await self._call_llm_phase1(prompt)
            return UnifiedMemoryAgentResult(
                operations=list(self._phase1_operations),
                should_inject=bool(self._recorded_reminders),
                context_for_action='\n\n'.join(self._recorded_reminders) if self._recorded_reminders else None,
                raw_response_phase1=getattr(response, 'content', None) or '',
                user_prompt_phase1=prompt, loop_mode='reminder_tool',
                loop_rounds=copy.deepcopy(self._unified_rounds), termination='wake_no_tool')
        except Exception as exc:
            raise PMAPhaseError('unified', exc) from exc

    async def _call_llm_phase1(self, user_prompt):
        prior = self._p1_prior(user_prompt, new_wake=True)
        self._new_trajectory = None
        error_rounds = empty_rounds = 0
        thought_ready = False
        while True:
            if (self._think_buffer and self._max_wake_rounds is not None
                    and len(self._unified_rounds) >= self._max_wake_rounds):
                raise PMAWakeBudgetExhausted(
                    f'think-buffer wake exceeded {self._max_wake_rounds} model calls')
            allowed = None
            if self._think_buffer and not thought_ready:
                allowed = {'memory_read', 'think'}
            system = THINK_REMINDER_SYSTEM if self._think_buffer else REMINDER_TOOL_SYSTEM
            if self._p1_public_text_missing:
                system += '\n\n' + PUBLIC_FORECAST_REMINDER
            tools = self.get_tools_schema()
            if allowed is not None:
                tools = [tool for tool in tools if tool['function']['name'] in allowed]
            response = await self.llm.call(prompt=user_prompt, system=system,
                tools=tools, message_history=prior)
            operations, _ = self._record_p1_response(response, allowed_tools=allowed,
                exclusive_tools={'think', 'send_reminder', 'memory_add'} if self._think_buffer else None)
            self._phase1_operations.extend(operations)
            if operations:
                # A fresh, successful standalone think authorizes one subsequent write.
                # Reads bring new material; writes and errors require consideration again.
                thought_ready = (len(operations) == 1 and operations[0].success
                                 and operations[0].action == 'think')
            raw = getattr(response, 'content', None) or ''
            if any(op.action == 'add' for op in operations):
                self._p1_public_text_missing = not has_public_text(raw)
            elif has_public_text(raw):
                self._p1_public_text_missing = False
            failed = any(not operation.success for operation in operations)
            completed = is_wake_completion(response)
            self._unified_rounds.append({
                'round': len(self._unified_rounds) + 1, 'stage': 'manage',
                'prompt': user_prompt, 'content': raw,
                'operation_count': len(operations), 'tool_error': failed,
                'reminders_recorded': len(self._recorded_reminders),
                'wake_completed': completed})
            if self._think_buffer:
                self._unified_rounds[-1].update(
                    think_buffer=True, thought_ready=thought_ready,
                    max_wake_rounds=self._max_wake_rounds)
            if completed:
                return response
            error_rounds = error_rounds + 1 if failed else 0
            empty_rounds = empty_rounds + 1 if not operations else 0
            if error_rounds >= MAX_CONSECUTIVE_TOOL_ERROR_ROUNDS:
                raise PMAToolRecoveryExhausted(f'{error_rounds} consecutive tool-error rounds')
            if empty_rounds >= MAX_CONSECUTIVE_DECISION_ERROR_ROUNDS:
                raise PMADecisionRecoveryExhausted(f'{empty_rounds} invalid no-tool responses')
            user_prompt = (
                'Review the tool receipts and correct failed calls if needed. Do not repeat successful calls.'
                if failed else
                (None if self._receipt_only_continuation else
                 THINK_WAKE_CONTINUATION if self._think_buffer else 'Continue.') if operations else
                'No valid completion was received. Continue if needed, or finish with ordinary text without tool calls.')
            prior = self._p1_prior(user_prompt, new_wake=False)
