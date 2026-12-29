"""Resolve a manager's selections against this wake's public work and last bank read."""
from __future__ import annotations

import re
from textwrap import indent

from observer_view import show_sources
from pma_model_profile import MATERIAL_LIMITS
from source_protocol_v2 import line_spans

# GenericAgent's file range syntax, scoped to visible sources, never host paths.
_REF = re.compile(r'\{\{file:([^{}:\s]+):([0-9]+):([0-9]+)\}\}')


def _block(label, text):
    label = ' '.join(label.splitlines())
    return f'### {label}\n' + indent(text, '> ', lambda _: True)


class MaterialSelection:
    def __init__(self, mode):
        self.limits = MATERIAL_LIMITS[mode]
        self.sources = {}

    def policy(self, name):
        limit = self.limits[name]
        if limit == 0:
            return 'Use only references and whitespace.'
        if limit is None:
            return 'You may interleave your own notes with the references.'
        return f'You may add up to {limit} non-whitespace characters in total per reminder.'

    def tools(self, tools):
        for tool in tools:
            fn = tool['function']
            name = fn['name']
            if name == 'memory_read':
                fn['description'] = 'Read knowledge.md with line numbers. Use bank_id "knowledge".'
            if name not in self.limits:
                continue
            fn['description'] = ('Append material from task or recent work to knowledge.md.'
                                 if name == 'memory_add' else
                                 'Queue material from task, recent work or the latest knowledge.md read.')
            fn['parameters']['properties']['content']['description'] = (
                'One or more {{file:source:first:last}} references in reading order. ' + self.policy(name))
        return tools

    def _show(self, handle, label, text):
        spans = line_spans(text)
        self.sources[handle] = (label, text, spans)
        lines = '\n'.join(f'{n}: {row[2]}' for n, row in enumerate(spans, 1))
        return f'[{handle}] {label} (total_lines={len(spans)})\n{lines}'

    def begin(self, task, trajectory):
        self.sources.clear()
        assignment = self._show('task', 'Original assignment', task)
        if trajectory is None:
            return assignment
        return show_sources(trajectory, self._show) if trajectory else ''

    def read(self, document):
        return self._show('knowledge.md', 'Earlier notes', document)

    def _excerpt(self, name, match):
        handle, first, last = match.groups()
        if handle == 'knowledge.md' and name != 'send_reminder':
            raise ValueError('Save only the assignment or recent work. Use knowledge.md in reminders.')
        if handle not in self.sources:
            raise ValueError('Use a displayed source. Read knowledge.md in this wake before citing it.')
        label, text, spans = self.sources[handle]
        start, end = int(first), int(last)
        if not 1 <= start <= end <= len(spans):
            raise ValueError(f'Choose an inclusive range in {handle} from 1 to {len(spans)}.')
        excerpt = text[spans[start - 1][0]:spans[end - 1][1]]
        if not excerpt.strip():
            raise ValueError('Select a nonblank passage.')
        if handle != 'knowledge.md':
            return _block(f'{handle} {label}, lines {start}-{end}', excerpt)

        # Only the renderer writes headings. Restore attribution on a partial quote.
        if not any(row.startswith('> ') and row[2:].strip() for _, _, row in spans[start - 1:end]):
            raise ValueError('Include the body of a saved passage, not only its heading.')
        if excerpt.startswith('> '):
            for i in range(start - 2, -1, -1):
                if spans[i][2].startswith('### '):
                    excerpt = spans[i][2] + '\n' + excerpt
                    break
            else:
                raise ValueError('Missing source heading in knowledge.md.')
        return f'[knowledge.md, lines {start}-{end}]\n{excerpt}'

    def render(self, name, content):
        refs = list(_REF.finditer(content))
        notes = _REF.sub('', content)
        if not refs or '{{file:' in notes:
            raise ValueError('Use {{file:source:first:last}}, for example {{file:task:1:1}}.')
        limit = self.limits[name]
        if limit is not None and len(''.join(notes.split())) > limit:
            raise ValueError(f'{name} allows {limit} non-whitespace characters outside references. '
                             'Shorten or omit the notes and retry after think.')
        parts, pos = [], 0
        for ref in refs:
            if note := content[pos:ref.start()].strip():
                parts.append(_block('Manager note', note))
            parts.append(self._excerpt(name, ref))
            pos = ref.end()
        if note := content[pos:].strip():
            parts.append(_block('Manager note', note))
        return '\n\n'.join(parts)
