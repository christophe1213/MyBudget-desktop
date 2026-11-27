"""Journal de synchronisation dans la base (table `sync_log`) : une ligne par événement, ajoutées à la fin."""
from __future__ import annotations

import sqlite3
from contextlib import closing

from ....application.errors import StorageError
from ....application.ports.outbound import SyncJournal
from .storage import SqliteDatabase


class SqliteSyncJournal(SyncJournal):
    def __init__(self, database: SqliteDatabase):
        self._db = database

    @property
    def location(self) -> str:
        return f"{self._db.path} (table sync_log)"

    def append(self, line: str) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                con.execute("INSERT INTO sync_log(line) VALUES(?)", (line,))
        except sqlite3.Error as e:
            raise StorageError(f"Journal de synchronisation inaccessible : {e}") from e

    def tail(self, count: int) -> list[str]:
        if count <= 0:
            return []
        try:
            with closing(self._db.connect()) as con:
                rows = con.execute("SELECT line FROM (SELECT id, line FROM sync_log ORDER BY id DESC LIMIT ?) "
                                   "ORDER BY id", (count,)).fetchall()
        except sqlite3.Error as e:
            raise StorageError(f"Journal de synchronisation inaccessible : {e}") from e
        return [line for (line,) in rows]
