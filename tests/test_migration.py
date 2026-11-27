import datetime as dt
import os
import tempfile
import unittest

from migrate_excel_to_sqlite import migrate
from suivi.adapters.driven.migration import UNCATEGORISED, database_exists, has_legacy_data
from suivi.adapters.driven.sync_journal import TextSyncJournal
from suivi.adapters.driven.wiring import sqlite_journal
from suivi.adapters.driven.wiring import excel_ports, sqlite_ports
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind, Transaction
from suivi.domain.model.wallet import WalletCatalog, WalletRef


class MigrationTest(unittest.TestCase):
    def test_excel_vers_sqlite_via_les_ports(self):
        folder = tempfile.mkdtemp()
        excel = excel_ports(folder)
        bank = Ledger(initial_balance=500, categories=["loyer"])
        bank.add_transaction(dt.date(2026, 9, 1), "loyer", Kind.EXPENSE, "septembre", 120000)
        excel.ledgers.save("transactions.xlsx", Ledger(categories=["riz"]))
        excel.ledgers.save("transactions_banque.xlsx", bank)
        excel.registry.save(WalletCatalog((WalletRef("Principal", "transactions.xlsx"),
                                           WalletRef("Banque", "transactions_banque.xlsx")), "Banque"))
        report = migrate(folder)
        self.assertEqual((report.wallets, report.skipped), (2, ()))
        sqlite = sqlite_ports(folder)
        catalog = sqlite.registry.load()
        self.assertEqual((catalog.names, catalog.active), (["Principal", "Banque"], "Banque"))
        moved = sqlite.ledgers.load(catalog.find("Banque").location)
        self.assertEqual((moved.initial_balance, moved.transactions[0].amount), (500, 120000))

    def legacy(self):
        folder = tempfile.mkdtemp()
        return folder, excel_ports(folder)

    def test_les_transactions_sans_categorie_vont_dans_sans_categorie(self):
        folder, excel = self.legacy()
        ledger = Ledger(categories=["riz"])
        ledger.add_transaction(dt.date(2026, 9, 1), "riz", Kind.EXPENSE, "x", 100)
        ledger.merge([Transaction(dt.date(2026, 9, 2), "", Kind.EXPENSE, "mystère", 50)])
        excel.ledgers.save("transactions.xlsx", ledger)
        report = migrate(folder)
        self.assertEqual(report.wallets, 1)
        self.assertIn("1 transaction(s) sans catégorie", report.adjusted[0])
        sqlite = sqlite_ports(folder)
        moved = sqlite.ledgers.load(sqlite.registry.load().find("Principal").location)
        self.assertEqual(sorted(moved.categories), sorted(["riz", UNCATEGORISED]))
        self.assertEqual(len(moved.transactions), 2)

    def test_un_portefeuille_que_la_base_refuse_est_signale_sans_bloquer_les_autres(self):
        folder, excel = self.legacy()
        excel.ledgers.save("a.xlsx", Ledger(initial_balance=-50, categories=["x"]))   # solde négatif : refusé par la base
        excel.ledgers.save("b.xlsx", Ledger(initial_balance=10, categories=["y"]))
        excel.registry.save(WalletCatalog((WalletRef("A", "a.xlsx"), WalletRef("B", "b.xlsx")), "A"))
        report = migrate(folder)
        self.assertEqual((report.migrated, [name for name, _why in report.skipped]), (("B",), ["A"]))
        self.assertIn("négatif", report.skipped[0][1])
        self.assertEqual(sqlite_ports(folder).registry.load().names, ["B"])

    def test_relancer_ne_duplique_rien_et_le_journal_est_copie_une_fois(self):
        folder, excel = self.legacy()
        excel.ledgers.save("transactions.xlsx", Ledger(categories=["riz"]))
        TextSyncJournal(os.path.join(folder, "journal_synchronisation.txt")).append("2026-11-20 10:00:00 | envoi | ok")
        first = migrate(folder)
        again = migrate(folder)
        self.assertEqual((first.wallets, first.journal_lines), (1, 1))
        self.assertEqual((again.wallets, again.journal_lines, again.skipped), (0, 0, (("Principal", "déjà présent dans la base"),)))
        self.assertEqual(sqlite_ports(folder).registry.load().names, ["Principal"])
        self.assertEqual(sqlite_journal(folder).tail(10), ["2026-11-20 10:00:00 | envoi | ok"])
        self.assertTrue(os.path.exists(os.path.join(folder, "transactions.xlsx")))      # rien n'est supprimé

    def test_detection_des_anciennes_donnees(self):
        folder = tempfile.mkdtemp()
        self.assertEqual((has_legacy_data(folder), database_exists(folder)), (False, False))
        excel_ports(folder).registry.save(WalletCatalog((WalletRef("Principal", "transactions.xlsx"),), "Principal"))
        migrate(folder)
        self.assertEqual((has_legacy_data(folder), database_exists(folder)), (True, True))


if __name__ == "__main__":
    unittest.main()
