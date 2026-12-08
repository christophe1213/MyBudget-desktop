"""Cas d'usage de l'assistant : réglages, préparation de la question, vérification de la connexion avant l'envoi."""
import datetime as dt
import unittest
from unittest.mock import MagicMock

from suivi.application.dto import (AssistantAnswer, AssistantHealth, AssistantSettings, ChatTurn, Connectivity,
                                   WalletSummary)
from suivi.application.errors import AssistantError, StorageError
from suivi.application.ports.inbound import ManageWallets
from suivi.application.ports.outbound import LedgerRepository
from suivi.application.use_cases.assistant import AssistantUseCase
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


if __name__ == "__main__":
    unittest.main()
