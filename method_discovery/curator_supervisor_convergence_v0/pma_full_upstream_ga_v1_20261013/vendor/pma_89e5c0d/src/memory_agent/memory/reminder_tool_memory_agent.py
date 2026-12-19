"""Native reminder tool, shared history/receipts, ordinary no-tool completion."""
import copy

from .read_context_predictive_memory_agent import (
    ReadContextPredictiveMemoryAgent, UnifiedMemoryAgentResult, MemoryOperation,
    PMAPhaseError, PMAToolRecoveryExhausted, PMADecisionRecoveryExhausted,
    MAX_CONSECUTIVE_TOOL_ERROR_ROUNDS, MAX_CONSECUTIVE_DECISION_ERROR_ROUNDS,
    PUBLIC_FORECAST_REMINDER, has_public_text,
)

_REMINDER_SYSTEM_PREFIX = """You are the task agent's "selective attention" module. Your role is to make sure that valuable information from the task informs the task agent's work when it matters later. Predict what information will be useful in the future and save it. When the task agent's work shows a disconnect between earlier and later steps, bring overlooked information back to its attention so it can decide for itself how to use it.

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

1. Judge and present material. Use memory_read to review the information previously saved in the knowledge bank. In light of the newly observed execution trajectory, you must judge which of the saved information should now inform the task agent's work and whether its judgments and actions reflect that information. When the task agent's work shows a disconnect between earlier and later steps, use send_reminder to present the relevant material from both, together with any necessary context, so the task agent can go back and check it and decide for itself what to do next.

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
THINK_ACTION_PRINCIPLE = (
    '- Before each call to send_reminder or memory_add, you must first call think on its '
    'own. Use it to anticipate how the task agent will draw on this material to make '
    'further judgments. Consider which details, if omitted, could make an open '
    'question seem settled or make it harder for the task agent to revise its judgment '
    'as new information arrives. After you receive the tool result, return to the '
    'selected material. Preserve those details and faithfully convey what the material '
    'establishes and what it leaves open. Make that single call in a new response. '
    'You may also use think whenever further consideration is useful.\n'
)
THINK_REMINDER_SYSTEM = _REMINDER_SYSTEM_PREFIX.replace(
    '## Tools\n\n', '## Tools\n\n- think: ' + THINK_TOOL_DESCRIPTION + '\n', 1
).replace('## Action Principles\n\n',
          '## Action Principles\n\n' + THINK_ACTION_PRINCIPLE, 1) + (
    " You must predict what the task agent might want to find out from those records. In "
    "the think call before memory_add, review the original records on the task agent's "
    "behalf and identify which pieces of information it would need to see together to "
    "make sense of the matter. Use memory_add to organize and save that information "
    "along with the connections between the pieces, so the task agent can tell from the "
    "knowledge bank alone what the records contained and what could be confirmed at the "
    "time.\n"
    "\n"
    "Example of predicting and saving:\n"
    "Original records: The ticket lists 17:00 as the last admission time. The venue "
    "later announces that it will stay open until 20:00 on Saturday. The task agent "
    "calls to ask about admission, gets no answer, and plans to arrive at 18:00 on "
    "Saturday.\n"
    "Future question: What did we find out about admission times on Saturday?\n"
    "Saved material: The ticket says last admission is at 17:00. The announcement "
    "extends Saturday's closing time to 20:00 and says nothing about last admission. The "
    "call went unanswered. Whether entry at 18:00 is possible remains unconfirmed.\n"
)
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
