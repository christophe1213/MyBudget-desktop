from __future__ import annotations

import datetime as dt
from typing import Optional

from .....application.dto import PendingLine
from .....application.errors import CoverNeeded, StorageError
from .....application.ports.inbound import (EventSource, ManageLabelSuggestions, ManageTransactionsPage,
                                            ManageWallets)
from .....domain.model.errors import DomainError
from .....domain.model.transaction import Kind
from .....domain.services.transaction_ops import (EXPENSE_TITLE, FEE_TITLE, TRANSFER_IN_TITLE, TRANSFER_TITLE,
                                                  BasketLine, Operation, TransferLine)
from ..contract.dto import ALL, QUICK_DEPOSIT, LabelEntry, Row
from ..contract.interfaces import Dialogs, TransactionsPageListener, TransactionsPageView
from ..formatting import format_ar, format_date, format_month, format_percent
from ..parsing import InvalidInput, parse_amount, parse_date, parse_non_negative_int
from .base import Controller

_KINDS = {"Dépenses": Kind.EXPENSE, "Versements": Kind.DEPOSIT}


def signed_ar(amount: int) -> str:
    """+200 000 Ar / −49 000 Ar"""
    return ("+" if amount >= 0 else "−") + format_ar(abs(amount))


class TransactionsPageController(Controller, TransactionsPageListener):
    """Onglet « Transactions » : historique, nouvelle transaction (dépense, versement, transfert), récapitulatif.

    Le brouillon est tenu par le cas d'usage ; ce contrôleur ne garde que les paniers en cours de saisie."""

    def __init__(self, events: EventSource, dialogs: Dialogs, view: TransactionsPageView,
                 page: ManageTransactionsPage, wallets: ManageWallets,
                 labels: Optional[ManageLabelSuggestions] = None):
        super().__init__(events, dialogs)
        self._view = view
        self._page = page
        self._wallets = wallets
        self._labels = labels
        self._operations: list[Operation] = []
        self._pending: list[PendingLine] = []
        self._deposit_basket: list[BasketLine] = []
        self._transfer_basket: list[TransferLine] = []
        self._transfer_wallet = ""
        view.set_listener(self)

    # ---- affichage -----------------------------------------------------------------------------------------
    def refresh(self) -> None:
        summary, categories, default = self._page.summary(), self._page.categories(), self._page.default_budget()
        month = format_month(summary.month)
        self._view.show_wallets(self._wallets.names(), self._wallets.active_name())
        self._view.show_summary(summary.wallet, format_ar(summary.balance), f"Entrées ({month})",
                                signed_ar(summary.entries), f"Sorties ({month})", signed_ar(-summary.exits))
        self._view.set_budgets(categories)
        self._view.set_quick_budgets([default] + [c for c in categories if c != default], default)
        self._view.set_filter_budgets([ALL] + categories)
        self._view.set_destinations(self._page.destinations())
        self._view.set_fee_budgets([default] + [c for c in categories if c != default], default)
        self._show_receiver_budgets()
        self._show_history()
        self._show_pending()
        self._show_baskets()
        self._show_label_suggestions()

    def _show_label_suggestions(self) -> None:
        """Les libellés déjà saisis, pour l'autocomplétion. Facultatif : une mémoire inaccessible ne gêne pas la saisie."""
        if self._labels is None:
            return
        try:
            known = self._labels.suggestions()
        except StorageError:
            return
        self._view.show_label_suggestions([LabelEntry(s.kind is Kind.DEPOSIT, s.label, s.amount) for s in known])

    def reset(self) -> None:
        self._deposit_basket.clear()
        self._transfer_basket.clear()
        self._transfer_wallet = ""
        self._view.show_screen("list")

    def on_catalog_changed(self) -> None:
        self.refresh()

    @staticmethod
    def _optional_date(text: str) -> Optional[dt.date]:
        try:
            return parse_date(text) if text.strip() else None
        except InvalidInput:
            return None          # date encore incomplète : pas de filtre sur cette borne

    def _show_history(self) -> None:
        f = self._view.get_filters()
        try:
            self._operations = self._page.history(_KINDS.get(f.kind), None if f.category in ("", ALL) else f.category,
                                                  self._optional_date(f.start), self._optional_date(f.end), f.text)
        except DomainError:      # « Au » avant « Du » : rien à afficher
            self._operations = []
        rows = []
        for i, op in enumerate(self._operations):
            one_budget = op.title in (EXPENSE_TITLE, TRANSFER_TITLE, FEE_TITLE, TRANSFER_IN_TITLE) \
                and op.budget_count == 1
            budget = op.lines[0].category if one_budget else f"{op.budget_count} budget(s)"
            total = op.total if op.is_deposit else -op.total
            rows.append(Row(str(i), (format_date(op.date), op.title, budget, op.label, signed_ar(total))))
        self._view.show_history(rows)
        self._show_detail()

    def _show_detail(self) -> None:
        selected = self._view.get_selected_operation()
        if selected is None or not selected.isdigit() or int(selected) >= len(self._operations):
            self._view.show_operation_detail("Détail : aucune ligne sélectionnée", [])
            return
        op = self._operations[int(selected)]
        rows = [Row(str(i), (t.category, format_percent(t.amount * 100 / op.total), format_ar(t.amount)))
                for i, t in enumerate(op.lines)]
        self._view.show_operation_detail(f"Détail : {op.title} du {format_date(op.date)} · {op.label}", rows)

    def _show_pending(self) -> None:
        self._pending = self._page.pending()
        rows = []
        for i, line in enumerate(self._pending):
            t = line.transaction
            budget = t.category if not line.wallet else f"{t.category} → {line.wallet}"
            title = "Dépense" if t.kind is Kind.EXPENSE else "Versement"
            rows.append(Row(str(i), (format_date(t.date), title, budget, t.label, signed_ar(t.signed_amount))))
        self._view.show_pending(f"En attente de validation ({len(rows)})", rows)
        self._view.show_draft_banner(len(rows))
        self._show_check()

    def _show_check(self) -> None:
        text = self._view.get_real_balance_text().strip()
        try:
            real = parse_non_negative_int(text) if text else None
        except InvalidInput:
            self._view.show_check(format_ar(self._page.check_balance(None).computed),
                                  "Solde réel invalide (nombre entier attendu).", "bad")
            return
        check = self._page.check_balance(real)
        if check.gap is None:
            message, tone = "Saisissez le solde réel pour voir l'écart.", "none"
        elif check.matches:
            message, tone = "✓ Le solde concorde", "ok"
        else:
            message, tone = f"⚠ Écart de {signed_ar(check.gap)}", "bad"
        self._view.show_check(format_ar(check.computed), message, tone)

    def _show_baskets(self) -> None:
        form = self._view.get_deposit_form()
        rows = [Row(str(i), (l.category, format_ar(l.daily), format_ar(l.remaining), str(l.days),
                             format_ar(l.to_pay))) for i, l in enumerate(self._deposit_basket)]
        notice = ""
        try:
            rest = parse_amount(form.total) - sum(l.to_pay for l in self._deposit_basket)
            if self._deposit_basket:
                notice = (f"Reste à répartir : {format_ar(rest)} (ira dans le budget par défaut)" if rest > 0 else
                          f"Les budgets dépassent le versement de {format_ar(-rest)}" if rest < 0 else
                          "Tout le versement est réparti.")
        except InvalidInput:
            pass
        self._view.show_deposit_basket(rows, notice)

        transfer = self._view.get_transfer_form()
        if transfer.target != self._transfer_wallet:          # les budgets destinataires dépendent du portefeuille
            self._transfer_basket.clear()
            self._transfer_wallet = transfer.target
        rows = [Row(str(i), (l.source, l.target, format_ar(l.amount))) for i, l in enumerate(self._transfer_basket)]
        notice = ""
        if transfer.by_budget:
            try:
                rest = parse_amount(transfer.amount) - sum(l.amount for l in self._transfer_basket)
                notice = (f"Reste : {format_ar(rest)} (pris sur le budget par défaut)" if rest > 0 else
                          f"Les lignes dépassent le montant de {format_ar(-rest)}" if rest < 0 else "")
            except InvalidInput:
                pass
        self._view.show_transfer_basket(rows, notice, transfer.by_budget)

    def _show_receiver_budgets(self) -> None:
        """Budgets récepteurs = ceux du portefeuille destinataire ; on présélectionne celui du même nom que la
        source, sinon le budget par défaut (l'utilisateur peut choisir un autre avant d'ajouter la ligne)."""
        form = self._view.get_transfer_form()
        try:
            choices = self._page.destination_budgets(form.target) if form.target else []
        except DomainError:
            choices = []
        preferred = form.source_budget if form.source_budget in choices else self._page.default_budget()
        self._view.set_receiver_budgets(choices, preferred)

    # ---- sélection du portefeuille, filtres, détail ---------------------------------------------------------
    def on_wallet_selected(self, name: str) -> None:
        if name == self._wallets.active_name():
            return
        with self.guard("Portefeuille illisible"):
            self._wallets.open(name)
        self.refresh()      # remet le sélecteur sur le portefeuille réellement ouvert (en cas d'échec)

    def on_filter_changed(self) -> None:
        self._show_history()

    def on_operation_selected(self) -> None:
        self._show_detail()

    def on_remove_operation(self) -> None:
        selected = self._view.get_selected_operation()
        if selected is None or not selected.isdigit() or int(selected) >= len(self._operations):
            self._dialogs.info("Supprimer", "Sélectionnez d'abord une ligne de l'historique.")
            return
        op = self._operations[int(selected)]
        if not self._dialogs.confirm("Supprimer", f"Supprimer définitivement {op.title.lower()} du "
                                                  f"{format_date(op.date)} « {op.label} » "
                                                  f"({format_ar(op.total)}, {len(op.ids)} ligne(s)) ?"):
            return
        with self.guard("Suppression impossible"):
            self._page.remove_saved(list(op.ids))

    # ---- dépense ----------------------------------------------------------------------------------------------
    def on_add_expense(self) -> None:
        with self.guard("Saisie invalide"):
            form = self._view.get_expense_form()
            self._page.add_expense(parse_date(form.date), form.category.strip(), form.label,
                                   parse_amount(form.amount))
            self._view.clear_expense_form()
            self._after_add()

    # ---- versement ---------------------------------------------------------------------------------------------
    @staticmethod
    def _days(text: str) -> int:
        try:
            days = int(text.strip())
        except ValueError:
            days = 0
        if days <= 0:
            raise InvalidInput("Le nombre de jours doit être un entier positif.")
        return days

    def _put_deposit_line(self, line: BasketLine) -> None:
        self._deposit_basket = [l for l in self._deposit_basket if l.category != line.category] + [line]

    def on_deposit_changed(self) -> None:
        self._show_baskets()

    def on_add_basket_line(self) -> None:
        with self.guard("Saisie invalide"):
            form = self._view.get_deposit_form()
            to_pay = parse_non_negative_int(form.amount) if form.amount.strip() else None
            self._put_deposit_line(self._page.basket_line(form.budget.strip(), self._days(form.days), to_pay))
            self._show_baskets()

    def on_add_critical_budgets(self) -> None:
        with self.guard("Saisie invalide"):
            lines = self._page.critical_basket(self._days(self._view.get_deposit_form().days))
            if not lines:
                self._dialogs.info("Budgets critiques", "Aucun budget critique pour le moment.")
                return
            for line in lines:
                self._put_deposit_line(line)
            self._show_baskets()

    def on_remove_basket_line(self) -> None:
        gone = {int(i) for i in self._view.get_deposit_basket_selection()}
        self._deposit_basket = [l for i, l in enumerate(self._deposit_basket) if i not in gone]
        self._show_baskets()

    def on_add_deposit(self) -> None:
        with self.guard("Saisie invalide"):
            form = self._view.get_deposit_form()
            self._page.add_deposit(parse_date(form.date), form.label, parse_amount(form.total),
                                   list(self._deposit_basket))
            self._deposit_basket.clear()
            self._view.clear_deposit_form()
            self._after_add()

    # ---- transfert ---------------------------------------------------------------------------------------------
    def _put_transfer_line(self, line: TransferLine) -> None:
        self._transfer_basket = [l for l in self._transfer_basket if l.source != line.source] + [line]

    def on_transfer_changed(self) -> None:
        self._show_baskets()

    def on_transfer_route_changed(self) -> None:
        self._show_receiver_budgets()

    def on_add_transfer_line(self) -> None:
        with self.guard("Saisie invalide"):
            form = self._view.get_transfer_form()
            amount = parse_amount(form.line_amount) if form.line_amount.strip() else None
            self._put_transfer_line(self._page.transfer_line(form.target, form.source_budget.strip(), amount,
                                                            form.target_budget.strip() or None))
            self._show_baskets()

    def on_remove_transfer_line(self) -> None:
        gone = {int(i) for i in self._view.get_transfer_basket_selection()}
        self._transfer_basket = [l for i, l in enumerate(self._transfer_basket) if i not in gone]
        self._show_baskets()

    def on_add_transfer(self) -> None:
        with self.guard("Saisie invalide"):
            form = self._view.get_transfer_form()
            lines = list(self._transfer_basket) if form.by_budget else []
            fee = parse_non_negative_int(form.fee) if form.with_fee else 0
            args = (parse_date(form.date), parse_amount(form.amount), fee, form.target, lines,
                    form.fee_budget.strip() or None if fee else None)
            try:
                self._page.add_transfer(*args)
            except CoverNeeded as need:         # un budget est trop juste : on propose de compléter avec d'autres
                choices = self._ask_covers(need)
                if choices is None:
                    return
                self._page.add_transfer(*args, confirm_cover=True, cover_choices=choices)
            self._transfer_basket.clear()
            self._view.clear_transfer_form()
            self._after_add()

    def _after_add(self) -> None:
        self._show_pending()
        self._show_baskets()
        self._view.show_screen("review")

    # ---- récapitulatif -----------------------------------------------------------------------------------------
    def on_add_quick(self) -> None:
        """Saisie rapide : une dépense, ou un versement entier, dans le budget choisi (le budget par défaut si rien
        n'est choisi) à la date choisie (date du jour si vide). On reste sur le récapitulatif pour enchaîner les
        saisies ; répartir un versement sur plusieurs budgets passe par les formulaires détaillés."""
        with self.guard("Saisie invalide"):
            form = self._view.get_quick_form()
            amount = parse_amount(form.amount)
            day = parse_date(form.date) if form.date.strip() else dt.date.today()
            default = self._page.default_budget()
            budget = form.budget.strip() or default
            if form.kind == QUICK_DEPOSIT:
                # tout le versement va au budget choisi ; sans choix particulier, le reste va de lui-même au défaut
                lines = [] if budget == default else [self._page.basket_line(budget, 1, amount)]
                self._page.add_deposit(day, form.label, amount, lines)
            else:
                self._page.add_expense(day, budget, form.label, amount)
            self._view.clear_quick_form()
            self._show_pending()
            self._show_baskets()

    def on_edit_pending(self) -> None:
        ids = self._view.get_pending_selection()
        if len(ids) != 1:
            self._dialogs.info("Modifier", "Sélectionnez une seule ligne du brouillon.")
            return
        index = int(ids[0])
        amount = self._dialogs.ask_int("Modifier le montant", "Nouveau montant (Ar) :",
                                       initial=self._pending[index].transaction.amount, minimum=1)
        if amount is None:
            return
        with self.guard("Modification impossible"):
            self._page.change_pending_amount(index, amount)
            self._show_pending()

    def on_remove_pending(self) -> None:
        ids = [int(i) for i in self._view.get_pending_selection()]
        if not ids:
            return
        with self.guard("Suppression impossible"):
            self._page.remove_pending(ids)
            self._show_pending()

    def on_real_balance_changed(self) -> None:
        self._show_check()

    def on_adjust(self) -> None:
        with self.guard("Ajustement impossible"):
            text = self._view.get_real_balance_text().strip()
            self._page.add_adjustment(parse_non_negative_int(text) if text else None)
            self._show_pending()

    def on_save_draft(self) -> None:
        self._view.show_screen("list")        # le brouillon reste en mémoire (voir la bannière de la liste)

    def on_validate(self) -> None:
        with self.guard("Enregistrement impossible"):
            text = self._view.get_real_balance_text().strip()
            check = self._page.check_balance(parse_non_negative_int(text) if text else None)
            if check.gap not in (None, 0):
                if not self._dialogs.confirm("Écart de solde", f"Le solde ne concorde pas (écart de "
                                             f"{signed_ar(check.gap)}).\n\nEnregistrer quand même ?"):
                    return
            self._commit()

    def on_validate_anyway(self) -> None:
        with self.guard("Enregistrement impossible"):
            self._commit()

    def _commit(self) -> None:
        count = self._page.commit()
        self._view.clear_real_balance()
        self.refresh()
        self._view.show_screen("list")
        self._dialogs.info("Transactions", f"{count} ligne(s) enregistrée(s).")
