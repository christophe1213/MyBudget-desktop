"""Règle de couverture : un budget trop juste n'est jamais mis en négatif, le manque est pris sur d'autres budgets
(domaine pur), puis le parcours complet par le contrôleur avec confirmation."""
import datetime as dt
import unittest

from suivi.domain.model.errors import DomainError
from suivi.domain.model.transaction import Kind
from suivi.domain.services import transaction_ops as ops
from suivi.domain.services.transfer_cover import Coverage, Draw, ar, cover

D = dt.date


class CoverTest(unittest.TestCase):
    def test_budget_qui_suffit_n_a_pas_de_complement(self):
        (c,) = cover([("Transport", 5000)], {"Transport": 12000})
        self.assertEqual((c.own, c.complements, c.needs_cover), (5000, (), False))
        self.assertEqual(c.draws, (Draw("Transport", 5000),))

    def test_exemple_caisse_14000_pour_transport(self):
        (c,) = cover([("Transport", 14000)], {"Transport": 12000, "Secours": 30000, "Loyer": 1000})
        self.assertEqual(c.draws, (Draw("Transport", 12000), Draw("Secours", 2000)))
        self.assertTrue(c.needs_cover)
        self.assertEqual(c.message(), "Le budget « Transport » ne contient que 12 000 Ar pour les 14 000 Ar "
                                      "demandés : il manque 2 000 Ar, à prendre sur « Secours » (2 000 Ar).")

    def test_choisit_le_budget_le_plus_riche_parmi_ceux_qui_suffisent(self):
        (c,) = cover([("Transport", 5000)], {"Transport": 1000, "Secours": 6000, "Divers": 9000, "Loyer": 2000})
        self.assertEqual(c.complements, (Draw("Divers", 4000),))

    def test_combine_plusieurs_budgets_si_aucun_ne_suffit_seul(self):
        (c,) = cover([("Transport", 10000)], {"Transport": 0, "A": 6000, "B": 5000, "C": 1000})
        self.assertEqual(c.complements, (Draw("A", 6000), Draw("B", 4000)))

    def test_budget_vide_ou_negatif_donne_tout_aux_complements(self):
        (c,) = cover([("Transport", 3000)], {"Transport": -1500, "Secours": 8000})
        self.assertEqual((c.own, c.draws), (0, (Draw("Secours", 3000),)))
        self.assertIn("est vide", c.message())

    def test_budgets_a_zero_ou_negatifs_ne_sont_pas_proposes(self):
        (c,) = cover([("Transport", 3000)], {"Transport": 0, "A": 0, "B": -500, "C": 4000})
        self.assertEqual(c.complements, (Draw("C", 3000),))

    def test_refus_si_meme_les_autres_budgets_ne_suffisent_pas(self):
        with self.assertRaises(DomainError) as caught:
            cover([("Transport", 20000)], {"Transport": 12000, "A": 3000, "B": 2000})
        text = str(caught.exception)
        self.assertIn("il manque 8 000 Ar", text)
        self.assertIn("5 000 Ar", text)
        self.assertIn("il manque encore 3 000 Ar", text)

    def test_budget_inconnu_compte_pour_zero(self):
        (c,) = cover([("Budget par défaut", 100)], {"Secours": 500})
        self.assertEqual(c.draws, (Draw("Secours", 100),))

    def test_chaque_budget_est_servi_sur_son_propre_solde_avant_les_complements(self):
        # « A » manque 5 000 ; « B » est demandé plus loin et garde ses 10 000 : le complément vient de « C »
        a, b = cover([("A", 15000), ("B", 10000)], {"A": 10000, "B": 10000, "C": 8000})
        self.assertEqual((a.draws, b.draws), ((Draw("A", 10000), Draw("C", 5000)), (Draw("B", 10000),)))

    def test_les_complements_ne_sont_pas_comptes_deux_fois(self):
        # « C » (6 000) ne peut pas payer 5 000 pour « A » ET 5 000 pour « B »
        with self.assertRaises(DomainError):
            cover([("A", 5000), ("B", 5000)], {"A": 0, "B": 0, "C": 6000})
        a, b = cover([("A", 5000), ("B", 5000)], {"A": 0, "B": 0, "C": 6000, "D": 5000})
        self.assertEqual((a.draws, b.draws), ((Draw("C", 5000),), (Draw("D", 5000),)))

    def test_alternatives_et_choix_impose(self):
        remaining = {"Transport": 12000, "Secours": 30000, "Divers": 5000, "Loyer": 1000}
        (auto,) = cover([("Transport", 14000)], remaining)
        self.assertEqual((auto.alternatives, auto.complements, auto.demand), (("Secours", "Divers"), (Draw("Secours", 2000),), 0))
        (chosen,) = cover([("Transport", 14000)], remaining, {0: "Divers"})
        self.assertEqual(chosen.draws, (Draw("Transport", 12000), Draw("Divers", 2000)))

    def test_choix_impose_qui_ne_couvre_pas_est_refuse(self):
        remaining = {"Transport": 12000, "Secours": 30000, "Loyer": 1000}
        for forced in ("Loyer", "Transport", "Inconnu"):
            with self.subTest(forced=forced), self.assertRaises(DomainError):
                cover([("Transport", 14000)], remaining, {0: forced})

    def test_plusieurs_complements_n_ont_pas_d_alternative(self):
        (c,) = cover([("Transport", 10000)], {"Transport": 0, "A": 6000, "B": 5000})
        self.assertEqual((len(c.complements), c.alternatives), (2, ()))

    def test_constat_sans_la_source(self):
        (c,) = cover([("Transport", 14000)], {"Transport": 12000, "Secours": 30000})
        self.assertEqual(c.shortfall_text(), "Le budget « Transport » ne contient que 12 000 Ar pour les 14 000 Ar "
                                             "demandés : il manque 2 000 Ar.")
        self.assertNotIn("Secours", c.shortfall_text())

    def test_montant_non_positif_refuse(self):
        with self.assertRaises(DomainError):
            cover([("A", 0)], {"A": 10})

    def test_formatage(self):
        self.assertEqual(ar(1234567), "1 234 567 Ar")


class BudgetBalancesTest(unittest.TestCase):
    def test_solde_initial_non_reparti_revient_au_budget_par_defaut(self):
        from suivi.domain.model.ledger import Ledger
        ledger = Ledger(categories=["Loyer", "Transport"], initial_balance=10000, openings={"Loyer": 4000})
        ledger.add_transaction(D(2026, 11, 1), "Transport", Kind.EXPENSE, "taxi", 500)
        self.assertEqual(ops.budget_balances(ledger, "Défaut"), {"Loyer": 4000, "Transport": -500, "Défaut": 6000})

    def test_sans_solde_initial_a_repartir_rien_n_est_ajoute(self):
        from suivi.domain.model.ledger import Ledger
        ledger = Ledger(categories=["Loyer"], initial_balance=4000, openings={"Loyer": 4000})
        self.assertEqual(ops.budget_balances(ledger, "Défaut"), {"Loyer": 4000})
        excess = Ledger(categories=["Loyer"], initial_balance=1000, openings={"Loyer": 4000})   # réparti en trop
        self.assertEqual(ops.budget_balances(excess, "Défaut"), {"Loyer": 4000})


class PlanWithCoverTest(unittest.TestCase):
    COMMON = dict(day=D(2026, 11, 5), source_wallet="Banque", target_wallet="Caisse",
                  source_known=["Défaut", "Transport", "Secours"], target_known=["Défaut", "Transport"],
                  source_default="Défaut", target_default="Défaut", available=100000)

    def plan(self, **changes):
        args = dict(self.COMMON)
        args.update(changes)
        return ops.plan_transfer(**args)

    def test_retrait_de_14000_pour_transport_avec_12000_dans_le_budget(self):
        plan = self.plan(amount=14000, fee=0, lines=[ops.TransferLine("Transport", "Transport", 14000)],
                         remaining={"Transport": 12000, "Secours": 30000, "Défaut": 0})
        self.assertEqual([(t.category, t.kind, t.amount) for t in plan.outgoing],
                         [("Transport", Kind.EXPENSE, 12000), ("Secours", Kind.EXPENSE, 2000)])
        self.assertEqual([(t.category, t.kind, t.amount) for t in plan.incoming],
                         [("Transport", Kind.DEPOSIT, 14000)])         # le récepteur reçoit le montant complet
        self.assertEqual(len(plan.covers), 1)

    def test_les_frais_aussi_sont_completes(self):
        plan = self.plan(amount=10000, fee=2000, fee_category="Transport", remaining={"Transport": 500, "Défaut": 10000,
                                                                                      "Secours": 9000})
        fees = [(t.category, t.amount) for t in plan.outgoing if t.label.startswith("Frais")]
        self.assertEqual(fees, [("Transport", 500), ("Secours", 1500)])
        self.assertEqual(sum(t.amount for t in plan.outgoing) - sum(t.amount for t in plan.incoming), 2000)

    def test_rien_a_confirmer_quand_les_budgets_suffisent(self):
        plan = self.plan(amount=5000, fee=100, fee_category="Transport", remaining={"Défaut": 5000, "Transport": 100})
        self.assertEqual(plan.covers, ())

    def test_sans_remaining_aucun_budget_n_est_verifie(self):
        plan = self.plan(amount=5000, fee=100)
        self.assertEqual((plan.covers, len(plan.outgoing)), ((), 2))

    def test_refus_quand_les_budgets_ne_couvrent_pas(self):
        with self.assertRaises(DomainError):
            self.plan(amount=50000, fee=0, remaining={"Défaut": 1000, "Secours": 2000})


if __name__ == "__main__":
    unittest.main()
