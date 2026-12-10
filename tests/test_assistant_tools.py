"""Les outils de lecture de l'assistant : résultats, erreurs lisibles, confidentialité, taille, conformité à l'API."""
import datetime as dt
import json
import unittest

from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind
from suivi.domain.services.assistant_tools import (MAX_RESULT_CHARS, TOOL_DECLARATIONS, describe_call, fold, run_tool)
from suivi.domain.services.transaction_ops import FEE_PREFIX, TRANSFER_IN_PREFIX, TRANSFER_OUT_PREFIX
from tests.assistant_api_contract import Outil, ResultatOutil

D = dt.date


def caisse() -> Ledger:
    ledger = Ledger(initial_balance=0, categories=["Transport", "Nourriture", "Épargne"],
                    budgets={"Transport": 2000, "Nourriture": 5000})
    add = ledger.add_transaction
    add(D(2026, 5, 3), "Transport", Kind.EXPENSE, "taxi-be", 5000)
    add(D(2026, 5, 8), "Nourriture", Kind.EXPENSE, "riz et huile", 3000)
    add(D(2026, 5, 20), "Transport", Kind.EXPENSE, "moto", 7000)
    add(D(2026, 5, 1), "Nourriture", Kind.DEPOSIT, "paie", 90000)
    add(D(2026, 5, 15), "Nourriture", Kind.EXPENSE, TRANSFER_OUT_PREFIX + "Banque", 20000)
    add(D(2026, 5, 15), "Transport", Kind.EXPENSE, FEE_PREFIX + "Banque", 500)
    add(D(2026, 3, 9), "Transport", Kind.EXPENSE, "taxi mars", 4000)
    return ledger


def banque() -> Ledger:
    ledger = Ledger(initial_balance=0, categories=["Épargne"], budgets={})
    ledger.add_transaction(D(2026, 5, 15), "Épargne", Kind.DEPOSIT, TRANSFER_IN_PREFIX + "Caisse", 20000)
    ledger.add_transaction(D(2026, 5, 30), "Épargne", Kind.EXPENSE, "retrait", 1500)
    return ledger


WALLETS = [("Caisse", caisse()), ("Banque", banque())]


def run(name, arguments=None, scope=None, labels=False, wallets=WALLETS):
    return run_tool(name, arguments or {}, wallets, scope, labels)


class DeclarationsTest(unittest.TestCase):
    def test_les_declarations_sont_acceptees_par_l_api(self):
        noms = [Outil.model_validate(d).nom for d in TOOL_DECLARATIONS]
        self.assertEqual(noms, ["periode_disponible", "resume_mensuel", "transactions"])

    def test_chaque_outil_declare_a_un_executeur(self):
        for declaration in TOOL_DECLARATIONS:
            self.assertNotIn("Outil inconnu", json.dumps(run(declaration["nom"], {"mois": "2026-05", "debut": "2026-05-01", "fin": "2026-05-31"})))

    def test_les_resultats_sont_acceptes_par_l_api(self):
        for name, arguments in (("periode_disponible", {}), ("resume_mensuel", {"mois": "2026-05"}),
                                ("transactions", {"debut": "2026-01-01", "fin": "2026-12-31"}),
                                ("resume_mensuel", {"mois": "1999-01"})):
            ResultatOutil.model_validate({"nom": name, "contenu": run(name, arguments, labels=True)})


class PeriodeTest(unittest.TestCase):
    def test_periode(self):
        self.assertEqual(run("periode_disponible"), {
            "premiere_date": "2026-03-09", "derniere_date": "2026-05-30", "nombre_transactions": 9,
            "portefeuilles": ["Caisse", "Banque"]})

    def test_un_seul_portefeuille(self):
        result = run("periode_disponible", scope="banque")
        self.assertEqual((result["nombre_transactions"], result["portefeuilles"]), (2, ["Banque"]))

    def test_aucune_donnee(self):
        self.assertIn("Aucune transaction", run("periode_disponible", wallets=[])["erreur"])


class ResumeMensuelTest(unittest.TestCase):
    def test_resume_de_mai(self):
        result = run("resume_mensuel", {"mois": "2026-05"})
        self.assertEqual((result["total_depenses"], result["total_versements"], result["frais_transfert"]),
                         (5000 + 3000 + 7000 + 1500, 90000, 500))             # transferts et frais exclus des dépenses
        self.assertEqual(result["nombre_transactions"], 8)
        par = {c["categorie"]: c for c in result["par_categorie"]}
        self.assertEqual(par["Transport"], {"categorie": "Transport", "depenses": 12000, "budget": 2000 * 31})
        self.assertEqual(par["Nourriture"]["depenses"], 3000)
        self.assertEqual(par["Épargne"], {"categorie": "Épargne", "depenses": 1500})             # pas de budget défini
        self.assertEqual([c["depenses"] for c in result["par_categorie"]], [12000, 3000, 1500])  # les plus grosses d'abord

    def test_plus_grosses_depenses(self):
        biggest = run("resume_mensuel", {"mois": "2026-05"})["plus_grosses_depenses"]
        self.assertEqual([d["montant"] for d in biggest], [7000, 5000, 3000])
        self.assertNotIn("portefeuille", biggest[0])

    def test_le_budget_depend_du_nombre_de_jours_du_mois(self):
        self.assertEqual(run("resume_mensuel", {"mois": "2026-03"})["par_categorie"][0]["budget"], 2000 * 31)
        ledger = Ledger(initial_balance=0, categories=["X"], budgets={"X": 100})
        ledger.add_transaction(D(2026, 4, 2), "X", Kind.EXPENSE, "a", 1)
        self.assertEqual(run("resume_mensuel", {"mois": "2026-04"}, wallets=[("W", ledger)])["par_categorie"][0]["budget"], 3000)

    def test_portefeuille_choisi(self):
        result = run("resume_mensuel", {"mois": "2026-05"}, scope="Banque")
        self.assertEqual((result["total_depenses"], result["total_versements"], result["frais_transfert"]), (1500, 0, 0))

    def test_erreurs_lisibles(self):
        for bad in ("", "mai 2026", "2026-13", "2026-5", None):
            self.assertIn("AAAA-MM", run("resume_mensuel", {"mois": bad})["erreur"], bad)
        absent = run("resume_mensuel", {"mois": "2024-01"})["erreur"]
        self.assertIn("Aucune transaction en 2024-01", absent)
        self.assertIn("periode_disponible", absent)                              # l'assistant sait comment s'en sortir

    def test_libelles_selon_l_autorisation(self):
        self.assertNotIn("libelle", json.dumps(run("resume_mensuel", {"mois": "2026-05"})))
        self.assertIn("taxi-be", json.dumps(run("resume_mensuel", {"mois": "2026-05"}, labels=True)))


class TransactionsTest(unittest.TestCase):
    def test_periode_et_totaux(self):
        result = run("transactions", {"debut": "2026-05-01", "fin": "2026-05-31"})
        self.assertEqual((result["nombre"], result["total_depenses"], result["total_versements"], result["tronque"]),
                         (8, 16500, 110000 - 20000, False))
        dates = [t["date"] for t in result["lignes"]]
        self.assertEqual(dates, sorted(dates, reverse=True))                      # les plus récentes d'abord
        self.assertNotIn("libelle", result["lignes"][0])
        types = {t["type"] for t in result["lignes"]}
        self.assertEqual(types, {"depense", "versement", "transfert", "frais_transfert"})

    def test_les_bornes_sont_incluses(self):
        result = run("transactions", {"debut": "2026-05-03", "fin": "2026-05-03"})
        self.assertEqual([(t["date"], t["montant"]) for t in result["lignes"]], [("2026-05-03", 5000)])

    def test_categorie_sans_accent_ni_majuscule(self):
        result = run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "categorie": "EPARGNE"})
        self.assertEqual({t["categorie"] for t in result["lignes"]}, {"Épargne"})
        self.assertEqual(result["nombre"], 2)

    def test_limite_et_troncature(self):
        result = run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "limite": 3})
        self.assertEqual((len(result["lignes"]), result["tronque"], result["nombre"]), (3, True, 9))
        self.assertEqual(result["total_depenses"], 5000 + 3000 + 7000 + 4000 + 1500)   # totaux sur TOUT, pas sur les 3 lignes
        self.assertEqual(len(run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "limite": 9999})["lignes"]), 9)
        self.assertEqual(len(run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "limite": 0})["lignes"]), 9)  # 0 : défaut (30)
        self.assertEqual(len(run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "limite": -4})["lignes"]), 1)

    def test_libelles_et_portefeuille(self):
        lines = run("transactions", {"debut": "2026-05-30", "fin": "2026-05-30"}, labels=True)["lignes"]
        self.assertEqual(lines, [{"date": "2026-05-30", "type": "depense", "montant": 1500, "categorie": "Épargne",
                                  "portefeuille": "Banque", "libelle": "retrait"}])

    def test_erreurs_lisibles(self):
        self.assertIn("AAAA-MM-JJ", run("transactions", {"debut": "mai", "fin": "2026-05-31"})["erreur"])
        self.assertIn("AAAA-MM-JJ", run("transactions", {"debut": "2026-05-01"})["erreur"])
        self.assertIn("avant la date de fin", run("transactions", {"debut": "2026-06-01", "fin": "2026-05-01"})["erreur"])
        unknown = run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "categorie": "Voyages"})["erreur"]
        self.assertIn("Catégorie inconnue", unknown)
        self.assertIn("Transport", unknown)                                       # les catégories qui existent
        self.assertIn("entier", run("transactions", {"debut": "2026-01-01", "fin": "2026-12-31", "limite": "beaucoup"})["erreur"])

    def test_resultat_toujours_sous_la_limite_de_l_api(self):
        ledger = Ledger(initial_balance=0, categories=["X" * 70], budgets={})
        for i in range(60):
            ledger.add_transaction(D(2026, 5, 1 + i % 28), "X" * 70, Kind.EXPENSE, "L" * 200, 123456789)
        result = run("transactions", {"debut": "2026-05-01", "fin": "2026-05-31", "limite": 50}, labels=True,
                     wallets=[("W" * 80, ledger)])
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), MAX_RESULT_CHARS)
        self.assertTrue(result["tronque"])
        ResultatOutil.model_validate({"nom": "transactions", "contenu": result})


class RobustesseTest(unittest.TestCase):
    def test_outil_inconnu_ou_arguments_illisibles(self):
        self.assertIn("Outil inconnu", run("supprimer_tout")["erreur"])
        self.assertIn("AAAA-MM", run_tool("resume_mensuel", "pas un objet", WALLETS)["erreur"])
        self.assertIn("Outil inconnu", run_tool("x" * 500, {}, WALLETS)["erreur"])

    def test_un_incident_interne_ne_fait_pas_echouer_la_question(self):
        class Casse:
            transactions = property(lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
            budgets = {}
        self.assertIn("a échoué", run("periode_disponible", wallets=[("W", Casse())])["erreur"])

    def test_les_outils_ne_modifient_rien(self):
        ledger = caisse()
        before = (ledger.transactions, dict(ledger.budgets), list(ledger.categories))
        for name, arguments in (("periode_disponible", {}), ("resume_mensuel", {"mois": "2026-05"}),
                                ("transactions", {"debut": "2026-01-01", "fin": "2026-12-31"})):
            run(name, arguments, wallets=[("Caisse", ledger)])
        self.assertEqual((ledger.transactions, dict(ledger.budgets), list(ledger.categories)), before)


class DescriptionTest(unittest.TestCase):
    def test_descriptions_lisibles(self):
        self.assertEqual(describe_call("periode_disponible", {}), "période des données disponibles")
        self.assertEqual(describe_call("resume_mensuel", {"mois": "2026-05"}), "résumé de 2026-05")
        self.assertEqual(describe_call("transactions", {"debut": "2026-05-01", "fin": "2026-05-31"}),
                         "transactions du 2026-05-01 au 2026-05-31")
        self.assertEqual(describe_call("transactions", {"debut": "a", "fin": "b", "categorie": "Transport"}),
                         "transactions du a au b (Transport)")
        self.assertEqual(describe_call("inconnu", None), "inconnu")
        self.assertLessEqual(len(describe_call("resume_mensuel", {"mois": "x" * 500})), 30)

    def test_fold(self):
        self.assertEqual(fold("  ÉPARGNE   Café "), "epargne cafe")


if __name__ == "__main__":
    unittest.main()
