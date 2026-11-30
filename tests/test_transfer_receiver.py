"""Budget RÉCEPTEUR d'un transfert (choisi dans le portefeuille destinataire) et suppression d'une opération
enregistrée depuis la page « Transactions » (qui remplace l'onglet « Saisie »)."""
import unittest
from unittest.mock import MagicMock

from suivi.adapters.driving.gui.contract.dto import PageFilter, TransferForm
from suivi.adapters.driving.gui.contract.interfaces import TransactionsPageView
from suivi.application.use_cases.transactions_page import DEFAULT_BUDGET
from suivi.bootstrap import build_application
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.wallet import WalletCatalog, WalletRef
from tests.fakes import make_ports, make_ui
from tests.test_transactions_page_flow import especes, principal


def destination() -> Ledger:
    ledger = especes()
    ledger.add_category("Transport")
    return ledger


class ReceiverBudgetTest(unittest.TestCase):
    def setUp(self):
        self.ports, self.ui = make_ports(), make_ui()
        self.ports.ledgers.stored["principal"] = principal()
        self.ports.ledgers.stored["especes"] = destination()
        self.ports.registry.catalog = WalletCatalog((WalletRef("Principal", "principal"),
                                                     WalletRef("Espèces", "especes")), "Principal")
        self.view = self.ui.transactions_page = MagicMock(spec=TransactionsPageView)
        self.view.get_filters.return_value = PageFilter()
        self.view.get_selected_operation.return_value = None
        self.view.get_real_balance_text.return_value = ""
        self.view.get_pending_selection.return_value = []
        self.view.get_deposit_form.return_value = MagicMock(total="0")
        self.form()
        self.app = build_application(self.ui, self.ports, "/export")
        self.app.start()
        self.page = self.view.set_listener.call_args[0][0]
        self.use_case = next(c for c in self.app.controllers if hasattr(c, "_page"))._page

    def form(self, **changes):
        values = dict(date="05/11/2026", amount="20 000", target="Espèces", fee="0", fee_budget=DEFAULT_BUDGET,
                      by_budget=True, source_budget="Nourriture", line_amount="5 000", target_budget="")
        values.update(changes)
        self.view.get_transfer_form.return_value = TransferForm(**values)

    # ---- cas d'usage -------------------------------------------------------------------------------------------
    def test_budgets_recepteurs_possibles(self):
        self.assertEqual(self.use_case.destination_budgets("Espèces"), [DEFAULT_BUDGET, "Nourriture", "Transport"])
        with self.assertRaises(DomainError):
            self.use_case.destination_budgets("Principal")            # le portefeuille ouvert n'est pas un destinataire

    def test_ligne_avec_budget_recepteur_choisi(self):
        line = self.use_case.transfer_line("Espèces", "Nourriture", 5000, "Transport")
        self.assertEqual((line.source, line.target, line.amount), ("Nourriture", "Transport", 5000))
        auto = self.use_case.transfer_line("Espèces", "Nourriture", 5000)             # même nom
        self.assertEqual(auto.target, "Nourriture")
        default = self.use_case.transfer_line("Espèces", "Loyer", 5000)               # pas d'équivalent
        self.assertEqual(default.target, DEFAULT_BUDGET)
        explicit_default = self.use_case.transfer_line("Espèces", "Nourriture", 5000, DEFAULT_BUDGET)
        self.assertEqual(explicit_default.target, DEFAULT_BUDGET)

    def test_budget_recepteur_inconnu_refuse(self):
        with self.assertRaises(DomainError) as caught:
            self.use_case.transfer_line("Espèces", "Nourriture", 5000, "Loyer")       # « Loyer » n'existe pas là-bas
        self.assertIn("Espèces", str(caught.exception))

    # ---- contrôleur -----------------------------------------------------------------------------------------------
    def test_la_liste_des_budgets_recepteurs_suit_le_portefeuille_et_la_source(self):
        self.page.on_transfer_route_changed()
        self.view.set_receiver_budgets.assert_called_with([DEFAULT_BUDGET, "Nourriture", "Transport"], "Nourriture")
        self.form(source_budget="Loyer")                       # pas d'équivalent : on présélectionne le budget par défaut
        self.page.on_transfer_route_changed()
        self.view.set_receiver_budgets.assert_called_with([DEFAULT_BUDGET, "Nourriture", "Transport"], DEFAULT_BUDGET)
        self.form(target="")                                   # aucun destinataire
        self.page.on_transfer_route_changed()
        self.view.set_receiver_budgets.assert_called_with([], DEFAULT_BUDGET)

    def test_transfert_par_budget_vers_le_budget_recepteur_choisi(self):
        self.form(target_budget="Transport")
        self.page.on_add_transfer_line()
        rows, _notice, _visible = self.view.show_transfer_basket.call_args[0]
        self.assertEqual(rows[0].values, ("Nourriture", "Transport", "5 000 Ar"))
        self.page.on_add_transfer()
        self.page.on_validate()
        arrived = [(t.category, t.amount) for t in self.ports.ledgers.stored["especes"].transactions]
        self.assertEqual(sorted(arrived), sorted([("Transport", 5000), (DEFAULT_BUDGET, 15000)]))
        left = [(t.category, t.amount) for t in self.ports.ledgers.stored["principal"].transactions
                if t.label == "Transfert vers Espèces"]
        self.assertEqual(sorted(left), sorted([("Nourriture", 5000), ("Loyer", 15000)]))   # budget par défaut vide

    def test_budget_recepteur_vide_garde_le_comportement_automatique(self):
        self.form(target_budget="")
        self.page.on_add_transfer_line()
        self.assertEqual(self.view.show_transfer_basket.call_args[0][0][0].values[:2], ("Nourriture", "Nourriture"))

    def test_budget_recepteur_inconnu_donne_un_avertissement(self):
        self.form(target_budget="Loyer")
        self.page.on_add_transfer_line()
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self.view.show_transfer_basket.call_args[0][0], [])        # rien n'a été ajouté au panier

    # ---- suppression d'une opération enregistrée -----------------------------------------------------------------
    def test_supprimer_une_operation_enregistree(self):
        self.page.on_filter_changed()
        rows = self.view.show_history.call_args[0][0]
        index = next(r.id for r in rows if r.values[1] == "Versement")           # la paie du 20/10 : 2 lignes
        self.view.get_selected_operation.return_value = index
        self.ui.dialogs.confirm.return_value = True
        self.page.on_remove_operation()
        self.assertEqual(len(self.ports.ledgers.stored["principal"].transactions), 2)   # les 2 dépôts ont disparu
        self.assertIn("Paie", self.ui.dialogs.confirm.call_args[0][1])
        self.assertEqual([r.values[1] for r in self.view.show_history.call_args[0][0]], ["Dépense", "Dépense"])

    def test_suppression_annulee_ou_sans_selection(self):
        self.page.on_remove_operation()                                         # rien de sélectionné
        self.ui.dialogs.info.assert_called()
        self.page.on_filter_changed()
        self.view.get_selected_operation.return_value = "0"
        self.ui.dialogs.confirm.return_value = False
        self.page.on_remove_operation()
        self.assertEqual(len(self.ports.ledgers.stored["principal"].transactions), 4)
        with self.assertRaises(DomainError):
            self.use_case.remove_saved([])


class NavigationAfterOpeningTest(unittest.TestCase):
    def test_ouvrir_un_portefeuille_va_a_la_page_transactions_ou_a_saisie(self):
        for has_transactions, expected_name in ((True, "TRANSACTIONS"), (False, "ENTRY")):
            ports, ui = make_ports(), make_ui()
            ui.navigator.has_tab.side_effect = lambda tab: tab.name != "TRANSACTIONS" or has_transactions
            build_application(ui, ports, "/export").start()
            listener = ui.wallets.set_listener.call_args[0][0]
            ui.wallets.get_selected_id.return_value = "0"
            listener.on_open()
            self.assertEqual(ui.navigator.show_tab.call_args[0][0].name, expected_name)


if __name__ == "__main__":
    unittest.main()
