from __future__ import annotations

from typing import Optional

from .....application.errors import CoverNeeded
from .....application.ports.inbound import EventSource, ManageCategories, PlanBudgets, TransferBudgets
from .....domain.model.errors import DomainError
from .....domain.model.period import Period
from .....domain.services.budget import BudgetLine
from ..contract.dto import Row
from ..contract.interfaces import BudgetListener, BudgetView, Dialogs
from ..formatting import format_ar, format_date
from ..parsing import InvalidInput, parse_date, parse_non_negative_int
from .base import Controller

_PLACEHOLDER = "Choisissez la période puis cliquez sur « Calculer les suggestions »."


class BudgetController(Controller, BudgetListener):
    """Onglet « Budget » : suggestion = budget/jour x nb de jours - solde de la catégorie,
    montant retenu ajustable, puis création d'un dépôt par catégorie, OU transfert depuis un autre portefeuille
    (chaque budget a un budget source dans ce portefeuille, par défaut son budget par défaut, modifiable)."""

    def __init__(self, events: EventSource, dialogs: Dialogs, view: BudgetView, budgets: PlanBudgets,
                 categories: ManageCategories, transfers: TransferBudgets):
        super().__init__(events, dialogs)
        self._view = view
        self._budgets = budgets
        self._categories = categories
        self._transfers = transfers
        self._transfer_wallet = ""
        self._source_budgets: dict[str, str] = {}      # budget de ce portefeuille -> budget du portefeuille source
        self._lines: list[BudgetLine] = []
        self._retained: dict[str, int] = {}
        self._period: Optional[Period] = None
        self._period_ready = False
        view.set_listener(self)

    # ---- cycle de vie -------------------------------------------------------------------------
    def reset(self) -> None:
        self._period_ready = False
        self._transfer_wallet = ""
        self._source_budgets = {}

    def refresh(self) -> None:
        if not self._period_ready:
            period = self._budgets.default_period()
            self._view.set_period(format_date(period.start), format_date(period.end))
            self._period_ready = True
        self._clear()
        self._show_sources()

    def on_catalog_changed(self) -> None:
        self._show_sources()

    def on_budgets_changed(self) -> None:
        self._clear()  # un budget par jour a changé : les suggestions sont périmées

    def _clear(self) -> None:
        self._lines, self._retained, self._period = [], {}, None
        self._view.clear_proposal(_PLACEHOLDER)
        self._show_transfer()

    # ---- actions ---------------------------------------------------------------------------------
    def on_calculate(self) -> None:
        self._calculate()

    def _calculate(self, keep: Optional[dict] = None) -> None:
        with self.guard("Budget"):
            start, end = (parse_date(t) for t in self._view.get_period())
            period = Period(start, end)
            lines = self._budgets.propose(period)
            if not lines:
                self._dialogs.info("Budget", "Ajoutez d'abord des catégories (onglet « Catégories »).")
                return
            keep = keep or {}
            self._lines, self._period = lines, period
            self._retained = {line.category: keep.get(line.category, line.suggestion) for line in lines}
            self._show()

    def _show(self, selected_id: Optional[str] = None) -> None:
        period = self._period
        rows = [Row(str(i), (line.category, format_ar(line.daily), format_ar(line.needed),
                             format_ar(line.balance), format_ar(line.suggestion),
                             format_ar(self._retained[line.category])))
                for i, line in enumerate(self._lines)]
        text = (f"Période : {format_date(period.start)} au {format_date(period.end)} ({period.days} jours)\n"
                f"Total des suggestions : {format_ar(sum(line.suggestion for line in self._lines))}      "
                f"Total retenu : {format_ar(sum(self._retained.values()))}")
        if not self._categories.has_daily_budgets():
            text += ("\nAucun budget par jour défini : sélectionnez une catégorie "
                     "puis « Modifier le budget / jour… ».")
        self._view.show_proposal(text, rows, selected_id)
        self._show_transfer()

    def _selected(self, interactive: bool):
        selected = self._view.get_selected_id()
        if not self._lines or selected is None:
            if interactive:
                self._dialogs.info("Budget", "Calculez les suggestions puis sélectionnez une catégorie.")
            return None
        return selected, self._lines[int(selected)]

    def on_adjust_retained(self, interactive: bool = True) -> None:
        choice = self._selected(interactive)
        if choice is None:
            return
        selected, line = choice
        value = self._dialogs.ask_int(
            "Montant retenu",
            f"{line.category} — suggestion : {format_ar(line.suggestion)}\nMontant à déposer (Ar) :",
            self._retained[line.category], 0)
        if value is None:
            return
        self._retained[line.category] = int(value)
        self._show(selected)

    def on_change_daily(self) -> None:
        choice = self._selected(True)
        if choice is None:
            return
        _selected, line = choice
        value = self._dialogs.ask_int("Budget par jour", f"Budget par jour pour « {line.category} » (Ar) :",
                                      line.daily, 0)
        if value is None:
            return
        keep = {c: m for c, m in self._retained.items() if c != line.category}  # montants déjà ajustés
        with self.guard("Budget"):
            self._categories.set_daily_budget(line.category, int(value))
            self._calculate(keep)

    def on_validate(self) -> None:
        if self._period is None:
            self._dialogs.info("Budget", "Calculez d'abord les suggestions.")
            return
        period = self._period
        lines = [(c, m) for c, m in self._retained.items() if m > 0]
        if not lines:
            self._dialogs.info("Budget", "Tous les montants retenus sont à 0 : aucun dépôt à créer.")
            return
        total = sum(m for _c, m in lines)
        label = self._budgets.deposit_label(period)
        if not self._dialogs.confirm(
                "Valider le budget",
                f"Créer {len(lines)} dépôt(s) pour un total de {format_ar(total)} ?\n"
                f"Date des dépôts : {format_date(period.start)}\nLibellé : {label}"):
            return
        already = self._budgets.categories_with_deposit([c for c, _m in lines], label)
        if already and not self._dialogs.confirm(
                "Budget déjà validé",
                f"Un dépôt « {label} » existe déjà pour : {', '.join(already)}.\nAjouter quand même ?"):
            return
        with self.guard("Budget"):
            created = self._budgets.create_deposits(period, lines)
            self._dialogs.info("Budget", f"{created} dépôt(s) créé(s) pour un total de {format_ar(total)}.")

    # ---- transfert depuis un autre portefeuille ---------------------------------------------------------
    def _show_sources(self) -> None:
        sources = self._transfers.sources()
        if self._transfer_wallet not in sources:
            self._transfer_wallet = sources[0] if sources else ""
            self._source_budgets = {}
        self._view.set_transfer_sources(sources, self._transfer_wallet)
        self._show_fee_budgets()
        self._show_transfer()

    def _show_fee_budgets(self) -> None:
        """Budgets du portefeuille source qui peuvent payer les frais (son budget par défaut présélectionné)."""
        names: list[str] = []
        if self._transfer_wallet:
            try:
                names = self._transfers.source_budgets(self._transfer_wallet)
            except DomainError:                 # portefeuille source illisible : l'erreur sort au moment de transférer
                names = []
        self._view.set_transfer_fee_budgets(names, self._transfers.default_source_budget())

    def on_transfer_source_changed(self) -> None:
        wallet = self._view.get_transfer_source()
        if wallet != self._transfer_wallet:
            self._transfer_wallet, self._source_budgets = wallet, {}    # les budgets sources dépendent du portefeuille
            self._show_fee_budgets()
        self._show_transfer()

    def _transfer_rows(self) -> list[tuple[int, BudgetLine, int, str]]:
        """(position, ligne, montant retenu, budget source) des budgets qui ont un montant à transférer."""
        default = self._transfers.default_source_budget()
        return [(i, line, self._retained[line.category], self._source_budgets.get(line.category, default))
                for i, line in enumerate(self._lines) if self._retained.get(line.category, 0) > 0]

    def _show_transfer(self) -> None:
        rows: list[Row] = []
        if not self._transfers.sources():
            notice = "Créez un autre portefeuille (onglet Portefeuilles) pour pouvoir transférer de l'argent."
        elif not self._lines:
            notice = "Calculez d'abord les suggestions : les montants retenus pourront être transférés."
        else:
            rows = [Row(str(i), (line.category, format_ar(amount), source))
                    for i, line, amount, source in self._transfer_rows()]
            notice = (f"Sélectionnez les budgets à transférer (sans sélection : tous). « Changer le budget source… » "
                      f"choisit un autre budget de « {self._transfer_wallet} »." if rows else
                      "Tous les montants retenus sont à 0 : rien à transférer.")
        self._view.show_transfer(rows, notice)

    def on_change_source_budget(self) -> None:
        ids = self._view.get_transfer_selection()
        if not ids:
            self._dialogs.info("Budget source", "Sélectionnez d'abord une ou plusieurs lignes du transfert.")
            return
        with self.guard("Budget source"):
            categories = [self._lines[int(i)].category for i in ids]
            default = self._transfers.default_source_budget()
            chosen = self._dialogs.ask_choice(
                "Budget source", f"Budget de « {self._transfer_wallet} » qui finance : {', '.join(categories)}",
                self._transfers.source_budgets(self._transfer_wallet),
                self._source_budgets.get(categories[0], default))
            if chosen is None:
                return
            for category in categories:
                self._source_budgets[category] = chosen
            self._show_transfer()

    def on_transfer(self) -> None:
        period, wallet = self._period, self._transfer_wallet
        if period is None:
            self._dialogs.info("Transfert", "Calculez d'abord les suggestions.")
            return
        if not wallet:
            self._dialogs.info("Transfert", "Créez d'abord un autre portefeuille pour pouvoir transférer.")
            return
        chosen = {int(i) for i in self._view.get_transfer_selection()}
        rows = [row for row in self._transfer_rows() if not chosen or row[0] in chosen]
        if not rows:
            self._dialogs.info("Transfert", "Aucun montant à transférer : tous les montants retenus sont à 0.")
            return
        lines = [(line.category, source, amount) for _i, line, amount, source in rows]
        total = sum(amount for _c, _s, amount in lines)
        fee_text, fee_budget = self._view.get_transfer_fee()
        try:
            fee = parse_non_negative_int(fee_text)
        except InvalidInput as e:
            self._dialogs.warning("Frais invalides", str(e))
            return
        fee_budget = fee_budget or self._transfers.default_source_budget()
        details = "\n".join(f"• {category} ← {source} : {format_ar(amount)}" for category, source, amount in lines)
        if fee:
            details += f"\n• Frais : {format_ar(fee)}, payés par « {fee_budget} » de « {wallet} »"
        if not self._dialogs.confirm(
                "Valider le transfert",
                f"Transférer {format_ar(total)} depuis « {wallet} » vers ce portefeuille ?\n\n{details}\n\n"
                f"Les deux côtés sont datés du {format_date(period.start)}."
                + (" Le portefeuille reçoit le montant complet, les frais s'ajoutent côté source." if fee else "")):
            return
        with self.guard("Transfert impossible"):
            args = (period.start, wallet, lines, fee, fee_budget if fee else None)
            try:
                self._transfers.transfer(*args)
            except CoverNeeded as need:         # un budget source est trop juste : on propose de compléter
                choices = self._ask_covers(need)
                if choices is None:
                    return
                self._transfers.transfer(*args, confirm_cover=True, cover_choices=choices)
            self._view.clear_transfer_fee()
            self._dialogs.info("Transfert", f"{format_ar(total)} transféré(s) depuis « {wallet} » "
                                            f"({len(lines)} budget(s)"
                                            + (f", frais de {format_ar(fee)}" if fee else "")
                                            + "). Recalculez les suggestions si besoin.")
