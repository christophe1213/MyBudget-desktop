"""Page « Assistant » de bout en bout, sans écran ni réseau : vue simulée (appels « en arrière-plan » exécutés sur
place), vraie application (bootstrap, cas d'usage, digest) et passerelle programmable."""
import importlib
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from suivi.adapters.driving.gui.contract.dto import (ASSISTANT_ALL_WALLETS, CONNECTION_CHECKING, CONNECTION_OFFLINE,
                                                     CONNECTION_ONLINE, MESSAGE_ASSISTANT, MESSAGE_ERROR, MESSAGE_INFO,
                                                     MESSAGE_TOOLS, MESSAGE_USER, ConversationEntry)
from suivi.adapters.driving.gui.contract.interfaces import AssistantView
from suivi.adapters.driving.gui.controllers.assistant import QUICK_QUESTIONS, RETRY_MS, WELCOME
from suivi.application.dto import AssistantAnswer, AssistantSettings, Connectivity, ToolCall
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
SHOWN_URL = URL + "   (variable MYBUDGET_ASSISTANT_URL)"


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
    view.get_settings.return_value = (settings.token, settings.send_labels, settings.use_tools)
    return ports, ui, view, build_application(ui, ports, "/export")


class AssistantFlowTest(unittest.TestCase):
    def setUp(self):
        self.ports, self.ui, self.view, self.app = build(AssistantSettings("", TOKEN, False))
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

    def connections(self):
        return [c.args for c in self.view.show_connection.call_args_list]

    # ---- affichage initial ---------------------------------------------------------------------------------
    def test_au_demarrage(self):
        ports, _ui, view, app = build(AssistantSettings("", TOKEN, False))
        app.start()
        view.show_settings.assert_called_once_with(SHOWN_URL, TOKEN, False, True)
        view.show_quick_questions.assert_called_once_with(QUICK_QUESTIONS)
        view.show_scopes.assert_called_with([ASSISTANT_ALL_WALLETS, "Principal", "Espèces"])
        view.show_token_prompt.assert_called_once_with(False, "")             # un jeton existe : pas d'écran d'accueil
        self.assertEqual([(c.args[0], c.args[1]) for c in view.add_message.call_args_list], [(MESSAGE_INFO, WELCOME)])
        view.show_conversations.assert_called_with([], None)
        self.assertEqual([c.args for c in view.show_connection.call_args_list], [(CONNECTION_ONLINE,)])
        self.assertEqual(ports.assistant.probes, [URL])                       # une seule vérification, au démarrage

    def test_sans_jeton_l_ecran_de_saisie_s_ouvre(self):
        _ports, _ui, view, app = build(AssistantSettings())
        app.start()
        view.show_token_prompt.assert_called_once_with(True, "")

    def test_adresse_absente_avertie_sans_sonder_ni_reessayer(self):
        ports, _ui, view, app = build(AssistantSettings())
        ports.assistant_endpoint.address = ""
        app.start()
        notice = view.show_token_prompt.call_args[0][1]
        self.assertIn("MYBUDGET_ASSISTANT_URL", notice)
        self.assertEqual(view.show_connection.call_args[0][0], CONNECTION_OFFLINE)
        view.call_later.assert_not_called()
        self.assertEqual(ports.assistant.probes, [])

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
        self.assertEqual(self.gateway.probes, [URL])                               # celle du démarrage, rien de plus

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
        return self.messages()[-1]

    def test_hors_ligne_bandeau_question_gardee_reconnexion_automatique(self):
        self.gateway.error = AssistantError("offline", "Pas de connexion Internet. Vérifiez votre réseau.")
        kind, text = self.failed("Une question ?")
        self.assertEqual(kind, MESSAGE_ERROR)
        self.assertIn("Pas de connexion", text)
        self.assertEqual(self.connections()[-1][0], CONNECTION_OFFLINE)
        self.view.set_question.assert_called_once_with("Une question ?")          # rien n'est perdu
        self.view.call_later.assert_called_once()
        self.assertEqual(self.view.call_later.call_args[0][0], RETRY_MS)
        self.assertEqual(self.view.set_busy.call_args_list[-1].args[0], False)

    def test_hors_ligne_on_n_envoie_rien(self):
        self.gateway.error = AssistantError("offline", "Pas de connexion.")
        self.ask("Une question ?")
        self.gateway.error = None
        self.ask("Une autre ?")
        self.assertEqual(len(self.gateway.chats), 1)                              # la seconde n'est pas partie

    def test_reconnexion_automatique(self):
        self.gateway.error = AssistantError("offline", "Pas de connexion.")
        self.ask()
        self.gateway.error = None
        self.gateway.connectivity = Connectivity.NO_INTERNET
        retry = self.view.call_later.call_args[0][1]
        retry()                                                                   # toujours coupé : on réessaiera
        self.assertEqual(self.view.call_later.call_count, 2)
        self.assertEqual(self.connections()[-1][0], CONNECTION_OFFLINE)
        self.assertIn("Pas de connexion Internet", self.connections()[-1][1])
        self.gateway.connectivity = Connectivity.ONLINE
        self.view.call_later.call_args[0][1]()                                    # le réseau est revenu
        self.assertEqual(self.connections()[-1], (CONNECTION_ONLINE,))
        self.assertEqual(self.view.call_later.call_count, 2)                      # plus de nouvelle tentative
        self.ask("Une question ?")
        self.assertEqual(self.messages()[-1], (MESSAGE_ASSISTANT, "Réponse de test"))

    def test_bouton_actualiser(self):
        self.gateway.error = AssistantError("unreachable", "L'assistant est injoignable.")
        self.ask()
        self.gateway.error = None
        self.gateway.connectivity = Connectivity.API_UNREACHABLE
        self.page.on_refresh_connection()
        states = [c[0] for c in self.connections()]
        self.assertEqual(states[-2:], [CONNECTION_CHECKING, CONNECTION_OFFLINE])
        self.assertIn("injoignable", self.connections()[-1][1])
        self.gateway.connectivity = Connectivity.ONLINE
        self.page.on_refresh_connection()
        self.assertEqual(self.connections()[-1], (CONNECTION_ONLINE,))
        self.ask("Une question ?")
        self.assertEqual(self.messages()[-1], (MESSAGE_ASSISTANT, "Réponse de test"))

    def test_delai_depasse_passe_aussi_hors_ligne(self):
        self.gateway.error = AssistantError("timeout", "Trop long.")
        self.failed()
        self.assertEqual(self.connections()[-1][0], CONNECTION_OFFLINE)

    def test_erreurs_de_l_api_sans_bandeau(self):
        cases = [("auth", "Jeton refusé."), ("quota", "Réessayez dans 30 s."), ("server", "Indisponible."),
                 ("config", "Clé manquante."), ("rejected", "Refusée.")]
        for code, message in cases:
            self.gateway.error = AssistantError(code, message, 30 if code == "quota" else None)
            self.assertEqual(self.failed(), (MESSAGE_ERROR, message), code)
        self.view.show_connection.assert_not_called()                             # le réseau, lui, fonctionne
        self.view.set_question.assert_not_called()

    def test_une_question_qui_echoue_n_entre_pas_dans_l_historique(self):
        self.gateway.error = AssistantError("quota", "Réessayez.", 5)
        self.ask("Échec ?")
        self.gateway.error = None
        self.ask("Réussite ?")
        self.assertEqual(self.gateway.chats[-1][2]["historique"], [])

    def test_sans_jeton_a_l_envoi_on_le_demande(self):
        self.ports.assistant_settings.settings = AssistantSettings()
        self.ask()
        self.view.show_token_prompt.assert_called_once_with(True, "")
        self.assertEqual(self.messages(), [])                                      # ni question ni erreur affichées
        self.view.clear_question.assert_not_called()
        self.assertEqual(self.gateway.chats, [])

    def test_adresse_inutilisable_a_l_envoi(self):
        self.ports.assistant_endpoint.address = "http://assistant.example.com"
        self.ask()
        self.assertEqual(self.messages()[-1][0], MESSAGE_ERROR)
        self.assertIn("https://", self.messages()[-1][1])
        self.assertEqual(self.gateway.chats, [])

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
        self.assertEqual(self.view.set_busy.call_args_list[-1].args[0], False)

    # ---- conversations enregistrées ---------------------------------------------------------------------------
    def test_nouvelle_conversation(self):
        self.ask("Première ?")
        self.view.add_message.reset_mock()
        self.page.on_new_conversation()
        self.view.clear_conversation.assert_called_once()
        self.assertEqual(self.messages(), [(MESSAGE_INFO, WELCOME)])
        self.assertEqual(self.view.show_conversations.call_args[0][1], None)
        self.ask("Seconde ?")
        self.assertEqual(self.gateway.chats[-1][2]["historique"], [])
        self.assertEqual(len(self.ports.conversations.summaries(10)), 2)            # deux conversations distinctes

    def test_nouvelle_conversation_impossible_pendant_une_reponse(self):
        self.view.run_in_background.side_effect = lambda work, ok, err: None
        self.ask()
        self.page.on_new_conversation()
        self.view.clear_conversation.assert_not_called()

    def test_les_echanges_sont_enregistres_dans_une_seule_conversation(self):
        self.ask("Première ?")
        self.ask("Seconde ?")
        (summary,) = self.ports.conversations.summaries(10)
        self.assertEqual(summary.title, "Première ?")
        self.assertEqual([m.text for m in self.ports.conversations.messages(summary.id)],
                         ["Première ?", "Réponse de test", "Seconde ?", "Réponse de test"])
        entries, active = self.view.show_conversations.call_args[0]
        self.assertEqual((entries[0].id, entries[0].title, entries[0].when, active),
                         (summary.id, "Première ?", "Aujourd'hui", summary.id))

    def test_une_erreur_n_est_pas_enregistree(self):
        self.gateway.error = AssistantError("quota", "Réessayez.", 5)
        self.ask()
        self.assertEqual(self.ports.conversations.summaries(10), [])

    def test_les_donnees_consultees_sont_enregistrees(self):
        self.gateway.script = [self.asks_for(("periode_disponible", {})), AssistantAnswer("Voilà", (), "g", False)]
        self.ask()
        (summary,) = self.ports.conversations.summaries(10)
        self.assertEqual([m.kind for m in self.ports.conversations.messages(summary.id)], ["user", "tools", "assistant"])

    def test_echec_d_enregistrement_ne_perd_pas_la_reponse(self):
        def broken(*_args):
            raise StorageError("base verrouillée")
        self.ports.conversations.append = broken
        self.ask()
        kinds = [m[0] for m in self.messages()]
        self.assertEqual(kinds, [MESSAGE_USER, MESSAGE_ASSISTANT, MESSAGE_INFO])
        self.assertIn("pas pu être enregistré", self.messages()[-1][1])
        self.assertEqual(self.view.set_busy.call_args_list[-1].args[0], False)

    def test_rouvrir_une_conversation_reprend_ou_elle_s_etait_arretee(self):
        self.ask("Première ?")
        (summary,) = self.ports.conversations.summaries(10)
        self.page.on_new_conversation()
        self.view.add_message.reset_mock()
        self.page.on_open_conversation(summary.id)
        self.assertEqual(self.messages(), [(MESSAGE_USER, "Première ?"), (MESSAGE_ASSISTANT, "Réponse de test")])
        self.assertEqual(self.view.show_conversations.call_args[0][1], summary.id)
        self.ask("Suite ?")
        self.assertEqual(self.gateway.chats[-1][2]["historique"],
                         [{"role": "user", "contenu": "Première ?"}, {"role": "assistant", "contenu": "Réponse de test"}])
        self.assertEqual(len(self.ports.conversations.messages(summary.id)), 4)    # la suite va dans la même conversation

    def test_supprimer_une_conversation(self):
        self.ask("Première ?")
        (summary,) = self.ports.conversations.summaries(10)
        self.ui.dialogs.confirm.return_value = False
        self.page.on_delete_conversation(summary.id)
        self.assertEqual(len(self.ports.conversations.summaries(10)), 1)            # refusé : rien ne change
        self.ui.dialogs.confirm.return_value = True
        self.view.clear_conversation.reset_mock()
        self.page.on_delete_conversation(summary.id)
        self.assertEqual(self.ports.conversations.summaries(10), [])
        self.view.clear_conversation.assert_called_once()                           # c'était la conversation ouverte

    # ---- jeton et réglages --------------------------------------------------------------------------------------
    def test_saisie_du_jeton_avant_la_premiere_conversation(self):
        self.ports.assistant_settings.settings = AssistantSettings()
        self.view.get_token_input.return_value = "  Bearer nouveau-jeton-1234567890 "
        self.page.on_save_token()
        self.assertEqual(self.ports.assistant_settings.settings.token, "nouveau-jeton-1234567890")
        self.view.show_token_prompt.assert_called_with(False, "")
        self.ask()
        self.assertEqual(self.gateway.chats[0][1], "nouveau-jeton-1234567890")

    def test_jeton_vide_refuse(self):
        self.view.get_token_input.return_value = "   "
        self.page.on_save_token()
        self.ui.dialogs.warning.assert_called_once()
        self.assertEqual(self.ports.assistant_settings.settings.token, TOKEN)

    def test_jeton_garde_les_options(self):
        self.ports.assistant_settings.settings = AssistantSettings("", "", True, False)
        self.view.get_token_input.return_value = "abc-1234567890123456"
        self.page.on_save_token()
        self.assertEqual(self.ports.assistant_settings.settings, AssistantSettings("", "abc-1234567890123456", True, False))

    def test_enregistrer_les_reglages(self):
        self.view.get_settings.return_value = ("Bearer nouveau-jeton-1234567890", True, False)
        self.page.on_save_settings()
        self.assertEqual(self.ports.assistant_settings.settings,
                         AssistantSettings("", "nouveau-jeton-1234567890", True, False))
        self.view.show_settings.assert_called_with(SHOWN_URL, "nouveau-jeton-1234567890", True, False)
        self.ui.dialogs.info.assert_called_once()

    def test_reglages_refuses(self):
        self.view.get_settings.return_value = ("deux mots", False, True)
        self.page.on_save_settings()
        self.ui.dialogs.warning.assert_called_once()
        self.assertEqual(self.ports.assistant_settings.settings.token, TOKEN)       # rien n'a changé

    def test_plus_de_verification_de_connexion_a_la_demande(self):
        self.assertFalse(hasattr(self.page, "on_check_connection"))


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
            # réglages : la saisie est relue telle quelle, puis enregistrée dans la base (jamais dans un fichier)
            view.show_settings("https://a.example.com   (variable MYBUDGET_ASSISTANT_URL)", "jeton-1234567890123", True, False)
            self.assertEqual(view.get_settings(), ("jeton-1234567890123", True, False))
            view._listener.on_save_settings()
            self.assertEqual(ports.assistant_settings.load(), AssistantSettings("", "jeton-1234567890123", True, False))
            # écran du jeton, connexion, liste des conversations : tout s'affiche sans erreur
            view.show_token_prompt(True, "Adresse non définie")
            view._token_input.set("abc")
            self.assertEqual(view.get_token_input(), "abc")
            view.show_token_prompt(False)
            for state in (CONNECTION_CHECKING, CONNECTION_OFFLINE, CONNECTION_ONLINE):
                view.show_connection(state, "message")
            view.show_conversations([ConversationEntry(1, "Une question très très très longue à raccourcir", "Hier")], 1)
            view.show_conversations([], None)
            view.set_question("Reprise")
            self.assertEqual(view.get_question(), "Reprise")
            view.call_later(10, lambda: None)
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
