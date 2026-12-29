"""Per-run knowledge files on the existing Task read-only mount."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile

TASK_MEMORY_PATH = '/run/pma-bridge/responses/knowledge/memory.json'


class KnowledgePublicationError(BaseException):
    """Fatal: never turn a successful host write but failed projection into success."""


class _KnowledgeFile:
    def __init__(self, response_dir: Path, filename: str):
        directory = Path(response_dir) / 'knowledge'
        if directory.exists() or directory.is_symlink():
            raise KnowledgePublicationError('task knowledge directory must start fresh')
        directory.mkdir(parents=True)
        directory.chmod(0o755)
        self.path = directory / filename
        self.failed = False
        if self.path.exists() or self.path.is_symlink():
            raise KnowledgePublicationError('task knowledge file must start fresh')

    def _replace(self, encoded: bytes):
        if self.failed:
            raise KnowledgePublicationError('task knowledge publication previously failed')
        pending = None
        try:
            if self.path.is_symlink():
                raise ValueError('task knowledge path is a symlink')
            fd, pending = tempfile.mkstemp(prefix='.memory-', dir=self.path.parent)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            # Host and Task may have different UIDs; the mount is Task-read-only.
            os.chmod(pending, 0o644)
            os.replace(pending, self.path)
        except Exception as exc:
            self.failed = True
            raise KnowledgePublicationError('task knowledge publication failed') from exc
        finally:
            if pending is not None and os.path.exists(pending):
                os.unlink(pending)


class MarkdownBank(_KnowledgeFile):
    """One append-only document. Keep write boundaries for the PMA archive."""

    def __init__(self, response_dir: Path):
        super().__init__(response_dir, 'knowledge.md')
        self.status = ''
        self.procedural = []
        self._writes = []
        self._replace(b'')

    def read(self):
        if self.path.is_symlink():
            raise KnowledgePublicationError('unexpected knowledge symlink')
        try:
            return self.path.read_bytes().decode('utf-8')
        except (OSError, UnicodeError) as exc:
            raise KnowledgePublicationError('cannot read knowledge.md') from exc

    def save_knowledge(self, content):
        previous = self.read()
        start = len(previous)
        self._replace((previous + content + '\n\n').encode('utf-8'))
        ident = str(len(self._writes) + 1)
        self._writes.append((ident, start, start + len(content), datetime.now().isoformat()))
        return ident

    def __len__(self):
        return len(self._writes)

    def update_status(self, text):
        self.status = text

    @property
    def knowledge(self):
        from memory_agent.memory.universal_memory import MemoryEntry
        text = self.read()
        return [MemoryEntry(ident, text[start:end], created_at)
                for ident, start, end, created_at in self._writes]

    def save_to_file(self, path):
        from memory_agent.memory.universal_memory import UniversalMemory
        archive = UniversalMemory()
        archive.knowledge.extend(self.knowledge)
        archive.save_to_file(path)
        Path(path).with_name(self.path.name).write_bytes(self.path.read_bytes())


class TaskKnowledgeFile(_KnowledgeFile):
    """Legacy JSON projection for runs without a document bank."""

    def __init__(self, memory, response_dir: Path, *, run_id: str, task_id: str):
        super().__init__(response_dir, 'memory.json')
        self.memory = memory
        self.run_id, self.task_id = run_id, task_id
        if memory.knowledge:
            raise KnowledgePublicationError('task knowledge must start empty')
        self.publish()
        original_save = memory.save_knowledge

        def save_and_publish(content):
            if self.failed:
                raise KnowledgePublicationError('task knowledge publication previously failed')
            memory_id = original_save(content)
            self.publish()
            return memory_id

        memory.save_knowledge = save_and_publish

    def publish(self):
        if self.failed:
            raise KnowledgePublicationError('task knowledge publication previously failed')
        try:
            payload = {'run_id': self.run_id, 'task_id': self.task_id,
                       'knowledge': [entry.to_dict() for entry in self.memory.knowledge]}
            encoded = (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            if self.path.is_symlink() or not self.path.exists() or self.path.read_bytes() != encoded:
                self._replace(encoded)
        except Exception as exc:
            self.failed = True
            raise KnowledgePublicationError('task knowledge publication failed') from exc
