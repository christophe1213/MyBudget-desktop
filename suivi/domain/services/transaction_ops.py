"""Fonctions de la page « Transactions » (Python pur) : historique, brouillon, versement, transfert, vérification.

PAS ENCORE BRANCHÉ : aucun port, cas d'usage, contrôleur ni vue ne les appelle. L'onglet « Transactions »
(maquette) reste inchangé ; on branchera ces fonctions écran par écran (voir la fin du fichier de tests).

Tout est immuable et sans effet de bord : une fonction reçoit des données, retourne un résultat, et lève
`DomainError` (message destiné à l'utilisateur) si une règle n'est pas respectée. Les montants sont des entiers
positifs en Ariary ; le sens est donné par `Kind`.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping, Optional, Sequence

from ..model.errors import DomainError
from ..model.ledger import Ledger
from ..model.period import Period
from ..model.transaction import Kind, Transaction
from .transfer_cover import Coverage, cover

DEFAULT_CRITICAL_DAYS = 3          # un budget est « critique » s'il couvre moins de 3 jours
DEPOSIT_TITLE, EXPENSE_TITLE = "Versement", "Dépense"
TRANSFER_TITLE, TRANSFER_IN_TITLE, FEE_TITLE = "Transfert", "Transfert reçu", "Frais de transfert"
TRANSFER_OUT_PREFIX, TRANSFER_IN_PREFIX, FEE_PREFIX = "Transfert vers ", "Transfert depuis ", "Frais de transfert vers "


# ---- écran 1 : liste, filtres, cartes du haut -------------------------------------------------------------------
@dataclass(frozen=True)
class MonthFlow:
    entries: int
    exits: int

    @property
    def net(self) -> int:
        return self.entries - self.exits


def month_flow(ledger: Ledger, year: int, month: int) -> MonthFlow:
    """Entrées et sorties d'un mois (cartes « Entrées / Sorties (octobre) »)."""
    entries = exits = 0
    for t in ledger.transactions:
        if (t.date.year, t.date.month) == (year, month):
            if t.kind is Kind.DEPOSIT:
                entries += t.amount
            else:
                exits += t.amount
    return MonthFlow(entries, exits)


def history(ledger: Ledger, kind: Optional[Kind] = None, category: Optional[str] = None,
            period: Optional[Period] = None, text: str = "") -> list[tuple[int, Transaction]]:
    """(identifiant, transaction) filtrées, de la plus récente à la plus ancienne.

    L'identifiant est celui de `Ledger.transactions_on` (position dans le livre), utilisable pour supprimer.
    `text` cherche dans le libellé et la catégorie, sans tenir compte de la casse ni des espaces autour."""
    needle = text.strip().casefold()
    rows = [(i, t) for i, t in enumerate(ledger.transactions)
            if (kind is None or t.kind is kind)
            and (category is None or t.category == category)
            and (period is None or period.contains(t.date))
            and (not needle or needle in t.label.casefold() or needle in t.category.casefold())]
    return sorted(rows, key=lambda row: (row[1].date, row[0]), reverse=True)


@dataclass(frozen=True)
class Operation:
    """Ce que l'utilisateur voit comme UNE ligne de l'historique : une dépense, ou un versement réparti."""
    title: str                                   # « Dépense », « Versement », « Transfert », « Transfert reçu »...
    date: dt.date
    label: str
    ids: tuple[int, ...]
    lines: tuple[Transaction, ...]

    @property
    def total(self) -> int:
        return sum(t.amount for t in self.lines)

    @property
    def budget_count(self) -> int:
        return len({t.category for t in self.lines})

    @property
    def is_deposit(self) -> bool:
        """L'argent entre dans le portefeuille (versement, transfert reçu)."""
        return self.lines[0].kind is Kind.DEPOSIT


def _operation_title(t: Transaction) -> str:
    if t.kind is Kind.DEPOSIT:
        return TRANSFER_IN_TITLE if t.label.startswith(TRANSFER_IN_PREFIX) else DEPOSIT_TITLE
    if t.label.startswith(FEE_PREFIX):
        return FEE_TITLE
    return TRANSFER_TITLE if t.label.startswith(TRANSFER_OUT_PREFIX) else EXPENSE_TITLE


def group_operations(rows: Iterable[tuple[int, Transaction]]) -> list[Operation]:
    """Regroupe en UNE ligne d'historique : les dépôts d'un même jour et d'un même libellé (« Versement », « Transfert
    reçu »), et les sorties d'un transfert ou de ses frais (un transfert fractionné prend plusieurs budgets) ;
    une dépense ordinaire reste seule."""
    groups: dict = {}
    order: list = []
    for i, t in rows:
        title = _operation_title(t)
        key = (title, t.date, t.label) if title != EXPENSE_TITLE else (title, i)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((i, t))
    operations = []
    for key in order:
        group = groups[key]
        first = group[0][1]
        operations.append(Operation(key[0], first.date, first.label, tuple(i for i, _ in group),
                                    tuple(t for _, t in group)))
    return operations


# ---- écran 3 (dépense) ----------------------------------------------------------------------------------------
def new_expense(day: dt.date, category: str, label: str, amount: int, known: Iterable[str]) -> Transaction:
    """Valide les champs du formulaire « Dépense » (mêmes règles que `Ledger.add_transaction`)."""
    if category not in set(known):
        raise DomainError("Choisissez une catégorie dans la liste.")
    if amount <= 0:
        raise DomainError("Montant invalide (entier positif attendu).")
    return Transaction(day, category, Kind.EXPENSE, label.strip(), int(amount))


# ---- écran 3 (versement) : panier de budgets ---------------------------------------------------------------
@dataclass(frozen=True)
class BasketLine:
    category: str
    daily: int          # coût par jour
    remaining: int      # reste dans le budget (dépôts − dépenses)
    days: int
    to_pay: int         # montant à verser (la suggestion, modifiable)


def suggest_amount(daily: int, days: int, remaining: int) -> int:
    """Suggestion = coût par jour × jours − solde restant (jamais négative)."""
    return max(0, daily * days - remaining)


def category_remaining(ledger: Ledger) -> dict[str, int]:
    """Reste de chaque catégorie : solde de départ + dépôts − dépenses."""
    remaining = {c: ledger.opening_balance(c) for c in ledger.categories}
    for t in ledger.transactions:
        remaining[t.category] = remaining.get(t.category, 0) + t.signed_amount
    return remaining


def budget_balances(ledger: Ledger, default_category: str) -> dict[str, int]:
    """Solde de chaque budget pour la règle de couverture des transferts (`transfer_cover`).

    Comme `category_remaining`, mais la part du solde initial du portefeuille qui n'est répartie dans aucun budget
    (`initial_balance` moins les soldes de départ) revient au budget par défaut : sans cela, un portefeuille qui
    n'a qu'un solde initial ne pourrait rien transférer."""
    balances = category_remaining(ledger)
    unallocated = max(0, ledger.initial_balance - sum(ledger.openings.values()))
    if unallocated:
        balances[default_category] = balances.get(default_category, 0) + unallocated
    return balances


def basket_line(ledger: Ledger, category: str, days: int, to_pay: Optional[int] = None) -> BasketLine:
    """Ligne du panier pour un budget ; `to_pay` absent = montant suggéré."""
    if category not in ledger.categories:
        raise DomainError("Catégorie inconnue.")
    if days <= 0:
        raise DomainError("Le nombre de jours doit être positif.")
    daily, remaining = ledger.daily_budget(category), category_remaining(ledger)[category]
    return BasketLine(category, daily, remaining, days,
                      suggest_amount(daily, days, remaining) if to_pay is None else to_pay)


def critical_categories(ledger: Ledger, min_days: int = DEFAULT_CRITICAL_DAYS) -> list[str]:
    """Budgets (avec un coût par jour) dont le reste couvre moins de `min_days` jours : « budgets critiques »."""
    remaining = category_remaining(ledger)
    return [c for c in ledger.categories
            if ledger.daily_budget(c) > 0 and remaining[c] < ledger.daily_budget(c) * min_days]


def critical_basket(ledger: Ledger, days: int, min_days: int = DEFAULT_CRITICAL_DAYS) -> list[BasketLine]:
    """Bouton « Ajouter les budgets critiques » : une ligne suggérée par budget critique."""
    return [basket_line(ledger, c, days) for c in critical_categories(ledger, min_days)]


@dataclass(frozen=True)
class DepositPlan:
    transactions: tuple[Transaction, ...]
    rest: int                      # part non répartie, versée dans le budget par défaut (0 si tout est réparti)


def plan_deposit(day: dt.date, label: str, total: int, lines: Sequence[BasketLine], default_category: str,
                 known: Iterable[str]) -> DepositPlan:
    """Transforme le panier en dépôts. Le reste à répartir va dans `default_category`."""
    known = set(known)
    if total <= 0:
        raise DomainError("Montant invalide (entier positif attendu).")
    seen: set = set()
    amounts: dict[str, int] = {}
    for line in lines:
        if line.category not in known:
            raise DomainError(f"Catégorie inconnue : « {line.category} ».")
        if line.category in seen:
            raise DomainError(f"Le budget « {line.category} » est déjà dans la liste.")
        seen.add(line.category)
        if line.to_pay < 0:
            raise DomainError("Un montant à verser ne peut pas être négatif.")
        if line.to_pay:
            amounts[line.category] = line.to_pay
    spread = sum(amounts.values())
    if spread > total:
        raise DomainError(f"Les montants répartis dépassent le versement de {spread - total} Ar.")
    rest = total - spread
    if rest:
        if default_category not in known:
            raise DomainError("Choisissez le budget par défaut qui reçoit le reste.")
        amounts[default_category] = amounts.get(default_category, 0) + rest
    label = label.strip() or DEPOSIT_TITLE
    return DepositPlan(tuple(Transaction(day, c, Kind.DEPOSIT, label, a) for c, a in amounts.items()), rest)


# ---- écran 3 (transfert) --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TransferLine:
    source: str         # budget du portefeuille d'origine
    target: str         # budget du portefeuille destinataire
    amount: int


@dataclass(frozen=True)
class TransferPlan:
    outgoing: tuple[Transaction, ...]    # à enregistrer dans le portefeuille d'origine (dépenses, frais compris)
    incoming: tuple[Transaction, ...]    # à enregistrer dans le portefeuille destinataire (dépôts)
    rest: int                            # part non détaillée, prise sur / versée dans les budgets par défaut
    covers: tuple[Coverage, ...] = ()    # prélèvements complétés par d'autres budgets (à faire confirmer)


def plan_transfer(day: dt.date, amount: int, fee: int, available: int, source_wallet: str, target_wallet: str,
                  source_known: Iterable[str], target_known: Iterable[str], source_default: str,
                  target_default: str, lines: Sequence[TransferLine] = (),
                  fee_category: Optional[str] = None, remaining: Optional[Mapping[str, int]] = None,
                  cover_choices: Optional[Mapping[int, str]] = None) -> TransferPlan:
    """Transfert entre deux portefeuilles, avec frais payés par `fee_category` (budget par défaut si absent).

    Sans `lines` : tout passe par les budgets par défaut. Avec `lines` : chaque ligne sort d'un budget source et
    entre dans un budget destinataire ; ce qui n'est pas détaillé passe par les budgets par défaut.

    `remaining` (solde de chaque budget du portefeuille d'origine) active la règle de couverture : un budget qui ne
    contient pas assez ne devient pas négatif, le manque est pris sur d'autres budgets (voir `transfer_cover`) et
    signalé dans `covers`. Le budget récepteur reçoit toujours le montant complet. Sans `remaining`, aucun solde
    de budget n'est vérifié (seul le solde du portefeuille l'est). `cover_choices` : position de la demande ->
    budget complémentaire choisi par l'utilisateur à la place du choix automatique."""
    source_known, target_known = set(source_known), set(target_known)
    if source_wallet.casefold() == target_wallet.casefold():
        raise DomainError("Choisissez un portefeuille destinataire différent.")
    if amount <= 0:
        raise DomainError("Montant invalide (entier positif attendu).")
    if fee < 0:
        raise DomainError("Les frais ne peuvent pas être négatifs.")
    if amount + fee > available:
        raise DomainError(f"Solde insuffisant : il faut {amount + fee} Ar (frais compris), "
                          f"le portefeuille en contient {available}.")
    fee_category = fee_category or source_default
    for category in {source_default, fee_category}:
        if category not in source_known:
            raise DomainError(f"Catégorie inconnue dans {source_wallet} : « {category} ».")
    if target_default not in target_known:
        raise DomainError(f"Catégorie inconnue dans {target_wallet} : « {target_default} ».")
    spread = 0
    for line in lines:
        if line.amount <= 0:
            raise DomainError("Le montant d'une ligne doit être positif.")
        if line.source not in source_known:
            raise DomainError(f"Catégorie inconnue dans {source_wallet} : « {line.source} ».")
        if line.target not in target_known:
            raise DomainError(f"Catégorie inconnue dans {target_wallet} : « {line.target} ».")
        spread += line.amount
    if spread > amount:
        raise DomainError(f"Les lignes dépassent le montant à transférer de {spread - amount} Ar.")
    rest = amount - spread
    out_label, in_label = f"{TRANSFER_OUT_PREFIX}{target_wallet}", f"{TRANSFER_IN_PREFIX}{source_wallet}"
    demands = [(line.source, line.amount, out_label) for line in lines]          # (budget, montant, libellé)
    demands += [(source_default, rest, out_label)] if rest else []
    demands += [(fee_category, fee, f"{FEE_PREFIX}{target_wallet}")] if fee else []
    pairs = [(category, value) for category, value, _label in demands]
    coverages = (cover(pairs, remaining, cover_choices) if remaining is not None
                 else [Coverage(category, value, value) for category, value in pairs])
    outgoing = [Transaction(day, d.category, Kind.EXPENSE, label, d.amount)       # une sortie par prélèvement
                for coverage, (_c, _v, label) in zip(coverages, demands) for d in coverage.draws]
    incoming = [Transaction(day, line.target, Kind.DEPOSIT, in_label, line.amount) for line in lines]
    if rest:
        incoming.append(Transaction(day, target_default, Kind.DEPOSIT, in_label, rest))
    return TransferPlan(tuple(outgoing), tuple(incoming), rest, tuple(c for c in coverages if c.needs_cover))


# ---- écran 4 : brouillon, récapitulatif et vérification du solde ----------------------------------------------
def remove_pending(pending: Sequence[Transaction], indexes: Iterable[int]) -> tuple[Transaction, ...]:
    """Brouillon sans les lignes aux positions données (« Supprimer »)."""
    gone = set(indexes)
    if any(not 0 <= i < len(pending) for i in gone):
        raise DomainError("Ligne du brouillon introuvable.")
    return tuple(t for i, t in enumerate(pending) if i not in gone)


def replace_pending(pending: Sequence[Transaction], index: int, new: Transaction) -> tuple[Transaction, ...]:
    """Brouillon avec la ligne `index` remplacée (« Modifier »)."""
    if not 0 <= index < len(pending):
        raise DomainError("Ligne du brouillon introuvable.")
    return tuple(new if i == index else t for i, t in enumerate(pending))


@dataclass(frozen=True)
class BalanceCheck:
    computed: int                  # solde actuel + brouillon
    real: Optional[int]            # argent compté (None tant que non saisi)

    @property
    def gap(self) -> Optional[int]:
        """Écart = réel − calculé : négatif = il manque de l'argent."""
        return None if self.real is None else self.real - self.computed

    @property
    def matches(self) -> bool:
        return self.gap == 0


def check_balance(current_balance: int, pending: Iterable[Transaction], real: Optional[int]) -> BalanceCheck:
    """« Vérification du solde » : solde calculé avec la liste en attente, comparé à l'argent réellement compté."""
    return BalanceCheck(current_balance + sum(t.signed_amount for t in pending), real)


def adjustment(day: dt.date, check: BalanceCheck, category: str, known: Iterable[str]) -> Transaction:
    """« Créer un ajustement » : la transaction qui ramène le solde calculé au solde réel."""
    if check.gap is None:
        raise DomainError("Saisissez d'abord le solde réel.")
    if check.gap == 0:
        raise DomainError("Aucun écart à ajuster.")
    if category not in set(known):
        raise DomainError("Choisissez une catégorie dans la liste.")
    kind = Kind.DEPOSIT if check.gap > 0 else Kind.EXPENSE
    return Transaction(day, category, kind, "Ajustement de solde", abs(check.gap))
