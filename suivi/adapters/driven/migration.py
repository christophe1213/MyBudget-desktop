"""Migration des anciennes données (classeurs Excel + portefeuilles.txt + journal_synchronisation.txt) vers la base.

Ne supprime ni ne modifie rien : les fichiers d'origine restent en place. Peut être relancée sans risque : un
portefeuille déjà présent dans la base (même nom) n'est pas copié une seconde fois.
"""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass

from ...application.errors import StorageError
from ...domain.model.ledger import Ledger
from ...domain.model.wallet import WalletCatalog, WalletRef
from .sync_journal import TextSyncJournal
from .wiring import DATABASE_FILE, excel_ports, sqlite_journal, sqlite_ports

LEGACY_JOURNAL = "journal_synchronisation.txt"
UNCATEGORISED = "Sans catégorie"   # la base exige une catégorie pour chaque transaction


@dataclass(frozen=True)
class MigrationReport:
    migrated: tuple[str, ...] = ()                 # portefeuilles copiés
    skipped: tuple[tuple[str, str], ...] = ()      # (portefeuille, raison) : non copiés
    adjusted: tuple[str, ...] = ()                 # choses modifiées pour entrer dans la base
    journal_lines: int = 0

    @property
    def wallets(self) -> int:
        return len(self.migrated)


def has_legacy_data(data_dir: str) -> bool:
    return any(os.path.exists(os.path.join(data_dir, name)) for name in ("portefeuilles.txt", "transactions.xlsx"))


def database_exists(data_dir: str) -> bool:
    return os.path.exists(os.path.join(data_dir, DATABASE_FILE))


def _fit_for_database(name: str, ledger: Ledger, adjusted: list[str]) -> Ledger:
    """Les transactions sans catégorie (tolérées par Excel) sont rangées dans « Sans catégorie »."""
    orphans = [t for t in ledger.transactions if not t.category]
    if not orphans:
        return ledger
    adjusted.append(f"{name} : {len(orphans)} transaction(s) sans catégorie rangée(s) dans « {UNCATEGORISED} ».")
    fixed = [dataclasses.replace(t, category=UNCATEGORISED) if not t.category else t for t in ledger.transactions]
    return Ledger(fixed, ledger.initial_balance, ledger.categories + [UNCATEGORISED], ledger.budgets)


def migrate(data_dir: str) -> MigrationReport:
    source, target = excel_ports(data_dir), sqlite_ports(data_dir)
    old = source.registry.load()
    present = target.registry.load()
    real = [w for w in present.wallets if target.ledgers.exists(w.location)]   # le « Principal » par défaut n'en est pas un
    taken = {w.name.casefold() for w in real}

    refs, migrated, skipped, adjusted = list(real), [], [], []
    for ref in old.wallets:
        if ref.name.casefold() in taken:
            skipped.append((ref.name, "déjà présent dans la base"))
            continue
        if not source.ledgers.exists(ref.location):
            skipped.append((ref.name, f"fichier introuvable ({ref.location})"))
            continue
        try:
            ledger = _fit_for_database(ref.name, source.ledgers.load(ref.location), adjusted)
            location = target.locations.suggest_location(ref.name, [])
            target.ledgers.save(location, ledger)
        except StorageError as e:
            skipped.append((ref.name, str(e)))
            continue
        refs.append(WalletRef(ref.name, location))
        migrated.append(ref.name)

    if migrated:
        active = old.active if old.active in migrated else (present.active if real else refs[0].name)
        target.registry.save(WalletCatalog(tuple(refs), active))
    return MigrationReport(tuple(migrated), tuple(skipped), tuple(adjusted), _migrate_journal(data_dir))


def _migrate_journal(data_dir: str) -> int:
    path = os.path.join(data_dir, LEGACY_JOURNAL)
    if not os.path.exists(path):
        return 0
    journal = sqlite_journal(data_dir)
    try:
        if journal.tail(1):   # le journal de la base a déjà du contenu : on ne le double pas
            return 0
        lines = TextSyncJournal(path).tail(10 ** 9)
        for line in lines:
            journal.append(line)
        return len(lines)
    except StorageError:
        return 0
