"""Page « Transactions » (customtkinter) : elle remplace l'onglet « Saisie », les écrans s'enchaînent.
Les bibliothèques graphiques sont simulées (comme dans test_tk_views_smoke) : aucune fenêtre."""
import importlib
import sys
import unittest
from unittest.mock import patch

from suivi.adapters.driving.gui.contract.dto import Tab
from tests.test_tk_views_smoke import INTERFACES, fake_gui_modules, forget_gui_modules


def build(interface: str):
    module_name, class_name = INTERFACES[interface]
    return importlib.import_module(module_name), getattr(importlib.import_module(module_name), class_name)("Test")


class TransactionsPageTest(unittest.TestCase):
    def test_la_page_transactions_remplace_l_onglet_saisie(self):
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            module, ui = build("ctk")
            order = list(module._PAGES)
            self.assertNotIn(Tab.ENTRY, order)                                     # plus d'onglet « Saisie »
            self.assertEqual(order[1], Tab.TRANSACTIONS)                           # « Transactions » juste après le tableau de bord
            self.assertEqual(module._PAGES[Tab.TRANSACTIONS][0], "Transactions")
            self.assertIsNone(ui.transactions)
            self.assertTrue(ui.navigator.has_tab(Tab.TRANSACTIONS))
            self.assertFalse(ui.navigator.has_tab(Tab.ENTRY))
            ui.navigator.show_tab(Tab.TRANSACTIONS)
        forget_gui_modules()

    def test_navigation_entre_les_ecrans(self):
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            _module, ui = build("ctk")
            page = ui.transactions_page
            self.assertEqual(page.current, "list")
            self.assertEqual(set(page._screens), {"list", "choice", "expense", "deposit", "transfer", "review"})
            for name in page._screens:
                page._show(name)
                self.assertEqual(page.current, name)
            page.show_screen("review")
            self.assertEqual(page.current, "review")
            with self.assertRaises(ValueError):
                page.show_screen("inconnu")
        forget_gui_modules()

    def test_interface_classique_inchangee(self):
        """L'interface tkinter classique n'a pas la page « Transactions » et se construit comme avant."""
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            _module, ui = build("tk")
            self.assertIsNone(ui.transactions_page)
            self.assertIsNotNone(ui.transactions)                     # l'interface classique garde « Saisie »
            self.assertTrue(ui.navigator.has_tab(Tab.ENTRY))
            self.assertFalse(ui.navigator.has_tab(Tab.TRANSACTIONS))
        forget_gui_modules()


if __name__ == "__main__":
    unittest.main()
