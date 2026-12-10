"""Le « digest » envoyé à l'assistant : un résumé chiffré des portefeuilles, construit à partir des livres de comptes.

Python pur. Le format est celui attendu par l'API de l'assistant (`ContexteFinancier`) : soldes, budgets du mois, dépenses
par mois et par catégorie (12 derniers mois), transactions récentes, frais de transfert. On n'envoie que le strict
nécessaire : jamais le détail complet de l'historique, et les libellés des transactions seulement si on le demande.

Conventions :
  - budget du mois = budget par jour de la catégorie × nombre de jours du mois ; consommé = dépenses du mois ;
  - les transferts entre portefeuilles ne sont pas des dépenses (ils n'entrent ni dans le consommé ni dans les dépenses
    par catégorie) ; leurs frais sont comptés à part (`frais_transfert_total`, mois en cours) ;
  - les textes sont raccourcis aux longueurs que l'API accepte (80 caractères, 120 pour un libellé).
"""
from __future__ import annotations

import calendar
import datetime as dt
from collections import defaultdict
from typing import Optional, Sequence

from ..model.ledger import Ledger
from ..model.transaction import Kind, Transaction
from .transaction_ops import FEE_PREFIX, TRANSFER_IN_PREFIX, TRANSFER_OUT_PREFIX

MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre")
ALL_WALLETS = "Tous"
MONTHS_ANALYSED = 12      # les agrégats (mois × catégorie) sont petits : un an entier suffit aux comparaisons
MAX_BUDGETS, MAX_MONTHLY_EXPENSES, MAX_RECENT = 60, 200, 30
NAME_LENGTH, LABEL_LENGTH = 80, 120


def cut(text: str, length: int) -> str:
    return " ".join(text.split())[:length].strip()


def classify(t: Transaction) -> str:
    """depense / versement / transfert / frais_transfert."""
    if t.kind is Kind.EXPENSE and t.label.startswith(FEE_PREFIX):
        return "frais_transfert"
    if t.label.startswith((TRANSFER_OUT_PREFIX, TRANSFER_IN_PREFIX)):
        return "transfert"
    return "depense" if t.kind is Kind.EXPENSE else "versement"


def _shift(month: dt.date, delta: int) -> dt.date:
    index = month.year * 12 + month.month - 1 + delta
    return dt.date(index // 12, index % 12 + 1, 1)


def build_digest(wallets: Sequence[tuple[str, Ledger]], today: dt.date, scope: Optional[str] = None,
                 send_labels: bool = False, currency: str = "Ar") -> dict:
    """`wallets` : (nom, livre) de chaque portefeuille ; `scope` : le nom d'un portefeuille, ou None pour tous."""
    chosen = [(name, ledger) for name, ledger in wallets if scope is None or name.casefold() == scope.casefold()]
    current = today.replace(day=1)
    months = {f"{_shift(current, -k):%Y-%m}" for k in range(MONTHS_ANALYSED)}
    this_month = f"{current:%Y-%m}"

    spent_by_month: dict[tuple[str, str], int] = defaultdict(int)       # (mois, catégorie) -> dépenses
    consumed: dict[tuple[str, str], int] = defaultdict(int)             # (portefeuille, catégorie) -> ce mois-ci
    transfer_fees = 0
    recent: list[tuple[dt.date, int, int, str, Transaction]] = []
    for order, (name, ledger) in enumerate(chosen):
        for index, t in enumerate(ledger.transactions):
            kind, month = classify(t), f"{t.date:%Y-%m}"
            if kind == "depense" and month in months:
                spent_by_month[(month, t.category)] += t.amount
            if month == this_month:
                if kind == "depense":
                    consumed[(name, t.category)] += t.amount
                elif kind == "frais_transfert":
                    transfer_fees += t.amount
            recent.append((t.date, order, index, name, t))

    days = calendar.monthrange(current.year, current.month)[1]
    budgets = []
    for name, ledger in chosen:
        for category, daily in ledger.budgets.items():
            defined = daily * days
            budgets.append({"portefeuille": cut(name, NAME_LENGTH), "categorie": cut(category, NAME_LENGTH),
                            "periode": "mensuelle", "montant_defini": defined,
                            "montant_consomme": consumed.get((name, category), 0)})
    budgets.sort(key=lambda b: b["montant_defini"] - b["montant_consomme"])        # les plus serrés d'abord

    expenses = [{"mois": month, "categorie": cut(category, NAME_LENGTH), "montant": amount}
                for (month, category), amount in spent_by_month.items() if amount > 0]
    expenses.sort(key=lambda e: (e["mois"], -e["montant"]))

    recent.sort(key=lambda r: (r[0], r[1], r[2]), reverse=True)
    transactions = []
    for day, _order, _index, name, t in recent[:MAX_RECENT]:
        item = {"date": day.isoformat(), "type": classify(t), "montant": t.amount,
                "categorie": cut(t.category, NAME_LENGTH) or None, "portefeuille": cut(name, NAME_LENGTH)}
        if send_labels and t.label.strip():
            item["libelle"] = cut(t.label, LABEL_LENGTH)
        transactions.append(item)

    return {
        "date_du_jour": today.isoformat(),
        "devise": currency,
        "portefeuille_selectionne": cut(chosen[0][0], NAME_LENGTH) if scope is not None and chosen else ALL_WALLETS,
        "periode_analysee": f"{MONTHS[current.month - 1]} {current.year}",
        "portefeuilles": [{"nom": cut(name, NAME_LENGTH),
                           "solde": ledger.initial_balance + sum(t.signed_amount for t in ledger.transactions)}
                          for name, ledger in chosen][:20],
        "budgets": budgets[:MAX_BUDGETS],
        "depenses_par_categorie": expenses[-MAX_MONTHLY_EXPENSES:],
        "transactions_recentes": transactions,
        "frais_transfert_total": transfer_fees,
    }
