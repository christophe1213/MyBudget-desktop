"""Transfert depuis l'onglet Budget : un autre portefeuille finance les dépôts du budget calculé.

Chaque ligne dit « ce budget du portefeuille ouvert est alimenté par ce budget du portefeuille source » ; l'argent
sort du budget source (dépense) et entre dans le budget du portefeuille ouvert (dépôt) ; mêmes règles que le
transfert de la page « Transactions » (`transaction_ops.plan_transfer`).
"""
from __future__ import annotations

import datetime as dt
from typing import Mapping, Optional

from ...domain.model.errors import DomainError
from ...domain.services import transaction_ops as ops
from ...domain.services.balances import BalanceCalculator
from ...domain.services.transaction_ops import TransferLine
from ..errors import CoverNeeded, StorageError
from ..events import Event, EventEmitter
from ..ports.inbound import ManageWallets, TransferBudgets
from ..ports.outbound import LedgerRepository
from ..session import LedgerSession
from .transactions_page import DEFAULT_BUDGET


class BudgetTransferUseCase(TransferBudgets):
    def __init__(self, session: LedgerSession, wallets: ManageWallets, ledgers: LedgerRepository,
                 balances: BalanceCalculator, events: EventEmitter):
        self._session = session
        self._wallets = wallets
        self._ledgers = ledgers
        self._balances = balances
        self._events = events

    def sources(self) -> list[str]:
        active = self._wallets.active_name()
        return [name for name in self._wallets.names() if name != active]

    def default_source_budget(self) -> str:
        return DEFAULT_BUDGET

    def _source(self, wallet: str):
        for summary in self._wallets.summaries():
            if summary.name == wallet and not summary.active:
                if summary.transaction_count is None:
                    raise DomainError(f"Le portefeuille « {wallet} » est introuvable ou illisible.")
                return summary, self._ledgers.load(summary.location)
        raise DomainError("Choisissez un autre portefeuille comme source du transfert.")

    def source_budgets(self, wallet: str) -> list[str]:
        _summary, ledger = self._source(wallet)
        return [DEFAULT_BUDGET] + [c for c in ledger.categories if c != DEFAULT_BUDGET]

    def transfer(self, day: dt.date, wallet: str, lines: list[tuple[str, str, int]], fee: int = 0,
                 fee_budget: Optional[str] = None, confirm_cover: bool = False,
                 cover_choices: Optional[Mapping[int, str]] = None) -> int:
        if not lines:
            raise DomainError("Aucun budget à transférer.")
        summary, source = self._source(wallet)
        own = self._session.ledger
        transfer_lines = [TransferLine(source=src, target=target, amount=amount) for target, src, amount in lines]
        total = sum(line.amount for line in transfer_lines)
        plan = ops.plan_transfer(day, total, fee, self._balances.total(source), wallet, self._wallets.active_name(),
                                 source.categories + [DEFAULT_BUDGET], own.categories + [DEFAULT_BUDGET],
                                 DEFAULT_BUDGET, DEFAULT_BUDGET, transfer_lines, fee_budget or None,
                                 ops.budget_balances(source, DEFAULT_BUDGET), cover_choices)
        if plan.covers and not confirm_cover:
            raise CoverNeeded(plan.covers)
        updated = source.copy()
        updated.merge(plan.outgoing)
        self._ledgers.save(summary.location, updated)          # d'abord l'autre portefeuille
        try:
            self._session.apply(lambda ledger: ledger.merge(plan.incoming))
        except Exception:
            try:
                self._ledgers.save(summary.location, source)    # échec : on remet le portefeuille source comme avant
            except StorageError:
                pass
            raise
        self._events.emit(Event.CATALOG_CHANGED)               # l'onglet Portefeuilles recompte les transactions
        return total
