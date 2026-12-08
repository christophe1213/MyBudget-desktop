"""Règles réseau pures : une adresse est-elle « locale » (cet ordinateur ou le réseau privé) ?

Sert à deux décisions : une API locale (développement) n'a pas besoin d'Internet pour être jointe, et seule une API
locale peut être appelée en clair (http://) : tout le reste doit être en https://, des données financières circulent.
"""
from __future__ import annotations

import ipaddress


def is_local_host(host: str) -> bool:
    host = host.strip().strip("[]").lower()
    if host in ("localhost", "") or host.endswith(".localhost"):
        return host != ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False                    # un nom de domaine : ce n'est pas une adresse locale
    return address.is_loopback or address.is_private or address.is_link_local
