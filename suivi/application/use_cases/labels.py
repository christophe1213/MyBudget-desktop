"""Mémoire des libellés et montants saisis : alimente l'autocomplétion des formulaires de transaction."""
from __future__ import annotations

from ...domain.model.transaction import Kind
from ..dto import LabelSuggestion
from ..ports.inbound import ManageLabelSuggestions
from ..ports.outbound import LabelSuggestions


class LabelMemoryUseCase(ManageLabelSuggestions):
    def __init__(self, store: LabelSuggestions):
        self._store = store

    def suggestions(self, limit: int = 300) -> list[LabelSuggestion]:
        return self._store.all(limit)

    def remember(self, kind: Kind, label: str, amount: int) -> bool:
        """Règle d'enregistrement :

          - libellé inconnu                         -> on l'enregistre ;
          - libellé connu mais avec un autre montant -> on enregistre cette nouvelle paire ;
          - libellé connu avec le même montant       -> on n'enregistre rien (on compte seulement une utilisation).

        Le même libellé peut donc avoir plusieurs montants. Retourne True si une paire a été enregistrée.
        """
        label = " ".join(label.split())              # espaces superflus retirés : « Café  » et « Café » sont le même libellé
        if not label or amount <= 0:
            return False
        already_known = self._store.exists(kind, label, amount)
        if already_known:
            self._store.touch(kind, label, amount)
            return False
        self._store.add(kind, label, amount)
        return True
