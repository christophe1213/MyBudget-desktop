"""Couverture d'un prélèvement sur un budget (Python pur) : une seule règle pour tous les transferts.

Quand un budget ne contient pas assez pour un montant à sortir (transfert, frais de transfert), on ne laisse pas son
solde devenir négatif : le manque est pris sur d'autres budgets du MÊME portefeuille, choisis automatiquement.

    caisse veut retirer 14 000 Ar pour « Transport », mais « Transport » de la banque ne contient que 12 000 Ar
    -> 12 000 Ar sortent de « Transport » et 2 000 Ar d'un autre budget qui a assez de solde (par exemple « Secours »).

Règle de choix du budget complémentaire, pour un manque donné :
  1. un budget qui couvre TOUT le manque à lui seul ; s'il y en a plusieurs, celui qui contient le plus ;
  2. sinon plusieurs budgets, du plus riche au moins riche, jusqu'à couvrir le manque ;
  3. sinon `DomainError` : le transfert est refusé, avec le manque exact dans le message.

Les budgets sont d'abord servis chacun sur leur propre solde ; seuls les manques passent ensuite par les budgets
complémentaires. Ainsi, un budget demandé plus loin dans le même transfert n'est pas vidé par un complément.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from ..model.errors import DomainError


def ar(amount: int) -> str:
    """12000 -> « 12 000 Ar » (les messages du domaine sont destinés à l'utilisateur)."""
    return f"{int(amount):,}".replace(",", " ") + " Ar"


@dataclass(frozen=True)
class Draw:
    """Un prélèvement : ce montant sort de ce budget."""
    category: str
    amount: int


@dataclass(frozen=True)
class Coverage:
    """Comment un montant demandé à un budget est réellement prélevé."""
    wanted: str                          # budget visé
    amount: int                          # montant demandé
    own: int                             # part que le budget visé peut fournir lui-même
    complements: tuple[Draw, ...] = ()   # le manque, pris sur d'autres budgets

    @property
    def needs_cover(self) -> bool:
        return bool(self.complements)

    @property
    def draws(self) -> tuple[Draw, ...]:
        """Tous les prélèvements, le budget visé en premier (s'il fournit quelque chose)."""
        first = (Draw(self.wanted, self.own),) if self.own else ()
        return first + self.complements

    def message(self) -> str:
        sources = " + ".join(f"« {d.category} » ({ar(d.amount)})" for d in self.complements)
        if self.own:
            return (f"Le budget « {self.wanted} » ne contient que {ar(self.own)} pour les {ar(self.amount)} "
                    f"demandés : il manque {ar(self.amount - self.own)}, à prendre sur {sources}.")
        return f"Le budget « {self.wanted} » est vide : les {ar(self.amount)} sont à prendre sur {sources}."


def _complements(wanted: str, shortfall: int, left: dict[str, int]) -> tuple[Draw, ...]:
    """Budgets (autres que `wanted`) qui couvrent `shortfall` ; retire les montants pris de `left`."""
    others = sorted(((c, v) for c, v in left.items() if c != wanted and v > 0),
                    key=lambda item: (-item[1], item[0].casefold()))
    alone = next((c for c, v in others if v >= shortfall), None)
    if alone is not None:
        chosen = [Draw(alone, shortfall)]
    else:
        chosen, rest = [], shortfall
        for category, value in others:
            if rest <= 0:
                break
            take = min(value, rest)
            chosen.append(Draw(category, take))
            rest -= take
        if rest > 0:
            raise DomainError(f"Solde insuffisant dans les budgets : il manque {ar(shortfall)} sur « {wanted} » "
                              f"et les autres budgets du portefeuille ne peuvent fournir que "
                              f"{ar(shortfall - rest)} (il manque encore {ar(rest)}).")
    for draw in chosen:
        left[draw.category] -= draw.amount
    return tuple(chosen)


def cover(demands: Sequence[tuple[str, int]], remaining: Mapping[str, int]) -> list[Coverage]:
    """Prélèvements réels pour des demandes (budget, montant), dans l'ordre ; `remaining` = solde de chaque budget.

    Retourne une `Coverage` par demande. Lève `DomainError` si même les autres budgets ne suffisent pas."""
    left = dict(remaining)
    own = []
    for category, amount in demands:                  # 1re passe : chaque budget sur son propre solde
        if amount <= 0:
            raise DomainError("Le montant à prélever doit être positif.")
        taken = min(amount, max(0, left.get(category, 0)))
        left[category] = left.get(category, 0) - taken
        own.append(taken)
    return [Coverage(category, amount, taken,
                     _complements(category, amount - taken, left) if amount > taken else ())
            for (category, amount), taken in zip(demands, own)]     # 2e passe : les manques
