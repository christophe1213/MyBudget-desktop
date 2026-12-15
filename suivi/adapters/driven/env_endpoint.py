"""Adresse de l'API de l'assistant : variable d'environnement MYBUDGET_ASSISTANT_URL.

L'adresse dépend du déploiement (serveur de test, de production…), pas de l'utilisateur : elle ne se saisit pas dans
l'application. On la met dans le fichier `.env` (voir `.env.example`), chargé au démarrage par `main.py` (dotenv.py) ; une
vraie variable d'environnement du même nom reste prioritaire.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

from ...application.ports.outbound import AssistantEndpoint

ASSISTANT_URL_VARIABLE = "MYBUDGET_ASSISTANT_URL"


class EnvAssistantEndpoint(AssistantEndpoint):
    def __init__(self, environ: Optional[Mapping[str, str]] = None, variable: str = ASSISTANT_URL_VARIABLE):
        self._environ = os.environ if environ is None else environ     # lue à chaque appel : testable, jamais figée
        self._variable = variable

    @property
    def variable(self) -> str:
        return self._variable

    def url(self) -> str:
        return (self._environ.get(self._variable) or "").strip().rstrip("/")
