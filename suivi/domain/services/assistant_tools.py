"""Les outils de lecture que l'assistant peut demander : consulter l'historique à la demande, sans tout envoyer.

Python pur, en LECTURE SEULE sur des livres de comptes déjà chargés. L'API de l'assistant (Gemini) demande un outil par son
nom et ses arguments ; l'application l'exécute ICI, sur ses propres données, et ne renvoie que le petit résultat demandé.

  periode_disponible()                                  quelles dates existent ?
  resume_mensuel(mois)                                  totaux et dépenses par catégorie d'un mois, avec les budgets
  transactions(debut, fin, [categorie], [limite])       les opérations d'une période (50 au plus)

Un outil ne lève jamais d'exception : en cas de souci (mois inconnu, date invalide…) il renvoie {"erreur": "..."} que
l'assistant explique à l'utilisateur. Les conventions sont celles du digest (`assistant_digest`) : les transferts entre
portefeuilles ne sont pas des dépenses, leurs frais sont comptés à part. Les libellés ne sont inclus que si l'utilisateur
l'a autorisé. Tout résultat tient sous la limite de taille de l'API.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import re
import unicodedata
from collections import defaultdict
from typing import Callable, Optional, Sequence

from ..model.ledger import Ledger
from ..model.transaction import Kind
from .assistant_digest import classify, cut, NAME_LENGTH, LABEL_LENGTH

DEFAULT_LINES, MAX_LINES = 30, 50
MAX_RESULT_CHARS = 18_000          # l'API en accepte 20 000 par résultat
MAX_CATEGORIES = 30
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# Déclarations au format attendu par l'API (champs `outils` de POST /chat). Les descriptions guident Gemini.
TOOL_DECLARATIONS: list[dict] = [
    {"nom": "periode_disponible",
     "description": "Première et dernière date des données, nombre de transactions et portefeuilles. À consulter avant "
                    "d'affirmer qu'une période existe ou non."},
    {"nom": "resume_mensuel",
     "description": "Résumé d'un mois : total des dépenses et des versements, dépenses par catégorie (avec le budget du "
                    "mois quand il existe), plus grosses dépenses, frais de transfert. Pour analyser un mois précis.",
     "parametres": {"mois": {"type": "string", "description": "Mois au format AAAA-MM, ex. 2026-05"}},
     "obligatoires": ["mois"]},
    {"nom": "transactions",
     "description": "Transactions d'une période (50 au plus, les plus récentes d'abord), avec les totaux. Pour le détail "
                    "d'une période ou d'une catégorie.",
     "parametres": {"debut": {"type": "string", "description": "Date de début AAAA-MM-JJ"},
                    "fin": {"type": "string", "description": "Date de fin AAAA-MM-JJ (incluse)"},
                    "categorie": {"type": "string", "description": "Filtrer sur une catégorie (facultatif)"},
                    "limite": {"type": "integer", "description": "Nombre maximal de lignes (50 au plus, 30 par défaut)"}},
     "obligatoires": ["debut", "fin"]},
]

Wallets = Sequence[tuple[str, Ledger]]


class _ToolError(Exception):
    """Une demande qu'on ne peut pas satisfaire : le message est renvoyé à l'assistant (en français)."""


def fold(text: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def run_tool(name: str, arguments: dict, wallets: Wallets, scope: Optional[str] = None,
             send_labels: bool = False) -> dict:
    """Exécute un outil. `scope` : un seul portefeuille (son nom) ou None pour tous. Ne lève jamais d'exception."""
    handler = _HANDLERS.get(name)
    if handler is None:
        return {"erreur": f"Outil inconnu : « {cut(str(name), 40)} »."}
    chosen = [(n, ledger) for n, ledger in wallets if scope is None or n.casefold() == scope.casefold()]
    try:
        return _fit(handler(chosen, arguments if isinstance(arguments, dict) else {}, send_labels))
    except _ToolError as error:
        return {"erreur": str(error)}
    except Exception:  # noqa: BLE001  (un outil ne doit jamais faire échouer la question)
        return {"erreur": "L'outil a échoué : réessayez avec une autre demande."}


def describe_call(name: str, arguments: dict) -> str:
    """Phrase lisible pour l'utilisateur : « résumé de 2026-05 »."""
    arguments = arguments if isinstance(arguments, dict) else {}
    if name == "periode_disponible":
        return "période des données disponibles"
    if name == "resume_mensuel":
        return f"résumé de {cut(str(arguments.get('mois', '?')), 10)}"
    if name == "transactions":
        label = f"transactions du {cut(str(arguments.get('debut', '?')), 10)} au {cut(str(arguments.get('fin', '?')), 10)}"
        return label + (f" ({cut(str(arguments['categorie']), 30)})" if arguments.get("categorie") else "")
    return cut(str(name), 40)


# ---- outils -----------------------------------------------------------------------------------------------------
def _periode_disponible(wallets: Wallets, _arguments: dict, _labels: bool) -> dict:
    days = [t.date for _name, ledger in wallets for t in ledger.transactions]
    if not days:
        raise _ToolError("Aucune transaction enregistrée.")
    return {"premiere_date": min(days).isoformat(), "derniere_date": max(days).isoformat(),
            "nombre_transactions": len(days), "portefeuilles": [cut(n, NAME_LENGTH) for n, _ledger in wallets]}


def _resume_mensuel(wallets: Wallets, arguments: dict, send_labels: bool) -> dict:
    month = str(arguments.get("mois", "")).strip()
    if not _MONTH.match(month):
        raise _ToolError("Mois invalide : le format attendu est AAAA-MM (ex. 2026-05).")
    year, number = int(month[:4]), int(month[5:])
    rows = [(name, t) for name, ledger in wallets for t in ledger.transactions if f"{t.date:%Y-%m}" == month]
    if not rows:
        raise _ToolError(f"Aucune transaction en {month}. Consultez periode_disponible pour connaître les dates existantes.")
    spent: dict[str, int] = defaultdict(int)
    deposits = fees = 0
    expenses = []
    for name, t in rows:
        kind = classify(t)
        if kind == "depense":
            spent[t.category] += t.amount
            expenses.append(t)
        elif kind == "versement":
            deposits += t.amount
        elif kind == "frais_transfert":
            fees += t.amount
    days = calendar.monthrange(year, number)[1]
    budgets: dict[str, int] = defaultdict(int)
    for _name, ledger in wallets:
        for category, daily in ledger.budgets.items():
            budgets[category] += daily * days
    categories = []
    for category, amount in sorted(spent.items(), key=lambda item: -item[1])[:MAX_CATEGORIES]:
        entry = {"categorie": cut(category, NAME_LENGTH), "depenses": amount}
        if budgets.get(category):
            entry["budget"] = budgets[category]
        categories.append(entry)
    biggest = sorted(expenses, key=lambda t: (-t.amount, t.date))[:3]
    return {"mois": month, "nombre_transactions": len(rows), "total_depenses": sum(spent.values()),
            "total_versements": deposits, "frais_transfert": fees, "par_categorie": categories,
            "plus_grosses_depenses": [_line(None, t, send_labels, with_wallet=False) for t in biggest]}


def _transactions(wallets: Wallets, arguments: dict, send_labels: bool) -> dict:
    start, end = _date(arguments.get("debut"), "debut"), _date(arguments.get("fin"), "fin")
    if start > end:
        raise _ToolError("La date de début doit être avant la date de fin.")
    category = str(arguments.get("categorie") or "").strip()
    known = sorted({t.category for _n, ledger in wallets for t in ledger.transactions if t.category})
    if category and fold(category) not in {fold(c) for c in known}:
        raise _ToolError(f"Catégorie inconnue « {cut(category, 40)} ». Catégories existantes : "
                         + ", ".join(cut(c, 40) for c in known[:MAX_CATEGORIES]) + ".")
    try:
        limit = min(max(int(arguments.get("limite") or DEFAULT_LINES), 1), MAX_LINES)
    except (TypeError, ValueError):
        raise _ToolError("limite invalide : un nombre entier est attendu.") from None
    rows = [(name, t) for name, ledger in wallets for t in ledger.transactions
            if start <= t.date <= end and (not category or fold(t.category) == fold(category))]
    rows.sort(key=lambda row: row[1].date, reverse=True)
    total_spent = sum(t.amount for _n, t in rows if classify(t) == "depense")
    total_deposits = sum(t.amount for _n, t in rows if classify(t) == "versement")
    return {"debut": start.isoformat(), "fin": end.isoformat(), "nombre": len(rows), "total_depenses": total_spent,
            "total_versements": total_deposits, "tronque": len(rows) > limit,
            "lignes": [_line(name, t, send_labels) for name, t in rows[:limit]]}


_HANDLERS: dict[str, Callable[[Wallets, dict, bool], dict]] = {
    "periode_disponible": _periode_disponible, "resume_mensuel": _resume_mensuel, "transactions": _transactions}


# ---- aides ------------------------------------------------------------------------------------------------------
def _date(value: object, name: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value).strip())
    except ValueError:
        raise _ToolError(f"Date invalide pour « {name} » : le format attendu est AAAA-MM-JJ.") from None


def _line(wallet: Optional[str], t, send_labels: bool, with_wallet: bool = True) -> dict:
    line = {"date": t.date.isoformat(), "type": classify(t), "montant": t.amount,
            "categorie": cut(t.category, NAME_LENGTH) or None}
    if with_wallet and wallet is not None:
        line["portefeuille"] = cut(wallet, NAME_LENGTH)
    if send_labels and t.label.strip():
        line["libelle"] = cut(t.label, LABEL_LENGTH)
    return line


def _fit(result: dict) -> dict:
    """Garde le résultat sous la limite de l'API : on retire des lignes de la fin, et on le signale."""
    for key in ("lignes", "par_categorie", "plus_grosses_depenses"):
        while len(json.dumps(result, ensure_ascii=False)) > MAX_RESULT_CHARS and result.get(key):
            result[key].pop()
            result["tronque"] = True
    return result
