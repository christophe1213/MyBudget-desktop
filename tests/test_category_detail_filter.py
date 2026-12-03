"""Onglet « Détail par catégorie » : filtres catégorie, jour précis et période (Du / Au), cumulables."""
import datetime as dt
import unittest
from unittest.mock import MagicMock

from suivi.adapters.driving.gui.contract.dto import ALL
from suivi.adapters.driving.gui.contract.interfaces import CategoryDetailView, Dialogs
from suivi.adapters.driving.gui.controllers.balances import CategoryDetailController
from suivi.adapters.driving.gui.formatting import format_ar
from suivi.application.ports.inbound import EventSource, QueryBalances
from suivi.domain.services.balances import CategoryBalance

D = dt.date
DETAILS = [CategoryBalance(D(2026, 11, 1), "Nourriture", 20000, 0, 20000, 20000),
           CategoryBalance(D(2026, 11, 1), "Transport", 5000, 0, 5000, 5000),
           CategoryBalance(D(2026, 11, 5), "Nourriture", 0, 3000, -3000, 17000),
           CategoryBalance(D(2026, 11, 9), "Transport", 0, 1500, -1500, 3500),
           CategoryBalance(D(2026, 11, 20), "Nourriture", 4000, 500, 3500, 20500)]


class CategoryDetailFilterTest(unittest.TestCase):
    def setUp(self):
        self.view = MagicMock(spec=CategoryDetailView)
        self.dialogs = MagicMock(spec=Dialogs)
        self.balances = MagicMock(spec=QueryBalances)
        self.balances.category_balances.return_value = DETAILS
        self.balances.categories.return_value = ["Nourriture", "Transport"]
        self.balances.transaction_dates.return_value = [r.date for r in DETAILS]
        self.view.get_filters.return_value = (ALL, ALL)
        self.view.get_period.return_value = ("", "")
        self.controller = CategoryDetailController(MagicMock(spec=EventSource), self.dialogs, self.view, self.balances)

    def shown(self):
        return [(row.values[0], row.values[1]) for row in self.view.show_rows.call_args[0][0]]

    def period(self, start="", end=""):
        self.view.get_period.return_value = (start, end)
        self.controller.on_filter_changed()

    def test_sans_filtre_tout_est_affiche(self):
        self.controller.refresh()
        self.assertEqual(len(self.shown()), 5)
        self.view.set_filter_options.assert_called_once()

    def test_du_seul_et_au_seul(self):
        self.period(start="05/11/2026")
        self.assertEqual([d for d, _c in self.shown()], ["05/11/2026", "09/11/2026", "20/11/2026"])
        self.period(end="05/11/2026")
        self.assertEqual([d for d, _c in self.shown()], ["01/11/2026", "01/11/2026", "05/11/2026"])

    def test_les_bornes_sont_incluses(self):
        self.period("05/11/2026", "09/11/2026")
        self.assertEqual(self.shown(), [("05/11/2026", "Nourriture"), ("09/11/2026", "Transport")])
        self.period("05/11/2026", "05/11/2026")                                  # un seul jour
        self.assertEqual(self.shown(), [("05/11/2026", "Nourriture")])

    def test_les_filtres_se_cumulent(self):
        self.view.get_filters.return_value = ("Transport", ALL)
        self.period("02/11/2026", "30/11/2026")
        self.assertEqual(self.shown(), [("09/11/2026", "Transport")])
        self.view.get_filters.return_value = ("Nourriture", "20/11/2026")       # jour précis + période
        self.period("01/11/2026", "10/11/2026")
        self.assertEqual(self.shown(), [])                                       # ce jour est hors de la période
        self.period("01/11/2026", "30/11/2026")
        self.assertEqual(self.shown(), [("20/11/2026", "Nourriture")])

    def test_le_solde_cumule_reste_celui_de_tout_l_historique(self):
        self.period("05/11/2026", "05/11/2026")
        (row,) = self.view.show_rows.call_args[0][0]
        self.assertEqual(row.values[-1], format_ar(17000))                       # 20 000 − 3 000, pas −3 000

    def test_totaux_de_la_periode(self):
        self.period("05/11/2026", "20/11/2026")
        text = self.view.show_totals.call_args[0][0]
        self.assertIn(f"dépôts : {format_ar(4000)}", text)
        self.assertIn(f"dépenses : {format_ar(5000)}", text)
        self.assertIn(f"net : {format_ar(-1000)}", text)

    def test_periode_a_l_envers_ou_illisible_est_refusee(self):
        self.controller.refresh()
        self.view.show_rows.reset_mock()
        self.period("09/11/2026", "01/11/2026")
        self.period("32/13/2026", "")
        self.assertEqual(self.dialogs.warning.call_count, 2)
        self.view.show_rows.assert_not_called()                                  # le tableau précédent reste affiché

    def test_tout_afficher_remet_tous_les_filtres(self):
        self.view.get_filters.return_value = ("Transport", "09/11/2026")
        self.period("05/11/2026", "09/11/2026")
        self.view.get_filters.return_value = (ALL, ALL)                           # la vue a été remise à zéro
        self.view.get_period.return_value = ("", "")
        self.controller.on_filter_reset()
        self.view.set_filters.assert_called_with(ALL, ALL)
        self.view.set_period.assert_called_with("", "")
        self.assertEqual(len(self.shown()), 5)

    def test_un_rafraichissement_garde_la_periode(self):
        self.period("05/11/2026", "09/11/2026")
        self.view.set_period.reset_mock()
        self.controller.refresh()                                                # par exemple après une nouvelle transaction
        self.view.set_period.assert_not_called()
        self.assertEqual(len(self.shown()), 2)


if __name__ == "__main__":
    unittest.main()
