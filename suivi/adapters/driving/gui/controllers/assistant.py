"""Page « Assistant » : poser des questions sur son budget à l'assistant (API FastAPI + Gemini).

Le contrôleur ne connaît ni Tk ni le réseau : il prépare la question (rapide, ici), demande à la vue de lancer l'envoi
en arrière-plan (la page reste utilisable, rien ne se fige), puis affiche la réponse ou l'explication de l'échec.

Pas de test de connexion avant une question. La connexion est suivie ainsi :
  - au démarrage, on regarde une fois si l'assistant est joignable ;
  - hors ligne (ou si une question échoue faute de réseau), la vue montre « Pas de connexion » avec un bouton
    « Actualiser », et on revérifie toutes les quelques secondes : la connexion revient toute seule ;
  - en ligne, on ne sonde plus rien.
Avant la première question, le jeton est demandé puis enregistré en base ; les conversations sont enregistrées au fil
de l'eau et listées à côté de la conversation en cours.
"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from .....application.dto import AssistantAnswer, ChatTurn, Connectivity, ConversationSummary
from .....application.errors import AssistantError, StorageError
from .....application.ports.inbound import ChatWithAssistant, EventSource, ManageWallets
from ..contract.dto import (ASSISTANT_ALL_WALLETS, CONNECTION_CHECKING, CONNECTION_OFFLINE, CONNECTION_ONLINE,
                            MESSAGE_ASSISTANT, MESSAGE_ERROR, MESSAGE_INFO, MESSAGE_TOOLS, MESSAGE_USER,
                            ConversationEntry)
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
RETRY_MS = 5000                       # la connexion est revérifiée toutes les 5 s tant qu'on est hors ligne
HISTORY = 10                          # derniers messages renvoyés à l'assistant avec chaque question
NO_INTERNET = "Pas de connexion Internet. L'assistant se reconnectera dès que le réseau sera de retour."
API_UNREACHABLE = ("Internet fonctionne, mais l'assistant est injoignable (serveur arrêté ou en veille). "
                   "Nouvelle tentative automatique.")
_OFFLINE_CODES = {"offline", "unreachable", "timeout"}     # un échec qui veut dire « pas de connexion »
_MESSAGES = {Connectivity.NO_INTERNET: NO_INTERNET, Connectivity.API_UNREACHABLE: API_UNREACHABLE}


class AssistantController(Controller, AssistantListener):
    def __init__(self, events: EventSource, dialogs: Dialogs, view: AssistantView, assistant: ChatWithAssistant,
                 wallets: ManageWallets):
        super().__init__(events, dialogs)
        self._view = view
        self._assistant = assistant
        self._wallets = wallets
        self._history: list[ChatTurn] = []
        self._conversation_id: Optional[int] = None
        self._busy = False
        self._shown = False
        self._offline = False             # connexion perdue : on n'envoie rien tant qu'elle n'est pas revenue
        self._checking = False            # une vérification de la connexion est en cours
        self._retry_planned = False
        view.set_listener(self)

    # ---- affichage -----------------------------------------------------------------------------------------
    def refresh(self) -> None:
        if not self._shown:                      # ne pas écraser une saisie en cours quand les données changent
            self._shown = True
            with self.guard("Assistant"):
                settings = self._assistant.settings()
                self._show_settings(settings)
                self._view.show_quick_questions(QUICK_QUESTIONS)
                self._view.add_message(MESSAGE_INFO, WELCOME)
                self._show_token_prompt(bool(settings.token))
                self._show_conversations()
            self._check_connection()
        self._view.show_scopes([ASSISTANT_ALL_WALLETS] + self._wallets.names())

    def reset(self) -> None:
        """Changer de portefeuille actif ne change rien à la conversation (elle porte sur tous les portefeuilles)."""

    def on_catalog_changed(self) -> None:
        self._view.show_scopes([ASSISTANT_ALL_WALLETS] + self._wallets.names())

    def _show_settings(self, settings) -> None:
        """L'adresse n'est pas saisissable : le panneau l'affiche, avec le nom de la variable qui la définit."""
        variable = self._assistant.url_variable
        shown = f"{settings.url}   (variable {variable})" if settings.url else f"non définie : renseignez {variable} dans le fichier .env"
        self._view.show_settings(shown, settings.token, settings.send_labels, settings.use_tools)

    def _show_token_prompt(self, has_token: bool) -> None:
        self._view.show_token_prompt(not has_token, self._assistant.config_problem() if not has_token else "")

    # ---- connexion ------------------------------------------------------------------------------------------
    def on_refresh_connection(self) -> None:
        self._check_connection(manual=True)

    def _check_connection(self, manual: bool = False) -> None:
        if self._checking:
            return
        problem = self._assistant.config_problem()
        if problem:                                # adresse absente : inutile de sonder, il faut relancer l'application
            self._go_offline(problem, retry=False)
            return
        self._checking = True
        if self._offline or manual:
            self._view.show_connection(CONNECTION_CHECKING, "Vérification de la connexion…")
        self._view.run_in_background(self._assistant.connectivity, self._connectivity_known, self._connectivity_failed)

    def _connectivity_known(self, connectivity: Connectivity) -> None:
        self._checking = False
        if connectivity is Connectivity.ONLINE:
            self._offline = False
            self._view.show_connection(CONNECTION_ONLINE)
        else:
            self._go_offline(_MESSAGES.get(connectivity, API_UNREACHABLE))

    def _connectivity_failed(self, _error: Exception) -> None:
        self._checking = False
        self._go_offline(API_UNREACHABLE)

    def _go_offline(self, message: str, retry: bool = True) -> None:
        self._offline = True
        self._view.show_connection(CONNECTION_OFFLINE, message)
        if retry and not self._retry_planned:
            self._retry_planned = True
            self._view.call_later(RETRY_MS, self._retry)

    def _retry(self) -> None:
        self._retry_planned = False
        if self._offline:
            self._check_connection()

    # ---- poser une question --------------------------------------------------------------------------------
    def on_send(self) -> None:
        self._ask(self._view.get_question())

    def on_pick_question(self, text: str) -> None:
        self._ask(text)

    def _ask(self, question: str) -> None:
        question = question.strip()
        if self._busy or self._offline or not question:
            return
        scope = self._view.get_scope()
        with self.guard("Assistant"):
            try:
                request = self._assistant.prepare(question, list(self._history),
                                                  None if scope in ("", ASSISTANT_ALL_WALLETS) else scope)
            except AssistantError as error:
                if error.code == "not_configured":       # pas de jeton : on le demande
                    self._show_token_prompt(False)
                else:
                    self._view.add_message(MESSAGE_ERROR, error.message)
                return
            self._view.add_message(MESSAGE_USER, question)
            self._view.clear_question()
            self._view.show_suggestions(())
            self._busy = True
            self._view.set_busy(True)
            self._view.run_in_background(lambda: self._assistant.send(request),
                                         lambda answer: self._answered(question, answer),
                                         lambda error: self._failed(error, question))

    def _answered(self, question: str, answer: AssistantAnswer) -> None:
        self._busy = False
        self._view.set_busy(False)
        if answer.consulted:                     # ce que l'assistant est allé chercher dans vos données, en clair
            self._view.add_message(MESSAGE_TOOLS, "Données consultées : " + " · ".join(answer.consulted))
        meta = f"{answer.model} · " if answer.model else ""
        self._view.add_message(MESSAGE_ASSISTANT, answer.text,
                               meta + ("depuis le cache" if answer.cached else "réponse de l'assistant"))
        self._history = (self._history + [ChatTurn("user", question), ChatTurn("assistant", answer.text)])[-HISTORY:]
        self._view.show_suggestions(answer.suggestions)
        self._save(question, answer)

    def _save(self, question: str, answer: AssistantAnswer) -> None:
        """Enregistre l'échange : un échec d'écriture ne doit jamais faire perdre une réponse déjà affichée."""
        try:
            self._conversation_id = self._assistant.record_exchange(self._conversation_id, question, answer)
            self._show_conversations()
        except StorageError as error:
            self._view.add_message(MESSAGE_INFO, f"Cet échange n'a pas pu être enregistré : {error}")

    def _failed(self, error: Exception, question: str = "") -> None:
        """Une question n'a pas abouti : on l'explique, la saisie suivante reste possible."""
        self._busy = False
        self._view.set_busy(False)
        if isinstance(error, AssistantError):
            self._view.add_message(MESSAGE_ERROR, error.message)
            if error.code in _OFFLINE_CODES:         # le réseau a lâché : bandeau, question gardée, reconnexion auto
                if question:
                    self._view.set_question(question)
                self._go_offline(error.message)
        elif isinstance(error, StorageError):
            self._view.add_message(MESSAGE_ERROR, f"Impossible de lire vos portefeuilles : {error}")
        else:
            self._view.add_message(MESSAGE_ERROR, "Une erreur inattendue est survenue. Réessayez dans un instant.")

    # ---- conversations enregistrées -------------------------------------------------------------------------
    def on_new_conversation(self) -> None:
        if self._busy:
            return
        self._conversation_id = None
        self._history.clear()
        self._view.clear_conversation()
        self._view.show_suggestions(())
        self._view.add_message(MESSAGE_INFO, WELCOME)
        self._show_conversations()

    def on_open_conversation(self, conversation_id: int) -> None:
        if self._busy:
            return
        with self.guard("Assistant"):
            messages = self._assistant.open_conversation(conversation_id)
            self._conversation_id = conversation_id
            self._history = [ChatTurn(m.kind, m.text) for m in messages if m.kind in (MESSAGE_USER, MESSAGE_ASSISTANT)]
            self._history = self._history[-HISTORY:]
            self._view.clear_conversation()
            for message in messages:
                self._view.add_message(message.kind, message.text, message.meta)
            self._view.show_suggestions(())
            self._show_conversations()

    def on_delete_conversation(self, conversation_id: int) -> None:
        if self._busy or not self._dialogs.confirm("Assistant", "Supprimer cette conversation ? Cette action est "
                                                                "définitive."):
            return
        with self.guard("Assistant"):
            self._assistant.delete_conversation(conversation_id)
            if conversation_id == self._conversation_id:
                self.on_new_conversation()
            else:
                self._show_conversations()

    def _show_conversations(self) -> None:
        try:
            summaries = self._assistant.conversations()
        except StorageError:
            summaries = []                             # la liste est un confort : sans elle, l'assistant fonctionne
        today = dt.date.today()
        self._view.show_conversations([ConversationEntry(s.id, s.title, _when(s, today)) for s in summaries],
                                      self._conversation_id)

    # ---- jeton et réglages ----------------------------------------------------------------------------------
    def on_save_token(self) -> None:
        token = self._view.get_token_input()
        if not token.strip():
            self._dialogs.warning("Assistant", "Saisissez le jeton de cet appareil pour commencer.")
            return
        with self.guard("Assistant"):
            current = self._assistant.settings()
            self._assistant.save_settings(token, current.send_labels, current.use_tools)
            saved = self._assistant.settings()
            self._show_settings(saved)
            self._show_token_prompt(bool(saved.token))

    def on_save_settings(self) -> None:
        token, send_labels, use_tools = self._view.get_settings()
        with self.guard("Réglages de l'assistant"):
            self._assistant.save_settings(token, send_labels, use_tools)
            saved = self._assistant.settings()                    # le jeton est nettoyé à l'enregistrement
            self._show_settings(saved)
            self._show_token_prompt(bool(saved.token))
            self._dialogs.info("Assistant", "Réglages enregistrés.")


def _when(summary: ConversationSummary, today: dt.date) -> str:
    day = summary.updated_at.date()
    if day == today:
        return "Aujourd'hui"
    if day == today - dt.timedelta(days=1):
        return "Hier"
    return day.strftime("%d/%m/%Y")
