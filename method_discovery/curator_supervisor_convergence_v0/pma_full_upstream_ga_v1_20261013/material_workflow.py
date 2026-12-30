"""Provisional references for one manager wake, with the same renderer as direct writes."""
from __future__ import annotations

from material_selection import MAX_MATERIAL_CHARS, MaterialSelection, _REF
from source_protocol_v2 import StrictArgs, tool_schema


class Select(StrictArgs):
    content: str


class Finish(StrictArgs):
    save: list[list[int]]
    remind: list[list[int | str]]


class DeferredSelection(MaterialSelection):
    def reset(self):
        super().reset()
        self.picks = {}

    def begin(self, task, trajectory):
        self.first = trajectory is None
        self.picks.clear()
        return super().begin(task, trajectory)

    def tools(self, tools):
        read = [t for t in tools if t['function']['name'] == 'memory_read']
        actions = [
            tool_schema('select', 'Preview one or more {{file:source:first:last}} references, '
                        'e.g. {{file:task:1:2}}. No notes or side effects.', model=Select),
            tool_schema('finish', 'Submit once, e.g. {"save":[[1,2]],"remind":[[3,2,"Same file"]]} '
                        'or both lists empty.', model=Finish),
        ]
        # LiteLLM removes the root model title when converting to Messages.
        for action in actions:
            action['function']['parameters'].pop('title', None)
        return super().tools(read) + actions

    def select(self, args):
        """A rejected batch exposes no handles. Repeated references keep their number."""
        text = Select.model_validate(args).content
        if not text.strip() or _REF.sub('', text).strip():
            raise ValueError('select takes only {{file:source:first:last}} references.')
        picks = self.picks.copy()
        blocks = []
        size = 0
        for ref in _REF.finditer(text):
            body = self._excerpt('send_reminder', ref)
            number = picks.setdefault(ref.group(), len(picks) + 1)
            blocks.append(f'[{number}] {body}')
            size += len(blocks[-1])
            if size > MAX_MATERIAL_CHARS:
                raise ValueError('Select fewer lines per call.')
        self.picks = picks
        return '\n\n'.join(blocks)

    def finish(self, args):
        """Resolve every group before the caller publishes either destination."""
        plan = Finish.model_validate(args)
        if plan.remind and (self.first or 'knowledge.md' not in self.sources):
            raise ValueError('Reminders require recent work and a bank read in this wake.')
        refs = {number: ref for ref, number in self.picks.items()}
        used = 0

        def resolve(name, group):
            nonlocal used
            parts = []
            for piece in group:
                if isinstance(piece, str):
                    if '{{file:' in piece:
                        raise ValueError('Use selected numbers, not file references, in finish.')
                    parts.append(piece)
                elif piece in refs:
                    parts.append(refs[piece])
                else:
                    raise ValueError(f'Unknown selection {piece}. Use select first in this wake.')
            if not any(isinstance(p, int) for p in group):
                raise ValueError('Each group needs a number from select.')
            body = self.render(name, '\n'.join(parts), used_chars=used)
            used += len(body) + 2
            return body

        return ([resolve('memory_add', g) for g in plan.save],
                [resolve('send_reminder', g) for g in plan.remind])
