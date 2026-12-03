"""Page « Transactions » (customtkinter) : historique, nouvelle transaction (dépense, versement, transfert) et
récapitulatif avec vérification du solde.

C'est une vue passive : elle affiche ce que le contrôleur lui donne et lit ses formulaires. La seule logique ici est
la navigation entre les écrans :

    liste ──► récapitulatif (saisie rapide d'une dépense ou d'un versement, bouton « Transfert ») ──► liste

Les formulaires détaillés (choix de l'opération, dépense, versement, transfert) s'ouvrent depuis le récapitulatif ;
leur bouton « Retour » ramène à l'écran d'où l'on vient.
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional, Sequence

import customtkinter as ctk

from ..contract.dto import (ALL, KIND_FILTERS, QUICK_DEPOSIT, QUICK_EXPENSE, QUICK_KINDS, DepositForm, ExpenseForm,
                            LabelEntry, PageFilter, QuickEntryForm, Row, TransferForm)
from ..contract.interfaces import TransactionsPageListener, TransactionsPageView
from ..formatting import format_number
from ..suggestions import Choice, amount_choices, label_choices
from . import theme as t
from .autocomplete import autocomplete_entry
from .widgets import Column, Table, button, call, card, combo, date_entry, entry, field, label, segmented, tinted

_STEPS = ("1 · Opération", "2 · Détails", "3 · Récapitulatif")
BY_BUDGET = "Oui, par budget"
NO_FEE, WITH_FEE = "Sans frais", "Avec frais"
DATE = object()     # dans `_inputs` : champ de date avec calendrier


class _Suggest:
    """Dans `_inputs` : champ texte à autocomplétion (provider : texte tapé -> propositions ; on_pick : choix fait)."""

    def __init__(self, provider: Callable[[str], Sequence[Choice]], on_pick: Optional[Callable[[Choice], None]] = None):
        self.provider, self.on_pick = provider, on_pick
_TONES = {"none": (t.SURFACE, t.MUTED), "ok": (t.GREEN_LIGHT, t.GREEN), "bad": (t.RED_LIGHT, t.RED)}

_HISTORY_COLUMNS = (Column("date", "Date", 100), Column("type", "Type", 100), Column("budget", "Budget", 160),
                    Column("label", "Libellé", 260), Column("amount", "Montant", 130, "e"))
_DETAIL_COLUMNS = (Column("budget", "Budget", 300), Column("share", "Part", 100, "e"),
                   Column("amount", "Montant", 160, "e"))
_DEPOSIT_COLUMNS = (Column("budget", "Budget", 200), Column("cost", "Coût / jour", 120, "e"),
                    Column("rest", "Reste", 120, "e"), Column("days", "Jours", 80, "e"),
                    Column("pay", "À verser", 130, "e"))
_TRANSFER_COLUMNS = (Column("source", "Budget source", 200), Column("target", "Budget récepteur", 200),
                     Column("amount", "Montant", 130, "e"))
_PENDING_COLUMNS = (Column("date", "Date", 100), Column("type", "Type", 90), Column("budget", "Budget", 160),
                    Column("label", "Libellé", 190), Column("amount", "Montant", 110, "e"))


# ---- petits composants -------------------------------------------------------------------------------------------
def _screen_header(parent, title: str, subtitle: str, action: Optional[tuple[str, Callable[[], None], str]] = None):
    """Titre + sous-titre à gauche, bouton d'action facultatif à droite ; retourne le libellé du sous-titre."""
    bar = ctk.CTkFrame(parent, fg_color="transparent")
    bar.pack(fill="x", pady=(0, 14))
    texts = ctk.CTkFrame(bar, fg_color="transparent")
    texts.pack(side="left")
    label(texts, title, "heading").pack(anchor="w")
    subtitle_label = label(texts, subtitle, "muted")
    subtitle_label.pack(anchor="w")
    if action is not None:
        text, command, kind = action
        button(bar, text, command, kind, 200).pack(side="right")
    return subtitle_label


def _stepper(parent, active: int) -> None:
    row = ctk.CTkFrame(parent, fg_color="transparent")
    row.pack(fill="x", pady=(0, 14))
    for number, text in enumerate(_STEPS, start=1):
        on = number == active
        ctk.CTkLabel(row, text=text, font=t.font(12, "bold" if on else "normal"), corner_radius=12, width=130,
                     height=24, fg_color=t.GREEN if on else t.SURFACE,
                     text_color=t.WHITE if on else t.MUTED).pack(side="left", padx=(0, 8))


def _kpi(parent, color: str = t.TEXT):
    """Carte « légende + valeur » ; retourne (carte, légende, valeur) pour pouvoir les mettre à jour."""
    box = card(parent)
    caption = label(box, "", "muted")
    caption.pack(anchor="w", padx=16, pady=(12, 0))
    value = ctk.CTkLabel(box, text="", font=t.font(22, "bold"), text_color=color, anchor="w")
    value.pack(anchor="w", padx=16, pady=(0, 12))
    return box, caption, value


class _Popup:
    """Bandeau qui n'existe que quand il a du texte (le cadre vide qui le contient ne prend qu'une ligne)."""

    def __init__(self, parent, fg: str, color: str, padx: int = 0, button_text: str = "",
                 command: Optional[Callable[[], None]] = None, pady: tuple = (0, 14)):
        self._holder = ctk.CTkFrame(parent, height=1, fg_color="transparent")
        self._holder.pack(fill="x", padx=padx)
        self._box = tinted(self._holder, fg)
        self._label = label(self._box, "", "strong", color=color, wraplength=640)
        self._label.pack(side="left", padx=14, pady=10)
        if button_text and command:
            button(self._box, button_text, command, "secondary", 120).pack(side="right", padx=12, pady=8)
        self._pady, self._shown = pady, False

    def show(self, text: str) -> None:
        if text:
            self._label.configure(text=text)
            if not self._shown:
                self._box.pack(fill="x", pady=self._pady)
                self._shown = True
        elif self._shown:
            self._box.pack_forget()
            self._shown = False


def _inputs(parent, *specs) -> list:
    """Une ligne de champs « légende au-dessus » : (légende, variable, choix) ; avec des choix (même vides) = liste
    déroulante, avec DATE = champ de date à calendrier, avec un `_Suggest` = champ à autocomplétion. Retourne les
    champs créés, dans l'ordre."""
    row = ctk.CTkFrame(parent, fg_color="transparent")
    row.pack(fill="x", padx=20, pady=(0, 14))
    widgets = []
    for column, (caption, variable, choices) in enumerate(specs):
        row.grid_columnconfigure(column, weight=1, uniform="inputs")
        holder = field(row, caption)
        holder.grid(row=0, column=column, sticky="ew", padx=(0, 14) if column < len(specs) - 1 else 0)
        if choices is DATE:
            widget = date_entry(holder, variable, 10)
            widget.pack(fill="x")
        elif isinstance(choices, _Suggest):
            widget = autocomplete_entry(holder, variable, 10, choices.provider, choices.on_pick)
            widget.pack(fill="x")
        else:
            widget = combo(holder, variable, 10, values=choices) if choices is not None else entry(holder, variable, 10)
            widget.pack(fill="x")
        widgets.append(widget)
    return widgets


class CtkTransactionsPageView(TransactionsPageView):
    def __init__(self, parent):
        self._listener: Optional[TransactionsPageListener] = None
        self.current = ""
        self._screens: dict[str, ctk.CTkFrame] = {}
        self._form_origin = "choice"       # écran où ramène « Retour » dans un formulaire détaillé
        self._label_entries: list[LabelEntry] = []   # libellés déjà saisis (autocomplétion)
        today = datetime.now().strftime("%d/%m/%Y")
        var = ctk.StringVar
        self._wallet = var()
        self._f_kind, self._f_budget = var(value=KIND_FILTERS[0]), var(value=ALL)
        self._f_start, self._f_end, self._f_text = var(), var(), var()
        self._e_date, self._e_amount, self._e_budget, self._e_label = var(value=today), var(), var(), var()
        self._d_date, self._d_total, self._d_label = var(value=today), var(), var()
        self._d_budget, self._d_days, self._d_amount = var(), var(value="30"), var()
        self._t_date, self._t_amount, self._t_target, self._t_fee = var(value=today), var(), var(), var()
        self._t_fee_budget, self._t_mode, self._t_source, self._t_line = var(), var(value="Non"), var(), var()
        self._t_receiver = var()
        self._t_fees = var(value=NO_FEE)
        self._q_label, self._q_amount, self._q_kind = var(), var(), var(value=QUICK_EXPENSE)
        self._q_budget = var()
        self._q_date = var(value=today)
        self._real = var()
        for variable in (self._f_kind, self._f_budget, self._f_start, self._f_end, self._f_text):
            variable.trace_add("write", lambda *_: call(self._get, "on_filter_changed"))
        for variable in (self._d_total,):
            variable.trace_add("write", lambda *_: call(self._get, "on_deposit_changed"))
        for variable in (self._t_amount, self._t_target, self._t_mode):
            variable.trace_add("write", lambda *_: call(self._get, "on_transfer_changed"))
        for variable in (self._t_target, self._t_source):
            variable.trace_add("write", lambda *_: call(self._get, "on_transfer_route_changed"))
        self._t_fees.trace_add("write", lambda *_: self._show_fee_fields())      # affichage seulement
        self._real.trace_add("write", lambda *_: call(self._get, "on_real_balance_changed"))

        self._build_wallet_bar(parent)
        container = ctk.CTkScrollableFrame(parent, fg_color=t.WHITE, corner_radius=0)
        container.pack(fill="both", expand=True)
        for name, build in (("list", self._build_list), ("choice", self._build_choice),
                            ("expense", self._build_expense), ("deposit", self._build_deposit),
                            ("transfer", self._build_transfer), ("review", self._build_review)):
            screen = ctk.CTkFrame(container, fg_color=t.WHITE, corner_radius=0)
            self._screens[name] = screen
            build(screen)
        self._show("list")

    # ---- navigation (affichage seulement) --------------------------------------------------------------------------
    def _get(self) -> Optional[TransactionsPageListener]:
        return self._listener

    def _act(self, method: str) -> Callable[[], None]:
        return lambda: call(self._get, method)

    def _show(self, name: str) -> None:
        for screen in self._screens.values():
            screen.pack_forget()
        self._screens[name].pack(fill="x", anchor="n")
        self.current = name

    def _go(self, name: str) -> Callable[[], None]:
        return lambda: self._show(name)

    def _go_form(self, name: str) -> Callable[[], None]:
        """Ouvre un écran de formulaire en retenant l'écran de départ, où ramènera « Retour »."""
        def open_form() -> None:
            self._form_origin = self.current
            self._show(name)
        return open_form

    def _back_from_form(self) -> None:
        self._show(self._form_origin)

    def set_listener(self, listener: TransactionsPageListener) -> None:
        self._listener = listener

    def show_screen(self, name: str) -> None:
        if name not in self.SCREENS:
            raise ValueError(f"Écran inconnu : {name}")
        self._show(name)

    # ---- barre du portefeuille (commune à tous les écrans) -------------------------------------------------------
    def _build_wallet_bar(self, parent) -> None:
        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 10))
        holder = field(bar, "Portefeuille")
        holder.pack(side="left")
        self._wallet_combo = combo(holder, self._wallet, 260,
                                   command=lambda name: call(self._get, "on_wallet_selected", name))
        self._wallet_combo.pack()
        self._balance = label(bar, "", "strong")
        self._balance.pack(side="left", padx=(14, 0), pady=(20, 0))
        ctk.CTkFrame(parent, height=1, fg_color=t.BORDER, corner_radius=0).pack(fill="x", pady=(0, 14))

    def show_wallets(self, names: Sequence[str], active: str) -> None:
        self._wallet_combo.configure(values=list(names))
        self._wallet.set(active)

    def show_summary(self, wallet: str, balance_text: str, entries_caption: str, entries_text: str,
                     exits_caption: str, exits_text: str) -> None:
        self._balance.configure(text=f"Solde : {balance_text}")
        self._list_subtitle.configure(text=f"Portefeuille : {wallet}")
        self._kpi_balance[1].configure(text="Solde actuel")
        self._kpi_balance[2].configure(text=balance_text)
        self._kpi_entries[1].configure(text=entries_caption)
        self._kpi_entries[2].configure(text=entries_text)
        self._kpi_exits[1].configure(text=exits_caption)
        self._kpi_exits[2].configure(text=exits_text)

    @staticmethod
    def _set_choices(widget, variable, names: Sequence[str], fallback: str = "") -> None:
        names = list(names)
        widget.configure(values=names)
        if variable.get() not in names:
            variable.set(names[0] if names else fallback)

    def set_budgets(self, names: Sequence[str]) -> None:
        self._set_choices(self._e_budget_combo, self._e_budget, names)
        self._set_choices(self._d_budget_combo, self._d_budget, names)
        self._set_choices(self._t_source_combo, self._t_source, names)

    def set_quick_budgets(self, names: Sequence[str], default: str) -> None:
        self._set_choices(self._q_budget_combo, self._q_budget, names, default)

    def set_filter_budgets(self, names: Sequence[str]) -> None:
        self._set_choices(self._f_budget_combo, self._f_budget, names, ALL)

    def set_destinations(self, names: Sequence[str]) -> None:
        self._set_choices(self._t_target_combo, self._t_target, names)

    def set_fee_budgets(self, names: Sequence[str], default: str) -> None:
        self._set_choices(self._t_fee_combo, self._t_fee_budget, names, default)

    def set_receiver_budgets(self, names: Sequence[str], preferred: str) -> None:
        names = list(names)
        self._t_receiver_combo.configure(values=names)
        self._t_receiver.set(preferred if preferred in names else (names[0] if names else ""))

    # ---- écran 1 : liste des transactions --------------------------------------------------------------------------
    def _build_list(self, screen) -> None:
        self._list_subtitle = _screen_header(screen, "Transactions", "", ("+ Nouvelle transaction",
                                                                          self._go("review"), "primary"))
        kpis = ctk.CTkFrame(screen, fg_color="transparent")
        kpis.pack(fill="x", pady=(0, 14))
        self._kpi_balance, self._kpi_entries, self._kpi_exits = _kpi(kpis), _kpi(kpis, t.GREEN), _kpi(kpis, t.RED)
        for column, kpi in enumerate((self._kpi_balance, self._kpi_entries, self._kpi_exits)):
            kpis.grid_columnconfigure(column, weight=1, uniform="kpi")
            kpi[0].grid(row=0, column=column, sticky="ew", padx=(0, 12) if column < 2 else 0)
        self._banner = _Popup(screen, t.AMBER_LIGHT, t.AMBER_DARK, button_text="Reprendre",
                              command=self._go("review"))

        filters = ctk.CTkFrame(screen, fg_color="transparent")
        filters.pack(fill="x", pady=(0, 10))
        for caption, build in (("Type", lambda p: combo(p, self._f_kind, 120, values=KIND_FILTERS)),
                               ("Budget", lambda p: self._keep("_f_budget_combo", combo(p, self._f_budget, 170))),
                               ("Du", lambda p: date_entry(p, self._f_start, 130, allow_empty=True)),
                               ("Au", lambda p: date_entry(p, self._f_end, 130, allow_empty=True)),
                               ("Recherche", lambda p: entry(p, self._f_text, 200))):
            holder = field(filters, caption)
            holder.pack(side="left", padx=(0, 12))
            build(holder).pack(anchor="w")
        self._history = Table(screen, _HISTORY_COLUMNS, height=7)
        self._history.on_select(self._act("on_operation_selected"))
        label(screen, "Sélectionnez une ligne pour afficher le détail de l'opération.", "muted").pack(
            anchor="w", pady=(8, 10))
        detail = card(screen)
        detail.pack(fill="x")
        self._detail_title = label(detail, "", "section")
        self._detail_title.pack(anchor="w", padx=16, pady=(12, 8))
        inner = ctk.CTkFrame(detail, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=(0, 12))
        self._detail = Table(inner, _DETAIL_COLUMNS, height=4)
        button(screen, "Supprimer la ligne sélectionnée", self._act("on_remove_operation"), "danger", 230).pack(
            anchor="w", pady=(10, 0))

    def _keep(self, attribute: str, widget):
        setattr(self, attribute, widget)
        return widget

    def get_filters(self) -> PageFilter:
        return PageFilter(self._f_kind.get(), self._f_budget.get(), self._f_start.get(), self._f_end.get(),
                          self._f_text.get())

    def show_history(self, rows: Sequence[Row]) -> None:
        self._history.show(rows)

    def get_selected_operation(self) -> Optional[str]:
        return self._history.selected_id()

    def show_operation_detail(self, title: str, rows: Sequence[Row]) -> None:
        self._detail_title.configure(text=title)
        self._detail.show(rows)

    def show_draft_banner(self, count: int) -> None:
        self._banner.show(f"Brouillon en cours · {count} ligne(s)" if count else "")

    # ---- écran 2 : choix de l'opération ------------------------------------------------------------------------------
    def _build_choice(self, screen) -> None:
        _screen_header(screen, "Nouvelle transaction", "Choisissez l'opération",
                       ("Annuler", self._go("list"), "secondary"))
        _stepper(screen, 1)
        row = ctk.CTkFrame(screen, fg_color="transparent")
        row.pack(fill="x")
        for column, (glyph, title, text, target) in enumerate((
                ("−", "Dépense", "Une facture, un achat", "expense"),
                ("+", "Versement", "Salaire ou rentrée, réparti dans les budgets", "deposit"),
                ("⇄", "Transfert", "Vers un autre portefeuille, avec frais", "transfer"))):
            row.grid_columnconfigure(column, weight=1, uniform="ops")
            box = card(row)
            box.grid(row=0, column=column, sticky="nsew", padx=(0, 14) if column < 2 else 0)
            ctk.CTkLabel(box, text=glyph, font=t.font(34, "bold"), text_color=t.GREEN, anchor="w").pack(
                anchor="w", padx=20, pady=(18, 0))
            label(box, title, "heading").pack(anchor="w", padx=20)
            label(box, text, "muted", wraplength=210).pack(anchor="w", padx=20, pady=(0, 14))
            button(box, "Choisir", self._go_form(target), "secondary").pack(fill="x", padx=20, pady=(0, 18))

    # ---- écran 3 : détails d'une dépense ------------------------------------------------------------------------------
    def _build_expense(self, screen) -> None:
        _screen_header(screen, "Dépense", "Étape 2 sur 3")
        _stepper(screen, 2)
        form = card(screen)
        form.pack(fill="x")
        ctk.CTkFrame(form, height=14, fg_color="transparent").pack()
        expense = lambda: False  # noqa: E731
        first = _inputs(form, ("Date", self._e_date, DATE),
                        ("Montant (Ar)", self._e_amount, self._amount_suggest(expense, self._e_label)))
        self._e_budget_combo = _inputs(
            form, ("Catégorie de budget", self._e_budget, ()),
            ("Libellé", self._e_label, self._label_suggest(expense, self._e_amount, lambda: first[1])))[0]
        self._form_footer(form, "Ajouter à la liste", "on_add_expense")

    def get_expense_form(self) -> ExpenseForm:
        return ExpenseForm(self._e_date.get(), self._e_amount.get(), self._e_budget.get(), self._e_label.get())

    def clear_expense_form(self) -> None:
        self._e_amount.set("")
        self._e_label.set("")

    # ---- écran 3 : détails d'un versement (panier de budgets) ------------------------------------------------------
    def _build_deposit(self, screen) -> None:
        _screen_header(screen, "Versement", "Étape 2 sur 3")
        _stepper(screen, 2)
        form = card(screen)
        form.pack(fill="x")
        ctk.CTkFrame(form, height=14, fg_color="transparent").pack()
        deposit, fields = (lambda: True), []
        fields += _inputs(form, ("Date", self._d_date, DATE),
                          ("Montant versé (Ar)", self._d_total, self._amount_suggest(deposit, self._d_label)),
                          ("Libellé", self._d_label, self._label_suggest(deposit, self._d_total, lambda: fields[1])))
        label(form, "Panier de budgets : ajoutez les budgets à alimenter. Suggestion = coût par jour × jours − solde "
                    "restant, modifiable.", "muted", wraplength=720).pack(anchor="w", padx=20, pady=(0, 8))
        inner = ctk.CTkFrame(form, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=(0, 10))
        self._basket = Table(inner, _DEPOSIT_COLUMNS, height=4)
        actions = ctk.CTkFrame(form, fg_color="transparent")
        actions.pack(fill="x", padx=20, pady=(0, 12))
        for caption, build in (("Budget", lambda p: self._keep("_d_budget_combo", combo(p, self._d_budget, 200))),
                               ("Jours", lambda p: entry(p, self._d_days, 70)),
                               ("À verser (vide = suggestion)", lambda p: entry(p, self._d_amount, 170))):
            holder = field(actions, caption)
            holder.pack(side="left", padx=(0, 10))
            build(holder).pack(anchor="w")
        button(actions, "+ Ajouter", self._act("on_add_basket_line"), "secondary", 110).pack(
            side="left", padx=(0, 8), pady=(22, 0))
        button(actions, "Ajouter les budgets critiques", self._act("on_add_critical_budgets"), "secondary",
               230).pack(side="left", padx=(0, 8), pady=(22, 0))
        button(actions, "Retirer la ligne", self._act("on_remove_basket_line"), "danger", 150).pack(
            side="left", pady=(22, 0))
        self._deposit_notice = _Popup(form, t.AMBER_LIGHT, t.AMBER_DARK, padx=20)
        self._form_footer(form, "Ajouter à la liste", "on_add_deposit")

    def get_deposit_form(self) -> DepositForm:
        return DepositForm(self._d_date.get(), self._d_total.get(), self._d_label.get(), self._d_budget.get(),
                           self._d_days.get(), self._d_amount.get())

    def clear_deposit_form(self) -> None:
        self._d_total.set("")
        self._d_label.set("")
        self._d_amount.set("")

    def show_deposit_basket(self, rows: Sequence[Row], notice: str) -> None:
        self._basket.show(rows)
        self._deposit_notice.show(notice)

    def get_deposit_basket_selection(self) -> list[str]:
        return self._basket.selected_ids()

    # ---- écran 3 : détails d'un transfert ------------------------------------------------------------------------------
    def _build_transfer(self, screen) -> None:
        _screen_header(screen, "Transfert", "Étape 2 sur 3 · depuis le portefeuille affiché ci-dessus")
        _stepper(screen, 2)
        form = card(screen)
        form.pack(fill="x")
        ctk.CTkFrame(form, height=14, fg_color="transparent").pack()
        _inputs(form, ("Date", self._t_date, DATE), ("Montant à transférer (Ar)", self._t_amount, None))
        self._t_target_combo = _inputs(form, ("Portefeuille destinataire", self._t_target, ()))[0]
        fees = tinted(form, t.SURFACE)
        fees.pack(fill="x", padx=20, pady=(0, 14))
        label(fees, "Avec frais ?", "strong").pack(anchor="w", padx=14, pady=(10, 0))
        label(fees, "Les frais s'ajoutent au montant : le destinataire reçoit le montant complet, les frais sortent "
                    "du budget choisi.", "muted", wraplength=640).pack(anchor="w", padx=14)
        segmented(fees, self._t_fees, (NO_FEE, WITH_FEE), 300).pack(anchor="w", padx=14, pady=(8, 12))
        self._fee_holder = ctk.CTkFrame(form, height=1, fg_color="transparent")
        self._fee_holder.pack(fill="x")
        self._fee_box = ctk.CTkFrame(self._fee_holder, fg_color="transparent")
        self._t_fee_combo = _inputs(self._fee_box, ("Frais (Ar)", self._t_fee, None),
                                    ("Budget qui paie les frais", self._t_fee_budget, ()))[1]
        self._fee_shown = False
        choice = tinted(form, t.SURFACE)
        choice.pack(fill="x", padx=20, pady=(0, 14))
        label(choice, "Transférer par budget ?", "strong").pack(anchor="w", padx=14, pady=(10, 0))
        label(choice, "Non : l'argent passe par le budget par défaut de chaque portefeuille.", "muted").pack(
            anchor="w", padx=14)
        segmented(choice, self._t_mode, ("Non", BY_BUDGET), 300).pack(anchor="w", padx=14, pady=(8, 12))
        self._transfer_holder = ctk.CTkFrame(form, height=1, fg_color="transparent")
        self._transfer_holder.pack(fill="x")
        self._transfer_box = ctk.CTkFrame(self._transfer_holder, fg_color="transparent")
        inner = ctk.CTkFrame(self._transfer_box, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=(0, 10))
        self._transfer_table = Table(inner, _TRANSFER_COLUMNS, height=3)
        actions = ctk.CTkFrame(self._transfer_box, fg_color="transparent")
        actions.pack(fill="x", padx=20, pady=(0, 12))
        for caption, build in (("Budget source", lambda p: self._keep("_t_source_combo",
                                                                      combo(p, self._t_source, 200))),
                               ("Budget récepteur", lambda p: self._keep("_t_receiver_combo",
                                                                         combo(p, self._t_receiver, 200))),
                               ("Montant (vide = tout le reste)", lambda p: entry(p, self._t_line, 170))):
            holder = field(actions, caption)
            holder.pack(side="left", padx=(0, 10))
            build(holder).pack(anchor="w")
        button(actions, "+ Ajouter", self._act("on_add_transfer_line"), "secondary", 110).pack(
            side="left", padx=(0, 8), pady=(22, 0))
        button(actions, "Retirer la ligne", self._act("on_remove_transfer_line"), "danger", 150).pack(
            side="left", pady=(22, 0))
        self._transfer_notice = _Popup(self._transfer_box, t.AMBER_LIGHT, t.AMBER_DARK, padx=20)
        self._transfer_shown = False
        self._form_footer(form, "Ajouter à la liste", "on_add_transfer")

    def get_transfer_form(self) -> TransferForm:
        return TransferForm(self._t_date.get(), self._t_amount.get(), self._t_target.get(), self._t_fee.get(),
                            self._t_fee_budget.get(), self._t_mode.get() == BY_BUDGET, self._t_source.get(),
                            self._t_line.get(), self._t_receiver.get(), self._t_fees.get() == WITH_FEE)

    def _show_fee_fields(self) -> None:
        wanted = self._t_fees.get() == WITH_FEE
        if wanted and not self._fee_shown:
            self._fee_box.pack(fill="x")
        elif not wanted and self._fee_shown:
            self._fee_box.pack_forget()
        self._fee_shown = wanted

    def clear_transfer_form(self) -> None:
        self._t_amount.set("")
        self._t_fee.set("")
        self._t_line.set("")
        self._t_fees.set(NO_FEE)

    def show_transfer_basket(self, rows: Sequence[Row], notice: str, visible: bool) -> None:
        if visible and not self._transfer_shown:
            self._transfer_box.pack(fill="x")
        elif not visible and self._transfer_shown:
            self._transfer_box.pack_forget()
        self._transfer_shown = visible
        self._transfer_table.show(rows)
        self._transfer_notice.show(notice)

    def get_transfer_basket_selection(self) -> list[str]:
        return self._transfer_table.selected_ids()

    def _form_footer(self, form, submit_text: str, method: str) -> None:
        foot = ctk.CTkFrame(form, fg_color="transparent")
        foot.pack(fill="x", padx=20, pady=(0, 18))
        button(foot, submit_text, self._act(method), "primary", 190).pack(side="right")
        button(foot, "Retour", self._back_from_form, "secondary", 110).pack(side="right", padx=(0, 10))

    # ---- écran 4 : récapitulatif et vérification du solde ----------------------------------------------------------
    def _build_review(self, screen) -> None:
        _screen_header(screen, "Récapitulatif", "Saisissez, vérifiez, puis enregistrez",
                       ("← Retour aux transactions", self._go("list"), "secondary"))
        columns = ctk.CTkFrame(screen, fg_color="transparent")
        columns.pack(fill="x")
        columns.grid_columnconfigure(0, weight=1)
        columns.grid_columnconfigure(1, weight=0)

        left = ctk.CTkFrame(columns, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 18))
        self._build_quick_entry(left)
        head = ctk.CTkFrame(left, fg_color="transparent")
        head.pack(fill="x", pady=(0, 8))
        self._pending_title = label(head, "", "heading")
        self._pending_title.pack(side="left")
        button(head, "⇄ Transfert", self._go_form("transfer"), "secondary", 140).pack(side="right")
        self._pending = Table(left, _PENDING_COLUMNS, height=5)
        buttons = ctk.CTkFrame(left, fg_color="transparent")
        buttons.pack(fill="x", pady=(8, 0))
        button(buttons, "Modifier le montant", self._act("on_edit_pending"), "secondary", 170).pack(side="left")
        button(buttons, "Supprimer", self._act("on_remove_pending"), "danger", 110).pack(side="left", padx=(8, 0))
        label(left, "Sélectionnez une ligne pour la modifier ou la supprimer (un transfert se supprime en entier).",
              "muted", wraplength=520).pack(anchor="w", pady=(8, 0))

        check = card(columns, fg=t.SURFACE)
        check.grid(row=0, column=1, sticky="n")
        label(check, "Vérification du solde", "heading").pack(anchor="w", padx=16, pady=(14, 6))
        label(check, "Solde calculé (avec la liste)", "muted").pack(anchor="w", padx=16)
        self._computed = ctk.CTkLabel(check, text="", font=t.font(20, "bold"), text_color=t.TEXT, anchor="w")
        self._computed.pack(anchor="w", padx=16, pady=(0, 10))
        label(check, "Solde réel (argent compté)", "muted").pack(anchor="w", padx=16, pady=(0, 4))
        entry(check, self._real, 280).pack(padx=16)
        self._check_box = tinted(check, t.SURFACE)
        self._check_box.pack(fill="x", padx=16, pady=12)
        self._check_message = label(self._check_box, "", "strong", color=t.MUTED, wraplength=250)
        self._check_message.pack(anchor="w", padx=12, pady=8)
        button(check, "Enregistrer en brouillon", self._act("on_save_draft"), "secondary").pack(fill="x", padx=16)
        button(check, "Valider et enregistrer", self._act("on_validate"), "primary").pack(
            fill="x", padx=16, pady=(8, 14))
        label(check, "Si le solde ne concorde pas : que faire de l'écart ?", "muted", wraplength=280).pack(
            anchor="w", padx=16)
        button(check, "Ajouter une transaction oubliée", self._go("choice"), "secondary").pack(
            fill="x", padx=16, pady=(6, 0))
        button(check, "Créer un ajustement", self._act("on_adjust"), "secondary").pack(fill="x", padx=16, pady=(6, 0))
        button(check, "Valider quand même", self._act("on_validate_anyway"), "secondary").pack(
            fill="x", padx=16, pady=(6, 16))

    def _build_quick_entry(self, parent) -> None:
        """Saisie rapide : date, libellé, montant, dépense ou versement, budget. Entrée valide ; le libellé et le
        montant se vident pour enchaîner, la date et le budget restent (on saisit souvent plusieurs opérations du même
        jour, dans le même budget)."""
        box = card(parent)
        box.pack(fill="x", pady=(0, 14))
        label(box, "Saisie rapide", "heading").pack(anchor="w", padx=16, pady=(12, 0))
        label(box, "Un versement va en entier au budget choisi. Pour le répartir sur plusieurs budgets : "
                   "«\u00a0Ajouter une transaction oubliée\u00a0».", "muted", wraplength=520).pack(
            anchor="w", padx=16, pady=(0, 8))
        first = ctk.CTkFrame(box, fg_color="transparent")
        first.pack(fill="x", padx=16, pady=(0, 8))
        second = ctk.CTkFrame(box, fg_color="transparent")
        second.pack(fill="x", padx=16, pady=(0, 14))
        add = self._act("on_add_quick")
        holder = field(first, "Date")
        holder.pack(side="left", padx=(0, 10))
        date_entry(holder, self._q_date, 140, on_submit=add).pack(anchor="w")
        is_deposit = lambda: self._q_kind.get() == QUICK_DEPOSIT  # noqa: E731
        label_spec = self._label_suggest(is_deposit, self._q_amount, lambda: self._q_amount_entry)
        amount_spec = self._amount_suggest(is_deposit, self._q_label)
        for caption, width, variable, attribute, spec in (
                ("Libellé", 210, self._q_label, "_q_label_entry", label_spec),
                ("Montant (Ar)", 130, self._q_amount, "_q_amount_entry", amount_spec)):
            holder = field(first, caption)
            holder.pack(side="left", padx=(0, 10))
            widget = self._keep(attribute, autocomplete_entry(holder, variable, width, spec.provider, spec.on_pick,
                                                              on_submit=add))
            widget.pack(anchor="w")
        holder = field(second, "Type")
        holder.pack(side="left", padx=(0, 10))
        segmented(holder, self._q_kind, QUICK_KINDS, 190).pack(anchor="w")
        holder = field(second, "Budget")
        holder.pack(side="left", padx=(0, 10))
        self._q_budget_combo = combo(holder, self._q_budget, 200)
        self._q_budget_combo.pack(anchor="w")
        button(second, "+ Ajouter", add, "primary", 110).pack(side="left", pady=(22, 0))

    # ---- autocomplétion des libellés et des montants -------------------------------------------------------------
    def show_label_suggestions(self, entries: Sequence[LabelEntry]) -> None:
        self._label_entries = list(entries)

    def _label_suggest(self, is_deposit: Callable[[], bool], amount_variable, amount_field: Callable[[], object]) -> _Suggest:
        """Libellés déjà saisis ; en choisir un remplit aussi le montant, puis le curseur passe au champ montant."""
        def picked(choice: Choice) -> None:
            if choice.amount is not None:
                amount_variable.set(format_number(choice.amount))
            target = amount_field()
            if target is not None:
                target.focus_set()
        return _Suggest(lambda typed: label_choices(self._label_entries, typed, is_deposit()), picked)

    def _amount_suggest(self, is_deposit: Callable[[], bool], label_variable) -> _Suggest:
        """Montants déjà saisis pour le libellé qui est dans le champ libellé."""
        return _Suggest(lambda typed: amount_choices(self._label_entries, label_variable.get(), typed, is_deposit()))

    def get_quick_form(self) -> QuickEntryForm:
        return QuickEntryForm(self._q_label.get(), self._q_amount.get(), self._q_kind.get(), self._q_date.get(),
                              self._q_budget.get())

    def clear_quick_form(self) -> None:
        self._q_label.set("")
        self._q_amount.set("")
        self._q_label_entry.focus_set()

    def show_pending(self, title: str, rows: Sequence[Row]) -> None:
        self._pending_title.configure(text=title)
        self._pending.show(rows)

    def get_pending_selection(self) -> list[str]:
        return self._pending.selected_ids()

    def get_real_balance_text(self) -> str:
        return self._real.get()

    def clear_real_balance(self) -> None:
        self._real.set("")

    def show_check(self, computed_text: str, message: str, tone: str) -> None:
        background, color = _TONES.get(tone, _TONES["none"])
        self._computed.configure(text=computed_text)
        self._check_box.configure(fg_color=background)
        self._check_message.configure(text=message, text_color=color)
