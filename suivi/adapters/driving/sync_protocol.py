"""Messages JSON échangés avec un appareil à travers le WebSocket (un message = un texte JSON).

    appareil -> PC   {"type": "hello", "deviceId": "...", "name": "..."}      l'appareil se présente (une fois, dès la connexion)
    appareil -> PC   {"type": "data", "payload": {...format « repere »...}}   envoie ses données au PC
    appareil -> PC   {"type": "request", "start": "AAAA-MM-JJ"}               demande les données du PC (date facultative)
    PC -> appareil   {"type": "data", "payload": {...}}                       envoie les données du PC
    PC -> appareil   {"type": "request", "start": "AAAA-MM-JJ"}               demande à l'appareil d'envoyer ses données
                                                                              (à partir de cette date, si l'appareil sait la lire)
    dans les deux sens {"type": "ack", "message": "..."} ou {"type": "error", "message": "..."}   réponse à un « data »

`hello` : `deviceId` est un identifiant propre à l'appareil, STABLE d'une connexion à l'autre (de 8 à 100 caractères :
lettres, chiffres, « . _ : - ») ; `name` est le nom à afficher (facultatif, 60 caractères au plus). Le PC s'en sert pour
reconnaître l'appareil, retenir sa dernière adresse IP et la date de sa dernière synchronisation. Ce n'est PAS un secret :
l'accès reste protégé par le jeton d'appairage. Un appareil qui n'envoie pas de `hello` fonctionne comme avant ; le PC
l'identifie alors par son adresse IP.

Le PC retient qu'un envoi a réussi quand l'appareil répond « ack » : un appareil qui reçoit des données doit donc
répondre « ack » (ou « error » s'il les refuse).
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Optional

KINDS = ("hello", "data", "request", "ack", "error")
RESERVED_PREFIX = "ip:"     # clés des appareils identifiés par leur seule adresse IP : un appareil ne peut pas les annoncer
_DEVICE_ID = re.compile(r"^[A-Za-z0-9._:\-]{8,100}$")


class MessageError(ValueError):
    """Message reçu illisible ou de type inconnu (le texte est destiné à l'utilisateur)."""


def data_message(payload: dict) -> str:
    return json.dumps({"type": "data", "payload": payload}, ensure_ascii=False)


def request_message(start: Optional[dt.date] = None) -> str:
    """Demande à l'appareil d'envoyer ses données (à partir de `start` ; sans date, tout l'historique)."""
    message: dict = {"type": "request"}
    if start is not None:
        message["start"] = start.isoformat()
    return json.dumps(message)


def ack_message(text: str) -> str:
    return json.dumps({"type": "ack", "message": text}, ensure_ascii=False)


def error_message(text: str) -> str:
    return json.dumps({"type": "error", "message": text}, ensure_ascii=False)


def parse(text: str) -> tuple[str, dict]:
    """(type, message complet) ; lève MessageError si le texte n'est pas un message valide."""
    try:
        message = json.loads(text)
    except ValueError:
        raise MessageError("Message illisible (JSON invalide).") from None
    if not isinstance(message, dict) or message.get("type") not in KINDS:
        raise MessageError("Type de message inconnu.")
    return message["type"], message


def device_info(message: dict) -> tuple[str, str]:
    """(identifiant, nom annoncé) d'un message « hello » ; lève MessageError si l'identifiant est absent ou invalide.
    Le nom est facultatif (un nom illisible est simplement ignoré) : le PC le nettoie avant de l'afficher."""
    key = message.get("deviceId")
    if not isinstance(key, str) or not _DEVICE_ID.match(key.strip()) or key.strip().startswith(RESERVED_PREFIX):
        raise MessageError("Identifiant d'appareil invalide (8 à 100 caractères : lettres, chiffres, . _ : -).")
    name = message.get("name")
    return key.strip(), name if isinstance(name, str) else ""
