import asyncio
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from contextlib import closing
from pathlib import Path

from ovid_core.errors import PersistenceError
from ovid_core.journal import ConversationJournal, JournalEntry, RunEndedEntry, StepCommittedEntry
from ovid_core.messages import AgentMessage
from ovid_core.runtime import ConversationId, RunId
from ovid_core.tools import DeferredToolRequests
from pydantic import TypeAdapter, ValidationError

from ovid_native.snapshots.models import RunSnapshot


_MESSAGES = TypeAdapter(tuple[AgentMessage, ...])
_ENTRY = TypeAdapter(JournalEntry)
_REQUESTS = TypeAdapter(DeferredToolRequests | None)


class SqliteStore:
    """Keep each conversation as an append-only list of records in one SQLite file.

    `messages` adds to the history, `history` replaces it, `entry` is a journal entry, and the last `requests` holds
    the calls that wait for an answer. SQLite syncs the file before each write returns.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._path = path
        self.run_ended: Callable[[ConversationId, RunId], Awaitable[None]] | None = None
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                'CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY, conversation TEXT, kind TEXT, value TEXT)'
            )
            connection.execute('CREATE INDEX IF NOT EXISTS by_conversation ON records (conversation, id)')

    async def load(self, conversation_id: ConversationId) -> tuple[AgentMessage, ...]:
        return (await self.load_journal(conversation_id)).messages

    async def append(self, conversation_id: ConversationId, messages: tuple[AgentMessage, ...]) -> None:
        if messages:
            await self._write(conversation_id, ('messages', _MESSAGES.dump_json(messages)))

    async def commit(
        self, conversation_id: ConversationId, messages: tuple[AgentMessage, ...], history: tuple[AgentMessage, ...]
    ) -> None:
        records = [('messages', _MESSAGES.dump_json(messages))] if messages else []
        if (*await self.load(conversation_id), *messages) != history:
            records.append(('history', _MESSAGES.dump_json(history)))
        await self._write(conversation_id, *records)

    async def append_entries(self, conversation_id: ConversationId, entries: Sequence[JournalEntry]) -> None:
        await self._write(conversation_id, *(('entry', _ENTRY.dump_json(entry)) for entry in entries))
        for entry in entries:
            if isinstance(entry, RunEndedEntry) and self.run_ended is not None:
                await self.run_ended(conversation_id, entry.run_id)

    async def load_journal(self, conversation_id: ConversationId) -> ConversationJournal:
        rows = await self._read(conversation_id, 'messages', 'history', 'entry')

        return await asyncio.to_thread(_build_journal, rows)

    async def load_deferred_requests(self, conversation_id: ConversationId) -> DeferredToolRequests | None:
        rows = await self._read(conversation_id, 'requests')

        return _REQUESTS.validate_json(rows[-1][1]) if rows else None

    async def save_deferred_requests(self, conversation_id: ConversationId, requests: DeferredToolRequests) -> None:
        await self._write(conversation_id, ('requests', _REQUESTS.dump_json(requests)))

    async def clear_deferred_requests(self, conversation_id: ConversationId) -> None:
        await self._write(conversation_id, ('requests', _REQUESTS.dump_json(None)))

    async def record_snapshot(self, snapshot: RunSnapshot) -> None:
        await self._write(snapshot.conversation_id, ('snapshot', snapshot.model_dump_json().encode()))

    async def load_snapshots(self, conversation_id: ConversationId) -> tuple[RunSnapshot, ...]:
        rows = await self._read(conversation_id, 'snapshot')

        return tuple(RunSnapshot.model_validate_json(value) for _, value in rows)

    async def remove_snapshots(self, run_id: RunId) -> None:
        await self._execute("DELETE FROM records WHERE kind = 'snapshot' AND value ->> 'run_id' = ?", [(str(run_id),)])

    async def _read(self, conversation_id: ConversationId, *kinds: str) -> list[tuple[str, str]]:
        marks = ', '.join('?' for _ in kinds)
        query = f'SELECT kind, value FROM records WHERE conversation = ? AND kind IN ({marks}) ORDER BY id'

        return await self._execute(query, [(str(conversation_id), *kinds)])

    async def _write(self, conversation_id: ConversationId, *records: tuple[str, bytes]) -> None:
        rows = [(str(conversation_id), kind, value.decode()) for kind, value in records]
        await self._execute('INSERT INTO records (conversation, kind, value) VALUES (?, ?, ?)', rows)

    async def _execute(self, query: str, rows: Sequence[tuple[str, ...]]) -> list[tuple[str, str]]:
        """Run the query for each row in one transaction, so a failure stores nothing."""

        def execute() -> list[tuple[str, str]]:
            with closing(sqlite3.connect(self._path)) as connection, connection:
                return [found for row in rows for found in connection.execute(query, row)]

        try:
            return await asyncio.to_thread(execute)
        except sqlite3.Error as error:
            raise PersistenceError('The conversation store is not accessible') from error


def _build_journal(rows: list[tuple[str, str]]) -> ConversationJournal:
    messages: tuple[AgentMessage, ...] = ()
    entries: list[JournalEntry] = []
    try:
        for kind, value in rows:
            if kind == 'history':
                messages = _MESSAGES.validate_json(value)
            elif kind == 'messages':
                messages = (*messages, *_MESSAGES.validate_json(value))
            else:
                entry = _ENTRY.validate_json(value)
                entries.append(entry)
                messages = (*messages, *entry.messages) if isinstance(entry, StepCommittedEntry) else messages
    except ValidationError as error:
        raise PersistenceError('A record of the conversation is not valid') from error

    return ConversationJournal.from_entries(messages, entries)
