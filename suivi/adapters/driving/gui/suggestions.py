"""Autocomplétion des libellés et des montants : quelles propositions afficher pour ce que l'utilisateur a tapé.

Logique pure (sans bibliothèque graphique, testée sans écran). Les entrées arrivent déjà classées, les plus fréquentes
d'abord : à pertinence égale, cet ordre est conservé.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Optional, Sequence

from .contract.dto import LabelEntry
from .formatting import format_ar, format_number

MAX_CHOICES = 8


@dataclass(frozen=True)
class Choice:
    """Une ligne de la liste de propositions."""
    value: str                      # le texte qui remplit le champ
    detail: str = ""                # texte discret à droite (le montant d'un libellé)
    amount: Optional[int] = None    # le montant associé, s'il y en a un


def fold(text: str) -> str:
    """Texte comparable : sans accents, sans majuscules, espaces simples (« Café » et « cafe » se retrouvent)."""
    decomposed = unicodedata.normalize("NFD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def label_choices(entries: Sequence[LabelEntry], typed: str, deposit: bool, limit: int = MAX_CHOICES) -> list[Choice]:
    """Libellés (avec leur montant) à proposer pour ce qui est tapé : ceux qui commencent par le texte, puis ceux qui le
    contiennent. Texte vide : les plus utilisés. Un libellé qui a plusieurs montants apparaît une fois par montant."""
    wanted = fold(typed)
    starts, contains = [], []
    for entry in entries:
        if entry.deposit != deposit:
            continue
        name = fold(entry.label)
        if not wanted or name.startswith(wanted):
            starts.append(entry)
        elif wanted in name:
            contains.append(entry)
    return [Choice(e.label, format_ar(e.amount), e.amount) for e in (starts + contains)[:limit]]


def amount_choices(entries: Sequence[LabelEntry], label: str, typed: str, deposit: bool,
                   limit: int = MAX_CHOICES) -> list[Choice]:
    """Montants connus du libellé saisi (le libellé doit être exactement celui d'une proposition, à la casse et aux
    accents près), filtrés par les chiffres déjà tapés. Libellé inconnu ou vide : aucune proposition."""
    name = fold(label)
    if not name:
        return []
    digits = "".join(c for c in typed if c.isdigit())
    amounts: list[int] = []
    for entry in entries:
        if entry.deposit == deposit and fold(entry.label) == name and entry.amount not in amounts:
            if str(entry.amount).startswith(digits):
                amounts.append(entry.amount)
    return [Choice(format_number(amount), "", amount) for amount in amounts[:limit]]
