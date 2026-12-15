"""Conversations en RAM (stockage Excel, option --excel) : valables le temps de la session.

Même contrat que l'adaptateur SQLite (`ConversationStore`)."""
from __future__ import annotations

import datetime as dt
import itertools
from typing import Callable, Optional, Sequence

from ...application.dto import ConversationSummary, StoredMessage
from ...application.errors import StorageError
from ...application.ports.outbound import ConversationStore


class InMemoryConversationStore(ConversationStore):
    def __init__(self, now: Callable[[], dt.datetime] = dt.datetime.now):
        self._now = now
        self._ids = itertools.count(1)
        self._titles: dict[int, str] = {}
        self._updated: dict[int, tuple[dt.datetime, int]] = {}
        self._messages: dict[int, list[StoredMessage]] = {}
        self._order = itertools.count(1)

    def append(self, conversation_id: Optional[int], title: str, messages: Sequence[StoredMessage]) -> int:
        if conversation_id is None:
            conversation_id = next(self._ids)
            self._titles[conversation_id], self._messages[conversation_id] = title, []
        elif conversation_id not in self._titles:
            raise StorageError("Cette conversation n'existe plus.")
        self._messages[conversation_id] += list(messages)
        self._updated[conversation_id] = (self._now(), next(self._order))
        return conversation_id

    def summaries(self, limit: int) -> list[ConversationSummary]:
        ranked = sorted(self._titles, key=lambda i: self._updated[i], reverse=True)[:limit]
        return [ConversationSummary(i, self._titles[i], self._updated[i][0]) for i in ranked]

    def messages(self, conversation_id: int) -> list[StoredMessage]:
        return list(self._messages.get(conversation_id, ()))

    def delete(self, conversation_id: int) -> None:
        for table in (self._titles, self._updated, self._messages):
            table.pop(conversation_id, None)
