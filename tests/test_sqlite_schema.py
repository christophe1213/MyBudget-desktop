"""Ce qui est propre à la base SQLite : schéma fidèle à la version web, écriture différentielle, suppression en
cascade, réglage du portefeuille ouvert, journal. (Le contrat commun aux stockages est dans test_storage_contract.)"""
import datetime as dt
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing

from suivi.adapters.driven.sqlite.journal import SqliteSyncJournal
from suivi.adapters.driven.sqlite.schema import MIGRATIONS
from suivi.adapters.driven.sqlite.storage import SqliteDatabase
from suivi.adapters.driven.wiring import DATABASE_FILE, sqlite_ports
from suivi.application.errors import StorageError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind, Transaction
from suivi.domain.model.wallet import WalletCatalog, WalletRef

D = dt.date


def ledger() -> Ledger:
    ledger = Ledger(initial_balance=1000, categories=["Bazar", "Loyer"])
    ledger.add_transaction(D(2026, 9, 1), "Bazar", Kind.DEPOSIT, "paie", 50000)
    ledger.add_transaction(D(2026, 9, 2), "Bazar", Kind.EXPENSE, "riz", 3200)
    ledger.add_transaction(D(2026, 9, 2), "Bazar", Kind.EXPENSE, "riz", 3200)   # deux lignes identiques
    ledger.set_daily_budget("Bazar", 2000)
    return ledger


class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.ports = sqlite_ports(self.folder)
        self.db = SqliteDatabase(os.path.join(self.folder, DATABASE_FILE))
        self.where = self.ports.locations.suggest_location("w", [])

    def query(self, sql, *params):
        with closing(self.db.connect()) as con:
            return con.execute(sql, params).fetchall()

    def test_version_du_schema_et_cles_etrangeres(self):
        with closing(self.db.connect()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({"app_user", "wallet", "category", "transaction", "sync_device", "app_setting",
                              "sync_log"}, tables)

    def test_identifiants_uuid_et_dates_par_defaut(self):
        with closing(self.db.connect()) as con, con:
            con.execute("INSERT INTO wallet(name) VALUES('x')")
            wid, created = con.execute("SELECT id, created_at FROM wallet").fetchone()
        self.assertRegex(wid, r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
        self.assertRegex(created, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")

    def test_les_contraintes_du_schema_sont_actives(self):
        self.ports.ledgers.save(self.where, ledger())
        cid = self.query("SELECT id FROM category WHERE name='Bazar'")[0][0]
        with closing(self.db.connect()) as con:
            for sql, params in [
                ('INSERT INTO "transaction"(category_id, date, kind, amount) VALUES(?, ?, ?, ?)', (cid, "2026-09-01", "deposit", 0)),
                ('INSERT INTO "transaction"(category_id, date, kind, amount) VALUES(?, ?, ?, ?)', (cid, "pas une date", "deposit", 5)),
                ('INSERT INTO "transaction"(category_id, date, kind, amount) VALUES(?, ?, ?, ?)', ("inconnue", "2026-09-01", "deposit", 5)),
                ("INSERT INTO category(wallet_id, name) VALUES(?, ?)", (self.where, "BAZAR")),    # doublon sans tenir compte de la casse
                ("INSERT INTO wallet(name) VALUES(?)", (f"Nouveau portefeuille {self.where}".upper(),)),
            ]:
                with self.subTest(sql=sql[:40], params=params), self.assertRaises(sqlite3.IntegrityError):
                    con.execute(sql, params)
            with self.assertRaises(sqlite3.IntegrityError):     # RESTRICT : catégorie utilisée
                con.execute("DELETE FROM category WHERE id = ?", (cid,))

    def test_reecrire_garde_les_lignes_inchangees(self):
        self.ports.ledgers.save(self.where, ledger())
        before = self.query('SELECT id, created_at FROM "transaction" ORDER BY rowid')
        again = ledger()
        again.add_transaction(D(2026, 9, 3), "Loyer", Kind.EXPENSE, "septembre", 120000)
        self.ports.ledgers.save(self.where, again)
        after = self.query('SELECT id, created_at FROM "transaction" ORDER BY rowid')
        self.assertEqual(after[:3], before)                       # les trois premières lignes sont intactes
        self.assertEqual(len(after), 4)
        self.assertEqual(len(self.ports.ledgers.load(self.where).transactions), 4)

    def test_solde_de_depart_des_categories_ecrit_et_relu(self):
        with_openings = ledger()
        with_openings.set_opening_balance("Bazar", 700)
        self.ports.ledgers.save(self.where, with_openings)
        self.assertEqual(self.query("SELECT name, initial_balance FROM category ORDER BY name"),
                         [("Bazar", 700), ("Loyer", 0)])
        self.assertEqual(self.ports.ledgers.load(self.where).openings, {"Bazar": 700})
        with_openings.set_opening_balance("Bazar", 0)
        self.ports.ledgers.save(self.where, with_openings)
        self.assertEqual(self.query("SELECT initial_balance FROM category WHERE name='Bazar'"), [(0,)])

    def test_supprimer_une_ligne_identique_n_en_retire_qu_une(self):
        self.ports.ledgers.save(self.where, ledger())
        smaller = ledger()
        smaller.remove_transactions([2])
        self.ports.ledgers.save(self.where, smaller)
        self.assertEqual(len(self.ports.ledgers.load(self.where).transactions), 2)

    def test_changer_la_casse_et_supprimer_une_categorie(self):
        self.ports.ledgers.save(self.where, ledger())
        edited = ledger()
        edited.rename_category("Bazar", "bazar")
        edited.remove_category("Loyer")
        self.ports.ledgers.save(self.where, edited)
        back = self.ports.ledgers.load(self.where)
        self.assertEqual(back.categories, ["bazar"])
        self.assertEqual(len(back.transactions), 3)
        self.assertEqual(self.query("SELECT COUNT(*) FROM category"), [(1,)])

    def test_donnees_refusees_par_le_schema_sont_expliquees_et_rien_n_est_ecrit(self):
        no_category = Ledger(categories=["a"])
        no_category.merge([Transaction(D(2026, 9, 1), "", Kind.EXPENSE, "x", 10)])
        with self.assertRaises(StorageError) as caught:
            self.ports.ledgers.save(self.where, no_category)
        self.assertIn("sans catégorie", str(caught.exception))
        negative = Ledger(initial_balance=-5)
        with self.assertRaises(StorageError):
            self.ports.ledgers.save(self.where, negative)
        self.assertFalse(self.ports.ledgers.exists(self.where))

    def test_registre_suppression_en_cascade_et_portefeuille_ouvert(self):
        a, b = WalletRef("Banque", self.where), WalletRef("Caisse", self.ports.locations.suggest_location("c", []))
        self.ports.ledgers.save(a.location, ledger())
        self.ports.ledgers.save(b.location, ledger())
        self.ports.registry.save(WalletCatalog((a, b), "Caisse"))
        self.assertEqual(self.ports.registry.load().active, "Caisse")
        self.assertEqual(self.query("SELECT value FROM app_setting WHERE key='active_wallet'"), [(b.location,)])
        self.ports.registry.save(WalletCatalog((b,), "Caisse"))          # « Banque » est retirée de la liste
        self.assertFalse(self.ports.ledgers.exists(a.location))
        self.assertEqual(self.query("SELECT COUNT(*) FROM category"), [(2,)])
        self.assertEqual(self.query('SELECT COUNT(*) FROM "transaction"'), [(3,)])   # seules celles de « Caisse » restent

    def test_nom_de_portefeuille_unique_sans_tenir_compte_de_la_casse(self):
        self.ports.registry.save(WalletCatalog((WalletRef("Banque", "a"),), "Banque"))
        with self.assertRaises(StorageError):
            self.ports.registry.save(WalletCatalog((WalletRef("Banque", "a"), WalletRef("BANQUE", "b")), "Banque"))

    def test_base_creee_par_une_version_plus_recente_est_refusee(self):
        with closing(self.db.connect()) as con:
            con.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
        with self.assertRaises(StorageError):
            self.db.connect()

    def test_journal_dans_la_base(self):
        journal = SqliteSyncJournal(self.db)
        self.assertEqual(journal.tail(5), [])
        for i in range(5):
            journal.append(f"ligne {i}")
        self.assertEqual(journal.tail(3), ["ligne 2", "ligne 3", "ligne 4"])
        self.assertEqual(journal.tail(0), [])
        self.assertIn("sync_log", journal.location)


if __name__ == "__main__":
    unittest.main()
