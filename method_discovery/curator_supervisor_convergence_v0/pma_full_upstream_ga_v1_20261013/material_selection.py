"""Resolve a manager's selections against this wake's public work and last bank read."""
from __future__ import annotations

import re
from dataclasses import replace
from io import StringIO

from observer_view import show_sources
from pma_model_profile import MATERIAL_LIMITS

# GenericAgent's file range syntax, scoped to visible sources, never host paths.
_REF = re.compile(r'\{\{file:([^{}:\s]+):([0-9]+):([0-9]+)\}\}')
MAX_MATERIAL_CHARS = 30_000  # Combined expanded saves and reminders per wake.


def _file_lines(text):
    # Match Task's file_read while preserving the original line endings in excerpts.
    return StringIO(text, newline='')


def _block(label, text):
    label = ' '.join(label.splitlines())
    return f'### {label}\n' + ''.join('> ' + row for row in _file_lines(text))


def legacy_notes(entries):
    """Import free-text history as manager notes, never as attributed source excerpts."""
    for entry in entries:
        yield replace(entry, content=_block('Manager note', entry.content))


class MaterialSelection:
    def __init__(self, mode, reminder_name='send_reminder'):
        limits = MATERIAL_LIMITS[mode]
        self.limits = {'memory_add': limits['memory_add'], reminder_name: limits['send_reminder']}
        self.sources = {}

    def policy(self, name):
        limit = self.limits[name]
        if limit == 0:
            return 'Use only references and whitespace.'
        if limit is None:
            return 'You may interleave your own notes with the references.'
        return f'You may add up to {limit} non-whitespace characters in total per reminder.'

    def tools(self, tools, *, edits_only=False):
        for tool in tools:
            fn = tool['function']
            name = fn['name']
            if name == 'memory_read':
                fn['description'] = 'Read knowledge.md with line numbers. Use bank_id "knowledge".'
            if name not in self.limits:
                continue
            params = fn['parameters']
            content = params['properties']['content']
            content['description'] = (
                'One or more {{file:source:first:last}} references in reading order. ' + self.policy(name))
            if name == 'memory_add':
                fn['description'] = 'Append material from task or recent work to knowledge.md.'
            elif name == 'send_reminder':
                fn['description'] = 'Queue material from task, recent work or the latest knowledge.md read.'
            else:
                fn['description'] = (
                    'Draft a reminder for this wake. Revise the same draft when your understanding changes. '
                    'Start a separate draft for a different disconnect. Only the drafts left when the wake '
                    'ends normally reach the task agent.')
                number = {'type': 'integer', 'minimum': 1, 'description': 'Pending draft number in this wake.'}
                params['properties']['id'] = number
                content['description'] += ' Supply the complete replacement, or an empty string with an id to withdraw.'
                if edits_only:
                    fn['description'] = 'Revise or withdraw a pending draft. A new draft requires think first.'
                    params['required'].append('id')
                else:
                    number['description'] += ' Omit to start a new draft.'
        return tools

    def _show(self, handle, label, text, *, origin=None):
        rows = list(_file_lines(text))
        # A saved attribution must outlive the temporary address used to select it.
        self.sources[handle] = (origin or f'{handle} {label}', rows)
        lines = '\n'.join(f'{n}: ' + row.rstrip('\r\n') for n, row in enumerate(rows, 1))
        return f'[{handle}] {label} (total_lines={len(rows)})\n{lines}'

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
        if name == 'memory_add' and (handle == 'knowledge.md' or handle not in self.sources):
            raise ValueError(f'Cannot save from {handle[:64]!r}. Omit that reference or choose '
                             'from [task] or the numbered work shown in this wake.')
        if handle not in self.sources:
            raise ValueError(f'{handle[:64]!r} is not available in this wake. Choose a current source '
                             'or use knowledge.md line numbers from a memory_read in this wake.')
        origin, rows = self.sources[handle]
        start, end = int(first), int(last)
        if not rows:
            raise ValueError(f'{handle} is empty. Choose another source.')
        if not 1 <= start <= end <= len(rows):
            if handle == 'knowledge.md':
                raise ValueError(f'Choose an inclusive range from 1 to {len(rows)} in the last '
                                 'knowledge.md read. To use newer entries, call memory_read again.')
            raise ValueError(f'Choose an inclusive range in {handle} from 1 to {len(rows)}.')
        selected = rows[start - 1:end]
        excerpt = ''.join(selected[:-1]) + selected[-1].rstrip('\r\n')
        if not excerpt.strip():
            raise ValueError('Select a nonblank passage.')
        if handle != 'knowledge.md':
            return _block(f'{origin}, lines {start}-{end}', excerpt)

        # Only the renderer writes headings. Restore attribution on a partial quote.
        if not any(row.startswith('> ') and row[2:].strip() for row in selected):
            raise ValueError('Include the body of a saved passage, not only its heading.')
        if excerpt.startswith('> '):
            for i in range(start - 2, -1, -1):
                if rows[i].startswith('### '):
                    excerpt = rows[i] + excerpt
                    break
            else:
                raise ValueError('Missing source heading in knowledge.md.')
        return f'[knowledge.md, lines {start}-{end}]\n{excerpt}'

    def _parts(self, name, content, refs):
        pos = 0
        for ref in refs:
            if note := content[pos:ref.start()].strip():
                yield _block('Manager note', note)
            yield self._excerpt(name, ref)
            pos = ref.end()
        if note := content[pos:].strip():
            yield _block('Manager note', note)

    def render(self, name, content, *, used_chars=0):
        refs = list(_REF.finditer(content))
        notes = _REF.sub('', content)
        if not refs or '{{file:' in notes:
            raise ValueError('Use {{file:source:first:last}}, for example {{file:task:1:1}}.')
        limit = self.limits[name]
        if limit is not None and len(''.join(notes.split())) > limit:
            raise ValueError(f'{name} allows {limit} non-whitespace characters outside references. '
                             'Shorten or omit the notes.')
        parts = []
        remaining = MAX_MATERIAL_CHARS - used_chars
        for part in self._parts(name, content, refs):
            remaining -= len(part) + (2 if parts else 0)
            if remaining < 0:
                available = max(0, MAX_MATERIAL_CHARS - used_chars)
                raise ValueError(f'{available} expanded characters remain this wake. Select fewer lines.')
            parts.append(part)
        return '\n\n'.join(parts)
