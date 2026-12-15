"""Fichier .env : lecture, priorité de l'environnement réel, tolérance."""
import os
import tempfile
import unittest

from suivi.adapters.driven.dotenv import load_dotenv, parse_dotenv
from suivi.adapters.driven.env_endpoint import EnvAssistantEndpoint


class ParseTest(unittest.TestCase):
    def test_forme_simple_commentaires_et_vides(self):
        text = "# commentaire\n\nMYBUDGET_ASSISTANT_URL=https://a.example.com\n  AUTRE = valeur  \n"
        self.assertEqual(parse_dotenv(text), {"MYBUDGET_ASSISTANT_URL": "https://a.example.com", "AUTRE": "valeur"})

    def test_guillemets_export_et_commentaire_de_fin(self):
        text = ('A="avec # dièse"\nB=\'simple\'\nexport C=sans guillemets # commentaire\nD=\nE=http://localhost:8000\n')
        self.assertEqual(parse_dotenv(text), {"A": "avec # dièse", "B": "simple", "C": "sans guillemets", "D": "",
                                              "E": "http://localhost:8000"})

    def test_lignes_mal_formees_ignorees(self):
        self.assertEqual(parse_dotenv("pas d'égal\n=vide\n1ABC=x\nA-B=x\nOK=1\n"), {"OK": "1"})

    def test_bom_et_fins_de_ligne_windows(self):
        self.assertEqual(parse_dotenv("\ufeffA=1\r\nB=2\r\n"), {"A": "1", "B": "2"})


class LoadTest(unittest.TestCase):
    def write(self, text):
        path = os.path.join(tempfile.mkdtemp(), ".env")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_charge_sans_ecraser_l_environnement_reel(self):
        environ = {"B": "reel"}
        self.assertEqual(load_dotenv(self.write("A=1\nB=fichier\n"), environ), ["A"])
        self.assertEqual(environ, {"A": "1", "B": "reel"})

    def test_fichier_absent_ou_illisible(self):
        self.assertEqual(load_dotenv(os.path.join(tempfile.mkdtemp(), ".env"), {}), [])
        path = os.path.join(tempfile.mkdtemp(), ".env")
        with open(path, "wb") as handle:
            handle.write(b"\xff\xfe\x00bad")
        self.assertEqual(load_dotenv(path, {}), [])

    def test_alimente_l_adresse_de_l_assistant(self):
        environ = {}
        load_dotenv(self.write("MYBUDGET_ASSISTANT_URL=https://mon-assistant.example.com/\n"), environ)
        self.assertEqual(EnvAssistantEndpoint(environ).url(), "https://mon-assistant.example.com")

    def test_le_fichier_d_exemple_est_valide(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, ".env.example"), encoding="utf-8") as handle:
            values = parse_dotenv(handle.read())
        self.assertEqual(values, {"MYBUDGET_ASSISTANT_URL": "https://mon-assistant.example.com"})


if __name__ == "__main__":
    unittest.main()
