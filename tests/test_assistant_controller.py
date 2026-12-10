"""Page « Assistant » de bout en bout, sans écran ni réseau : vue simulée (appels « en arrière-plan » exécutés sur
place), vraie application (bootstrap, cas d'usage, digest) et passerelle programmable."""
import importlib
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from suivi.adapters.driving.gui.contract.dto import (ASSISTANT_ALL_WALLETS, MESSAGE_ASSISTANT, MESSAGE_ERROR,
                                                     MESSAGE_INFO, MESSAGE_TOOLS, MESSAGE_USER, STATUS_ERROR,
                                                     STATUS_NEUTRAL, STATUS_OK, STATUS_WARNING)
from suivi.adapters.driving.gui.contract.interfaces import AssistantView
from suivi.adapters.driving.gui.controllers.assistant import QUICK_QUESTIONS, WELCOME
from suivi.application.dto import AssistantAnswer, AssistantHealth, AssistantSettings, Connectivity, ToolCall
from suivi.application.errors import AssistantError, StorageError
from suivi.bootstrap import build_application
from suivi.domain.model.wallet import WalletCatalog, WalletRef
from suivi.adapters.driven.wiring import sqlite_ports
from suivi.adapters.driving.gui.contract.interfaces import Dialogs
from tests.assistant_api_contract import ChatRequest
from tests.fakes import make_ports, make_ui
from tests.test_tk_views_smoke import INTERFACES, fake_gui_modules, forget_gui_modules
from tests.test_transactions_page_flow import especes, principal

URL, TOKEN = "https://assistant.example.com", "jeton-de-test-1234567890"


def run_now(work, on_done, on_error):
    """La vue lance l'appel réseau dans un thread ; ici on l'exécute tout de suite, avec le même contrat."""
    try:
        result = work()
    except Exception as error:  # noqa: BLE001
        on_error(error)
    else:
        on_done(result)


def build(settings: AssistantSettings):
    """Une application complète (non démarrée) dont la page Assistant est une vue simulée."""
    ports, ui = make_ports(), make_ui()
    ports.ledgers.stored["principal"] = principal()
    ports.ledgers.stored["especes"] = especes()
    ports.registry.catalog = WalletCatalog((WalletRef("Principal", "principal"), WalletRef("Espèces", "especes")),
                                           "Principal")
    ports.assistant_settings.settings = settings
    view = ui.assistant = MagicMock(spec=AssistantView)
    view.run_in_background.side_effect = run_now
    view.get_scope.return_value = ASSISTANT_ALL_WALLETS
    view.get_question.return_value = ""
    view.get_settings.return_value = (settings.url, settings.token, settings.send_labels, settings.use_tools)
    return ports, ui, view, build_application(ui, ports, "/export")


class AssistantFlowTest(unittest.TestCase):
    def setUp(self):
        self.ports, self.ui, self.view, self.app = build(AssistantSettings(URL, TOKEN, False))
        self.gateway = self.ports.assistant
        self.app.start()
        self.page = self.view.set_listener.call_args[0][0]
        self.view.reset_mock(side_effect=False)
        self.view.run_in_background.side_effect = run_now

    def ask(self, question="Comment économiser ?"):
        self.view.get_question.return_value = question
        self.page.on_send()

    def messages(self):
        return [(c.args[0], c.args[1]) for c in self.view.add_message.call_args_list]

    def last_status(self):
        return self.view.show_status.call_args[0]

    # ---- affichage initial ---------------------------------------------------------------------------------
    def test_au_demarrage(self):
        ports, _ui, view, app = build(AssistantSettings(URL, TOKEN, False))
        app.start()
        view.show_settings.assert_called_once_with(URL, TOKEN, False, True)
        view.show_quick_questions.assert_called_once_with(QUICK_QUESTIONS)
        view.show_scopes.assert_called_with([ASSISTANT_ALL_WALLETS, "Principal", "Espèces"])
        self.assertEqual([(c.args[0], c.args[1]) for c in view.add_message.call_args_list], [(MESSAGE_INFO, WELCOME)])
        self.assertEqual(view.show_status.call_args[0][1], STATUS_NEUTRAL)
        self.assertEqual(ports.assistant.probes, [])        # aucun accès réseau tant qu'on ne pose pas de question

    def test_non_configure_au_demarrage(self):
        _ports, _ui, view, app = build(AssistantSettings())
        app.start()
        self.assertEqual(view.show_status.call_args[0][1], STATUS_WARNING)
        self.assertIn("non configuré", view.show_status.call_args[0][0])

    def test_un_rafraichissement_n_ecrase_pas_les_reglages_en_cours_de_saisie(self):
        self.view.show_settings.reset_mock()
        self.page.on_catalog_changed()
        self.view.show_settings.assert_not_called()
        self.view.show_scopes.assert_called()

    # ---- une question --------------------------------------------------------------------------------------
    def test_question_reussie(self):
        self.ask("  Comment économiser ?  ")
        self.assertEqual(self.messages()[:2], [(MESSAGE_USER, "Comment économiser ?"), (MESSAGE_ASSISTANT, "Réponse de test")])
        self.assertIn("gemini-test", self.view.add_message.call_args_list[1].args[2])
        self.assertEqual([c.args[0] for c in self.view.set_busy.call_args_list], [True, False])
        self.view.clear_question.assert_called_once()
        self.view.show_suggestions.assert_called_with(("Et le mois dernier ?",))
        self.assertEqual(self.last_status(), ("Connecté.", STATUS_OK))
        self.assertEqual(self.gateway.probes, [URL])

    # ---- consultation de l'historique par outils ---------------------------------------------------------------
    def asks_for(self, *calls):
        return AssistantAnswer("", (), "gemini-test", False, tuple(ToolCall(*c) for c in calls))

    def test_les_donnees_consultees_sont_montrees_avant_la_reponse(self):
        self.gateway.script = [self.asks_for(("resume_mensuel", {"mois": "2026-05"}, "c1", "c2ln"),
                                             ("periode_disponible", {})),
                               AssistantAnswer("En mai : 120 000 Ar.", ("Et juin ?",), "gemini-test", False)]
        self.ask("Analyse mes dépenses de mai")
        self.assertEqual(self.messages(), [
            (MESSAGE_USER, "Analyse mes dépenses de mai"),
            (MESSAGE_TOOLS, "Données consultées : résumé de 2026-05 · période des données disponibles"),
            (MESSAGE_ASSISTANT, "En mai : 120 000 Ar.")])
        self.view.show_suggestions.assert_called_with(("Et juin ?",))
        self.assertEqual(self.last_status(), ("Connecté.", STATUS_OK))
        self.assertEqual(len(self.gateway.chats), 2)
        ChatRequest.model_validate(self.gateway.chats[1][2])                          # accepté par l'API

    def test_rien_de_consulte_pas_de_ligne_supplementaire(self):
        self.ask()
        self.assertNotIn(MESSAGE_TOOLS, [m[0] for m in self.messages()])

    def test_les_donnees_consultees_ne_sont_pas_dans_l_historique(self):
        self.gateway.script = [self.asks_for(("periode_disponible", {})), AssistantAnswer("Réponse", (), "g", False)]
        self.ask("Première ?")
        self.ask("Seconde ?")
        history = self.gateway.chats[-1][2]["historique"]
        self.assertEqual(history, [{"role": "user", "contenu": "Première ?"}, {"role": "assistant", "contenu": "Réponse"}])

    def test_boucle_interrompue_par_une_erreur(self):
        self.gateway.script = [self.asks_for(("periode_disponible", {})), AssistantError("quota", "Réessayez dans 9 s.", 9)]
        self.ask()
        self.assertEqual(self.messages()[-1], (MESSAGE_ERROR, "Réessayez dans 9 s."))
        self.assertNotIn(MESSAGE_TOOLS, [m[0] for m in self.messages()])
        self.assertEqual(self.view.set_busy.call_args_list[-1].args[0], False)

    def test_la_requete_est_conforme_a_l_api(self):
        self.ask()
        url, token, payload = self.gateway.chats[0]
        self.assertEqual((url, token), (URL, TOKEN))
        digest = ChatRequest.model_validate(payload).contexte
        self.assertEqual(sorted(p.nom for p in digest.portefeuilles), ["Espèces", "Principal"])
        self.assertEqual(digest.portefeuille_selectionne, "Tous")

    def test_choix_d_un_portefeuille(self):
        self.view.get_scope.return_value = "Espèces"
        self.ask()
        digest = self.gateway.chats[0][2]["contexte"]
        self.assertEqual((digest["portefeuille_selectionne"], [p["nom"] for p in digest["portefeuilles"]]),
                         ("Espèces", ["Espèces"]))

    def test_l_historique_est_renvoye_a_la_question_suivante(self):
        self.ask("Première ?")
        self.ask("Deuxième ?")
        history = self.gateway.chats[1][2]["historique"]
        self.assertEqual(history, [{"role": "user", "contenu": "Première ?"}, {"role": "assistant", "contenu": "Réponse de test"}])
        for i in range(8):
            self.ask(f"Question {i}")
        self.assertEqual(len(self.gateway.chats[-1][2]["historique"]), 10)        # les 10 derniers messages

    def test_question_proposee(self):
        self.page.on_pick_question("Quels budgets sont dépassés ?")
        self.assertEqual(self.gateway.chats[0][2]["question"], "Quels budgets sont dépassés ?")

    def test_question_vide_ignoree(self):
        self.ask("   ")
        self.view.add_message.assert_not_called()
        self.assertEqual(self.gateway.chats, [])

    def test_question_trop_longue_avertit_sans_rien_envoyer(self):
        self.ask("x" * 1001)
        self.ui.dialogs.warning.assert_called_once()
        self.view.add_message.assert_not_called()
        self.assertEqual(self.gateway.chats, [])
        self.view.clear_question.assert_not_called()                              # la saisie reste, pour être corrigée

    def test_une_seule_question_a_la_fois(self):
        self.view.run_in_background.side_effect = lambda work, ok, err: None       # la réponse n'arrive pas encore
        self.ask("Première ?")
        self.ask("Deuxième ?")
        self.assertEqual([m for m in self.messages() if m[0] == MESSAGE_USER], [(MESSAGE_USER, "Première ?")])

    # ---- échecs : chacun a son explication -----------------------------------------------------------------
    def failed(self, question="Une question ?"):
        self.ask(question)
        return self.messages()[-1], self.last_status()

    def test_hors_ligne(self):
        self.gateway.connectivity = Connectivity.NO_INTERNET
        (kind, text), (status, level) = self.failed()
        self.assertEqual(kind, MESSAGE_ERROR)
        self.assertIn("Pas de connexion Internet", text)
        self.assertEqual(level, STATUS_ERROR)
        self.assertEqual(self.gateway.chats, [])                                   # rien n'est parti
        self.assertEqual(self.view.set_busy.call_args_list[-1].args[0], False)     # on peut réessayer

    def test_reessayer_apres_le_retour_d_internet(self):
        self.gateway.connectivity = Connectivity.NO_INTERNET
        self.ask("Une question ?")
        self.gateway.connectivity = Connectivity.ONLINE
        self.ask("Une question ?")
        self.assertEqual(self.messages()[-1], (MESSAGE_ASSISTANT, "Réponse de test"))

    def test_assistant_injoignable(self):
        self.gateway.connectivity = Connectivity.API_UNREACHABLE
        (kind, text), (_status, level) = self.failed()
        self.assertIn("injoignable", text)
        self.assertEqual(level, STATUS_ERROR)

    def test_erreurs_de_l_api(self):
        cases = [("auth", "Jeton refusé.", STATUS_WARNING), ("quota", "Réessayez dans 30 s.", STATUS_WARNING),
                 ("timeout", "Trop long.", STATUS_WARNING), ("server", "Indisponible.", STATUS_WARNING),
                 ("config", "Clé manquante.", STATUS_WARNING), ("rejected", "Refusée.", STATUS_WARNING)]
        for code, message, level in cases:
            self.gateway.error = AssistantError(code, message, 30 if code == "quota" else None)
            (kind, text), (status, shown_level) = self.failed()
            self.assertEqual((kind, text, status, shown_level), (MESSAGE_ERROR, message, message, level), code)

    def test_une_question_qui_echoue_n_entre_pas_dans_l_historique(self):
        self.gateway.error = AssistantError("quota", "Réessayez.", 5)
        self.ask("Échec ?")
        self.gateway.error = None
        self.ask("Réussite ?")
        self.assertEqual(self.gateway.chats[-1][2]["historique"], [])

    def test_non_configure_a_l_envoi(self):
        self.ports.assistant_settings.settings = AssistantSettings()
        (kind, text), (_status, level) = self.failed()
        self.assertEqual((kind, level), (MESSAGE_ERROR, STATUS_WARNING))
        self.assertIn("réglages", text)
        self.assertNotIn(MESSAGE_USER, [m[0] for m in self.messages()])            # la question n'est pas affichée
        self.view.clear_question.assert_not_called()

    def test_lecture_des_portefeuilles_impossible(self):
        def broken(location):
            raise StorageError("fichier verrouillé")
        original = self.ports.ledgers.load
        self.ports.ledgers.load = broken
        try:
            self.ask()
        finally:
            self.ports.ledgers.load = original
        # tous les portefeuilles sont illisibles : l'API reçoit un digest vide, l'utilisateur obtient quand même une réponse
        self.assertEqual(self.gateway.chats[0][2]["contexte"]["portefeuilles"], [])

    def test_erreur_inattendue_en_arriere_plan(self):
        self.view.run_in_background.side_effect = lambda work, ok, err: err(RuntimeError("bug"))
        self.ask()
        self.assertIn("erreur inattendue", self.messages()[-1][1])
        self.assertEqual(self.last_status()[1], STATUS_ERROR)
        self.assertEqual(self.view.set_busy.call_args_list[-1].args[0], False)

    # ---- conversation ----------------------------------------------------------------------------------------
    def test_nouvelle_conversation(self):
        self.ask("Première ?")
        self.view.add_message.reset_mock()
        self.page.on_new_conversation()
        self.view.clear_conversation.assert_called_once()
        self.assertEqual(self.messages(), [(MESSAGE_INFO, WELCOME)])
        self.ask("Seconde ?")
        self.assertEqual(self.gateway.chats[-1][2]["historique"], [])

    def test_nouvelle_conversation_impossible_pendant_une_reponse(self):
        self.view.run_in_background.side_effect = lambda work, ok, err: None
        self.ask()
        self.page.on_new_conversation()
        self.view.clear_conversation.assert_not_called()

    # ---- réglages et test de connexion ------------------------------------------------------------------------
    def test_enregistrer_les_reglages(self):
        self.view.get_settings.return_value = (" https://autre.example.com/ ", "Bearer nouveau-jeton-1234567890", True, False)
        self.page.on_save_settings()
        self.assertEqual(self.ports.assistant_settings.settings,
                         AssistantSettings("https://autre.example.com", "nouveau-jeton-1234567890", True, False))
        self.view.show_settings.assert_called_with("https://autre.example.com", "nouveau-jeton-1234567890", True, False)
        self.ui.dialogs.info.assert_called_once()

    def test_reglages_refuses(self):
        self.view.get_settings.return_value = ("http://assistant.example.com", TOKEN, False, True)
        self.page.on_save_settings()
        self.ui.dialogs.warning.assert_called_once()
        self.assertEqual(self.ports.assistant_settings.settings.url, URL)          # rien n'a changé

    def test_verifier_la_connexion(self):
        self.page.on_check_connection()
        self.assertEqual(self.last_status(), ("Connecté · modèle gemini-test", STATUS_OK))
        self.gateway.health_result = AssistantHealth("gemini-test", False, True)
        self.page.on_check_connection()
        self.assertEqual(self.last_status()[1], STATUS_WARNING)
        self.gateway.connectivity = Connectivity.NO_INTERNET
        self.page.on_check_connection()
        self.assertEqual(self.last_status()[1], STATUS_ERROR)
        self.assertIn("Pas de connexion Internet", self.last_status()[0])
        self.gateway.connectivity = Connectivity.API_UNREACHABLE
        self.page.on_check_connection()
        self.assertEqual(self.last_status()[1], STATUS_WARNING)
        self.assertEqual(self.gateway.chats, [])                                    # une vérification n'envoie aucune question

    def test_une_verification_ne_bloque_pas_la_suite(self):
        self.page.on_check_connection()
        self.ask()
        self.assertEqual(self.messages()[-1], (MESSAGE_ASSISTANT, "Réponse de test"))


class AssistantRealViewTest(unittest.TestCase):
    """La vraie vue customtkinter (bibliothèque simulée) branchée sur la vraie application."""

    def test_la_vue_est_branchee_et_fonctionne(self):
        folder = tempfile.mkdtemp()
        module_name, class_name = INTERFACES["ctk"]
        with patch.dict(sys.modules, fake_gui_modules()):
            forget_gui_modules()
            ui = getattr(importlib.import_module(module_name), class_name)("Test")
            ui.dialogs = MagicMock(spec=Dialogs)
            ports = sqlite_ports(folder)
            build_application(ui, ports, folder, "Test").start()
            view = ui.assistant
            self.assertIsInstance(view, AssistantView)
            # réglages : la saisie est relue telle quelle, puis enregistrée dans assistant.json
            view.show_settings("https://a.example.com", "jeton-1234567890123", True, False)
            self.assertEqual(view.get_settings(), ("https://a.example.com", "jeton-1234567890123", True, False))
            view._listener.on_save_settings()
            self.assertEqual(ports.assistant_settings.load(),
                             AssistantSettings("https://a.example.com", "jeton-1234567890123", True, False))
            # périmètre : « Tous » d'abord ; le choix est conservé tant que le portefeuille existe
            view.show_scopes([ASSISTANT_ALL_WALLETS, "Principal"])
            view._scope.set("Principal")
            view.show_scopes([ASSISTANT_ALL_WALLETS, "Principal", "Autre"])
            self.assertEqual(view.get_scope(), "Principal")
            view.show_scopes([ASSISTANT_ALL_WALLETS])
            self.assertEqual(view.get_scope(), ASSISTANT_ALL_WALLETS)
            # conversation : un message d'accueil ne remplace pas les exemples, une vraie bulle oui
            view.show_quick_questions(["A ?", "B ?"])
            view.add_message(MESSAGE_INFO, "Bonjour")
            self.assertFalse(view._has_messages)
            view.add_message(MESSAGE_USER, "Question")
            self.assertTrue(view._has_messages)
            view.clear_conversation()
            self.assertFalse(view._has_messages)
            # saisie
            view._question.set("Combien ?")
            self.assertEqual(view.get_question(), "Combien ?")
            view.clear_question()
            self.assertEqual(view.get_question(), "")
            # appel en arrière-plan : ne lève rien et rend la main tout de suite (l'attente se fait via `after`)
            view.run_in_background(lambda: 1, lambda _r: None, lambda _e: None)
            view.set_busy(True)
            view.set_busy(False)
        forget_gui_modules()


if __name__ == "__main__":
    unittest.main()
