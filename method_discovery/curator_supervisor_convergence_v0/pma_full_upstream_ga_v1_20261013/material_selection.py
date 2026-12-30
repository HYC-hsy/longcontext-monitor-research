"""Resolve references against visible public work, opened earlier rounds and the bank."""
from __future__ import annotations

import re
from dataclasses import replace
from io import StringIO
from itertools import chain, islice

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
    def __init__(self, mode, *, history_lookup=False):
        self.limits = MATERIAL_LIMITS[mode]
        self.history_lookup = history_lookup
        self.reset()

    def reset(self):
        self.sources = {}
        self.history = {}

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
                if self.history_lookup:
                    fn['description'] += (
                        ' Optionally find literal text in the bank and earlier public work. '
                        'Open a matching round with its bank_id (e.g. "r25") before quoting it.')
                    fn['parameters']['properties'] = {
                        'bank_id': {'type': 'string', 'description': 'knowledge or a past round, e.g. r25'},
                        'find': {'type': 'string', 'description': 'Literal text to find with knowledge'},
                        'page': {'type': 'integer', 'minimum': 1, 'description': 'Search page, starting at 1'},
                    }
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
        return self._numbered(handle, label, rows)

    @staticmethod
    def _numbered(handle, label, rows):
        lines = '\n'.join(f'{n}: ' + row.rstrip('\r\n') for n, row in enumerate(rows, 1))
        return f'[{handle}] {label} (total_lines={len(rows)})\n{lines}'

    def begin(self, task, trajectory):
        if self.history_lookup:
            self.history.update((k, v) for k, v in self.sources.items() if k.startswith('r'))
        self.sources.clear()
        assignment = self._show('task', 'Original assignment', task)
        if trajectory is None:
            return assignment
        return show_sources(trajectory, self._show) if trajectory else ''

    def read(self, document):
        return self._show('knowledge.md', 'Earlier notes', document)

    def lookup(self, args, memory):
        """Search only numbered public work from previous wakes of this manager."""
        bank = args.get('bank_id')
        if isinstance(bank, str) and re.fullmatch(r'r[0-9]+', bank) and len(args) == 1:
            passages = {k: v for k, v in self.history.items() if k.startswith(bank + 's')}
            if not passages:
                raise ValueError('Unknown earlier round. Search knowledge with find first.')
            self.sources.update(passages)
            return '\n'.join(self._numbered(k, *v) for k, v in passages.items())
        word, page = args.get('find'), args.get('page', 1)
        if (bank != 'knowledge' or set(args) - {'bank_id', 'find', 'page'}
                or not isinstance(word, str) or not word.strip() or type(page) is not int or page < 1):
            raise ValueError('Use knowledge with optional find and page, or an earlier round alone.')
        self.read(memory.read())
        rows = chain([('knowledge.md', self.sources['knowledge.md'])], self.history.items())
        hits = (f'[{k}:{i}] {label} | {line[max(0, pos-120):pos+380].rstrip()}'
                for k, (label, lines) in rows for i, line in enumerate(lines, 1)
                if (pos := line.find(word)) >= 0)
        start = (page - 1) * 20
        result = list(islice(hits, start, start + 21))
        if len(result) > 20:
            result[-1] = f'More matches on page {page + 1}.'
        return '\n'.join(result) or 'No literal matches on this page.'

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
