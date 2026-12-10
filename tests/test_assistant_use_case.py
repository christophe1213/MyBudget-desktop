"""Cas d'usage de l'assistant : réglages, préparation de la question, vérification de la connexion avant l'envoi."""
import datetime as dt
import json
import unittest
from unittest.mock import MagicMock

from suivi.application.dto import (AssistantAnswer, AssistantHealth, AssistantSettings, ChatTurn, Connectivity,
                                   ToolCall, WalletSummary)
from suivi.application.errors import AssistantError, StorageError
from suivi.application.ports.inbound import ManageWallets
from suivi.application.ports.outbound import LedgerRepository
from suivi.application.use_cases.assistant import MAX_ROUNDS, AssistantUseCase
from suivi.domain.services.assistant_tools import TOOL_DECLARATIONS
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind
from tests.assistant_api_contract import ChatRequest
from tests.fakes import FakeAssistantGateway, FixedClock, InMemoryAssistantSettings

URL, TOKEN = "https://assistant.example.com", "jeton-de-test-1234567890"


def ledger(balance=1000) -> Ledger:
    result = Ledger(initial_balance=balance, categories=["Transport"], budgets={"Transport": 1000})
    result.add_transaction(dt.date(2026, 10, 5), "Transport", Kind.EXPENSE, "taxi", 400)
    return result


class AssistantUseCaseTest(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryAssistantSettings(AssistantSettings(URL, TOKEN, False))
        self.gateway = FakeAssistantGateway()
        self.wallets = MagicMock(spec=ManageWallets)
        self.wallets.summaries.return_value = [
            WalletSummary("Caisse", "loc-caisse", True, 1, 600), WalletSummary("Banque", "loc-banque", False, 1, 1000),
            WalletSummary("Cassé", "loc-casse", False, None, None)]          # portefeuille illisible : ignoré
        self.ledgers = MagicMock(spec=LedgerRepository)
        self.ledgers.load.side_effect = lambda location: ledger(1000 if location == "loc-banque" else 1000)
        self.clock = FixedClock(dt.date(2026, 12, 3))
        self.assistant = AssistantUseCase(self.store, self.gateway, self.wallets, self.ledgers, self.clock)

    # ---- réglages --------------------------------------------------------------------------------------------
    def save(self, url=URL, token=TOKEN, labels=False):
        self.assistant.save_settings(url, token, labels)
        return self.store.settings

    def test_reglages_nettoyes(self):
        saved = self.save("  https://assistant.example.com/  ", "  Bearer jeton-de-test-1234567890 ", True)
        self.assertEqual(saved, AssistantSettings(URL, TOKEN, True))

    def test_http_n_est_accepte_qu_en_local(self):
        for local in ("http://localhost:8000", "http://127.0.0.1:8000", "http://192.168.1.20:8000",
                      "http://10.0.0.5", "http://[::1]:8000", "http://mon-pc.localhost:8000"):
            self.assertEqual(self.save(local).url, local)
        for remote in ("http://assistant.example.com", "http://8.8.8.8:8000", "http://api.local-nope.com"):
            with self.assertRaises(DomainError, msg=remote):
                self.save(remote)

    def test_adresses_invalides(self):
        for bad in ("pas une adresse", "ftp://assistant.example.com", "https://", "//assistant.example.com", "assistant.example.com"):
            with self.assertRaises(DomainError, msg=bad):
                self.save(bad)

    def test_jeton_avec_espace_refuse(self):
        for bad in ("deux mots", "ligne1\nligne2", "tab\tulation"):
            with self.assertRaises(DomainError, msg=repr(bad)):
                self.save(token=bad)

    def test_on_peut_vider_les_reglages(self):
        self.assertEqual(self.save("", ""), AssistantSettings("", "", False))

    def test_un_refus_ne_modifie_pas_les_reglages(self):
        with self.assertRaises(DomainError):
            self.save("http://assistant.example.com")
        self.assertEqual(self.store.settings, AssistantSettings(URL, TOKEN, False))

    # ---- préparation de la question ----------------------------------------------------------------------
    def test_question_vide_ou_trop_longue(self):
        for question in ("", "   \n  ", "x" * 1001):
            with self.assertRaises(DomainError, msg=question[:10]):
                self.assistant.prepare(question, [], None)
        self.assistant.prepare("x" * 1000, [], None)                          # la limite exacte passe

    def test_non_configure(self):
        for settings in (AssistantSettings("", TOKEN), AssistantSettings(URL, ""), AssistantSettings()):
            self.store.settings = settings
            with self.assertRaises(AssistantError) as raised:
                self.assistant.prepare("Bonjour ?", [], None)
            self.assertEqual(raised.exception.code, "not_configured")

    def test_requete_conforme_a_l_api(self):
        request = self.assistant.prepare("  Comment économiser ?  ", [ChatTurn("user", "Salut"), ChatTurn("assistant", "Bonjour")], None)
        self.assertEqual((request.url, request.token), (URL, TOKEN))
        parsed = ChatRequest.model_validate(request.payload)
        self.assertEqual(parsed.question, "Comment économiser ?")
        self.assertEqual(parsed.format, "texte")
        self.assertEqual([m.role for m in parsed.historique], ["user", "assistant"])

    def test_le_digest_porte_sur_les_portefeuilles_lisibles(self):
        digest = self.assistant.prepare("?", [], None).payload["contexte"]
        self.assertEqual(sorted(p["nom"] for p in digest["portefeuilles"]), ["Banque", "Caisse"])
        self.assertEqual(digest["date_du_jour"], "2026-12-03")

    def test_un_portefeuille_illisible_a_la_lecture_est_ignore(self):
        self.ledgers.load.side_effect = lambda location: (_ for _ in ()).throw(StorageError("absent")) if location == "loc-banque" else ledger()
        digest = self.assistant.prepare("?", [], None).payload["contexte"]
        self.assertEqual([p["nom"] for p in digest["portefeuilles"]], ["Caisse"])

    def test_choix_d_un_portefeuille(self):
        digest = self.assistant.prepare("?", [], "banque").payload["contexte"]
        self.assertEqual((digest["portefeuille_selectionne"], [p["nom"] for p in digest["portefeuilles"]]),
                         ("Banque", ["Banque"]))
        with self.assertRaises(DomainError):
            self.assistant.prepare("?", [], "Inconnu")
        with self.assertRaises(DomainError):
            self.assistant.prepare("?", [], "Cassé")

    def test_libelles_selon_le_reglage(self):
        self.assertTrue(all("libelle" not in t for t in self.assistant.prepare("?", [], None).payload["contexte"]["transactions_recentes"]))
        self.save(labels=True)
        self.assertTrue(any("libelle" in t for t in self.assistant.prepare("?", [], None).payload["contexte"]["transactions_recentes"]))

    def test_historique_borne(self):
        turns = [ChatTurn("user" if i % 2 == 0 else "assistant", f"message {i}") for i in range(14)]
        turns += [ChatTurn("user", "   "), ChatTurn("assistant", "x" * 5000)]
        history = self.assistant.prepare("?", turns, None).payload["historique"]
        self.assertEqual(len(history), 10)
        self.assertTrue(all(0 < len(h["contenu"]) <= 2000 for h in history))
        self.assertEqual(history[-1]["contenu"], "x" * 2000)                  # les plus récents sont gardés, tronqués
        self.assertNotIn({"role": "user", "contenu": ""}, history)

    # ---- envoi : la connexion est vérifiée avant chaque question ---------------------------------------------
    def test_envoi_en_ligne(self):
        request = self.assistant.prepare("?", [], None)
        answer = self.assistant.send(request)
        self.assertIsInstance(answer, AssistantAnswer)
        self.assertEqual(self.gateway.probes, [URL])
        self.assertEqual(self.gateway.chats[0][:2], (URL, TOKEN))

    def test_chaque_question_reverifie_la_connexion(self):
        request = self.assistant.prepare("?", [], None)
        self.assistant.send(request)
        self.assistant.send(request)
        self.assertEqual(self.gateway.probes, [URL, URL])

    def test_hors_ligne_rien_n_est_envoye(self):
        self.gateway.connectivity = Connectivity.NO_INTERNET
        with self.assertRaises(AssistantError) as raised:
            self.assistant.send(self.assistant.prepare("?", [], None))
        self.assertEqual(raised.exception.code, "offline")
        self.assertIn("Pas de connexion Internet", raised.exception.message)
        self.assertEqual(self.gateway.chats, [])

    def test_assistant_injoignable_distingue_de_l_absence_d_internet(self):
        self.gateway.connectivity = Connectivity.API_UNREACHABLE
        with self.assertRaises(AssistantError) as raised:
            self.assistant.send(self.assistant.prepare("?", [], None))
        self.assertEqual(raised.exception.code, "unreachable")
        self.assertIn("Votre connexion Internet fonctionne", raised.exception.message)
        self.assertEqual(self.gateway.chats, [])

    def test_assistant_local_injoignable_ne_parle_pas_d_internet(self):
        self.save("http://127.0.0.1:8000")
        self.gateway.connectivity = Connectivity.API_UNREACHABLE
        with self.assertRaises(AssistantError) as raised:
            self.assistant.send(self.assistant.prepare("?", [], None))
        self.assertNotIn("Internet", raised.exception.message)
        self.assertIn("serveur", raised.exception.message)

    def test_les_erreurs_de_la_passerelle_remontent(self):
        self.gateway.error = AssistantError("quota", "Réessayez dans 12 s.", 12)
        with self.assertRaises(AssistantError) as raised:
            self.assistant.send(self.assistant.prepare("?", [], None))
        self.assertEqual((raised.exception.code, raised.exception.retry_after), ("quota", 12))

    # ---- test de connexion --------------------------------------------------------------------------------
    def test_verification_non_configure(self):
        self.store.settings = AssistantSettings()
        report = self.assistant.check()
        self.assertIn("Renseignez", report.message)
        self.assertEqual(self.gateway.probes, [])

    def test_verification_hors_ligne_et_injoignable(self):
        self.gateway.connectivity = Connectivity.NO_INTERNET
        self.assertIn("Pas de connexion Internet", self.assistant.check().message)
        self.gateway.connectivity = Connectivity.API_UNREACHABLE
        report = self.assistant.check()
        self.assertEqual(report.connectivity, Connectivity.API_UNREACHABLE)
        self.assertIn("injoignable", report.message)

    def test_verification_ok(self):
        report = self.assistant.check()
        self.assertEqual((report.connectivity, report.message), (Connectivity.ONLINE, "Connecté · modèle gemini-test"))

    def test_verification_serveur_mal_configure(self):
        self.gateway.health_result = AssistantHealth("gemini-test", False, True)
        self.assertIn("clé Gemini", self.assistant.check().message)
        self.gateway.health_result = AssistantHealth("gemini-test", True, False)
        self.assertIn("jeton", self.assistant.check().message)

    def test_verification_sante_en_erreur(self):
        self.gateway.health_result = AssistantError("server", "L'assistant est momentanément indisponible.")
        report = self.assistant.check()
        self.assertEqual(report.connectivity, Connectivity.ONLINE)
        self.assertTrue(report.message.startswith("Connecté, mais l'assistant est momentanément"))


def calls(*items):
    """Une réponse « l'assistant demande ces outils » : (nom, arguments[, id[, signature]])."""
    return AssistantAnswer("", (), "gemini-test", False, tuple(ToolCall(*item) for item in items))


FINAL = AssistantAnswer("En octobre : 400 Ar.", ("Et novembre ?",), "gemini-test", False)


class AssistantToolLoopTest(unittest.TestCase):
    """L'assistant demande des outils : on les exécute en local, on renvoie les résultats, jusqu'à la réponse."""

    def setUp(self):
        self.store = InMemoryAssistantSettings(AssistantSettings(URL, TOKEN, False, True))
        self.gateway = FakeAssistantGateway()
        self.wallets = MagicMock(spec=ManageWallets)
        self.wallets.summaries.return_value = [WalletSummary("Caisse", "loc-caisse", True, 1, 600),
                                               WalletSummary("Banque", "loc-banque", False, 1, 1000)]
        self.ledgers = MagicMock(spec=LedgerRepository)
        self.ledgers.load.side_effect = lambda location: ledger()
        self.assistant = AssistantUseCase(self.store, self.gateway, self.wallets, self.ledgers, FixedClock(dt.date(2026, 12, 3)))

    def ask(self, wallet=None, question="Analyse octobre"):
        return self.assistant.send(self.assistant.prepare(question, [], wallet))

    def sent(self, index):
        return self.gateway.chats[index][2]

    def test_sans_demande_d_outil_une_seule_requete_avec_les_outils_declares(self):
        self.gateway.script = [FINAL]
        answer = self.ask()
        self.assertEqual((answer.text, answer.consulted), ("En octobre : 400 Ar.", ()))
        self.assertEqual(len(self.gateway.chats), 1)
        self.assertEqual((self.sent(0)["outils"], self.sent(0)["etapes"]), (TOOL_DECLARATIONS, []))
        ChatRequest.model_validate(self.sent(0))

    def test_un_tour_d_outil(self):
        self.gateway.script = [calls(("resume_mensuel", {"mois": "2026-10"}, "c1", "U0lHTkFUVVJF")), FINAL]
        answer = self.ask()
        self.assertEqual((answer.text, answer.suggestions, answer.consulted), ("En octobre : 400 Ar.", ("Et novembre ?",), ("résumé de 2026-10",)))
        self.assertEqual(len(self.gateway.chats), 2)
        etape = self.sent(1)["etapes"][0]
        self.assertEqual(etape["appels"], [{"nom": "resume_mensuel", "arguments": {"mois": "2026-10"}, "id": "c1",
                                            "signature": "U0lHTkFUVVJF"}])                  # recopié à l'identique
        self.assertEqual(etape["resultats"][0]["id"], "c1")
        self.assertEqual(etape["resultats"][0]["contenu"]["total_depenses"], 800)           # calculé en local (2 portefeuilles × 400)
        ChatRequest.model_validate(self.sent(1))                                            # accepté par l'API

    def test_la_question_et_le_digest_sont_renvoyes_a_chaque_tour(self):
        self.gateway.script = [calls(("periode_disponible", {})), FINAL]
        self.ask()
        first, second = self.sent(0), self.sent(1)
        for key in ("question", "format", "historique", "contexte", "outils"):
            self.assertEqual(first[key], second[key], key)
        self.assertEqual(first["etapes"], [])

    def test_appels_en_parallele_dans_l_ordre(self):
        self.gateway.script = [calls(("resume_mensuel", {"mois": "2026-10"}), ("resume_mensuel", {"mois": "2024-01"}),
                                     ("periode_disponible", {})), FINAL]
        answer = self.ask()
        etape = self.sent(1)["etapes"][0]
        self.assertEqual([r["nom"] for r in etape["resultats"]], ["resume_mensuel", "resume_mensuel", "periode_disponible"])
        self.assertEqual(etape["resultats"][0]["contenu"]["total_depenses"], 800)
        self.assertIn("Aucune transaction en 2024-01", etape["resultats"][1]["contenu"]["erreur"])   # l'erreur est renvoyée
        self.assertNotIn("id", etape["appels"][0])                                          # pas de champ vide
        self.assertEqual(len(answer.consulted), 3)
        ChatRequest.model_validate(self.sent(1))

    def test_au_plus_quatre_appels_par_tour(self):
        self.gateway.script = [calls(*[("periode_disponible", {})] * 6), FINAL]
        self.ask()
        self.assertEqual(len(self.sent(1)["etapes"][0]["appels"]), 4)

    def test_plusieurs_tours_les_etapes_s_accumulent(self):
        self.gateway.script = [calls(("periode_disponible", {})), calls(("resume_mensuel", {"mois": "2026-10"})), FINAL]
        answer = self.ask()
        self.assertEqual([len(self.sent(i)["etapes"]) for i in range(3)], [0, 1, 2])
        self.assertEqual(answer.consulted, ("période des données disponibles", "résumé de 2026-10"))
        ChatRequest.model_validate(self.sent(2))

    def test_trop_de_tours(self):
        self.gateway.script = [calls(("periode_disponible", {}))] * (MAX_ROUNDS + 3)
        with self.assertRaises(AssistantError) as raised:
            self.ask()
        self.assertEqual(raised.exception.code, "server")
        self.assertIn("trop d'étapes", raised.exception.message)
        self.assertEqual(len(self.gateway.chats), MAX_ROUNDS + 1)

    def test_la_connexion_n_est_verifiee_qu_une_fois_par_question(self):
        self.gateway.script = [calls(("periode_disponible", {})), calls(("periode_disponible", {})), FINAL]
        self.ask()
        self.assertEqual(self.gateway.probes, [URL])

    def test_consultation_desactivee(self):
        self.store.settings = AssistantSettings(URL, TOKEN, False, False)
        self.gateway.script = [FINAL]
        self.ask()
        self.assertNotIn("outils", self.sent(0))
        self.assertNotIn("etapes", self.sent(0))
        self.gateway.script = [calls(("periode_disponible", {}))]                   # un vieux serveur / un bug : refusé
        with self.assertRaises(AssistantError) as raised:
            self.ask()
        self.assertIn("désactivés", raised.exception.message)

    def test_les_outils_s_executent_sur_le_cliche_pris_a_la_question(self):
        request = self.assistant.prepare("Analyse octobre", [], None)
        self.ledgers.load.side_effect = AssertionError("les outils ne doivent plus lire la base")
        self.gateway.script = [calls(("resume_mensuel", {"mois": "2026-10"})), FINAL]
        self.assertEqual(self.assistant.send(request).text, "En octobre : 400 Ar.")

    def test_le_portefeuille_choisi_limite_les_outils(self):
        self.ledgers.load.side_effect = lambda location: ledger(0) if location == "loc-banque" else Ledger(initial_balance=0)
        self.gateway.script = [calls(("periode_disponible", {})), FINAL]
        self.ask(wallet="Banque")
        self.assertEqual(self.sent(1)["etapes"][0]["resultats"][0]["contenu"]["portefeuilles"], ["Banque"])

    def test_les_libelles_ne_sortent_que_si_autorises(self):
        args = {"debut": "2026-10-01", "fin": "2026-10-31"}
        self.gateway.script = [calls(("transactions", args)), FINAL]
        self.ask()
        self.assertNotIn("libelle", json.dumps(self.sent(1)["etapes"]))
        self.store.settings = AssistantSettings(URL, TOKEN, True, True)
        self.gateway.script = [calls(("transactions", args)), FINAL]
        self.ask()
        self.assertIn('"libelle": "taxi"', json.dumps(self.sent(3)["etapes"]))

    def test_une_erreur_au_milieu_de_la_boucle_remonte(self):
        self.gateway.script = [calls(("periode_disponible", {})), AssistantError("quota", "Réessayez dans 9 s.", 9)]
        with self.assertRaises(AssistantError) as raised:
            self.ask()
        self.assertEqual((raised.exception.code, raised.exception.retry_after), ("quota", 9))

    def test_reglage_consultation(self):
        self.assistant.save_settings(URL, TOKEN, False, False)
        self.assertFalse(self.store.settings.use_tools)
        self.assistant.save_settings(URL, TOKEN, False)
        self.assertTrue(self.store.settings.use_tools)                              # activé par défaut


if __name__ == "__main__":
    unittest.main()
