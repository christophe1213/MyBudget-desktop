"""Le digest envoyé à l'assistant : contenu, conventions de calcul, et conformité au contrat de l'API."""
import datetime as dt
import json
import unittest

from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind
from suivi.domain.services.assistant_digest import MAX_RECENT, build_digest, classify
from suivi.domain.services.transaction_ops import FEE_PREFIX, TRANSFER_IN_PREFIX, TRANSFER_OUT_PREFIX
from tests.assistant_api_contract import ChatRequest

D = dt.date
TODAY = D(2026, 12, 3)


def caisse() -> Ledger:
    ledger = Ledger(initial_balance=10000, categories=["Transport", "Nourriture", "Loisirs"],
                    budgets={"Transport": 2000, "Nourriture": 5000})
    add = ledger.add_transaction
    add(D(2026, 10, 3), "Transport", Kind.EXPENSE, "taxi octobre", 5000)
    add(D(2026, 11, 8), "Transport", Kind.EXPENSE, "taxi novembre", 7000)
    add(D(2026, 11, 8), "Nourriture", Kind.EXPENSE, "riz", 3000)
    add(D(2025, 11, 20), "Transport", Kind.EXPENSE, "trop ancien", 999)           # hors des 12 mois
    add(D(2026, 12, 1), "Transport", Kind.EXPENSE, "taxi-be", 8000)
    add(D(2026, 12, 1), "Nourriture", Kind.DEPOSIT, "paie", 90000)
    add(D(2026, 12, 2), "Nourriture", Kind.EXPENSE, TRANSFER_OUT_PREFIX + "Banque", 20000)
    add(D(2026, 12, 2), "Transport", Kind.EXPENSE, FEE_PREFIX + "Banque", 500)
    add(D(2026, 12, 2), "Nourriture", Kind.EXPENSE, "marché", 4000)
    return ledger


def banque() -> Ledger:
    ledger = Ledger(initial_balance=0, categories=["Épargne"], budgets={})
    ledger.add_transaction(D(2026, 12, 2), "Épargne", Kind.DEPOSIT, TRANSFER_IN_PREFIX + "Caisse", 20000)
    return ledger


class DigestTest(unittest.TestCase):
    def digest(self, **options):
        return build_digest([("Caisse", caisse()), ("Banque", banque())], TODAY, **options)

    # ---- conformité à l'API --------------------------------------------------------------------------------
    def test_le_digest_est_accepte_par_l_api(self):
        for options in ({}, {"send_labels": True}, {"scope": "Caisse"}, {"scope": "banque", "send_labels": True}):
            request = ChatRequest.model_validate({"question": "Où économiser ?", "contexte": self.digest(**options)})
            self.assertEqual(request.contexte.date_du_jour, TODAY)

    def test_le_digest_est_serialisable_en_json(self):
        self.assertIsInstance(json.dumps(self.digest(send_labels=True), ensure_ascii=False), str)

    def test_textes_trop_longs_raccourcis_pour_respecter_l_api(self):
        ledger = Ledger(initial_balance=0, categories=["C" * 200], budgets={"C" * 200: 100})
        ledger.add_transaction(D(2026, 12, 1), "C" * 200, Kind.EXPENSE, "L" * 500, 10)
        digest = build_digest([("W" * 200, ledger)], TODAY, send_labels=True)
        ChatRequest.model_validate({"question": "?", "contexte": digest})                 # n'échoue pas
        self.assertEqual(len(digest["portefeuilles"][0]["nom"]), 80)
        self.assertEqual(len(digest["transactions_recentes"][0]["libelle"]), 120)

    def test_les_plafonds_de_l_api_sont_respectes(self):
        names = [f"cat{i}" for i in range(100)]
        ledger = Ledger(initial_balance=0, categories=names, budgets={name: 10 for name in names})
        for i in range(400):
            ledger.add_transaction(D(2026, 12, 1), f"cat{i % 100}", Kind.EXPENSE, f"x{i}", 5)
        wallets = [(f"W{i}", ledger) for i in range(30)]
        digest = build_digest(wallets, TODAY)
        self.assertEqual((len(digest["portefeuilles"]), len(digest["budgets"])), (20, 60))
        self.assertLessEqual(len(digest["depenses_par_categorie"]), 200)
        self.assertEqual(len(digest["transactions_recentes"]), MAX_RECENT)
        ChatRequest.model_validate({"question": "?", "contexte": digest})

    # ---- contenu -------------------------------------------------------------------------------------------
    def test_entete(self):
        digest = self.digest()
        self.assertEqual((digest["date_du_jour"], digest["devise"], digest["periode_analysee"]),
                         ("2026-12-03", "Ar", "décembre 2026"))
        self.assertEqual(digest["portefeuille_selectionne"], "Tous")

    def test_soldes(self):
        soldes = {p["nom"]: p["solde"] for p in self.digest()["portefeuilles"]}
        # Caisse : 10 000 + 90 000 − (5 000 + 7 000 + 3 000 + 999 + 8 000 + 20 000 + 500 + 4 000)
        self.assertEqual(soldes, {"Caisse": 10000 + 90000 - 48499, "Banque": 20000})

    def test_budgets_du_mois(self):
        budgets = {(b["portefeuille"], b["categorie"]): b for b in self.digest()["budgets"]}
        transport = budgets[("Caisse", "Transport")]
        self.assertEqual(transport["montant_defini"], 2000 * 31)                          # décembre : 31 jours
        self.assertEqual(transport["montant_consomme"], 8000)                             # les frais de transfert à part
        nourriture = budgets[("Caisse", "Nourriture")]
        self.assertEqual(nourriture["montant_consomme"], 4000)                            # le transfert n'est pas consommé
        self.assertEqual(len(budgets), 2)                                                 # Loisirs n'a pas de budget
        self.assertEqual(self.digest()["budgets"][0]["categorie"], "Transport")           # le plus serré d'abord

    def test_depenses_des_douze_derniers_mois_sans_transferts_ni_frais(self):
        spent = {(e["mois"], e["categorie"]): e["montant"] for e in self.digest()["depenses_par_categorie"]}
        self.assertEqual(spent, {("2026-10", "Transport"): 5000, ("2026-11", "Transport"): 7000,
                                 ("2026-11", "Nourriture"): 3000, ("2026-12", "Transport"): 8000,
                                 ("2026-12", "Nourriture"): 4000})
        months = [e["mois"] for e in self.digest()["depenses_par_categorie"]]
        self.assertEqual(months, sorted(months))

    def test_fenetre_de_douze_mois(self):
        ledger = Ledger(initial_balance=0, categories=["X"], budgets={})
        for day in (D(2025, 11, 30), D(2025, 12, 31), D(2026, 1, 1), D(2026, 7, 14)):
            ledger.add_transaction(day, "X", Kind.EXPENSE, "a", 10)
        months = [e["mois"] for e in build_digest([("W", ledger)], D(2026, 12, 3))["depenses_par_categorie"]]
        self.assertEqual(months, ["2026-01", "2026-07"])                      # décembre 2025 est déjà hors de la fenêtre
        months = [e["mois"] for e in build_digest([("W", ledger)], D(2026, 11, 3))["depenses_par_categorie"]]
        self.assertEqual(months, ["2025-12", "2026-01", "2026-07"])

    def test_frais_de_transfert_du_mois(self):
        self.assertEqual(self.digest()["frais_transfert_total"], 500)

    def test_types_de_transactions(self):
        kinds = {t["libelle"] if "libelle" in t else t["montant"]: t["type"] for t in self.digest(send_labels=True)["transactions_recentes"]}
        self.assertEqual(kinds["paie"], "versement")
        self.assertEqual(kinds["taxi-be"], "depense")
        self.assertEqual(kinds[TRANSFER_OUT_PREFIX + "Banque"], "transfert")
        self.assertEqual(kinds[TRANSFER_IN_PREFIX + "Caisse"], "transfert")
        self.assertEqual(kinds[FEE_PREFIX + "Banque"], "frais_transfert")

    def test_classification(self):
        ledger = Ledger(initial_balance=0, categories=["X"], budgets={})
        ledger.add_transaction(D(2026, 12, 1), "X", Kind.EXPENSE, "achat", 1)
        self.assertEqual(classify(ledger.transactions[0]), "depense")

    def test_transactions_recentes_les_plus_recentes_d_abord(self):
        days = [t["date"] for t in self.digest()["transactions_recentes"]]
        self.assertEqual(days, sorted(days, reverse=True))
        self.assertEqual(len(days), 10)

    def test_les_libelles_ne_sont_envoyes_que_sur_demande(self):
        self.assertTrue(all("libelle" not in t for t in self.digest()["transactions_recentes"]))
        self.assertTrue(any("libelle" in t for t in self.digest(send_labels=True)["transactions_recentes"]))

    def test_un_seul_portefeuille(self):
        digest = self.digest(scope="caisse")
        self.assertEqual(digest["portefeuille_selectionne"], "Caisse")
        self.assertEqual([p["nom"] for p in digest["portefeuilles"]], ["Caisse"])
        self.assertTrue(all(t["portefeuille"] == "Caisse" for t in digest["transactions_recentes"]))
        self.assertEqual(digest["frais_transfert_total"], 500)

    def test_aucun_portefeuille(self):
        digest = build_digest([], TODAY)
        self.assertEqual((digest["portefeuilles"], digest["budgets"], digest["transactions_recentes"]), ([], [], []))
        ChatRequest.model_validate({"question": "?", "contexte": digest})

    def test_fevrier_bissextile_et_janvier(self):
        ledger = Ledger(initial_balance=0, categories=["X"], budgets={"X": 100})
        self.assertEqual(build_digest([("W", ledger)], D(2028, 2, 10))["budgets"][0]["montant_defini"], 100 * 29)
        ledger.add_transaction(D(2025, 12, 5), "X", Kind.EXPENSE, "a", 40)
        january = build_digest([("W", ledger)], D(2026, 1, 15))
        self.assertEqual([(e["mois"], e["montant"]) for e in january["depenses_par_categorie"]], [("2025-12", 40)])
        self.assertEqual(january["periode_analysee"], "janvier 2026")


if __name__ == "__main__":
    unittest.main()
