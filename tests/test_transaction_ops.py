"""Fonctions de la page « Transactions » (domaine seul) : aucune interface, aucun fichier."""
import datetime as dt
import unittest

from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.period import Period
from suivi.domain.model.transaction import Kind, Transaction
from suivi.domain.services import transaction_ops as ops

D = dt.date


def ledger() -> Ledger:
    led = Ledger(initial_balance=1000, categories=["Nourriture", "Loyer", "Transport", "Défaut"],
                 budgets={"Nourriture": 5000, "Transport": 2000})
    led.add_transaction(D(2026, 10, 20), "Nourriture", Kind.DEPOSIT, "Paie", 20000)
    led.add_transaction(D(2026, 10, 20), "Loyer", Kind.DEPOSIT, "Paie", 50000)
    led.add_transaction(D(2026, 10, 21), "Nourriture", Kind.EXPENSE, "riz", 8000)
    led.add_transaction(D(2026, 11, 2), "Transport", Kind.EXPENSE, "taxi-be", 1500)
    return led


class HistoryTest(unittest.TestCase):
    def test_flux_du_mois(self):
        self.assertEqual(ops.month_flow(ledger(), 2026, 10), ops.MonthFlow(70000, 8000))
        self.assertEqual(ops.month_flow(ledger(), 2026, 10).net, 62000)
        self.assertEqual(ops.month_flow(ledger(), 2026, 9), ops.MonthFlow(0, 0))

    def test_historique_recent_en_premier_et_identifiants_du_livre(self):
        rows = ops.history(ledger())
        self.assertEqual([i for i, _ in rows], [3, 2, 1, 0])

    def test_filtres(self):
        led = ledger()
        self.assertEqual([t.label for _, t in ops.history(led, kind=Kind.EXPENSE)], ["taxi-be", "riz"])
        self.assertEqual(len(ops.history(led, category="Loyer")), 1)
        self.assertEqual(len(ops.history(led, period=Period(D(2026, 10, 21), D(2026, 11, 30)))), 2)
        self.assertEqual([t.label for _, t in ops.history(led, text="  TAXI ")], ["taxi-be"])
        self.assertEqual(len(ops.history(led, text="loy")), 1)            # cherche aussi dans la catégorie
        self.assertEqual(ops.history(led, text="introuvable"), [])

    def test_versement_regroupe_par_date_et_libelle(self):
        operations = ops.group_operations(ops.history(ledger(), period=Period(D(2026, 10, 1), D(2026, 10, 31))))
        self.assertEqual([o.title for o in operations], ["Dépense", "Versement"])
        versement = operations[1]
        self.assertEqual((versement.total, versement.budget_count, versement.ids), (70000, 2, (1, 0)))
        self.assertEqual(operations[0].ids, (2,))

    def test_transfert_fractionne_frais_et_transfert_recu_sont_regroupes(self):
        day = D(2026, 11, 5)
        rows = [(0, Transaction(day, "Transport", Kind.EXPENSE, "Transfert vers Caisse", 12000)),
                (1, Transaction(day, "Secours", Kind.EXPENSE, "Transfert vers Caisse", 2000)),
                (2, Transaction(day, "Défaut", Kind.EXPENSE, "Frais de transfert vers Caisse", 500)),
                (3, Transaction(day, "Transport", Kind.EXPENSE, "taxi", 1000)),
                (4, Transaction(day, "Transport", Kind.EXPENSE, "taxi", 1000)),
                (5, Transaction(day, "Transport", Kind.DEPOSIT, "Transfert depuis Banque", 14000))]
        operations = ops.group_operations(rows)
        self.assertEqual([o.title for o in operations],
                         ["Transfert", "Frais de transfert", "Dépense", "Dépense", "Transfert reçu"])
        transfer = operations[0]
        self.assertEqual((transfer.ids, transfer.total, transfer.budget_count, transfer.is_deposit),
                         ((0, 1), 14000, 2, False))
        self.assertEqual((operations[1].total, operations[2].ids, operations[4].is_deposit), (500, (3,), True))

    def test_deux_versements_de_libelles_differents_restent_separes(self):
        led = Ledger(categories=["a"])
        led.add_transaction(D(2026, 1, 1), "a", Kind.DEPOSIT, "x", 10)
        led.add_transaction(D(2026, 1, 1), "a", Kind.DEPOSIT, "y", 20)
        self.assertEqual(len(ops.group_operations(ops.history(led))), 2)


class ExpenseTest(unittest.TestCase):
    def test_depense_valide(self):
        t = ops.new_expense(D(2026, 10, 22), "Loyer", " Loyer d'octobre ", 30000, ["Loyer"])
        self.assertEqual(t, Transaction(D(2026, 10, 22), "Loyer", Kind.EXPENSE, "Loyer d'octobre", 30000))

    def test_depense_invalide(self):
        for category, amount in (("Inconnue", 100), ("Loyer", 0), ("Loyer", -5)):
            with self.assertRaises(DomainError):
                ops.new_expense(D(2026, 10, 22), category, "", amount, ["Loyer"])


class BasketTest(unittest.TestCase):
    def test_suggestion_jamais_negative(self):
        self.assertEqual(ops.suggest_amount(5000, 10, 12000), 38000)
        self.assertEqual(ops.suggest_amount(5000, 2, 12000), 0)
        self.assertEqual(ops.suggest_amount(5000, 2, -3000), 13000)       # budget en déficit : on le comble

    def test_reste_par_categorie(self):
        self.assertEqual(ops.category_remaining(ledger()),
                         {"Défaut": 0, "Loyer": 50000, "Nourriture": 12000, "Transport": -1500})

    def test_ligne_de_panier(self):
        line = ops.basket_line(ledger(), "Nourriture", 10)
        self.assertEqual(line, ops.BasketLine("Nourriture", 5000, 12000, 10, 38000))
        self.assertEqual(ops.basket_line(ledger(), "Nourriture", 10, to_pay=1).to_pay, 1)
        with self.assertRaises(DomainError):
            ops.basket_line(ledger(), "Inconnue", 10)
        with self.assertRaises(DomainError):
            ops.basket_line(ledger(), "Nourriture", 0)

    def test_budgets_critiques(self):
        led = ledger()
        # 3 jours : Nourriture (12 000 < 15 000) et Transport (−1 500 < 6 000) ; Loyer n'a pas de coût par jour
        self.assertEqual(ops.critical_categories(led), ["Nourriture", "Transport"])
        self.assertEqual(ops.critical_categories(led, min_days=2), ["Transport"])    # 12 000 >= 2 x 5 000
        basket = ops.critical_basket(led, 7)
        self.assertEqual([(l.category, l.to_pay) for l in basket], [("Nourriture", 23000), ("Transport", 15500)])

    def test_versement_avec_reste_dans_le_budget_par_defaut(self):
        led = ledger()
        lines = [ops.basket_line(led, "Nourriture", 10), ops.basket_line(led, "Transport", 10, to_pay=0)]
        plan = ops.plan_deposit(D(2026, 11, 3), "Paie de novembre", 200000, lines, "Défaut", led.categories)
        self.assertEqual(plan.rest, 162000)
        self.assertEqual({(t.category, t.amount) for t in plan.transactions},
                         {("Nourriture", 38000), ("Défaut", 162000)})
        self.assertTrue(all(t.kind is Kind.DEPOSIT and t.label == "Paie de novembre" for t in plan.transactions))

    def test_versement_entierement_reparti_et_libelle_par_defaut(self):
        line = ops.BasketLine("Loyer", 0, 0, 1, 500)
        plan = ops.plan_deposit(D(2026, 11, 3), " ", 500, [line], "Défaut", ["Loyer"])
        self.assertEqual((plan.rest, plan.transactions[0].label), (0, "Versement"))

    def test_reste_ajoute_a_la_ligne_du_budget_par_defaut(self):
        line = ops.BasketLine("Défaut", 0, 0, 1, 100)
        plan = ops.plan_deposit(D(2026, 11, 3), "", 300, [line], "Défaut", ["Défaut"])
        self.assertEqual([(t.category, t.amount) for t in plan.transactions], [("Défaut", 300)])

    def test_versement_refuse(self):
        a = ops.BasketLine("Loyer", 0, 0, 1, 600)
        cases = [(0, [a], "Défaut"), (500, [a], "Défaut"), (1000, [a, a], "Défaut"),
                 (1000, [ops.BasketLine("Zzz", 0, 0, 1, 1)], "Défaut"),
                 (1000, [ops.BasketLine("Loyer", 0, 0, 1, -1)], "Défaut"),
                 (1000, [a], "Inconnu")]                                   # reste à répartir sans budget par défaut
        for total, lines, default in cases:
            with self.subTest(total=total, lines=lines, default=default), self.assertRaises(DomainError):
                ops.plan_deposit(D(2026, 11, 3), "", total, lines, default, ["Loyer", "Défaut"])


class TransferTest(unittest.TestCase):
    COMMON = dict(source_wallet="Mobile money", target_wallet="Espèces",
                  source_known=["Défaut", "Nourriture"], target_known=["Défaut", "Courses"],
                  source_default="Défaut", target_default="Défaut")

    def plan(self, **changes):
        args = dict(day=D(2026, 10, 22), amount=60000, fee=2000, available=151000, **self.COMMON)
        args.update(changes)
        return ops.plan_transfer(**args)

    def test_sans_budget_tout_passe_par_les_budgets_par_defaut(self):
        plan = self.plan()
        self.assertEqual(plan.rest, 60000)
        self.assertEqual([(t.category, t.kind, t.amount) for t in plan.outgoing],
                         [("Défaut", Kind.EXPENSE, 60000), ("Défaut", Kind.EXPENSE, 2000)])
        self.assertEqual([(t.category, t.kind, t.amount) for t in plan.incoming], [("Défaut", Kind.DEPOSIT, 60000)])
        self.assertEqual(plan.outgoing[1].label, "Frais de transfert vers Espèces")

    def test_par_budget_avec_reste_et_budget_des_frais(self):
        plan = self.plan(lines=[ops.TransferLine("Nourriture", "Courses", 30000)], fee_category="Nourriture")
        self.assertEqual(plan.rest, 30000)
        self.assertEqual([(t.category, t.amount) for t in plan.outgoing],
                         [("Nourriture", 30000), ("Défaut", 30000), ("Nourriture", 2000)])
        self.assertEqual([(t.category, t.amount) for t in plan.incoming], [("Courses", 30000), ("Défaut", 30000)])

    def test_somme_sortie_egale_somme_entree_plus_frais(self):
        plan = self.plan(lines=[ops.TransferLine("Nourriture", "Courses", 10000)])
        out, inc = sum(t.amount for t in plan.outgoing), sum(t.amount for t in plan.incoming)
        self.assertEqual(out - inc, 2000)

    def test_sans_frais_pas_de_ligne_de_frais(self):
        self.assertEqual(len(self.plan(fee=0).outgoing), 1)

    def test_transfert_refuse(self):
        bad = [dict(amount=0), dict(fee=-1), dict(available=61999),
               dict(target_wallet="MOBILE MONEY"),
               dict(lines=[ops.TransferLine("Nourriture", "Courses", 60001)]),
               dict(lines=[ops.TransferLine("Zzz", "Courses", 1)]),
               dict(lines=[ops.TransferLine("Nourriture", "Zzz", 1)]),
               dict(lines=[ops.TransferLine("Nourriture", "Courses", 0)]),
               dict(source_default="Zzz"), dict(target_default="Zzz"), dict(fee_category="Zzz")]
        for changes in bad:
            with self.subTest(changes), self.assertRaises(DomainError):
                self.plan(**changes)

    def test_solde_juste_suffisant(self):
        self.assertEqual(self.plan(available=62000).rest, 60000)


class ReviewTest(unittest.TestCase):
    PENDING = (Transaction(D(2026, 10, 22), "Loyer", Kind.EXPENSE, "", 30000),
               Transaction(D(2026, 10, 22), "Nourriture", Kind.DEPOSIT, "", 8000))

    def test_supprimer_et_modifier_dans_le_brouillon(self):
        self.assertEqual(ops.remove_pending(self.PENDING, [0]), (self.PENDING[1],))
        new = Transaction(D(2026, 10, 23), "Loyer", Kind.EXPENSE, "x", 1)
        self.assertEqual(ops.replace_pending(self.PENDING, 1, new), (self.PENDING[0], new))
        self.assertEqual(len(self.PENDING), 2)                              # l'original n'est pas modifié
        for call in (lambda: ops.remove_pending(self.PENDING, [2]), lambda: ops.replace_pending(self.PENDING, -1, new)):
            with self.assertRaises(DomainError):
                call()

    def test_verification_du_solde(self):
        check = ops.check_balance(151000, self.PENDING, 124000)
        self.assertEqual((check.computed, check.real, check.gap, check.matches), (129000, 124000, -5000, False))
        self.assertTrue(ops.check_balance(151000, self.PENDING, 129000).matches)
        unknown = ops.check_balance(151000, self.PENDING, None)
        self.assertEqual((unknown.gap, unknown.matches), (None, False))

    def test_ajustement(self):
        known = ["Défaut"]
        short = ops.adjustment(D(2026, 10, 22), ops.check_balance(100, [], 95), "Défaut", known)
        self.assertEqual((short.kind, short.amount, short.category), (Kind.EXPENSE, 5, "Défaut"))
        extra = ops.adjustment(D(2026, 10, 22), ops.check_balance(100, [], 130), "Défaut", known)
        self.assertEqual((extra.kind, extra.amount), (Kind.DEPOSIT, 30))
        # appliqué au solde, l'ajustement supprime l'écart
        self.assertTrue(ops.check_balance(100, [short], 95).matches)
        for check, category in ((ops.check_balance(100, [], None), "Défaut"), (ops.check_balance(100, [], 100), "Défaut"),
                                (ops.check_balance(100, [], 90), "Zzz")):
            with self.assertRaises(DomainError):
                ops.adjustment(D(2026, 10, 22), check, category, known)


if __name__ == "__main__":
    unittest.main()
