"""Page « Budget » : budget par catégorie sur une période, ajustable, puis dépôts."""
from __future__ import annotations

from typing import Optional, Sequence

import customtkinter as ctk

from ..contract.dto import Row
from ..contract.interfaces import BudgetListener, BudgetView
from .widgets import Column, Table, button, call, card, combo, date_entry, entry, field, label, tinted


class CtkBudgetView(BudgetView):
    def __init__(self, parent):
        self._listener: Optional[BudgetListener] = None
        self._start = ctk.StringVar()
        self._end = ctk.StringVar()
        self._source = ctk.StringVar()
        self._fee = ctk.StringVar()
        self._fee_budget = ctk.StringVar()

        parent = ctk.CTkScrollableFrame(parent, fg_color="transparent", corner_radius=0)   # la page défile : le
        parent.pack(fill="both", expand=True)                                              # transfert est tout en bas

        top = card(parent)
        top.pack(fill="x")
        row = ctk.CTkFrame(top, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=16)
        for caption, var in (("Du (JJ/MM/AAAA)", self._start), ("Au (inclus)", self._end)):
            column = field(row, caption)
            column.pack(side="left", padx=(0, 14))
            date_entry(column, var, 150).pack(anchor="w")
        button(row, "Calculer les suggestions", lambda: call(self._get, "on_calculate"), "primary", 200).pack(
            side="left", pady=(22, 0))

        box = tinted(parent)
        box.pack(fill="x", pady=14)
        self._summary = label(box, "", "kpi", wraplength=1000)
        self._summary.pack(anchor="w", padx=16, pady=12)
        self._table = Table(parent, [Column("category", "Catégorie", 170), Column("daily", "Budget / jour", 130, "e"),
                                     Column("need", "Budget de la période", 170, "e"),
                                     Column("balance", "Solde disponible", 150, "e"),
                                     Column("suggestion", "Suggestion", 130, "e"),
                                     Column("retained", "Montant retenu", 140, "e")])
        self._table.on_double_click(self._double_click)

        buttons = ctk.CTkFrame(parent, fg_color="transparent")
        buttons.pack(fill="x", pady=(12, 0))
        button(buttons, "Ajuster le montant retenu…", lambda: call(self._get, "on_adjust_retained"),
               "secondary").pack(side="left")
        button(buttons, "Modifier le budget / jour…", lambda: call(self._get, "on_change_daily"),
               "secondary").pack(side="left", padx=10)
        button(buttons, "Valider et créer les dépôts", lambda: call(self._get, "on_validate"), "primary").pack(
            side="right")
        label(parent, "Suggestion = budget par jour × nombre de jours − solde disponible de la catégorie avant "
                      "la date de début (jamais négative). Double-clic sur une ligne pour ajuster le montant "
                      "retenu ; 0 = aucun dépôt. Les dépôts sont datés du premier jour de la période.",
              "muted", wraplength=1000).pack(anchor="w", pady=(10, 0))

        # ---- transfert : un autre portefeuille finance les montants retenus
        box = card(parent)
        box.pack(fill="x", pady=(18, 0))
        label(box, "Transférer depuis un autre portefeuille", "heading").pack(anchor="w", padx=20, pady=(14, 4))
        label(box, "Au lieu de créer des dépôts « de nulle part », un autre portefeuille donne l'argent : chaque budget "
                   "est alimenté par un budget du portefeuille source.", "muted", wraplength=950).pack(
            anchor="w", padx=20)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(10, 0))
        holder = field(row, "Portefeuille source")
        holder.pack(side="left")
        self._source_combo = combo(holder, self._source, 260)
        self._source_combo.pack(anchor="w")
        self._source.trace_add("write", lambda *_: call(self._get, "on_transfer_source_changed"))
        inner = ctk.CTkFrame(box, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=(12, 0))
        self._transfer_table = Table(inner, [Column("budget", "Budget", 200),
                                             Column("amount", "Montant à transférer", 190, "e"),
                                             Column("source", "Budget source", 280)], height=4)
        fees = ctk.CTkFrame(box, fg_color="transparent")
        fees.pack(fill="x", padx=20, pady=(10, 0))
        holder = field(fees, "Frais (Ar), vide = sans frais")
        holder.pack(side="left", padx=(0, 14))
        entry(holder, self._fee, 150).pack(anchor="w")
        holder = field(fees, "Budget qui paie les frais")
        holder.pack(side="left")
        self._fee_combo = combo(holder, self._fee_budget, 260)
        self._fee_combo.pack(anchor="w")
        actions = ctk.CTkFrame(box, fg_color="transparent")
        actions.pack(fill="x", padx=20, pady=(10, 0))
        button(actions, "Changer le budget source…", lambda: call(self._get, "on_change_source_budget"),
               "secondary", 230).pack(side="left")
        button(actions, "Transférer", lambda: call(self._get, "on_transfer"), "primary", 170).pack(side="right")
        self._transfer_notice = label(box, "", "muted", wraplength=950)
        self._transfer_notice.pack(anchor="w", padx=20, pady=(8, 16))

    def _get(self):
        return self._listener

    def _double_click(self) -> None:
        if self._table.selected_id() is not None:
            call(self._get, "on_adjust_retained", False)

    def set_listener(self, listener: BudgetListener) -> None:
        self._listener = listener

    def get_period(self) -> tuple[str, str]:
        return self._start.get(), self._end.get()

    def set_period(self, start: str, end: str) -> None:
        self._start.set(start)
        self._end.set(end)

    def show_proposal(self, summary_text: str, rows: Sequence[Row], selected_id: Optional[str] = None) -> None:
        self._summary.configure(text=summary_text)
        self._table.show(rows, selected_id)

    def clear_proposal(self, message: str) -> None:
        self._summary.configure(text=message)
        self._table.show([])

    def get_selected_id(self) -> Optional[str]:
        return self._table.selected_id()

    def set_transfer_sources(self, names: Sequence[str], selected: str) -> None:
        names = list(names)
        self._source_combo.configure(values=names)
        self._source.set(selected if selected in names else (names[0] if names else ""))

    def get_transfer_source(self) -> str:
        return self._source.get()

    def show_transfer(self, rows: Sequence[Row], notice: str) -> None:
        self._transfer_table.show(rows)
        self._transfer_notice.configure(text=notice)

    def get_transfer_selection(self) -> list[str]:
        return self._transfer_table.selected_ids()

    def set_transfer_fee_budgets(self, names: Sequence[str], selected: str) -> None:
        names = list(names)
        self._fee_combo.configure(values=names)
        if self._fee_budget.get() not in names:
            self._fee_budget.set(selected if selected in names else (names[0] if names else ""))

    def get_transfer_fee(self) -> tuple[str, str]:
        return self._fee.get(), self._fee_budget.get()

    def clear_transfer_fee(self) -> None:
        self._fee.set("")
