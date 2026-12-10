"""Page « Assistant » : poser des questions sur son budget à l'assistant (API FastAPI + Gemini).

Le contrôleur ne connaît ni Tk ni le réseau : il prépare la question (rapide, ici), demande à la vue de lancer l'envoi
en arrière-plan (la page reste utilisable, rien ne se fige), puis affiche la réponse ou l'explication de l'échec.
Avant chaque question, le cas d'usage vérifie la connexion : pas d'Internet, assistant injoignable, jeton refusé,
trop de questions… chaque cas a son message, et la question n'est jamais envoyée dans le vide.
"""
from __future__ import annotations

from .....application.dto import AssistantAnswer, ChatTurn, Connectivity, ConnectionReport
from .....application.errors import AssistantError, StorageError
from .....application.ports.inbound import ChatWithAssistant, EventSource, ManageWallets
from ..contract.dto import (ASSISTANT_ALL_WALLETS, MESSAGE_ASSISTANT, MESSAGE_ERROR, MESSAGE_INFO, MESSAGE_TOOLS,
                            MESSAGE_USER, STATUS_ERROR, STATUS_NEUTRAL, STATUS_OK, STATUS_WARNING)
from ..contract.interfaces import AssistantListener, AssistantView, Dialogs
from .base import Controller

QUICK_QUESTIONS = (
    "Comment puis-je économiser ce mois-ci ?",
    "Quels budgets sont dépassés ou presque épuisés ?",
    "Mes dépenses augmentent-elles d'un mois à l'autre ?",
    "Mes frais de transfert sont-ils trop élevés ?",
    "Quel est le solde de mes portefeuilles ?",
)
WELCOME = ("Bonjour ! Posez une question sur vos soldes, vos budgets ou vos dépenses, ou choisissez un exemple "
           "ci-dessous.")
_FAILURE_LEVEL = {"offline": STATUS_ERROR, "unreachable": STATUS_ERROR, "auth": STATUS_WARNING,
                  "not_configured": STATUS_WARNING, "config": STATUS_WARNING, "not_found": STATUS_WARNING}


class AssistantController(Controller, AssistantListener):
    def __init__(self, events: EventSource, dialogs: Dialogs, view: AssistantView, assistant: ChatWithAssistant,
                 wallets: ManageWallets):
        super().__init__(events, dialogs)
        self._view = view
        self._assistant = assistant
        self._wallets = wallets
        self._history: list[ChatTurn] = []
        self._busy = False
        self._settings_shown = False
        view.set_listener(self)

    # ---- affichage -----------------------------------------------------------------------------------------
    def refresh(self) -> None:
        if not self._settings_shown:             # ne pas écraser une saisie en cours quand les données changent
            settings = self._assistant.settings()
            self._view.show_settings(settings.url, settings.token, settings.send_labels, settings.use_tools)
            self._view.show_quick_questions(QUICK_QUESTIONS)
            self._show_not_checked(settings.url, settings.token)
            self._view.add_message(MESSAGE_INFO, WELCOME)
            self._settings_shown = True
        self._view.show_scopes([ASSISTANT_ALL_WALLETS] + self._wallets.names())

    def reset(self) -> None:
        """Changer de portefeuille actif ne change rien à la conversation (elle porte sur tous les portefeuilles)."""

    def on_catalog_changed(self) -> None:
        self._view.show_scopes([ASSISTANT_ALL_WALLETS] + self._wallets.names())

    def _show_not_checked(self, url: str, token: str) -> None:
        if url and token:
            self._view.show_status("Connexion non vérifiée : elle l'est avant chaque question.", STATUS_NEUTRAL)
        else:
            self._view.show_status("Assistant non configuré : renseignez l'adresse et le jeton dans les réglages.",
                                   STATUS_WARNING)

    # ---- poser une question --------------------------------------------------------------------------------
    def on_send(self) -> None:
        self._ask(self._view.get_question())

    def on_pick_question(self, text: str) -> None:
        self._ask(text)

    def _ask(self, question: str) -> None:
        question = question.strip()
        if self._busy or not question:
            return
        scope = self._view.get_scope()
        with self.guard("Assistant"):
            try:
                request = self._assistant.prepare(question, list(self._history),
                                                  None if scope in ("", ASSISTANT_ALL_WALLETS) else scope)
            except AssistantError as error:
                self._failed(error)
                return
            self._view.add_message(MESSAGE_USER, question)
            self._view.clear_question()
            self._view.show_suggestions(())
            self._busy = True
            self._view.set_busy(True)
            self._view.show_status("Vérification de la connexion, puis envoi de la question…", STATUS_NEUTRAL)
            self._view.run_in_background(lambda: self._assistant.send(request),
                                         lambda answer: self._answered(question, answer), self._failed)

    def _answered(self, question: str, answer: AssistantAnswer) -> None:
        self._busy = False
        self._view.set_busy(False)
        if answer.consulted:                     # ce que l'assistant est allé chercher dans vos données, en clair
            self._view.add_message(MESSAGE_TOOLS, "Données consultées : " + " · ".join(answer.consulted))
        meta = f"{answer.model} · " if answer.model else ""
        self._view.add_message(MESSAGE_ASSISTANT, answer.text, meta + ("depuis le cache" if answer.cached else "réponse de l'assistant"))
        self._history += [ChatTurn("user", question), ChatTurn("assistant", answer.text)]
        self._history = self._history[-10:]
        self._view.show_suggestions(answer.suggestions)
        self._view.show_status("Connecté.", STATUS_OK)

    def _failed(self, error: Exception) -> None:
        """Une question n'a pas abouti : on l'explique, la saisie suivante reste possible."""
        self._busy = False
        self._view.set_busy(False)
        if isinstance(error, AssistantError):
            self._view.add_message(MESSAGE_ERROR, error.message)
            self._view.show_status(error.message, _FAILURE_LEVEL.get(error.code, STATUS_WARNING))
        elif isinstance(error, StorageError):
            self._view.add_message(MESSAGE_ERROR, f"Impossible de lire vos portefeuilles : {error}")
            self._view.show_status("Lecture des portefeuilles impossible.", STATUS_ERROR)
        else:
            self._view.add_message(MESSAGE_ERROR, "Une erreur inattendue est survenue. Réessayez dans un instant.")
            self._view.show_status("Erreur inattendue.", STATUS_ERROR)

    def on_new_conversation(self) -> None:
        if self._busy:
            return
        self._history.clear()
        self._view.clear_conversation()
        self._view.show_suggestions(())
        self._view.add_message(MESSAGE_INFO, WELCOME)

    # ---- réglages et test de connexion -----------------------------------------------------------------------
    def on_save_settings(self) -> None:
        url, token, send_labels, use_tools = self._view.get_settings()
        with self.guard("Réglages de l'assistant"):
            self._assistant.save_settings(url, token, send_labels, use_tools)
            saved = self._assistant.settings()                    # l'adresse et le jeton sont nettoyés à l'enregistrement
            self._view.show_settings(saved.url, saved.token, saved.send_labels, saved.use_tools)
            self._show_not_checked(saved.url, saved.token)
            self._dialogs.info("Assistant", "Réglages enregistrés.")

    def on_check_connection(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._view.show_status("Test de la connexion…", STATUS_NEUTRAL)
        self._view.run_in_background(self._assistant.check, self._checked, self._failed)

    def _checked(self, report: ConnectionReport) -> None:
        self._busy = False
        if report.connectivity is not Connectivity.ONLINE:
            level = STATUS_ERROR if report.connectivity is Connectivity.NO_INTERNET else STATUS_WARNING
        else:
            level = STATUS_OK if report.health and report.health.gemini_configured and report.health.tokens_configured \
                else STATUS_WARNING
        self._view.show_status(report.message, level)
