from __future__ import annotations

from typing import Iterable, Optional

from ..domain.model.errors import DomainError
from ..domain.services.transfer_cover import Coverage


class StorageError(Exception):
    """Un adaptateur de stockage n'a pas pu lire ou écrire (fichier verrouillé, base inaccessible...)."""

    def __init__(self, message: str, locked: bool = False):
        super().__init__(message)
        self.locked = locked   # True : la ressource est occupée par un autre programme (ex. Excel)


class CoverNeeded(DomainError):
    """Un budget ne contient pas assez pour le transfert : le manque serait pris sur d'autres budgets.

    Rien n'est ajouté au brouillon tant que l'utilisateur n'a pas confirmé (`confirm_cover=True`). Une interface qui
    ne gère pas la confirmation affiche simplement ce message : le transfert est refusé, avec le détail du manque."""

    def __init__(self, covers: Iterable[Coverage]):
        self.covers = tuple(covers)
        super().__init__("Solde insuffisant dans un budget. " + " ".join(c.message() for c in self.covers)
                         + " Le transfert n'a pas été ajouté.")


class AssistantError(Exception):
    """L'assistant n'a pas pu répondre. `message` est une phrase prête à afficher à l'utilisateur ; `code` dit pourquoi :
    not_configured, offline (pas d'Internet), unreachable (Internet OK, assistant injoignable), auth (jeton refusé),
    quota (trop de questions : `retry_after` secondes), rejected (question ou données refusées), timeout, server,
    config (clé Gemini absente côté serveur), not_found (mauvaise adresse)."""

    def __init__(self, code: str, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after
