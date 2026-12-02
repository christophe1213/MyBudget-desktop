"""Logique du champ de date : masque de saisie, grille du calendrier, validation (sans écran)."""
import datetime as dt
import unittest

from suivi.adapters.driving.gui.date_input import (DateFieldModel, mask_date_text, month_grid, month_title,
                                                   parse_strict, shift_month)

TODAY = dt.date(2026, 12, 1)


class MaskTest(unittest.TestCase):
    def test_les_barres_obliques_s_inserent_toutes_seules(self):
        for raw, expected in [("", ""), ("1", "1"), ("12", "12"), ("123", "12/3"), ("1234", "12/34"),
                              ("12345", "12/34/5"), ("12342026", "12/34/2026"), ("123420269", "12/34/2026")]:
            self.assertEqual(mask_date_text(raw)[0], expected, raw)

    def test_separateurs_saisis_a_la_main(self):
        for raw, expected in [("1/9/2026", "1/9/2026"), ("12-09-2026", "12/09/2026"), ("12.09", "12/09"),
                              ("12/", "12/"), ("12/0", "12/0"), ("1//2", "1/2"), ("/", ""), ("12/09/2026/", "12/09/2026")]:
            self.assertEqual(mask_date_text(raw)[0], expected, raw)

    def test_les_caracteres_invalides_sont_ignores(self):
        self.assertEqual(mask_date_text("ab1c2")[0], "12")

    def test_curseur_en_fin_de_texte_reste_en_fin(self):
        self.assertEqual(mask_date_text("123"), ("12/3", 4))

    def test_curseur_au_milieu_suit_les_chiffres(self):
        self.assertEqual(mask_date_text("12342026", 2), ("12/34/2026", 2))     # après « 12 »
        self.assertEqual(mask_date_text("12342026", 3), ("12/34/2026", 4))     # après « 123 »
        self.assertEqual(mask_date_text("12342026", 0), ("12/34/2026", 0))


class CalendarTest(unittest.TestCase):
    def test_la_grille_a_toujours_six_semaines_commencant_le_lundi(self):
        for year, month in [(2026, 2), (2026, 12), (2027, 5), (2024, 2)]:
            grid = month_grid(year, month)
            self.assertEqual(len(grid), 6)
            self.assertTrue(all(len(week) == 7 and week[0].weekday() == 0 for week in grid))
            days = [d for week in grid for d in week]
            self.assertEqual(days, sorted(days))
            self.assertTrue(all(b - a == dt.timedelta(days=1) for a, b in zip(days, days[1:])))
            self.assertIn(dt.date(year, month, 1), days)

    def test_decembre_2026(self):
        grid = month_grid(2026, 12)
        self.assertEqual(grid[0][0], dt.date(2026, 11, 30))       # le 1er décembre 2026 est un mardi
        self.assertEqual(grid[0][1], dt.date(2026, 12, 1))

    def test_changement_de_mois(self):
        self.assertEqual(shift_month(2026, 12, 1), (2027, 1))
        self.assertEqual(shift_month(2026, 1, -1), (2025, 12))
        self.assertEqual(shift_month(2026, 5, -17), (2024, 12))

    def test_titre_du_mois(self):
        self.assertEqual(month_title(2026, 12), "Décembre 2026")
        self.assertEqual(month_title(2026, 2), "Février 2026")


class ParseStrictTest(unittest.TestCase):
    def test_dates_valides_et_invalides(self):
        self.assertEqual(parse_strict("01/09/2026"), dt.date(2026, 9, 1))
        self.assertEqual(parse_strict("1/9/2026"), dt.date(2026, 9, 1))
        for bad in ("", "12/34/2026", "31/02/2026", "texte", "01/09/1800", "01/09/3000"):
            self.assertIsNone(parse_strict(bad), bad)


class DateFieldModelTest(unittest.TestCase):
    def make(self, text="15/11/2026", allow_empty=False):
        return DateFieldModel(text, allow_empty, today=lambda: TODAY)

    def test_normalise_la_saisie(self):
        model = self.make()
        self.assertEqual(model.commit("1/9/2026"), ("01/09/2026", True))
        self.assertEqual(model.commit("01/09/26"), ("01/09/2026", False))     # même valeur : pas de changement

    def test_date_invalide_revient_a_la_derniere_date_valide(self):
        model = self.make("15/11/2026")
        self.assertEqual(model.commit("99/99/9999"), ("15/11/2026", False))
        model.commit("20/11/2026")
        self.assertEqual(model.commit("n'importe quoi"), ("20/11/2026", False))

    def test_champ_vide(self):
        strict = self.make("15/11/2026")
        self.assertEqual(strict.commit(""), ("15/11/2026", False))             # une date est obligatoire
        optional = self.make("15/11/2026", allow_empty=True)
        self.assertEqual(optional.commit(""), ("", True))                      # vide permis : « tout l'historique »
        self.assertEqual(optional.commit("   "), ("", False))
        self.assertEqual(self.make("", allow_empty=False).commit(""), ("", False))   # jamais de date : reste vide

    def test_begin_fixe_la_valeur_de_depart(self):
        model = self.make("15/11/2026")
        model.begin("20/11/2026")
        self.assertFalse(model.commit("20/11/2026")[1])
        self.assertTrue(model.commit("21/11/2026")[1])

    def test_observe_retient_la_derniere_date_valide(self):
        model = self.make("")
        model.observe("12/3")
        self.assertIsNone(model.last_valid)
        model.observe("12/03/2026")
        self.assertEqual(model.last_valid, dt.date(2026, 3, 12))

    def test_jour_selectionne_et_mois_affiche(self):
        model = self.make("15/11/2026")
        self.assertEqual(model.selected("02/10/2026"), dt.date(2026, 10, 2))
        self.assertEqual(model.selected("02/1"), dt.date(2026, 11, 15))        # saisie incomplète : dernière date valide
        self.assertEqual(model.month_to_show("02/10/2026"), (2026, 10))
        self.assertEqual(self.make("").month_to_show(""), (2026, 12))          # rien de valide : le mois courant


if __name__ == "__main__":
    unittest.main()
