"""Conversations avec l'assistant dans la base (tables `assistant_conversation` et `assistant_message`, schéma V6)."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from typing import Optional, Sequence

from ....application.dto import ConversationSummary, StoredMessage
from ....application.errors import StorageError
from ....application.ports.outbound import ConversationStore
from .schema import NOW
from .storage import SqliteDatabase


def _local(utc_text: str) -> dt.datetime:
    """Date SQLite (ISO 8601, UTC) -> heure locale, sans fuseau (pour l'affichage)."""
    try:
        moment = dt.datetime.strptime(utc_text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return dt.datetime.min
    return moment.astimezone().replace(tzinfo=None)


class SqliteConversationStore(ConversationStore):
    def __init__(self, database: SqliteDatabase):
        self._db = database

    def append(self, conversation_id: Optional[int], title: str, messages: Sequence[StoredMessage]) -> int:
        try:
            with closing(self._db.connect()) as con, con:                 # une transaction : tout ou rien
                if conversation_id is None:
                    conversation_id = con.execute("INSERT INTO assistant_conversation(title) VALUES(?)",
                                                  (title,)).lastrowid
                elif con.execute("SELECT 1 FROM assistant_conversation WHERE id = ?", (conversation_id,)).fetchone() is None:
                    raise StorageError("Cette conversation n'existe plus.")
                con.executemany("INSERT INTO assistant_message(conversation_id, kind, text, meta) VALUES(?, ?, ?, ?)",
                                [(conversation_id, m.kind, m.text, m.meta) for m in messages])
                con.execute(f"UPDATE assistant_conversation SET updated_at = {NOW} WHERE id = ?", (conversation_id,))
                return conversation_id
        except sqlite3.Error as e:
            raise self._error(e) from e

    def summaries(self, limit: int) -> list[ConversationSummary]:
        try:
            with closing(self._db.connect()) as con:
                rows = con.execute("SELECT id, title, updated_at FROM assistant_conversation "
                                   "ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
        except sqlite3.Error as e:
            raise self._error(e) from e
        return [ConversationSummary(id_, title, _local(updated)) for id_, title, updated in rows]

    def messages(self, conversation_id: int) -> list[StoredMessage]:
        try:
            with closing(self._db.connect()) as con:
                rows = con.execute("SELECT kind, text, meta FROM assistant_message WHERE conversation_id = ? "
                                   "ORDER BY id", (conversation_id,)).fetchall()
        except sqlite3.Error as e:
            raise self._error(e) from e
        return [StoredMessage(kind, text, meta) for kind, text, meta in rows]

    def delete(self, conversation_id: int) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                con.execute("DELETE FROM assistant_conversation WHERE id = ?", (conversation_id,))   # cascade : messages
        except sqlite3.Error as e:
            raise self._error(e) from e

    @staticmethod
    def _error(e: sqlite3.Error) -> StorageError:
        return StorageError(f"Conversations de l'assistant inaccessibles : {e}", locked="locked" in str(e).lower())
