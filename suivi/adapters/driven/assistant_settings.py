"""Réglages de l'assistant dans un fichier JSON (assistant.json) à côté des données.

Le jeton est un secret : le fichier n'est lisible que par son propriétaire quand le système le permet (chmod 600 ;
sans effet sous Windows, où les dossiers de l'utilisateur sont déjà protégés), et l'écriture est atomique (fichier
temporaire puis remplacement) pour ne jamais laisser un fichier à moitié écrit."""
from __future__ import annotations

import json
import os

from ...application.dto import AssistantSettings
from ...application.errors import StorageError
from ...application.ports.outbound import AssistantSettingsStore

SETTINGS_FILE = "assistant.json"


class JsonFileAssistantSettings(AssistantSettingsStore):
    def __init__(self, data_dir: str, file_name: str = SETTINGS_FILE):
        self._path = os.path.join(data_dir, file_name)

    def load(self) -> AssistantSettings:
        try:
            with open(self._path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return AssistantSettings()           # absent ou illisible : on repart de réglages vides
        if not isinstance(data, dict):
            return AssistantSettings()
        text = lambda key: data[key].strip() if isinstance(data.get(key), str) else ""  # noqa: E731
        return AssistantSettings(text("url"), text("token"), data.get("send_labels") is True,
                                 data.get("use_tools") is not False)        # activé tant qu'on ne l'a pas coupé

    def save(self, settings: AssistantSettings) -> None:
        temporary = self._path + ".tmp"
        try:
            with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump({"url": settings.url, "token": settings.token, "send_labels": settings.send_labels,
                           "use_tools": settings.use_tools}, f, ensure_ascii=False, indent=2)
            os.replace(temporary, self._path)
        except OSError as e:
            raise StorageError(f"Impossible d'enregistrer les réglages de l'assistant : {e}") from e
