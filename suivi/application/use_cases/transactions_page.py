from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
from typing import Mapping, Optional

from ...domain.model.errors import DomainError
from ...domain.model.period import Period
from ...domain.model.transaction import Kind, Transaction
from ...domain.services import transaction_ops as ops
from ...domain.services.balances import BalanceCalculator
from ...domain.services.transaction_ops import BalanceCheck, BasketLine, Operation, TransferLine
from ..dto import PageSummary, PendingLine
from ..errors import CoverNeeded, StorageError
from ..events import Event, EventEmitter
from ..ports.inbound import ManageLabelSuggestions, ManageTransactionsPage, ManageWallets
from ..ports.outbound import Clock, LedgerRepository
from ..session import LedgerSession

DEFAULT_BUDGET = "Budget par défaut"


class TransactionsPageUseCase(ManageTransactionsPage):
    """Page « Transactions » : le brouillon vit ici (en mémoire, un par portefeuille) jusqu'à `commit`.

    `commit` écrit d'abord les AUTRES portefeuilles (transferts), puis le portefeuille actif ; si une écriture
    échoue, les portefeuilles déjà écrits sont remis dans leur état d'origine."""

    def __init__(self, session: LedgerSession, wallets: ManageWallets, ledgers: LedgerRepository,
                 balances: BalanceCalculator, clock: Clock, events: EventEmitter,
                 labels: Optional[ManageLabelSuggestions] = None):
        self._session = session
        self._wallets = wallets
        self._ledgers = ledgers
        self._balances = balances
        self._clock = clock
        self._events = events
        self._drafts: dict[str, list[PendingLine]] = {}      # emplacement du portefeuille -> brouillon
        self._groups = itertools.count(1)
        self._labels = labels
        self._typed: dict[str, set[int]] = {}   # emplacement -> groupes saisis par l'utilisateur (dépense, versement)

    # ---- lecture -------------------------------------------------------------------------------------------
    def summary(self) -> PageSummary:
        ledger, today = self._session.ledger, self._clock.today()
        flow = ops.month_flow(ledger, today.year, today.month)
        return PageSummary(self._wallets.active_name(), self._balances.total(ledger), flow.entries, flow.exits,
                           today)

    def categories(self) -> list[str]:
        return self._session.ledger.categories

    def default_budget(self) -> str:
        return DEFAULT_BUDGET

    def destinations(self) -> list[str]:
        active = self._wallets.active_name()
        return [name for name in self._wallets.names() if name != active]

    def history(self, kind: Optional[Kind] = None, category: Optional[str] = None,
                start: Optional[dt.date] = None, end: Optional[dt.date] = None,
                text: str = "") -> list[Operation]:
        period = None
        if start or end:
            period = Period(start or dt.date.min, end or dt.date.max)
        rows = ops.history(self._session.ledger, kind, category, period, text)
        return ops.group_operations(rows)

    # ---- panier ---------------------------------------------------------------------------------------------
    def basket_line(self, category: str, days: int, to_pay: Optional[int] = None) -> BasketLine:
        return ops.basket_line(self._session.ledger, category, days, to_pay)

    def critical_basket(self, days: int) -> list[BasketLine]:
        return ops.critical_basket(self._session.ledger, days)

    def destination_budgets(self, wallet: str) -> list[str]:
        other = self._other_ledger(wallet)
        return [DEFAULT_BUDGET] + [c for c in other.categories if c != DEFAULT_BUDGET]

    def transfer_line(self, wallet: str, category: str, amount: Optional[int] = None,
                      target: Optional[str] = None) -> TransferLine:
        """Sans `target`, le budget récepteur porte le même nom que la source s'il existe dans l'autre portefeuille,
        sinon c'est le budget par défaut. Sans montant : tout le reste du budget source."""
        remaining = ops.category_remaining(self._session.ledger)
        if category not in remaining:
            raise DomainError("Catégorie inconnue.")
        if amount is None:
            amount = remaining[category]
            if amount <= 0:
                raise DomainError(f"Le budget « {category} » est vide : saisissez un montant.")
        other = self._other_ledger(wallet)
        if target is None:
            target = category if category in other.categories else DEFAULT_BUDGET
        elif target != DEFAULT_BUDGET and target not in other.categories:
            raise DomainError(f"Le budget « {target} » n'existe pas dans le portefeuille « {wallet} ».")
        return TransferLine(category, target, amount)

    def remove_saved(self, ids: list[int]) -> None:
        if not ids:
            raise DomainError("Sélectionnez d'abord une opération.")
        self._session.apply(lambda ledger: ledger.remove_transactions(ids))

    # ---- brouillon ------------------------------------------------------------------------------------------
    def _draft(self) -> list[PendingLine]:
        return self._drafts.setdefault(self._session.location, [])

    def pending(self) -> list[PendingLine]:
        return list(self._draft())

    def _add(self, transactions, wallet: str = "") -> int:
        group = next(self._groups)
        self._draft().extend(PendingLine(group, wallet, t) for t in transactions)
        return group

    def _known(self) -> list[str]:
        return self._session.ledger.categories + [DEFAULT_BUDGET]

    def add_expense(self, day: dt.date, category: str, label: str, amount: int) -> None:
        group = self._add([ops.new_expense(day, category, label, amount, self._known())])
        self._typed.setdefault(self._session.location, set()).add(group)

    def add_deposit(self, day: dt.date, label: str, total: int, lines: list[BasketLine]) -> int:
        plan = ops.plan_deposit(day, label, total, lines, DEFAULT_BUDGET, self._known())
        group = self._add(plan.transactions)
        self._typed.setdefault(self._session.location, set()).add(group)
        return plan.rest

    def _remaining(self) -> dict[str, int]:
        """Solde de chaque budget du portefeuille actif, brouillon compris (les lignes des autres portefeuilles
        n'y comptent pas)."""
        remaining = ops.budget_balances(self._session.ledger, DEFAULT_BUDGET)
        for line in self._draft():
            if not line.wallet:
                t = line.transaction
                remaining[t.category] = remaining.get(t.category, 0) + t.signed_amount
        return remaining

    def add_transfer(self, day: dt.date, amount: int, fee: int, wallet: str, lines: list[TransferLine],
                     fee_category: Optional[str] = None, confirm_cover: bool = False,
                     cover_choices: Optional[Mapping[int, str]] = None) -> int:
        target = self._other_ledger(wallet)
        source = self._session.ledger
        available = self._balances.total(source) + sum(
            l.transaction.signed_amount for l in self._draft() if not l.wallet)
        plan = ops.plan_transfer(day, amount, fee, available, self._wallets.active_name(), wallet,
                                 self._known(), target.categories + [DEFAULT_BUDGET], DEFAULT_BUDGET,
                                 DEFAULT_BUDGET, lines, fee_category, self._remaining(), cover_choices)
        if plan.covers and not confirm_cover:
            raise CoverNeeded(plan.covers)
        group = next(self._groups)
        self._draft().extend([PendingLine(group, "", t) for t in plan.outgoing]
                             + [PendingLine(group, wallet, t) for t in plan.incoming])
        return plan.rest

    def _other_ledger(self, wallet: str):
        for summary in self._wallets.summaries():
            if summary.name == wallet and not summary.active:
                if summary.transaction_count is None:
                    raise DomainError(f"Le portefeuille « {wallet} » est introuvable ou illisible.")
                return self._ledgers.load(summary.location)
        raise DomainError("Choisissez un portefeuille destinataire.")

    def change_pending_amount(self, index: int, amount: int) -> None:
        draft = self._draft()
        if not 0 <= index < len(draft):
            raise DomainError("Ligne du brouillon introuvable.")
        if amount <= 0:
            raise DomainError("Montant invalide (entier positif attendu).")
        line = draft[index]
        if sum(1 for other in draft if other.group == line.group) > 1:
            raise DomainError("Cette ligne fait partie d'une opération en plusieurs lignes (versement réparti, "
                              "transfert) : supprimez-la puis recréez l'opération.")
        replaced = ops.replace_pending([l.transaction for l in draft], index,
                                       dataclasses.replace(line.transaction, amount=int(amount)))
        draft[index] = dataclasses.replace(line, transaction=replaced[index])

    def remove_pending(self, indexes: list[int]) -> None:
        draft = self._draft()
        ops.remove_pending([l.transaction for l in draft], indexes)     # valide les positions
        groups = {draft[i].group for i in indexes}
        draft[:] = [l for l in draft if l.group not in groups]

    # ---- vérification et enregistrement ------------------------------------------------------------------
    def check_balance(self, real: Optional[int]) -> BalanceCheck:
        own = [l.transaction for l in self._draft() if not l.wallet]
        return ops.check_balance(self._balances.total(self._session.ledger), own, real)

    def add_adjustment(self, real: Optional[int]) -> None:
        self._add([ops.adjustment(self._clock.today(), self.check_balance(real), DEFAULT_BUDGET, self._known())])

    def commit(self) -> int:
        lines = self.pending()
        if not lines:
            raise DomainError("La liste est vide : rien à enregistrer.")
        own = [l.transaction for l in lines if not l.wallet]
        foreign: dict[str, list[Transaction]] = {}
        for l in lines:
            if l.wallet:
                foreign.setdefault(l.wallet, []).append(l.transaction)
        summaries = {s.name: s for s in self._wallets.summaries()}
        plans = []
        for name, transactions in foreign.items():
            target = summaries.get(name)
            if target is None or target.transaction_count is None:
                raise DomainError(f"Le portefeuille « {name} » est introuvable ou illisible.")
            original = self._ledgers.load(target.location)
            updated = original.copy()
            updated.merge(transactions)
            plans.append((target.location, original, updated))
        saved: list = []
        try:
            for location, original, updated in plans:
                self._ledgers.save(location, updated)
                saved.append((location, original))
            if own:
                self._session.apply(lambda ledger: ledger.merge(own))
        except Exception:
            for location, original in saved:          # on remet les autres portefeuilles comme avant
                try:
                    self._ledgers.save(location, original)
                except StorageError:
                    pass
            raise
        self._drafts[self._session.location] = []
        self._remember_labels(lines)
        if plans:
            self._events.emit(Event.CATALOG_CHANGED)   # l'onglet Portefeuilles recompte les transactions
        return len(lines)

    def _remember_labels(self, lines: list[PendingLine]) -> None:
        """Après l'enregistrement : mémorise (libellé, montant) de ce que l'utilisateur a saisi, pour l'autocomplétion.
        Les transferts et les ajustements de solde (libellés automatiques) n'en font pas partie. Un versement réparti
        sur plusieurs budgets compte pour son montant total. Cette mémoire ne doit jamais empêcher un enregistrement :
        si elle est inaccessible, on continue."""
        typed = self._typed.pop(self._session.location, set())
        if self._labels is None or not typed:
            return
        groups: dict[int, list[Transaction]] = {}
        for line in lines:
            if line.group in typed and not line.wallet:
                groups.setdefault(line.group, []).append(line.transaction)
        for transactions in groups.values():
            first = transactions[0]
            try:
                self._labels.remember(first.kind, first.label, sum(t.amount for t in transactions))
            except StorageError:
                return
