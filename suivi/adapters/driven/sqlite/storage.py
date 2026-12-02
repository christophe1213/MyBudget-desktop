"""Stockage SQLite (bibliothèque standard uniquement), selon le schéma de `schema.py`.

  - un portefeuille = une ligne de `wallet` (son emplacement = son `id`), ses catégories dans `category`,
    ses transactions dans `"transaction"` ;
  - la liste des portefeuilles est la table `wallet` elle-même ; le portefeuille ouvert est le réglage
    `active_wallet` de `app_setting` ;
  - le journal de synchronisation est la table `sync_log` (voir journal.py).

Réécrire un livre ne recrée pas tout : les lignes inchangées gardent leur identifiant et leur date de création
(utile pour la synchronisation) ; seules les différences sont écrites, dans UNE transaction (tout ou rien).
Le solde de départ d'une catégorie (`category.initial_balance`) est celui du livre : `Ledger.openings`.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import uuid
from collections import defaultdict
from contextlib import closing
from typing import Iterable, Optional

from ....application.errors import StorageError
from ....application.ports.outbound import LedgerRepository, LocationPolicy, WalletRegistry
from ....domain.model.errors import DomainError
from ....domain.model.ledger import Ledger
from ....domain.model.transaction import Kind, Transaction
from ....domain.model.wallet import WalletCatalog, WalletRef
from .schema import MIGRATIONS, NOW, migrate

_CODES = {Kind.DEPOSIT: "deposit", Kind.EXPENSE: "expense"}
_KINDS = {code: kind for kind, code in _CODES.items()}
_ACTIVE_KEY = "active_wallet"
_PLACEHOLDER = "Nouveau portefeuille"   # nom provisoire d'un portefeuille écrit avant d'être inscrit dans la liste


def _fold(name: str) -> str:
    """Comparaison de noms de catégories comme `COLLATE NOCASE` de SQLite (casse ignorée pour l'ASCII seulement)."""
    return "".join(c.lower() if c.isascii() else c for c in name)


class SqliteDatabase:
    def __init__(self, path: str):
        self._path = path

    @property
    def path(self) -> str:
        return self._path

    def connect(self) -> sqlite3.Connection:
        connection = None
        try:
            connection = sqlite3.connect(self._path, timeout=5)
            connection.execute("PRAGMA foreign_keys = ON")   # désactivé par défaut dans SQLite : à chaque connexion
            self._backup_before_migration(connection)
            migrate(connection)
            return connection
        except sqlite3.Error as e:
            if connection is not None:
                connection.close()
            raise self.error(e) from e

    def _backup_before_migration(self, connection: sqlite3.Connection) -> None:
        """Une base qui contient déjà des données est copiée avant d'être migrée : repere.db.bak-v3 = telle qu'elle
        était au schéma 3. Une seule copie par version (jamais écrasée) ; une base neuve n'est pas copiée. Une migration
        rend la base illisible pour une version plus ancienne de l'application : cette copie permet de revenir en arrière."""
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if not 0 < version < len(MIGRATIONS):
            return
        copy_path = f"{self._path}.bak-v{version}"
        if os.path.exists(copy_path):
            return
        copy = sqlite3.connect(copy_path)
        try:
            connection.backup(copy)
        finally:
            copy.close()

    @staticmethod
    def error(e: sqlite3.Error) -> StorageError:
        return StorageError(f"Base de données inaccessible : {e}", locked="locked" in str(e).lower())


class SqliteLedgerRepository(LedgerRepository):
    def __init__(self, database: SqliteDatabase):
        self._db = database

    def exists(self, location: str) -> bool:
        try:
            with closing(self._db.connect()) as con:
                return con.execute("SELECT 1 FROM wallet WHERE id = ?", (location,)).fetchone() is not None
        except sqlite3.Error as e:
            raise self._db.error(e) from e

    # ---- lecture ---------------------------------------------------------------------------------
    def load(self, location: str) -> Ledger:
        try:
            with closing(self._db.connect()) as con:
                head = con.execute("SELECT initial_balance FROM wallet WHERE id = ?", (location,)).fetchone()
                if head is None:
                    return Ledger()
                categories = con.execute("SELECT name, daily_budget, initial_balance FROM category "
                                         "WHERE wallet_id = ?", (location,)).fetchall()
                rows = con.execute(
                    'SELECT t.date, c.name, t.kind, t.label, t.amount FROM "transaction" t '
                    "JOIN category c ON c.id = t.category_id WHERE c.wallet_id = ? ORDER BY t.date, t.rowid",
                    (location,)).fetchall()
            transactions = [Transaction(dt.date.fromisoformat(d), c, _KINDS[k], label, a)
                            for d, c, k, label, a in rows]
            return Ledger(transactions, head[0], [n for n, _b, _a in categories],
                          {n: b for n, b, _a in categories if b > 0}, {n: a for n, _b, a in categories if a > 0})
        except sqlite3.Error as e:
            raise self._db.error(e) from e
        except (ValueError, KeyError) as e:
            raise StorageError(f"Données invalides en base : {e}") from e

    # ---- écriture --------------------------------------------------------------------------------
    def save(self, location: str, ledger: Ledger) -> None:
        self._check(ledger)
        try:
            with closing(self._db.connect()) as con, con:   # `with con` : validation ou annulation complète
                self._write(con, location, ledger)
        except sqlite3.Error as e:
            raise self._db.error(e) from e

    @staticmethod
    def _check(ledger: Ledger) -> None:
        """Ce que le schéma exige et que le domaine tolère : on le dit clairement plutôt que d'échouer en SQL."""
        if ledger.initial_balance < 0:
            raise StorageError("Le solde initial ne peut pas être négatif dans la base de données.")
        orphans = sum(1 for t in ledger.transactions if not t.category or t.category not in ledger.categories)
        if orphans:
            raise StorageError(f"{orphans} transaction(s) sans catégorie : la base exige une catégorie "
                               "pour chaque transaction.")

    @staticmethod
    def _write(con: sqlite3.Connection, location: str, ledger: Ledger) -> None:
        if con.execute("SELECT 1 FROM wallet WHERE id = ?", (location,)).fetchone() is None:
            con.execute("INSERT INTO wallet(id, name, initial_balance) VALUES(?, ?, ?)",
                        (location, f"{_PLACEHOLDER} {location}", ledger.initial_balance))
        else:
            con.execute(f"UPDATE wallet SET initial_balance = ?, updated_at = {NOW} WHERE id = ?",
                        (ledger.initial_balance, location))

        # 1. catégories : mises à jour ou créées
        existing = {_fold(name): (cid, name) for cid, name in
                    con.execute("SELECT id, name FROM category WHERE wallet_id = ?", (location,))}
        ids: dict[str, str] = {}
        for name in ledger.categories:
            found = existing.pop(_fold(name), None)
            if found is None:
                ids[name] = str(uuid.uuid4())
                con.execute("INSERT INTO category(id, wallet_id, name, daily_budget, initial_balance) "
                            "VALUES(?, ?, ?, ?, ?)",
                            (ids[name], location, name, ledger.daily_budget(name), ledger.opening_balance(name)))
            else:
                ids[name] = found[0]
                con.execute("UPDATE category SET name = ?, daily_budget = ?, initial_balance = ? WHERE id = ?",
                            (name, ledger.daily_budget(name), ledger.opening_balance(name), found[0]))

        # 2. transactions : on garde celles qui n'ont pas changé, on retire les autres, on ajoute les nouvelles
        keep: dict[tuple, list[str]] = defaultdict(list)
        for tid, *key in con.execute(
                'SELECT t.id, t.date, t.category_id, t.kind, t.label, t.amount FROM "transaction" t '
                "JOIN category c ON c.id = t.category_id WHERE c.wallet_id = ? ORDER BY t.rowid", (location,)):
            keep[tuple(key)].append(tid)
        added = []
        for t in ledger.transactions:
            key = (t.date.isoformat(), ids[t.category], _CODES[t.kind], t.label, t.amount)
            if keep.get(key):
                keep[key].pop(0)
            else:
                added.append((str(uuid.uuid4()), key[1], key[0], key[2], t.label, t.amount))
        gone = [(tid,) for tids in keep.values() for tid in tids]
        con.executemany('DELETE FROM "transaction" WHERE id = ?', gone)
        con.executemany('INSERT INTO "transaction"(id, category_id, date, kind, label, amount) '
                        "VALUES(?, ?, ?, ?, ?, ?)", added)

        # 3. catégories disparues (après leurs transactions : ON DELETE RESTRICT)
        con.executemany("DELETE FROM category WHERE id = ?", [(cid,) for cid, _name in existing.values()])


class SqliteLocationPolicy(LocationPolicy):
    """L'emplacement d'un portefeuille est son identifiant (UUID) : il n'a rien d'un nom de fichier."""

    link_patterns = ()                # pas de « fichier à associer » avec ce stockage
    deletes_data_on_remove = True     # un portefeuille retiré de la liste est supprimé de la base

    def suggest_location(self, wallet_name: str, taken: Iterable[str]) -> str:
        return str(uuid.uuid4())

    def location_from_path(self, path: str) -> str:
        raise DomainError("L'association d'un fichier n'est pas disponible avec la base de données : "
                          "utilisez « Importer un Excel… » pour créer un portefeuille depuis un fichier.")

    def canonical(self, location: str) -> str:
        return location

    def storage_path(self, location: str) -> Optional[str]:
        return None

    def describe(self, location: str) -> str:
        return "Base de données"


class SqliteWalletRegistry(WalletRegistry):
    """La liste des portefeuilles locaux (sans propriétaire) = la table `wallet` ; le portefeuille ouvert est
    mémorisé dans `app_setting`."""

    def __init__(self, database: SqliteDatabase, default: WalletRef):
        self._db = database
        self._default = default

    def load(self) -> WalletCatalog:
        try:
            with closing(self._db.connect()) as con:
                rows = con.execute("SELECT id, name FROM wallet WHERE user_id IS NULL "
                                   "ORDER BY created_at, rowid").fetchall()
                setting = con.execute("SELECT value FROM app_setting WHERE key = ?", (_ACTIVE_KEY,)).fetchone()
        except sqlite3.Error as e:
            raise self._db.error(e) from e
        wallets = tuple(WalletRef(name, wid) for wid, name in rows) or (self._default,)
        active = next((w.name for w in wallets if setting and w.location == setting[0]), "")
        return WalletCatalog(wallets, active)

    def save(self, catalog: WalletCatalog) -> None:
        try:
            with closing(self._db.connect()) as con, con:
                kept = []
                for ref in catalog.wallets:
                    kept.append(ref.location)
                    if con.execute("SELECT 1 FROM wallet WHERE id = ?", (ref.location,)).fetchone() is None:
                        con.execute("INSERT INTO wallet(id, name) VALUES(?, ?)", (ref.location, ref.name))
                    else:
                        con.execute(f"UPDATE wallet SET name = ?, updated_at = {NOW} WHERE id = ? AND name <> ?",
                                    (ref.name, ref.location, ref.name))
                # un portefeuille absent de la liste est supprimé avec ses catégories et ses transactions
                stale = [wid for (wid,) in con.execute("SELECT id FROM wallet WHERE user_id IS NULL")
                         if wid not in kept]
                con.executemany("DELETE FROM wallet WHERE id = ?", [(wid,) for wid in stale])
                con.execute("INSERT INTO app_setting(key, value) VALUES(?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (_ACTIVE_KEY, catalog.active_ref.location))
        except sqlite3.Error as e:
            raise self._db.error(e) from e
