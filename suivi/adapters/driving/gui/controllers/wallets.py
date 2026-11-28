from __future__ import annotations

import os

from .....application.ports.inbound import EventSource, ManageWallets
from .....application.dto import WalletImportPreview
from ..contract.dto import FieldSpec, Row, Tab, TableSection
from ..contract.interfaces import Dialogs, Navigator, WalletsListener, WalletsView
from ..formatting import format_ar, format_date
from ..parsing import parse_non_negative_int
from .base import Controller


MAX_PREVIEW_ROWS = 1000   # lignes de transactions affichées dans la fenêtre de validation (le reste est résumé)


class WalletsController(Controller, WalletsListener):
    """Onglet « Portefeuilles » : un portefeuille = un livre de comptes, avec son propre stockage."""

    def __init__(self, events: EventSource, dialogs: Dialogs, view: WalletsView, wallets: ManageWallets,
                 navigator: Navigator, export_dir: str = ""):
        super().__init__(events, dialogs)
        self._view = view
        self._wallets = wallets
        self._navigator = navigator
        self._export_dir = export_dir
        self._names: list[str] = []
        view.set_listener(self)

    def refresh(self) -> None:
        summaries = self._wallets.summaries()
        self._names = [s.name for s in summaries]
        self._view.show_options(bool(self._wallets.link_patterns()),
                                "Supprimer" if self._wallets.removal_deletes_data() else "Retirer de la liste")
        rows, total = [], 0
        for i, s in enumerate(summaries):
            mark = "● " if s.active else ""
            if s.balance is None:
                rows.append(Row(str(i), (mark + s.name, s.display or s.location, "—", "introuvable")))
            else:
                total += s.balance
                rows.append(Row(str(i), (mark + s.name, s.display or s.location, s.transaction_count,
                                         format_ar(s.balance))))
        self._view.show_wallets(rows, f"Solde total de tous les portefeuilles : {format_ar(total)}")

    def on_catalog_changed(self) -> None:
        self.refresh()

    def _selected_name(self, interactive: bool = True):
        selected = self._view.get_selected_id()
        if selected is None:
            if interactive:
                self._dialogs.info("Portefeuilles", "Sélectionnez d'abord un portefeuille dans la liste.")
            return None
        return self._names[int(selected)]

    def _show_transactions(self) -> None:
        """Là où on enregistre des transactions : la page « Transactions », ou « Saisie » (interface classique)."""
        self._navigator.show_tab(Tab.TRANSACTIONS if self._navigator.has_tab(Tab.TRANSACTIONS) else Tab.ENTRY)

    # ---- actions ------------------------------------------------------------------------------------
    def on_open(self, interactive: bool = True) -> None:
        name = self._selected_name(interactive)
        if name is None:
            return
        with self.guard("Portefeuille illisible"):
            self._wallets.open(name)
            self._show_transactions()

    def on_new(self) -> None:
        values = self._dialogs.ask_values("Nouveau portefeuille", "Nouveau portefeuille", [
            FieldSpec("Nom du portefeuille (ex. Banque, Caisse)"), FieldSpec("Solde actuel (Ar)", "0", "amount")])
        if values is None:
            return
        with self.guard("Portefeuilles"):
            ref = self._wallets.create(values[0].strip(), parse_non_negative_int(values[1]))
            self._navigator.show_tab(Tab.CATEGORIES)  # à remplir pour ce portefeuille
            self._dialogs.info("Portefeuille créé",
                               f"Portefeuille « {ref.name} » créé.\n"
                               "Ajoutez ses catégories dans l'onglet « Catégories ».")

    def on_link_file(self) -> None:
        path = self._dialogs.ask_open_file("Choisir un fichier de transactions", self._wallets.link_patterns())
        if not path:
            return
        with self.guard("Portefeuilles"):
            location = self._wallets.prepare_link(path)
            name = self._dialogs.ask_text("Nom du portefeuille", "Nom du portefeuille :",
                                          os.path.splitext(os.path.basename(path))[0])
            if name is None:
                return
            self._wallets.link(name.strip(), location)

    def on_edit(self) -> None:
        old = self._selected_name()
        if old is None:
            return
        current = next(s.initial_balance for s in self._wallets.summaries() if s.name == old)
        if current is None:
            self._dialogs.warning("Portefeuilles", f"Le stockage de « {old} » est introuvable : "
                                                   "il ne peut pas être modifié.")
            return
        values = self._dialogs.ask_values("Modifier le portefeuille", f"Modifier « {old} »", [
            FieldSpec("Nom", old), FieldSpec("Solde initial (Ar)", str(current), "amount")])
        if values is None:
            return
        with self.guard("Portefeuilles"):
            new, amount = values[0].strip(), parse_non_negative_int(values[1])
            if (new, amount) != (old, current):
                self._wallets.update(old, new, amount)

    def on_remove(self) -> None:
        name = self._selected_name()
        if name is None:
            return
        if len(self._names) == 1:
            self._dialogs.warning("Portefeuilles", "Impossible de retirer le dernier portefeuille.")
            return
        if self._wallets.removal_deletes_data():
            confirmed = self._dialogs.confirm(
                "Supprimer", f"Supprimer définitivement « {name} » avec toutes ses transactions et catégories ?\n"
                              "Pour en garder une copie, exportez-le d'abord vers Excel.")
        else:
            confirmed = self._dialogs.confirm("Retirer", f"Retirer « {name} » de la liste ?\n"
                                                         "Le stockage du portefeuille n'est pas supprimé.")
        if not confirmed:
            return
        with self.guard("Portefeuilles"):
            self._wallets.remove(name)

    # ---- fichier Excel : import avec validation, export ---------------------------------------------
    def on_import_file(self) -> None:
        path = self._dialogs.ask_open_file("Choisir un classeur Excel à importer", self._wallets.import_patterns())
        if not path:
            return
        with self.guard("Import impossible"):
            preview = self._wallets.preview_wallet_import(path)      # rien n'est encore créé
            if not self._dialogs.confirm_sections(
                    "Valider l'import", f"Créer un nouveau portefeuille depuis « {os.path.basename(path)} » ?",
                    self._import_notes(preview), self._import_sections(preview), "Importer"):
                return
            name = self._dialogs.ask_text("Nom du portefeuille", "Nom du nouveau portefeuille :",
                                          preview.suggested_name)
            if name is None:
                return
            ref = self._wallets.import_wallet(path, name.strip())
            self._show_transactions()
            self._dialogs.info("Portefeuille créé",
                               f"Portefeuille « {ref.name} » créé : {len(preview.transactions)} transaction(s), "
                               f"{len(preview.categories)} catégorie(s).")

    @staticmethod
    def _import_notes(preview: WalletImportPreview) -> list[str]:
        notes = [f"{len(preview.transactions)} transaction(s) · {len(preview.categories)} catégorie(s) · "
                 f"solde initial {format_ar(preview.initial_balance)} · dépôts {format_ar(preview.deposits)} · "
                 f"dépenses {format_ar(preview.expenses)} · solde final {format_ar(preview.balance)}"]
        if preview.deduced_categories:
            notes.append(f"{len(preview.deduced_categories)} catégorie(s) absente(s) de la feuille « Catégories » "
                         "seront créées d'après les transactions.")
        if preview.ignored_rows:
            notes.append(f"Attention : {preview.ignored_rows} ligne(s) du fichier ne seront PAS importées "
                         "(voir l'onglet « Problèmes »).")
        elif preview.issues:
            notes.append(f"Attention : {len(preview.issues)} point(s) à vérifier (onglet « Problèmes »).")
        return notes

    @staticmethod
    def _import_sections(preview: WalletImportPreview) -> list[TableSection]:
        shown = preview.transactions[:MAX_PREVIEW_ROWS]
        rows = [Row(str(i), (format_date(t.date), t.category, t.kind.value, t.label, format_ar(t.amount)))
                for i, t in enumerate(shown)]
        if len(preview.transactions) > len(shown):
            rows.append(Row("more", ("…", "", "", f"… et {len(preview.transactions) - len(shown)} autre(s)", "")))
        sections = [TableSection(f"Transactions ({len(preview.transactions)})",
                                 ("Date", "Catégorie", "Type", "Libellé", "Montant"), tuple(rows),
                                 (95, 150, 90, 280, 120), (4,))]
        categories = tuple(Row(str(i), (c.name, format_ar(c.daily_budget) if c.daily_budget else "—",
                                        format_ar(c.opening_balance) if c.opening_balance else "—", c.usage,
                                        "déduite des transactions" if c.name in preview.deduced_categories
                                        else "feuille « Catégories »"))
                           for i, c in enumerate(preview.categories))
        sections.append(TableSection(f"Catégories ({len(categories)})",
                                     ("Catégorie", "Budget par jour", "Solde de départ", "Transactions", "Origine"),
                                     categories, (170, 130, 130, 100, 220), (1, 2, 3)))
        if preview.issues:
            problems = tuple(Row(str(i), (p.where, "" if p.line is None else p.line, p.message))
                             for i, p in enumerate(preview.issues))
            sections.append(TableSection(f"Problèmes ({len(problems)})", ("Feuille", "Ligne", "Problème"),
                                         problems, (110, 70, 620), (1,)))
        return sections

    def on_export(self) -> None:
        name = self._selected_name()
        if name is None:
            return
        destination = self._dialogs.ask_save_file("Exporter vers Excel", self._export_dir,
                                                  self._wallets.export_file_name(name))
        if not destination:
            return
        with self.guard("Export impossible"):
            self._wallets.export_wallet(name, destination)
            self._dialogs.info("Export terminé", f"Portefeuille « {name} » enregistré dans :\n{destination}")
