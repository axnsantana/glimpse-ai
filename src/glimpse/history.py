"""Saved conversations, in a folder or a bucket (#61).

One JSON file per conversation, so copying the folder is a full migration, and nothing needs a lock or a database.
Its first line holds the title and the dates, so that a list reads only the start of each file.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger('glimpse')

MAX_LISTED = 50
"""Conversations a list shows, the most recent first."""
MAX_SAVED_TURNS = 200
MAX_TITLE_CHARS = 120
HEAD_BYTES = 4096
"""Enough for the first line of a file."""
STORE_TIMEOUT = 15.0
"""Seconds to wait for the store before the panel says that it failed."""
SWEEP_EVERY = 24 * 3600.0
_ID = re.compile(r'[0-9a-f]{32}')


@dataclass(frozen=True)
class SavedConversation:
    """One line of the list of past conversations."""

    id: str
    title: str
    """The first question, after redact=."""
    created: float
    updated: float


class HistoryStore(Protocol):
    """Where conversations are kept. Write one for your own database, with plain or async methods.

    A conversation is a dict of JSON values with id, title, page, created, updated, revision and state. Keep it as it
    is. user is what attach(user=...) returned, and page is the path of the page the conversation is about. Every method
    must stay within that user's conversations on that page. Plain methods run in a thread. Raise any exception when
    something fails.
    """

    def list(self, user: str, page: str) -> list[SavedConversation]:
        """The user's conversations on this page, the most recent first. Up to 50 are shown."""

    def load(self, user: str, page: str, id: str) -> dict[str, Any] | None:
        """One conversation, or None if this user has none with this id on this page."""

    def save(self, user: str, conversation: dict[str, Any]) -> None:
        """Add it to the page in conversation['page'], or replace the one with the same id."""

    def delete(self, user: str, page: str, id: str) -> None:
        """Remove it. Not an error if it is gone."""

    # Optional, and needed for keep_days=: delete_older(self, before: float) removes the conversations of every user
    # last updated before that time.


class FileHistory:
    """Conversations as files in a folder, or in a bucket such as gs://my-bucket/glimpse.

    attach(history='...') makes one. Make it yourself to pass options, or to delete a user's conversations.

    :param location: a local folder, or a URL that fsspec knows. gs:// needs pip install "glimpse-ai[gcs]"
    :param options: passed to fsspec for a URL, such as project= or token= for gs://. Without any, gs:// uses
        Google's default credentials
    """

    def __init__(self, location: str | os.PathLike[str], **options: Any) -> None:
        text = os.fspath(location)
        if not text.strip():
            raise ValueError('history needs a folder or a bucket path.')
        self._files = _Remote(text, options) if '://' in text else _Folder(Path(text).expanduser().resolve())

    @staticmethod
    def _folder(user: str, page: str) -> str:
        # The hashes keep an id such as "../ana" inside its own folder, and keep names out of bucket listings.
        return f'{_hash(user)}/{_hash(page)}'

    def _path(self, user: str, page: str, id: str) -> str:
        if not _ID.fullmatch(id):
            raise ValueError('Not a conversation id.')
        return f'{self._folder(user, page)}/{id}.json'

    def list(self, user: str, page: str) -> list[SavedConversation]:
        found = [(path, changed) for path, changed in self._files.found(self._folder(user, page)) if _is_conversation(path)]
        newest = [path for path, _ in sorted(found, key=lambda item: item[1], reverse=True)[:MAX_LISTED]]
        conversations = []
        for path, head in zip(newest, self._files.heads(newest), strict=True):
            try:
                info = self._info(path, head)
            except (ValueError, KeyError, TypeError):
                log.warning('Glimpse: skipped a saved conversation that cannot be read: %s', path)
                continue
            if info is not None:
                conversations.append(info)
        return sorted(conversations, key=lambda conversation: conversation.updated, reverse=True)

    def _info(self, path: str, head: bytes) -> SavedConversation | None:
        line, newline, _ = head.partition(b'\n')
        try:
            info = json.loads(line.rstrip().removesuffix(b',') + b'}')['info'] if newline else None
        except (ValueError, KeyError):
            info = None
        if info is None:  # Another tool wrote the file with other line breaks.
            data = self._files.read(path)
            if data is None:
                return None
            info = json.loads(data)['info']
        return SavedConversation(id=path.rsplit('/', 1)[-1].removesuffix('.json'), title=str(info['title']),
                                 created=float(info['created']), updated=float(info['updated']))

    def load(self, user: str, page: str, id: str) -> dict[str, Any] | None:
        data = self._files.read(self._path(user, page, id))
        if data is None:
            return None
        saved = json.loads(data)
        return {**saved['info'], 'id': id, 'state': saved['state']}

    def save(self, user: str, conversation: dict[str, Any]) -> None:
        info = {key: value for key, value in conversation.items() if key != 'state'}
        text = (f'{{"info": {json.dumps(info, ensure_ascii=False)},\n'
                f'"state": {json.dumps(conversation["state"], ensure_ascii=False)}}}\n')
        self._files.write(self._path(user, conversation['page'], conversation['id']), text.encode('utf-8', 'replace'))

    def delete(self, user: str, page: str, id: str) -> None:
        self._files.remove(self._path(user, page, id))

    def delete_all(self, user: str) -> int:
        """Delete every conversation of one user, on every page, for example when they ask to be forgotten. Returns how many.

        user is what attach(user=...) returns for them. A tab they still have open stops saving its conversation.
        """
        paths = [path for path, _ in self._files.found(_hash(str(user))) if _is_conversation(path)]
        for path in paths:
            self._files.remove(path)
        return len(paths)

    def delete_older(self, before: float) -> int:
        """Delete what was last written before this time, for every user. Returns how many."""
        paths = [path for path, changed in self._files.found() if _is_conversation(path) and changed < before]
        for path in paths:
            self._files.remove(path)
        return len(paths)


def _hash(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def _is_conversation(path: str) -> bool:
    """Only files Glimpse wrote, so that a cleanup never removes anything else kept at the same place."""
    folder, _, name = path.rpartition('/')
    return bool(re.fullmatch(r'[0-9a-f]{64}/[0-9a-f]{64}', folder) and _ID.fullmatch(name.removesuffix('.json'))
                and name.endswith('.json'))


def _levels(folder: str) -> int:
    """How many folders lie between this one and the conversations: files are at <user>/<page>/<conversation>.json."""
    return 2 - len(folder.split('/')) if folder else 2


class _Folder:
    """Files under a local folder. Paths are relative to it, with forward slashes."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def found(self, folder: str = '') -> list[tuple[str, float]]:
        files = []
        for path in self.root.glob('/'.join([*([folder] if folder else []), *['*'] * _levels(folder), '*.json'])):
            try:
                files.append((path.relative_to(self.root).as_posix(), path.stat().st_mtime))
            except FileNotFoundError:
                continue
        return files

    def heads(self, paths: list[str]) -> list[bytes]:
        heads = []
        for path in paths:
            try:
                with (self.root / path).open('rb') as file:
                    heads.append(file.read(HEAD_BYTES))
            except FileNotFoundError:
                heads.append(b'')
        return heads

    def read(self, path: str) -> bytes | None:
        try:
            return (self.root / path).read_bytes()
        except FileNotFoundError:
            return None

    def write(self, path: str, data: bytes) -> None:
        target = self.root / path
        # Only the server's own account may read them, where the system has such permissions.
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        draft = target.with_suffix(f'.{secrets.token_hex(4)}.tmp')
        try:
            with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as file:
                file.write(data)
            os.replace(draft, target)  # Never half a file, even if the server stops here.
        finally:
            draft.unlink(missing_ok=True)

    def remove(self, path: str) -> None:
        (self.root / path).unlink(missing_ok=True)


class _Remote:
    """Files at a URL, through fsspec. Paths are relative to it."""

    def __init__(self, url: str, options: dict[str, Any]) -> None:
        try:
            from fsspec.core import url_to_fs

            self.fs, root = url_to_fs(url, **options)
        except ImportError as error:
            scheme = url.split('://', 1)[0]
            extra = 'pip install "glimpse-ai[gcs]"' if scheme in ('gs', 'gcs') else f'the fsspec package for {scheme}://'
            raise ImportError(f'history={url!r} needs {extra}.') from error
        self.root = root.rstrip('/')

    def _full(self, path: str) -> str:
        return f'{self.root}/{path}' if path else self.root

    def found(self, folder: str = '') -> list[tuple[str, float]]:
        # A cached listing would miss what another server wrote.
        self.fs.invalidate_cache()
        try:
            if _levels(folder):
                entries = self.fs.find(self._full(folder), maxdepth=_levels(folder) + 1, detail=True)
            else:
                entries = {entry['name']: entry for entry in self.fs.ls(self._full(folder), detail=True)}
        except FileNotFoundError:
            return []
        prefix = f'{self.root.lstrip("/")}/'
        return [(name.lstrip('/').removeprefix(prefix), _changed(entry)) for name, entry in entries.items()]

    def heads(self, paths: list[str]) -> list[bytes]:
        if not paths:
            return []
        heads = self.fs.cat_ranges([self._full(path) for path in paths], 0, HEAD_BYTES, on_error='return')
        for head in heads:
            if isinstance(head, Exception) and not isinstance(head, FileNotFoundError):
                raise head
        return [b'' if isinstance(head, Exception) else head for head in heads]

    def read(self, path: str) -> bytes | None:
        try:
            return self.fs.cat_file(self._full(path))
        except FileNotFoundError:
            return None

    def write(self, path: str, data: bytes) -> None:
        full = self._full(path)
        try:
            self.fs.pipe_file(full, data)
        except FileNotFoundError:
            # A bucket has no folders, and asking for one needs more permissions than writing a file.
            self.fs.makedirs(full.rsplit('/', 1)[0], exist_ok=True)
            self.fs.pipe_file(full, data)

    def remove(self, path: str) -> None:
        try:
            self.fs.rm_file(self._full(path))
        except FileNotFoundError:
            pass


def _changed(entry: dict[str, Any]) -> float:
    """When a file was written. Every fsspec backend names it differently."""
    value = next((entry[key] for key in ('mtime', 'updated', 'LastModified', 'last_modified', 'created') if entry.get(key)),
                 None)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return value.timestamp()
    return float(value) if value is not None else time.time()


class SavedHistory:
    """One attach() call's store, shared by its panels. Slow or failing calls never hold up an answer."""

    def __init__(self, store: Any, keep_days: float | None = None) -> None:
        self.store = store
        self.keep_days = keep_days
        self._swept = 0.0
        self._threads = ThreadPoolExecutor(max_workers=8, thread_name_prefix='glimpse-history')

    async def call(self, method: str, *arguments: Any, limit: float | None = STORE_TIMEOUT) -> Any:
        function = getattr(self.store, method)
        if inspect.iscoroutinefunction(function):
            return await asyncio.wait_for(function(*arguments), limit)
        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(loop.run_in_executor(self._threads, function, *arguments), limit)

    @property
    def cutoff(self) -> float:
        """Conversations last updated before this have expired."""
        return time.time() - self.keep_days * 86400 if self.keep_days is not None else 0.0

    async def sweep(self) -> None:
        """Delete what has expired, for every user, at most once a day."""
        if self.keep_days is None or (self._swept and time.monotonic() - self._swept < SWEEP_EVERY):
            return
        self._swept = time.monotonic()
        try:
            await self.call('delete_older', self.cutoff, limit=None)
        except Exception:
            log.exception('Glimpse could not delete the expired conversations')


@dataclass
class _Open:
    """The conversation a panel shows, and what is known about its saved copy."""

    page: str
    """The page it started on, where it stays even if the user moves on without a page load."""
    id: str = field(default_factory=lambda: secrets.token_hex(16))
    created: float = field(default_factory=time.time)
    exists: bool = False
    deleted: bool = False
    revisions: list[str] = field(default_factory=list)
    """The versions this panel wrote or opened. Any other one was written by another tab."""
    pending: dict[str, Any] | None = None
    writing: asyncio.Task | None = None


class ConversationKeeper:
    """Saves one user's conversations for one panel, and lists, opens and deletes those of the page it is on."""

    def __init__(self, saved: SavedHistory, user: str, page: Callable[[], str],
                 on_status: Callable[[str], None]) -> None:
        self.saved = saved
        self.user = user
        self.page = page
        """The page the panel is on now. It can change without a page load, with ui.sub_pages."""
        self.on_status = on_status
        """Called with "saved", "failed" or "deleted" after each attempt to save the conversation on screen."""
        self.current = _Open(page())

    def new(self) -> None:
        """The next answer starts another conversation. The one before it stays saved."""
        self.current = _Open(self.page())

    def save(self, state: dict[str, Any]) -> None:
        """Save the conversation in the background. While one save runs, only the latest state waits."""
        question = next((turn['question'] for turn in state['turns'] if not turn['agent'] and turn['blocks']), '')
        if not question:
            return
        conversation = self.current
        if not (conversation.exists or conversation.writing or conversation.deleted):
            conversation.page = self.page()  # Its first answer. The user may have moved on since the panel was made.
        conversation.pending = {'title': _title(question), 'state': state}
        if conversation.writing is None or conversation.writing.done():
            conversation.writing = asyncio.create_task(self._write(conversation), name='glimpse save conversation')

    async def _write(self, conversation: _Open) -> None:
        while conversation.pending is not None:
            data, conversation.pending = conversation.pending, None
            try:
                status = await self._write_one(conversation, data)
            except Exception:
                log.exception('Glimpse could not save a conversation')
                status = 'failed'
            if conversation is self.current:
                self.on_status(status)

    async def _write_one(self, conversation: _Open, data: dict[str, Any]) -> str:
        if conversation.exists and not conversation.deleted:
            stored = await self.saved.call('load', self.user, conversation.page, conversation.id)
            if stored is None:
                conversation.deleted = True
            elif stored.get('revision') not in conversation.revisions:
                # Another tab continued it. This one goes on as a copy, so that neither loses an answer.
                conversation.id, conversation.created, conversation.revisions = secrets.token_hex(16), time.time(), []
        if conversation.deleted:
            return 'deleted'
        revision = secrets.token_hex(8)
        # Noted before writing: a save that timed out may still arrive.
        conversation.revisions.append(revision)
        await self.saved.call('save', self.user, {
            'id': conversation.id, 'title': data['title'], 'page': conversation.page, 'created': conversation.created,
            'updated': time.time(), 'revision': revision, 'state': data['state']})
        conversation.exists = True
        return 'saved'

    async def list(self) -> list[SavedConversation]:
        found = await self.saved.call('list', self.user, self.page())
        return [conversation for conversation in found if conversation.updated >= self.saved.cutoff][:MAX_LISTED]

    async def load(self, id: Any) -> dict[str, Any] | None:
        """Read one of this user's conversations on this page. Call opened() once it is on screen."""
        if not isinstance(id, str) or not _ID.fullmatch(id):
            return None
        return await self.saved.call('load', self.user, self.page(), id)

    def opened(self, conversation: dict[str, Any]) -> None:
        self.current = _Open(page=str(conversation['page']), id=conversation['id'],
                             created=float(conversation['created']), exists=True,
                             revisions=[str(conversation['revision'])])

    async def delete(self, id: Any) -> bool:
        """Delete one conversation. Returns whether it was the one on screen."""
        if not isinstance(id, str) or not _ID.fullmatch(id):
            return False
        conversation = self.current if self.current.id == id else None
        if conversation is not None:
            conversation.deleted = True
            if conversation.writing is not None:
                await asyncio.wait({conversation.writing})
        await self.saved.call('delete', self.user, conversation.page if conversation else self.page(), id)
        return conversation is not None

    def mark(self) -> dict[str, Any]:
        """What keep_history= needs to go on saving to the same conversation after a reload."""
        current = self.current
        return {'id': current.id, 'page': current.page, 'created': current.created, 'exists': current.exists,
                'deleted': current.deleted, 'revisions': list(current.revisions)}

    def resume(self, mark: Any) -> None:
        if isinstance(mark, dict) and _ID.fullmatch(str(mark.get('id'))):
            self.current = _Open(page=mark['page'], id=mark['id'], created=float(mark['created']), exists=bool(mark['exists']),
                                 deleted=bool(mark['deleted']), revisions=list(mark['revisions']))


def _title(question: str) -> str:
    text = ' '.join(question.split())
    return text if len(text) <= MAX_TITLE_CHARS else f'{text[:MAX_TITLE_CHARS - 1].rstrip()}…'
