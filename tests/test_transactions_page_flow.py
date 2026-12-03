"""Page « Transactions » de bout en bout : contrôleur (vue simulée) -> cas d'usage -> domaine -> stockage EN MÉMOIRE,
puis la vraie vue customtkinter (bibliothèques simulées) branchée sur un vrai stockage."""
import datetime as dt
import importlib
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from suivi.adapters.driven.wiring import sqlite_ports
from suivi.adapters.driving.gui.contract.dto import (ALL, QUICK_DEPOSIT, QUICK_EXPENSE, DepositForm, ExpenseForm,
                                                     LabelEntry, PageFilter, QuickEntryForm, TransferForm)
from suivi.adapters.driving.gui.contract.interfaces import Dialogs, TransactionsPageView
from suivi.application.errors import StorageError
from suivi.application.use_cases.transactions_page import DEFAULT_BUDGET
from suivi.bootstrap import build_application
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind
from suivi.domain.model.wallet import WalletCatalog, WalletRef
from tests.fakes import make_ports, make_ui
from tests.test_tk_views_smoke import INTERFACES, fake_gui_modules, forget_gui_modules

D = dt.date


def principal() -> Ledger:
    led = Ledger(initial_balance=1000, categories=["Nourriture", "Loyer", "Transport"],
                 budgets={"Nourriture": 5000, "Transport": 2000})
    led.add_transaction(D(2026, 10, 20), "Nourriture", Kind.DEPOSIT, "Paie", 20000)
    led.add_transaction(D(2026, 10, 20), "Loyer", Kind.DEPOSIT, "Paie", 50000)
    led.add_transaction(D(2026, 10, 21), "Nourriture", Kind.EXPENSE, "riz", 8000)
    led.add_transaction(D(2026, 11, 2), "Transport", Kind.EXPENSE, "taxi-be", 1500)
    return led                                                        # solde : 61 500


def especes() -> Ledger:
    return Ledger(initial_balance=500, categories=["Nourriture"])


def total(ledger: Ledger) -> int:
    return ledger.initial_balance + sum(t.signed_amount for t in ledger.transactions)


class PageFlowTest(unittest.TestCase):
    def setUp(self):
        self.ports, self.ui = make_ports(), make_ui()
        self.ports.ledgers.stored["principal"] = principal()
        self.ports.ledgers.stored["especes"] = especes()
        self.ports.registry.catalog = WalletCatalog((WalletRef("Principal", "principal"),
                                                     WalletRef("Espèces", "especes")), "Principal")
        self.view = self.ui.transactions_page = MagicMock(spec=TransactionsPageView)
        self.view.get_filters.return_value = PageFilter()
        self.view.get_selected_operation.return_value = None
        self.view.get_real_balance_text.return_value = ""
        self.view.get_pending_selection.return_value = []
        self.set_deposit_form()
        self.set_transfer_form()
        self.app = build_application(self.ui, self.ports, "/export")
        self.app.start()
        self.page = self.view.set_listener.call_args[0][0]

    # ---- aides -----------------------------------------------------------------------------------------------
    def set_deposit_form(self, **changes):
        form = dict(date="05/11/2026", total="200 000", label="Paie de novembre", budget="Nourriture", days="10",
                    amount="")
        form.update(changes)
        self.view.get_deposit_form.return_value = DepositForm(**form)

    def set_transfer_form(self, **changes):
        form = dict(date="05/11/2026", amount="50 000", target="Espèces", fee="2 000", fee_budget=DEFAULT_BUDGET,
                    by_budget=False, source_budget="Nourriture", line_amount="")
        form.update(changes)
        self.view.get_transfer_form.return_value = TransferForm(**form)

    def expense(self, amount="3 000", day="05/11/2026", category="Nourriture"):
        self.view.get_expense_form.return_value = ExpenseForm(day, amount, category, "riz")
        self.page.on_add_expense()

    def stored(self, location="principal"):
        return self.ports.ledgers.stored[location]

    def _page_use_case(self):
        return next(c for c in self.app.controllers if hasattr(c, "_page"))._page

    # ---- cartes et historique ---------------------------------------------------------------------------------
    def test_cartes_du_haut(self):
        self.page.on_filter_changed()
        self.view.show_summary.assert_called_with("Principal", "61 500 Ar", "Entrées (octobre)", "+70 000 Ar",
                                                  "Sorties (octobre)", "−8 000 Ar")

    def test_historique_filtre_et_detail_d_un_versement(self):
        self.view.get_filters.return_value = PageFilter("Versements", ALL, "", "", "")
        self.page.on_filter_changed()
        rows = self.view.show_history.call_args[0][0]
        self.assertEqual([r.values for r in rows], [("20/10/2026", "Versement", "2 budget(s)", "Paie", "+70 000 Ar")])
        self.view.get_selected_operation.return_value = "0"
        self.page.on_operation_selected()
        title, detail = self.view.show_operation_detail.call_args[0]
        self.assertEqual(title, "Détail : Versement du 20/10/2026 · Paie")
        self.assertEqual([r.values for r in detail],
                         [("Loyer", "71,4 %", "50 000 Ar"), ("Nourriture", "28,6 %", "20 000 Ar")])

    def test_filtre_avec_dates_inversees_ne_plante_pas(self):
        self.view.get_filters.return_value = PageFilter("Tous", ALL, "30/11/2026", "01/11/2026", "")
        self.page.on_filter_changed()
        self.assertEqual(self.view.show_history.call_args[0][0], [])

    # ---- dépense ----------------------------------------------------------------------------------------------
    def test_depense_reste_en_brouillon_puis_est_enregistree(self):
        self.expense()
        self.assertEqual(len(self.stored().transactions), 4)               # rien d'enregistré
        self.view.show_screen.assert_called_with("review")
        self.view.show_draft_banner.assert_called_with(1)
        self.page.on_validate()
        self.assertEqual(len(self.stored().transactions), 5)
        self.assertEqual(self.stored().transactions[-1].amount, 3000)
        self.view.show_draft_banner.assert_called_with(0)
        self.view.show_screen.assert_called_with("list")
        self.ui.dialogs.info.assert_called_once()

    # ---- saisie rapide du récapitulatif ----------------------------------------------------------------------
    def quick(self, label="taxi", amount="1 200", kind=QUICK_EXPENSE):
        self.view.get_quick_form.return_value = QuickEntryForm(label, amount, kind)
        self.page.on_add_quick()

    def pending_rows(self):
        return [(l.transaction.date, l.transaction.category, l.transaction.kind, l.transaction.label,
                 l.transaction.amount) for l in self._page_use_case().pending()]

    def test_saisie_rapide_depense_date_du_jour_et_budget_par_defaut(self):
        self.quick()
        self.assertEqual(self.pending_rows(), [(dt.date.today(), DEFAULT_BUDGET, Kind.EXPENSE, "taxi", 1200)])
        self.view.clear_quick_form.assert_called_once()
        self.view.show_draft_banner.assert_called_with(1)
        self.assertNotIn(("review",), [c.args for c in self.view.show_screen.call_args_list])   # on reste en place
        self.assertEqual(len(self.stored().transactions), 4)                                  # rien d'enregistré

    def test_saisie_rapide_a_la_date_choisie(self):
        self.view.get_quick_form.return_value = QuickEntryForm("loyer", "5 000", QUICK_EXPENSE, "03/11/2026")
        self.page.on_add_quick()
        self.view.get_quick_form.return_value = QuickEntryForm("prime", "9 000", QUICK_DEPOSIT, "04/11/2026")
        self.page.on_add_quick()
        self.assertEqual([(d, k) for d, _c, k, _l, _a in self.pending_rows()],
                         [(dt.date(2026, 11, 3), Kind.EXPENSE), (dt.date(2026, 11, 4), Kind.DEPOSIT)])
        self.assertEqual(self.view.clear_quick_form.call_count, 2)

    def test_saisie_rapide_date_invalide_est_refusee(self):
        for bad in ("31/02/2026", "demain", "2026-11-03"):
            self.view.get_quick_form.return_value = QuickEntryForm("taxi", "1 200", QUICK_EXPENSE, bad)
            self.page.on_add_quick()
        self.assertEqual(self.ui.dialogs.warning.call_count, 3)
        self.assertEqual(self.pending_rows(), [])
        self.view.clear_quick_form.assert_not_called()

    def test_saisie_rapide_versement_va_au_budget_par_defaut(self):
        self.quick("prime", "50 000", QUICK_DEPOSIT)
        self.assertEqual(self.pending_rows(), [(dt.date.today(), DEFAULT_BUDGET, Kind.DEPOSIT, "prime", 50000)])

    def test_saisies_rapides_enchainees_puis_enregistrees(self):
        self.quick("pain", "500")
        self.quick("salaire", "10 000", QUICK_DEPOSIT)
        self.quick("bus", "300")
        self.assertEqual(len(self.pending_rows()), 3)
        self.assertEqual(self.view.clear_quick_form.call_count, 3)
        self.page.on_validate()
        self.assertEqual(total(self.stored()), 61500 - 500 + 10000 - 300)

    def test_saisie_rapide_invalide_est_refusee_sans_vider_le_formulaire(self):
        self.quick(amount="0")
        self.quick(amount="abc")
        self.quick(amount="")
        self.assertEqual(self.ui.dialogs.warning.call_count, 3)
        self.assertEqual(self.pending_rows(), [])
        self.view.clear_quick_form.assert_not_called()

    def test_saisies_invalides(self):
        self.expense(amount="0")
        self.expense(day="pas une date")
        self.expense(category="Inconnue")
        self.set_deposit_form(days="0")
        self.page.on_add_basket_line()
        self.set_deposit_form(total="")
        self.page.on_add_deposit()
        self.set_transfer_form(target="")
        self.page.on_add_transfer()
        self.assertEqual(self.ui.dialogs.warning.call_count, 6)
        self.assertEqual(self._page_use_case().pending(), [])

    # ---- versement -------------------------------------------------------------------------------------------
    def test_versement_avec_panier_et_reste_au_budget_par_defaut(self):
        self.page.on_add_basket_line()
        rows, notice = self.view.show_deposit_basket.call_args[0]
        self.assertEqual(rows[0].values, ("Nourriture", "5 000 Ar", "12 000 Ar", "10", "38 000 Ar"))
        self.assertIn("162 000 Ar", notice)
        self.page.on_add_deposit()
        self.assertEqual([(l.transaction.category, l.transaction.amount) for l in self._page_use_case().pending()],
                         [("Nourriture", 38000), (DEFAULT_BUDGET, 162000)])
        self.page.on_validate()
        ledger = self.stored()
        self.assertIn(DEFAULT_BUDGET, ledger.categories)                      # créé à l'enregistrement
        self.assertEqual(total(ledger), 61500 + 200000)

    def test_panier_budgets_critiques_puis_retrait(self):
        self.set_deposit_form(days="7")
        self.page.on_add_critical_budgets()
        rows, _notice = self.view.show_deposit_basket.call_args[0]
        self.assertEqual([r.values[0] for r in rows], ["Nourriture", "Transport"])
        self.view.get_deposit_basket_selection.return_value = ["0"]
        self.page.on_remove_basket_line()
        self.assertEqual([r.values[0] for r in self.view.show_deposit_basket.call_args[0][0]], ["Transport"])
        self.set_deposit_form(days="1")                      # 1 jour : plus aucun budget critique n'est à compléter
        self.page.on_add_critical_budgets()

    def test_versement_qui_depasse_est_refuse(self):
        self.set_deposit_form(total="1 000")
        self.page.on_add_basket_line()                                         # suggestion 38 000 > 1 000
        self.assertIn("dépassent", self.view.show_deposit_basket.call_args[0][1])
        self.page.on_add_deposit()
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self._page_use_case().pending(), [])

    # ---- transfert -------------------------------------------------------------------------------------------
    def test_transfert_vers_un_autre_portefeuille(self):
        self.view.set_destinations.assert_called_with(["Espèces"])
        self.page.on_add_transfer()
        lines = self._page_use_case().pending()
        self.assertEqual([(l.wallet, l.transaction.kind, l.transaction.amount) for l in lines],
                         [("", Kind.EXPENSE, 1000), ("", Kind.EXPENSE, 49000), ("", Kind.EXPENSE, 2000),
                          ("Espèces", Kind.DEPOSIT, 50000)])       # 1 000 Ar au budget par défaut, le reste ailleurs
        self.page.on_validate()
        self.assertEqual(total(self.stored()), 61500 - 52000)
        self.assertEqual(total(self.stored("especes")), 500 + 50000)
        self.assertIn(DEFAULT_BUDGET, self.stored("especes").categories)

    def test_transfert_par_budget_avec_reste(self):
        self.set_transfer_form(by_budget=True, amount="20 000", fee="0")
        self.page.on_add_transfer_line()                                       # tout le reste de « Nourriture »
        rows, notice, visible = self.view.show_transfer_basket.call_args[0]
        self.assertEqual((rows[0].values, visible), (("Nourriture", "Nourriture", "12 000 Ar"), True))
        self.assertIn("8 000 Ar", notice)
        self.page.on_add_transfer()
        self.assertEqual([(l.wallet, l.transaction.category, l.transaction.amount)
                          for l in self._page_use_case().pending()],
                         [("", "Nourriture", 12000), ("", DEFAULT_BUDGET, 1000), ("", "Loyer", 7000),
                          ("Espèces", "Nourriture", 12000), ("Espèces", DEFAULT_BUDGET, 8000)])

    # ---- transfert : budget trop juste, couverture par d'autres budgets -----------------------------------------
    def own_lines(self):
        return [(l.transaction.category, l.transaction.amount, l.transaction.label)
                for l in self._page_use_case().pending() if not l.wallet]

    def test_manque_dans_un_budget_propose_de_completer_puis_enregistre(self):
        self.set_transfer_form(by_budget=True, amount="15 000", fee="0", with_fee=False, source_budget="Nourriture",
                               line_amount="15 000")                    # « Nourriture » ne contient que 12 000 Ar
        self.page.on_add_transfer_line()
        self.page.on_add_transfer()
        self.ui.dialogs.ask_covers.assert_called_once()
        (item,) = self.ui.dialogs.ask_covers.call_args[0][2]
        for expected in ("12 000 Ar", "15 000 Ar", "3 000 Ar"):
            self.assertIn(expected, item.message)
        self.assertEqual((item.options, item.selected), (("Loyer",), "Loyer"))
        self.assertEqual([(c, a) for c, a, _l in self.own_lines()], [("Nourriture", 12000), ("Loyer", 3000)])
        self.assertEqual([(l.wallet, l.transaction.category, l.transaction.amount)
                          for l in self._page_use_case().pending() if l.wallet], [("Espèces", "Nourriture", 15000)])
        self.view.clear_transfer_form.assert_called_once()
        self.page.on_validate()
        self.assertEqual(total(self.stored()), 61500 - 15000)
        self.assertEqual(total(self.stored("especes")), 500 + 15000)

    def test_historique_montre_le_transfert_fractionne_en_une_ligne(self):
        self.set_transfer_form(by_budget=True, amount="15 000", fee="500", fee_budget="Transport",
                               source_budget="Nourriture", line_amount="15 000")
        self.page.on_add_transfer_line()
        self.page.on_add_transfer()
        self.page.on_validate()
        self.page.on_filter_changed()
        rows = self.view.show_history.call_args[0][0]
        transfer = next(r for r in rows if r.values[1] == "Transfert")
        self.assertEqual((transfer.values[2], transfer.values[3]), ("2 budget(s)", "Transfert vers Espèces"))
        self.assertTrue(transfer.values[4].endswith("15 000 Ar"))
        self.assertTrue(any(r.values[1] == "Frais de transfert" for r in rows))
        self.view.get_selected_operation.return_value = transfer.id
        self.page.on_filter_changed()
        detail = self.view.show_operation_detail.call_args[0][1]
        self.assertEqual({(r.values[0], r.values[2]) for r in detail}, {("Nourriture", "12 000 Ar"), ("Loyer", "3 000 Ar")})

    def test_refuser_la_couverture_n_ajoute_rien(self):
        self.ui.dialogs.ask_covers.side_effect = None
        self.ui.dialogs.ask_covers.return_value = None                   # « Annuler » dans la fenêtre
        self.set_transfer_form(by_budget=True, amount="15 000", fee="0", with_fee=False, source_budget="Nourriture",
                               line_amount="15 000")
        self.page.on_add_transfer_line()
        self.page.on_add_transfer()
        self.ui.dialogs.ask_covers.assert_called_once()
        self.assertEqual(self._page_use_case().pending(), [])
        self.view.clear_transfer_form.assert_not_called()                # la saisie reste, on peut la corriger
        self.ui.dialogs.warning.assert_not_called()

    def test_frais_sur_un_budget_a_sec_sont_completes(self):
        self.set_transfer_form(amount="10 000", fee="2 000", fee_budget="Transport")      # « Transport » : −1 500 Ar
        self.page.on_add_transfer()
        items = self.ui.dialogs.ask_covers.call_args[0][2]
        self.assertTrue(any("« Transport »" in item.message for item in items))
        self.assertEqual([(c, a, l.startswith("Frais")) for c, a, l in self.own_lines()],
                         [(DEFAULT_BUDGET, 1000, False), ("Loyer", 9000, False), ("Loyer", 2000, True)])

    def test_sans_l_option_avec_frais_les_frais_saisis_sont_ignores(self):
        self.set_transfer_form(amount="5 000", fee="9 999", with_fee=False, by_budget=True, source_budget="Loyer",
                               line_amount="5 000")
        self.page.on_add_transfer_line()
        self.page.on_add_transfer()
        self.ui.dialogs.ask_covers.assert_not_called()                   # « Loyer » (50 000 Ar) suffit : rien à confirmer
        self.assertEqual(self.own_lines(), [("Loyer", 5000, "Transfert vers Espèces")])

    def test_le_brouillon_compte_dans_le_solde_des_budgets(self):
        self.set_transfer_form(amount="50 000", fee="0", with_fee=False, by_budget=True, source_budget="Loyer",
                               line_amount="50 000")
        self.page.on_add_transfer_line()
        self.page.on_add_transfer()                                      # « Loyer » est vidé par le brouillon
        self.ui.dialogs.ask_covers.assert_not_called()
        self.set_transfer_form(amount="1 000", fee="0", with_fee=False, by_budget=True, source_budget="Loyer",
                               line_amount="1 000")
        self.page.on_add_transfer_line()
        self.page.on_add_transfer()
        self.ui.dialogs.ask_covers.assert_called_once()
        self.assertEqual([(c, a) for c, a, _l in self.own_lines()],
                         [("Loyer", 50000), ("Nourriture", 1000)])

    def test_choisir_un_autre_budget_complementaire_dans_la_fenetre(self):
        self.set_transfer_form(amount="10 000", fee="0", with_fee=False)      # « Budget par défaut » est vide
        items = []

        def choose(title, heading, shown):
            items.extend(shown)
            return ["Nourriture"]                                         # au lieu de « Loyer » (le plus riche)
        self.ui.dialogs.ask_covers.side_effect = choose
        self.page.on_add_transfer()
        self.assertEqual((items[0].options, items[0].selected), (("Loyer", "Nourriture"), "Loyer"))
        self.assertEqual([(c, a) for c, a, _l in self.own_lines()],
                         [(DEFAULT_BUDGET, 1000), ("Nourriture", 9000)])      # 1 000 Ar non répartis au départ

    def test_choix_impossible_dans_la_fenetre_est_refuse(self):
        self.set_transfer_form(amount="20 000", fee="0", with_fee=False)      # « Nourriture » (12 000 Ar) ne suffit pas
        self.ui.dialogs.ask_covers.side_effect = lambda title, heading, shown: ["Nourriture"]
        self.page.on_add_transfer()
        self.ui.dialogs.warning.assert_called_once()
        self.assertEqual(self._page_use_case().pending(), [])

    def test_transfert_budget_sans_equivalent_va_au_budget_par_defaut(self):
        self.set_transfer_form(by_budget=True, source_budget="Loyer", line_amount="10 000", fee="0")
        self.page.on_add_transfer_line()
        self.assertEqual(self.view.show_transfer_basket.call_args[0][0][0].values, ("Loyer", DEFAULT_BUDGET, "10 000 Ar"))

    def test_transfert_refuse_si_solde_insuffisant(self):
        self.set_transfer_form(amount="70 000")
        self.page.on_add_transfer()
        self.assertIn("Solde insuffisant", self.ui.dialogs.warning.call_args[0][1])

    def test_supprimer_un_transfert_retire_les_deux_cotes(self):
        self.page.on_add_transfer()
        self.view.get_pending_selection.return_value = ["2"]                   # le côté « destinataire »
        self.page.on_remove_pending()
        self.assertEqual(self._page_use_case().pending(), [])

    def test_echec_d_ecriture_remet_l_autre_portefeuille_comme_avant(self):
        self.page.on_add_transfer()
        original, save = self.stored("especes").copy(), self.ports.ledgers.save

        def failing(location, ledger):
            if location == "principal":
                raise StorageError("disque plein")
            save(location, ledger)
        self.ports.ledgers.save = failing
        self.page.on_validate()
        self.ui.dialogs.error.assert_called()
        self.assertEqual(self.stored("especes").transactions, original.transactions)     # restauré
        self.assertEqual(len(self._page_use_case().pending()), 4)                         # brouillon conservé

    # ---- récapitulatif ---------------------------------------------------------------------------------------------
    def test_modifier_le_montant_d_une_ligne(self):
        self.expense()
        self.view.get_pending_selection.return_value = ["0"]
        self.ui.dialogs.ask_int.return_value = 4500
        self.page.on_edit_pending()
        self.assertEqual(self._page_use_case().pending()[0].transaction.amount, 4500)
        self.assertEqual(self.view.show_pending.call_args[0][1][0].values[-1], "−4 500 Ar")

    def test_modifier_une_ligne_d_un_transfert_est_refuse(self):
        self.page.on_add_transfer()
        self.view.get_pending_selection.return_value = ["0"]
        self.ui.dialogs.ask_int.return_value = 1
        self.page.on_edit_pending()
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self._page_use_case().pending()[0].transaction.amount, 1000)       # inchangé

    def test_ecart_de_solde_demande_confirmation(self):
        self.expense()                                                          # solde calculé : 58 500
        self.view.get_real_balance_text.return_value = "50 000"
        self.page.on_real_balance_changed()
        self.view.show_check.assert_called_with("58 500 Ar", "⚠ Écart de −8 500 Ar", "bad")
        self.ui.dialogs.confirm.return_value = False
        self.page.on_validate()
        self.assertEqual(len(self.stored().transactions), 4)                    # refusé : rien d'enregistré
        self.ui.dialogs.confirm.return_value = True
        self.page.on_validate()
        self.assertEqual(len(self.stored().transactions), 5)

    def test_valider_quand_meme_n_interroge_pas(self):
        self.expense()
        self.view.get_real_balance_text.return_value = "1"
        self.page.on_validate_anyway()
        self.ui.dialogs.confirm.assert_not_called()
        self.assertEqual(len(self.stored().transactions), 5)

    def test_solde_qui_concorde_et_solde_invalide(self):
        self.expense()
        self.view.get_real_balance_text.return_value = "58500"
        self.page.on_real_balance_changed()
        self.assertEqual(self.view.show_check.call_args[0][1:], ("✓ Le solde concorde", "ok"))
        self.view.get_real_balance_text.return_value = "abc"
        self.page.on_real_balance_changed()
        self.assertEqual(self.view.show_check.call_args[0][2], "bad")
        self.view.get_real_balance_text.return_value = ""
        self.page.on_real_balance_changed()
        self.assertEqual(self.view.show_check.call_args[0][2], "none")

    def test_ajustement_ramene_l_ecart_a_zero(self):
        self.view.get_real_balance_text.return_value = "50 000"
        self.page.on_real_balance_changed()
        self.view.get_real_balance_text.return_value = "50000"
        self.page.on_adjust()                                                   # solde calculé 61 500, réel 50 000
        line = self._page_use_case().pending()[0].transaction
        self.assertEqual((line.kind, line.amount, line.category), (Kind.EXPENSE, 11500, DEFAULT_BUDGET))
        self.assertEqual(self.view.show_check.call_args[0][1:], ("✓ Le solde concorde", "ok"))
        self.page.on_adjust()                                                   # plus d'écart : refusé
        self.ui.dialogs.warning.assert_called()

    def test_ajustement_sans_solde_reel_est_refuse(self):
        self.page.on_adjust()
        self.ui.dialogs.warning.assert_called()

    def test_valider_une_liste_vide_est_refuse(self):
        self.page.on_validate_anyway()
        self.ui.dialogs.warning.assert_called()

    def test_brouillon_propre_a_chaque_portefeuille(self):
        self.expense()
        self.assertEqual(len(self._page_use_case().pending()), 1)
        self.app.wallets.open("Espèces")
        self.assertEqual(self._page_use_case().pending(), [])
        self.assertEqual(self.view.show_pending.call_args[0][1], [])
        self.app.wallets.open("Principal")
        self.assertEqual(len(self._page_use_case().pending()), 1)

    def test_choisir_un_portefeuille_dans_la_page(self):
        self.page.on_wallet_selected("Espèces")
        self.assertEqual(self.app.wallets.active_name(), "Espèces")
        self.view.show_summary.assert_called()
        self.assertEqual(self.view.show_summary.call_args[0][:2], ("Espèces", "500 Ar"))
        self.view.show_screen.assert_called_with("list")

    def test_enregistrer_en_brouillon_garde_la_liste(self):
        self.expense()
        self.page.on_save_draft()
        self.view.show_screen.assert_called_with("list")
        self.assertEqual(len(self._page_use_case().pending()), 1)

    # ---- saisie rapide : choix du budget -------------------------------------------------------------------------
    def quick_in(self, budget, label="taxi", amount="1 200", kind=QUICK_EXPENSE, date="03/11/2026"):
        self.view.get_quick_form.return_value = QuickEntryForm(label, amount, kind, date, budget)
        self.page.on_add_quick()

    def test_saisie_rapide_propose_les_budgets_avec_le_defaut_en_premier(self):
        names, default = self.view.set_quick_budgets.call_args[0]
        self.assertEqual(default, DEFAULT_BUDGET)
        self.assertEqual(names[0], DEFAULT_BUDGET)
        self.assertEqual(sorted(names), sorted(set(names)))               # chaque budget une seule fois
        self.assertIn("Transport", names)

    def test_saisie_rapide_depense_dans_le_budget_choisi(self):
        self.quick_in("Transport")
        self.assertEqual(self.pending_rows(), [(dt.date(2026, 11, 3), "Transport", Kind.EXPENSE, "taxi", 1200)])
        self.view.clear_quick_form.assert_called_once()

    def test_saisie_rapide_versement_entier_dans_le_budget_choisi(self):
        self.quick_in("Transport", "prime", "9 000", QUICK_DEPOSIT)
        self.assertEqual(self.pending_rows(), [(dt.date(2026, 11, 3), "Transport", Kind.DEPOSIT, "prime", 9000)])
        self.page.on_validate()
        self.assertEqual(total(self.stored()), 61500 + 9000)

    def test_saisie_rapide_sans_budget_ou_budget_par_defaut(self):
        self.quick_in("", "a", "100")
        self.quick_in(DEFAULT_BUDGET, "b", "200")
        self.quick_in("", "c", "300", QUICK_DEPOSIT)
        self.quick_in(DEFAULT_BUDGET, "d", "400", QUICK_DEPOSIT)
        self.assertEqual([c for _d, c, _k, _l, _a in self.pending_rows()], [DEFAULT_BUDGET] * 4)

    def test_saisie_rapide_budget_inconnu_est_refuse_sans_vider_le_formulaire(self):
        for kind in (QUICK_EXPENSE, QUICK_DEPOSIT):
            self.quick_in("Budget fantôme", kind=kind)
        self.assertEqual(self.dialogs_warning_count(), 2)
        self.assertEqual(self.pending_rows(), [])
        self.view.clear_quick_form.assert_not_called()

    def dialogs_warning_count(self):
        return self.ui.dialogs.warning.call_count

    # ---- mémoire des libellés et montants (autocomplétion) ---------------------------------------------------
    def remembered(self):
        return [(s.kind, s.label, s.amount, s.uses) for s in self.ports.labels.all(50)]

    def test_depense_enregistree_alimente_les_suggestions(self):
        self.expense()
        self.assertEqual(self.remembered(), [])                          # rien tant que le brouillon n'est pas enregistré
        self.page.on_validate()
        self.assertEqual(self.remembered(), [(Kind.EXPENSE, "riz", 3000, 1)])
        self.assertEqual(self.view.show_label_suggestions.call_args[0][0], [LabelEntry(False, "riz", 3000)])

    def test_regle_d_enregistrement_des_libelles(self):
        for amount in ("3 000", "3 000", "3 500"):                       # nouveau / identique / même libellé, autre montant
            self.expense(amount=amount)
            self.page.on_validate()
        self.assertEqual(sorted(self.remembered(), key=lambda r: r[2]),
                         [(Kind.EXPENSE, "riz", 3000, 2), (Kind.EXPENSE, "riz", 3500, 1)])

    def test_versement_repartit_est_memorise_pour_son_montant_total(self):
        self.page.on_add_deposit()                                       # 200 000 répartis sur le budget par défaut
        self.page.on_validate()
        self.assertEqual(self.remembered(), [(Kind.DEPOSIT, "Paie de novembre", 200000, 1)])

    def test_transferts_et_ajustements_ne_sont_pas_memorises(self):
        self.page.on_add_transfer()
        self.view.get_real_balance_text.return_value = "50000"
        self.page.on_adjust()
        self.page.on_validate_anyway()
        self.assertEqual(self.remembered(), [])

    def test_ligne_retiree_du_brouillon_n_est_pas_memorisee(self):
        self.expense()
        self.view.get_pending_selection.return_value = [0]
        self.page.on_remove_pending()
        self.expense(amount="4 000")
        self.page.on_validate()
        self.assertEqual(self.remembered(), [(Kind.EXPENSE, "riz", 4000, 1)])

    def test_memoire_inaccessible_n_empeche_pas_l_enregistrement(self):
        self.expense()
        with patch.object(self.ports.labels, "add", side_effect=StorageError("base verrouillée")):
            self.page.on_validate()
        self.assertEqual(len(self.stored().transactions), 5)             # la dépense est bien enregistrée


class PageWithRealViewTest(unittest.TestCase):
    """La vraie vue customtkinter (bibliothèques simulées) branchée sur un vrai stockage SQLite."""

    def test_parcours_depense_puis_versement_par_la_vue(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            dialogs = MagicMock(spec=Dialogs)
            dialogs.confirm.return_value = True
            ui.dialogs = dialogs
            ports = sqlite_ports(folder)
            app = build_application(ui, ports, folder, "Test")
            app.start()
            self.assertIsInstance(ui.transactions_page, TransactionsPageView)
            ui.categories._new_name.set("bazar")
            ui.categories._listener.on_add()
            page = ui.transactions_page
            self.assertEqual(page.current, "list")
            self.assertEqual(page._e_budget.get(), "bazar")                      # la liste des budgets est alimentée

            page._e_date.set("02/09/2026"), page._e_amount.set("1 500"), page._e_label.set("riz")
            page._listener.on_add_expense()
            self.assertEqual(page.current, "review")
            self.assertEqual(page._e_amount.get(), "")                           # formulaire vidé

            page._d_date.set("03/09/2026"), page._d_total.set("10 000"), page._d_label.set("Paie")
            page._d_days.set("10")
            page._listener.on_add_basket_line()                                  # coût par jour 0 : suggestion 0
            page._listener.on_add_deposit()
            page._real.set("")
            page._listener.on_validate()
            self.assertEqual(page.current, "list")
            stored = ports.ledgers.load(ports.registry.load().active_ref.location)
            self.assertEqual([(t.kind, t.amount) for t in stored.transactions],
                             [(Kind.EXPENSE, 1500), (Kind.DEPOSIT, 10000)])
            self.assertEqual(stored.transactions[1].category, DEFAULT_BUDGET)
        forget_gui_modules()

    def test_saisie_rapide_de_la_vue_a_la_date_du_jour_par_defaut(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            ui.dialogs = MagicMock(spec=Dialogs)
            build_application(ui, sqlite_ports(folder), folder, "Test").start()
            page = ui.transactions_page
            self.assertEqual(page.get_quick_form().date, dt.date.today().strftime("%d/%m/%Y"))
            page._q_date.set("03/11/2026"), page._q_label.set("riz"), page._q_amount.set("1 500")
            page.clear_quick_form()                                      # la date reste pour la saisie suivante
            self.assertEqual((page._q_date.get(), page._q_label.get(), page._q_amount.get()), ("03/11/2026", "", ""))
        forget_gui_modules()

    def test_option_avec_frais_de_la_vue_de_transfert(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            ui.dialogs = MagicMock(spec=Dialogs)
            build_application(ui, sqlite_ports(folder), folder, "Test").start()
            page = ui.transactions_page
            self.assertFalse(page.get_transfer_form().with_fee)          # sans frais par défaut
            page._t_fees.set("Avec frais")
            page._t_fee.set("2 000")
            self.assertTrue(page.get_transfer_form().with_fee)
            page.clear_transfer_form()                                   # après un ajout : retour à « Sans frais »
            self.assertEqual((page.get_transfer_form().with_fee, page._t_fee.get()), (False, ""))
        forget_gui_modules()

    def test_navigation_nouvelle_transaction_saisie_rapide_et_retours(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            dialogs = MagicMock(spec=Dialogs)
            dialogs.confirm.return_value = True
            ui.dialogs = dialogs
            ports = sqlite_ports(folder)
            app = build_application(ui, ports, folder, "Test")
            app.start()
            page = ui.transactions_page
            self.assertEqual(page.current, "list")

            page._go("review")()                                     # « + Nouvelle transaction » mène au récapitulatif
            self.assertEqual(page.current, "review")
            page._q_label.set("riz"), page._q_amount.set("1 500")
            page._listener.on_add_quick()                            # saisie rapide : on reste sur le récapitulatif
            self.assertEqual(page.current, "review")
            self.assertEqual((page._q_label.get(), page._q_amount.get()), ("", ""))
            page._q_kind.set(QUICK_DEPOSIT), page._q_label.set("paie"), page._q_amount.set("9 000")
            page._listener.on_add_quick()
            self.assertEqual(len(ports.ledgers.load(ports.registry.load().active_ref.location).transactions), 0)

            page._go_form("transfer")()                              # le transfert s'ouvre depuis le récapitulatif…
            self.assertEqual(page.current, "transfer")
            page._back_from_form()                                   # …et « Retour » y ramène
            self.assertEqual(page.current, "review")
            page._go("list")()                                       # « ← Retour aux transactions »
            self.assertEqual(page.current, "list")
            page._go("review")(), page._go_form("choice")()          # « Ajouter une transaction oubliée »
            page._go_form("expense")()
            page._back_from_form()
            self.assertEqual(page.current, "choice")
            page._listener.on_validate()
            stored = ports.ledgers.load(ports.registry.load().active_ref.location)
            self.assertEqual([(t.kind, t.amount, t.date) for t in stored.transactions],
                             [(Kind.EXPENSE, 1500, dt.date.today()), (Kind.DEPOSIT, 9000, dt.date.today())])
        forget_gui_modules()


    def test_la_vue_propose_les_libelles_deja_saisis(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            ui.dialogs = MagicMock(spec=Dialogs)
            ports = sqlite_ports(folder)
            for kind, label, amount in ((Kind.EXPENSE, "Café", 2000), (Kind.EXPENSE, "Café", 2500),
                                        (Kind.EXPENSE, "Carburant", 30000), (Kind.DEPOSIT, "Salaire", 800000)):
                ports.labels.add(kind, label, amount)
            build_application(ui, ports, folder, "Test").start()
            page = ui.transactions_page
            self.assertEqual(len(page._label_entries), 4)
            labels = page._label_suggest(lambda: False, page._e_amount, lambda: None)
            self.assertEqual(sorted((c.value, c.detail) for c in labels.provider("cafe")),
                             [("Café", "2 000 Ar"), ("Café", "2 500 Ar")])             # sans accent ni majuscule
            self.assertEqual(sorted(c.value for c in labels.provider("")), ["Café", "Café", "Carburant"])  # pas le salaire
            page._e_label.set("café")
            amounts = page._amount_suggest(lambda: False, page._e_label)
            self.assertEqual(sorted(c.value for c in amounts.provider("")), ["2 000", "2 500"])
            self.assertEqual([c.value for c in amounts.provider("25")], ["2 500"])
            labels.on_pick(next(c for c in labels.provider("") if c.amount == 2500))    # choix de « Café 2 500 Ar »
            self.assertEqual(page._e_amount.get(), "2 500")
        forget_gui_modules()


    def test_le_budget_de_la_saisie_rapide_est_conserve(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            ui.dialogs = MagicMock(spec=Dialogs)
            build_application(ui, sqlite_ports(folder), folder, "Test").start()
            page = ui.transactions_page
            self.assertEqual(page.get_quick_form().budget, DEFAULT_BUDGET)           # au départ : le budget par défaut
            page._q_budget.set("Transport")
            page.set_quick_budgets([DEFAULT_BUDGET, "Transport", "Loyer"], DEFAULT_BUDGET)
            self.assertEqual(page.get_quick_form().budget, "Transport")               # le choix survit à un rafraîchissement
            page.clear_quick_form()
            self.assertEqual(page.get_quick_form().budget, "Transport")               # et à la saisie suivante
            page.set_quick_budgets([DEFAULT_BUDGET, "Loyer"], DEFAULT_BUDGET)         # le budget a disparu
            self.assertEqual(page.get_quick_form().budget, DEFAULT_BUDGET)
        forget_gui_modules()


if __name__ == "__main__":
    unittest.main()
