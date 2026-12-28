import asyncio
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from ovid_core.messages import AgentMessage
from ovid_core.persistence import MessageCodec
from ovid_core.runtime import ConversationId


class MessageStore:
    """Keep the messages of each conversation in one SQLite file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    async def load(self, conversation_id: ConversationId) -> tuple[AgentMessage, ...]:
        query = 'SELECT message FROM messages WHERE conversation = ? ORDER BY id'
        found = await asyncio.to_thread(self._execute, query, [(str(conversation_id),)])
        return tuple(MessageCodec().decode(message) for (message,) in found)

    async def append(self, conversation_id: ConversationId, messages: tuple[AgentMessage, ...]) -> None:
        rows = [(str(conversation_id), MessageCodec().encode(message)) for message in messages]
        await asyncio.to_thread(self._execute, 'INSERT INTO messages (conversation, message) VALUES (?, ?)', rows)

    def _execute(self, query: str, rows: Sequence[tuple[str | bytes, ...]]) -> list[tuple[bytes]]:
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute(
                'CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, conversation TEXT, message BLOB)'
            )
            return [found for row in rows for found in connection.execute(query, row)]
