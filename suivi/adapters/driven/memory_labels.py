"""Mémoire des libellés en RAM (stockage Excel, option --excel) : valable le temps de la session.

Même contrat que l'adaptateur SQLite (`LabelSuggestions`) : le libellé se compare sans tenir compte de la casse."""
from __future__ import annotations

import itertools

from ...application.dto import LabelSuggestion
from ...application.ports.outbound import LabelSuggestions
from ...domain.model.transaction import Kind


class InMemoryLabelSuggestions(LabelSuggestions):
    def __init__(self):
        # clé -> [nombre d'usages, ordre de dernière utilisation, libellé tel qu'il a été saisi la première fois]
        self._entries: dict[tuple[Kind, str, int], list] = {}
        self._clock = itertools.count(1)

    @staticmethod
    def _key(kind: Kind, label: str, amount: int) -> tuple[Kind, str, int]:
        return kind, label.casefold(), amount

    def all(self, limit: int) -> list[LabelSuggestion]:
        ranked = sorted(self._entries.items(), key=lambda item: (-item[1][0], -item[1][1]))
        return [LabelSuggestion(kind, stats[2], amount, stats[0]) for (kind, _folded, amount), stats in ranked[:limit]]

    def exists(self, kind: Kind, label: str, amount: int) -> bool:
        return self._key(kind, label, amount) in self._entries

    def add(self, kind: Kind, label: str, amount: int) -> None:
        self._entries.setdefault(self._key(kind, label, amount), [1, next(self._clock), label])

    def touch(self, kind: Kind, label: str, amount: int) -> None:
        stats = self._entries.get(self._key(kind, label, amount))
        if stats is not None:
            stats[0] += 1
            stats[1] = next(self._clock)
