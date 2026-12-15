"""Cas d'usage de l'assistant : réglages, adresse (environnement), préparation de la question, envoi sans test préalable,
détection de la connexion et conversations enregistrées."""
import datetime as dt
import json
import unittest
from unittest.mock import MagicMock

from suivi.adapters.driven.memory_conversations import InMemoryConversationStore
from suivi.application.dto import (AssistantAnswer, AssistantSettings, ChatTurn, Connectivity, StoredMessage, ToolCall,
                                   WalletSummary)
from suivi.application.errors import AssistantError, StorageError
from suivi.application.ports.inbound import ManageWallets
from suivi.application.ports.outbound import LedgerRepository
from suivi.application.use_cases.assistant import MAX_ROUNDS, AssistantUseCase
from suivi.domain.services.assistant_tools import TOOL_DECLARATIONS
from suivi.domain.model.errors import DomainError
from suivi.domain.model.ledger import Ledger
from suivi.domain.model.transaction import Kind
from tests.assistant_api_contract import ChatRequest
from tests.fakes import FakeAssistantEndpoint, FakeAssistantGateway, FixedClock, InMemoryAssistantSettings

URL, TOKEN = "https://assistant.example.com", "jeton-de-test-1234567890"


def ledger(balance=1000) -> Ledger:
    result = Ledger(initial_balance=balance, categories=["Transport"], budgets={"Transport": 1000})
    result.add_transaction(dt.date(2026, 10, 5), "Transport", Kind.EXPENSE, "taxi", 400)
    return result


class AssistantUseCaseTest(unittest.TestCase):
    def setUp(self):
        self.store = InMemoryAssistantSettings(AssistantSettings("", TOKEN, False))
        self.gateway = FakeAssistantGateway()
        self.endpoint = FakeAssistantEndpoint(URL)
        self.conversations = InMemoryConversationStore()
        self.wallets = MagicMock(spec=ManageWallets)
        self.wallets.summaries.return_value = [
            WalletSummary("Caisse", "loc-caisse", True, 1, 600), WalletSummary("Banque", "loc-banque", False, 1, 1000),
            WalletSummary("Cassé", "loc-casse", False, None, None)]          # portefeuille illisible : ignoré
        self.ledgers = MagicMock(spec=LedgerRepository)
        self.ledgers.load.side_effect = lambda location: ledger(1000 if location == "loc-banque" else 1000)
        self.clock = FixedClock(dt.date(2026, 12, 3))
        self.assistant = AssistantUseCase(self.store, self.gateway, self.wallets, self.ledgers, self.clock,
                                          self.endpoint, self.conversations)

    # ---- réglages --------------------------------------------------------------------------------------------
    def save(self, token=TOKEN, labels=False):
        self.assistant.save_settings(token, labels)
        return self.store.settings

    def test_reglages_nettoyes(self):
        saved = self.save("  Bearer jeton-de-test-1234567890 ", True)
        self.assertEqual(saved, AssistantSettings("", TOKEN, True))

    def test_l_adresse_vient_de_l_environnement_pas_de_la_base(self):
        self.assertEqual(self.assistant.settings(), AssistantSettings(URL, TOKEN, False))
        self.endpoint.address = "https://autre.example.com"
        self.assertEqual(self.assistant.settings().url, "https://autre.example.com")
        self.save()
        self.assertEqual(self.store.settings.url, "")                          # jamais enregistrée
        self.assertEqual(self.assistant.url_variable, "MYBUDGET_ASSISTANT_URL")

    def test_http_n_est_accepte_qu_en_local(self):
        for local in ("http://localhost:8000", "http://127.0.0.1:8000", "http://192.168.1.20:8000",
                      "http://10.0.0.5", "http://[::1]:8000", "http://mon-pc.localhost:8000"):
            self.endpoint.address = local
            self.assertEqual(self.assistant.config_problem(), "", local)
            self.assertEqual(self.assistant.prepare("?", [], None).url, local)
        for remote in ("http://assistant.example.com", "http://8.8.8.8:8000", "http://api.local-nope.com"):
            self.endpoint.address = remote
            self.assertIn("https://", self.assistant.config_problem(), remote)
            with self.assertRaises(AssistantError, msg=remote) as raised:
                self.assistant.prepare("?", [], None)
            self.assertEqual(raised.exception.code, "config")

    def test_adresses_invalides(self):
        for bad in ("pas une adresse", "ftp://assistant.example.com", "https://", "//assistant.example.com", "assistant.example.com"):
            self.endpoint.address = bad
            with self.assertRaises(AssistantError, msg=bad) as raised:
                self.assistant.prepare("?", [], None)
            self.assertEqual(raised.exception.code, "config", bad)
            self.assertIn("MYBUDGET_ASSISTANT_URL", raised.exception.message)

    def test_adresse_absente(self):
        self.endpoint.address = ""
        self.assertIn("MYBUDGET_ASSISTANT_URL", self.assistant.config_problem())
        with self.assertRaises(AssistantError) as raised:
            self.assistant.prepare("?", [], None)
        self.assertEqual(raised.exception.code, "config")
        self.assertEqual(self.assistant.settings().url, "")

    def test_jeton_avec_espace_refuse(self):
        for bad in ("deux mots", "ligne1\nligne2", "tab\tulation"):
            with self.assertRaises(DomainError, msg=repr(bad)):
                self.save(token=bad)

    def test_on_peut_vider_le_jeton(self):
        self.assertEqual(self.save(""), AssistantSettings("", "", False))

    def test_un_refus_ne_modifie_pas_les_reglages(self):
        with self.assertRaises(DomainError):
            self.save("deux mots")
        self.assertEqual(self.store.settings, AssistantSettings("", TOKEN, False))

    # ---- préparation de la question ----------------------------------------------------------------------
    def test_question_vide_ou_trop_longue(self):
        for question in ("", "   \n  ", "x" * 1001):
            with self.assertRaises(DomainError, msg=question[:10]):
                self.assistant.prepare(question, [], None)
        self.assistant.prepare("x" * 1000, [], None)                          # la limite exacte passe

    def test_sans_jeton_on_le_demande(self):
        self.store.settings = AssistantSettings("", "")
        with self.assertRaises(AssistantError) as raised:
            self.assistant.prepare("Bonjour ?", [], None)
        self.assertEqual(raised.exception.code, "not_configured")
        self.assertIn("jeton", raised.exception.message)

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

    # ---- envoi : aucun test de connexion avant la question ---------------------------------------------------
    def test_envoi_direct_sans_test_prealable(self):
        request = self.assistant.prepare("?", [], None)
        answer = self.assistant.send(request)
        self.assertIsInstance(answer, AssistantAnswer)
        self.assertEqual(self.gateway.probes, [])
        self.assertEqual(self.gateway.chats[0][:2], (URL, TOKEN))

    def test_hors_ligne_l_echec_vient_de_l_appel_lui_meme(self):
        self.gateway.connectivity = Connectivity.NO_INTERNET           # sans effet : on ne sonde plus avant d'envoyer
        self.gateway.error = AssistantError("offline", "Pas de connexion Internet.")
        with self.assertRaises(AssistantError) as raised:
            self.assistant.send(self.assistant.prepare("?", [], None))
        self.assertEqual(raised.exception.code, "offline")
        self.assertEqual(self.gateway.probes, [])

    def test_les_erreurs_de_la_passerelle_remontent(self):
        self.gateway.error = AssistantError("quota", "Réessayez dans 12 s.", 12)
        with self.assertRaises(AssistantError) as raised:
            self.assistant.send(self.assistant.prepare("?", [], None))
        self.assertEqual((raised.exception.code, raised.exception.retry_after), ("quota", 12))

    # ---- détection de la connexion (appelée par l'interface, jamais avant une question) -------------------
    def test_connectivite(self):
        for state in Connectivity:
            self.gateway.connectivity = state
            self.assertEqual(self.assistant.connectivity(), state)
        self.assertEqual(self.gateway.probes, [URL] * len(Connectivity))

    def test_connectivite_sans_adresse_utilisable_ne_sonde_rien(self):
        for bad in ("", "pas une adresse", "http://assistant.example.com"):
            self.endpoint.address = bad
            self.assertEqual(self.assistant.connectivity(), Connectivity.API_UNREACHABLE, bad)
        self.assertEqual(self.gateway.probes, [])

    # ---- conversations enregistrées -----------------------------------------------------------------------
    def answer(self, text="Réponse", consulted=(), cached=False):
        return AssistantAnswer(text, (), "gemini-test", cached, consulted=consulted)

    def test_premier_echange_cree_la_conversation(self):
        cid = self.assistant.record_exchange(None, "  Comment économiser ?  ", self.answer("En réduisant le transport."))
        self.assertEqual([(s.id, s.title) for s in self.assistant.conversations()], [(cid, "Comment économiser ?")])
        self.assertEqual(self.assistant.open_conversation(cid), [
            StoredMessage("user", "Comment économiser ?"),
            StoredMessage("assistant", "En réduisant le transport.", "gemini-test")])

    def test_les_echanges_suivants_s_ajoutent_a_la_meme_conversation(self):
        cid = self.assistant.record_exchange(None, "Première ?", self.answer("Un"))
        self.assertEqual(self.assistant.record_exchange(cid, "Seconde ?", self.answer("Deux")), cid)
        self.assertEqual([m.text for m in self.assistant.open_conversation(cid)], ["Première ?", "Un", "Seconde ?", "Deux"])
        self.assertEqual(len(self.assistant.conversations()), 1)

    def test_les_donnees_consultees_et_le_cache_sont_gardes(self):
        cid = self.assistant.record_exchange(None, "Mai ?", self.answer("120 000 Ar", ("résumé de 2026-05",), True))
        self.assertEqual(self.assistant.open_conversation(cid), [
            StoredMessage("user", "Mai ?"), StoredMessage("tools", "Données consultées : résumé de 2026-05"),
            StoredMessage("assistant", "120 000 Ar", "gemini-test · depuis le cache")])

    def test_titre_raccourci_sur_une_ligne(self):
        cid = self.assistant.record_exchange(None, "mot " * 40, self.answer())
        title = self.assistant.conversations()[0].title
        self.assertEqual(cid, self.assistant.conversations()[0].id)
        self.assertTrue(title.endswith("…") and len(title) <= 60 and "\n" not in title)

    def test_la_plus_recente_en_premier_et_suppression(self):
        first = self.assistant.record_exchange(None, "Ancienne", self.answer())
        second = self.assistant.record_exchange(None, "Récente", self.answer())
        self.assistant.record_exchange(first, "Relance", self.answer())               # « Ancienne » redevient la plus récente
        self.assertEqual([s.id for s in self.assistant.conversations()], [first, second])
        self.assistant.delete_conversation(first)
        self.assertEqual([s.id for s in self.assistant.conversations()], [second])
        self.assertEqual(self.assistant.open_conversation(first), [])


def calls(*items):
    """Une réponse « l'assistant demande ces outils » : (nom, arguments[, id[, signature]])."""
    return AssistantAnswer("", (), "gemini-test", False, tuple(ToolCall(*item) for item in items))


FINAL = AssistantAnswer("En octobre : 400 Ar.", ("Et novembre ?",), "gemini-test", False)


class AssistantToolLoopTest(unittest.TestCase):
    """L'assistant demande des outils : on les exécute en local, on renvoie les résultats, jusqu'à la réponse."""

    def setUp(self):
        self.store = InMemoryAssistantSettings(AssistantSettings("", TOKEN, False, True))
        self.gateway = FakeAssistantGateway()
        self.wallets = MagicMock(spec=ManageWallets)
        self.wallets.summaries.return_value = [WalletSummary("Caisse", "loc-caisse", True, 1, 600),
                                               WalletSummary("Banque", "loc-banque", False, 1, 1000)]
        self.ledgers = MagicMock(spec=LedgerRepository)
        self.ledgers.load.side_effect = lambda location: ledger()
        self.assistant = AssistantUseCase(self.store, self.gateway, self.wallets, self.ledgers,
                                          FixedClock(dt.date(2026, 12, 3)), FakeAssistantEndpoint(URL),
                                          InMemoryConversationStore())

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

    def test_aucun_test_de_connexion_meme_avec_plusieurs_tours(self):
        self.gateway.script = [calls(("periode_disponible", {})), calls(("periode_disponible", {})), FINAL]
        self.ask()
        self.assertEqual(self.gateway.probes, [])

    def test_consultation_desactivee(self):
        self.store.settings = AssistantSettings("", TOKEN, False, False)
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
        self.store.settings = AssistantSettings("", TOKEN, True, True)
        self.gateway.script = [calls(("transactions", args)), FINAL]
        self.ask()
        self.assertIn('"libelle": "taxi"', json.dumps(self.sent(3)["etapes"]))

    def test_une_erreur_au_milieu_de_la_boucle_remonte(self):
        self.gateway.script = [calls(("periode_disponible", {})), AssistantError("quota", "Réessayez dans 9 s.", 9)]
        with self.assertRaises(AssistantError) as raised:
            self.ask()
        self.assertEqual((raised.exception.code, raised.exception.retry_after), ("quota", 9))

    def test_reglage_consultation(self):
        self.assistant.save_settings(TOKEN, False, False)
        self.assertFalse(self.store.settings.use_tools)
        self.assistant.save_settings(TOKEN, False)
        self.assertTrue(self.store.settings.use_tools)                              # activé par défaut


if __name__ == "__main__":
    unittest.main()
