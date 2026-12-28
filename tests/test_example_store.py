import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

import pytest
from ovid_core.errors import PersistenceError
from ovid_core.messages import AgentMessage, UserPromptPart
from ovid_core.persistence import ConversationStore
from ovid_core.runtime import ConversationId
from ovid_core.testing.stores import ConversationStoreSuite

from coding_agent.store import SqliteStore


class TestSqliteStore(ConversationStoreSuite, IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'conversations.db'

    async def open_store(self) -> SqliteStore:
        return SqliteStore(self.path)

    async def crash_store(self, store: ConversationStore) -> None:
        """The store keeps no file open between two calls."""


def test_damaged_record_and_missing_file_raise_a_persistence_error(tmp_path: Path) -> None:
    path = tmp_path / 'conversations.db'
    store = SqliteStore(path)
    conversation_id = ConversationId.new()
    message = AgentMessage(role='request', parts=(UserPromptPart(content='one'),))
    asyncio.run(store.append(conversation_id, (message,)))

    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE records SET value = '[{]'")
    with pytest.raises(PersistenceError, match='not valid'):
        asyncio.run(store.load(conversation_id))

    path.unlink()
    with pytest.raises(PersistenceError, match='not accessible'):
        asyncio.run(store.append(conversation_id, (message,)))
