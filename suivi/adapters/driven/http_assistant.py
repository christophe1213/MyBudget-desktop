"""Client de l'API de l'assistant (FastAPI + Gemini) : POST /chat, GET /health, et test de connexion.

Uniquement la bibliothèque standard (urllib, socket). Le jeton part dans l'en-tête Authorization et nulle part ailleurs ;
les redirections ne sont JAMAIS suivies (une redirection pourrait emmener le jeton vers un autre serveur).

Test de connexion (`probe`), avant chaque question :
  1. on tente de joindre l'API (connexion TCP à son adresse) ;
  2. si elle ne répond pas, on teste Internet (quelques serveurs publics connus, sans DNS) pour dire POURQUOI :
     « pas d'Internet » ou « Internet fonctionne mais l'assistant est injoignable ».
Une API locale (localhost, réseau privé) n'a pas besoin d'Internet : on ne teste que l'API.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.request
from typing import Callable, Optional, Sequence
from urllib.parse import urlsplit

from ...application.dto import AssistantAnswer, AssistantHealth, Connectivity, ToolCall
from ...application.errors import AssistantError
from ...application.ports.outbound import AssistantGateway
from ...domain.services.network import is_local_host

CHAT_TIMEOUT = 45.0         # Gemini peut être lent, un serveur en veille aussi
HEALTH_TIMEOUT = 10.0
PROBE_TIMEOUT = 3.0
INTERNET_HOSTS = (("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443))   # des adresses IP : pas besoin de DNS

Connect = Callable[[tuple, float], "socket.socket"]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                    # la réponse 3xx remonte comme une erreur HTTP


class HttpAssistantGateway(AssistantGateway):
    def __init__(self, connect: Connect = socket.create_connection, chat_timeout: float = CHAT_TIMEOUT,
                 probe_timeout: float = PROBE_TIMEOUT, internet_hosts: Sequence[tuple] = INTERNET_HOSTS):
        self._connect = connect
        self._chat_timeout = chat_timeout
        self._probe_timeout = probe_timeout
        self._internet_hosts = tuple(internet_hosts)
        self._opener = urllib.request.build_opener(_NoRedirect)

    # ---- test de connexion --------------------------------------------------------------------------------------
    def probe(self, url: str) -> Connectivity:
        parts = urlsplit(url)
        host = parts.hostname or ""
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            return Connectivity.API_UNREACHABLE
        if self._reachable(host, port):
            return Connectivity.ONLINE
        if is_local_host(host):
            return Connectivity.API_UNREACHABLE
        online = any(self._reachable(h, p) for h, p in self._internet_hosts)
        return Connectivity.API_UNREACHABLE if online else Connectivity.NO_INTERNET

    def _reachable(self, host: str, port: int) -> bool:
        if not host:
            return False
        try:
            connection = self._connect((host, port), self._probe_timeout)
        except (OSError, ValueError):
            return False                # refus, délai dépassé, nom introuvable : l'adresse ne répond pas
        try:
            connection.close()
        except OSError:
            pass
        return True

    # ---- appels -------------------------------------------------------------------------------------------------
    def health(self, url: str) -> AssistantHealth:
        data = self._call(url, "/health", None, None, HEALTH_TIMEOUT)
        return AssistantHealth(model=str(data.get("modele", "")), gemini_configured=bool(data.get("gemini_configure")),
                               tokens_configured=bool(data.get("jetons_configures", True)))

    def chat(self, url: str, token: str, payload: dict) -> AssistantAnswer:
        data = self._call(url, "/chat", token, payload, self._chat_timeout)
        calls = self._tool_calls(data.get("appels_outils"))
        if calls:                                  # l'assistant demande des outils : pas encore de réponse
            return AssistantAnswer("", (), str(data.get("modele", "")), bool(data.get("en_cache")), calls)
        reply = data.get("reponse")
        if not isinstance(reply, str) or not reply.strip():
            raise AssistantError("server", "Réponse inattendue de l'assistant (elle est vide ou illisible).")
        suggestions = tuple(s.strip() for s in data.get("suggestions") or () if isinstance(s, str) and s.strip())[:3]
        return AssistantAnswer(reply.strip(), suggestions, str(data.get("modele", "")), bool(data.get("en_cache")))

    @staticmethod
    def _tool_calls(raw: object) -> tuple:
        """Les appels d'outils demandés ; les entrées mal formées sont ignorées. `id` et `signature` sont gardés tels
        quels : il faudra les renvoyer à l'identique."""
        if not isinstance(raw, list):
            return ()
        calls = []
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("nom"), str) and item["nom"]:
                text = lambda key: item[key] if isinstance(item.get(key), str) and item[key] else None  # noqa: E731
                calls.append(ToolCall(item["nom"], item["arguments"] if isinstance(item.get("arguments"), dict) else {},
                                      text("id"), text("signature")))
        return tuple(calls)

    def _call(self, url: str, path: str, token: Optional[str], payload: Optional[dict], timeout: float) -> dict:
        headers = {"Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(url.rstrip("/") + path, data=body, headers=headers,
                                         method="POST" if body is not None else "GET")
        try:
            with self._opener.open(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise self._http_error(error) from None
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise self._network_error(url, error) from None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise AssistantError("server", "Réponse inattendue de l'assistant (elle est illisible).") from None
        if not isinstance(data, dict):
            raise AssistantError("server", "Réponse inattendue de l'assistant.")
        return data

    # ---- erreurs ------------------------------------------------------------------------------------------------
    def _network_error(self, url: str, error: Exception) -> AssistantError:
        reason = getattr(error, "reason", error)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return AssistantError("timeout", "L'assistant met trop de temps à répondre (délai dépassé). Réessayez.")
        connectivity = self.probe(url)
        if connectivity is Connectivity.NO_INTERNET:
            return AssistantError("offline", "Pas de connexion Internet. Vérifiez votre réseau puis réessayez.")
        return AssistantError("unreachable", "L'assistant est injoignable. Vérifiez l'adresse dans les réglages, ou "
                                             "réessayez dans un instant.")

    @staticmethod
    def _http_error(error: urllib.error.HTTPError) -> AssistantError:
        code = error.code
        detail = _detail(error)
        if code in (401, 403):
            return AssistantError("auth", "Jeton refusé par l'assistant : vérifiez le jeton dans les réglages.")
        if code == 404:
            return AssistantError("not_found", "Adresse de l'assistant incorrecte (page introuvable). "
                                               "Vérifiez l'adresse dans les réglages.")
        if code == 422:
            return AssistantError("rejected", detail or "La question a été refusée par l'assistant.")
        if code == 429:
            try:
                wait = max(1, int(float(error.headers.get("Retry-After", "60"))))
            except (TypeError, ValueError):
                wait = 60
            return AssistantError("quota", f"L'assistant est très sollicité. Réessayez dans {wait} s.", wait)
        if code == 503:
            return AssistantError("config", "L'assistant n'est pas configuré côté serveur (clé Gemini absente).")
        if code == 504:
            return AssistantError("timeout", "L'assistant met trop de temps à répondre. Réessayez dans un instant.")
        if code >= 500 or 300 <= code < 400:
            return AssistantError("server", "L'assistant est momentanément indisponible. Réessayez plus tard.")
        return AssistantError("rejected", detail or f"Requête refusée par l'assistant (erreur {code}).")


def _detail(error: urllib.error.HTTPError) -> str:
    """Le message de l'API (`detail`), en texte : une chaîne, ou la liste des champs invalides d'une erreur 422."""
    try:
        detail = json.loads(error.read().decode("utf-8")).get("detail")
    except (ValueError, UnicodeDecodeError, AttributeError, OSError):
        return ""
    if isinstance(detail, str):
        return detail.strip()
    if isinstance(detail, list):
        fields = [".".join(str(p) for p in item.get("loc", ())[1:]) for item in detail if isinstance(item, dict)]
        fields = [f for f in fields if f]
        return "Données refusées par l'assistant (" + ", ".join(fields[:4]) + ")." if fields else \
            "Données refusées par l'assistant."
    return ""
