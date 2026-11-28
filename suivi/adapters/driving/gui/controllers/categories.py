from __future__ import annotations

from .....application.ports.inbound import EventSource, ManageCategories
from ..contract.dto import FieldSpec, Row
from ..contract.interfaces import CategoryManagerListener, CategoryManagerView, Dialogs
from ..formatting import format_ar
from ..parsing import parse_non_negative_int
from .base import Controller


class CategoriesController(Controller, CategoryManagerListener):
    """Onglet « Catégories » : ajouter, modifier, supprimer."""

    def __init__(self, events: EventSource, dialogs: Dialogs, view: CategoryManagerView,
                 categories: ManageCategories):
        super().__init__(events, dialogs)
        self._view = view
        self._categories = categories
        self._shown = []   # catégories affichées, dans l'ordre (l'identifiant d'une ligne = sa position)
        view.set_listener(self)

    def refresh(self) -> None:
        self._shown = self._categories.list_categories()
        self._view.show_categories([
            Row(str(i), (c.name, c.usage, format_ar(c.daily_budget) if c.daily_budget else "—",
                         format_ar(c.opening_balance) if c.opening_balance else "—"))
            for i, c in enumerate(self._shown)])

    def on_budgets_changed(self) -> None:
        self.refresh()

    def _selected(self):
        selected = self._view.get_selected_id()
        if selected is None:
            self._dialogs.info("Catégories", "Sélectionnez d'abord une catégorie dans la liste.")
            return None
        return self._shown[int(selected)]

    def on_add(self) -> None:
        name = self._view.get_new_name().strip()
        if not name:
            return
        with self.guard("Catégories"):
            self._categories.add(name, parse_non_negative_int(self._view.get_new_balance_text()))
            self._view.clear_new_name()
            self._warn_if_openings_exceed()

    def on_edit(self) -> None:
        category = self._selected()
        if category is None:
            return
        values = self._dialogs.ask_values("Modifier la catégorie", f"Modifier « {category.name} »", [
            FieldSpec("Nom", category.name),
            FieldSpec("Budget par jour (Ar, 0 = aucun)", str(category.daily_budget), "amount"),
            FieldSpec("Solde de départ (Ar)", str(category.opening_balance), "amount")])
        if values is None:
            return
        with self.guard("Catégories"):
            new, budget = values[0].strip(), parse_non_negative_int(values[1])
            opening = parse_non_negative_int(values[2])
            if (new, budget, opening) == (category.name, category.daily_budget, category.opening_balance):
                return
            self._categories.update(category.name, new, budget, opening)
            self._warn_if_openings_exceed()

    def _warn_if_openings_exceed(self) -> None:
        excess = self._categories.openings_excess()
        if excess:
            self._dialogs.warning("Soldes de départ", f"Les soldes de départ des catégories dépassent de "
                                                      f"{format_ar(excess)} le solde initial du portefeuille.\n"
                                                      "Vérifiez le solde initial du portefeuille (onglet Portefeuilles).")

    def on_delete(self) -> None:
        category = self._selected()
        if category is None:
            return
        if category.usage:
            self._dialogs.warning(
                "Suppression impossible",
                f"La catégorie « {category.name} » est utilisée par {category.usage} transaction(s).\n"
                "Renommez-la, ou supprimez d'abord ces transactions.")
            return
        if not self._dialogs.confirm("Supprimer", f"Supprimer la catégorie « {category.name} » ?"):
            return
        with self.guard("Catégories"):
            self._categories.remove(category.name)
