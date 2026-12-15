"""Lecture d'un fichier `.env` (lignes `NOM=valeur`) dans les variables d'environnement, sans bibliothèque externe.

Règles : lignes vides et lignes commençant par `#` ignorées ; `export NOM=valeur` accepté ; valeur entre guillemets
simples ou doubles (retirés) ; commentaire en fin de ligne (` # …`) ignoré pour une valeur sans guillemets ; encodage UTF-8
(BOM toléré). Une variable déjà définie dans l'environnement n'est JAMAIS écrasée : le système a le dernier mot.
Un fichier absent ou illisible est ignoré (le fichier est facultatif).
"""
from __future__ import annotations

import os
from typing import MutableMapping, Optional


def parse_dotenv(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        name, separator, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not separator or not name or not name.replace("_", "").isalnum() or name[0].isdigit():
            continue                                         # ligne mal formée : ignorée
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].rstrip()
        values[name] = value
    return values


def load_dotenv(path: str, environ: Optional[MutableMapping[str, str]] = None) -> list[str]:
    """Charge `path` dans `environ` (os.environ par défaut) ; retourne les noms réellement ajoutés."""
    target = os.environ if environ is None else environ
    try:
        with open(path, encoding="utf-8") as handle:
            values = parse_dotenv(handle.read())
    except (OSError, UnicodeDecodeError):
        return []
    added = [name for name in values if name not in target]
    for name in added:
        target[name] = values[name]
    return added
