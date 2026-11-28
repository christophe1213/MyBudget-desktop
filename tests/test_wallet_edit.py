"""Créer un portefeuille avec son solde actuel, modifier un portefeuille (nom + solde initial)."""
import tempfile
import unittest

from suivi.adapters.driven.wiring import sqlite_ports
from suivi.adapters.driving.gui.contract.dto import FieldSpec
from suivi.adapters.driving.gui.parsing import field_problem
from suivi.bootstrap import build_application
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger

from .fakes import make_ports, make_ui


class WalletEditTest(unittest.TestCase):
    def setUp(self):
        self.ports, self.ui = make_ports(), make_ui()
        self.app = build_application(self.ui, self.ports, "/export")
        self.app.start()
        self.listener = self.ui.wallets.set_listener.call_args[0][0]

    def stored(self, name):
        return self.ports.ledgers.stored[self.ports.registry.catalog.find(name).location]

    def create(self, name, balance):
        self.ui.dialogs.ask_values.return_value = [name, balance]
        self.listener.on_new()

    def test_la_boite_de_creation_demande_le_nom_et_le_solde_actuel(self):
        self.create("Banque", "12 500")
        fields = self.ui.dialogs.ask_values.call_args[0][2]
        self.assertEqual([(f.label, f.kind) for f in fields],
                         [("Nom du portefeuille (ex. Banque, Caisse)", "text"), ("Solde actuel (Ar)", "amount")])
        self.assertEqual(self.stored("Banque").initial_balance, 12500)
        self.assertEqual(self.app.wallets.summaries()[1].initial_balance, 12500)

    def test_creation_annulee_ou_solde_invalide_ne_cree_rien(self):
        self.ui.dialogs.ask_values.return_value = None
        self.listener.on_new()
        self.create("Banque", "douze")
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self.app.wallets.names(), ["Principal"])
        with self.assertRaises(DomainError):
            self.app.wallets.create("Banque", -5)

    def test_le_message_de_creation_n_affiche_pas_l_identifiant(self):
        folder = tempfile.mkdtemp()
        ports, ui = sqlite_ports(folder), make_ui()
        app = build_application(ui, ports, folder)
        app.start()
        listener = ui.wallets.set_listener.call_args[0][0]
        ui.dialogs.ask_values.return_value = ["Banque", "0"]
        listener.on_new()
        ref = ports.registry.load().find("Banque")
        title, message = ui.dialogs.info.call_args[0]
        self.assertEqual(title, "Portefeuille créé")
        self.assertNotIn(ref.location, message)
        self.assertIn("« Banque »", message)

    def test_modifier_le_nom_et_le_solde_du_portefeuille_ouvert_et_d_un_autre(self):
        self.create("Banque", "100")                                    # « Banque » est ouvert
        self.ui.wallets.get_selected_id.return_value = "1"
        self.ui.dialogs.ask_values.return_value = ["Épargne", "900"]
        self.listener.on_edit()
        fields = self.ui.dialogs.ask_values.call_args[0][2]
        self.assertEqual((fields[0], fields[1]), (FieldSpec("Nom", "Banque"),
                                                  FieldSpec("Solde initial (Ar)", "100", "amount")))
        self.assertEqual(self.app.wallets.names(), ["Principal", "Épargne"])
        self.assertEqual(self.stored("Épargne").initial_balance, 900)
        self.ports.ledgers.save("principal", Ledger())                   # (le stockage de « Principal » existe)
        self.ui.wallets.get_selected_id.return_value = "0"               # « Principal » n'est pas ouvert
        self.ui.dialogs.ask_values.return_value = ["Principal", "40"]    # seul le solde change
        self.listener.on_edit()
        self.assertEqual(self.stored("Principal").initial_balance, 40)
        self.assertEqual(self.app.wallets.names(), ["Principal", "Épargne"])

    def test_modification_refusee_ne_change_rien(self):
        self.create("Banque", "100")
        self.ui.wallets.get_selected_id.return_value = "1"
        self.ui.dialogs.ask_values.return_value = ["principal", "999"]   # nom déjà pris (casse ignorée)
        self.listener.on_edit()
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self.app.wallets.names(), ["Principal", "Banque"])
        self.assertEqual(self.stored("Banque").initial_balance, 100)     # le solde n'a pas été modifié non plus
        self.ui.dialogs.ask_values.return_value = None                   # annulé
        self.listener.on_edit()
        self.assertEqual(self.stored("Banque").initial_balance, 100)


class FieldProblemTest(unittest.TestCase):
    def test_champs_de_saisie(self):
        self.assertIsNone(field_problem("text", "Banque"))
        self.assertIsNotNone(field_problem("text", "   "))
        for ok in ("0", "", "12 500", "3 200 Ar"):
            self.assertIsNone(field_problem("amount", ok), ok)
        for bad in ("-5", "abc", "1,5"):
            self.assertIsNotNone(field_problem("amount", bad), bad)


if __name__ == "__main__":
    unittest.main()
