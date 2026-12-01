"""Onglet « Solde par date » : filtre sur une période (Du / Au)."""
import datetime as dt
import unittest
from unittest.mock import MagicMock

from suivi.adapters.driving.gui.contract.interfaces import BalanceView, Dialogs
from suivi.adapters.driving.gui.controllers.balances import BalanceController
from suivi.adapters.driving.gui.formatting import format_ar
from suivi.application.ports.inbound import EventSource, QueryBalances
from suivi.domain.services.balances import DayBalance

D = dt.date
DAYS = [DayBalance(D(2026, 11, 1), 10000, 0, 10000),
        DayBalance(D(2026, 11, 5), 0, 3000, 7000),
        DayBalance(D(2026, 11, 9), 2000, 500, 8500)]


class BalanceFilterTest(unittest.TestCase):
    def setUp(self):
        self.view = MagicMock(spec=BalanceView)
        self.dialogs = MagicMock(spec=Dialogs)
        self.balances = MagicMock(spec=QueryBalances)
        self.balances.balance_by_date.return_value = DAYS
        self.view.get_period.return_value = ("01/11/2026", "09/11/2026")
        self.controller = BalanceController(MagicMock(spec=EventSource), self.dialogs, self.view, self.balances)

    def shown_dates(self):
        return [row.values[0] for row in self.view.show_rows.call_args[0][0]]

    def test_la_vue_est_branchee_au_controleur(self):
        self.view.set_listener.assert_called_once_with(self.controller)

    def test_par_defaut_toute_la_periode_du_portefeuille(self):
        self.controller.refresh()
        self.view.set_period.assert_called_once_with("01/11/2026", "09/11/2026")
        self.assertEqual(len(self.view.show_rows.call_args[0][0]), 3)
        self.view.show_totals.assert_called_once_with(
            f"3 jour(s) affiché(s) sur 3 · Dépôts {format_ar(12000)} · Dépenses {format_ar(3500)}")

    def test_filtrer_garde_le_solde_du_livre_entier(self):
        self.controller.refresh()
        self.view.get_period.return_value = ("02/11/2026", "08/11/2026")
        self.controller.on_filter_changed()
        (row,) = self.view.show_rows.call_args[0][0]
        self.assertEqual(row.values, ("05/11/2026", format_ar(0), format_ar(3000), format_ar(7000)))
        self.assertIn("1 jour(s) affiché(s) sur 3", self.view.show_totals.call_args[0][0])

    def test_les_bornes_sont_incluses(self):
        self.view.get_period.return_value = ("05/11/2026", "09/11/2026")
        self.controller.on_filter_changed()
        self.assertEqual(self.shown_dates(), ["05/11/2026", "09/11/2026"])

    def test_un_rafraichissement_ne_remet_pas_la_periode_filtree(self):
        self.controller.on_filter_changed()
        self.view.set_period.reset_mock()
        self.controller.refresh()                                       # par exemple après l'ajout d'une transaction
        self.view.set_period.assert_not_called()

    def test_tout_afficher_remet_toute_la_periode(self):
        self.view.get_period.return_value = ("05/11/2026", "05/11/2026")
        self.controller.on_filter_changed()
        self.view.get_period.return_value = ("01/11/2026", "09/11/2026")
        self.controller.on_filter_reset()
        self.view.set_period.assert_called_with("01/11/2026", "09/11/2026")
        self.assertEqual(len(self.view.show_rows.call_args[0][0]), 3)

    def test_periode_a_l_envers_est_refusee(self):
        self.view.get_period.return_value = ("09/11/2026", "01/11/2026")
        self.controller.on_filter_changed()
        self.dialogs.warning.assert_called_once()
        self.view.show_rows.assert_not_called()

    def test_date_illisible_est_refusee(self):
        self.view.get_period.return_value = ("32/13/2026", "01/11/2026")
        self.controller.on_filter_changed()
        self.dialogs.warning.assert_called_once()

    def test_portefeuille_sans_transaction_ne_fait_pas_d_erreur(self):
        self.balances.balance_by_date.return_value = []
        self.view.get_period.return_value = ("", "")
        self.controller.refresh()
        self.dialogs.warning.assert_not_called()
        self.view.show_rows.assert_called_once_with([])
        self.view.set_period.assert_not_called()


if __name__ == "__main__":
    unittest.main()
