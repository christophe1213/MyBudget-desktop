"""L'assistant budget : prépare la question (digest des portefeuilles), vérifie la connexion, interroge l'API."""
from __future__ import annotations

from typing import Optional, Sequence
from urllib.parse import urlsplit

from ...domain.model.errors import DomainError
from ...domain.services.assistant_digest import build_digest
from ...domain.services.assistant_tools import TOOL_DECLARATIONS, describe_call, run_tool
from ...domain.services.network import is_local_host
from ..dto import (AssistantAnswer, AssistantRequest, AssistantSettings, ChatTurn, ConnectionReport, Connectivity,
                   ToolCall)
from ..errors import AssistantError, StorageError
from ..ports.inbound import ChatWithAssistant, ManageWallets
from ..ports.outbound import AssistantGateway, AssistantSettingsStore, Clock, LedgerRepository

MAX_QUESTION = 1000        # limites de l'API
MAX_HISTORY, MAX_TURN = 10, 2000
MAX_ROUNDS = 5             # tours d'outils au plus par question (l'API en impose aussi une limite : 3 par défaut)
MAX_CALLS_PER_ROUND = 4    # limite de l'API

NOT_CONFIGURED = "Renseignez d'abord l'adresse de l'assistant et le jeton dans les réglages."
OFFLINE = ("Pas de connexion Internet. Vérifiez votre réseau (Wi-Fi ou données mobiles) puis réessayez : "
           "aucune question n'a été envoyée.")
UNREACHABLE = ("Votre connexion Internet fonctionne, mais l'assistant est injoignable : serveur arrêté ou en veille, "
               "ou adresse incorrecte. Vérifiez l'adresse dans les réglages, ou réessayez dans un instant.")
UNREACHABLE_LOCAL = ("L'assistant est injoignable à cette adresse : le serveur est-il démarré ? Vérifiez l'adresse "
                     "dans les réglages.")


def unreachable_message(url: str) -> str:
    """Une adresse locale n'a rien à voir avec Internet : on ne prétend pas que « Internet fonctionne »."""
    host = urlsplit(url).hostname or ""
    return UNREACHABLE_LOCAL if is_local_host(host) else UNREACHABLE


class AssistantUseCase(ChatWithAssistant):
    def __init__(self, store: AssistantSettingsStore, gateway: AssistantGateway, wallets: ManageWallets,
                 ledgers: LedgerRepository, clock: Clock):
        self._store = store
        self._gateway = gateway
        self._wallets = wallets
        self._ledgers = ledgers
        self._clock = clock

    # ---- réglages ---------------------------------------------------------------------------------------------
    def settings(self) -> AssistantSettings:
        return self._store.load()

    def save_settings(self, url: str, token: str, send_labels: bool, use_tools: bool = True) -> None:
        url, token = url.strip().rstrip("/"), token.strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()                      # on colle parfois « Bearer … » : le mot est ajouté par nous
        if url:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise DomainError("Adresse invalide : elle doit ressembler à https://mon-assistant.example.com")
            if parts.scheme == "http" and not is_local_host(parts.hostname):
                raise DomainError("Utilisez une adresse en https:// : vos données financières seraient envoyées en "
                                  "clair. (http:// n'est accepté que pour un assistant sur ce poste ou le réseau local.)")
        if any(c.isspace() for c in token):
            raise DomainError("Le jeton ne doit pas contenir d'espace ni de retour à la ligne.")
        self._store.save(AssistantSettings(url, token, bool(send_labels), bool(use_tools)))

    # ---- poser une question --------------------------------------------------------------------------------------
    def prepare(self, question: str, history: Sequence[ChatTurn], wallet: Optional[str]) -> AssistantRequest:
        question = question.strip()
        if not question:
            raise DomainError("Écrivez une question.")
        if len(question) > MAX_QUESTION:
            raise DomainError(f"Question trop longue : {len(question)} caractères, {MAX_QUESTION} au maximum.")
        settings = self._store.load()
        if not settings.url or not settings.token:
            raise AssistantError("not_configured", NOT_CONFIGURED)
        ledgers = self._load_ledgers()
        if wallet is not None and wallet.casefold() not in {name.casefold() for name, _ledger in ledgers}:
            raise DomainError(f"Portefeuille inconnu ou illisible : « {wallet} ».")
        digest = build_digest(ledgers, self._clock.today(), wallet, settings.send_labels)
        turns = [{"role": t.role, "contenu": t.text.strip()[:MAX_TURN]} for t in history if t.text.strip()]
        payload = {"question": question, "format": "texte", "historique": turns[-MAX_HISTORY:], "contexte": digest}
        return AssistantRequest(settings.url, settings.token, payload, tuple(ledgers), wallet, settings.send_labels,
                                settings.use_tools)

    def send(self, request: AssistantRequest) -> AssistantAnswer:
        connectivity = self._gateway.probe(request.url)
        if connectivity is Connectivity.NO_INTERNET:
            raise AssistantError("offline", OFFLINE)
        if connectivity is Connectivity.API_UNREACHABLE:
            raise AssistantError("unreachable", unreachable_message(request.url))
        return self._ask_with_tools(request)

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

    def check(self) -> ConnectionReport:
        settings = self._store.load()
        if not settings.url:
            return ConnectionReport(Connectivity.API_UNREACHABLE, NOT_CONFIGURED)
        connectivity = self._gateway.probe(settings.url)
        if connectivity is Connectivity.NO_INTERNET:
            return ConnectionReport(connectivity, OFFLINE)
        if connectivity is Connectivity.API_UNREACHABLE:
            return ConnectionReport(connectivity, unreachable_message(settings.url))
        try:
            health = self._gateway.health(settings.url)
        except AssistantError as error:
            return ConnectionReport(connectivity, f"Connecté, mais {error.message[0].lower()}{error.message[1:]}")
        if not health.gemini_configured:
            return ConnectionReport(connectivity, "Connecté, mais la clé Gemini n'est pas configurée côté serveur.",
                                    health)
        if not health.tokens_configured:
            return ConnectionReport(connectivity, "Connecté, mais aucun jeton d'appareil n'est configuré côté serveur.",
                                    health)
        return ConnectionReport(connectivity, f"Connecté · modèle {health.model}", health)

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
