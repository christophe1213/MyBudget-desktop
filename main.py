"""Point d'entrée.

    python main.py                       interface customtkinter (vert Excel), connexion obligatoire,
                                         données (portefeuilles, journal) dans repere.db (SQLite),
                                         comptes dans comptes.db (SQLModel)
    python main.py --classic             interface tkinter classique (sans connexion)
    python main.py --excel               ancien stockage : classeurs Excel + portefeuilles.txt + journal .txt
    python main.py --no-auth             démarrer sans écran de connexion (développement)

Au premier démarrage, si repere.db n'existe pas et que d'anciens fichiers Excel sont présents, ils sont copiés
dans la base (rien n'est supprimé). Excel reste le format d'import / export d'un portefeuille.
Les options se combinent (ex. python main.py --excel --no-auth).
Pour une autre interface ou un autre stockage : voir README.md.
"""
import os
import sys

from suivi.adapters.driven.auth_wiring import sqlmodel_auth_ports
from suivi.adapters.driven.dotenv import load_dotenv
from suivi.adapters.driven.sync_journal import TextSyncJournal
from suivi.adapters.driven.migration import database_exists, has_legacy_data, migrate
from suivi.adapters.driven.wiring import excel_ports, sqlite_journal, sqlite_ports
from suivi.bootstrap import build_application

APP_TITLE = "MyBudget"


def data_dir() -> str:
    """Dossier des données : à côté du .exe une fois compilé, sinon à côté de main.py."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def create_user_interface():
    """Choix de l'adaptateur d'interface (importé à la demande : chaque bibliothèque reste facultative)."""
    if "--classic" in sys.argv:
        from suivi.adapters.driving.gui.tk.user_interface import TkUserInterface
        return TkUserInterface(APP_TITLE)
    from suivi.adapters.driving.gui.ctk.user_interface import CtkUserInterface
    return CtkUserInterface(APP_TITLE)


def main() -> None:
    folder = data_dir()
    load_dotenv(os.path.join(folder, ".env"))   # adresse de l'assistant, etc. (voir .env.example)
    legacy = "--excel" in sys.argv
    if not legacy and not database_exists(folder) and has_legacy_data(folder):
        try:
            migrate(folder)   # copie les anciens classeurs dans la base ; les fichiers d'origine restent en place
        except Exception:  # noqa: BLE001  (la migration ne doit jamais empêcher de démarrer)
            pass
    ports = excel_ports(folder) if legacy else sqlite_ports(folder)
    with_auth = "--no-auth" not in sys.argv and "--classic" not in sys.argv   # l'interface classique n'a pas d'écran de connexion
    auth_ports = sqlmodel_auth_ports(folder) if with_auth else None
    journal = (TextSyncJournal(os.path.join(folder, "journal_synchronisation.txt")) if legacy
               else sqlite_journal(folder))
    build_application(create_user_interface(), ports, folder, APP_TITLE, auth_ports, journal).run()


if __name__ == "__main__":
    main()
