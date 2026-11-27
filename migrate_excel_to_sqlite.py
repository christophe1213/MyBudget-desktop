"""Copie les anciennes données (portefeuilles.txt + classeurs Excel + journal .txt) vers la base repere.db.

    python migrate_excel_to_sqlite.py

Ne supprime rien et peut être relancé : un portefeuille déjà copié (même nom) est ignoré.
Cette copie est aussi lancée automatiquement au premier démarrage de main.py quand repere.db n'existe pas encore.
"""
import os

from suivi.adapters.driven.migration import migrate
from suivi.adapters.driven.wiring import DATABASE_FILE


def main() -> None:
    folder = os.path.dirname(os.path.abspath(__file__))
    report = migrate(folder)
    print(f"{report.wallets} portefeuille(s) copié(s) vers {os.path.join(folder, DATABASE_FILE)}"
          f" ; {report.journal_lines} ligne(s) de journal.")
    for name, reason in report.skipped:
        print(f"  ignoré : {name} ({reason})")
    for note in report.adjusted:
        print(f"  ajusté : {note}")


if __name__ == "__main__":
    main()
