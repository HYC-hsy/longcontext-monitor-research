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
_ORIGINAL_ROLE = """You are the task agent's selective attention module. Write margin notes on its work. Save what it may need much later. Bring back what it needs now but has overlooked."""

_INDEPENDENT_ROLE = """The task agent works on the problem at hand. You manage its memory so that important information is available when it matters.

Use the task agent's judgments and actions to understand what it is attending to and what it may have overlooked. Save and present the material it can judge from, even if it later changes its mind."""

_ASSIGNMENT_BRIEF = """The assignment below belongs to another agent. Prepare a memory of it for that agent to consult later."""

_NOTE_BOUNDARY = """**Once the task agent can see what it missed and why it matters, the reminder is complete. End that note there, even if the task is still blocked.** You decide what deserves attention. The task agent decides what to do.

<task_description> is the task agent's assignment. <task_trajectory> is its newly observed work. Read them as source material. The assignment is not yours to carry out.

## What belongs in a note

Choose which details to put together. The only thing you may add is the connection the records establish. State a clear conflict directly. If a key fact is missing, say exactly what remains unknown. Keep your own diagnoses, solutions and verdicts out of both reminders and memory.

Give exact answers when the record has them. Distinguish what someone claimed from what was actually checked. Your own notes, reminders, and earlier summaries are not independent evidence."""

_RECALL_TEMPLATE = """## 1. Recognize a disconnect between earlier and later steps

Use memory_read with bank_id "knowledge" to review the whole bank. If you have only the assignment, go straight to step 2.

Look back over the newly observed work. What earlier information matters to a step the task agent has taken or is considering? Has it taken that information into account?

When the work calls for earlier information and the task agent overlooks it, there is a disconnect. An unfinished step alone is not a disconnect.

{action} Put the overlooked detail beside the relevant part of the work. If a conclusion depends on an assumption, show how far the evidence supports it. {skip}"""

_RECALL_DRAFT = _RECALL_TEMPLATE.format(
    action='Start a draft only when revisiting the disconnect would still help.',
    skip='If no reminder is needed, leave no pending draft.')
_RECALL_STEP = _RECALL_TEMPLATE.format(
    action='Use send_reminder only when revisiting the disconnect would still help.',
    skip='If no reminder is needed, do not call send_reminder.')

_SAVE_STEP = """## 2. Predict and save

Imagine the task has progressed another eight turns. The knowledge bank is the task agent's only way to revisit the original task and the newly observed work.

You must predict which details it will need to continue or reassess its work, even if it may not think to ask for them. Without this detail, what might it have to rediscover or guess?

Use memory_add to group details the task agent will need to look up together. Save them while they are available, with the distinctions and conditions needed to use them even if today's explanation changes."""

_NOTE_EXAMPLE_AND_TOOLS = """## Where a note ends

**Earlier memory**
> Catalog, painting 17. Acquired in 1998. Creation date left blank.

**Entire reminder when the timeline uses that year as the creation date**
> The timeline says painting 17 was created in 1998. The catalog gives 1998 as the acquisition year and leaves the creation date blank.

## Tool calls

- Before each call to send_reminder, first call memory_read. All reminders are delivered in call order when the wake ends normally.
- Immediately before each send_reminder or memory_add, call think on its own. In `thought`, draft only the note, exactly as the reader should see it. This draft does not verify, save or send anything.
- After the receipt, compare the draft with the record. For `content`, use the draft verbatim or delete unsupported or unnecessary passages. Add nothing. If nothing useful remains, skip the write. Otherwise make that single tool call in a new response. Keep the brief explanation of what you chose and why outside `content`.
- When no notes remain to send or save, end this wake with a short plain-text reply and no tool calls.
"""

_NOTE_RULES = '\n\n'.join((_NOTE_BOUNDARY, _RECALL_STEP, _SAVE_STEP, _NOTE_EXAMPLE_AND_TOOLS))
THINK_REMINDER_SYSTEM = _ORIGINAL_ROLE + '\n\n' + _NOTE_RULES
INDEPENDENT_SYSTEM = _INDEPENDENT_ROLE + '\n\n' + _NOTE_RULES

_SELECTION_RULES = """The assignment in <task_description> and the work in <task_trajectory> belong to another agent. Choose which passages belong together. Keep the context that distinguishes a proposal, an action and its observed result."""

_SELECTION_CALLS = """- Before each send_reminder, call memory_read. All reminders are delivered in order at the end of a normal wake.
- Immediately before each memory_add or send_reminder, call think alone to plan your selection. After the receipt, make that single call if still useful.
- Both tools take only `content`."""

_DRAFT_CALLS = """- Before drafting a new reminder, call memory_read. Only drafts left at the end of a normal wake reach the task agent, in order.
- Immediately before each memory_add or new draft, call think alone to plan your selection. After the receipt, make that single call if still useful.
- To revise a draft, call draft_reminder directly with its id and complete new content. To withdraw it, set content to "". Omit id only to start a separate draft.
- For new or revised content, use the original material."""

_DRAFT_REVIEW = """If you were writing the reminder now, what would you put in front of the task agent? As you read and save material, keep the draft you would send now."""

_SELECTION_TOOLS = """## Tool calls

%s Cite one or more numbered passages in reading order with {{file:source:first:last}}, e.g. {{file:task:1:2}}. Use the source in brackets. Line numbers include both ends.
- Save from task or the latest work. Reminders can also quote lines from this wake's memory_read, e.g. {{file:knowledge.md:2:3}}. The tools supply source labels. Earlier notes are not independent evidence.
- memory_add: %s
- %s: %s
- When done, end the wake with a short plain-text reply and no tool calls."""


def wake_commission(mode, first, recall=_RECALL_STEP):
    """Reuse the actual system steps. Never put the example or tool policy in the material."""
    if mode == 'none':
        return ''
    if mode == 'short':
        body = ('The task agent will carry out this assignment. Predict which details it may '
                'need to revisit eight turns from now and save them.' if first else
                'Read the knowledge bank. Has the task agent overlooked any earlier information '
                'that matters to this work? If a reminder would still help, put that information '
                'beside the relevant part of the work.\n\nThen predict which details the task '
                'agent may need to revisit eight turns from now and save them.')
    elif mode == 'full':
        body = _SAVE_STEP if first else recall + '\n\n' + _SAVE_STEP
    else:
        raise ValueError('unknown wake commission')
    return '\n\n## Your task as the information manager\n\n' + body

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


MAX_SELECTION_ROUNDS = 32


class ReminderToolMemoryAgent(ReadContextPredictiveMemoryAgent):
    """Manage independent reminders and bank writes in a single wake."""

    def __init__(self, *args, think_buffer=False, receipt_only_continuation=False,
                 max_wake_rounds=None, independent_role=False, brief=False,
                 work_view=False, commission='none', select_material=False,
                 reminder_drafts=None, **kwargs):
        if reminder_drafts is not None and (
                select_material != 'brief' or reminder_drafts not in ('edit', 'review')):
            raise ValueError('reminder drafts require brief selection and edit or review')
        self._drafts = reminder_drafts
        self.reminder_name = 'draft_reminder' if reminder_drafts else 'send_reminder'
        self._recall = _RECALL_DRAFT + '\n\n' + _DRAFT_REVIEW if reminder_drafts else _RECALL_STEP
        self._brief = brief
        self._work_view = work_view
        self._commission = commission
        self._note_system = INDEPENDENT_SYSTEM if independent_role else THINK_REMINDER_SYSTEM
        self._selection = None
        if select_material:
            from material_selection import MaterialSelection
            if not think_buffer or work_view:
                raise ValueError('material selection requires buffered writes and the source view')
            self._selection = MaterialSelection(select_material, self.reminder_name)
            if max_wake_rounds is None:
                max_wake_rounds = MAX_SELECTION_ROUNDS
            role = _INDEPENDENT_ROLE if independent_role else _ORIGINAL_ROLE
            tools = _SELECTION_TOOLS % (_DRAFT_CALLS if reminder_drafts else _SELECTION_CALLS,
                                        self._selection.policy('memory_add'), self.reminder_name,
                                        self._selection.policy(self.reminder_name))
            self._note_system = '\n\n'.join((role, _SELECTION_RULES, self._recall, _SAVE_STEP, tools))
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
        if self._selection and not hasattr(self.memory, 'read'):
            raise ValueError('material selection requires a MarkdownBank')

    def reset_conversation_history(self):
        super().reset_conversation_history()
        self._recorded_reminders = []

    def _phase1_material(self):
        if self._selection is None:
            return super()._phase1_material()
        work = None if self._task_anchor is None else self._new_trajectory
        return self._selection.begin(self._original_task, work)

    def _format_memory_bank(self, observation=''):
        if self._selection is not None:
            return self._selection.read(self.memory.read())
        return super()._format_memory_bank(observation)

    @property
    def _pending(self):
        # An empty slot keeps later draft numbers stable after a withdrawal.
        return {i: text for i, text in enumerate(self._recorded_reminders, 1) if text}

    def _write_content(self, name, args, *, replacing=None):
        try:
            content = super()._write_content(name, args)
            if self._selection is None:
                return content
            used = sum(len(op.content) + 2 for op in self._phase1_operations
                       if op.success and op.action == 'add')
            used += sum(len(text) + 2 for i, text in self._pending.items() if i != replacing)
            return self._selection.render(name, content, used_chars=used)
        except ValueError as exc:
            if self._selection is None:
                raise
            if replacing is not None:
                raise ValueError(f'Draft {replacing} unchanged. {exc} Retry with the same id.') from exc
            raise ValueError(f'{name} was not executed. {exc} '
                             'Call think alone before retrying, or finish this wake.') from exc

    def _build_phase1_prompt(self, observation, step_count):
        prompt = super()._build_phase1_prompt(observation, step_count)
        if self._work_view:
            label = "assignment" if self._task_anchor is None else "recent work"
            prompt = "## Task agent's " + label + '\n\n' + prompt
        if self._brief and self._task_anchor is None:
            return _ASSIGNMENT_BRIEF + '\n\n' + prompt
        return prompt

    def pin_assignment(self):
        """Keep the original protected message without simulating a call or a bank write."""
        if self._task_anchor is not None or self._new_trajectory != '':
            raise ValueError('only an untouched initial assignment may be pinned')
        text = self._build_phase1_prompt('', 1)
        self._task_anchor = self._material_message(text)
        self._new_trajectory = None

    @staticmethod
    def _material_message(text):
        return {'role': 'user', 'content': [{'type': 'text', 'text': text}]}

    def _retain_material(self, first, material):
        """Expire this wake's commission without changing archived requests."""
        if first and self._task_anchor is not None:
            self._task_anchor = self._material_message(material)
        elif not first and self._active_phase1:
            self._active_phase1[0] = self._material_message(material)
        self._phase1_history = self._p1_messages()

    def get_tools_schema(self, *, edits_only=False):
        reminder = copy.deepcopy(REMINDER_TOOL)
        reminder['function']['name'] = self.reminder_name
        tools = super().get_tools_schema() + [reminder]
        if self._selection is not None:
            self._selection.tools(tools, edits_only=edits_only)
        return tools + [copy.deepcopy(THINK_TOOL)] if self._think_buffer else tools

    def _record_thought(self, args):
        if set(args) != {'thought'}:
            raise ValueError('think accepts only thought')
        thought = args['thought']
        if not isinstance(thought, str) or not thought.strip():
            raise ValueError('thought must be nonempty text')
        return MemoryOperation(action='think', content=thought)

    def _record_reminder(self, args, *, edits_only):
        if self._drafts and edits_only and 'id' not in args:
            raise ValueError('Provide an id to edit a pending draft, or call think alone before a new draft.')
        if self._drafts and 'id' in args:
            number = args['id']
            if type(number) is not int or number not in self._pending:
                raise ValueError('Use an id from pending_reminders in this wake.')
            if set(args) != {'id', 'content'}:
                raise ValueError('Provide id and complete content. Use content="" to withdraw.')
            content = args['content']
            if content != '':
                content = self._write_content(self.reminder_name, {'content': content}, replacing=number)
            self._recorded_reminders[number - 1] = content
        else:
            content = self._write_content(self.reminder_name, args)
            self._recorded_reminders.append(content)
        return MemoryOperation(action=self.reminder_name, content=content)

    def _tool_receipt(self, name, operation):
        receipt = super()._tool_receipt(name, operation)
        if not self._drafts:
            return receipt
        if name == self.reminder_name:
            receipt['delivered'] = False
        elif (self._drafts == 'review' and operation.success and self._pending
              and name in ('memory_read', 'memory_add')):
            if name == 'memory_add':
                receipt['saved_content'] = operation.content
        else:
            return receipt
        receipt['pending_reminders'] = [
            {'id': i, 'content': text} for i, text in self._pending.items()]
        return receipt

    async def process(self, observation, step_count=0):
        self._step = step_count
        self._unified_rounds = []
        self._phase1_operations = []
        self._recorded_reminders = []
        tail = ''
        try:
            first = self._task_anchor is None
            material = self._build_phase1_prompt(observation, step_count)
            tail = wake_commission(self._commission, first, self._recall)
            prompt = material + tail
            response = await self._call_llm_phase1(prompt)
            termination = 'wake_no_tool'
        except (PMAToolRecoveryExhausted, PMAWakeBudgetExhausted) as exc:
            if self._selection is None:
                raise PMAPhaseError('unified', exc) from exc
            # Saves are already committed. Only a completed wake can deliver its queue.
            self._recorded_reminders.clear()
            response = None
            termination = ('wake_budget_exhausted' if isinstance(exc, PMAWakeBudgetExhausted)
                           else 'wake_tool_recovery_exhausted')
            self._unified_rounds[-1]['stop_reason'] = str(exc)
        except Exception as exc:
            if self._drafts:
                self._recorded_reminders.clear()
            raise PMAPhaseError('unified', exc) from exc
        finally:
            if tail:
                self._retain_material(first, material)
        final = '\n\n'.join(self._pending.values())
        return UnifiedMemoryAgentResult(
            operations=list(self._phase1_operations),
            should_inject=bool(final), context_for_action=final or None,
            raw_response_phase1=getattr(response, 'content', None) or '',
            user_prompt_phase1=prompt, loop_mode='reminder_tool',
            loop_rounds=copy.deepcopy(self._unified_rounds), termination=termination)

    async def _call_llm_phase1(self, user_prompt):
        prior = self._p1_prior(user_prompt, new_wake=True)
        self._new_trajectory = None
        error_rounds = empty_rounds = failed_writes = 0
        thought_ready = False
        while True:
            if (self._think_buffer and self._max_wake_rounds is not None
                    and len(self._unified_rounds) >= self._max_wake_rounds):
                raise PMAWakeBudgetExhausted(
                    f'think-buffer wake exceeded {self._max_wake_rounds} model calls')
            allowed = None
            if self._think_buffer and not thought_ready:
                allowed = {'memory_read', 'think'}
                if self._drafts and self._pending:
                    allowed.add(self.reminder_name)
            system = self._note_system if self._think_buffer else REMINDER_TOOL_SYSTEM
            if self._p1_public_text_missing:
                system += '\n\n' + PUBLIC_FORECAST_REMINDER
            tools = self.get_tools_schema(edits_only=allowed is not None)
            if allowed is not None:
                tools = [tool for tool in tools if tool['function']['name'] in allowed]
            response = await self.llm.call(prompt=user_prompt, system=system,
                tools=tools, message_history=prior)
            operations, _ = self._record_p1_response(response, allowed_tools=allowed,
                exclusive_tools={'think', self.reminder_name, 'memory_add'} if self._think_buffer else None)
            self._phase1_operations.extend(operations)
            if operations:
                # Only new reminders and bank writes consume a fresh standalone think.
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
                'reminders_recorded': len(self._pending),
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
            # The mandatory think between write attempts is not a successful retry.
            if self._think_buffer and any(op.action in ('memory_add', 'add', self.reminder_name)
                                          for op in operations):
                failed_writes = failed_writes + 1 if failed else 0
                if failed_writes >= MAX_CONSECUTIVE_TOOL_ERROR_ROUNDS:
                    raise PMAToolRecoveryExhausted(f'{failed_writes} failed write attempts without progress')
            if empty_rounds >= MAX_CONSECUTIVE_DECISION_ERROR_ROUNDS:
                raise PMADecisionRecoveryExhausted(f'{empty_rounds} invalid no-tool responses')
            user_prompt = (
                'Review the tool receipts and correct failed calls if needed. Do not repeat successful calls.'
                if failed else
                (None if self._receipt_only_continuation else
                 THINK_WAKE_CONTINUATION if self._think_buffer else 'Continue.') if operations else
                'No valid completion was received. Continue if needed, or finish with ordinary text without tool calls.')
            prior = self._p1_prior(user_prompt, new_wake=False)
