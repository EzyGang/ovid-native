import asyncio
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

from ovid_core.errors import PersistenceError
from ovid_core.journal import ConversationJournal, JournalEntry
from ovid_core.messages import AgentMessage
from ovid_core.persistence import ConversationLog, ConversationRecord, ConversationTree, decode_record, encode_record
from ovid_core.runtime import ConversationId, RunId
from ovid_core.tools import DeferredToolRequests

from ovid_native.snapshots.models import RunSnapshot


class SqliteStore:
    """Keep the records of each conversation and the snapshots of its runs in one SQLite file.

    `ConversationLog` of Ovid Core knows what the records mean. SQLite syncs the file before each write returns.
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._path = path
        with closing(sqlite3.connect(path)) as connection:
            connection.executescript(
                'CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY, conversation TEXT, value TEXT);'
                'CREATE INDEX IF NOT EXISTS by_conversation ON records (conversation, id);'
                'CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, conversation TEXT, run TEXT, value TEXT)'
            )

    async def load(self, conversation_id: ConversationId) -> tuple[AgentMessage, ...]:
        return (await self._read(conversation_id)).history

    async def load_tree(self, conversation_id: ConversationId) -> ConversationTree:
        return (await self._read(conversation_id)).tree

    async def append(self, conversation_id: ConversationId, messages: tuple[AgentMessage, ...]) -> None:
        await self._change(conversation_id, lambda log: log.append_messages(messages))

    async def commit(
        self, conversation_id: ConversationId, messages: tuple[AgentMessage, ...], history: tuple[AgentMessage, ...]
    ) -> None:
        await self._change(conversation_id, lambda log: log.commit(messages, history))

    async def append_entries(self, conversation_id: ConversationId, entries: Sequence[JournalEntry]) -> None:
        await self._change(conversation_id, lambda log: log.append_entries(entries))

    async def load_journal(self, conversation_id: ConversationId) -> ConversationJournal:
        return (await self._read(conversation_id)).build_journal()

    async def load_deferred_requests(self, conversation_id: ConversationId) -> DeferredToolRequests | None:
        return (await self._read(conversation_id)).pending

    async def save_deferred_requests(self, conversation_id: ConversationId, requests: DeferredToolRequests) -> None:
        await self._change(conversation_id, lambda log: log.set_pending(requests))

    async def clear_deferred_requests(self, conversation_id: ConversationId) -> None:
        await self._change(conversation_id, lambda log: log.set_pending(None))

    async def record_snapshot(self, snapshot: RunSnapshot) -> None:
        values = (str(snapshot.conversation_id), str(snapshot.run_id), snapshot.model_dump_json())
        await self._execute('INSERT INTO snapshots (conversation, run, value) VALUES (?, ?, ?)', values)

    async def load_snapshots(self, conversation_id: ConversationId) -> tuple[RunSnapshot, ...]:
        query = 'SELECT value FROM snapshots WHERE conversation = ? ORDER BY id'

        return tuple(
            RunSnapshot.model_validate_json(value) for (value,) in await self._execute(query, (str(conversation_id),))
        )

    async def remove_snapshots(self, run_id: RunId) -> None:
        await self._execute('DELETE FROM snapshots WHERE run = ?', (str(run_id),))

    async def _read(self, conversation_id: ConversationId) -> ConversationLog:
        return await self._change(conversation_id, lambda log: ())

    async def _change(
        self, conversation_id: ConversationId, change: Callable[[ConversationLog], tuple[ConversationRecord, ...]]
    ) -> ConversationLog:
        def run(connection: sqlite3.Connection) -> ConversationLog:
            key = str(conversation_id)
            # The lock keeps another writer from adding a record between the read and the write.
            connection.execute('BEGIN IMMEDIATE')
            rows = connection.execute('SELECT value FROM records WHERE conversation = ? ORDER BY id', (key,))
            log = ConversationLog(conversation_id, [decode_record(value) for (value,) in rows])
            added = [(key, encode_record(record).decode()) for record in change(log)]
            connection.executemany('INSERT INTO records (conversation, value) VALUES (?, ?)', added)

            return log

        return await self._run(run)

    async def _execute(self, query: str, values: tuple[str, ...]) -> list[tuple[str, ...]]:
        return await self._run(lambda connection: connection.execute(query, values).fetchall())

    async def _run[Result](self, operation: Callable[[sqlite3.Connection], Result]) -> Result:
        """Run the operation in one transaction, so a failure stores nothing."""

        def run() -> Result:
            with closing(sqlite3.connect(self._path)) as connection, connection:
                return operation(connection)

        try:
            return await asyncio.to_thread(run)
        except sqlite3.Error as error:
            raise PersistenceError('The conversation store is not accessible') from error
