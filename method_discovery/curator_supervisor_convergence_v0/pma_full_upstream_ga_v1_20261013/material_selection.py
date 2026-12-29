"""Resolve a manager's selections against this wake's public work and last bank read."""
from __future__ import annotations

from pydantic import Field, ValidationError

from observer_view import show_sources
from source_protocol_v2 import SourceLines, StrictArgs, line_spans, tool_schema


class Passage(SourceLines):
    source_handle: str = Field(min_length=1, description="Use task or a source_handle in the latest work.")


class Save(StrictArgs):
    title: str = Field(max_length=80, description="Short topic for looking up these passages.")
    selections: list[Passage] = Field(min_length=1)


class Remind(StrictArgs):
    focus: str = Field(max_length=160, description="One open question about the selected material.")
    selections: list[Passage | str] = Field(
        min_length=1, description="Line ranges or IDs of whole entries from this wake's memory_read, in reading order.")


_WRITES = {
    'memory_add': (Save, 'Save selected passages from the assignment or latest work under a topic.'),
    'send_reminder': (Remind, 'Record a question and selected passages for delivery after this wake.'),
}


class MaterialSelection:
    def __init__(self):
        self.sources = {}
        self.notes = {}

    @staticmethod
    def tools(tools):
        for i, tool in enumerate(tools):
            name = tool['function']['name']
            if name in _WRITES:
                model, description = _WRITES[name]
                tools[i] = tool_schema(name, description, model=model)
                # LiteLLM drops the schema's top-level annotation on the Messages wire.
                tools[i]['function']['parameters'].pop('title', None)
        return tools

    def _show(self, handle, label, text):
        spans = line_spans(text)
        self.sources[handle] = (label, text, spans)
        lines = '\n'.join(f'{n}: {row[2]}' for n, row in enumerate(spans, 1))
        return f'[{handle}] {label} (total_lines={len(spans)})\n{lines}'

    def begin(self, task, trajectory):
        self.sources.clear()
        self.notes.clear()
        assignment = self._show('task', 'Original assignment', task)
        if trajectory is None:
            return assignment
        return show_sources(trajectory, self._show) if trajectory else ''

    def _excerpt(self, ref):
        if isinstance(ref, str):
            if ref not in self.notes:
                raise ValueError('Use an exact memory ID from memory_read in this wake, without brackets.')
            return f'[Earlier memory {ref}]\n{self.notes[ref]}'
        handle = ref.source_handle
        if handle not in self.sources:
            raise ValueError('Select from the assignment or latest work. Only send_reminder accepts saved IDs.')
        label, text, spans = self.sources[handle]
        start, end = ref.start_line, ref.end_line
        if not 1 <= start <= end <= len(spans):
            raise ValueError(f'Choose an inclusive range in {handle} from 1 to {len(spans)}.')
        excerpt = text[spans[start - 1][0]:spans[end - 1][1]]
        if not excerpt.strip():
            raise ValueError('Select a nonblank passage.')
        return f'[{handle} {label}, lines {start}-{end}]\n{excerpt}'

    def render(self, name, args):
        model, _ = _WRITES[name]
        try:
            note = model.model_validate(args)
        except ValidationError as exc:
            error = exc.errors(include_input=False)[0]
            field = '.'.join(map(str, error['loc']))
            raise ValueError(f'{name} requires selections. {field}: {error["msg"]}') from None
        if isinstance(note, Save):
            heading, text = 'Manager topic', note.title
        else:
            heading, text = 'Manager question', note.focus
        text = text.strip()
        if not text or len(text.splitlines()) != 1:
            raise ValueError('Use one nonblank line for the topic or question.')
        parts = [self._excerpt(ref) for ref in note.selections]
        return f'{heading}: {text}\n\n' + '\n\n'.join(parts)
