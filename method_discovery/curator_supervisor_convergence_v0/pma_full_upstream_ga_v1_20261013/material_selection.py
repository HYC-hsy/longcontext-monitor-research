"""Resolve selections against the public work and bank passages read in this wake."""
from __future__ import annotations

import json
import re
import subprocess
from copy import deepcopy
from dataclasses import replace
from io import StringIO

from observer_view import show_sources
from pma_model_profile import MATERIAL_LIMITS

# GenericAgent's file range syntax, scoped to visible sources, never host paths.
_REF = re.compile(r'\{\{file:([^{}:\s]+):([0-9]+):([0-9]+)\}\}')
MAX_MATERIAL_CHARS = 30_000  # Combined expanded saves and reminders per wake.

_READ = {
    'description': ('Use keyword alone to search the assignment, recent work and knowledge.md. '
                    'Matches include nearby lines. Or use source with optional start and count. '
                    'Use source="knowledge.md" for the whole bank. Only quote bank lines read this wake.'),
    'parameters': {
        'type': 'object', 'additionalProperties': False,
        'properties': {
            'keyword': {'type': 'string', 'description': 'Case-insensitive text to find across sources.'},
            'source': {'type': 'string', 'description': 'Read knowledge.md, task or a current source like r4s2.'},
            'start': {'type': 'integer', 'minimum': 1, 'description': 'First line of a source, starting at 1.'},
            'count': {'type': 'integer', 'minimum': 1, 'description': 'Number of lines (default 200 for ranges).'},
        },
    },
}


def _search(sources, keyword):
    """Use Pi's ripgrep literal/context search on numbered, in-memory sources only."""
    if (not isinstance(keyword, str) or not keyword.strip() or len(keyword) > 512
            or any(c in keyword for c in '\r\n\0')):
        raise ValueError('Choose a nonblank, single-line keyword of at most 512 characters.')
    context = 3
    lines, addresses = [], []
    for handle, (_, rows) in sources.items():
        for n, row in enumerate(rows, 1):
            lines.append(row.rstrip('\r\n'))
            addresses.append((handle, n))
        # A context window must not spill into the next source.
        lines.extend([''] * context)
        addresses.extend([None] * context)
    result = subprocess.run(
        ['rg', '--no-config', '--json', '--text', '--ignore-case', '--fixed-strings',
         '--context', str(context), '--', keyword, '-'],
        input='\n'.join(lines).encode(), capture_output=True, timeout=10)
    if result.returncode not in (0, 1):
        raise RuntimeError('ripgrep could not search the visible records')
    hits = {}
    for item in map(json.loads, result.stdout.splitlines()):
        if item['type'] in ('match', 'context'):
            address = addresses[item['data']['line_number'] - 1]
            if address:
                handle, n = address
                hits.setdefault(handle, []).append(n)
    return hits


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
    def __init__(self, mode, *, explore_records=False):
        self.limits = MATERIAL_LIMITS[mode]
        self.sources = {}
        self.explore_records = explore_records
        self._seen_bank_lines = set()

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
                if self.explore_records:
                    fn.update(deepcopy(_READ))
                else:
                    fn['description'] = 'Read knowledge.md with line numbers. Use bank_id "knowledge".'
            if name not in self.limits:
                continue
            fn['description'] = ('Append material from task or recent work to knowledge.md.'
                                 if name == 'memory_add' else
                                 'Queue material from task, recent work or the latest knowledge.md read.')
            fn['parameters']['properties']['content']['description'] = (
                'One or more {{file:source:first:last}} references in reading order. ' + self.policy(name))
        return tools

    def _show(self, handle, label, text, *, origin=None):
        rows = list(_file_lines(text))
        # A saved attribution must outlive the temporary address used to select it.
        self.sources[handle] = (origin or f'{handle} {label}', rows)
        lines = '\n'.join(f'{n}: ' + row.rstrip('\r\n') for n, row in enumerate(rows, 1))
        return f'[{handle}] {label} (total_lines={len(rows)})\n{lines}'

    def begin(self, task, trajectory):
        self.sources.clear()
        self._seen_bank_lines.clear()
        assignment = self._show('task', 'Original assignment', task)
        if trajectory is None:
            return assignment
        return show_sources(trajectory, self._show) if trajectory else ''

    def read(self, document):
        result = self._show('knowledge.md', 'Earlier notes', document)
        if self.explore_records:
            self._seen_bank_lines.update(range(1, len(self.sources['knowledge.md'][1]) + 1))
        return result

    def explore(self, document, args):
        if args == {'source': 'knowledge.md'}:
            return self.read(document)
        self.sources['knowledge.md'] = ('knowledge.md Earlier notes', list(_file_lines(document)))
        if set(args) == {'keyword'}:
            selected = _search(self.sources, args['keyword'])
            if not selected:
                return 'No literal match. Try another keyword or read a numbered source.'
        elif 'source' in args and args.keys() <= {'source', 'start', 'count'}:
            handle = args['source']
            if not isinstance(handle, str) or handle not in self.sources:
                raise ValueError('Choose knowledge.md, task or a numbered source from this wake.')
            rows = self.sources[handle][1]
            start, count = args.get('start', 1), args.get('count', 200)
            if any(type(x) is not int or x < 1 for x in (start, count)):
                raise ValueError('Use positive integers for start and count.')
            if not rows:
                return f'[{handle}] (total_lines=0)'
            if start > len(rows):
                raise ValueError(f'{handle} has {len(rows)} lines. Use a valid start and a positive count.')
            selected = {handle: range(start, min(start + count, len(rows) + 1))}
        else:
            raise ValueError('Use keyword alone, or source with optional start and count.')

        result = []
        for handle, numbers in selected.items():
            origin, rows = self.sources[handle]
            result.append(f'[{handle}] {origin.removeprefix(handle + " ")} (total_lines={len(rows)})')
            previous = 0
            for n in numbers:
                if n != previous + 1:
                    if previous:
                        result.append('...')
                    if handle == 'knowledge.md' and rows[n - 1].startswith('> '):
                        result.append(self._heading(rows, n).rstrip())
                result.append(f'{n}: ' + rows[n - 1].rstrip('\r\n'))
                previous = n
            if 'source' in args and previous < len(rows):
                result.append(f'Continue at start={previous + 1}.')
        text = '\n'.join(result)
        if len(text) > MAX_MATERIAL_CHARS:
            raise ValueError('Too much text. Narrow the keyword or read a smaller range.')
        self._seen_bank_lines.update(selected.get('knowledge.md', ()))
        return text

    @staticmethod
    def _heading(rows, start):
        for i in range(start - 2, -1, -1):
            if rows[i].startswith('### '):
                return rows[i]
        raise ValueError('Missing source heading in knowledge.md.')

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
        if handle == 'knowledge.md' and self.explore_records:
            if not self._seen_bank_lines.issuperset(range(start, end + 1)):
                raise ValueError(f'Read source="knowledge.md" with start={start}, count={end - start + 1} before quoting these lines.')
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
            excerpt = self._heading(rows, start) + excerpt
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
