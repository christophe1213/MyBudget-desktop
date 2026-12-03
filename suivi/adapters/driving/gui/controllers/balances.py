from __future__ import annotations

import datetime as dt
from typing import Optional

from .....application.ports.inbound import EventSource, QueryBalances
from ..contract.dto import ALL, Row
from ..contract.interfaces import (BalanceListener, BalanceView, CategoryDetailListener, CategoryDetailView,
                                   Dialogs)
from ..formatting import format_ar, format_date
from ..parsing import InvalidInput, parse_date
from .base import Controller


class BalanceController(Controller, BalanceListener):
    """Onglet « Solde par date », filtrable sur une période (Du / Au).

    Tant que l'utilisateur n'a pas touché au filtre, la période suit toutes les dates du portefeuille. Le solde de fin
    de journée est toujours celui du livre entier : filtrer ne change que les jours affichés."""

    def __init__(self, events: EventSource, dialogs: Dialogs, view: BalanceView, balances: QueryBalances):
        super().__init__(events, dialogs)
        self._view = view
        self._balances = balances
        self._filtering = False
        view.set_listener(self)

    def refresh(self) -> None:
        days = self._balances.balance_by_date()
        if days and not self._filtering:
            self._view.set_period(format_date(days[0].date), format_date(days[-1].date))
        self._show(days)

    def on_filter_changed(self) -> None:
        self._filtering = True
        self._show(self._balances.balance_by_date())

    def on_filter_reset(self) -> None:
        self._filtering = False
        self.refresh()

    def _show(self, days) -> None:
        if not days:
            self._view.show_rows([])
            self._view.show_totals("")
            return
        with self.guard("Période invalide"):
            start, end = (parse_date(text) for text in self._view.get_period())
            if start > end:
                raise InvalidInput("La date de début doit être avant la date de fin.")
            shown = [d for d in days if start <= d.date <= end]
            self._view.show_rows([
                Row(str(i), (format_date(r.date), format_ar(r.deposits), format_ar(r.expenses), format_ar(r.balance)))
                for i, r in enumerate(shown)])
            self._view.show_totals(
                f"{len(shown)} jour(s) affiché(s) sur {len(days)} · Dépôts {format_ar(sum(d.deposits for d in shown))}"
                f" · Dépenses {format_ar(sum(d.expenses for d in shown))}")


class CategoryDetailController(Controller, CategoryDetailListener):
    """Onglet « Détail par catégorie » : dépôts, dépenses et solde par date et par catégorie."""

    def __init__(self, events: EventSource, dialogs: Dialogs, view: CategoryDetailView,
                 balances: QueryBalances):
        super().__init__(events, dialogs)
        self._view = view
        self._balances = balances
        view.set_listener(self)

    def refresh(self) -> None:
        categories = self._balances.categories()
        dates = [format_date(d) for d in self._balances.transaction_dates()]
        category, date = self._view.get_filters()
        if category not in [ALL] + categories:
            category = ALL
        if date not in [ALL] + dates:
            date = ALL
        self._view.set_filter_options([ALL] + categories, [ALL] + dates)
        self._view.set_filters(category, date)
        self._show(category, date)

    def on_filter_changed(self) -> None:
        self._show(*self._view.get_filters())

    def on_filter_reset(self) -> None:
        self._view.set_filters(ALL, ALL)
        self._view.set_period("", "")
        self._show(ALL, ALL)

    def _period(self) -> tuple[Optional[dt.date], Optional[dt.date]]:
        """Les dates « Du » et « Au » (None = pas de limite de ce côté) ; lève InvalidInput si elles sont illisibles
        ou à l'envers."""
        start, end = (parse_date(text) if text.strip() else None for text in self._view.get_period())
        if start is not None and end is not None and start > end:
            raise InvalidInput("La date de début doit être avant la date de fin.")
        return start, end

    def _show(self, category: str, date: str) -> None:
        """Les filtres se cumulent : catégorie, jour précis et période (bornes incluses). Le solde cumulé de chaque
        ligne est celui de la catégorie sur tout son historique : filtrer ne change que les lignes affichées."""
        with self.guard("Période invalide"):
            start, end = self._period()
            details = self._balances.category_balances()
            if category != ALL:
                details = [r for r in details if r.category == category]
            if date != ALL:
                details = [r for r in details if format_date(r.date) == date]
            if start is not None:
                details = [r for r in details if r.date >= start]
            if end is not None:
                details = [r for r in details if r.date <= end]
            self._view.show_rows([
                Row(str(i), (format_date(r.date), r.category, format_ar(r.deposits), format_ar(r.expenses),
                             format_ar(r.net), format_ar(r.balance)))
                for i, r in enumerate(details)])
            self._view.show_totals(
                f"Total affiché — dépôts : {format_ar(sum(r.deposits for r in details))}   "
                f"dépenses : {format_ar(sum(r.expenses for r in details))}   "
                f"net : {format_ar(sum(r.net for r in details))}")
