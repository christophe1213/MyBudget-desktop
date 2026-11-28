"""Import d'un Excel en nouveau portefeuille (avec validation) et export d'un portefeuille vers Excel."""
import datetime as dt
import os
import tempfile
import unittest

from openpyxl import Workbook

from suivi.adapters.driven.excel.ledger_files import ExcelLedgerFiles
from suivi.adapters.driven.wiring import sqlite_ports
from suivi.adapters.driving.gui.contract.dto import Tab
from suivi.application.dto import LedgerFileContent
from suivi.application.errors import StorageError
from suivi.bootstrap import build_application
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind

from .fakes import make_ports, make_ui

D = dt.date


def workbook(path, rows, categories=None, settings=None, header=("date", "categorie", "type", "libelle", "montant")):
    wb = Workbook()
    ws = wb.active
    ws.title = "Transactions"
    ws.append(list(header))
    for row in rows:
        ws.append(list(row))
    if categories is not None:
        ws = wb.create_sheet("Catégories")
        ws.append(["categorie", "budget_jour"])
        for row in categories:
            ws.append(list(row))
    if settings is not None:
        ws = wb.create_sheet("Paramètres")
        ws.append(["parametre", "valeur"])
        for row in settings:
            ws.append(list(row))
    wb.save(path)
    return path


class InspectTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.files = ExcelLedgerFiles()

    def path(self, name):
        return os.path.join(self.folder, name)

    def test_fichier_valide_sans_probleme(self):
        path = workbook(self.path("ok.xlsx"), [(D(2026, 9, 1), "riz", "dépense", "marché", 3200),
                                               ("02/09/2026", "riz", "dépôt", "paie", "30 000")],
                        categories=[("riz", 1500), ("sel", None)], settings=[("solde_initial", 500)])
        content = self.files.inspect(path)
        self.assertEqual((content.issues, content.ignored_rows), ((), 0))
        ledger = content.ledger
        self.assertEqual([t.amount for t in ledger.transactions], [3200, 30000])
        self.assertEqual((ledger.initial_balance, ledger.budgets, ledger.categories), (500, {"riz": 1500}, ["riz", "sel"]))
        self.assertEqual(content.declared_categories, ("riz", "sel"))

    def test_toutes_les_lignes_invalides_sont_signalees_avec_leur_numero(self):
        path = workbook(self.path("bad.xlsx"), [
            (D(2026, 9, 1), "riz", "dépense", "ok", 100),            # ligne 2 : valide
            ("n'importe quoi", "riz", "dépense", "x", 100),          # ligne 3 : date
            (D(2026, 9, 2), "riz", "virement", "x", 100),            # ligne 4 : type
            (D(2026, 9, 3), "riz", "dépense", "x", 100.5),           # ligne 5 : montant décimal (jamais arrondi)
            (D(2026, 9, 4), "", "dépense", "x", 100),                # ligne 6 : catégorie manquante
            (D(2026, 9, 5), "riz", "dépense", "x", None),            # ligne 7 : montant manquant
            (D(2026, 9, 6), "riz", "dépense", "x", -5),              # ligne 8 : montant négatif
            (None, None, None, None, None),                          # ligne vide : ignorée sans bruit
            (D(2026, 9, 7), "Riz", "dépôt", "casse", 200),           # valide, « Riz » = « riz »
        ], categories=[("riz", "abc"), ("RIZ", 10), ("sel", -3)], settings=[("solde_initial", -50)])
        content = self.files.inspect(path)
        self.assertEqual(content.ignored_rows, 6)
        lines = {(i.where, i.line) for i in content.issues}
        self.assertEqual(lines, {("Transactions", n) for n in range(3, 9)} | {("Catégories", 2), ("Catégories", 3),
                                                                           ("Catégories", 4), ("Paramètres", 2)})
        self.assertEqual([t.amount for t in content.ledger.transactions], [100, 200])
        self.assertEqual(content.ledger.categories, ["riz", "sel"])               # « Riz » regroupé avec « riz »
        self.assertEqual(content.ledger.transactions[1].category, "riz")
        self.assertEqual(content.ledger.initial_balance, 0)                       # négatif refusé, signalé

    def test_categories_deduites_des_transactions(self):
        path = workbook(self.path("d.xlsx"), [(D(2026, 9, 1), "riz", "dépense", "x", 1),
                                              (D(2026, 9, 1), "huile", "dépense", "x", 1)], categories=[("riz", 0)])
        content = self.files.inspect(path)
        self.assertEqual(content.declared_categories, ("riz",))
        self.assertEqual(content.ledger.categories, ["huile", "riz"])

    def test_structure_invalide_leve_storage_error(self):
        with self.assertRaises(StorageError) as caught:
            self.files.inspect(workbook(self.path("c.xlsx"), [], header=("date", "montant")))
        self.assertIn("colonnes manquantes", str(caught.exception))
        with open(self.path("faux.xlsx"), "w") as f:
            f.write("pas un classeur")
        with self.assertRaises(StorageError):
            self.files.inspect(self.path("faux.xlsx"))
        with self.assertRaises(StorageError):
            self.files.inspect(self.path("absent.xlsx"))

    def test_aller_retour_export_puis_lecture(self):
        original = Ledger(initial_balance=16600, categories=["bazar", "gouter", "inutilisée"])
        original.add_transaction(D(2026, 9, 2), "bazar", Kind.DEPOSIT, "", 52700)
        original.add_transaction(D(2026, 9, 1), "bazar", Kind.EXPENSE, "œuf et pâtes", 900)
        original.set_daily_budget("bazar", 3700)
        self.files.write(self.path("export"), original)                    # l'extension .xlsx est ajoutée
        content = self.files.inspect(self.path("export.xlsx"))
        self.assertEqual((content.issues, content.ignored_rows), ((), 0))
        back = content.ledger
        self.assertEqual(sorted(back.transactions, key=lambda t: t.date), sorted(original.transactions, key=lambda t: t.date))
        self.assertEqual((back.initial_balance, back.budgets, back.categories),
                         (16600, {"bazar": 3700}, ["bazar", "gouter", "inutilisée"]))


class WalletImportExportFlowTest(unittest.TestCase):
    """Parcours complet avec adaptateurs en mémoire : contrôleur -> cas d'usage -> ports."""

    def setUp(self):
        self.ports, self.ui = make_ports(), make_ui()
        self.app = build_application(self.ui, self.ports, "/export")
        self.app.start()
        self.listener = self.ui.wallets.set_listener.call_args[0][0]
        ledger = Ledger(initial_balance=100, categories=["riz", "sel"])
        ledger.add_transaction(D(2026, 9, 1), "riz", Kind.DEPOSIT, "paie", 5000)
        ledger.add_transaction(D(2026, 9, 2), "riz", Kind.EXPENSE, "marché", 1200)
        ledger.add_transaction(D(2026, 9, 2), "sel", Kind.EXPENSE, "sac", 300)
        self.ports.files.contents["/f/caisse.mem"] = LedgerFileContent(ledger, ("riz",), (), 0)
        self.ui.dialogs.ask_open_file.return_value = "/f/caisse.mem"
        self.ui.dialogs.ask_text.return_value = "Caisse"

    def test_validation_puis_creation_du_portefeuille(self):
        self.ui.dialogs.confirm_sections.return_value = True
        self.listener.on_import_file()
        args = self.ui.dialogs.confirm_sections.call_args[0]
        notes, sections = args[2], args[3]
        self.assertTrue(any("3 transaction(s)" in n and "solde final" in n for n in notes))
        self.assertEqual([s.title.split(" (")[0] for s in sections], ["Transactions", "Catégories"])
        self.assertEqual(len(sections[0].rows), 3)
        self.assertEqual(sections[1].rows[0].values[4], "feuille « Catégories »")
        self.assertEqual(self.app.wallets.names(), ["Principal", "Caisse"])
        self.assertEqual(self.app.wallets.active_name(), "Caisse")
        location = self.ports.registry.catalog.find("Caisse").location
        self.assertEqual(len(self.ports.ledgers.stored[location].transactions), 3)
        self.ui.navigator.show_tab.assert_called_with(Tab.TRANSACTIONS)

    def test_rien_n_est_cree_si_l_utilisateur_refuse_la_validation(self):
        self.ui.dialogs.confirm_sections.return_value = False
        self.listener.on_import_file()
        self.assertEqual(self.app.wallets.names(), ["Principal"])
        self.ui.dialogs.ask_text.assert_not_called()

    def test_lignes_ignorees_et_problemes_affiches(self):
        from suivi.application.dto import FileIssue
        content = self.ports.files.contents["/f/caisse.mem"]
        self.ports.files.contents["/f/caisse.mem"] = LedgerFileContent(
            content.ledger, content.declared_categories, (FileIssue("Transactions", 4, "date illisible"),), 1)
        self.ui.dialogs.confirm_sections.return_value = False
        self.listener.on_import_file()
        args = self.ui.dialogs.confirm_sections.call_args[0]
        self.assertTrue(any(n.startswith("Attention") and "1 ligne(s)" in n for n in args[2]))
        self.assertEqual(args[3][-1].title.split(" (")[0], "Problèmes")
        self.assertEqual(args[3][-1].rows[0].values, ("Transactions", 4, "date illisible"))

    def test_nom_deja_pris_et_fichier_vide(self):
        self.ui.dialogs.confirm_sections.return_value = True
        self.ui.dialogs.ask_text.return_value = "principal"                # casse ignorée
        self.listener.on_import_file()
        self.ui.dialogs.warning.assert_called()
        self.assertEqual(self.app.wallets.names(), ["Principal"])
        self.ports.files.contents["/f/vide.mem"] = LedgerFileContent(Ledger(), (), (), 0)
        self.ui.dialogs.ask_open_file.return_value = "/f/vide.mem"
        self.ui.dialogs.confirm_sections.reset_mock()
        self.listener.on_import_file()
        self.ui.dialogs.confirm_sections.assert_not_called()
        with self.assertRaises(DomainError):
            self.app.wallets.preview_wallet_import("/f/vide.mem")

    def test_fichier_illisible_donne_un_message(self):
        self.ui.dialogs.ask_open_file.return_value = "/f/absent.mem"
        self.listener.on_import_file()
        self.ui.dialogs.error.assert_called()

    def test_export_du_portefeuille_ouvert_et_d_un_autre(self):
        self.ui.dialogs.confirm_sections.return_value = True
        self.listener.on_import_file()                                    # « Caisse » devient le portefeuille ouvert
        self.ui.wallets.get_selected_id.return_value = "1"                # « Caisse »
        self.ui.dialogs.ask_save_file.return_value = "/out/caisse.mem"
        self.listener.on_export()
        self.assertEqual(self.ui.dialogs.ask_save_file.call_args[0], ("Exporter vers Excel", "/export", "caisse.mem"))
        self.assertEqual(len(self.ports.files.written["/out/caisse.mem"].transactions), 3)
        self.ui.wallets.get_selected_id.return_value = "0"                # « Principal », pas ouvert : relu du stockage
        self.ports.ledgers.save("principal", Ledger(categories=["x"]))
        self.ui.dialogs.ask_save_file.return_value = "/out/principal.mem"
        self.listener.on_export()
        self.assertEqual(self.ports.files.written["/out/principal.mem"].categories, ["x"])
        self.ui.dialogs.ask_save_file.return_value = None                 # annulé : rien n'est écrit
        self.listener.on_export()
        self.assertEqual(len(self.ports.files.written), 2)


class SqliteImportExportTest(unittest.TestCase):
    """Le même parcours avec le VRAI stockage SQLite et le VRAI Excel."""

    def test_importer_un_excel_puis_le_reexporter(self):
        folder = tempfile.mkdtemp()
        source = workbook(os.path.join(folder, "caisse.xlsx"),
                          [(D(2026, 9, 1), "riz", "dépôt", "paie", 5000), (D(2026, 9, 2), "riz", "dépense", "marché", 1200),
                           ("oups", "riz", "dépense", "x", 5)],
                          categories=[("riz", 800)], settings=[("solde_initial", 100)])
        ports, ui = sqlite_ports(folder), make_ui()
        app = build_application(ui, ports, folder)
        app.start()
        preview = app.wallets.preview_wallet_import(source)
        self.assertEqual((len(preview.transactions), preview.ignored_rows, preview.suggested_name), (2, 1, "caisse"))
        self.assertEqual((preview.deposits, preview.expenses, preview.balance), (5000, 1200, 3900))
        ref = app.wallets.import_wallet(source, "Caisse")
        self.assertEqual(app.wallets.names(), ["Principal", "Caisse"])
        stored = ports.ledgers.load(ref.location)
        self.assertEqual((stored.initial_balance, stored.budgets, len(stored.transactions)), (100, {"riz": 800}, 2))
        self.assertEqual(app.wallets.summaries()[1].display, "Base de données")
        out = os.path.join(folder, "copie.xlsx")
        app.wallets.export_wallet("Caisse", out)
        again = ExcelLedgerFiles().inspect(out)
        self.assertEqual((again.issues, again.ledger.transactions), ((), stored.transactions))
        app.wallets.remove("Caisse")                                       # supprime aussi les données
        self.assertFalse(ports.ledgers.exists(ref.location))


if __name__ == "__main__":
    unittest.main()
