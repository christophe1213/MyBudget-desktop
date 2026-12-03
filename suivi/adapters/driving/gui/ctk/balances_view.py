"""Pages « Solde par date » et « Détail par catégorie »."""
from __future__ import annotations

from typing import Optional, Sequence

import customtkinter as ctk

from ..contract.dto import Row
from ..contract.interfaces import BalanceListener, BalanceView, CategoryDetailListener, CategoryDetailView
from . import theme as t
from .widgets import Column, Table, button, call, card, combo, date_entry, field, label, tinted


class CtkBalanceView(BalanceView):
    def __init__(self, parent):
        self._listener: Optional[BalanceListener] = None
        self._start = ctk.StringVar()
        self._end = ctk.StringVar()

        filters = card(parent)
        filters.pack(fill="x", pady=(0, 14))
        row = ctk.CTkFrame(filters, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=16)
        for caption, variable in (("Du", self._start), ("Au", self._end)):
            column = field(row, caption)
            column.pack(side="left", padx=(0, 16))
            date_entry(column, variable, 150, on_change=lambda: call(self._get, "on_filter_changed")).pack(anchor="w")
        button(row, "Tout afficher", lambda: call(self._get, "on_filter_reset"), "secondary", 140).pack(
            side="left", pady=(22, 0))

        self._table = Table(parent, [Column("date", "Date", 140), Column("deposits", "Dépôts", 160, "e"),
                                     Column("expenses", "Dépenses", 160, "e"),
                                     Column("balance", "Solde fin de journée", 200, "e")])
        box = tinted(parent)
        box.pack(fill="x", pady=(12, 0))
        self._totals = label(box, "", "strong", color=t.GREEN)
        self._totals.pack(anchor="w", padx=16, pady=10)

    def _get(self):
        return self._listener

    def set_listener(self, listener: BalanceListener) -> None:
        self._listener = listener

    def get_period(self) -> tuple[str, str]:
        return self._start.get(), self._end.get()

    def set_period(self, start: str, end: str) -> None:
        self._start.set(start)
        self._end.set(end)

    def show_rows(self, rows: Sequence[Row]) -> None:
        self._table.show(rows)

    def show_totals(self, text: str) -> None:
        self._totals.configure(text=text)


class CtkCategoryDetailView(CategoryDetailView):
    def __init__(self, parent):
        self._listener: Optional[CategoryDetailListener] = None
        self._category = ctk.StringVar()
        self._date = ctk.StringVar()
        self._start = ctk.StringVar()
        self._end = ctk.StringVar()

        filters = card(parent)
        filters.pack(fill="x", pady=(0, 14))
        row = ctk.CTkFrame(filters, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=16)
        column = field(row, "Catégorie")
        column.pack(side="left", padx=(0, 16))
        self._category_combo = combo(column, self._category, 190, lambda _c: call(self._get, "on_filter_changed"))
        self._category_combo.pack(anchor="w")
        column = field(row, "Jour précis")
        column.pack(side="left", padx=(0, 16))
        self._date_combo = combo(column, self._date, 140, lambda _c: call(self._get, "on_filter_changed"))
        self._date_combo.pack(anchor="w")
        for caption, variable in (("Du", self._start), ("Au", self._end)):
            column = field(row, caption)
            column.pack(side="left", padx=(0, 16))
            date_entry(column, variable, 140, allow_empty=True,
                       on_change=lambda: call(self._get, "on_filter_changed")).pack(anchor="w")
        button(row, "Tout afficher", lambda: call(self._get, "on_filter_reset"), "secondary", 130).pack(
            side="left", pady=(22, 0))

        self._table = Table(parent, [Column("date", "Date", 120), Column("category", "Catégorie", 160),
                                     Column("deposits", "Dépôts", 130, "e"), Column("expenses", "Dépenses", 130, "e"),
                                     Column("net", "Net", 130, "e"),
                                     Column("balance", "Solde cumulé catégorie", 190, "e")])
        box = tinted(parent)
        box.pack(fill="x", pady=(12, 0))
        self._totals = label(box, "", "strong", color=t.GREEN)
        self._totals.pack(anchor="w", padx=16, pady=10)

    def _get(self):
        return self._listener

    def set_listener(self, listener: CategoryDetailListener) -> None:
        self._listener = listener

    def set_filter_options(self, categories: Sequence[str], dates: Sequence[str]) -> None:
        self._category_combo.configure(values=list(categories))
        self._date_combo.configure(values=list(dates))

    def get_filters(self) -> tuple[str, str]:
        return self._category.get(), self._date.get()

    def set_filters(self, category: str, date: str) -> None:
        self._category.set(category)
        self._date.set(date)

    def get_period(self) -> tuple[str, str]:
        return self._start.get(), self._end.get()

    def set_period(self, start: str, end: str) -> None:
        self._start.set(start)
        self._end.set(end)

    def show_rows(self, rows: Sequence[Row]) -> None:
        self._table.show(rows)

    def show_totals(self, text: str) -> None:
        self._totals.configure(text=text)
