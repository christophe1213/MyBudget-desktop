"""Mémoire des libellés et montants dans la base (table `label_suggestion`, schéma V4)."""
from __future__ import annotations

import sqlite3
from contextlib import closing

from ....application.dto import LabelSuggestion
from ....application.errors import StorageError
from ....application.ports.outbound import LabelSuggestions
from ....domain.model.transaction import Kind
from .schema import NOW
from .storage import SqliteDatabase

_CODES = {Kind.DEPOSIT: "deposit", Kind.EXPENSE: "expense"}     # mêmes codes que la table `transaction`
_KINDS = {code: kind for kind, code in _CODES.items()}


class SqliteLabelSuggestions(LabelSuggestions):
    def __init__(self, database: SqliteDatabase):
        self._db = database

    def all(self, limit: int) -> list[LabelSuggestion]:
        try:
            with closing(self._db.connect()) as con:
                rows = con.execute("SELECT kind, label, amount, use_count FROM label_suggestion "
                                   "ORDER BY use_count DESC, last_used_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
        except sqlite3.Error as e:
            raise self._error(e) from e
        return [LabelSuggestion(_KINDS[kind], label, amount, uses) for kind, label, amount, uses in rows]

    def exists(self, kind: Kind, label: str, amount: int) -> bool:
        try:
            with closing(self._db.connect()) as con:
                return con.execute("SELECT 1 FROM label_suggestion WHERE kind = ? AND label = ? AND amount = ?",
                                   (_CODES[kind], label, amount)).fetchone() is not None
        except sqlite3.Error as e:
            raise self._error(e) from e

    def add(self, kind: Kind, label: str, amount: int) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                con.execute("INSERT INTO label_suggestion(kind, label, amount) VALUES(?, ?, ?) "
                            "ON CONFLICT(kind, label, amount) DO NOTHING",      # deux saisies simultanées ne se heurtent pas
                            (_CODES[kind], label, amount))
        except sqlite3.Error as e:
            raise self._error(e) from e

    def touch(self, kind: Kind, label: str, amount: int) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                con.execute(f"UPDATE label_suggestion SET use_count = use_count + 1, last_used_at = {NOW} "
                            "WHERE kind = ? AND label = ? AND amount = ?", (_CODES[kind], label, amount))
        except sqlite3.Error as e:
            raise self._error(e) from e

    @staticmethod
    def _error(e: sqlite3.Error) -> StorageError:
        return StorageError(f"Mémoire des libellés inaccessible : {e}", locked="locked" in str(e).lower())
