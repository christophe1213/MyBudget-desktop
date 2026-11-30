"""Onglet Budget : après le calcul, un autre portefeuille finance les budgets (transfert), chaque budget ayant un
budget source modifiable avant de valider."""
import datetime as dt
import tempfile
import unittest
from unittest.mock import MagicMock

from suivi.adapters.driven.wiring import sqlite_ports
from suivi.adapters.driving.gui.contract.interfaces import BudgetView
from suivi.application.errors import StorageError
from suivi.application.use_cases.transactions_page import DEFAULT_BUDGET
from suivi.bootstrap import build_application
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind
from suivi.domain.model.wallet import WalletCatalog, WalletRef
from tests.fakes import make_ports, make_ui

D = dt.date


def test_wallet() -> Ledger:          # le portefeuille ouvert : « Test »
    return Ledger(categories=["Nourriture", "Transport"], budgets={"Nourriture": 2000, "Transport": 1000})


def bank(balance=100000) -> Ledger:   # la source : « Banque »
    ledger = Ledger(categories=[DEFAULT_BUDGET, "Loyer"])
    ledger.add_transaction(D(2026, 11, 1), DEFAULT_BUDGET, Kind.DEPOSIT, "salaire", balance)
    return ledger


class BudgetTransferTest(unittest.TestCase):
    def setUp(self, with_bank=True):
        self.ports, self.ui = make_ports(), make_ui()
        self.ports.ledgers.stored["test"] = test_wallet()
        wallets = [WalletRef("Test", "test")]
        if with_bank:
            self.ports.ledgers.stored["banque"] = bank()
            wallets.append(WalletRef("Banque", "banque"))
        self.ports.registry.catalog = WalletCatalog(tuple(wallets), "Test")
        self.view = self.ui.budget = MagicMock(spec=BudgetView)
        self.view.get_period.return_value = ("01/12/2026", "03/12/2026")          # 3 jours
        self.view.get_transfer_selection.return_value = []
        self.view.get_selected_id.return_value = None
        self.view.get_transfer_source.return_value = "Banque"
        self.view.get_transfer_fee.return_value = ("", DEFAULT_BUDGET)          # sans frais
        self.app = build_application(self.ui, self.ports, "/export")
        self.app.start()
        self.budget = self.view.set_listener.call_args[0][0]
        self.ui.dialogs.confirm.return_value = True

    def rows(self):
        return [r.values for r in self.view.show_transfer.call_args[0][0]]

    def notice(self):
        return self.view.show_transfer.call_args[0][1]

    def stored(self, location):
        return self.ports.ledgers.stored[location]

    # ---- affichage ---------------------------------------------------------------------------------------------
    def test_les_sources_sont_les_autres_portefeuilles(self):
        self.view.set_transfer_sources.assert_called_with(["Banque"], "Banque")
        self.assertIn("Calculez d'abord", self.notice())

    def test_chaque_budget_a_le_budget_par_defaut_de_la_source(self):
        self.budget.on_calculate()
        self.assertEqual(self.rows(), [("Nourriture", "6 000 Ar", DEFAULT_BUDGET),
                                       ("Transport", "3 000 Ar", DEFAULT_BUDGET)])
        self.assertIn("Banque", self.notice())

    # ---- transfert ---------------------------------------------------------------------------------------------
    def test_transferer_tous_les_budgets(self):
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.assertIn("9 000 Ar", self.ui.dialogs.confirm.call_args[0][1])
        arrived = {(t.category, t.kind, t.amount, t.date, t.label) for t in self.stored("test").transactions}
        self.assertEqual(arrived, {("Nourriture", Kind.DEPOSIT, 6000, D(2026, 12, 1), "Transfert depuis Banque"),
                                   ("Transport", Kind.DEPOSIT, 3000, D(2026, 12, 1), "Transfert depuis Banque")})
        left = [(t.category, t.kind, t.amount, t.label) for t in self.stored("banque").transactions[1:]]
        self.assertEqual(sorted(left), sorted([(DEFAULT_BUDGET, Kind.EXPENSE, 6000, "Transfert vers Test"),
                                               (DEFAULT_BUDGET, Kind.EXPENSE, 3000, "Transfert vers Test")]))
        self.assertEqual(self.view.clear_proposal.call_args[0][0].startswith("Choisissez"), True)   # suggestions périmées

    def test_changer_le_budget_source_avant_de_valider(self):
        bank_with_rent = bank()
        bank_with_rent.add_transaction(D(2026, 11, 1), "Loyer", Kind.DEPOSIT, "loyer", 5000)    # « Loyer » peut payer
        self.ports.ledgers.stored["banque"] = bank_with_rent
        self.budget.on_calculate()
        self.view.get_transfer_selection.return_value = ["1"]                    # « Transport »
        self.ui.dialogs.ask_choice.return_value = "Loyer"
        self.budget.on_change_source_budget()
        title, prompt, choices, current = self.ui.dialogs.ask_choice.call_args[0]
        self.assertEqual((choices, current), ([DEFAULT_BUDGET, "Loyer"], DEFAULT_BUDGET))
        self.assertIn("Transport", prompt)
        self.assertEqual(self.rows(), [("Nourriture", "6 000 Ar", DEFAULT_BUDGET), ("Transport", "3 000 Ar", "Loyer")])
        self.view.get_transfer_selection.return_value = []
        self.budget.on_transfer()
        outgoing = {(t.category, t.amount) for t in self.stored("banque").transactions if t.kind is Kind.EXPENSE}
        self.assertEqual(outgoing, {(DEFAULT_BUDGET, 6000), ("Loyer", 3000)})
        self.ui.dialogs.ask_covers.assert_not_called()                          # chaque budget source suffit

    def test_ne_transferer_que_les_budgets_selectionnes(self):
        self.budget.on_calculate()
        self.view.get_transfer_selection.return_value = ["0"]                    # « Nourriture » seulement
        self.budget.on_transfer()
        self.assertEqual([(t.category, t.amount) for t in self.stored("test").transactions], [("Nourriture", 6000)])
        self.assertEqual(len(self.stored("banque").transactions), 2)

    def test_le_montant_retenu_ajuste_est_celui_qui_est_transfere(self):
        self.budget.on_calculate()
        self.view.get_selected_id.return_value = "0"
        self.ui.dialogs.ask_int.return_value = 4000
        self.budget.on_adjust_retained()
        self.assertEqual(self.rows()[0], ("Nourriture", "4 000 Ar", DEFAULT_BUDGET))
        self.budget.on_transfer()
        self.assertEqual(sorted(t.amount for t in self.stored("test").transactions), [3000, 4000])

    def test_un_montant_retenu_a_zero_n_est_pas_transfere(self):
        self.budget.on_calculate()
        self.view.get_selected_id.return_value = "0"
        self.ui.dialogs.ask_int.return_value = 0
        self.budget.on_adjust_retained()
        self.assertEqual([r[0] for r in self.rows()], ["Transport"])

    def test_changer_de_portefeuille_source_remet_les_budgets_sources_par_defaut(self):
        self.budget.on_calculate()
        self.view.get_transfer_selection.return_value = ["0"]
        self.ui.dialogs.ask_choice.return_value = "Loyer"
        self.budget.on_change_source_budget()
        self.assertEqual(self.rows()[0][2], "Loyer")
        self.view.get_transfer_source.return_value = "Autre"
        self.budget.on_transfer_source_changed()
        self.assertEqual(self.rows()[0][2], DEFAULT_BUDGET)

    # ---- refus -------------------------------------------------------------------------------------------------
    def test_solde_insuffisant_ne_change_rien(self):
        self.ports.ledgers.stored["banque"] = bank(5000)
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.assertIn("Solde insuffisant", self.ui.dialogs.warning.call_args[0][1])
        self.assertEqual(len(self.stored("test").transactions), 0)
        self.assertEqual(len(self.stored("banque").transactions), 1)

    # ---- frais -------------------------------------------------------------------------------------------------
    def test_les_budgets_qui_peuvent_payer_les_frais_sont_ceux_de_la_source(self):
        self.view.set_transfer_fee_budgets.assert_called_with([DEFAULT_BUDGET, "Loyer"], DEFAULT_BUDGET)

    def test_transfert_avec_frais_le_portefeuille_recoit_le_montant_complet(self):
        self.view.get_transfer_fee.return_value = ("1 000", DEFAULT_BUDGET)
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.assertIn("Frais : 1 000 Ar", self.ui.dialogs.confirm.call_args[0][1])
        received = sum(t.amount for t in self.stored("test").transactions if t.kind is Kind.DEPOSIT)
        fees = [t for t in self.stored("banque").transactions if t.label.startswith("Frais de transfert")]
        self.assertEqual((received, [(t.category, t.amount) for t in fees]), (9000, [(DEFAULT_BUDGET, 1000)]))
        self.assertEqual(sum(t.signed_amount for t in self.stored("banque").transactions), 100000 - 9000 - 1000)
        self.view.clear_transfer_fee.assert_called_once()

    def test_frais_invalides_ne_changent_rien(self):
        self.view.get_transfer_fee.return_value = ("abc", DEFAULT_BUDGET)
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.ui.dialogs.warning.assert_called_once()
        self.ui.dialogs.confirm.assert_not_called()
        self.assertEqual(len(self.stored("test").transactions), 0)

    def test_frais_sur_un_budget_qui_ne_peut_pas_les_payer_sont_completes(self):
        self.view.get_transfer_fee.return_value = ("2 000", "Loyer")           # « Loyer » est vide
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.assertTrue(any("« Loyer »" in item.message for item in self.ui.dialogs.ask_covers.call_args[0][2]))
        fees = [(t.category, t.amount) for t in self.stored("banque").transactions
                if t.label.startswith("Frais de transfert")]
        self.assertEqual(fees, [(DEFAULT_BUDGET, 2000)])

    # ---- budget source trop juste : couverture par d'autres budgets -------------------------------------------------
    def poor_default_bank(self):
        ledger = Ledger(categories=[DEFAULT_BUDGET, "Loyer"])
        ledger.add_transaction(D(2026, 11, 1), DEFAULT_BUDGET, Kind.DEPOSIT, "salaire", 5000)
        ledger.add_transaction(D(2026, 11, 1), "Loyer", Kind.DEPOSIT, "loyer", 20000)
        self.ports.ledgers.stored["banque"] = ledger

    def test_budget_source_trop_juste_complete_par_un_autre_budget(self):
        self.poor_default_bank()                                              # 9 000 Ar à sortir de 5 000 Ar
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.ui.dialogs.ask_covers.assert_called_once()
        taken = {}
        for t in self.stored("banque").transactions:
            if t.kind is Kind.EXPENSE:
                taken[t.category] = taken.get(t.category, 0) + t.amount
        self.assertEqual(taken, {DEFAULT_BUDGET: 5000, "Loyer": 4000})
        self.assertEqual(sum(t.amount for t in self.stored("test").transactions), 9000)    # montant complet reçu

    def test_annuler_la_couverture_ne_change_rien(self):
        self.poor_default_bank()
        self.ui.dialogs.ask_covers.side_effect = None
        self.ui.dialogs.ask_covers.return_value = None
        self.budget.on_calculate()
        self.budget.on_transfer()
        self.assertEqual(len(self.stored("test").transactions), 0)
        self.assertEqual(len(self.stored("banque").transactions), 2)
        self.view.clear_transfer_fee.assert_not_called()

    def test_confirmation_refusee_ne_change_rien(self):
        self.budget.on_calculate()
        self.ui.dialogs.confirm.return_value = False
        self.budget.on_transfer()
        self.assertEqual(len(self.stored("test").transactions), 0)

    def test_sans_calcul_ou_sans_ligne_selectionnee_pour_le_changement(self):
        self.budget.on_transfer()
        self.ui.dialogs.info.assert_called()
        self.budget.on_calculate()
        self.budget.on_change_source_budget()                                    # rien de sélectionné
        self.ui.dialogs.ask_choice.assert_not_called()

    def test_choix_annule_garde_le_budget_source(self):
        self.budget.on_calculate()
        self.view.get_transfer_selection.return_value = ["0"]
        self.ui.dialogs.ask_choice.return_value = None
        self.budget.on_change_source_budget()
        self.assertEqual(self.rows()[0][2], DEFAULT_BUDGET)

    def test_echec_d_ecriture_du_portefeuille_ouvert_remet_la_source_comme_avant(self):
        self.budget.on_calculate()
        original = self.stored("banque").transactions[:]
        save = self.ports.ledgers.save

        def failing(location, ledger):
            if location == "test":
                raise StorageError("disque plein")
            save(location, ledger)
        self.ports.ledgers.save = failing
        self.budget.on_transfer()
        self.ui.dialogs.error.assert_called()
        self.assertEqual(self.stored("banque").transactions, original)

    def test_cas_d_usage_refuse_les_cas_invalides(self):
        use_case = next(c for c in self.app.controllers if hasattr(c, "_transfers"))._transfers
        with self.assertRaises(DomainError):
            use_case.transfer(D(2026, 12, 1), "Banque", [])                       # aucune ligne
        with self.assertRaises(DomainError):
            use_case.transfer(D(2026, 12, 1), "Test", [("Transport", DEFAULT_BUDGET, 10)])   # le portefeuille ouvert
        with self.assertRaises(DomainError):
            use_case.transfer(D(2026, 12, 1), "Banque", [("Inconnu", DEFAULT_BUDGET, 10)])   # budget récepteur inconnu
        with self.assertRaises(DomainError):
            use_case.transfer(D(2026, 12, 1), "Banque", [("Transport", "Inconnu", 10)])      # budget source inconnu


class WithoutOtherWalletTest(unittest.TestCase):
    def test_sans_autre_portefeuille(self):
        ports, ui = make_ports(), make_ui()
        ports.ledgers.stored["test"] = test_wallet()
        ports.registry.catalog = WalletCatalog((WalletRef("Test", "test"),), "Test")
        view = ui.budget = MagicMock(spec=BudgetView)
        view.get_period.return_value = ("01/12/2026", "03/12/2026")
        view.get_transfer_selection.return_value = []
        view.get_transfer_source.return_value = ""
        build_application(ui, ports, "/export").start()
        listener = view.set_listener.call_args[0][0]
        view.set_transfer_sources.assert_called_with([], "")
        self.assertIn("Créez un autre portefeuille", view.show_transfer.call_args[0][1])
        listener.on_calculate()
        listener.on_transfer()
        self.assertIn("autre portefeuille", ui.dialogs.info.call_args[0][1])


class RealStorageTest(unittest.TestCase):
    def test_transfert_avec_sqlite(self):
        folder = tempfile.mkdtemp()
        ports, ui = sqlite_ports(folder), make_ui()
        view = ui.budget = MagicMock(spec=BudgetView)
        view.get_period.return_value = ("01/12/2026", "02/12/2026")
        view.get_transfer_selection.return_value = []
        view.get_selected_id.return_value = None
        view.get_transfer_fee.return_value = ("", DEFAULT_BUDGET)
        app = build_application(ui, ports, folder)
        app.start()
        app.wallets.update("Principal", "Banque", 50000)
        app.wallets.create("Test")                                              # « Test » est ouvert
        listener = view.set_listener.call_args[0][0]
        ui_cat = next(c for c in app.controllers if hasattr(c, "_categories") and hasattr(c, "_selected"))
        ui_cat._categories.add("Transport")
        ui_cat._categories.update("Transport", "Transport", 1500, 0)
        view.get_transfer_source.return_value = "Banque"
        ui.dialogs.confirm.return_value = True
        listener.on_transfer_source_changed()
        listener.on_calculate()
        listener.on_transfer()
        test = ports.ledgers.load(ports.registry.load().find("Test").location)
        bank_ledger = ports.ledgers.load(ports.registry.load().find("Banque").location)
        self.assertEqual([(t.category, t.kind, t.amount) for t in test.transactions],
                         [("Transport", Kind.DEPOSIT, 3000)])
        self.assertEqual([(t.category, t.kind, t.amount) for t in bank_ledger.transactions],
                         [(DEFAULT_BUDGET, Kind.EXPENSE, 3000)])


if __name__ == "__main__":
    unittest.main()
