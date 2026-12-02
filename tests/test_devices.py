"""Mémoire des appareils de synchronisation : règles du cas d'usage, même contrat pour la RAM et SQLite, protocole
(hello, request avec date), migration V5 et sauvegarde de la base."""
import datetime as dt
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

from suivi.adapters.driven.memory_devices import InMemoryDeviceRegistry
from suivi.adapters.driven.sqlite.devices import SqliteDeviceRegistry
from suivi.adapters.driven.sqlite.schema import MIGRATIONS, SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4
from suivi.adapters.driven.sqlite.storage import SqliteDatabase
from suivi.adapters.driven.wiring import DATABASE_FILE
from suivi.adapters.driving import sync_protocol as protocol
from suivi.application.dto import KnownDevice
from suivi.application.use_cases import devices as devices_module
from suivi.application.use_cases.devices import DeviceMemoryUseCase, clean_name
from suivi.domain.model.errors import DomainError
from tests.fakes import FixedClock

D = dt.date
T = dt.datetime
KEY = "tablette-0001-abcdef"


def device(key=KEY, name="Tablette", address="192.168.1.20", seen=T(2026, 11, 1, 10, 0), sent=None, received=None,
           renamed=False) -> KnownDevice:
    return KnownDevice(key, name, address, T(2026, 10, 1, 9, 0), seen, sent, received, renamed)


class RegistryContract:
    """Même comportement pour tous les stockages d'appareils."""

    def make_registry(self):
        raise NotImplementedError

    def setUp(self):
        self.registry = self.make_registry()

    def test_vide_au_depart(self):
        self.assertEqual(self.registry.all(), [])
        self.assertIsNone(self.registry.find(KEY))

    def test_enregistrer_puis_retrouver(self):
        saved = device(sent=T(2026, 11, 2, 8, 30), received=T(2026, 10, 20, 17, 5), renamed=True)
        self.registry.save(saved)
        self.assertEqual(self.registry.find(KEY), saved)
        self.assertEqual(self.registry.all(), [saved])

    def test_enregistrer_deux_fois_met_a_jour_sans_doublon(self):
        self.registry.save(device())
        self.registry.save(device(name="Autre nom", address="192.168.1.99", sent=T(2026, 11, 3, 9, 0)))
        self.assertEqual(len(self.registry.all()), 1)
        found = self.registry.find(KEY)
        self.assertEqual((found.name, found.address, found.last_sent), ("Autre nom", "192.168.1.99", T(2026, 11, 3, 9, 0)))
        self.assertEqual(found.first_seen, T(2026, 10, 1, 9, 0))            # la première visite ne change jamais

    def test_les_plus_recemment_vus_d_abord(self):
        self.registry.save(device("ancien-0001", seen=T(2026, 1, 1)))
        self.registry.save(device("recent-0002", seen=T(2026, 12, 1)))
        self.assertEqual([d.key for d in self.registry.all()], ["recent-0002", "ancien-0001"])

    def test_oublier(self):
        self.registry.save(device())
        self.registry.forget(KEY)
        self.assertIsNone(self.registry.find(KEY))
        self.registry.forget(KEY)                                            # déjà oublié : sans effet


class InMemoryRegistryTest(RegistryContract, unittest.TestCase):
    def make_registry(self):
        return InMemoryDeviceRegistry()


class SqliteRegistryTest(RegistryContract, unittest.TestCase):
    def make_registry(self):
        self.folder = tempfile.mkdtemp()
        self.path = os.path.join(self.folder, DATABASE_FILE)
        self.database = SqliteDatabase(self.path)
        return SqliteDeviceRegistry(self.database)

    def test_persistance_entre_deux_ouvertures_de_la_base(self):
        self.registry.save(device(sent=T(2026, 11, 2, 8, 30)))
        again = SqliteDeviceRegistry(SqliteDatabase(self.path))
        self.assertEqual(again.find(KEY).last_sent, T(2026, 11, 2, 8, 30))

    def test_la_base_refuse_les_valeurs_invalides(self):
        with closing(self.database.connect()) as con:
            for key, name in (("", "x"), ("   ", "x"), ("cle-valide-1", ""), ("cle-valide-1", "   ")):
                with self.assertRaises(sqlite3.IntegrityError, msg=repr((key, name))):
                    con.execute("INSERT INTO known_device(device_key, name, first_seen_at, last_seen_at) "
                                "VALUES(?, ?, '2026-01-01T00:00:00', '2026-01-01T00:00:00')", (key, name))


class DeviceMemoryTest(unittest.TestCase):
    def setUp(self):
        self.clock = FixedClock(D(2026, 11, 1))
        self.registry = InMemoryDeviceRegistry()
        self.devices = DeviceMemoryUseCase(self.registry, self.clock)

    def test_nouvel_appareil(self):
        found = self.devices.identify(KEY, "  Samsung   de Thierry ", "192.168.1.12")
        self.assertEqual((found.key, found.name, found.address), (KEY, "Samsung de Thierry", "192.168.1.12"))
        self.assertEqual((found.first_seen, found.last_seen), (T(2026, 11, 1, 9, 0),) * 2)
        self.assertIsNone(found.last_sent)
        self.assertEqual(self.devices.known(), [found])

    def test_nouvel_appareil_sans_nom(self):
        self.assertEqual(self.devices.identify("ip:192.168.1.12", "", "192.168.1.12").name, "Appareil 192.168.1.12")
        self.assertEqual(self.devices.identify(KEY, "\x00\x07  ", "10.0.0.2").name, "Appareil 10.0.0.2")

    def test_retour_d_un_appareil_met_a_jour_adresse_et_visite(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.clock.advance(days=3)
        found = self.devices.identify(KEY, "Tablette", "192.168.1.55")
        self.assertEqual((found.address, found.last_seen, found.first_seen),
                         ("192.168.1.55", T(2026, 11, 4, 9, 0), T(2026, 11, 1, 9, 0)))
        self.assertEqual(len(self.devices.known()), 1)

    def test_le_nom_annonce_met_a_jour_un_nom_non_choisi(self):
        self.devices.identify(KEY, "", "192.168.1.20")                       # nom par défaut
        self.assertEqual(self.devices.identify(KEY, "Tablette", "192.168.1.20").name, "Tablette")
        self.assertEqual(self.devices.identify(KEY, "", "192.168.1.20").name, "Tablette")   # pas de nom : on garde

    def test_le_nom_choisi_par_l_utilisateur_n_est_jamais_remplace(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.devices.rename(KEY, "Tablette du salon")
        found = self.devices.identify(KEY, "Galaxy Tab S9", "192.168.1.20")
        self.assertEqual((found.name, found.renamed), ("Tablette du salon", True))

    def test_renommer(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        with self.assertRaises(DomainError):
            self.devices.rename(KEY, "   ")
        self.devices.rename("inconnu-00000", "Fantôme")                      # appareil inconnu : sans effet
        self.assertEqual([d.name for d in self.devices.known()], ["Tablette"])

    def test_nom_limite_et_nettoye(self):
        self.assertEqual(clean_name("a" * 100), "a" * devices_module.MAX_NAME_LENGTH)
        self.assertEqual(clean_name("Mon\ttéléphone\n  perso"), "Mon téléphone perso")

    def test_oublier(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.devices.forget(KEY)
        self.assertEqual(self.devices.known(), [])

    def test_enregistrer_envoi_et_reception(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.clock.advance(days=2)
        self.devices.record_sent(KEY)
        self.clock.advance(days=1)
        self.devices.record_received(KEY)
        found = self.devices.find(KEY)
        self.assertEqual((found.last_sent, found.last_received), (T(2026, 11, 3, 9, 0), T(2026, 11, 4, 9, 0)))
        self.devices.record_sent("inconnu-00000")                            # appareil inconnu : sans effet
        self.assertIsNone(self.devices.find("inconnu-00000"))

    # ---- date proposée ----------------------------------------------------------------------------------
    def test_date_proposee_aucun_appareil_ou_jamais_synchronise(self):
        self.assertIsNone(self.devices.suggested_start([]))
        self.assertIsNone(self.devices.suggested_start(["inconnu-00000"]))
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.assertIsNone(self.devices.suggested_start([KEY]))               # connu mais jamais synchronisé

    def test_date_proposee_une_seule_direction(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.clock.advance(days=5)
        self.devices.record_received(KEY)
        self.assertEqual(self.devices.suggested_start([KEY]), D(2026, 11, 6))

    def test_date_proposee_la_plus_ancienne_des_deux_directions(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.clock.advance(days=2)
        self.devices.record_received(KEY)                                    # 3 novembre
        self.clock.advance(days=10)
        self.devices.record_sent(KEY)                                        # 13 novembre
        self.assertEqual(self.devices.suggested_start([KEY]), D(2026, 11, 3))     # rien de ce qui n'a pas été reçu n'est perdu

    def test_date_proposee_plusieurs_appareils(self):
        for key, days in (("appareil-aaaa1", 1), ("appareil-bbbb2", 7)):
            self.devices.identify(key, key, "10.0.0.1")
            self.clock.advance(days=days)
            self.devices.record_sent(key)
        self.assertEqual(self.devices.suggested_start(["appareil-aaaa1", "appareil-bbbb2"]), D(2026, 11, 2))
        self.devices.identify("nouveau-cccc3", "Nouveau", "10.0.0.3")
        self.assertIsNone(self.devices.suggested_start(["appareil-aaaa1", "nouveau-cccc3"]))   # un nouveau veut tout

    def test_marge_de_securite(self):
        self.devices.identify(KEY, "Tablette", "192.168.1.20")
        self.clock.advance(days=9)
        self.devices.record_sent(KEY)
        original = devices_module.SUGGESTION_MARGIN_DAYS
        devices_module.SUGGESTION_MARGIN_DAYS = 3
        try:
            self.assertEqual(self.devices.suggested_start([KEY]), D(2026, 11, 7))
        finally:
            devices_module.SUGGESTION_MARGIN_DAYS = original


class ProtocolTest(unittest.TestCase):
    def test_hello_est_un_type_connu(self):
        kind, body = protocol.parse(json.dumps({"type": "hello", "deviceId": KEY, "name": "Tablette"}))
        self.assertEqual(kind, "hello")
        self.assertEqual(protocol.device_info(body), (KEY, "Tablette"))

    def test_nom_facultatif_ou_illisible(self):
        self.assertEqual(protocol.device_info({"deviceId": KEY}), (KEY, ""))
        self.assertEqual(protocol.device_info({"deviceId": KEY, "name": 42}), (KEY, ""))

    def test_identifiants_refuses(self):
        for bad in (None, 12345678, "", "court", "a" * 101, "espace dedans12", "ip:192.168.1.5", "caractère-é-interdit"):
            with self.assertRaises(protocol.MessageError, msg=repr(bad)):
                protocol.device_info({"deviceId": bad})

    def test_demande_avec_ou_sans_date(self):
        self.assertEqual(json.loads(protocol.request_message()), {"type": "request"})
        self.assertEqual(json.loads(protocol.request_message(D(2026, 11, 12))), {"type": "request", "start": "2026-11-12"})


class MigrationV5Test(unittest.TestCase):
    def make_v4_database(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, DATABASE_FILE)
        with closing(sqlite3.connect(path)) as con:
            for script in (SCHEMA_V1, SCHEMA_V2, SCHEMA_V3, SCHEMA_V4):
                con.executescript(script)
            con.execute("PRAGMA user_version = 4")
            con.execute("INSERT INTO label_suggestion(kind, label, amount) VALUES('expense', 'Café', 2000)")
            con.commit()
        return path

    def test_migration_v4_vers_v5_conserve_les_donnees_et_sauvegarde(self):
        path = self.make_v4_database()
        with closing(SqliteDatabase(path).connect()) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))
            self.assertEqual(con.execute("SELECT count(*) FROM known_device").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT label FROM label_suggestion").fetchone()[0], "Café")
        with closing(sqlite3.connect(path + ".bak-v4")) as con:
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], 4)
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("known_device", tables)

    def test_la_table_sync_device_du_schema_web_n_est_pas_utilisee(self):
        folder = tempfile.mkdtemp()
        with closing(SqliteDatabase(os.path.join(folder, DATABASE_FILE)).connect()) as con:
            self.assertEqual(con.execute("SELECT count(*) FROM sync_device").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
