"""Solde de départ par catégorie : domaine, soldes, budget, stockages, synchronisation, écran Catégories."""
import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import MagicMock

from suivi.adapters.driven.excel.ledger_files import ExcelLedgerFiles
from suivi.adapters.driven.wiring import excel_ports, sqlite_ports
from suivi.application.repere_format import ledger_to_repere_wallet
from suivi.application.repere_import import repere_to_ledgers
from suivi.application.events import EventEmitter
from suivi.application.session import LedgerSession
from suivi.application.use_cases.sync import SyncUseCase
from suivi.application.use_cases.wallets import WalletsUseCase
from suivi.bootstrap import build_application
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.period import Period
from suivi.domain.model.transaction import Kind
from suivi.domain.services.balances import BalanceCalculator
from suivi.domain.services.budget import BudgetPlanner
from suivi.domain.services.dashboard import DashboardAnalyzer
from suivi.domain.services.transaction_ops import category_remaining

from .fakes import make_ports, make_ui
from .test_wallet_files import workbook

D = dt.date


def sample() -> Ledger:
    ledger = Ledger(initial_balance=10000, categories=["Bazar", "Loyer"])
    ledger.set_opening_balance("Bazar", 4000)
    ledger.set_daily_budget("Bazar", 1000)
    ledger.add_transaction(D(2026, 9, 1), "Bazar", Kind.EXPENSE, "riz", 1500)
    ledger.add_transaction(D(2026, 9, 2), "Loyer", Kind.DEPOSIT, "", 800)
    return ledger


class DomainTest(unittest.TestCase):
    def test_regles_du_solde_de_depart(self):
        ledger = sample()
        self.assertEqual((ledger.opening_balance("Bazar"), ledger.opening_balance("Loyer")), (4000, 0))
        with self.assertRaises(DomainError):
            ledger.set_opening_balance("Inconnue", 5)
        with self.assertRaises(DomainError):
            ledger.set_opening_balance("Bazar", -1)
        ledger.set_opening_balance("Bazar", 0)
        self.assertEqual(ledger.openings, {})

    def test_copie_renommage_suppression(self):
        ledger = sample()
        clone = ledger.copy()
        clone.set_opening_balance("Bazar", 1)
        self.assertEqual(ledger.opening_balance("Bazar"), 4000)             # la copie est indépendante
        ledger.rename_category("Bazar", "Marché")
        self.assertEqual(ledger.openings, {"Marché": 4000})
        ledger2 = Ledger(categories=["a"], openings={"a": 5, "inconnue": 9})
        self.assertEqual(ledger2.openings, {"a": 5})                       # pas de solde pour une catégorie inconnue
        ledger2.remove_category("a")
        self.assertEqual(ledger2.openings, {})

    def test_depassement_du_solde_initial(self):
        ledger = sample()
        self.assertEqual(ledger.openings_excess(), 0)                      # 4 000 <= 10 000
        ledger.set_initial_balance(1000)
        self.assertEqual(ledger.openings_excess(), 3000)

    def test_le_solde_du_portefeuille_ne_change_pas(self):
        # la répartition n'ajoute rien : le portefeuille vaut toujours solde initial + dépôts - dépenses
        self.assertEqual(BalanceCalculator().total(sample()), 10000 + 800 - 1500)


class BalancesTest(unittest.TestCase):
    def test_solde_par_categorie_part_du_solde_de_depart(self):
        rows = {r.category: r.balance for r in BalanceCalculator().by_category(sample())}
        self.assertEqual(rows, {"Bazar": 4000 - 1500, "Loyer": 800})

    def test_reste_des_categories_et_budget_propose(self):
        ledger = sample()
        self.assertEqual(category_remaining(ledger), {"Bazar": 2500, "Loyer": 800})
        lines = {l.category: l for l in BudgetPlanner().propose(ledger, Period(D(2026, 9, 10), D(2026, 9, 16)))}
        self.assertEqual((lines["Bazar"].balance, lines["Bazar"].suggestion), (2500, 7000 - 2500))   # 7 jours x 1 000
        self.assertEqual(lines["Loyer"].balance, 800)

    def test_parts_du_tableau_de_bord(self):
        shares = DashboardAnalyzer().budget_shares(sample())
        self.assertEqual({i.category: i.balance for i in shares.items}, {"Bazar": 2500, "Loyer": 800})


class StorageTest(unittest.TestCase):
    def test_excel_aller_retour(self):
        folder = tempfile.mkdtemp()
        ports = excel_ports(folder)
        ports.ledgers.save("w.xlsx", sample())
        back = ports.ledgers.load("w.xlsx")
        self.assertEqual((back.openings, back.initial_balance), ({"Bazar": 4000}, 10000))
        content = ExcelLedgerFiles().inspect(os.path.join(folder, "w.xlsx"))      # même fichier lu par l'import
        self.assertEqual((content.issues, content.ledger.openings), ((), {"Bazar": 4000}))

    def test_lecture_de_l_import_signale_un_solde_de_depart_invalide(self):
        path = workbook(os.path.join(tempfile.mkdtemp(), "a.xlsx"), [(D(2026, 9, 1), "riz", "dépense", "x", 1)],
                        categories=[("riz", 0)])
        from openpyxl import load_workbook
        wb = load_workbook(path)
        sheet = wb["Catégories"]
        sheet["C1"], sheet["C2"] = "solde_depart", -300
        wb.save(path)
        content = ExcelLedgerFiles().inspect(path)
        self.assertEqual([(i.where, i.line) for i in content.issues], [("Catégories", 2)])
        self.assertIn("solde de départ", content.issues[0].message)
        self.assertEqual(content.ledger.openings, {})

    def test_sqlite_aller_retour(self):
        ports = sqlite_ports(tempfile.mkdtemp())
        where = ports.locations.suggest_location("w", [])
        ports.ledgers.save(where, sample())
        self.assertEqual(ports.ledgers.load(where).openings, {"Bazar": 4000})


class SyncTest(unittest.TestCase):
    def test_export_ajoute_le_solde_de_depart_au_report(self):
        wallet = ledger_to_repere_wallet("W", sample())
        self.assertEqual({c["name"]: c["initialBalance"] for c in wallet["categories"]}, {"Bazar": 4000, "Loyer": 0})
        later = ledger_to_repere_wallet("W", sample(), start=D(2026, 9, 2))      # la dépense du 1er est reportée
        self.assertEqual({c["name"]: c["initialBalance"] for c in later["categories"]}["Bazar"], 4000 - 1500)

    def test_aller_retour_par_le_format_repere(self):
        received = repere_to_ledgers({"format": "repere", "version": 1, "wallets": [
            ledger_to_repere_wallet("W", sample())]}).wallets[0].ledger
        self.assertEqual(received.openings, {"Bazar": 4000})

    def test_reception_la_categorie_neuve_prend_son_solde_la_categorie_existante_non(self):
        ports, events = make_ports(), EventEmitter()
        local = Ledger(categories=["Bazar"])
        local.set_opening_balance("Bazar", 100)
        ports.ledgers.save("principal", local)
        session = LedgerSession(ports.ledgers, events)
        wallets = WalletsUseCase(ports.registry, ports.ledgers, ports.locations, BalanceCalculator(), session,
                                 events, ports.files)
        wallets.start()
        sync = SyncUseCase(session, wallets, ports.ledgers, MagicMock(), ports.clock, events)
        theirs = Ledger(categories=["bazar", "Transport"])
        theirs.set_opening_balance("bazar", 999)
        theirs.set_opening_balance("Transport", 700)
        theirs.add_transaction(D(2026, 9, 1), "Transport", Kind.EXPENSE, "bus", 50)
        payload = {"format": "repere", "version": 1, "wallets": [ledger_to_repere_wallet("Principal", theirs)]}
        sync.receive(payload)
        merged = ports.ledgers.stored["principal"]
        self.assertEqual(merged.openings, {"Bazar": 100, "Transport": 700})      # « Bazar » local n'est pas écrasé


class CategoriesScreenTest(unittest.TestCase):
    def setUp(self):
        self.start(0)

    def start(self, initial_balance):
        self.ports, self.ui = make_ports(), make_ui()
        self.ports.ledgers.save("principal", Ledger(initial_balance=initial_balance))
        self.app = build_application(self.ui, self.ports, "/export")
        self.app.start()
        self.listener = self.ui.categories.set_listener.call_args[0][0]

    def stored(self):
        return self.ports.ledgers.stored["principal"]

    def add(self, name, balance):
        self.ui.categories.get_new_name.return_value = name
        self.ui.categories.get_new_balance_text.return_value = balance
        self.listener.on_add()

    def test_creation_avec_le_solde_actuel(self):
        self.start(10000)
        self.add("Bazar", "3 500")
        self.assertEqual(self.stored().openings, {"Bazar": 3500})
        self.ui.categories.clear_new_name.assert_called()
        rows = self.ui.categories.show_categories.call_args[0][0]
        self.assertEqual(rows[0].values, ("Bazar", 0, "—", "3 500 Ar"))
        self.ui.dialogs.warning.assert_not_called()

    def test_solde_invalide_ne_cree_rien(self):
        self.add("Bazar", "beaucoup")
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self.stored().categories, [])

    def test_avertissement_quand_les_soldes_depassent_le_solde_initial(self):
        self.start(1000)
        self.add("Bazar", "1 500")
        self.assertIn("500 Ar", self.ui.dialogs.warning.call_args[0][1])
        self.assertEqual(self.stored().openings, {"Bazar": 1500})                # non bloquant

    def test_modifier_nom_budget_et_solde(self):
        self.add("Bazar", "100")
        self.ui.categories.get_selected_id.return_value = "0"
        self.ui.dialogs.ask_values.return_value = ["Marché", "2 000", "300"]
        self.listener.on_edit()
        fields = self.ui.dialogs.ask_values.call_args[0][2]
        self.assertEqual([(f.label, f.initial, f.kind) for f in fields],
                         [("Nom", "Bazar", "text"), ("Budget par jour (Ar, 0 = aucun)", "0", "amount"),
                          ("Solde de départ (Ar)", "100", "amount")])
        ledger = self.stored()
        self.assertEqual((ledger.categories, ledger.budgets, ledger.openings),
                         (["Marché"], {"Marché": 2000}, {"Marché": 300}))

    def test_modification_refusee_ne_change_rien(self):
        self.add("Bazar", "100")
        self.add("Riz", "0")
        self.ui.categories.get_selected_id.return_value = "1"                    # « Riz »
        self.ui.dialogs.ask_values.return_value = ["bazar", "50", "9"]           # nom déjà pris
        self.listener.on_edit()
        self.ui.dialogs.warning.assert_called()
        self.assertEqual((self.stored().budgets, self.stored().openings), ({}, {"Bazar": 100}))


if __name__ == "__main__":
    unittest.main()
