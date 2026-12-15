"""Réglages de l'assistant dans la base (table `app_setting`, clés `assistant_*`) : jeton et options.

L'adresse de l'API n'est pas ici : elle vient de l'environnement (voir env_endpoint.py). Le jeton est un secret mais,
comme tout le reste, il vit dans `repere.db` : ne partagez pas ce fichier.

Reprise : si la base n'a pas encore de jeton et qu'un ancien `assistant.json` en contient un, ses réglages sont copiés
dans la base (le fichier reste en place, intact).
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Optional

from ....application.dto import AssistantSettings
from ....application.errors import StorageError
from ....application.ports.outbound import AssistantSettingsStore
from .storage import SqliteDatabase

_TOKEN, _LABELS, _TOOLS = "assistant_token", "assistant_send_labels", "assistant_use_tools"


class SqliteAssistantSettings(AssistantSettingsStore):
    def __init__(self, database: SqliteDatabase, legacy: Optional[AssistantSettingsStore] = None):
        self._db = database
        self._legacy = legacy

    def load(self) -> AssistantSettings:
        try:
            with closing(self._db.connect()) as con:
                values = dict(con.execute("SELECT key, value FROM app_setting WHERE key IN (?, ?, ?)",
                                          (_TOKEN, _LABELS, _TOOLS)).fetchall())
        except sqlite3.Error as e:
            raise self._error(e) from e
        if _TOKEN not in values and self._legacy is not None:
            old = self._legacy.load()
            if old.token:
                settings = AssistantSettings("", old.token, old.send_labels, old.use_tools)
                try:
                    self.save(settings)
                except StorageError:
                    pass                                  # la reprise est facultative : on utilise quand même l'ancien
                return settings
        return AssistantSettings("", values.get(_TOKEN, ""), values.get(_LABELS) == "1", values.get(_TOOLS) != "0")

    def save(self, settings: AssistantSettings) -> None:
        rows = ((_TOKEN, settings.token), (_LABELS, "1" if settings.send_labels else "0"),
                (_TOOLS, "1" if settings.use_tools else "0"))
        try:
            with closing(self._db.connect()) as con, con:
                con.executemany("INSERT INTO app_setting(key, value) VALUES(?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value", rows)
        except sqlite3.Error as e:
            raise self._error(e) from e

    @staticmethod
    def _error(e: sqlite3.Error) -> StorageError:
        return StorageError(f"Impossible d'accéder aux réglages de l'assistant : {e}", locked="locked" in str(e).lower())
