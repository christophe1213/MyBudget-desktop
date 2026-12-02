"""Mémoire des appareils de synchronisation dans la base (table `known_device`, schéma V5)."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing
from typing import Optional

from ....application.dto import KnownDevice
from ....application.errors import StorageError
from ....application.ports.outbound import DeviceRegistry
from .storage import SqliteDatabase

_COLUMNS = ("device_key, name, name_is_custom, last_address, first_seen_at, last_seen_at, "
            "last_sent_at, last_received_at")


def _time(value: Optional[dt.datetime]) -> Optional[str]:
    return value.isoformat(timespec="seconds") if value is not None else None


def _parse(value: Optional[str]) -> Optional[dt.datetime]:
    return dt.datetime.fromisoformat(value) if value else None


def _device(row) -> KnownDevice:
    key, name, custom, address, first, last, sent, received = row
    return KnownDevice(key, name, address, _parse(first), _parse(last), _parse(sent), _parse(received), bool(custom))


class SqliteDeviceRegistry(DeviceRegistry):
    def __init__(self, database: SqliteDatabase):
        self._db = database

    def all(self) -> list[KnownDevice]:
        try:
            with closing(self._db.connect()) as con:
                rows = con.execute(f"SELECT {_COLUMNS} FROM known_device ORDER BY last_seen_at DESC, id DESC").fetchall()
        except sqlite3.Error as e:
            raise self._error(e) from e
        return [_device(row) for row in rows]

    def find(self, key: str) -> Optional[KnownDevice]:
        try:
            with closing(self._db.connect()) as con:
                row = con.execute(f"SELECT {_COLUMNS} FROM known_device WHERE device_key = ?", (key,)).fetchone()
        except sqlite3.Error as e:
            raise self._error(e) from e
        return _device(row) if row is not None else None

    def save(self, device: KnownDevice) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                con.execute(
                    f"INSERT INTO known_device({_COLUMNS}) VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(device_key) DO UPDATE SET name = excluded.name, name_is_custom = excluded.name_is_custom, "
                    "last_address = excluded.last_address, last_seen_at = excluded.last_seen_at, "
                    "last_sent_at = excluded.last_sent_at, last_received_at = excluded.last_received_at",
                    (device.key, device.name, int(device.renamed), device.address, _time(device.first_seen),
                     _time(device.last_seen), _time(device.last_sent), _time(device.last_received)))
        except sqlite3.Error as e:
            raise self._error(e) from e

    def forget(self, key: str) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                con.execute("DELETE FROM known_device WHERE device_key = ?", (key,))
        except sqlite3.Error as e:
            raise self._error(e) from e

    @staticmethod
    def _error(e: sqlite3.Error) -> StorageError:
        return StorageError(f"Mémoire des appareils inaccessible : {e}", locked="locked" in str(e).lower())
