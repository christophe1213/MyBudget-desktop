"""Autocomplétion des libellés et montants : filtrage (pur), règle d'enregistrement, contrat des deux stockages
(mémoire et SQLite), migration V4 et sauvegarde automatique de la base."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

from suivi.adapters.driven.memory_labels import InMemoryLabelSuggestions
from suivi.adapters.driven.sqlite.labels import SqliteLabelSuggestions
from suivi.adapters.driven.sqlite.schema import MIGRATIONS, SCHEMA_V1, SCHEMA_V2, SCHEMA_V3
from suivi.adapters.driven.sqlite.storage import SqliteDatabase
from suivi.adapters.driven.wiring import DATABASE_FILE
from suivi.adapters.driving.gui.contract.dto import LabelEntry
from suivi.adapters.driving.gui.suggestions import amount_choices, fold, label_choices
from suivi.application.use_cases.labels import LabelMemoryUseCase
from suivi.domain.model.transaction import Kind

E, D = Kind.EXPENSE, Kind.DEPOSIT


class FilterTest(unittest.TestCase):
    ENTRIES = [LabelEntry(False, "Pain", 500), LabelEntry(False, "Café", 2000), LabelEntry(False, "Cantine", 1500),
               LabelEntry(False, "Carburant", 30000), LabelEntry(False, "Café", 2500), LabelEntry(False, "Le café", 900),
               LabelEntry(True, "Salaire", 800000)]

    def test_fold_ignore_accents_casse_et_espaces(self):
        self.assertEqual(fold("  CAFÉ   au  lait "), "cafe au lait")

    def test_texte_vide_propose_les_plus_utilises_de_la_bonne_nature(self):
        values = [c.value for c in label_choices(self.ENTRIES, "", deposit=False)]
        self.assertEqual(values, ["Pain", "Café", "Cantine", "Carburant", "Café", "Le café"])    # ordre conservé, pas de salaire
        self.assertEqual([c.value for c in label_choices(self.ENTRIES, "", deposit=True)], ["Salaire"])

    def test_commence_par_avant_contient(self):
        choices = label_choices(self.ENTRIES, "caf", deposit=False)
        self.assertEqual([(c.value, c.amount) for c in choices],
                         [("Café", 2000), ("Café", 2500), ("Le café", 900)])
        self.assertEqual(choices[0].detail, "2 000 Ar")

    def test_sans_accent_et_sans_majuscule(self):
        self.assertEqual({c.value for c in label_choices(self.ENTRIES, "CAFE", deposit=False)}, {"Café", "Le café"})

    def test_aucune_proposition(self):
        self.assertEqual(label_choices(self.ENTRIES, "zzz", deposit=False), [])

    def test_limite(self):
        many = [LabelEntry(False, f"Article {i}", 100 + i) for i in range(20)]
        self.assertEqual(len(label_choices(many, "", deposit=False)), 8)
        self.assertEqual(len(label_choices(many, "", deposit=False, limit=3)), 3)

    def test_montants_du_libelle(self):
        self.assertEqual([c.value for c in amount_choices(self.ENTRIES, "café", "", deposit=False)], ["2 000", "2 500"])
        self.assertEqual([c.amount for c in amount_choices(self.ENTRIES, "CAFE", "", deposit=False)], [2000, 2500])

    def test_montants_filtres_par_les_chiffres_tapes(self):
        self.assertEqual([c.value for c in amount_choices(self.ENTRIES, "Café", "25", deposit=False)], ["2 500"])
        self.assertEqual([c.value for c in amount_choices(self.ENTRIES, "Café", "2 5", deposit=False)], ["2 500"])
        self.assertEqual(amount_choices(self.ENTRIES, "Café", "9", deposit=False), [])

    def test_montants_libelle_inconnu_vide_ou_autre_nature(self):
        self.assertEqual(amount_choices(self.ENTRIES, "", "", deposit=False), [])
        self.assertEqual(amount_choices(self.ENTRIES, "Inconnu", "", deposit=False), [])
        self.assertEqual(amount_choices(self.ENTRIES, "Salaire", "", deposit=False), [])
        self.assertEqual([c.amount for c in amount_choices(self.ENTRIES, "Salaire", "", deposit=True)], [800000])


class StoreContract:
    """Même comportement pour tous les stockages de libellés."""

    def make_store(self):
        raise NotImplementedError

    def setUp(self):
        self.store = self.make_store()

    def pairs(self):
        return [(s.kind, s.label, s.amount, s.uses) for s in self.store.all(100)]

    def test_vide_au_depart(self):
        self.assertEqual(self.store.all(10), [])
        self.assertFalse(self.store.exists(E, "Café", 2000))

    def test_ajout_puis_existence(self):
        self.store.add(E, "Café", 2000)
        self.assertTrue(self.store.exists(E, "Café", 2000))
        self.assertFalse(self.store.exists(E, "Café", 2500))          # autre montant : autre paire
        self.assertFalse(self.store.exists(D, "Café", 2000))          # autre nature : autre paire
        self.assertEqual(self.pairs(), [(E, "Café", 2000, 1)])

    def test_le_libelle_ne_depend_pas_de_la_casse(self):
        self.store.add(E, "Café", 2000)
        self.assertTrue(self.store.exists(E, "CAFé", 2000))                       # « CAFé » ~ « Café » (casse ASCII)
        self.store.add(E, "cAFé", 2000)                                           # doublon : sans effet
        self.assertEqual(len(self.pairs()), 1)

    def test_ajout_d_une_paire_deja_connue_ne_cree_pas_de_doublon(self):
        self.store.add(E, "Pain", 500)
        self.store.add(E, "Pain", 500)
        self.assertEqual(self.pairs(), [(E, "Pain", 500, 1)])

    def test_touch_compte_une_utilisation_de_plus(self):
        self.store.add(E, "Pain", 500)
        self.store.touch(E, "Pain", 500)
        self.store.touch(E, "pain", 500)
        self.assertEqual(self.pairs(), [(E, "Pain", 500, 3)])
        self.store.touch(E, "Inconnu", 1)                             # paire inconnue : sans effet
        self.assertEqual(len(self.pairs()), 1)

    def test_ordre_les_plus_utilises_d_abord_puis_les_plus_recents(self):
        self.store.add(E, "Rare", 100)
        self.store.add(E, "Courant", 200)
        self.store.touch(E, "Courant", 200)
        self.store.add(E, "Récent", 300)
        self.assertEqual([p[1] for p in self.pairs()], ["Courant", "Récent", "Rare"])

    def test_limite(self):
        for i in range(5):
            self.store.add(E, f"Article {i}", 100 + i)
        self.assertEqual(len(self.store.all(3)), 3)


class InMemoryStoreTest(StoreContract, unittest.TestCase):
    def make_store(self):
        return InMemoryLabelSuggestions()


class SqliteStoreTest(StoreContract, unittest.TestCase):
    def make_store(self):
        self.folder = tempfile.mkdtemp()
        self.database = SqliteDatabase(os.path.join(self.folder, DATABASE_FILE))
        return SqliteLabelSuggestions(self.database)

    def test_persistance_entre_deux_ouvertures_de_la_base(self):
        self.store.add(D, "Salaire", 800000)
        again = SqliteLabelSuggestions(SqliteDatabase(os.path.join(self.folder, DATABASE_FILE)))
        self.assertEqual([(s.kind, s.label, s.amount) for s in again.all(10)], [(D, "Salaire", 800000)])

    def test_la_base_refuse_les_valeurs_invalides(self):
        with closing(self.database.connect()) as con:
            for kind, label, amount in (("autre", "x", 1), ("expense", "   ", 1), ("expense", "x", 0), ("expense", "x", "1.5")):
                with self.assertRaises(sqlite3.IntegrityError, msg=repr((kind, label, amount))):
                    con.execute("INSERT INTO label_suggestion(kind, label, amount) VALUES(?, ?, ?)", (kind, label, amount))
            con.execute("INSERT INTO label_suggestion(kind, label, amount) VALUES('expense', 'x', 1)")
            with self.assertRaises(sqlite3.IntegrityError):                       # même paire, casse différente
                con.execute("INSERT INTO label_suggestion(kind, label, amount) VALUES('expense', 'X', 1)")

    def test_la_table_transaction_n_est_pas_touchee(self):
        with closing(self.database.connect()) as con:
            columns = [r[1] for r in con.execute('PRAGMA table_info("transaction")')]
        self.assertNotIn("label_suggestion", columns)
        self.assertIn("label", columns)


class RememberRuleTest(unittest.TestCase):
    def setUp(self):
        self.memory = LabelMemoryUseCase(InMemoryLabelSuggestions())

    def known(self):
        return [(s.label, s.amount, s.uses) for s in self.memory.suggestions()]

    def test_libelle_nouveau_est_enregistre(self):
        self.assertTrue(self.memory.remember(E, "Café", 2000))
        self.assertEqual(self.known(), [("Café", 2000, 1)])

    def test_meme_libelle_autre_montant_est_enregistre(self):
        self.memory.remember(E, "Café", 2000)
        self.assertTrue(self.memory.remember(E, "Café", 2500))
        self.assertEqual(sorted(self.known()), [("Café", 2000, 1), ("Café", 2500, 1)])

    def test_meme_libelle_meme_montant_n_est_pas_enregistre(self):
        self.memory.remember(E, "Café", 2000)
        self.assertFalse(self.memory.remember(E, "Café", 2000))
        self.assertFalse(self.memory.remember(E, "  café ", 2000))               # espaces et casse sans importance
        self.assertEqual(self.known(), [("Café", 2000, 3)])                      # seulement le compteur d'usage

    def test_meme_libelle_pour_une_autre_nature_est_enregistre(self):
        self.memory.remember(E, "Prime", 5000)
        self.assertTrue(self.memory.remember(D, "Prime", 5000))
        self.assertEqual(len(self.memory.suggestions()), 2)

    def test_saisies_vides_ignorees(self):
        for label, amount in (("", 100), ("   ", 100), ("Café", 0), ("Café", -5)):
            self.assertFalse(self.memory.remember(E, label, amount), (label, amount))
        self.assertEqual(self.known(), [])

    def test_espaces_internes_normalises(self):
        self.memory.remember(E, "Café   au   lait", 1000)
        self.assertEqual(self.known(), [("Café au lait", 1000, 1)])


class MigrationBackupTest(unittest.TestCase):
    """Une base qui contient déjà des données est copiée avant d'être migrée vers le schéma 4."""

    def make_old_database(self, version=3):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, DATABASE_FILE)
        with closing(sqlite3.connect(path)) as con:
            for script in (SCHEMA_V1, SCHEMA_V2, SCHEMA_V3)[:version]:
                con.executescript(script)
            con.execute(f"PRAGMA user_version = {version}")
            con.execute("INSERT INTO app_setting(key, value) VALUES('marqueur', 'avant migration')")
            con.commit()
        return folder, path

    def test_migration_v3_vers_v4_avec_copie_de_securite(self):
        folder, path = self.make_old_database(3)
        with closing(SqliteDatabase(path).connect()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertEqual(con.execute("SELECT count(*) FROM label_suggestion").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT value FROM app_setting WHERE key='marqueur'").fetchone()[0],
                             "avant migration")                                   # les données existantes sont intactes
        backup = path + ".bak-v3"
        self.assertTrue(os.path.exists(backup))
        with closing(sqlite3.connect(backup)) as con:                              # la copie est la base d'avant
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(con.execute("SELECT value FROM app_setting WHERE key='marqueur'").fetchone()[0],
                             "avant migration")
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("label_suggestion", tables)

    def test_la_copie_n_est_jamais_ecrasee(self):
        folder, path = self.make_old_database(3)
        with open(path + ".bak-v3", "wb") as f:
            f.write(b"copie existante")
        SqliteDatabase(path).connect().close()
        with open(path + ".bak-v3", "rb") as f:
            self.assertEqual(f.read(), b"copie existante")

    def test_base_neuve_ou_a_jour_pas_de_copie(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, DATABASE_FILE)
        SqliteDatabase(path).connect().close()                                    # création
        SqliteDatabase(path).connect().close()                                    # réouverture
        self.assertEqual([f for f in os.listdir(folder) if ".bak" in f], [])


if __name__ == "__main__":
    unittest.main()
