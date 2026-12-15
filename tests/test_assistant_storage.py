"""Adresse (variable d'environnement), jeton et options (base SQLite), conversations (SQLite et mémoire)."""
import datetime as dt
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing

from suivi.adapters.driven.assistant_settings import JsonFileAssistantSettings
from suivi.adapters.driven.env_endpoint import ASSISTANT_URL_VARIABLE, EnvAssistantEndpoint
from suivi.adapters.driven.memory_conversations import InMemoryConversationStore
from suivi.adapters.driven.sqlite.assistant_settings import SqliteAssistantSettings
from suivi.adapters.driven.sqlite.conversations import SqliteConversationStore
from suivi.adapters.driven.sqlite.schema import MIGRATIONS
from suivi.adapters.driven.sqlite.storage import SqliteDatabase
from suivi.application.dto import AssistantSettings, StoredMessage
from suivi.application.errors import StorageError

TOKEN = "jeton-de-test-1234567890"


class EnvEndpointTest(unittest.TestCase):
    def test_lue_dans_l_environnement_et_nettoyee(self):
        env = {ASSISTANT_URL_VARIABLE: "  https://assistant.example.com/ "}
        endpoint = EnvAssistantEndpoint(env)
        self.assertEqual((endpoint.variable, endpoint.url()), ("MYBUDGET_ASSISTANT_URL", "https://assistant.example.com"))
        env[ASSISTANT_URL_VARIABLE] = "http://localhost:8000"                       # relue à chaque appel
        self.assertEqual(endpoint.url(), "http://localhost:8000")

    def test_absente(self):
        self.assertEqual(EnvAssistantEndpoint({}).url(), "")
        self.assertEqual(EnvAssistantEndpoint({ASSISTANT_URL_VARIABLE: "   "}).url(), "")

    def test_l_environnement_reel_par_defaut(self):
        os.environ[ASSISTANT_URL_VARIABLE] = "https://reel.example.com"
        try:
            self.assertEqual(EnvAssistantEndpoint().url(), "https://reel.example.com")
        finally:
            del os.environ[ASSISTANT_URL_VARIABLE]


class SqliteSettingsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.db = SqliteDatabase(os.path.join(self.folder, "repere.db"))
        self.store = SqliteAssistantSettings(self.db)

    def test_vide_au_depart_outils_actives(self):
        self.assertEqual(self.store.load(), AssistantSettings())
        self.assertTrue(self.store.load().use_tools)

    def test_enregistrer_puis_relire_dans_la_base(self):
        self.store.save(AssistantSettings("", TOKEN, True, False))
        self.assertEqual(SqliteAssistantSettings(SqliteDatabase(self.db.path)).load(),
                         AssistantSettings("", TOKEN, True, False))
        with closing(sqlite3.connect(self.db.path)) as con:
            keys = {k for (k,) in con.execute("SELECT key FROM app_setting")}
        self.assertEqual(keys, {"assistant_token", "assistant_send_labels", "assistant_use_tools"})
        self.assertEqual(os.listdir(self.folder), ["repere.db"])                    # aucun fichier de réglages

    def test_l_adresse_n_est_jamais_enregistree(self):
        self.store.save(AssistantSettings("https://x.example.com", TOKEN))
        self.assertEqual(self.store.load().url, "")

    def test_remplacement(self):
        self.store.save(AssistantSettings("", "1" * 20, False, True))
        self.store.save(AssistantSettings("", "2" * 20, True, False))
        self.assertEqual(self.store.load(), AssistantSettings("", "2" * 20, True, False))

    def test_reprise_de_l_ancien_fichier_json(self):
        JsonFileAssistantSettings(self.folder).save(AssistantSettings("https://old.example.com", TOKEN, True, False))
        store = SqliteAssistantSettings(self.db, legacy=JsonFileAssistantSettings(self.folder))
        self.assertEqual(store.load(), AssistantSettings("", TOKEN, True, False))
        os.remove(os.path.join(self.folder, "assistant.json"))                      # désormais copiée dans la base
        self.assertEqual(store.load().token, TOKEN)

    def test_pas_de_reprise_si_la_base_a_deja_un_jeton(self):
        self.store.save(AssistantSettings("", "dans-la-base-12345678", False, True))
        JsonFileAssistantSettings(self.folder).save(AssistantSettings("", TOKEN))
        store = SqliteAssistantSettings(self.db, legacy=JsonFileAssistantSettings(self.folder))
        self.assertEqual(store.load().token, "dans-la-base-12345678")

    def test_base_inaccessible(self):
        broken = SqliteAssistantSettings(SqliteDatabase(os.path.join(self.folder, "absent", "repere.db")))
        with self.assertRaises(StorageError):
            broken.load()
        with self.assertRaises(StorageError):
            broken.save(AssistantSettings("", TOKEN))


class ConversationStoreContract:
    """Le même contrat pour la base et pour la mémoire."""

    def make(self):
        raise NotImplementedError

    def setUp(self):
        self.store = self.make()

    def test_creation_et_lecture(self):
        cid = self.store.append(None, "Titre", [StoredMessage("user", "Q"), StoredMessage("assistant", "R", "gemini")])
        self.assertEqual(self.store.messages(cid), [StoredMessage("user", "Q"), StoredMessage("assistant", "R", "gemini")])
        (summary,) = self.store.summaries(10)
        self.assertEqual((summary.id, summary.title), (cid, "Titre"))
        self.assertIsInstance(summary.updated_at, dt.datetime)

    def test_ajout_a_une_conversation_existante(self):
        cid = self.store.append(None, "Titre", [StoredMessage("user", "Q1")])
        self.assertEqual(self.store.append(cid, "ignoré", [StoredMessage("assistant", "R1"), StoredMessage("tools", "T")]), cid)
        self.assertEqual([m.kind for m in self.store.messages(cid)], ["user", "assistant", "tools"])
        self.assertEqual(self.store.summaries(10)[0].title, "Titre")

    def test_ajout_a_une_conversation_inexistante(self):
        with self.assertRaises(StorageError):
            self.store.append(999, "x", [StoredMessage("user", "Q")])

    def test_la_plus_recemment_utilisee_d_abord_et_limite(self):
        ids = []
        for i in range(3):
            ids.append(self.store.append(None, f"C{i}", [StoredMessage("user", "Q")]))
            time.sleep(0.01)                                                        # l'horodatage est à la milliseconde
        self.store.append(ids[0], "", [StoredMessage("user", "Relance")])
        self.assertEqual([s.id for s in self.store.summaries(10)], [ids[0], ids[2], ids[1]])
        self.assertEqual(len(self.store.summaries(2)), 2)

    def test_suppression(self):
        keep = self.store.append(None, "Garder", [StoredMessage("user", "Q")])
        gone = self.store.append(None, "Supprimer", [StoredMessage("user", "Q")])
        self.store.delete(gone)
        self.store.delete(gone)                                                     # sans effet la seconde fois
        self.assertEqual([s.id for s in self.store.summaries(10)], [keep])
        self.assertEqual(self.store.messages(gone), [])

    def test_conversation_inconnue(self):
        self.assertEqual(self.store.messages(42), [])


class SqliteConversationsTest(ConversationStoreContract, unittest.TestCase):
    def make(self):
        self.path = os.path.join(tempfile.mkdtemp(), "repere.db")
        return SqliteConversationStore(SqliteDatabase(self.path))

    def test_survit_a_la_fermeture(self):
        cid = self.store.append(None, "Titre", [StoredMessage("user", "Q")])
        again = SqliteConversationStore(SqliteDatabase(self.path))
        self.assertEqual(again.messages(cid), [StoredMessage("user", "Q")])

    def test_les_messages_partent_avec_la_conversation(self):
        cid = self.store.append(None, "Titre", [StoredMessage("user", "Q")])
        self.store.delete(cid)
        with closing(sqlite3.connect(self.path)) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM assistant_message").fetchone()[0], 0)

    def test_tout_ou_rien(self):
        cid = self.store.append(None, "Titre", [StoredMessage("user", "Q")])
        with self.assertRaises(StorageError):
            self.store.append(cid, "", [StoredMessage("assistant", "R"), StoredMessage("inconnu", "X")])
        self.assertEqual(len(self.store.messages(cid)), 1)                          # « R » n'a pas été écrit non plus

    def test_migration_d_une_base_du_schema_5(self):
        path = os.path.join(tempfile.mkdtemp(), "ancienne.db")
        with closing(sqlite3.connect(path)) as con:
            for number in range(5):
                con.executescript(f"BEGIN;\n{MIGRATIONS[number]}\nPRAGMA user_version = {number + 1};\nCOMMIT;")
            con.execute("INSERT INTO app_setting(key, value) VALUES('active_wallet', 'w')")
            con.commit()
        store = SqliteConversationStore(SqliteDatabase(path))
        cid = store.append(None, "Titre", [StoredMessage("user", "Q")])
        self.assertEqual(store.messages(cid), [StoredMessage("user", "Q")])
        with closing(sqlite3.connect(path)) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertEqual(con.execute("SELECT value FROM app_setting WHERE key = 'active_wallet'").fetchone()[0], "w")
        self.assertTrue(os.path.exists(path + ".bak-v5"))                           # copie avant migration


class MemoryConversationsTest(ConversationStoreContract, unittest.TestCase):
    def make(self):
        return InMemoryConversationStore()


if __name__ == "__main__":
    unittest.main()
