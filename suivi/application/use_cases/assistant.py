"""L'assistant budget : prépare la question (digest des portefeuilles), interroge l'API, garde les conversations.

L'adresse de l'API vient de l'environnement (port `AssistantEndpoint`) ; le jeton et les options sont dans les
réglages (base de données) ; les conversations sont enregistrées au fil de l'eau (port `ConversationStore`).
Aucun test de connexion n'est fait avant une question : si le réseau est coupé, l'appel échoue avec une explication,
et `connectivity()` permet à l'interface de savoir quand la connexion est revenue."""
from __future__ import annotations

from typing import Optional, Sequence
from urllib.parse import urlsplit

from ...domain.model.errors import DomainError
from ...domain.services.assistant_digest import build_digest
from ...domain.services.assistant_tools import TOOL_DECLARATIONS, describe_call, run_tool
from ...domain.services.network import is_local_host
from ..dto import (AssistantAnswer, AssistantRequest, AssistantSettings, ChatTurn, Connectivity, ConversationSummary,
                   StoredMessage, ToolCall)
from ..errors import AssistantError, StorageError
from ..ports.inbound import ChatWithAssistant, ManageWallets
from ..ports.outbound import (AssistantEndpoint, AssistantGateway, AssistantSettingsStore, Clock, ConversationStore,
                              LedgerRepository)

MAX_QUESTION = 1000        # limites de l'API
MAX_HISTORY, MAX_TURN = 10, 2000
MAX_ROUNDS = 5             # tours d'outils au plus par question (l'API en impose aussi une limite : 3 par défaut)
MAX_CALLS_PER_ROUND = 4    # limite de l'API
MAX_CONVERSATIONS = 50     # conversations proposées dans la liste
TITLE_LENGTH = 60

NOT_CONFIGURED = "Saisissez d'abord le jeton de cet appareil pour utiliser l'assistant."
NO_URL = ("L'adresse de l'assistant n'est pas définie. Renseignez {variable} dans le fichier .env (voir .env.example), "
          "par exemple https://mon-assistant.example.com, puis relancez MyBudget.")
BAD_URL = "L'adresse de l'assistant ({variable}) doit ressembler à https://mon-assistant.example.com."
INSECURE_URL = ("L'adresse de l'assistant ({variable}) doit commencer par https:// : vos données financières seraient "
                "envoyées en clair. (http:// n'est accepté que pour un assistant sur ce poste ou le réseau local.)")


class AssistantUseCase(ChatWithAssistant):
    def __init__(self, store: AssistantSettingsStore, gateway: AssistantGateway, wallets: ManageWallets,
                 ledgers: LedgerRepository, clock: Clock, endpoint: AssistantEndpoint, conversations: ConversationStore):
        self._store = store
        self._gateway = gateway
        self._wallets = wallets
        self._ledgers = ledgers
        self._clock = clock
        self._endpoint = endpoint
        self._conversations = conversations

    # ---- réglages ---------------------------------------------------------------------------------------------
    @property
    def url_variable(self) -> str:
        return self._endpoint.variable

    def settings(self) -> AssistantSettings:
        stored = self._store.load()
        return AssistantSettings(self._endpoint.url(), stored.token, stored.send_labels, stored.use_tools)

    def save_settings(self, token: str, send_labels: bool, use_tools: bool = True) -> None:
        token = token.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()                      # on colle parfois « Bearer … » : le mot est ajouté par nous
        if any(c.isspace() for c in token):
            raise DomainError("Le jeton ne doit pas contenir d'espace ni de retour à la ligne.")
        self._store.save(AssistantSettings("", token, bool(send_labels), bool(use_tools)))

    def _checked_url(self) -> str:
        """L'adresse de l'environnement, si elle est utilisable ; sinon une AssistantError qui dit quoi corriger."""
        variable, url = self._endpoint.variable, self._endpoint.url()
        if not url:
            raise AssistantError("config", NO_URL.format(variable=variable))
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise AssistantError("config", BAD_URL.format(variable=variable))
        if parts.scheme == "http" and not is_local_host(parts.hostname):
            raise AssistantError("config", INSECURE_URL.format(variable=variable))
        return url

    # ---- poser une question --------------------------------------------------------------------------------------
    def prepare(self, question: str, history: Sequence[ChatTurn], wallet: Optional[str]) -> AssistantRequest:
        question = question.strip()
        if not question:
            raise DomainError("Écrivez une question.")
        if len(question) > MAX_QUESTION:
            raise DomainError(f"Question trop longue : {len(question)} caractères, {MAX_QUESTION} au maximum.")
        settings = self._store.load()
        if not settings.token:
            raise AssistantError("not_configured", NOT_CONFIGURED)
        url = self._checked_url()
        ledgers = self._load_ledgers()
        if wallet is not None and wallet.casefold() not in {name.casefold() for name, _ledger in ledgers}:
            raise DomainError(f"Portefeuille inconnu ou illisible : « {wallet} ».")
        digest = build_digest(ledgers, self._clock.today(), wallet, settings.send_labels)
        turns = [{"role": t.role, "contenu": t.text.strip()[:MAX_TURN]} for t in history if t.text.strip()]
        payload = {"question": question, "format": "texte", "historique": turns[-MAX_HISTORY:], "contexte": digest}
        return AssistantRequest(url, settings.token, payload, tuple(ledgers), wallet, settings.send_labels,
                                settings.use_tools)

    def send(self, request: AssistantRequest) -> AssistantAnswer:
        return self._ask_with_tools(request)

    def config_problem(self) -> str:
        try:
            self._checked_url()
        except AssistantError as error:
            return error.message
        return ""

    def connectivity(self) -> Connectivity:
        try:
            return self._gateway.probe(self._checked_url())
        except AssistantError:
            return Connectivity.API_UNREACHABLE         # pas d'adresse utilisable : rien à joindre

    def _ask_with_tools(self, request: AssistantRequest) -> AssistantAnswer:
        """Pose la question ; tant que l'assistant demande des outils, les exécute EN LOCAL sur le cliché des portefeuilles
        et lui renvoie les résultats (l'API est sans état : on lui renvoie la requête avec une étape de plus)."""
        payload = dict(request.payload)
        if request.use_tools:
            payload["outils"] = TOOL_DECLARATIONS
            payload["etapes"] = []
        consulted: list[str] = []
        for _round in range(MAX_ROUNDS + 1):
            answer = self._gateway.chat(request.url, request.token, payload)
            if not answer.calls:
                return AssistantAnswer(answer.text, answer.suggestions, answer.model, answer.cached,
                                       consulted=tuple(consulted))
            if not request.use_tools:
                raise AssistantError("server", "L'assistant a demandé des outils alors qu'ils sont désactivés.")
            calls = answer.calls[:MAX_CALLS_PER_ROUND]
            results = [self._run(call, request) for call in calls]
            consulted += [describe_call(call.name, call.arguments) for call in calls]
            payload["etapes"] = payload["etapes"] + [{"appels": [_call_payload(c) for c in calls], "resultats": results}]
        raise AssistantError("server", "L'assistant n'a pas terminé sa réponse : trop d'étapes de consultation. "
                                       "Reformulez votre question avec une période plus précise.")

    @staticmethod
    def _run(call: ToolCall, request: AssistantRequest) -> dict:
        result = {"nom": call.name, "contenu": run_tool(call.name, call.arguments, request.snapshot, request.scope,
                                                         request.send_labels)}
        if call.id:
            result["id"] = call.id
        return result

    # ---- conversations enregistrées ---------------------------------------------------------------------------
    def conversations(self) -> list[ConversationSummary]:
        return self._conversations.summaries(MAX_CONVERSATIONS)

    def open_conversation(self, conversation_id: int) -> list[StoredMessage]:
        return self._conversations.messages(conversation_id)

    def record_exchange(self, conversation_id: Optional[int], question: str, answer: AssistantAnswer) -> int:
        question = question.strip()
        messages = [StoredMessage("user", question)]
        if answer.consulted:
            messages.append(StoredMessage("tools", "Données consultées : " + " · ".join(answer.consulted)))
        meta = " · ".join(part for part in (answer.model, "depuis le cache" if answer.cached else "") if part)
        messages.append(StoredMessage("assistant", answer.text, meta))
        return self._conversations.append(conversation_id, _title(question), messages)

    def delete_conversation(self, conversation_id: int) -> None:
        self._conversations.delete(conversation_id)

    def _load_ledgers(self):
        """(nom, livre) de chaque portefeuille lisible ; un portefeuille illisible est simplement ignoré."""
        loaded = []
        for summary in self._wallets.summaries():
            if summary.balance is None:
                continue
            try:
                loaded.append((summary.name, self._ledgers.load(summary.location)))
            except StorageError:
                continue
        return loaded


def _call_payload(call: ToolCall) -> dict:
    """L'appel tel que l'API l'a demandé (id et signature recopiés à l'identique, sans champ vide)."""
    payload = {"nom": call.name, "arguments": call.arguments}
    if call.id:
        payload["id"] = call.id
    if call.signature:
        payload["signature"] = call.signature
    return payload


def _title(question: str) -> str:
    """Le titre d'une conversation : sa première question, sur une ligne et raccourcie."""
    line = " ".join(question.split())
    return line if len(line) <= TITLE_LENGTH else line[:TITLE_LENGTH - 1].rstrip() + "…"
